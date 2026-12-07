#include <catch2/catch_test_macros.hpp>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <memory>
#include <set>
#include <sstream>
#include "bm/gen/car8/recipe.h"
#include "bm/io.h"

using namespace bm;
using namespace bm::gen::car8;
namespace fs = std::filesystem;

namespace {
Env* env() {
  static std::unique_ptr<Env> e;
  if (!e) e = std::make_unique<Env>(fs::path(std::getenv("BM_LDRAW_DIR")));
  return e.get();
}
fs::path data() { return env()->repo / "native" / "data" / "car8"; }
#define NEED_LDRAW \
  if (!std::getenv("BM_LDRAW_DIR")) SKIP("BM_LDRAW_DIR is not set")

/// The default car (wedge_a / canopy_a / deck_a), built once.
Builder& car() {
  static std::unique_ptr<Builder> b;
  if (!b) {
    b = std::make_unique<Builder>(*env());
    Spine spine;
    std::string error;
    const bool ok = buildCar(*b, CarSpec{}, data() / "modules", spine, error);
    INFO(error);
    REQUIRE(ok);
  }
  return *b;
}
}  // namespace

TEST_CASE("the default car builds from its recipes and, written as an MPD and read back, passes every hard gate", "[car8][data]") {
  NEED_LDRAW;
  Builder& b = car();
  const fs::path p = fs::temp_directory_path() / "car8_car.mpd";
  std::ofstream(p) << b.mpd("car8_car.mpd");
  const Model m = io::load(p, env()->library, &env()->cache);
  CHECK(m.pieces().size() == b.pieces().size());
  const Report r = check(m, *env(), loadAllowFile(data() / "allow.json"), {.certify = false});
  INFO(format(r, m));
  CHECK(r.pass());
  CHECK(r.find("connected")->suppressed == 0);
  CHECK(r.find("overlaps")->suppressed == 0);
  const Box box = m.bounds(env()->cache);
  CHECK(box.max.x - box.min.x <= 180);  // the body is 8 wide (160); 76897's wheels stand 10 out each side
}

TEST_CASE("the car's MPD has one submodel per module, chassis first, with steps", "[car8][data]") {
  NEED_LDRAW;
  const std::string text = car().mpd("car.mpd");
  const auto at = [&](const std::string& s) { return text.find(s); };
  REQUIRE(at("0 FILE chassis.ldr") != std::string::npos);
  CHECK(at("0 FILE chassis.ldr") < at("0 FILE front_assembly.ldr"));
  CHECK(at("0 FILE front_assembly.ldr") < at("0 FILE cabin_mid.ldr"));
  CHECK(at("0 FILE cabin_mid.ldr") < at("0 FILE rear_assembly.ldr"));
  CHECK(at("1 16 0 0 0 1 0 0 0 1 0 0 0 1 rear_assembly.ldr") < at("0 FILE chassis.ldr"));
  size_t steps = 0;
  for (size_t i = text.find("0 STEP"); i != std::string::npos; i = text.find("0 STEP", i + 1)) steps++;
  CHECK(steps > 20);
  CHECK(steps < car().pieces().size() + 4);  // a piece and its mirrored copy share a step
}

TEST_CASE("each module holds onto the rest of the car by at least two engagements", "[car8][data]") {
  NEED_LDRAW;
  Builder& b = car();
  for (const std::string g : {"front_assembly", "cabin_mid", "rear_assembly"}) {
    int across = 0;
    for (const Edge& e : b.edges())
      if ((b.pieces()[e.a].group == g) != (b.pieces()[e.b].group == g)) across++;
    INFO(g);
    CHECK(across >= 2);
  }
}

TEST_CASE("the car is mirror symmetric across X = 0", "[car8][data]") {
  NEED_LDRAW;
  std::ifstream in(data() / "catalog.json");
  std::stringstream text;
  text << in.rdbuf();
  const Catalog catalog = Catalog::load(text.str());
  Builder& b = car();
  for (const Placed& p : b.pieces()) {
    const auto twin = catalog.mirror.find(p.part);
    const std::string want = twin == catalog.mirror.end() ? p.part : twin->second;
    bool found = false;
    for (const Placed& q : b.pieces())
      found = found || (q.part == want && q.colour == p.colour && std::abs(q.world.t.x + p.world.t.x) < 0.01 && std::abs(q.world.t.y - p.world.t.y) < 0.01 &&
                        std::abs(q.world.t.z - p.world.t.z) < 0.01);
    INFO(p.part << " at " << p.world.t.x << " " << p.world.t.y << " " << p.world.t.z << " (" << p.label << ")");
    CHECK(found);
  }
}

TEST_CASE("a module that is not there is named", "[car8][data]") {
  NEED_LDRAW;
  Builder b(*env());
  Spine spine;
  std::string error;
  CarSpec spec;
  spec.front = "no_such_front";
  CHECK_FALSE(buildCar(b, spec, data() / "modules", spine, error));
  CHECK(error.find("no_such_front.car8") != std::string::npos);
}

TEST_CASE("a recipe's @x y z is read in the car's space", "[car8][data]") {
  NEED_LDRAW;
  Builder b(*env());
  Xform at;
  at.t = {100, 0, 0};
  std::map<std::string, uint32_t> names{{"brick", b.root("3001", 4, at, "chassis")}};
  // The brick's stud (-30, 0, -10) of its own is at (70, 0, -10) in the car.
  const RecipeResult r = runRecipe(b, "plate = mate brick @70 0 -10 3024 0 8 0 r0 1\n", "test.car8", Palette{}, names);
  INFO(r.error);
  REQUIRE(r.ok);
  const Xform& w = b.pieces()[names.at("plate")].world;
  CHECK(std::abs(w.t.x - 70) < 1e-6);
  CHECK(std::abs(w.t.y - -8) < 1e-6);
  CHECK(std::abs(w.t.z - -10) < 1e-6);
}

TEST_CASE("the front-cabin and cabin-rear seams are each tied by a mate", "[car8][data]") {
  NEED_LDRAW;
  Builder& b = car();
  const auto tied = [&](const std::string& g, const std::string& h) {
    for (const Edge& e : b.edges()) {
      const std::string& a = b.pieces()[e.a].group;
      const std::string& c = b.pieces()[e.b].group;
      if ((a == g && c == h) || (a == h && c == g)) return true;
    }
    return false;
  };
  CHECK(tied("front_assembly", "cabin_mid"));
  CHECK(tied("cabin_mid", "rear_assembly"));
}

namespace {
/// Free studs pointing up that show when looking straight down: no other piece is above them (a
/// tile, a slope, the deck, the canopy all hide one). `where` lists them.
int studsShowing(const Builder& b, std::string& where) {
  const fs::path p = fs::temp_directory_path() / "car8_studs.ldr";
  std::ofstream(p) << b.ldr();
  const Model m = io::load(p, env()->library, &env()->cache);
  REQUIRE(m.pieces().size() == b.pieces().size());
  int showing = 0;
  for (const Builder::FreePort& f : b.freePorts()) {
    if (!f.male || f.axis.y > -0.9 || f.length > 8.5) continue;
    bool covered = false;
    for (uint32_t q = 0; q < m.pieces().size() && !covered; q++) {
      if (q == f.piece) continue;
      const Box box = m.mesh(m.pieces()[q].part, env()->cache)->bounds.transformed(m.pieces()[q].world);
      covered = f.start.x > box.min.x + 0.5 && f.start.x < box.max.x - 0.5 && f.start.z > box.min.z + 0.5 && f.start.z < box.max.z - 0.5 && box.min.y < f.start.y - 1;
    }
    if (!covered) {
      showing++;
      where += b.pieces()[f.piece].part + " (" + std::to_string(int(f.start.x)) + " " + std::to_string(int(f.start.y)) + " " + std::to_string(int(f.start.z)) + ")\n";
    }
  }
  return showing;
}
}  // namespace

TEST_CASE("few studs are left showing on top of the car", "[car8][data]") {
  NEED_LDRAW;
  std::string where;
  const int showing = studsShowing(car(), where);
  INFO(showing << " studs showing:\n" << where);
  CHECK(showing <= 144 / 10);  // the plan allows 10% of the 8 x 18 stud plan area
}

TEST_CASE("the bare spine shows its mudguard studs (the stud count can fail)", "[car8][data]") {
  NEED_LDRAW;
  Builder b(*env());
  Spine s;
  REQUIRE(buildSpine(b, CarSpec{}, s));
  std::string where;
  CHECK(studsShowing(b, where) >= 16);  // 4 studs on top of each of the 4 mudguards, at least
}
