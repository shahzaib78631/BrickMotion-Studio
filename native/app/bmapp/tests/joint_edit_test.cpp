// Joint info and joint edits (turn, slide, limits) on AssemblyInspection.
#include <catch2/catch_approx.hpp>
#include <catch2/catch_test_macros.hpp>
#include <cmath>
#include <limits>
#include <memory>
#include "bmapp/assembly_inspection.h"
#include "session_impl.h"

namespace {

/// A hinge base 1×2 (3937) with its hinge top (3938) seated on it, plus a loose brick far away.
void hinge(bmapp::Session& s) {
  REQUIRE(s.newBlank().ok);
  REQUIRE(s.placePart("3937.dat", 4, {{}, {0, 0, 0}}, 0, s.generation(), s.version()).refused.empty());
  REQUIRE(s.placePart("3938.dat", 14, {{}, {0, 0, 0}}, 0, s.generation(), s.version()).refused.empty());
  REQUIRE(s.placePart("3001.dat", 1, {{}, {400, 0, 0}}, 0, s.generation(), s.version()).refused.empty());
  REQUIRE(s.pieceCount() == 3);
}

}  // namespace

std::unique_ptr<bmapp::AssemblyInspection> reader(const bmapp::Session& s) {
  std::unique_ptr<bmapp::AssemblyInspection> r(bmapp::AssemblyInspection::capture(&s));
  REQUIRE(r);
  return r;
}

TEST_CASE("joint info resolves a hinge's branch, axis and collision-free travel", "[bmapp][joints]") {
  bmapp::Session s;
  hinge(s);
  const auto r = reader(s);
  const auto info = r->jointInfo(0, 1, true);
  INFO(info.error);
  REQUIRE(info.error.empty());
  CHECK(info.type == bmapp::JointType::Hinge);
  CHECK(info.pieces == bmapp::PieceList{1});
  CHECK(info.canTurn);
  CHECK_FALSE(info.canSlide);
  CHECK_FALSE(info.fullTurn);
  // The hinge top folds one way until it meets the base, and barely the other way.
  CHECK(info.maxDeg > 80);
  CHECK(info.maxDeg < 120);
  CHECK(info.minDeg < 0);
  CHECK(info.minDeg > -30);
  CHECK(info.maxBlocker.find("Hinge") != std::string::npos);

  const auto free = r->jointInfo(0, 1, false);
  REQUIRE(free.error.empty());
  CHECK(free.fullTurn);
  CHECK(free.minDeg == -180);
  CHECK(free.maxDeg == 180);
}

TEST_CASE("joint info explains pieces that are not one connection", "[bmapp][joints]") {
  bmapp::Session s;
  hinge(s);
  const auto r = reader(s);
  CHECK(r->jointInfo(0, 2, true).error == "The two parts are no longer connected.");
  CHECK(r->jointInfo(0, 99, true).error == "Choose a connection first.");
  CHECK(r->changeJointEx(0, 99, 10, 0, {}, true).error.empty() == false);
}

TEST_CASE("a hinge turns past 90 degrees when nothing is in the way", "[bmapp][joints]") {
  bmapp::Session s;
  hinge(s);
  const auto r = reader(s);
  const auto turned = r->changeJoint(0, 1, 120, false);
  INFO(turned.error);
  REQUIRE(turned.error.empty());
  CHECK(turned.pieces == bmapp::PieceList{1});
  const auto applied = s.placeMoved(turned.pieces, turned.pivot, turned.pose, s.generation(), s.version());
  REQUIRE(applied.refused.empty());
  s.undo();
  CHECK(s.impl().model->pieces()[1].world.t == bm::Vec3{0, 0, 0});

  // With collisions on, the base stops the fold and names itself.
  CHECK(r->changeJoint(0, 1, 120, true).error.find("blocked") != std::string::npos);
}

TEST_CASE("joint edits refuse out-of-range turns, bad slides and slides on a hinge", "[bmapp][joints]") {
  bmapp::Session s;
  hinge(s);
  const auto r = reader(s);
  CHECK_FALSE(r->changeJoint(0, 1, 361, false).error.empty());
  CHECK_FALSE(r->changeJoint(0, 1, std::numeric_limits<double>::quiet_NaN(), false).error.empty());
  CHECK_FALSE(r->changeJointEx(0, 1, 0, 1001, {}, false).error.empty());
  CHECK_FALSE(r->changeJointEx(0, 1, 0, std::numeric_limits<double>::infinity(), {}, false).error.empty());
  CHECK(r->changeJointEx(0, 1, 0, 8, {}, false).error == "This connection cannot slide.");
  CHECK(r->changeJointEx(0, 1, 30, 0, {}, false).error.empty());
}

namespace {
/// The hinge (pieces 0, 1) made into submodel "Hinge", plus a second use of it 200 LDU away.
/// Returns the base and top pieces of each use, in piece order.
struct HingeUses { uint32_t base[2], top[2]; };
HingeUses hingeSubmodel(bmapp::Session& s) {
  hinge(s);
  REQUIRE(s.makeSubmodel({0, 1}, "Hinge").refused.empty());
  uint32_t use = 99;
  for (uint32_t p = 0; p < s.pieceCount(); p++)
    if (s.partAt(p).name == "3937.dat") use = p;
  REQUIRE(use != 99);
  // A whole use selected duplicates the use.
  std::vector<uint32_t> whole;
  for (uint32_t p = 0; p < s.pieceCount(); p++)
    if (s.partAt(p).name != "3001.dat") whole.push_back(p);
  REQUIRE(s.duplicate(whole, {0, 0, 200}).refused.empty());
  REQUIRE(s.pieceCount() == 5);
  HingeUses out{{99, 99}, {99, 99}};
  int b = 0, t = 0;
  for (uint32_t p = 0; p < s.pieceCount(); p++) {
    REQUIRE_FALSE((s.partAt(p).name != "3001.dat" && s.isLocalPiece(p)));
    if (s.partAt(p).name == "3937.dat") out.base[b++] = p;
    if (s.partAt(p).name == "3938.dat") out.top[t++] = p;
  }
  REQUIRE(b == 2);
  REQUIRE(t == 2);
  // Pair each base with the top sitting on it.
  const auto& pieces = s.impl().model->pieces();
  if (bm::length(pieces[out.base[0]].world.t - pieces[out.top[0]].world.t) > 1)
    std::swap(out.top[0], out.top[1]);
  return out;
}
bool poseChanged(const bm::Xform& a, const bm::Xform& b) {
  double d = bm::length(a.t - b.t);
  for (int i = 0; i < 9; i++) d += std::abs(a.r.m[i] - b.r.m[i]);
  return d > 1e-6;
}
bool samePose(const bm::Xform& a, const bmapp::PartPose& b) {
  for (int i = 0; i < 9; i++)
    if (std::abs(a.r.m[i] - b.rotation.m[i]) > 1e-6) return false;
  return std::abs(a.t.x - b.position.x) < 1e-6 && std::abs(a.t.y - b.position.y) < 1e-6 &&
         std::abs(a.t.z - b.position.z) < 1e-6;
}
}  // namespace

TEST_CASE("a hinge inside a submodel turns from the main model, and every copy follows", "[bmapp][joints]") {
  bmapp::Session s;
  const auto h = hingeSubmodel(s);
  const auto& pieces = [&]() -> const std::vector<bm::Piece>& { return s.impl().model->pieces(); };
  const bm::Xform otherBefore = pieces()[h.top[1]].world;
  const auto r = reader(s);
  const auto turned = r->changeJoint(h.base[0], h.top[0], 60, false);
  INFO(turned.error);
  REQUIRE(turned.error.empty());
  REQUIRE(turned.pieces == bmapp::PieceList{h.top[0]});
  REQUIRE(s.placeMoved(turned.pieces, turned.pivot, turned.pose, s.generation(), s.version()).refused.empty());
  CHECK(samePose(pieces()[h.top[0]].world, turned.pose));
  // The other use turned the same way about its own base.
  const bm::Xform otherAfter = pieces()[h.top[1]].world;
  const bm::Xform thisBase = pieces()[h.base[0]].world, otherBase = pieces()[h.base[1]].world;
  const bm::Xform localThis = thisBase.inverse() * pieces()[h.top[0]].world;
  const bm::Xform localOther = otherBase.inverse() * otherAfter;
  CHECK(bm::length(localThis.t - localOther.t) < 1e-6);
  for (int i = 0; i < 9; i++) CHECK(std::abs(localThis.r.m[i] - localOther.r.m[i]) < 1e-6);
  CHECK(poseChanged(otherBefore, otherAfter));
  s.undo();
  CHECK_FALSE(poseChanged(otherBefore, pieces()[h.top[1]].world));
}

TEST_CASE("dragging the ring of a hinge inside a submodel turns it as one undo step", "[bmapp][joints]") {
  bmapp::Session s;
  const auto h = hingeSubmodel(s);
  const auto& pieces = [&]() -> const std::vector<bm::Piece>& { return s.impl().model->pieces(); };
  const bm::Xform before = pieces()[h.top[0]].world;
  const auto r = reader(s);
  const auto info = r->jointInfo(h.base[0], h.top[0], false);
  INFO(info.error);
  REQUIRE(info.error.empty());
  REQUIRE(info.pieces == bmapp::PieceList{h.top[0]});
  s.endGesture();
  for (int k = 0; k < 4; k++)
    REQUIRE(s.rotate(info.pieces, info.axis, 15, info.pivot, true).refused.empty());
  s.endGesture();
  CHECK(poseChanged(before, pieces()[h.top[0]].world));
  CHECK(s.pieceCount() == 5);
  s.undo();
  CHECK_FALSE(poseChanged(before, pieces()[h.top[0]].world));
}

TEST_CASE("a hinge whose branch is also held by a bar on its own line still turns", "[bmapp][joints]") {
  // A sheep's foot: its 4x4 round plate turns on a jumper, and a bar runs through both on the
  // same line. The loop through the bar does not lock the turn.
  bmapp::Session s;
  REQUIRE(s.open(std::string(BM_FIXTURES) + "/models/sheep_foot.ldr").ok);
  const auto r = reader(s);
  const auto report = r->inspect({}, true, false);
  int hinges = 0;
  for (const auto& j : report.joints) {
    const auto a = s.partAt(j.a).name, b = s.partAt(j.b).name;
    if (!((a == "60474.dat" && b == "87580.dat") || (a == "87580.dat" && b == "60474.dat"))) continue;
    ++hinges;
    for (auto [fixed, moving] : {std::pair{j.a, j.b}, std::pair{j.b, j.a}}) {
      const auto info = r->jointInfo(fixed, moving, false);
      INFO(info.error);
      CHECK(info.error.empty());
      CHECK(info.canTurn);
      const auto turned = r->changeJoint(fixed, moving, 15, false);
      INFO(turned.error);
      REQUIRE(turned.error.empty());
      CHECK(s.placeMoved(turned.pieces, turned.pivot, turned.pose, s.generation(), s.version()).refused.empty());
      s.undo();
    }
  }
  CHECK(hinges == 1);
}
