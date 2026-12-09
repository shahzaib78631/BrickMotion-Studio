// The real-time path tracer (RTPT) scored against the offline path tracer (the oracle: same studio,
// lights, floor and materials) on small fixed scenes. For each scene it renders PT1024 twice with
// independent seeds (the second gives the noise floor), then RTPT converged at rest with each of its
// approximations switched off in turn (the BM_RTPT_* diagnostics), and the movie-export mode.
// The furnace scenes (white world only, white bricks and clear glass) report absolute energy: PT and
// RTPT share the single-scatter GGX, so rough gloss loses some energy in both; the gate holds RTPT to PT.
// Per region (model, floor) it reports RMSE in 8-bit sRGB units and the energy ratio
// (sum of linear RTPT / sum of linear PT), so a heuristic that is stable but wrong shows up here.
//
//   native/build/render/bmrender_tests "[rtpt_gate]" -s
//   BM_GATE_OUT=<dir>  also writes every picture as PNG (for bit-for-bit comparisons between builds)
#include <catch2/catch_test_macros.hpp>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <optional>
#include <string>
#include <vector>
#include "bmr/device.h"
#include "bmr/image.h"
#include "bmr/path_scene.h"
#include "bmr/path_tracer.h"
#include "bmr/render_mesh.h"
#include "bmr/tolerances.h"
#include "gpu_rig.h"
#include "../shaders/rtpt_shared.h"
#include "helpers.h"

namespace fs = std::filesystem;
using namespace bm;
using namespace bmr;
using bmtest::piece;

namespace {

struct ScopedEnv {
  const char* name;
  std::optional<std::string> previous;
  ScopedEnv(const char* key, const char* value) : name(key) {
    if (!key) return;
    if (const char* current = std::getenv(key)) previous.emplace(current);
    setenv(key, value, 1);
  }
  ~ScopedEnv() {
    if (!name) return;
    if (previous) setenv(name, previous->c_str(), 1);
    else unsetenv(name);
  }
};

double toLinear(uint8_t v) {
  const double s = v / 255.0;
  return s <= 0.04045 ? s / 12.92 : std::pow((s + 0.055) / 1.055, 2.4);
}

struct Score {
  double rmse = 0;    ///< 8-bit sRGB units, all three channels
  double energy = 1;  ///< sum linear (test) / sum linear (reference)
  double bias = 0;    ///< mean signed luma difference, 8-bit units
  int pixels = 0;
};

/// region: 1 = model, 0 = floor/background; -1 scores every pixel.
Score score(const Image& test, const Image& ref, const std::vector<uint8_t>& mask, int region) {
  Score s;
  double se = 0, eTest = 0, eRef = 0, bias = 0;
  for (int y = 0; y < ref.height; y++) {
    for (int x = 0; x < ref.width; x++) {
      const size_t i = static_cast<size_t>(y) * ref.width + x;
      if (region >= 0 && mask[i] != region) continue;
      const uint8_t *a = test.at(x, y), *b = ref.at(x, y);
      double la = 0, lb = 0;
      for (int c = 0; c < 3; c++) {
        const double d = double(a[c]) - double(b[c]);
        se += d * d;
        eTest += toLinear(a[c]);
        eRef += toLinear(b[c]);
      }
      la = 0.2126 * a[0] + 0.7152 * a[1] + 0.0722 * a[2];
      lb = 0.2126 * b[0] + 0.7152 * b[1] + 0.0722 * b[2];
      bias += la - lb;
      s.pixels++;
    }
  }
  if (s.pixels == 0) return s;
  s.rmse = std::sqrt(se / (3.0 * s.pixels));
  s.energy = eRef > 0 ? eTest / eRef : 1;
  s.bias = bias / s.pixels;
  return s;
}

struct GateScene {
  const char* name;
  std::string text;
  /// White furnace: lights and floor off, the camera sees the white world's own radiance (kWorldStrength),
  /// so an energy-conserving white surface vanishes. Reports the absolute energy (model mean / world).
  bool furnace = false;
};

/// Mean linear value of a region (all three channels).
double meanLinear(const Image& im, const std::vector<uint8_t>& mask, int region) {
  double sum = 0;
  int n = 0;
  for (int y = 0; y < im.height; y++)
    for (int x = 0; x < im.width; x++) {
      if (mask[static_cast<size_t>(y) * im.width + x] != region) continue;
      const uint8_t* p = im.at(x, y);
      sum += toLinear(p[0]) + toLinear(p[1]) + toLinear(p[2]);
      n += 3;
    }
  return n ? sum / n : 0;
}

struct Toggle {
  const char* label;
  const char* env;  ///< null: the default renderer
  bool movie = false;
};

constexpr int kW = 256, kH = 192;
constexpr int kRestFrames = 256;
constexpr int kMovieFrames = 8;

}  // namespace

TEST_CASE("real-time path tracing converges to the path-trace reference, each approximation measured", "[gpu][rtpt][rtpt_gate]") {
  if (!gpuAvailable()) SKIP("no Metal device");
  std::string err;
  auto pathScene = PathScene::create(&err);
  if (!pathScene) SKIP("no compute ray tracing: " + err);
  auto tracer = PathTracer::create(&err);
  REQUIRE(tracer);

  const char* outEnv = std::getenv("BM_GATE_OUT");
  const fs::path out = outEnv ? fs::path(outEnv) : fs::path();
  if (outEnv) fs::create_directories(out);

  constexpr int white = 0x2FFFFFF, red = 0x2C91A09, gray = 0x2A0A5A9, black = 0x205131D, yellow = 0x2F2CD37;
  const std::vector<GateScene> scenes = {
      // Matte/plastic bricks in a cavity: diffuse interreflection, contact shadows, floor shadow catcher.
      {"opaque", piece("3001.dat", 0, 0, 0, white) + piece("3001.dat", 0, -24, 0, red) + piece("3001.dat", 50, 0, 10, gray) +
                     piece("3005.dat", -40, 0, 20, black) + piece("3005.dat", -40, -24, 20, yellow) + piece("3001.dat", 0, 0, 50, white)},
      // Transparent bricks (clear, red) in front of and on top of opaque ones: the glass pass and floor through glass.
      {"glass", piece("3001.dat", 0, 0, 0, white) + piece("3001.dat", 0, 0, -50, 47) + piece("3005.dat", 40, 0, -30, 36) +
                    piece("3001.dat", 0, -24, 0, 47) + piece("3005.dat", -40, 0, 0, red)},
      {"furn", piece("3001.dat", 0, 0, 0, white) + piece("3001.dat", 0, -24, 0, white) + piece("3005.dat", 50, 0, 10, white) +
                   piece("3005.dat", -40, 0, 20, white), true},
      {"furn_gl", piece("3001.dat", 0, 0, 0, 47) + piece("3005.dat", 50, 0, 10, 47) + piece("3001.dat", -40, -24, 20, white), true},
  };
  const std::vector<Toggle> toggles = {
      {"default", nullptr},
      {"no_cache", "BM_RTPT_NOCACHE"},
      {"no_svgf", "BM_RTPT_NOSVGF"},
      {"svgf_always", "BM_RTPT_SVGF_ALWAYS"},
      {"no_spec_hist", "BM_RTPT_NOSPECHIST"},
      {"no_gloss_bounce", "BM_RTPT_NOGLOSSB"},
      {"gi_full", "BM_RTPT_GIFULL"},
      {"movie", nullptr, true},
  };

  for (const GateScene& gs : scenes) {
    CAPTURE(gs.name);
    const ScopedEnv noLights(gs.furnace ? "BM_RTPT_NOLIGHTS" : nullptr, "1");
    // Reference and noise floor.
    bmtest::GpuRig refRig(gs.text, kW, kH);
    REQUIRE(refRig.renderer);
    MeshLibrary meshes(refRig.model, refRig.full, refRig.low);
    pathScene->prepare(refRig.renderer->scene(), meshes);
    PathOptions po;
    po.width = kW, po.height = kH, po.samples = 1024, po.seed = 0x6A7E;
    if (gs.furnace) {
      po.lights = po.floor = false;
      for (float& c : po.background) c = kWorldStrength;
    }
    const Image ref = toImage(tracer->render(*pathScene, refRig.camera, po));
    po.seed = 0x6A7F;
    const Image ref2 = toImage(tracer->render(*pathScene, refRig.camera, po));
    // Model mask: the plain raster picture without floor differs from the white background.
    const Image plain = refRig.shot(bmtest::plainOptions());
    std::vector<uint8_t> mask(static_cast<size_t>(kW) * kH, 0);
    int modelPixels = 0;
    for (int y = 0; y < kH; y++)
      for (int x = 0; x < kW; x++) {
        const uint8_t* p = plain.at(x, y);
        const bool model = p[0] < 250 || p[1] < 250 || p[2] < 250;
        mask[static_cast<size_t>(y) * kW + x] = model ? 1 : 0;
        modelPixels += model;
      }
    REQUIRE(modelPixels > kW * kH / 20);
    if (outEnv) {
      REQUIRE(writePng(ref, out / (std::string(gs.name) + "_pt1024.png")));
      REQUIRE(writePng(plain, out / (std::string(gs.name) + "_mask.png")));
    }
    const Score floorNoise = score(ref2, ref, mask, 0), modelNoise = score(ref2, ref, mask, 1);
    if (gs.furnace) std::printf("[rtpt_gate] %-7s pt1024 furnace: model mean / world = %.3f\n", gs.name, meanLinear(ref, mask, 1) / kWorldStrength);
    std::printf("[rtpt_gate] %-6s %-16s model rmse %6.2f energy %.3f bias %+6.2f | floor rmse %6.2f energy %.3f bias %+6.2f\n", gs.name,
                "pt1024 (noise)", modelNoise.rmse, modelNoise.energy, modelNoise.bias, floorNoise.rmse, floorNoise.energy, floorNoise.bias);

    for (const Toggle& t : toggles) {
      CAPTURE(t.label);
      const ScopedEnv env(t.env, "1");
      bmtest::GpuRig rig(gs.text, kW, kH);
      REQUIRE(rig.renderer);
      FrameOptions o;
      o.realtimePathTrace = true;
      o.pathMaxSamples = 1024;
      o.exportOneSpp = t.movie;
      if (gs.furnace) {
        o.floor = false;
        for (float& c : o.background) c = kWorldStrength;
      }
      const int frames = t.movie ? kMovieFrames : kRestFrames;
      Image before;
      for (int i = 0; i < frames; i++) {
        REQUIRE(rig.renderer->draw(rig.camera, o).submitted);
        if (i == frames - 2) before = rig.renderer->readback();
        // Flicker where the settled-pixel filter switch happens (frame kRtptSvgfSettleStillFrames).
        if (!t.movie && i == 70) {
          const Image a = rig.renderer->readback();
          REQUIRE(rig.renderer->draw(rig.camera, o).submitted);
          i++;
          std::printf("[rtpt_gate] %-6s %-16s flicker@70 model rmse %.3f\n", gs.name, t.label, score(rig.renderer->readback(), a, mask, 1).rmse);
        }
      }
      const Image live = rig.renderer->readback();
      const double flicker = before.empty() ? 0 : score(live, before, mask, 1).rmse;
      REQUIRE(live.width == kW);
      REQUIRE(live.height == kH);
      if (outEnv) REQUIRE(writePng(live, out / (std::string(gs.name) + "_" + t.label + ".png")));
      const Score m = score(live, ref, mask, 1), f = score(live, ref, mask, 0);
      std::printf("[rtpt_gate] %-6s %-16s model rmse %6.2f energy %.3f bias %+6.2f | floor rmse %6.2f energy %.3f bias %+6.2f\n", gs.name, t.label,
                  m.rmse, m.energy, m.bias, f.rmse, f.energy, f.bias);
      std::printf("[rtpt_gate] %-6s %-16s flicker (last two frames) model rmse %.3f\n", gs.name, t.label, flicker);
      // Known (2026-12-09, before the settled-pixel filter change): clear glass under the white world alone
      // keeps flickering at about 3 units after 256 still frames in every mode; the lit scenes settle to 0.1.
      if (!t.movie) CHECK(flicker < (std::string(gs.name) == "furn_gl" ? 4.0 : 1.0));
      const double furnace = meanLinear(live, mask, 1) / kWorldStrength;
      if (gs.furnace) std::printf("[rtpt_gate] %-7s %-16s furnace: model mean / world = %.3f\n", gs.name, t.label, furnace);
      // Limits from the first measurement (2026-12-09, M1 Pro): every mode was within 1.1% of PT's energy,
      // model RMSE 3.0-4.2 at rest and 2.8-6.5 for a movie frame against PT1024 noise of 0.3-2.2.
      CHECK(m.energy > 0.97);
      CHECK(m.energy < 1.03);
      CHECK(f.energy > 0.99);
      CHECK(f.energy < 1.01);
      CHECK(m.rmse < 8.5);
      CHECK(f.rmse < 1.5);
      if (gs.furnace) CHECK(std::abs(furnace - meanLinear(ref, mask, 1) / kWorldStrength) < 0.015);
    }
  }
}
