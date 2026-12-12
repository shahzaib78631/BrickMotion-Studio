#include <catch2/catch_test_macros.hpp>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <memory>
#include <set>
#include "bm/gen/car8/gates.h"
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
Allow shippedAllow(bool realSet = false) { return loadAllowFile(env()->repo / "native" / "data" / "car8" / "allow.json", realSet); }

Model loadText(const std::string& name, const std::string& ldr) {
  const fs::path p = fs::temp_directory_path() / name;
  std::ofstream(p) << ldr;
  return io::load(p, env()->library, &env()->cache);
}

// A 2x4 brick with a 1x2 plate on top: centred over two studs, or shifted so one stud holds it.
const char* kBrick = "1 4 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n";
}  // namespace

TEST_CASE("allow patterns match prefixes, infixes and bare names", "[car8]") {
  CHECK(matches("3815*", "3815c01.dat"));
  CHECK(matches("*66727*", "76897 - 66727c01.dat"));
  CHECK(matches("6141", "6141.dat"));
  CHECK_FALSE(matches("6141", "61410.dat"));
}

TEST_CASE("a 1x2 plate on two studs of a brick passes every hard gate", "[car8][data]") {
  if (!std::getenv("BM_LDRAW_DIR")) SKIP("BM_LDRAW_DIR is not set");
  const Model m = loadText("car8_two_studs.ldr", std::string(kBrick) + "1 1 -20 -8 -10 1 0 0 0 1 0 0 0 1 3023.dat\n");
  const Report r = check(m, *env(), shippedAllow(), {.certify = false});
  CHECK(r.pass());
}

TEST_CASE("a 1x2 plate on one stud of a brick fails pivots", "[car8][data]") {
  if (!std::getenv("BM_LDRAW_DIR")) SKIP("BM_LDRAW_DIR is not set");
  // The plate's second stud overhangs the brick's end.
  const Model m = loadText("car8_one_stud.ldr", std::string(kBrick) + "1 1 -40 -8 -10 1 0 0 0 1 0 0 0 1 3023.dat\n");
  const Report r = check(m, *env(), shippedAllow(), {.certify = false});
  const GateResult* pivots = r.find("pivots");
  REQUIRE(pivots);
  CHECK_FALSE(pivots->pass);
  REQUIRE_FALSE(pivots->faults.empty());
  CHECK(pivots->faults.front().what.find("3023") != std::string::npos);
  CHECK_FALSE(r.pass());
}

TEST_CASE("a floating brick fails connected", "[car8][data]") {
  if (!std::getenv("BM_LDRAW_DIR")) SKIP("BM_LDRAW_DIR is not set");
  const Model m = loadText("car8_floating.ldr", std::string(kBrick) + "1 4 0 -200 0 1 0 0 0 1 0 0 0 1 3001.dat\n");
  const Report r = check(m, *env(), shippedAllow(), {.certify = false});
  CHECK_FALSE(r.find("connected")->pass);
}

TEST_CASE("76897 (8-wide Audi quattro) passes every hard gate once its duplicated pieces are removed", "[car8][data][omr]") {
  if (!std::getenv("BM_LDRAW_DIR")) SKIP("BM_LDRAW_DIR is not set");
  const char* data = std::getenv("BM_DATA_DIR");
  const fs::path file = fs::path(data ? data : "/Users/mac/Projects/BrickMotion-Data") / "omr" / "models" / "76897-1" / "76897-1.mpd";
  if (!fs::exists(file)) SKIP("76897 not in BM_DATA_DIR");
  // The OMR file places some 2420s twice; a real build has each once.
  std::ifstream in(file);
  std::string line, text, current;
  std::set<std::pair<std::string, std::string>> seen;
  while (std::getline(in, line)) {
    if (line.rfind("0 FILE ", 0) == 0) current = line;
    if (line.rfind("1 ", 0) == 0 && !seen.insert({current, line}).second) continue;
    text += line + "\n";
  }
  const Model m = loadText("car8_76897.mpd", text);
  const Allow allow = shippedAllow(true);
  const Report r = check(m, *env(), allow, {.certify = false, .realSet = true});
  INFO(format(r, m));
  CHECK(r.pass());
  CHECK(r.find("overlaps")->suppressed >= 3);  // the allowlist says what it hides
  CHECK(r.find("connected")->suppressed == 1);  // the 11090 clip the engine cannot join
}

TEST_CASE("real-set tolerances stay out of a generated car's check", "[car8]") {
  const std::string json = R"({"spins":["6141"],"realSet":{"spins":["25269"],"overlapPairs":[{"pair":["33909","35787"]}],"unjoined":[{"parts":["11090","25893"]}]}})";
  const Allow strict = loadAllow(json);
  CHECK(strict.spins.size() == 1);
  CHECK(strict.overlapPairs.empty());
  CHECK(strict.unjoined.empty());
  const Allow real = loadAllow(json, true);
  CHECK(real.spins.size() == 2);
  CHECK(real.overlapPairs.size() == 1);
  CHECK(real.unjoined.size() == 1);
}

TEST_CASE("a detached module is a fault in a generated car even when it is large", "[car8][data]") {
  if (!std::getenv("BM_LDRAW_DIR")) SKIP("BM_LDRAW_DIR is not set");
  // A "car" of 60 stacked 1x2 plates and a detached "module" of 60 more, far away.
  std::string ldr;
  for (int i = 0; i < 60; i++) ldr += "1 4 0 " + std::to_string(-8 * i) + " 0 1 0 0 0 1 0 0 0 1 3023.dat\n";
  for (int i = 0; i < 60; i++) ldr += "1 1 400 " + std::to_string(-8 * i) + " 0 1 0 0 0 1 0 0 0 1 3023.dat\n";
  const Model m = loadText("car8_detached.ldr", ldr);
  CHECK_FALSE(check(m, *env(), shippedAllow(), {.certify = false}).find("connected")->pass);
  // Checking an official file, the same thing reads as a second model in it.
  CHECK(check(m, *env(), shippedAllow(true), {.certify = false, .realSet = true}).find("connected")->pass);
}

TEST_CASE("a row of 1x1 bricks holds itself by flush stops", "[car8][data]") {
  if (!std::getenv("BM_LDRAW_DIR")) SKIP("BM_LDRAW_DIR is not set");
  // Three 1x1 bricks side by side on a 2x4 brick: each square on its one stud is boxed by a neighbour.
  const Model m = loadText("car8_row.ldr", std::string(kBrick) +
                                               "1 1 -30 -24 -10 1 0 0 0 1 0 0 0 1 3005.dat\n"
                                               "1 1 -10 -24 -10 1 0 0 0 1 0 0 0 1 3005.dat\n"
                                               "1 1 10 -24 -10 1 0 0 0 1 0 0 0 1 3005.dat\n");
  const Report r = check(m, *env(), shippedAllow(), {.certify = false});
  INFO(format(r, m));
  CHECK(r.find("pivots")->pass);
}

TEST_CASE("a lone 1x1 brick on one stud turns freely", "[car8][data]") {
  if (!std::getenv("BM_LDRAW_DIR")) SKIP("BM_LDRAW_DIR is not set");
  const Model m = loadText("car8_lone.ldr", std::string(kBrick) + "1 1 -30 -24 -10 1 0 0 0 1 0 0 0 1 3005.dat\n");
  CHECK_FALSE(check(m, *env(), shippedAllow(), {.certify = false}).find("pivots")->pass);
}

TEST_CASE("a piece already crossing a neighbour is not held by a flush stop", "[car8][data]") {
  if (!std::getenv("BM_LDRAW_DIR")) SKIP("BM_LDRAW_DIR is not set");
  // The second 1x1 brick sits 4 LDU into the first: turning it either way "hits", but so does standing still.
  const Model m = loadText("car8_crossing.ldr", "1 1 0 0 0 1 0 0 0 1 0 0 0 1 3005.dat\n1 1 16 0 0 1 0 0 0 1 0 0 0 1 3005.dat\n");
  collide::World world(m, env()->cache, env()->shapes);
  CHECK_FALSE(heldByFlushStop(world, {1}, Vec3{16, 0, 0}, Vec3{0, 1, 0}));
}
