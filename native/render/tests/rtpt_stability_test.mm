// Live Real-Time Path Tracing (RTPT) temporal stability & accuracy harness (Stage 0).
// Measures live playback vs. converged reference on 40425 Nutcracker across:
//   - Fixed camera playback (floor, edges, brick interiors, steady pixels, ghosting, spurious blocks)
//   - Seating / lift-off transitions
//   - Camera orbit during playback (error + sharpness + high-pass flicker)
#include <catch2/catch_test_macros.hpp>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <string>
#include <vector>
#include "bm/io.h"
#include "bm/ldraw/part_cache.h"
#include "bm/model.h"
#include "bm/plan/plan.h"
#include "bm/plan/timeline.h"
#include "bmr/device.h"
#include "bmr/image.h"
#include "bmr/renderer.h"
#include "bmr/scene.h"
#include "bmr/tolerances.h"
#include "engine.h"

namespace fs = std::filesystem;
using namespace bm;
using namespace bmr;

namespace {

double pixLuma(const uint8_t* p) {
  return 0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2];
}

double pixAbsDiff(const uint8_t* a, const uint8_t* b) {
  return (std::abs(int(a[0]) - int(b[0])) + std::abs(int(a[1]) - int(b[1])) + std::abs(int(a[2]) - int(b[2]))) / 3.0;
}

double pixSignedDeltaFlicker(const uint8_t* live1, const uint8_t* ref1, const uint8_t* live0, const uint8_t* ref0) {
  double s = 0.0;
  for (int c = 0; c < 3; c++) {
    const double e1 = double(live1[c]) - double(ref1[c]);
    const double e0 = double(live0[c]) - double(ref0[c]);
    s += std::abs(e1 - e0);
  }
  return s / 3.0;
}

// Classifies every pixel of a converged frame into:
//   0 = sky / open floor background (near-white flat)
//   1 = edge (Sobel/neighbor gradient > 12 in reference)
//   2 = floor (not brick by silhouette mask, not edge)
//   3 = brick interior (inside brick mask, not edge)
std::vector<uint8_t> classifyPixels(const Image& ref, const Image& noFloorPlain) {
  const int w = ref.width, h = ref.height;
  std::vector<uint8_t> cls(static_cast<size_t>(w) * h, 2);
  const uint8_t* bg = noFloorPlain.at(0, 0);
  auto isBrick = [&](int x, int y) {
    const uint8_t* p = noFloorPlain.at(x, y);
    if (!p || !bg) return false;
    return std::max({std::abs(int(p[0]) - int(bg[0])), std::abs(int(p[1]) - int(bg[1])), std::abs(int(p[2]) - int(bg[2]))}) > 2;
  };
  for (int y = 0; y < h; y++) {
    for (int x = 0; x < w; x++) {
      const size_t idx = static_cast<size_t>(y) * w + x;
      const bool bHere = isBrick(x, y);
      bool edge = false;
      const uint8_t* c = ref.at(x, y);
      for (int dy = -1; dy <= 1 && !edge; dy++) {
        for (int dx = -1; dx <= 1 && !edge; dx++) {
          if (dx == 0 && dy == 0) continue;
          const int nx = std::clamp(x + dx, 0, w - 1);
          const int ny = std::clamp(y + dy, 0, h - 1);
          if (isBrick(nx, ny) != bHere) {
            edge = true;
          } else if (pixAbsDiff(c, ref.at(nx, ny)) > 14.0) {
            edge = true;
          }
        }
      }
      if (edge) cls[idx] = 1;
      else if (bHere) cls[idx] = 3;
      else cls[idx] = 2;
    }
  }
  return cls;
}

// Mean high-frequency Sobel gradient energy (measures sharpness preservation during orbit).
double gradientEnergy(const Image& img) {
  const int w = img.width, h = img.height;
  double sum = 0.0;
  size_t cnt = 0;
  for (int y = 1; y < h - 1; y++) {
    for (int x = 1; x < w - 1; x++) {
      const double gx = pixLuma(img.at(x + 1, y)) - pixLuma(img.at(x - 1, y));
      const double gy = pixLuma(img.at(x, y + 1)) - pixLuma(img.at(x, y - 1));
      sum += std::hypot(gx, gy);
      cnt++;
    }
  }
  return sum / std::max<size_t>(cnt, 1);
}

// High-pass residual flicker: removes 3x3 box mean from (live - ref) before taking frame-to-frame diff,
// isolating genuine pixel/blotch boiling from uniform geometric softness during camera orbit.
double highPassFlicker(const Image& live1, const Image& ref1, const Image& live0, const Image& ref0) {
  const int w = ref1.width, h = ref1.height;
  auto errLuma = [&](const Image& l, const Image& r, int x, int y) {
    return pixLuma(l.at(x, y)) - pixLuma(r.at(x, y));
  };
  double sum = 0.0;
  size_t cnt = 0;
  for (int y = 2; y < h - 2; y += 2) {
    for (int x = 2; x < w - 2; x += 2) {
      double m1 = 0.0, m0 = 0.0;
      for (int dy = -1; dy <= 1; dy++) {
        for (int dx = -1; dx <= 1; dx++) {
          m1 += errLuma(live1, ref1, x + dx, y + dy);
          m0 += errLuma(live0, ref0, x + dx, y + dy);
        }
      }
      const double hp1 = errLuma(live1, ref1, x, y) - m1 / 9.0;
      const double hp0 = errLuma(live0, ref0, x, y) - m0 / 9.0;
      sum += std::abs(hp1 - hp0);
      cnt++;
    }
  }
  return sum / std::max<size_t>(cnt, 1);
}

struct StabilityMetrics {
  double error = 0.0;
  double flickerAll = 0.0;
  double flickerSteady = 0.0;
  double liveFlickerSteady = 0.0;
  double liveFlickerFloor = 0.0;
  double liveFlickerEdges = 0.0;
  double liveFlickerBricks = 0.0;
  double flickerFloor = 0.0;
  double flickerEdges = 0.0;
  double flickerBricks = 0.0;
  double floorSharePct = 0.0;
  double edgeSharePct = 0.0;
  double brickSharePct = 0.0;
  double ghostError = 0.0;
  double seatPopMax = 0.0;
  double spuriousBlockPct = 0.0;
  double gpuP50Ms = 0.0;
  double gpuP95Ms = 0.0;
  double orbitError = 0.0;
  double orbitHpFlicker = 0.0;
  double orbitSharpnessRatio = 0.0;
};

double percentile(std::vector<double> v, double q) {
  if (v.empty()) return 0.0;
  std::sort(v.begin(), v.end());
  return v[std::min(v.size() - 1, static_cast<size_t>(q * (v.size() - 1) + 0.5))];
}

// Writes a raw RGB24 dump for fast lossless caching of reference frames on disk.
bool saveRaw(const Image& img, const fs::path& p) {
  std::FILE* f = std::fopen(p.c_str(), "wb");
  if (!f) return false;
  const int hdr[2] = {img.width, img.height};
  const bool ok = (std::fwrite(hdr, sizeof(int), 2, f) == 2) &&
                  (std::fwrite(img.rgba.data(), 1, img.rgba.size(), f) == img.rgba.size());
  std::fclose(f);
  return ok;
}

bool loadRaw(Image& img, const fs::path& p, int expectW, int expectH) {
  std::FILE* f = std::fopen(p.c_str(), "rb");
  if (!f) return false;
  int hdr[2] = {0, 0};
  if (std::fread(hdr, sizeof(int), 2, f) != 2 || hdr[0] != expectW || hdr[1] != expectH) {
    std::fclose(f);
    return false;
  }
  img.width = hdr[0];
  img.height = hdr[1];
  img.rgba.resize(static_cast<size_t>(expectW) * expectH * 4);
  const bool ok = std::fread(img.rgba.data(), 1, img.rgba.size(), f) == img.rgba.size();
  std::fclose(f);
  return ok;
}

}  // namespace

TEST_CASE("RTPT live playback temporal stability benchmark (40425 Nutcracker)", "[.][gpu][rtpt_stability]") {
  if (!gpuAvailable()) SKIP("no Metal device");
  const std::string ldraw = bmtools::ldrawDir();
  if (ldraw.empty()) SKIP("no LDraw library found");

  fs::path repoRoot = fs::path(BM_FIXTURES).parent_path().parent_path().parent_path();
  fs::path modelPath = repoRoot / "dist/data/omr/40425-1/40425-1.mpd";
  if (const char* envModel = std::getenv("BM_STABILITY_MODEL")) modelPath = envModel;
  if (!fs::exists(modelPath)) SKIP("40425-1.mpd not found");

  int w = 1100, h = 1200;
  if (const char* envSz = std::getenv("BM_STABILITY_SIZE")) {
    int ew = 0, eh = 0;
    if (std::sscanf(envSz, "%dx%d", &ew, &eh) == 2 && ew >= 128 && eh >= 128) {
      w = ew;
      h = eh;
    }
  }
  const int numFrames = 24;
  const int orbitFrames = 14;
  const double aspect = double(w) / h;

  const ldraw::Library library(ldraw);
  ldraw::PartCache full(library, ldraw::PartCache::defaultDirectory());
  ldraw::FlattenOptions lowOpts;
  lowOpts.lowResPrimitives = true;
  ldraw::PartCache low(library, ldraw::PartCache::defaultDirectory().parent_path() / "parts-low", lowOpts);

  Model model = io::load(modelPath, library, &full);
  bm::plan::Options planOpts;
  bm::plan::Style style = bm::plan::styleOf(modelPath);
  style.fps = 24.0;
  bmtools::Planned planned = bmtools::planModel(model, library, full, ldraw, planOpts, style, aspect);

  // Pick a busy mid-build window containing active flights AND piece landings/lift-offs!
  int startFrame = std::clamp(planned.timeline.frames / 3, 10, std::max(10, planned.timeline.frames - numFrames - 2));
  if (const char* envStart = std::getenv("BM_STABILITY_START")) startFrame = std::atoi(envStart);

  auto renderer = Renderer::create(model, full, low);
  REQUIRE(renderer);
  renderer->resize(w, h);

  // Fixed studio camera framing the Nutcracker + surrounding staged bricks (like the screen recording).
  OrbitCamera orbit = OrbitCamera::framing(renderer->scene().bounds, 0.52, aspect);
  orbit.azimuth = 0.55;
  orbit.elevation = 0.48;
  orbit.distance *= 1.18;
  const Camera fixedCam = orbit.camera(aspect, renderer->scene().bounds);

  // Cache TRUE unbiased path-traced ground-truth reference frames permanently under repo .cache/
  // so references are immutable across RTPT shader experiments and never wiped across restarts!
  const fs::path cacheDir = repoRoot / ".cache" /
                            ("rtpt_stability_ref_pt64_" + std::to_string(w) + "x" + std::to_string(h) + "_f" + std::to_string(startFrame));
  fs::create_directories(cacheDir);
  const bool rebuildRef = (std::getenv("BM_STABILITY_REBUILD_REF") != nullptr);

  auto getReferenceFrame = [&](const std::string& tag, int f, const Camera& cam) -> Image {
    const fs::path p = cacheDir / (tag + ".raw");
    Image img;
    if (!rebuildRef && loadRaw(img, p, w, h)) return img;
    auto refRenderer = Renderer::create(model, full, low);
    REQUIRE(refRenderer);
    refRenderer->resize(w, h);
    refRenderer->setFrame(planned.plan, planned.timeline, f);
    FrameOptions opt;
    opt.pathTraced = true;
    opt.pathMaxSamples = 64;
    opt.pathSamplesPerFrame = 64;
    refRenderer->draw(cam, opt);
    img = refRenderer->readback();
    saveRaw(img, p);
    return img;
  };

  auto getMaskFrame = [&](const std::string& tag, int f, const Camera& cam) -> Image {
    const fs::path p = cacheDir / (tag + "_mask.raw");
    Image img;
    if (!rebuildRef && loadRaw(img, p, w, h)) return img;
    auto maskR = Renderer::create(model, full, low);
    REQUIRE(maskR);
    maskR->resize(w, h);
    maskR->setFrame(planned.plan, planned.timeline, f);
    FrameOptions plain;
    plain.edges = plain.shadows = plain.ambientOcclusion = plain.floor = false;
    maskR->draw(cam, plain);
    img = maskR->readback();
    saveRaw(img, p);
    return img;
  };

  // Pre-load/build converged references for fixed camera playback.
  std::vector<Image> refs(numFrames + 1);
  std::vector<std::vector<uint8_t>> classes(numFrames + 1);
  for (int i = 0; i <= numFrames; i++) {
    const int f = startFrame + i;
    refs[i] = getReferenceFrame("fix_" + std::to_string(f), f, fixedCam);
    Image maskImg = getMaskFrame("fix_" + std::to_string(f), f, fixedCam);
    classes[i] = classifyPixels(refs[i], maskImg);
  }

  // Detect frames where a piece seats or lifts off in the timeline window.
  std::vector<bool> hasSeating(numFrames + 1, false);
  for (const auto& fl : planned.timeline.flights) {
    const int land = fl.startFrame + fl.frames;
    if (land >= startFrame + 1 && land <= startFrame + numFrames) {
      hasSeating[land - startFrame] = true;
    }
  }

  // ---- RUN A: Live Fixed-Camera Playback ----
  FrameOptions liveOpt;
  liveOpt.realtimePathTrace = true;
  liveOpt.pathMaxSamples = 64;

  // Warm up 16 still frames on startFrame (simulates viewing before pressing Play).
  renderer->setFrame(planned.plan, planned.timeline, startFrame);
  for (int s = 0; s < 16; s++) REQUIRE(renderer->draw(fixedCam, liveOpt).submitted);

  std::vector<Image> lives(numFrames + 1);
  lives[0] = renderer->readback();
  std::vector<double> gpuTimes;

  const char* dumpDir = std::getenv("BM_STABILITY_DUMP");
  if (dumpDir) fs::create_directories(dumpDir);

  for (int i = 1; i <= numFrames; i++) {
    const int f = startFrame + i;
    renderer->setFrame(planned.plan, planned.timeline, f);
    const FrameStats st = renderer->draw(fixedCam, liveOpt);
    REQUIRE(st.submitted);
    gpuTimes.push_back(st.gpuMs);
    lives[i] = renderer->readback();
    if (dumpDir && (i == 1 || i == 8 || i == 16 || i == numFrames)) {
      writePng(lives[i], fs::path(dumpDir) / ("live_" + std::to_string(i) + ".png"));
      writePng(refs[i], fs::path(dumpDir) / ("ref_" + std::to_string(i) + ".png"));
    }
  }

  // Compute exact stability metrics across frames 2..numFrames (skipping frame 1 transient).
  StabilityMetrics m{};
  double errSum = 0.0, flickAllSum = 0.0, flickSteadySum = 0.0;
  double liveSteadySum = 0.0, liveFloorSum = 0.0, liveEdgeSum = 0.0, liveBrickSum = 0.0;
  double flickFloorSum = 0.0, flickEdgeSum = 0.0, flickBrickSum = 0.0;
  double ghostErrSum = 0.0;
  size_t totalPx = 0, steadyPx = 0, steadyFloorPx = 0, steadyEdgePx = 0, steadyBrickPx = 0;
  size_t floorPx = 0, edgePx = 0, brickPx = 0, ghostPx = 0;
  size_t liveChangedBlocks = 0, spuriousBlocks = 0;

  for (int i = 2; i <= numFrames; i++) {
    double frameErr = 0.0;
    const size_t pxCount = static_cast<size_t>(w) * h;
    for (int y = 0; y < h; y++) {
      for (int x = 0; x < w; x++) {
        const size_t idx = static_cast<size_t>(y) * w + x;
        const uint8_t* l1 = lives[i].at(x, y);
        const uint8_t* r1 = refs[i].at(x, y);
        const uint8_t* l0 = lives[i - 1].at(x, y);
        const uint8_t* r0 = refs[i - 1].at(x, y);
        const double e1 = pixAbsDiff(l1, r1);
        const double fl = pixSignedDeltaFlicker(l1, r1, l0, r0);
        const double liveStep = pixAbsDiff(l1, l0);
        const double refStep = pixAbsDiff(r1, r0);
        errSum += e1;
        frameErr += e1;
        flickAllSum += fl;
        totalPx++;
        const uint8_t c = classes[i][idx];
        if (refStep < 1.0) {
          flickSteadySum += fl;
          liveSteadySum += liveStep;
          steadyPx++;
          if (c == 2) { liveFloorSum += liveStep; steadyFloorPx++; }
          else if (c == 1) { liveEdgeSum += liveStep; steadyEdgePx++; }
          else if (c == 3) { liveBrickSum += liveStep; steadyBrickPx++; }
        }
        if (refStep > 8.0) {
          ghostErrSum += e1;
          ghostPx++;
        }
        if (c == 2) {
          flickFloorSum += fl;
          floorPx++;
        } else if (c == 1) {
          flickEdgeSum += fl;
          edgePx++;
        } else if (c == 3) {
          flickBrickSum += fl;
          brickPx++;
        }
      }
    }
    frameErr /= static_cast<double>(pxCount);
    if (hasSeating[i]) m.seatPopMax = std::max(m.seatPopMax, frameErr);

    // 4x4 block spurious-change check (matching spec line 23: >1.5 live change vs <0.5 ref change).
    for (int by = 0; by + 4 <= h; by += 4) {
      for (int bx = 0; bx + 4 <= w; bx += 4) {
        double lChg = 0.0, rChg = 0.0;
        for (int dy = 0; dy < 4; dy++) {
          for (int dx = 0; dx < 4; dx++) {
            lChg += pixAbsDiff(lives[i].at(bx + dx, by + dy), lives[i - 1].at(bx + dx, by + dy));
            rChg += pixAbsDiff(refs[i].at(bx + dx, by + dy), refs[i - 1].at(bx + dx, by + dy));
          }
        }
        lChg /= 16.0;
        rChg /= 16.0;
        if (lChg > 1.5) {
          liveChangedBlocks++;
          if (rChg < 0.5) spuriousBlocks++;
        }
      }
    }
  }

  m.error = errSum / std::max<size_t>(totalPx, 1);
  m.flickerAll = flickAllSum / std::max<size_t>(totalPx, 1);
  m.flickerSteady = flickSteadySum / std::max<size_t>(steadyPx, 1);
  m.liveFlickerSteady = liveSteadySum / std::max<size_t>(steadyPx, 1);
  m.liveFlickerFloor = liveFloorSum / std::max<size_t>(steadyFloorPx, 1);
  m.liveFlickerEdges = liveEdgeSum / std::max<size_t>(steadyEdgePx, 1);
  m.liveFlickerBricks = liveBrickSum / std::max<size_t>(steadyBrickPx, 1);
  m.flickerFloor = flickFloorSum / std::max<size_t>(floorPx, 1);
  m.flickerEdges = flickEdgeSum / std::max<size_t>(edgePx, 1);
  m.flickerBricks = flickBrickSum / std::max<size_t>(brickPx, 1);
  const double totalLiveSteadyMass = std::max(liveSteadySum, 1e-9);
  m.floorSharePct = 100.0 * liveFloorSum / totalLiveSteadyMass;
  m.edgeSharePct = 100.0 * liveEdgeSum / totalLiveSteadyMass;
  m.brickSharePct = 100.0 * liveBrickSum / totalLiveSteadyMass;
  m.ghostError = ghostErrSum / std::max<size_t>(ghostPx, 1);
  m.spuriousBlockPct = 100.0 * double(spuriousBlocks) / std::max<size_t>(liveChangedBlocks, 1);
  m.gpuP50Ms = percentile(gpuTimes, 0.50);
  m.gpuP95Ms = percentile(gpuTimes, 0.95);

  // ---- RUN B: Smooth Camera Orbit During Active Playback ----
  auto orbitRenderer = Renderer::create(model, full, low);
  REQUIRE(orbitRenderer);
  orbitRenderer->resize(w, h);
  OrbitCamera orb = orbit;
  std::vector<Image> orbRefs(orbitFrames + 1), orbLives(orbitFrames + 1);
  orbitRenderer->setFrame(planned.plan, planned.timeline, startFrame);
  for (int s = 0; s < 12; s++) orbitRenderer->draw(orb.camera(aspect, orbitRenderer->scene().bounds), liveOpt);
  orbRefs[0] = getReferenceFrame("orb_0_" + std::to_string(startFrame), startFrame, orb.camera(aspect, orbitRenderer->scene().bounds));
  orbLives[0] = orbitRenderer->readback();

  double orbErrSum = 0.0, orbHpSum = 0.0, orbSharpRatioSum = 0.0;
  for (int i = 1; i <= orbitFrames; i++) {
    orb.azimuth += 0.035;
    const int f = startFrame + i;
    const Camera c = orb.camera(aspect, orbitRenderer->scene().bounds);
    orbRefs[i] = getReferenceFrame("orb_" + std::to_string(i) + "_" + std::to_string(f), f, c);
    orbitRenderer->setFrame(planned.plan, planned.timeline, f);
    REQUIRE(orbitRenderer->draw(c, liveOpt).submitted);
    orbLives[i] = orbitRenderer->readback();
    if (i >= 2) {
      double e = 0.0;
      for (int y = 0; y < h; y++)
        for (int x = 0; x < w; x++) e += pixAbsDiff(orbLives[i].at(x, y), orbRefs[i].at(x, y));
      orbErrSum += e / double(w * h);
      orbHpSum += highPassFlicker(orbLives[i], orbRefs[i], orbLives[i - 1], orbRefs[i - 1]);
      orbSharpRatioSum += gradientEnergy(orbLives[i]) / std::max(gradientEnergy(orbRefs[i]), 1e-6);
    }
  }
  const int orbEval = std::max(1, orbitFrames - 1);
  m.orbitError = orbErrSum / orbEval;
  m.orbitHpFlicker = orbHpSum / orbEval;
  m.orbitSharpnessRatio = orbSharpRatioSum / orbEval;

  std::printf(
      "\n=== RTPT STABILITY SCOREBOARD (%dx%d, 40425 f=%d..%d, ref=PT64) ===\n"
      "  error_vs_pt64    : %.3f  (ghost_err=%.3f, seat_pop_max=%.3f)\n"
      "  live_steady_flk  : %.3f  (spurious_4x4=%.1f%%)\n"
      "  steady_by_region : floor=%.3f (%.1f%%) | edges=%.3f (%.1f%%) | bricks=%.3f (%.1f%%)\n"
      "  ref_diff_flicker : all=%.3f (steady=%.3f) [floor=%.3f, edges=%.3f, bricks=%.3f]\n"
      "  gpu_ms           : p50=%.2f ms | p95=%.2f ms\n"
      "  orbit_playback   : error=%.3f | hp_flicker=%.3f | sharpness=%.3f\n"
      "====================================================================\n",
      w, h, startFrame, startFrame + numFrames,
      m.error, m.ghostError, m.seatPopMax,
      m.liveFlickerSteady, m.spuriousBlockPct,
      m.liveFlickerFloor, m.floorSharePct, m.liveFlickerEdges, m.edgeSharePct, m.liveFlickerBricks, m.brickSharePct,
      m.flickerAll, m.flickerSteady, m.flickerFloor, m.flickerEdges, m.flickerBricks,
      m.gpuP50Ms, m.gpuP95Ms,
      m.orbitError, m.orbitHpFlicker, m.orbitSharpnessRatio);

  REQUIRE(m.error < 10.0);
}
