#include <catch2/catch_test_macros.hpp>
#include <algorithm>
#include <cmath>
#include <array>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>
#include <unistd.h>
#include "bmr/device.h"
#include "bmr/world_renderer.h"

namespace {

struct TempHdr {
  enum class Pattern { Directional, Black, Uniform };
  std::filesystem::path path = std::filesystem::temp_directory_path() /
                               ("bmr_world_gi_" + std::to_string(::getpid()) + ".hdr");

  ~TempHdr() {
    std::error_code error;
    std::filesystem::remove(path, error);
  }

  void write(Pattern pattern = Pattern::Directional) const {
    std::ofstream out(path, std::ios::binary);
    REQUIRE(out);
    constexpr int width = 64, height = 32;
    out << "#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y " << height << " +X " << width << '\n';
    for (int y = 0; y < height; ++y) {
      for (int x = 0; x < width; ++x) {
        // Red lies on the +X hemisphere of the lat-long map and blue on -X.
        const bool red = x >= width / 4 && x < 3 * width / 4;
        std::array<uint8_t, 4> rgbe{};
        if (pattern == Pattern::Uniform) rgbe = {128, 128, 128, 129};
        if (pattern == Pattern::Directional) rgbe = red ? std::array<uint8_t, 4>{128, 0, 0, 129}
                                                       : std::array<uint8_t, 4>{0, 0, 128, 129};
        out.write(reinterpret_cast<const char*>(rgbe.data()), rgbe.size());
      }
    }
    out.close();
    REQUIRE(out);
  }
};

bmr::WorldMesh quad(const std::array<bm::Vec3, 4>& corners, bm::Vec3 normal) {
  bmr::WorldMesh mesh;
  const bm::Vec3 tangent = bm::normalized(corners[1] - corners[0]);
  for (const bm::Vec3& p : corners) {
    mesh.vertices.push_back({{float(p.x), float(p.y), float(p.z)},
                             {float(normal.x), float(normal.y), float(normal.z)}, {},
                             {float(tangent.x), float(tangent.y), float(tangent.z), 1.0f}});
    mesh.bounds.grow(p);
  }
  mesh.indices = {0, 1, 2, 0, 2, 3};
  return mesh;
}

bmr::WorldMesh panel(double left, double right, double z, int material) {
  auto mesh = quad({{{left, -64, z}, {right, -64, z}, {right, 64, z}, {left, 64, z}}}, {0, 0, 1});
  mesh.material = material;
  return mesh;
}

std::array<double, 3> samplePatch(const bmr::Image& image, int x) {
  std::array<double, 3> mean{};
  constexpr int radius = 8;
  for (int j = image.height / 2 - radius; j < image.height / 2 + radius; ++j) {
    for (int i = x - radius; i < x + radius; ++i) {
      const uint8_t* pixel = image.at(i, j);
      for (size_t c = 0; c < mean.size(); ++c) mean[c] += pixel[c];
    }
  }
  for (double& channel : mean) channel /= 4 * radius * radius;
  return mean;
}

}  // namespace

TEST_CASE("World camera pan keeps a one-pixel surface lit on every frame", "[gpu][frame][world][world_motion]") {
  if (!bmr::gpuAvailable()) SKIP("no Metal device");
  int magnification = 1;
  SECTION("native") {}
  SECTION("upscaled") { magnification = 2; }

  // Both green panels see the same constant sky. The thin panel stays on the
  // opposite parity to the old checkerboard for the entire one-pixel/frame pan.
  bmr::WorldAsset asset;
  asset.materials.resize(2);
  for (int c = 0; c < 3; ++c) {
    asset.materials[0].baseColor[c] = (c == 1) ? 0.5f : 0.0f;
    asset.materials[1].baseColor[c] = 0.0f;
  }
  asset.meshes = {panel(1, 2, 0, 0), panel(-32, -16, 0, 0), panel(-100, 100, -16, 1)};
  asset.instances = {{0}, {1}, {2}};
  asset.bounds = {{-100, -64, -16}, {100, 64, 0}};
  std::string error;
  auto renderer = bmr::WorldRenderer::create(asset, &error);
  INFO(error);
  REQUIRE(renderer);
  TempHdr env;
  env.write(TempHdr::Pattern::Uniform);
  REQUIRE(renderer->loadEnvironmentHdr(env.path));
  renderer->resize(128 * magnification, 96 * magnification);

  bmr::WorldFrameOptions options;
  options.renderScale = 1.0f / magnification;
  options.curve = bmr::WorldFrameOptions::Curve::Standard;
  options.sunIntensity = 0;
  options.skyIntensity = options.exposure = 1;
  options.reflections = options.lightBounce = false;
  bmr::Camera camera;
  camera.up = {0, 1, 0};
  camera.orthoHalfHeight = 48;
  for (int frame = 0; frame < 8; ++frame) {
    camera.eye = {double(frame), 0, 500};
    camera.target = {double(frame), 0, 0};
    REQUIRE(renderer->draw(camera, options).submitted);
    const auto image = renderer->readback();
    REQUIRE_FALSE(image.empty());
    int x = (65 - frame) * magnification, y = 48 * magnification;
    int green = 0;
    for (int i = 0; i < magnification; ++i) green = std::max(green, int(image.at(x + i, y)[1]));
    int reference = image.at((40 - frame) * magnification, y)[1];
    CAPTURE(frame, green, reference);
    REQUIRE(reference > 100);
    CHECK(green > 0.75 * reference);
  }
}

TEST_CASE("World camera pan rejects foreground color on a newly revealed wall", "[gpu][frame][world][world_motion]") {
  if (!bmr::gpuAvailable()) SKIP("no Metal device");
  int magnification = 1;
  SECTION("native") {}
  SECTION("upscaled") { magnification = 2; }

  bmr::WorldAsset asset;
  asset.materials.resize(2);
  for (auto& m : asset.materials) m.baseColor[0] = m.baseColor[1] = m.baseColor[2] = 0.0f;
  asset.materials[0].emissive[1] = asset.materials[1].emissive[0] = 0.7f;
  asset.meshes = {panel(-30, 0, 4, 0), panel(-30, 30, -12, 1)};
  asset.instances = {{0}, {1}};
  asset.bounds = {{-30, -64, -12}, {30, 64, 4}};
  bmr::WorldFrameOptions options;
  options.renderScale = 1.0f / magnification;
  options.exposure = 1;
  options.curve = bmr::WorldFrameOptions::Curve::Standard;
  bmr::Camera camera;
  camera.up = {0, 1, 0};
  camera.fovY = 2 * std::atan(0.5);

  // Reset only the reference renderer's history. Both renders see the same
  // current-frame jitter and deterministic emissive colors.
  auto renderPan = [&](bool reset) {
    std::string error;
    auto renderer = bmr::WorldRenderer::create(asset, &error);
    INFO(error);
    REQUIRE(renderer);
    renderer->resize(128 * magnification, 96 * magnification);
    camera.eye = {0, 0, 12};
    camera.target = {0, 0, 0};
    REQUIRE(renderer->draw(camera, options).submitted);
    if (reset) renderer->resetHistory();
    camera.eye.x = camera.target.x = 0.5;
    REQUIRE(renderer->draw(camera, options).submitted);
    return renderer->readback();
  };
  const auto moving = renderPan(false), fresh = renderPan(true);
  REQUIRE_FALSE(moving.empty());
  REQUIRE_FALSE(fresh.empty());
  // At trace resolution the near edge moves from x=64 to 58. The far wall moves two pixels.
  int y = 48 * magnification;
  for (int x = 58 * magnification; x < 61 * magnification; ++x) {
    CAPTURE(x);
    REQUIRE(fresh.at(x, y)[0] > 100);
    for (int c = 0; c < 3; ++c) CHECK(std::abs(int(moving.at(x, y)[c]) - int(fresh.at(x, y)[c])) <= 3);
  }
}

TEST_CASE("World HDR diffuse follows the visible hemisphere and drops cached light when the HDR changes", "[gpu][frame][world]") {
  if (!bmr::gpuAvailable()) SKIP("no Metal device");
  if (const char* fis = std::getenv("BM_WR_ENV_FIS"); fis && (std::atoi(fis) & 4) == 0) {
    SKIP("physical HDR diffuse disabled");
  }

  bmr::WorldAsset asset;
  bmr::WorldMaterial matte;
  matte.doubleSided = true;
  asset.materials = {matte};
  asset.meshes = {
      quad({{{-4, 0, 4}, {4, 0, 4}, {4, 0, -4}, {-4, 0, -4}}}, {0, 1, 0}),
      quad({{{0, 0, -20}, {0, 20, -20}, {0, 20, 20}, {0, 0, 20}}}, {1, 0, 0}),
  };
  asset.instances = {{0}, {1}};
  asset.bounds = {{-4, 0, -20}, {4, 20, 20}};
  std::string error;
  auto renderer = bmr::WorldRenderer::create(asset, &error);
  INFO(error);
  REQUIRE(renderer);
  TempHdr env;
  env.write();
  REQUIRE(renderer->loadEnvironmentHdr(env.path));

  constexpr int width = 160, height = 120;
  renderer->resize(width, height);
  bmr::Camera camera;
  camera.eye = {0, 2.5, 2};
  camera.target = {0, 0, 0};
  camera.up = {0, 1, 0};
  bmr::WorldFrameOptions options;
  options.sunIntensity = 0.0f;
  options.skyIntensity = 1.0f;
  options.reflections = false;
  options.lightBounce = false;
  for (int frame = 0; frame < 32; ++frame) REQUIRE(renderer->draw(camera, options).submitted);
  const bmr::Image directional = renderer->readback();
  REQUIRE_FALSE(directional.empty());
  REQUIRE(directional.width == width);
  REQUIRE(directional.height == height);
  const auto left = samplePatch(directional, width / 3);
  const auto right = samplePatch(directional, 2 * width / 3);
  INFO("left red/blue " << left[0] << '/' << left[2] << ", right red/blue " << right[0] << '/' << right[2]);
  CHECK(left[2] > left[0] + 35.0);
  CHECK(right[0] > right[2] + 35.0);

  options.lightBounce = true;
  for (int frame = 0; frame < 24; ++frame) REQUIRE(renderer->draw(camera, options).submitted);
  env.write(TempHdr::Pattern::Black);
  REQUIRE(renderer->loadEnvironmentHdr(env.path));
  REQUIRE(renderer->draw(camera, options).submitted);
  const bmr::Image dark = renderer->readback();
  REQUIRE_FALSE(dark.empty());
  REQUIRE(dark.width == width);
  REQUIRE(dark.height == height);
  for (const int x : {width / 3, 2 * width / 3}) {
    const auto patch = samplePatch(dark, x);
    CHECK(*std::max_element(patch.begin(), patch.end()) < 2.0);
  }
}

TEST_CASE("World rays keep contact shadows through layered cutouts", "[gpu][frame][world]") {
  if (!bmr::gpuAvailable()) SKIP("no Metal device");

  bmr::WorldAsset asset;
  asset.materials.resize(3);
  asset.materials[1].alphaMode = bmr::WorldAlphaMode::Mask;
  asset.materials[2].alphaMode = bmr::WorldAlphaMode::Mask;
  asset.materials[2].baseColor[3] = 0.0f;
  asset.meshes.push_back(quad({{{-0.1, 0, 0.1}, {0.1, 0, 0.1}, {0.1, 0, -0.1}, {-0.1, 0, -0.1}}}, {0, 1, 0}));
  asset.bounds = {{-0.1, 0, -0.1}, {0.1, 0.012, 0.1}};
  auto addCard = [&](double x, int material) {
    asset.meshes.push_back(quad({{{x, 0, -0.1}, {x, 0.012, -0.1}, {x, 0.012, 0.1}, {x, 0, 0.1}}}, {1, 0, 0}));
    asset.meshes.back().material = material;
  };
  SECTION("nearby opaque blocker") { addCard(0.006, 0); }
  SECTION("masked blocker behind six transparent cards") {
    for (int i = 1; i <= 6; ++i) addCard(0.00075 * i, 2);
    addCard(0.006, 1);
  }
  for (uint32_t i = 0; i < asset.meshes.size(); ++i) asset.instances.push_back({i});

  std::string error;
  auto renderer = bmr::WorldRenderer::create(asset, &error);
  INFO(error);
  REQUIRE(renderer);
  constexpr int size = 72;
  renderer->resize(size, size);
  bmr::Camera camera;
  camera.eye = {-30, 30, 0};
  camera.target = {0, 0, 0};
  camera.up = {0, 1, 0};
  camera.orthoHalfHeight = 0.001;
  bmr::WorldFrameOptions options;
  options.sunDir[0] = 1.0f;
  options.sunDir[1] = 1.0f;
  options.sunDir[2] = 0.0f;
  options.sunIntensity = 3.0f;
  options.skyIntensity = 0.0f;
  options.lightBounce = false;
  options.reflections = false;

  for (int frame = 0; frame < 8; ++frame) REQUIRE(renderer->draw(camera, options).submitted);
  const bmr::Image shadow = renderer->readback();
  REQUIRE_FALSE(shadow.empty());
  options.shadows = false;
  for (int frame = 0; frame < 8; ++frame) REQUIRE(renderer->draw(camera, options).submitted);
  const bmr::Image lit = renderer->readback();
  REQUIRE_FALSE(lit.empty());
  const double shadowRed = samplePatch(shadow, size / 2)[0];
  const double litRed = samplePatch(lit, size / 2)[0];
  INFO("shadow red " << shadowRed << ", lit red " << litRed);
  CHECK(litRed > 100.0);
  CHECK(shadowRed < litRed * 0.1);
}

TEST_CASE("World HDR rough metal reflects nearby geometry in an unlit environment", "[gpu][frame][world]") {
  if (!bmr::gpuAvailable()) SKIP("no Metal device");
  if (const char* fis = std::getenv("BM_WR_ENV_FIS"); fis && (std::atoi(fis) & 4) == 0) {
    SKIP("physical HDR diffuse disabled");
  }

  bmr::WorldAsset asset;
  asset.materials.resize(2);
  asset.materials[0].metallic = 1.0f;
  asset.materials[0].roughness = 0.47f;
  asset.materials[1].emissive[0] = 1.0f;
  asset.meshes = {
      quad({{{-2, -2, 0}, {2, -2, 0}, {2, 2, 0}, {-2, 2, 0}}}, {0, 0, 1}),
      // The emitter sits behind the camera, where only reflected rays can see it.
      quad({{{4, -4, 2}, {-4, -4, 2}, {-4, 4, 2}, {4, 4, 2}}}, {0, 0, -1}),
  };
  asset.meshes[1].material = 1;
  asset.instances = {{0}, {1}};
  asset.bounds = {{-4, -4, 0}, {4, 4, 2}};

  std::string error;
  auto renderer = bmr::WorldRenderer::create(asset, &error);
  INFO(error);
  REQUIRE(renderer);
  TempHdr env;
  env.write(TempHdr::Pattern::Black);
  REQUIRE(renderer->loadEnvironmentHdr(env.path));
  renderer->resize(64, 64);

  bmr::Camera camera;
  camera.eye = {0, 0, 1};
  camera.target = {0, 0, 0};
  camera.up = {0, 1, 0};
  bmr::WorldFrameOptions options;
  options.sunIntensity = 0.0f;
  options.curve = bmr::WorldFrameOptions::Curve::Standard;
  for (int frame = 0; frame < 32; ++frame) REQUIRE(renderer->draw(camera, options).submitted);

  const bmr::Image image = renderer->readback();
  REQUIRE_FALSE(image.empty());
  const auto reflection = samplePatch(image, image.width / 2);
  INFO("reflected red/green/blue " << reflection[0] << '/' << reflection[1] << '/' << reflection[2]);
  CHECK(reflection[0] > 100.0);
  CHECK(reflection[1] < 2.0);
  CHECK(reflection[2] < 2.0);
}

TEST_CASE("World HDR filtered lighting does not darken as frames accumulate", "[gpu][frame][world]") {
  if (!bmr::gpuAvailable()) SKIP("no Metal device");
  if (const char* fis = std::getenv("BM_WR_ENV_FIS"); fis && (std::atoi(fis) & 4) == 0) {
    SKIP("physical HDR diffuse disabled");
  }
  // A closed room lit through one small roof opening, so nearly all of its light is noisy bounce. A denoiser
  // that weights neighbours by brightness drops the bright tail of those samples, and more so as its history
  // grows: the room then darkens from frame to frame (Sponza gallery 0.95 -> 0.81 of Cycles over 512 frames).
  bmr::WorldAsset asset;
  asset.materials.resize(1);
  asset.meshes = {
      quad({{{-2, 0, -2}, {2, 0, -2}, {2, 0, 2}, {-2, 0, 2}}}, {0, 1, 0}),     // floor
      quad({{{-2, 0, -2}, {-2, 3, -2}, {2, 3, -2}, {2, 0, -2}}}, {0, 0, 1}),   // back wall
      quad({{{-2, 0, 2}, {-2, 3, 2}, {-2, 3, -2}, {-2, 0, -2}}}, {1, 0, 0}),   // left wall
      quad({{{2, 0, -2}, {2, 3, -2}, {2, 3, 2}, {2, 0, 2}}}, {-1, 0, 0}),      // right wall
      quad({{{2, 0, 2}, {2, 3, 2}, {-2, 3, 2}, {-2, 0, 2}}}, {0, 0, -1}),      // front wall
      quad({{{-2, 3, -2}, {-2, 3, 2}, {1.4, 3, 2}, {1.4, 3, -2}}}, {0, -1, 0}),  // roof, open over x > 1.4
      quad({{{1.4, 3, -2}, {1.4, 3, 1.4}, {2, 3, 1.4}, {2, 3, -2}}}, {0, -1, 0}),
  };
  for (uint32_t i = 0; i < asset.meshes.size(); ++i) asset.instances.push_back({i});
  asset.bounds = {{-2, 0, -2}, {2, 3, 2}};
  TempHdr env;
  env.write();

  std::string error;
  auto renderer = bmr::WorldRenderer::create(asset, &error);
  INFO(error);
  REQUIRE(renderer);
  REQUIRE(renderer->loadEnvironmentHdr(env.path));
  renderer->resize(96, 64);
  bmr::Camera camera;
  camera.eye = {1.6, 1.5, 1.6};
  camera.target = {-1.5, 0.6, -1.5};
  camera.up = {0, 1, 0};
  bmr::WorldFrameOptions options;
  options.sunIntensity = 0.0f;
  options.exposure = 6.0f;
  options.curve = bmr::WorldFrameOptions::Curve::Standard;
  auto brightness = [&]() {
    const bmr::Image image = renderer->readback();
    REQUIRE_FALSE(image.empty());
    double sum = 0.0;
    for (int y = 0; y < image.height; ++y)
      for (int x = 0; x < image.width; ++x) sum += image.at(x, y)[0] + image.at(x, y)[1] + image.at(x, y)[2];
    return sum;
  };
  for (int frame = 0; frame < 48; ++frame) REQUIRE(renderer->draw(camera, options).submitted);
  const double early = brightness();
  for (int frame = 48; frame < 320; ++frame) REQUIRE(renderer->draw(camera, options).submitted);
  const double late = brightness();
  INFO("frame 48 " << early << ", frame 320 " << late);
  REQUIRE(early > 0.0);
  CHECK(late / early > 0.96);  // old brightness-weighted filter: 0.953; guide-only filter: 0.970
}
