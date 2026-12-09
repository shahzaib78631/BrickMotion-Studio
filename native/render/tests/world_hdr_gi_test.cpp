#include <catch2/catch_test_macros.hpp>
#include <algorithm>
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
  std::filesystem::path path = std::filesystem::temp_directory_path() /
                               ("bmr_world_gi_" + std::to_string(::getpid()) + ".hdr");

  ~TempHdr() {
    std::error_code error;
    std::filesystem::remove(path, error);
  }

  void write(bool black = false) const {
    std::ofstream out(path, std::ios::binary);
    REQUIRE(out);
    constexpr int width = 64, height = 32;
    out << "#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y " << height << " +X " << width << '\n';
    for (int y = 0; y < height; ++y) {
      for (int x = 0; x < width; ++x) {
        // Red lies on the +X hemisphere of the lat-long map and blue on -X.
        const bool red = x >= width / 4 && x < 3 * width / 4;
        const std::array<uint8_t, 4> rgbe = black ? std::array<uint8_t, 4>{} :
            (red ? std::array<uint8_t, 4>{128, 0, 0, 129} : std::array<uint8_t, 4>{0, 0, 128, 129});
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
  env.write(true);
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
