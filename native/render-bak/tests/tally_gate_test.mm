// V14 TALLY gate L0 (hidden; research). Renders, for each scene and view, the shipped raster
// viewport, the path tracer at 64 and at BM_TALLY_REF_SPP (independent seeds, so the 64 is not a
// prefix of the reference), and the five TALLY variants; writes them with a plain-raster mask and
// V0's energy ledger under .cache/tally_l0/<scene>_<view>/ for native/tools/flip_score.py.
//
//   BM_LDRAW_DIR=$PWD/public/ldraw native/build/render/bmrender_tests "[tally_l0]" -s
//   BM_TALLY_SCENES=calib,glass,nutcracker,10030   BM_TALLY_AZ=0,90,180,270 (calib, glass)
//   BM_TALLY_SIZE=960x540  BM_TALLY_REF_SPP=1024  BM_TALLY_PRIMARIES=8
//   BM_TALLY_L1=1 (gate L1's grids instead of L0's variants)  BM_TALLY_RAYS=3 (L1: rays a finest cell, odd)
#include <algorithm>
#include <catch2/catch_test_macros.hpp>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <sstream>
#include <string>
#include <vector>
#include "bm/io.h"
#include "bm/ldraw/part_cache.h"
#include "bm/model.h"
#include "bm/plan/plan.h"
#include "bm/plan/timeline.h"
#include "bmr/device.h"
#include "bmr/image.h"
#include "bmr/path_scene.h"
#include "bmr/path_tracer.h"
#include "bmr/renderer.h"
#include "bmr/scene.h"
#include "bmr/tally_oracle.h"
#include "engine.h"

namespace fs = std::filesystem;
using namespace bm;
using namespace bmr;

namespace {

int envInt(const char* name, int fallback) {
  const char* v = std::getenv(name);
  return v ? std::atoi(v) : fallback;
}
std::vector<std::string> split(const std::string& s) {
  std::vector<std::string> out;
  std::stringstream ss(s);
  for (std::string item; std::getline(ss, item, ',');)
    if (!item.empty()) out.push_back(item);
  return out;
}
/// Writes `base`.png and `base`.h16: the same sRGB values (clamped to [0, 1] as toImage does) as raw
/// half floats, width x height x 3, so scoring is not limited by 8-bit rounding (a uniform 1/255
/// shift alone scores about 0.02 FLIP, the size of the pass limits).
bool saveHalf(const PathImage& p, const fs::path& base) {
  const size_t n = static_cast<size_t>(p.width) * static_cast<size_t>(p.height) * 3;
  if (p.beauty.size() < n) return false;
  std::vector<_Float16> half(n);
  for (size_t i = 0; i < n; i++) {
    float v = p.beauty[i];
    v = std::isfinite(v) ? std::clamp(v, 0.0f, 1.0f) : 0.0f;
    half[i] = static_cast<_Float16>(v <= 0.0031308f ? v * 12.92f : 1.055f * std::pow(v, 1.0f / 2.4f) - 0.055f);
  }
  std::FILE* f = std::fopen((base.string() + ".h16").c_str(), "wb");
  if (!f) return false;
  const bool ok = std::fwrite(half.data(), sizeof(_Float16), n, f) == n;
  return std::fclose(f) == 0 && ok;
}
bool savePath(const PathImage& p, const fs::path& base) { return writePng(toImage(p), fs::path(base.string() + ".png")) && saveHalf(p, base); }
double ms(std::chrono::steady_clock::time_point t0) { return std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count(); }

/// calib_eyesight.py's camera: 25 studs from the scene centre, 25 degrees up, 30 degree field.
Camera calibCamera(double azDeg, double aspect, const Box& bounds) {
  const double az = azDeg * M_PI / 180, el = 25 * M_PI / 180, d = 25;
  const Vec3 c{-2.0, 0.6, 3.0};
  const Vec3 eyeS{c.x + d * std::cos(el) * std::sin(az), c.y + d * std::sin(el), c.z + d * std::cos(el) * std::cos(az)};
  auto ld = [](Vec3 p) { return Vec3{p.x * 20, -p.y * 20, -p.z * 20}; };
  const Vec3 eye = ld(eyeS), target = ld(c);
  OrbitCamera orbit = OrbitCamera::fitted(bounds, 0.6, aspect, 0.6, 0.45);
  const Vec3 from = eye - target;
  orbit.target = target, orbit.distance = length(from);
  orbit.elevation = std::asin(std::clamp(-from.y / orbit.distance, -1.0, 1.0));
  orbit.azimuth = std::atan2(-from.x, -from.z);
  orbit.fovY = 30 * M_PI / 180;
  return orbit.camera(aspect, bounds);
}

bool writeFloats(const fs::path& p, int w, int h, const std::vector<const std::vector<float>*>& planes) {
  std::FILE* f = std::fopen(p.c_str(), "wb");
  if (!f) return false;
  const int hdr[3] = {w, h, static_cast<int>(planes.size())};
  bool ok = std::fwrite(hdr, sizeof(int), 3, f) == 3;
  for (const auto* v : planes) {
    const int n = static_cast<int>(v->size());
    ok = ok && std::fwrite(&n, sizeof(int), 1, f) == 1 && std::fwrite(v->data(), sizeof(float), v->size(), f) == v->size();
  }
  std::fclose(f);
  return ok;
}

}  // namespace

TEST_CASE("TALLY gate L0: stored-light variants against the oracle and the raster viewport", "[.][gpu][tally_l0]") {
  if (!gpuAvailable()) SKIP("no Metal device");
  const std::string ldraw = bmtools::ldrawDir();
  if (ldraw.empty()) SKIP("no LDraw library found");
  std::string err;
  auto pathScene = PathScene::create(&err);
  if (!pathScene) SKIP("no compute ray tracing: " + err);
  auto tracer = PathTracer::create(&err);
  REQUIRE(tracer);
  auto tally = TallyOracle::create(&err);
  INFO(err);
  REQUIRE(tally);

  int w = 960, h = 540;
  if (const char* sz = std::getenv("BM_TALLY_SIZE")) std::sscanf(sz, "%dx%d", &w, &h);
  const double aspect = double(w) / h;
  const int refSpp = envInt("BM_TALLY_REF_SPP", 1024);
  const fs::path repo = fs::path(BM_FIXTURES).parent_path().parent_path().parent_path();
  const fs::path outRoot = repo / ".cache" / "tally_l0";
  fs::create_directories(outRoot);

  const ldraw::Library library(ldraw);
  ldraw::PartCache full(library, ldraw::PartCache::defaultDirectory());
  ldraw::FlattenOptions lowOpts;
  lowOpts.lowResPrimitives = true;
  ldraw::PartCache low(library, ldraw::PartCache::defaultDirectory().parent_path() / "parts-low", lowOpts);

  const std::vector<std::string> scenes = split(std::getenv("BM_TALLY_SCENES") ? std::getenv("BM_TALLY_SCENES") : "calib");
  const std::vector<std::string> azs = split(std::getenv("BM_TALLY_AZ") ? std::getenv("BM_TALLY_AZ") : "0");

  for (const std::string& name : scenes) {
    fs::path modelPath;
    int frame = -1;
    if (name == "calib" || name == "glass") modelPath = repo / "native/corpus/calib" / (name + ".ldr");
    else if (name == "nutcracker") modelPath = repo / "dist/data/omr/40425-1/40425-1.mpd", frame = envInt("BM_TALLY_FRAME", 962);
    else if (name == "10030") modelPath = repo / "dist/data/omr/10030-1/10030-1.mpd";
    else modelPath = name;
    if (!fs::exists(modelPath)) {
      WARN("skipping " << name << ": " << modelPath << " not found");
      continue;
    }
    Model model = io::load(modelPath, library, &full);
    auto renderer = Renderer::create(model, full, low);
    REQUIRE(renderer);
    renderer->resize(w, h);
    std::optional<bmtools::Planned> planned;
    if (frame >= 0) {
      bm::plan::Options planOpts;
      bm::plan::Style style = bm::plan::styleOf(modelPath);
      style.fps = 24.0;
      planned = bmtools::planModel(model, library, full, ldraw, planOpts, style, aspect);
      frame = std::min(frame, planned->timeline.frames - 1);
      renderer->setFrame(planned->plan, planned->timeline, frame);
    }
    MeshLibrary meshes(model, full, low);
    pathScene->prepare(renderer->scene(), meshes);

    std::vector<std::pair<std::string, Camera>> views;
    if (name == "calib" || name == "glass") {
      for (const auto& a : azs) views.push_back({"az" + a, calibCamera(std::atof(a.c_str()), aspect, renderer->scene().bounds)});
    } else {
      // Fitted to the scene from the RTPT stability rig's angle, so the model fills the frame.
      OrbitCamera orbit = OrbitCamera::fitted(renderer->scene().bounds, 0.6, aspect, 0.55, 0.48);
      views.push_back({"main", orbit.camera(aspect, renderer->scene().bounds)});
    }

    for (const auto& [tag, cam] : views) {
      const fs::path dir = outRoot / (name + "_" + tag);
      fs::create_directories(dir);
      std::printf("[tally_l0] %s %s %dx%d\n", name.c_str(), tag.c_str(), w, h);

      // The shipped raster look, as bmshot draws a still; and the plain mask for pixel classes.
      FrameOptions look;
      look.mapTrianglesPerFrame = 0;
      auto t0 = std::chrono::steady_clock::now();
      renderer->draw(cam, look);
      writePng(renderer->readback(), dir / "raster.png");
      const double rasterMs = ms(t0);
      // The same without outlines, which the path tracer never draws.
      FrameOptions lineless = look;
      lineless.edges = false;
      renderer->draw(cam, lineless);
      writePng(renderer->readback(), dir / "raster_noedges.png");
      FrameOptions plain;
      plain.edges = plain.shadows = plain.ambientOcclusion = plain.floor = false;
      plain.mapTrianglesPerFrame = 0;
      renderer->draw(cam, plain);
      writePng(renderer->readback(), dir / "mask.png");

      PathOptions po;
      po.width = w, po.height = h;
      po.samples = 64, po.seed = 0x5EED64;
      t0 = std::chrono::steady_clock::now();
      REQUIRE(savePath(tracer->render(*pathScene, cam, po), dir / "pt64"));
      const double pt64Ms = ms(t0);
      const fs::path refBase = dir / ("pt" + std::to_string(refSpp));
      const fs::path refPng = fs::path(refBase.string() + ".h16");
      double refMs = 0;
      if (!fs::exists(refPng) || std::getenv("BM_TALLY_REBUILD_REF")) {
        po.samples = refSpp, po.seed = 0xA11CE;
        t0 = std::chrono::steady_clock::now();
        REQUIRE(savePath(tracer->render(*pathScene, cam, po), refBase));
        refMs = ms(t0);
      }

      TallyOptions to;
      to.width = w, to.height = h;
      to.primaries = envInt("BM_TALLY_PRIMARIES", 8);
      to.indirect = envInt("BM_TALLY_INDIRECT", 32);
      to.ggx = envInt("BM_TALLY_GGX", 32);
      to.fineRays = envInt("BM_TALLY_RAYS", 3);
      if (const char* l1 = std::getenv("BM_TALLY_L1"); l1 && *l1 && std::string(l1) != "0") {
        // Gate L1: n<N>_k<K>[s16][_mean|_quad]_r<rays>[_c2][_b<seed>] (.h16 only; l1_v0 also .png).
        to.bitSeed = envInt("BM_TALLY_BITSEED", 0);
        to.coverLevels = envInt("BM_TALLY_COVER", 1);
        to.centrePrimary = envInt("BM_TALLY_CENTRE", 0) != 0;
        const TallyAngularImage ta = tally->renderAngular(*pathScene, cam, to);
        REQUIRE(ta.width == w);
        REQUIRE(ta.gpuMs >= 0);  // no command buffer was killed
        const std::string tail = "_r" + std::to_string(to.fineRays) + (to.coverLevels > 1 ? "_c2" : "") + (to.centrePrimary ? "_ctr" : "") +
                                 (to.bitSeed ? "_b" + std::to_string(to.bitSeed) : "");
        for (int d = 0; d < 2; d++)
          for (int k = 0; k < TallyAngularImage::kLayouts; k++)
            for (int m = 0; m < TallyAngularImage::kModes; m++) {
              const int K = TallyAngularImage::kDiskRings[k] * TallyAngularImage::kDiskSectors[k];
              const std::string g = "n" + std::to_string(TallyAngularImage::kDomeCells[d]) + "_k" + std::to_string(K) +
                                    (TallyAngularImage::kDiskSectors[k] == 16 ? "s16" : "") + TallyAngularImage::kModeName[m];
              REQUIRE(saveHalf(ta.grid[(d * TallyAngularImage::kLayouts + k) * TallyAngularImage::kModes + m], dir / (g + tail)));
            }
        REQUIRE(savePath(ta.grid[TallyAngularImage::kGrids], dir / ("l1_v0" + tail)));
        REQUIRE(writeFloats(dir / "opaque.f32", w, h, {&ta.opaqueShare}));
        if (!fs::exists(dir / "meta.json")) {  // the scorer needs one; an L0 run writes the full one
          std::FILE* meta = std::fopen((dir / "meta.json").c_str(), "w");
          REQUIRE(meta);
          std::fprintf(meta, "{\"scene\":\"%s\",\"view\":\"%s\",\"width\":%d,\"height\":%d,\"ref_spp\":%d,\"frame\":%d,\"primaries\":%d,"
                       "\"indirect\":%d,\"ggx\":%d,\"tally_ms\":%.1f,\"instances\":%u}\n",
                       name.c_str(), tag.c_str(), w, h, refSpp, frame, to.primaries, to.indirect, to.ggx, ta.gpuMs, pathScene->stats().instances);
          std::fclose(meta);
        }
        std::printf("[tally_l1]   tally %.0f ms -> %s\n", ta.gpuMs, dir.c_str());
        continue;
      }
      const TallyImage ti = tally->render(*pathScene, cam, to);
      REQUIRE(ti.width == w);
      REQUIRE(ti.gpuMs >= 0);  // no command buffer was killed
      for (int v = 0; v < TallyImage::kVariants; v++) REQUIRE(savePath(ti.variant[v], dir / ("v" + std::to_string(v))));
      std::vector<const std::vector<float>*> planes;
      for (const auto& l : ti.ledger) planes.push_back(&l);
      planes.push_back(&ti.openV0), planes.push_back(&ti.openV1), planes.push_back(&ti.diskOpen), planes.push_back(&ti.opaqueShare);
      for (const auto& v : ti.variant) planes.push_back(&v.beauty);
      REQUIRE(writeFloats(dir / "tally.f32", w, h, planes));
      std::FILE* meta = std::fopen((dir / "meta.json").c_str(), "w");
      REQUIRE(meta);
      std::fprintf(meta,
                   "{\"scene\":\"%s\",\"view\":\"%s\",\"width\":%d,\"height\":%d,\"ref_spp\":%d,\"frame\":%d,\"primaries\":%d,\"indirect\":%d,\"ggx\":%d,"
                   "\"raster_ms\":%.1f,\"pt64_ms\":%.1f,\"ref_ms\":%.1f,\"tally_ms\":%.1f,\"instances\":%u}\n",
                   name.c_str(), tag.c_str(), w, h, refSpp, frame, to.primaries, to.indirect, to.ggx, rasterMs, pt64Ms, refMs, ti.gpuMs,
                   pathScene->stats().instances);
      std::fclose(meta);
      std::printf("[tally_l0]   raster %.0f ms, pt64 %.0f ms, ref %.0f ms, tally %.0f ms -> %s\n", rasterMs, pt64Ms, refMs, ti.gpuMs, dir.c_str());
    }
  }
}
