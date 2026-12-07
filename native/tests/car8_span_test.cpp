#include <catch2/catch_test_macros.hpp>
#include <cstdlib>
#include <filesystem>
#include <memory>
#include "bm/gen/car8/builder.h"
#include "bm/gen/car8/colour.h"
#include "bm/gen/car8/export.h"
#include "bm/gen/car8/span.h"
#include "bm/gen/car8/spine.h"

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

TEST_CASE("solveSpan finds exact minimal SNOT stacks with zero residual", "[car8]") {
  const auto a = solveSpan(36, kSnotSteps);
  REQUIRE(a.has_value());
  CHECK(*a == std::vector<int>{10, 10, 8, 8});  // 4 steps: fewer than five (8,8,8,8,4)!

  const auto b = solveSpan(36, std::array<int, 2>{8, 4});
  REQUIRE(b.has_value());
  CHECK(*b == std::vector<int>{8, 8, 8, 8, 4});

  const auto c = solveSpan(40, kSnotSteps);
  REQUIRE(c.has_value());
  CHECK(*c == std::vector<int>{10, 10, 10, 10});

  const auto d = solveSpan(3, kSnotSteps);
  CHECK_FALSE(d.has_value());

  const auto z = solveSpan(0, kSnotSteps);
  REQUIRE(z.has_value());
  CHECK(z->empty());
}

TEST_CASE("resolveColour fails loudly on illegal visible colour and falls back on hidden structure", "[car8]") {
  const ColourTable table = ColourTable::load(R"({"parts":{"3023":[0,4,71,72],"65633":[40,47]}})");

  const auto ok = resolveColour("3023", 4, table, false);
  CHECK(ok.ok);
  CHECK(ok.colour == 4);
  CHECK_FALSE(ok.substituted);

  const auto badVisible = resolveColour("65633", 4, table, false);
  CHECK_FALSE(badVisible.ok);
  CHECK(badVisible.error.find("65633") != std::string::npos);
  CHECK(badVisible.error.find("4") != std::string::npos);

  const auto hiddenFallback = resolveColour("3023", 999, table, true);
  CHECK(hiddenFallback.ok);
  CHECK(hiddenFallback.colour == 72);  // first legal neutral
  CHECK(hiddenFallback.substituted);
}

TEST_CASE("Builder rejects clashing placements immediately when checkOverlaps is enabled", "[car8][data]") {
  NEED_LDRAW;
  Builder b(*env());
  b.setCheckOverlaps(true);
  const uint32_t base = b.root("3001", 4, Xform{}, "chassis");
  // Place a tall 1x1 brick (3005) on (-10, 0, -10) -> occupies y = -24..0 at (-10, -10).
  REQUIRE(b.mate({base, {-10, 0, -10}}, "3005", {0, 24, 0}, Rot::Deg0, 1, "pillar"));
  // Place a 1x1 plate (3024) on (-30, 0, -10) -> occupies y = -8..0, top stud at (-30, -8, -10).
  const auto p1 = b.mate({base, {-30, 0, -10}}, "3024", {0, 8, 0}, Rot::Deg0, 1, "step");
  REQUIRE(p1);
  // Mate a 1x2 plate (3023) onto p1's FREE stud (-30, -8, -10) so it extends to (-10, -16..-8, -10)
  // right through the solid body of `pillar` (which occupies y = -24..0 at (-10, -10))!
  CHECK_FALSE(b.mate({*p1, {0, 0, 0}}, "3023", {-10, 8, 0}, Rot::Deg0, 14, "clashing_plate"));
  INFO(b.error());
  CHECK(b.error().find("clashes") != std::string::npos);
}

TEST_CASE("mirrorX mirrors Z-plane handed parts (5091 <-> 5092) and diagonal parts (35787) with proper rotations", "[car8][data]") {
  NEED_LDRAW;
  Builder b(*env());
  const uint32_t root = b.root("3036", 72, Xform{}, "chassis");  // 6x8 plate
  REQUIRE(b.mirrorX([&](Builder& in) {
    // 5091 is 1x2 angled tile along X; place on right side (+X)
    const auto t = in.mate({root, {50, 0, -10}}, "5091", {-10, 8, 0}, Rot::Deg0, 4, "cut_tile");
    INFO(in.error());
    if (!t) return false;
    // 35787 is 2x2 triangular tile (diagonal mirror plane x = z)
    const auto tri = in.mate({root, {50, 0, 30}}, "35787", {-10, 8, -10}, Rot::Deg0, 4, "tri_tile");
    INFO(in.error());
    return tri.has_value();
  }));
  // Check both mirrored parts exist, 5091 swapped to 5092, and every rotation has det = +1.
  bool found5092 = false, foundTriMirror = false;
  for (const Placed& p : b.pieces()) {
    const auto& m = p.world.r.m;
    const double det = m[0] * (m[4] * m[8] - m[5] * m[7]) - m[1] * (m[3] * m[8] - m[5] * m[6]) + m[2] * (m[3] * m[7] - m[4] * m[6]);
    CHECK(std::abs(det - 1.0) < 1e-6);
    if (p.part == "5092.dat" && p.world.t.x < 0) found5092 = true;
    if (p.part == "35787.dat" && p.world.t.x < 0) foundTriMirror = true;
  }
  CHECK(found5092);
  CHECK(foundTriMirror);
}

TEST_CASE("BrickLink XML exporter groups parts and maps LDraw colours", "[car8][data]") {
  NEED_LDRAW;
  Builder b(*env());
  const uint32_t r = b.root("3001", 4, Xform{}, "chassis");
  REQUIRE(b.mate({r, {-30, 0, -10}}, "3023", {-10, 8, 0}, Rot::Deg0, 0));
  REQUIRE(b.mate({r, {10, 0, -10}}, "3023", {-10, 8, 0}, Rot::Deg0, 0));
  const std::string xml = writeBrickLinkXml(b);
  CHECK(xml.find("<INVENTORY>") != std::string::npos);
  CHECK(xml.find("<ITEMID>3023</ITEMID>") != std::string::npos);
  CHECK(xml.find("<COLOR>11</COLOR>") != std::string::npos);  // LDraw 0 -> BrickLink 11 (Black)
  CHECK(xml.find("<MINQTY>2</MINQTY>") != std::string::npos);
  CHECK(xml.find("<ITEMID>3001</ITEMID>") != std::string::npos);
  CHECK(xml.find("<COLOR>5</COLOR>") != std::string::npos);   // LDraw 4 -> BrickLink 5 (Red)
}

TEST_CASE("CarSpec JSON round-trips presets, palettes, and overrides", "[car8]") {
  const CarSpec s = CarSpec::fromJson(R"({"preset":"supercar","palette":"midnight","wing":"ducktail","livery":"stripe","drive":"rhd"})");
  CHECK(s.front == "supercar_front");
  CHECK(s.palette.primary == 272);
  CHECK(s.wing == "ducktail");
  CHECK(s.livery == "stripe");
  CHECK(s.drive == "rhd");
  const auto f = s.flags();
  CHECK(f.count("wing_ducktail") == 1);
  CHECK(f.count("stripe") == 1);
  CHECK(f.count("rhd") == 1);
}
