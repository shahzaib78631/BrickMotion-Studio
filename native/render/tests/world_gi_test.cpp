#include <catch2/catch_test_macros.hpp>
#include <algorithm>
#include <cmath>
#include "bmr/world_gi.h"

namespace {
/// A brick-sized box of surfels.
void box(std::vector<bmr::WorldGiSurfel>& out, float x, float y, float z) {
  for (int face = 0; face < 6; ++face)
    for (int i = 0; i < 64; ++i) {
      float p[3] = {float(i % 4) / 3, float(i / 4 % 4) / 3, float(i / 16) / 3};
      p[face / 2] = face % 2 ? 0.0f : 1.0f;
      float n[3] = {};
      n[face / 2] = face % 2 ? -1.0f : 1.0f;
      out.push_back({{x + p[0] * 80, y + p[1] * 24, z + p[2] * 40}, {n[0], n[1], n[2]}, {0.8f, 0.2f, 0.1f}, 100, 0});
    }
}
}  // namespace

TEST_CASE("A movie's light volume is the same from the last frame's as from nothing") {
  std::array<bmr::WorldGiLight, 4> lights{};
  lights[0] = {{0.3f, -0.8f, 0.5f}, 2.0f};
  bmr::WorldGiCache kept;
  for (int frame = 0; frame < 8; ++frame) {
    CAPTURE(frame);
    const float top = -40.0f * float(frame % 4) - 100;  // flies past the others and the grid changes
    std::vector<bmr::WorldGiSurfel> s;
    for (int i = 0; i < 12; ++i) box(s, float(i % 4) * 100, 0, float(i / 4) * 60);
    if (frame != 6) box(s, 130, top + 100 - 24.0f * float(frame % 2), 70);
    else box(s, 150, -30, 70);
    const bmr::WorldGiVec3 low{0, std::min(0.0f, top), 0}, high{400, 24, 180};
    const auto with = bmr::bakeWorldGi(s, low, high, lights, 1.0f, {}, &kept);
    bmr::WorldGiCache empty;
    bmr::WorldGiConfig oneThread;
    oneThread.threads = 1;
    const auto without = bmr::bakeWorldGi(s, low, high, lights, 1.0f, oneThread, &empty);
    REQUIRE(with.count() == without.count());
    REQUIRE(with.step == without.step);
    double worst = 0;
    for (int axis = 0; axis < 6; ++axis) {
      CHECK(with.sky[axis] == without.sky[axis]);
      for (size_t i = 0; i < with.rgb[axis].size(); ++i) worst = std::max(worst, std::abs(double(with.rgb[axis][i]) - without.rgb[axis][i]));
    }
    CHECK(worst < 1e-3);
    CHECK(with.studio == without.studio);
    if (frame) CHECK(kept.reused > 0);
  }
}
