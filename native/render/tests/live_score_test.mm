// Live viewport modes scored against the path-trace reference (hidden; research). For each scene and
// view of the TALLY gate (same cameras, size and PT1024 reference, cached under .cache/tally_l0/),
// renders every live mode the Renderer has, at rest, and the real-time path tracer at frames 1..256
// and while orbiting, and writes PNGs plus timings under .cache/live_score/<scene>_<view>/ for
// native/tools/live_score.py.
//
//   BM_LDRAW_DIR=$PWD/public/ldraw native/build/render/bmrender_tests "[live_score]" -s
//   BM_LIVE_SCENES=calib:0,glass:180,nutcracker,10030   BM_LIVE_MOTION=1 (orbit clip)  BM_LIVE_HD=1 (1080p timings)
//   BM_LIVE_LONG=1 (real-time path tracer to 4096 frames)  BM_LIVE_DENOISE=1 (PT 32/128 spp with and without OIDN)
//   BM_LIVE_SEAMS=1 (truck wheel chassis, one orbit and stop, against the matched path-trace reference)
//   nutcracker:seated  the finished model (last frame), with its own PT1024/PT64/mask rendered here
#include <algorithm>
#include <catch2/catch_test_macros.hpp>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <optional>
#include <sstream>
#include <string>
#include <vector>
#include "bm/io.h"
#include "bm/ldraw/part_cache.h"
#include "bm/model.h"
#include "bm/plan/plan.h"
#include "bm/plan/timeline.h"
#include "bmr/denoise.h"
#include "bmr/device.h"
#include "bmr/image.h"
#include "bmr/path_scene.h"
#include "bmr/path_tracer.h"
#include "bmr/renderer.h"
#include "bmr/scene.h"
#include "engine.h"

namespace fs = std::filesystem;
using namespace bm;
using namespace bmr;

namespace {

std::vector<std::string> splitList(const std::string& s, char sep) {
  std::vector<std::string> out;
  std::stringstream ss(s);
  for (std::string item; std::getline(ss, item, sep);)
    if (!item.empty()) out.push_back(item);
  return out;
}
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

/// The TALLY gate's calib/glass orbit (calib_eyesight.py: 25 studs out, 25 degrees up, 30 degree field).
OrbitCamera calibOrbit(double azDeg, double aspect, const Box& bounds) {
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
  return orbit;
}

struct Timed {
  FrameStats last;
  double meanGpuMs = 0;
};
/// Draws `frames` frames of one mode, unmoved, and returns the last one's stats and the mean GPU time
/// of the frames after the first (the first may build caches).
Timed drawFrames(Renderer& r, const Camera& cam, const FrameOptions& o, int frames) {
  Timed t;
  double sum = 0;
  int n = 0;
  for (int i = 0; i < frames; i++) {
    t.last = r.draw(cam, o);
    const double g = t.last.gpuMs > 0 ? t.last.gpuMs : r.lastGpuMs();
    if (i > 0 || frames == 1) sum += g, n++;
  }
  t.meanGpuMs = n ? sum / n : 0;
  return t;
}

struct ScopedSeamTraceScale {
  std::optional<std::string> previous;

  ScopedSeamTraceScale() {
    if (const char* scale = std::getenv("BM_RTPT_SCALE")) previous.emplace(scale);
    REQUIRE(setenv("BM_RTPT_SCALE", "0.70", 1) == 0);
  }

  ~ScopedSeamTraceScale() {
    if (previous) setenv("BM_RTPT_SCALE", previous->c_str(), 1);
    else unsetenv("BM_RTPT_SCALE");
  }
};

double seamLuma(const Image& image, int x, int y) {
  const uint8_t* pixel = image.at(x, y);
  return 0.2126 * pixel[0] + 0.7152 * pixel[1] + 0.0722 * pixel[2];
}

void checkDarkChassisSeams(const std::string& frame, const Image& live, const Image& reference, const Image& mask) {
  CAPTURE(frame);
  REQUIRE_FALSE(live.empty());
  REQUIRE_FALSE(reference.empty());
  REQUIRE_FALSE(mask.empty());
  REQUIRE(live.width == 960);
  REQUIRE(live.height == 540);
  REQUIRE(reference.width == live.width);
  REQUIRE(reference.height == live.height);
  REQUIRE(mask.width == live.width);
  REQUIRE(mask.height == live.height);
  int darkPixels = 0;
  int brightDashes = 0;
  double lumaBias = 0.0;
  // Tractor chassis above the twin rear axles after the wheel camera turns 16 degrees.
  for (int y = 219; y < 296; ++y) {
    for (int x = 462; x < 630; ++x) {
      double maxAlbedo = 0.0;
      for (int dy = -2; dy <= 2; ++dy)
        for (int dx = -2; dx <= 2; ++dx) maxAlbedo = std::max(maxAlbedo, seamLuma(mask, x + dx, y + dy));
      const double ref = seamLuma(reference, x, y);
      if (maxAlbedo >= 72.0 || ref >= 70.0) continue;
      ++darkPixels;
      const double value = seamLuma(live, x, y);
      lumaBias += value - ref;
      const double peak = value - std::max(seamLuma(live, x, y - 1), seamLuma(live, x, y + 1));
      const double refPeak = ref - std::max(seamLuma(reference, x, y - 1), seamLuma(reference, x, y + 1));
      if (value - ref > 12.0 && peak - std::max(refPeak, 0.0) > 8.0) ++brightDashes;
    }
  }
  CAPTURE(darkPixels, brightDashes);
  REQUIRE(darkPixels > 1000);
  lumaBias /= darkPixels;
  CAPTURE(lumaBias);
  std::printf("[rtpt_seams] %s: %d bright dash pixels / %d dark chassis pixels, luma bias %.2f\n",
              frame.c_str(), brightDashes, darkPixels, lumaBias);
  if (frame == "move_f32" || frame == "stop_f1" || frame == "stop_f4" || frame == "stop_f16") {
    const int dashLimit = frame == "move_f32" ? 9 : frame == "stop_f1" ? 11 : frame == "stop_f4" ? 13 : 16;
    CHECK(brightDashes <= dashLimit);
  }
  CHECK(lumaBias > -7.0);
}

}  // namespace

TEST_CASE("Live viewport modes against the path-trace reference", "[.][gpu][live_score]") {
  if (!gpuAvailable()) SKIP("no Metal device");
  const std::string ldraw = bmtools::ldrawDir();
  if (ldraw.empty()) SKIP("no LDraw library found");
  std::string err;
  auto pathScene = PathScene::create(&err);
  if (!pathScene) SKIP("no compute ray tracing: " + err);
  auto tracer = PathTracer::create(&err);
  REQUIRE(tracer);

  const bool seams = std::getenv("BM_LIVE_SEAMS") != nullptr;
  const bool full1080 = !seams && std::getenv("BM_LIVE_1080") != nullptr;  // diagnostic: score at 1920x1080
  const int w = full1080 ? 1920 : 960, h = full1080 ? 1080 : 540;
  const double aspect = double(w) / h;
  const fs::path repo = fs::path(BM_FIXTURES).parent_path().parent_path().parent_path();
  const fs::path refRoot = repo / ".cache" / "tally_l0";
  const fs::path outRoot = repo / ".cache" / "live_score";
  fs::create_directories(outRoot);
  const bool motion = std::getenv("BM_LIVE_MOTION") != nullptr;
  const bool hd = std::getenv("BM_LIVE_HD") != nullptr;

  const ldraw::Library library(ldraw);
  ldraw::PartCache full(library, ldraw::PartCache::defaultDirectory());
  ldraw::FlattenOptions lowOpts;
  lowOpts.lowResPrimitives = true;
  ldraw::PartCache low(library, ldraw::PartCache::defaultDirectory().parent_path() / "parts-low", lowOpts);

  const char* sceneEnv = std::getenv("BM_LIVE_SCENES");
  for (const std::string& spec : splitList(seams ? "truck:wheel" : sceneEnv ? sceneEnv : "calib:0,glass:180,nutcracker,10030", ',')) {
    const std::vector<std::string> parts = splitList(spec, ':');
    const std::string name = parts[0];
    fs::path modelPath;
    int frame = -1;
    if (name == "calib" || name == "glass") modelPath = repo / "native/corpus/calib" / (name + ".ldr");
    else if (name == "nutcracker") modelPath = repo / "dist/data/omr/40425-1/40425-1.mpd", frame = 962;
    else if (name == "10030") modelPath = repo / "dist/data/omr/10030-1/10030-1.mpd";
    else if (name == "truck") modelPath = repo / "samples/5590_-_whirl_n_wheel_super_truck.mpd";  // black studs close up
    if (seams) REQUIRE(fs::exists(modelPath));
    if (modelPath.empty() || !fs::exists(modelPath)) {
      WARN("skipping " << spec);
      continue;
    }
    Model model = io::load(modelPath, library, &full);
    Rounding rounding;
    rounding.studLogos = std::getenv("BM_LIVE_LOGOS") != nullptr;  // diagnostic: the app's stud logos
    auto renderer = Renderer::create(model, full, low, rounding);
    REQUIRE(renderer);
    renderer->resize(w, h);
    const bool seated = name == "nutcracker" && parts.size() > 1 && parts[1] == "seated";
    if (frame >= 0) {
      bm::plan::Options planOpts;
      bm::plan::Style style = bm::plan::styleOf(modelPath);
      style.fps = 24.0;
      auto planned = bmtools::planModel(model, library, full, ldraw, planOpts, style, aspect);
      frame = seated ? planned.timeline.frames - 1 : std::min(frame, planned.timeline.frames - 1);
      renderer->setFrame(planned.plan, planned.timeline, frame);
    }
    MeshLibrary meshes(model, full, low, rounding);
    pathScene->prepare(renderer->scene(), meshes);

    const bool calibLike = name == "calib" || name == "glass";
    // BM_LIVE_NOLIGHTS: the white world alone, in the reference and in the real-time path tracer (diagnostic).
    const bool noLights = std::getenv("BM_LIVE_NOLIGHTS") != nullptr;
    if (noLights) setenv("BM_RTPT_NOLIGHTS", "1", 1);
    // BM_LIVE_SPLIT=n: one share of the picture in both renderers (BM_PT_SPLIT / BM_RTPT_SPLIT; diagnostic).
    const char* splitEnv = std::getenv("BM_LIVE_SPLIT");
    const std::string split = (splitEnv ? std::string("_split") + splitEnv : std::string()) + (std::getenv("BM_RTPT_NOCACHE") ? "_nocache" : "") +
                              (std::getenv("BM_LIVE_FULLDETAIL") ? "_full" : "") + (std::getenv("BM_RTPT_NOBOX") ? "_nobox" : "") + (std::getenv("BM_RTPT_BIGEPS") ? "_bigeps" : "") +
                              (std::getenv("BM_LIVE_1080") ? "_1080" : "") + (std::getenv("BM_LIVE_LOGOS") ? "_logos" : "") +
                              (std::getenv("BM_RTPT_GIFULL") ? "_gifull" : "") +
                            (std::getenv("BM_RTPT_GLASS_CACHEONLY") ? std::string("_co") + std::getenv("BM_RTPT_GLASS_CACHEONLY") : std::string()) +
                            (std::getenv("BM_RTPT_GLASS_MAXSTEPS") ? std::string("_ms") + std::getenv("BM_RTPT_GLASS_MAXSTEPS") : std::string()) +
                            (std::getenv("BM_RTPT_GLASS_PENDSLOTS") ? std::string("_pq") + std::getenv("BM_RTPT_GLASS_PENDSLOTS") : std::string()) +
                            (std::getenv("BM_RTPT_GLASS_PENDSTEPS") ? std::string("_pst") + std::getenv("BM_RTPT_GLASS_PENDSTEPS") : std::string()) +
                            (std::getenv("BM_RTPT_GLASS_PENDEXACT") ? std::string("_pe") + std::getenv("BM_RTPT_GLASS_PENDEXACT") : std::string()) +
                            (std::getenv("BM_RTPT_GLASS_RR") ? std::string("_rr") + std::getenv("BM_RTPT_GLASS_RR") : std::string()) +
                            (std::getenv("BM_RTPT_GLASS_STILLSLOTS") ? std::string("_ss") + std::getenv("BM_RTPT_GLASS_STILLSLOTS") : std::string()) +
                            (seams ? std::string("_seams") : motion ? std::string("_mv") : std::string()) +
                            (std::getenv("BM_LIVE_RUNTAG") ? std::string("_") + std::getenv("BM_LIVE_RUNTAG") : std::string());
    if (splitEnv) setenv("BM_PT_SPLIT", splitEnv, 1), setenv("BM_RTPT_SPLIT", splitEnv, 1);
    const std::string tag = (calibLike ? "az" + (parts.size() > 1 ? parts[1] : std::string("0")) : seated ? "seated" : (name == "truck" && parts.size() > 1) ? parts[1] : "main") +
                            (noLights ? std::string("_nolights") : std::string()) + split;
    OrbitCamera orbit = calibLike ? calibOrbit(std::atof(tag.c_str() + 2), aspect, renderer->scene().bounds)
                                  : OrbitCamera::fitted(renderer->scene().bounds, 0.6, aspect, 0.55, 0.48);
    if (name == "truck") orbit.distance *= (parts.size() > 1 && parts[1] == "close") ? 0.12 : 0.3;
    if (name == "truck" && parts.size() > 1 && parts[1] == "side") orbit.distance *= 0.1, orbit.elevation = 0.12;  // low, studs side-on  // the app's close view of the black plates
    if (name == "truck" && parts.size() > 1 && parts[1] == "wheel") {  // the trailer's rear wheels side-on (hub holes)
      const bm::Vec3 eye{-1500, -350, 378}, target{-320, -120, 378};
      const bm::Vec3 d = eye - target;
      orbit.target = target;
      orbit.distance = std::sqrt(d.x * d.x + d.y * d.y + d.z * d.z);
      orbit.elevation = std::asin(-d.y / orbit.distance);
      orbit.azimuth = std::atan2(-d.x, -d.z);
      orbit.fovY = 40.0 / 57.29578;
    }
    if (name == "truck" && parts.size() > 1 && parts[1] == "cockpit") {  // the helicopter's windshield over its black hood
      const bm::Vec3 eye{-10, -300, 350}, target{-290, -245, 470};
      const bm::Vec3 d = eye - target;
      orbit.target = target;
      orbit.distance = std::sqrt(d.x * d.x + d.y * d.y + d.z * d.z);
      orbit.elevation = std::asin(-d.y / orbit.distance);
      orbit.azimuth = std::atan2(-d.x, -d.z);
      orbit.fovY = 34.4 / 57.29578;
    }
    const Camera cam = orbit.camera(aspect, renderer->scene().bounds);
    { const bm::Vec3 e = orbit.eye(); std::printf("[live_score] eye %.3f,%.3f,%.3f target %.3f,%.3f,%.3f fov %.1f\n", e.x, e.y, e.z, orbit.target.x, orbit.target.y, orbit.target.z, orbit.fovY * 57.29578); }
    const fs::path dir = outRoot / (name + "_" + tag);
    fs::create_directories(dir);

    if (seams) {
      ScopedSeamTraceScale traceScale;
      FrameOptions live;
      live.edges = std::getenv("BM_LIVE_EDGES") != nullptr;
      live.mapTrianglesPerFrame = 0;
      live.realtimePathTrace = true;
      if (std::getenv("BM_LIVE_FULLDETAIL")) live.forceDetail = 0;
      live.pathMaxSamples = 256;
      for (int i = 0; i < 64; ++i) REQUIRE(renderer->draw(cam, live).submitted);
      double orbitGpuMs = 0.0;
      for (int i = 0; i < 32; ++i) {
        orbit.azimuth += 0.5 * M_PI / 180;
        const FrameStats stats = renderer->draw(orbit.camera(aspect, renderer->scene().bounds), live);
        REQUIRE(stats.submitted);
        REQUIRE(stats.pathSamples == 1);
        orbitGpuMs += stats.gpuMs > 0.0 ? stats.gpuMs : renderer->lastGpuMs();
      }
      const Camera stopCam = orbit.camera(aspect, renderer->scene().bounds);
      std::vector<std::pair<std::string, Image>> captures;
      captures.emplace_back("move_f32", renderer->readback());
      int held = 0;
      for (const int checkpoint : {1, 4, 5, 16, 64}) {
        for (; held < checkpoint; ++held) REQUIRE(renderer->draw(stopCam, live).submitted);
        captures.emplace_back("stop_f" + std::to_string(checkpoint), renderer->readback());
      }

      PathOptions po;
      po.width = w;
      po.height = h;
      po.samples = 256;
      po.seed = 0x50020;
      const PathImage path = tracer->render(*pathScene, stopCam, po);
      REQUIRE(savePath(path, dir / "move_f32_ref"));
      const Image reference = toImage(path);
      FrameOptions plain;
      plain.edges = plain.shadows = plain.ambientOcclusion = plain.floor = false;
      REQUIRE(renderer->draw(stopCam, plain).submitted);
      const Image mask = renderer->readback();
      REQUIRE(writePng(mask, dir / "move_f32_mask.png"));
      for (const auto& [key, image] : captures) {
        REQUIRE(writePng(image, dir / (key + ".png")));
        checkDarkChassisSeams(key, image, reference, mask);
      }
      std::printf("[rtpt_seams] 32-frame orbit GPU average %.2f ms\n", orbitGpuMs / 32.0);
      continue;
    }
    const fs::path refDir = refRoot / (name + "_" + tag);
    std::printf("[live_score] %s %s %dx%d (reference %s)\n", name.c_str(), tag.c_str(), w, h,
                fs::exists(refDir / "pt1024.h16") ? "cached" : "missing");
    for (const char* f : {"pt1024.png", "pt1024.h16", "pt64.png", "pt64.h16", "mask.png"})
      if (!noLights && !splitEnv && fs::exists(refDir / f)) fs::copy_file(refDir / f, dir / f, fs::copy_options::overwrite_existing);
    if (!fs::exists(dir / "pt1024.h16")) {  // no TALLY view for it: render the reference here
      PathOptions po;
      po.width = w, po.height = h;
      po.samples = 1024, po.seed = 0xA11CE;
      po.lights = !noLights;
      REQUIRE(savePath(tracer->render(*pathScene, cam, po), dir / "pt1024"));
      po.samples = 64, po.seed = 0x5EED64;
      REQUIRE(savePath(tracer->render(*pathScene, cam, po), dir / "pt64"));
      FrameOptions plain;
      plain.edges = plain.shadows = plain.ambientOcclusion = plain.floor = false;
      renderer->draw(cam, plain);
      writePng(renderer->readback(), dir / "mask.png");
    }

    if (const char* olEnv = std::getenv("BM_LIVE_OL")) {
      // RTPT-OL check: settle 64 frames, orbit BM_LIVE_OL degrees a frame with the orbit GI lock off / on, saving the frame
      // at each BM_LIVE_OL_FRAMES checkpoint, then the converged reference, its noise floor and the mask there.
      const double deg = std::atof(olEnv);
      const bool follow = std::getenv("BM_LIVE_OL_FOLLOW") != nullptr;
      const char* fl = std::getenv("BM_LIVE_OL_FRAMES");
      std::vector<int> checks;
      for (const std::string& f : splitList(fl ? fl : "8,32,96", ',')) checks.push_back(std::atoi(f.c_str()));
      FrameOptions plainO;
      plainO.mapTrianglesPerFrame = 0;
      FrameOptions o = plainO;
      o.realtimePathTrace = true, o.pathMaxSamples = 256, o.lightsFollowCamera = follow;
      const std::string root = std::string("ol_") + olEnv + (follow ? "_follow" : "");
      // Variants: off, off2 (timing noise), on. BM_LIVE_OL_HOLD: hold the last pose that many frames and save store_ol_<v>_hold.
      const char* varEnv = std::getenv("BM_LIVE_OL_VARIANTS");
      const int hold = std::getenv("BM_LIVE_OL_HOLD") ? std::atoi(std::getenv("BM_LIVE_OL_HOLD")) : 0;
      for (const std::string& var : splitList(varEnv ? varEnv : "off,off2,on", ',')) {
        const char* v = var.c_str();
        if (var.rfind("off", 0) == 0) unsetenv("BM_RTPT_ORBITLOCK"); else setenv("BM_RTPT_ORBITLOCK", "1", 1);
        renderer->draw(cam, plainO);
        for (int i = 0; i < 64; i++) renderer->draw(cam, o);
        OrbitCamera t = orbit;
        std::vector<double> ms;
        int done = 0;
        for (int check : checks) {
          for (; done < check; done++) {
            t.azimuth += deg * M_PI / 180.0;
            const FrameStats s = renderer->draw(t.camera(aspect, renderer->scene().bounds), o);
            ms.push_back(s.gpuMs > 0 ? s.gpuMs : renderer->lastGpuMs());
          }
          const fs::path sub = dir / (root + "_t" + std::to_string(check));
          fs::create_directories(sub);
          writePng(renderer->readback(), sub / ("store_ol_" + var + ".png"));
        }
        if (hold > 0) {
          const Camera hc = t.camera(aspect, renderer->scene().bounds);
          for (int i = 0; i < hold; i++) renderer->draw(hc, o);
          writePng(renderer->readback(), dir / (root + "_t" + std::to_string(checks.back())) / ("store_ol_" + var + "_hold.png"));
        }
        std::vector<double> sorted = ms;
        std::sort(sorted.begin(), sorted.end());
        double mean = 0;
        for (double m : ms) mean += m;
        std::printf("[ol] %s %s %s: orbit %zu frames, GPU ms mean %.2f p50 %.2f (frames 9+: ", name.c_str(), root.c_str(), v, ms.size(), mean / ms.size(), sorted[sorted.size() / 2]);
        double late = 0;
        for (size_t i = 8; i < ms.size(); i++) late += ms[i];
        std::printf("%.2f)\n", late / std::max<size_t>(1, ms.size() - 8));
        std::fflush(stdout);
      }
      unsetenv("BM_RTPT_ORBITLOCK");
      OrbitCamera t = orbit;
      int done = 0;
      PathOptions po;
      po.width = w, po.height = h, po.lights = !noLights, po.lightsFollowCamera = follow;
      for (int check : checks) {
        for (; done < check; done++) t.azimuth += deg * M_PI / 180.0;
        const Camera c = t.camera(aspect, renderer->scene().bounds);
        const fs::path sub = dir / (root + "_t" + std::to_string(check));
        po.samples = 1024, po.seed = 0xA11CE;
        REQUIRE(savePath(tracer->render(*pathScene, c, po), sub / "pt1024"));
        po.seed = 0xB0B;
        REQUIRE(savePath(tracer->render(*pathScene, c, po), sub / "store_pt1024b"));
        po.samples = 64, po.seed = 0x5EED64;
        REQUIRE(savePath(tracer->render(*pathScene, c, po), sub / "pt64"));
        renderer->draw(c, plainO);
        FrameOptions plain;
        plain.edges = plain.shadows = plain.ambientOcclusion = plain.floor = false;
        renderer->draw(c, plain);
        writePng(renderer->readback(), sub / "mask.png");
        std::printf("[ol] %s refs t%d done\n", name.c_str(), check);
        std::fflush(stdout);
      }
      continue;
    }
    if (const char* exp = std::getenv("BM_LIVE_STORE_EXP")) {
      // Foundation test 3b (live store): production cells (BM_LIVE_STORE_BASE LDU near, about BM_LIVE_STORE_PX pixels at
      // 1200 rows far). q1: least samples a record that keeps quality (BM_LIVE_STORE_CAPS); q2: cold start of the live
      // update (BM_LIVE_STORE_CAP, BM_LIVE_STORE_STRIDE, BM_LIVE_STORE_FRAMES checkpoints); q3: lag while the camera and
      // its lights turn BM_LIVE_STORE_DEG degrees a frame, scored against a converged reference at the same pose.
      const std::string e = exp, base = std::getenv("BM_LIVE_STORE_BASE") ? std::getenv("BM_LIVE_STORE_BASE") : "1",
                        px = std::getenv("BM_LIVE_STORE_PX") ? std::getenv("BM_LIVE_STORE_PX") : "2";
      auto storeEnv = [&](const std::string& mode, const std::string& cap) {
        setenv("BM_PT_STORE", (mode + ":" + base + ":" + cap + ":" + px).c_str(), 1);
      };
      auto secs = [](auto t0) { return std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count(); };
      PathOptions po;
      po.width = w, po.height = h, po.lights = !noLights;
      if (e == "q1") {
        unsetenv("BM_PT_STORE");
        po.samples = 1024, po.seed = 0xB0B;
        if (!fs::exists(dir / "store_pt1024b.png")) REQUIRE(savePath(tracer->render(*pathScene, cam, po), dir / "store_pt1024b"));
        const char* caps = std::getenv("BM_LIVE_STORE_CAPS");
        for (const std::string& cap : splitList(caps ? caps : "0,8,16,32,64,128,256", ',')) {
          storeEnv("build", cap);
          po.samples = std::getenv("BM_LIVE_STORE_SPP") ? std::atoi(std::getenv("BM_LIVE_STORE_SPP")) : 2048, po.seed = 0xC0FFEE;
          tracer->render(*pathScene, cam, po);
          storeEnv("read", cap);
          po.samples = 1024, po.seed = 0xB0B;
          REQUIRE(savePath(tracer->render(*pathScene, cam, po), dir / ("store_q1_cap" + cap)));
          std::printf("[store] q1 %s cap %s done\n", name.c_str(), cap.c_str());
          std::fflush(stdout);
        }
      } else if (e == "q2" || e == "q3") {
        const std::string cap = std::getenv("BM_LIVE_STORE_CAP") ? std::getenv("BM_LIVE_STORE_CAP") : "32";
        const char* stride = std::getenv("BM_LIVE_STORE_STRIDE");
        const double deg = std::getenv("BM_LIVE_STORE_DEG") ? std::atof(std::getenv("BM_LIVE_STORE_DEG")) : 0.0;
        const int warm = std::getenv("BM_LIVE_STORE_WARM") ? std::atoi(std::getenv("BM_LIVE_STORE_WARM")) : 0;
        const char* frameList = std::getenv("BM_LIVE_STORE_FRAMES");
        std::vector<int> checks;
        for (const std::string& f : splitList(frameList ? frameList : "15,30,60,120,240,480", ',')) checks.push_back(std::atoi(f.c_str()));
        po.lightsFollowCamera = (e == "q3");
        setenv("BM_PT_STORE", "clear", 1);
        tracer->render(*pathScene, cam, po);
        setenv("BM_PT_STORE_QUIET", "1", 1);
        OrbitCamera turning = orbit;
        double buildMs = 0;
        int frame = 0;
        auto update = [&](const Camera& c) {
          storeEnv("update", cap);
          if (stride) setenv("BM_PT_STORE_STRIDE", stride, 1);
          po.samples = 1, po.seed = 0x5EED00ull + static_cast<uint64_t>(frame);
          tracer->render(*pathScene, c, po);
          unsetenv("BM_PT_STORE_STRIDE");
          buildMs += pathTracerLastGpuMs();
          frame++;
        };
        // q3: the store first settles at the start pose (lights following), then the camera turns.
        for (int i = 0; i < warm; i++) update(turning.camera(aspect, renderer->scene().bounds));
        if (warm) std::printf("[store] %s warm %d frames, %.1f GPU ms each\n", e.c_str(), warm, buildMs / warm);
        const double warmMs = buildMs;
        int done = 0;
        for (int check : checks) {
          for (; done < check; done++) {
            turning.azimuth += deg * M_PI / 180.0;
            update(turning.camera(aspect, renderer->scene().bounds));
          }
          const Camera c = turning.camera(aspect, renderer->scene().bounds);
          const fs::path sub = (e == "q2") ? dir : dir / ("q3_" + std::string(std::getenv("BM_LIVE_STORE_DEG") ? std::getenv("BM_LIVE_STORE_DEG") : "0") + "_t" + std::to_string(check));
          fs::create_directories(sub);
          unsetenv("BM_PT_STORE_QUIET");
          storeEnv("read", cap);
          po.samples = 1024, po.seed = 0xB0B;
          auto t0 = std::chrono::steady_clock::now();
          REQUIRE(savePath(tracer->render(*pathScene, c, po), sub / (e == "q2" ? "store_q2_f" + std::to_string(check) : std::string("store_read"))));
          setenv("BM_PT_STORE_QUIET", "1", 1);
          std::printf("[store] %s frame %d: update %.2f GPU ms a frame (%.0f ms in all), read %.1f s\n", e.c_str(), check,
                      (buildMs - warmMs) / std::max(1, done), buildMs, secs(t0));
          if (e == "q3") {  // the converged reference and its noise floor at this pose, and the brick mask
            unsetenv("BM_PT_STORE");
            po.samples = 1024, po.seed = 0xA11CE;
            REQUIRE(savePath(tracer->render(*pathScene, c, po), sub / "pt1024"));
            po.seed = 0xB0B;
            REQUIRE(savePath(tracer->render(*pathScene, c, po), sub / "store_pt1024b"));
            po.samples = 64, po.seed = 0x5EED64;
            REQUIRE(savePath(tracer->render(*pathScene, c, po), sub / "pt64"));
            FrameOptions plain;
            plain.edges = plain.shadows = plain.ambientOcclusion = plain.floor = false;
            renderer->draw(c, plain);
            writePng(renderer->readback(), sub / "mask.png");
          }
          std::fflush(stdout);
        }
        unsetenv("BM_PT_STORE_QUIET");
      }
      unsetenv("BM_PT_STORE");
      continue;
    }
    if (const char* cells = std::getenv("BM_LIVE_STORE")) {
      // Foundation test 3: an ideal light store. Built from BM_LIVE_STORE_SPP paths a pixel, read by a 1024-sample
      // render (lamps exact, the path ends at its first matt vertex); store_pt1024b is the noise floor.
      PathOptions po;
      po.width = w, po.height = h, po.lights = !noLights;
      const int buildSpp = std::getenv("BM_LIVE_STORE_SPP") ? std::atoi(std::getenv("BM_LIVE_STORE_SPP")) : 2048;
      unsetenv("BM_PT_STORE");
      po.samples = 1024, po.seed = 0xB0B;
      auto t0 = std::chrono::steady_clock::now();
      if (!fs::exists(dir / "store_pt1024b.png")) REQUIRE(savePath(tracer->render(*pathScene, cam, po), dir / "store_pt1024b"));
      std::printf("[store] pt1024b %.1f s\n", std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count());
      for (const std::string& c : splitList(cells, ',')) {
        setenv("BM_PT_STORE", ("build:" + c).c_str(), 1);
        po.samples = buildSpp, po.seed = 0xC0FFEE;
        t0 = std::chrono::steady_clock::now();
        tracer->render(*pathScene, cam, po);
        std::printf("[store] build %s %.1f s\n", c.c_str(), std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count());
        for (const char* mode : {"read", "readsky"}) {
          setenv("BM_PT_STORE", (std::string(mode) + ":" + c).c_str(), 1);
          po.samples = 1024, po.seed = 0xB0B;
          t0 = std::chrono::steady_clock::now();
          REQUIRE(savePath(tracer->render(*pathScene, cam, po), dir / ("store_" + std::string(mode) + "_" + c)));
          std::printf("[store] %s %s %.1f s\n", mode, c.c_str(), std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count());
        }
      }
      unsetenv("BM_PT_STORE");
      continue;
    }

    std::FILE* meta = std::fopen((dir / "meta.json").c_str(), "w");
    REQUIRE(meta);
    std::fprintf(meta, "{\"scene\":\"%s\",\"view\":\"%s\",\"width\":%d,\"height\":%d,\"modes\":{", name.c_str(), tag.c_str(), w, h);
    bool firstRow = true;
    auto row = [&](const std::string& key, const Timed& t, int frames) {
      writePng(renderer->readback(), dir / (key + ".png"));
      std::fprintf(meta, "%s\"%s\":{\"gpu_ms\":%.2f,\"frames\":%d,\"samples\":%u}", firstRow ? "" : ",", key.c_str(), t.meanGpuMs, frames,
                   t.last.pathSamples);
      firstRow = false;
      std::printf("[live_score]   %-14s %3d frames, %7.2f ms/frame, %u samples\n", key.c_str(), frames, t.meanGpuMs, t.last.pathSamples);
    };

    // Raster modes, without outlines (the path tracer draws none). Temporal ones settle for 64 frames.
    FrameOptions base;
    base.edges = std::getenv("BM_LIVE_EDGES") != nullptr;  // diagnostic: the app's outlines over the picture
    base.mapTrianglesPerFrame = 0;
    struct Mode {
      const char* key;
      void (*set)(FrameOptions&);
      int frames;
    };
    const Mode modes[] = {
        {"raster", [](FrameOptions&) {}, 4},
        {"studio", [](FrameOptions& o) { o.studioLook = true; }, 16},
        {"ssgi", [](FrameOptions& o) { o.screenSpaceGi = true; }, 64},
        {"hybrid", [](FrameOptions& o) { o.hybridRt = true; }, 64},
        {"neural", [](FrameOptions& o) { o.neuralShader = true; }, 16},
        {"worldgi", [](FrameOptions& o) { o.worldGi = true; }, 4},
    };
    for (const Mode& m : modes) {
      if (noLights || splitEnv) break;
      FrameOptions o = base;
      m.set(o);
      row(m.key, drawFrames(*renderer, cam, o, m.frames), m.frames);
    }

    // The real-time path tracer at rest: frames 1, 4, 16, 64, 256 of one accumulation.
    FrameOptions rt = base;
    rt.realtimePathTrace = true;
    if (std::getenv("BM_LIVE_FULLDETAIL")) rt.forceDetail = 0;  // diagnostic: the G-buffer at the traced detail
    const bool longRun = std::getenv("BM_LIVE_LONG") != nullptr;
    rt.pathMaxSamples = longRun ? 4096 : 256;
    drawFrames(*renderer, orbit.camera(aspect, renderer->scene().bounds), base, 1);  // a different mode in between resets history
    int done = 0;
    double rtSum = 0;
    std::string intervals;
    std::vector<int> stops = {1, 4, 16, 64, 256};
    if (longRun) stops.push_back(1024), stops.push_back(4096);
    for (int stop : stops) {
      Timed t;
      const int from = done;
      double gpu = 0;
      const auto t0 = std::chrono::steady_clock::now();
      for (; done < stop; done++) {
        t.last = renderer->draw(cam, rt);
        gpu += t.last.gpuMs > 0 ? t.last.gpuMs : renderer->lastGpuMs();
      }
      const double wall = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
      rtSum += gpu;
      t.meanGpuMs = rtSum / done;
      intervals += (intervals.empty() ? "" : ",") + std::string("{\"from\":") + std::to_string(from + 1) + ",\"to\":" + std::to_string(stop) +
                   ",\"gpu_ms\":" + std::to_string(gpu / (stop - from)) + ",\"wall_ms\":" + std::to_string(wall / (stop - from)) + "}";
      std::printf("[live_score]   rtpt frames %d-%d: %.2f ms GPU, %.2f ms wall a frame\n", from + 1, stop, gpu / (stop - from), wall / (stop - from));
      row("rtpt_f" + std::to_string(stop), t, stop);
      if (stop == 1) std::printf("[live_score]   detail full %u low %u box %u\n", t.last.byDetail[0], t.last.byDetail[1], t.last.byDetail[2]);
    }
    std::fprintf(meta, ",\"rtpt_intervals\":[%s]", intervals.c_str());
    // The progressive path tracer (bmexport's, with OIDN): 2 samples a frame.
    FrameOptions pt = base;
    pt.pathTraced = true;
    pt.pathMaxSamples = 128;
    drawFrames(*renderer, cam, base, 1);
    done = 0;
    double ptSum = 0;
    for (int stop : {1, 16, 64}) {
      if (noLights || splitEnv) break;
      Timed t;
      for (; done < stop; done++) {
        t.last = renderer->draw(cam, pt);
        ptSum += t.last.gpuMs > 0 ? t.last.gpuMs : renderer->lastGpuMs();
      }
      t.meanGpuMs = ptSum / done;
      row("ptlive_f" + std::to_string(stop), t, stop);
    }

    if (std::getenv("BM_LIVE_DENOISE")) {
      for (int spp : {32, 128}) {
        PathOptions po;
        po.width = w, po.height = h, po.samples = spp, po.seed = 0xD0 + spp;
        const auto t0 = std::chrono::steady_clock::now();
        PathImage img = tracer->render(*pathScene, cam, po);
        const double traceMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
        REQUIRE(savePath(img, dir / ("pt" + std::to_string(spp) + "_raw")));
        std::string derr;
        const auto t1 = std::chrono::steady_clock::now();
        const bool ok = denoise(img, DenoiseDevice::Metal, &derr);
        const double dnMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t1).count();
        INFO(derr);
        REQUIRE(ok);
        REQUIRE(savePath(img, dir / ("pt" + std::to_string(spp) + "_oidn")));
        std::fprintf(meta, ",\"pt%d_raw\":{\"gpu_ms\":%.1f},\"pt%d_oidn\":{\"gpu_ms\":%.1f}", spp, traceMs, spp, traceMs + dnMs);
        std::printf("[live_score]   pt%d trace %.0f ms, OIDN (Metal) %.0f ms\n", spp, traceMs, dnMs);
      }
    }

    // Moving: settle 64 frames, orbit 0.5 degrees a frame for 32 frames (saved at 8, 16, 32 with a
    // PT256 reference at each pose), then stop and keep drawing (saved 1, 4, 16 frames after).
    if (motion) {
      drawFrames(*renderer, cam, base, 1);
      for (int i = 0; i < 64; i++) renderer->draw(cam, rt);
      OrbitCamera o = orbit;
      double mvSum = 0;
      PathOptions po;
      po.width = w, po.height = h, po.samples = 256;
      auto keyFrame = [&](const std::string& key, const Camera& c, uint64_t seed, bool newRef) {
        writePng(renderer->readback(), dir / (key + ".png"));
        if (newRef) {
          po.seed = seed;
          REQUIRE(savePath(tracer->render(*pathScene, c, po), dir / (key + "_ref")));
          FrameOptions plain;
          plain.edges = plain.shadows = plain.ambientOcclusion = plain.floor = false;
          renderer->draw(c, plain);
          writePng(renderer->readback(), dir / (key + "_mask.png"));
        }
      };
      // The reference and mask draws reset the live history, so each saved moving frame is drawn
      // after a fresh run-up of the same orbit: frames 1..k from the settled start.
      for (int k : {8, 16, 32}) {
        drawFrames(*renderer, cam, base, 1);
        for (int i = 0; i < 64; i++) renderer->draw(cam, rt);
        o = orbit;
        for (int i = 1; i <= k; i++) {
          o.azimuth += 0.5 * M_PI / 180;
          const FrameStats s = renderer->draw(o.camera(aspect, renderer->scene().bounds), rt);
          mvSum += s.gpuMs > 0 ? s.gpuMs : renderer->lastGpuMs();
        }
        keyFrame("move_f" + std::to_string(k), o.camera(aspect, renderer->scene().bounds), 0x50000 + k, true);
      }
      // Stopped after the 32-frame orbit: same pose as move_f32 (its reference and mask apply).
      drawFrames(*renderer, cam, base, 1);
      for (int i = 0; i < 64; i++) renderer->draw(cam, rt);
      o = orbit;
      for (int i = 1; i <= 32; i++) {
        o.azimuth += 0.5 * M_PI / 180;
        renderer->draw(o.camera(aspect, renderer->scene().bounds), rt);
      }
      const Camera stopCam = o.camera(aspect, renderer->scene().bounds);
      int after = 0;
      for (int k : {1, 4, 16}) {
        for (; after < k; after++) renderer->draw(stopCam, rt);
        keyFrame("stop_f" + std::to_string(k), stopCam, 0, false);
      }
      std::fprintf(meta, ",\"move\":{\"gpu_ms\":%.2f,\"step_deg\":0.5}", mvSum / (8 + 16 + 32));
    }

    // 1080p frame time of the real-time path tracer and the raster look (same view, 32 frames).
    if (hd) {
      renderer->resize(1920, 1080);
      const Camera hdCam = orbit.camera(16.0 / 9.0, renderer->scene().bounds);
      drawFrames(*renderer, hdCam, base, 1);
      const Timed r1 = drawFrames(*renderer, hdCam, rt, 32);
      const Timed r2 = drawFrames(*renderer, hdCam, base, 8);
      std::fprintf(meta, ",\"hd_rtpt\":{\"gpu_ms\":%.2f},\"hd_raster\":{\"gpu_ms\":%.2f}", r1.meanGpuMs, r2.meanGpuMs);
      std::printf("[live_score]   1080p rtpt %.2f ms/frame, raster %.2f ms/frame\n", r1.meanGpuMs, r2.meanGpuMs);
      renderer->resize(w, h);
    }
    std::fprintf(meta, "}}\n");
    std::fclose(meta);
  }
}
