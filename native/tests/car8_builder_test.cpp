#include <catch2/catch_test_macros.hpp>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <memory>
#include "bm/gen/car8/builder.h"

using namespace bm;
using namespace bm::gen::car8;
namespace fs = std::filesystem;

namespace {
Env* env() {
  static std::unique_ptr<Env> e;
  if (!e) e = std::make_unique<Env>(fs::path(std::getenv("BM_LDRAW_DIR")));
  return e.get();
}
#define NEED_LDRAW \
  if (!std::getenv("BM_LDRAW_DIR")) SKIP("BM_LDRAW_DIR is not set")
}  // namespace

TEST_CASE("a 1x2 plate mated onto a brick's stud sits 8 LDU above the brick top, on the stud grid", "[car8][data]") {
  NEED_LDRAW;
  Builder b(*env());
  const uint32_t brick = b.root("3001", 4, Xform{}, "chassis");
  // The plate's left anti-stud (start at its bottom face, x -10) onto the brick's stud at x -30, z -10.
  const auto plate = b.mate({brick, {-30, 0, -10}}, "3023", {-10, 8, 0}, Rot::Deg0, 1);
  INFO(b.error());
  REQUIRE(plate);
  const Xform& w = b.pieces()[*plate].world;
  CHECK(std::abs(w.t.x - -20) < 1e-6);
  CHECK(std::abs(w.t.y - -8) < 1e-6);
  CHECK(std::abs(w.t.z - -10) < 1e-6);
  CHECK(b.mates(*plate) == 2);  // both its anti-studs are on studs
  CHECK_FALSE(b.free(brick, {-30, 0, -10}));
  CHECK_FALSE(b.free(brick, {-10, 0, -10}));
  CHECK(b.free(brick, {10, 0, -10}));
}

TEST_CASE("a quarter turn lays the plate across the brick", "[car8][data]") {
  NEED_LDRAW;
  Builder b(*env());
  const uint32_t brick = b.root("3001", 4, Xform{}, "chassis");
  // A quarter turn clockwise from above takes the plate's +X end to +Z.
  const auto plate = b.mate({brick, {-30, 0, -10}}, "3023", {-10, 8, 0}, Rot::Deg270, 1);
  INFO(b.error());
  REQUIRE(plate);
  CHECK(b.mates(*plate) == 2);  // lies along Z over (-30,-10) and (-30,10)
  CHECK_FALSE(b.free(brick, {-30, 0, 10}));
}

TEST_CASE("mating onto a stud that is taken is refused", "[car8][data]") {
  NEED_LDRAW;
  Builder b(*env());
  const uint32_t brick = b.root("3001", 4, Xform{}, "chassis");
  REQUIRE(b.mate({brick, {-30, 0, -10}}, "3024", {0, 8, 0}, Rot::Deg0, 1));
  CHECK_FALSE(b.mate({brick, {-30, 0, -10}}, "3024", {0, 8, 0}, Rot::Deg0, 1));
  CHECK(b.error().find("already used") != std::string::npos);
}

TEST_CASE("a connector that is not there is named in the error", "[car8][data]") {
  NEED_LDRAW;
  Builder b(*env());
  const uint32_t brick = b.root("3001", 4, Xform{}, "chassis");
  CHECK_FALSE(b.mate({brick, {-25, 0, -10}}, "3024", {0, 8, 0}, Rot::Deg0, 1));
  CHECK(b.error().find("no connector") != std::string::npos);
}

TEST_CASE("mirrorX repeats a placement on the other side", "[car8][data]") {
  NEED_LDRAW;
  Builder b(*env());
  const uint32_t root = b.root("3001", 4, Xform{}, "chassis");
  REQUIRE(b.mirrorX([&](Builder& in) { return in.mate({root, {30, 0, -10}}, "3024", {0, 8, 0}, Rot::Deg0, 1).has_value(); }));
  REQUIRE(b.pieces().size() == 3);
  CHECK(b.pieces()[2].part == "3024.dat");
  CHECK(std::abs(b.pieces()[2].world.t.x - -30) < 1e-6);
  CHECK(b.mates(2) == b.mates(1));
}

TEST_CASE("mirrorX swaps a handed part for its twin", "[car8][data]") {
  NEED_LDRAW;
  Builder b(*env(), Catalog::load(R"({"mirror": [["43722", "43723"]]})"));
  const uint32_t root = b.root("3001", 4, Xform{}, "chassis");
  // Wedge plate 2x3 right: its anti-stud (10, 8, 0) on the brick's stud (30, 0, -10).
  REQUIRE(b.mirrorX([&](Builder& in) {
    const auto w = in.mate({root, {30, 0, -10}}, "43722", {10, 8, 0}, Rot::Deg0, 1);
    INFO(in.error());
    return w.has_value();
  }));
  INFO(b.error());
  REQUIRE(b.pieces().size() == 3);
  CHECK(b.pieces()[2].part == "43723.dat");
  CHECK(b.mates(2) == b.mates(1));
}

TEST_CASE("a minifig ring slipped over a stud leaves the stud for the plate on top", "[car8][data]") {
  NEED_LDRAW;
  Builder b(*env());
  b.root("3001", 4, Xform{}, "chassis");
  Xform ring, plate;
  ring.t = {-30, 0, -10};   // round the stud, at the brick's top face (as in Alex_Qwerty's Countach tail)
  plate.t = {-30, -8, -10};  // a 1x1 plate on the same stud, through the ring
  INFO(b.error());
  REQUIRE(b.place("11010", 334, ring, "ring"));
  INFO(b.error());
  REQUIRE(b.place("3024", 4, plate, "plate"));
  // A stud still holds one ordinary piece.
  Xform again;
  again.t = {-30, -8, -10};
  CHECK_FALSE(b.place("3024", 4, again, "again"));
}
