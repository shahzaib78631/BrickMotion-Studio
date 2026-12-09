#include <catch2/catch_approx.hpp>
#include <catch2/catch_test_macros.hpp>
#include <cmath>
#include "camera_track.h"

using Catch::Approx;
using namespace bmtools;

namespace {
CameraKey key(double yaw, double pitch, double dist, double fov = 45, bm::Vec3 target = {0, 0, 0}) {
  CameraKey k;
  k.yaw = yaw, k.pitch = pitch, k.dist = dist, k.fovDeg = fov, k.target = target;
  return k;
}
}  // namespace

TEST_CASE("a view turns into an orbit key and back", "[camera-track]") {
  const bm::Vec3 eye{3, 2, -4}, target{0.5, 0.2, 0.1};
  const CameraKey k = keyFromView(eye, target, 38, 1.5);
  CHECK(k.time == 1.5);
  const CameraPose p = poseOf(k);
  CHECK(p.eye.x == Approx(eye.x).margin(1e-9));
  CHECK(p.eye.y == Approx(eye.y).margin(1e-9));
  CHECK(p.eye.z == Approx(eye.z).margin(1e-9));
  CHECK(p.fovDeg == 38);
}

TEST_CASE("auto spacing spreads keys over the duration in the order added", "[camera-track]") {
  CameraTrack t;
  t.duration = 6;
  CHECK(!t.at(1).has_value());
  t.add(key(0, 0, 2));
  CHECK(t.keys()[0].time == 0);
  t.add(key(1, 0, 2));
  t.add(key(2, 0, 2));
  REQUIRE(t.keys().size() == 3);
  CHECK(t.keys()[1].time == Approx(3));
  CHECK(t.keys()[2].time == Approx(6));
  t.setDuration(4);
  CHECK(t.keys()[2].time == Approx(4));
  t.remove(1);
  CHECK(t.keys()[1].time == Approx(4));
  CHECK(t.keys()[1].yaw == 2);
}

TEST_CASE("without auto spacing keys sit at their times and keep order", "[camera-track]") {
  CameraTrack t;
  t.setAutoSpace(false);
  CameraKey a = key(0, 0, 2), b = key(1, 0, 2), c = key(2, 0, 2);
  a.time = 4, b.time = 1, c.time = 9;  // c is past the 6 s duration
  t.add(a);
  CHECK(t.add(b) == 0);
  CHECK(t.add(c) == 2);
  CHECK(t.keys()[2].time == 6);
  b.yaw = 5;
  t.add(b);  // same time: replaces
  REQUIRE(t.keys().size() == 3);
  CHECK(t.keys()[0].yaw == 5);
  CHECK(t.retime(0, 5) == 1);  // passes the key at 4
  CHECK(t.keys()[1].time == 5);
  t.setDuration(3);  // scales
  CHECK(t.keys()[1].time == Approx(2.5));
}

TEST_CASE("the track holds its ends and passes through every key", "[camera-track]") {
  for (KeyMotion m : {KeyMotion::Smooth, KeyMotion::Linear}) {
    CameraTrack t;
    t.motion = m;
    t.add(key(0, 0.1, 2, 50));
    t.add(key(1, 0.3, 4, 30, {1, 0, 0}));
    t.add(key(2, 0.2, 2, 40));
    CHECK(t.at(-1)->yaw == 0);
    CHECK(t.at(99)->yaw == 2);
    CHECK(t.at(3)->yaw == Approx(1));
    CHECK(t.at(3)->dist == Approx(4));
    CHECK(t.at(3)->target.x == Approx(1));
    // Distance interpolates in log space: half way between 2 and 4 linearly is sqrt(8).
    if (m == KeyMotion::Linear) CHECK(t.at(1.5)->dist == Approx(std::sqrt(8.0)));
  }
}

TEST_CASE("yaw turns the short way across the seam", "[camera-track]") {
  CameraTrack t;
  t.motion = KeyMotion::Linear;
  t.add(key(3.0, 0, 2));
  t.add(key(-3.0, 0, 2));  // 0.28 rad on, the other way round from 6 rad back
  const double mid = t.at(3)->yaw;
  CHECK(std::abs(std::remainder(mid - M_PI, 2 * M_PI)) < 1e-6);
}

TEST_CASE("smooth motion starts and stops at rest and has no kink at inner keys", "[camera-track]") {
  CameraTrack t;
  t.add(key(0, 0, 2));
  t.add(key(1, 0, 2));
  t.add(key(3, 0, 2));
  const double e = 1e-4;
  CHECK(std::abs(t.at(e)->yaw - t.at(0)->yaw) / e < 1e-2);  // at rest at the start
  CHECK(std::abs(t.at(6)->yaw - t.at(6 - e)->yaw) / e < 1e-2);
  const double left = (t.at(3)->yaw - t.at(3 - e)->yaw) / e, right = (t.at(3 + e)->yaw - t.at(3)->yaw) / e;
  CHECK(left == Approx(right).epsilon(1e-2));
  CHECK(left > 0.1);  // still moving through the middle key
}
