#include <catch2/catch_test_macros.hpp>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <memory>
#include <set>
#include "bm/gen/car8/gates.h"
#include "bm/gen/car8/keepout.h"
#include "bm/gen/car8/spine.h"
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
#define NEED_LDRAW \
  if (!std::getenv("BM_LDRAW_DIR")) SKIP("BM_LDRAW_DIR is not set")
}  // namespace

TEST_CASE("wheelKeepOuts finds 4 tyres on the Speed Champions spine and catches an intruding plate", "[car8][data]") {
  NEED_LDRAW;
  Builder b(*env());
  Spine s;
  REQUIRE(buildSpine(b, CarSpec{}, s));
  const fs::path p = fs::temp_directory_path() / "car8_keepout_clean.ldr";
  std::ofstream(p) << b.ldr();
  const Model clean = io::load(p, env()->library, &env()->cache);
  const auto kos = wheelKeepOuts(clean, *env());
  REQUIRE(kos.size() == 4);
  const Allow allow = loadAllowFile(env()->repo / "native" / "data" / "car8" / "allow.json");
  const Report okRep = check(clean, *env(), allow, {.certify = false, .keepOuts = kos});
  INFO(format(okRep, clean));
  CHECK(okRep.find("keepout")->pass);

  // Now inject a 1x1 plate (3024) right inside the front-right tyre's swept volume (x=76, y=18, z=-100)!
  const fs::path pBad = fs::temp_directory_path() / "car8_keepout_bad.ldr";
  std::ofstream(pBad) << b.ldr() << "1 4 76 5 -100 1 0 0 0 1 0 0 0 1 3024.dat\n";
  const Model bad = io::load(pBad, env()->library, &env()->cache);
  const auto kosBad = wheelKeepOuts(bad, *env());
  const Report badRep = check(bad, *env(), allow, {.certify = false, .keepOuts = kosBad});
  const GateResult* ko = badRep.find("keepout");
  REQUIRE(ko);
  CHECK_FALSE(ko->pass);
  REQUIRE_FALSE(ko->faults.empty());
  CHECK(ko->faults.front().what.find("3024") != std::string::npos);
}

TEST_CASE("76897 Audi quattro has 4 tyre keep-outs and none is violated", "[car8][data][omr]") {
  NEED_LDRAW;
  const char* data = std::getenv("BM_DATA_DIR");
  const fs::path file = fs::path(data ? data : "/Users/mac/Projects/BrickMotion-Data") / "omr" / "models" / "76897-1" / "76897-1.mpd";
  if (!fs::exists(file)) SKIP("76897 not in BM_DATA_DIR");
  std::ifstream in(file);
  std::string line, text, current;
  std::set<std::pair<std::string, std::string>> seen;
  while (std::getline(in, line)) {
    if (line.rfind("0 FILE ", 0) == 0) current = line;
    if (line.rfind("1 ", 0) == 0 && !seen.insert({current, line}).second) continue;
    text += line + "\n";
  }
  const fs::path p = fs::temp_directory_path() / "car8_76897_ko.mpd";
  std::ofstream(p) << text;
  const Model m = io::load(p, env()->library, &env()->cache);
  const auto kos = wheelKeepOuts(m, *env(), 1.5);
  REQUIRE(kos.size() == 4);
  const Allow allow = loadAllowFile(env()->repo / "native" / "data" / "car8" / "allow.json", true);
  const Report r = check(m, *env(), allow, {.certify = false, .realSet = true, .keepOuts = kos});
  INFO(format(r, m));
  CHECK(r.find("keepout")->pass);
}

TEST_CASE("offroad_4x4 lifted ladder spine builds cleanly and passes every hard gate including keepouts", "[car8][data]") {
  NEED_LDRAW;
  CarSpec spec;
  spec.chassis = "offroad_4x4";
  spec.checkOverlaps = true;
  Builder b(*env());
  b.setCheckOverlaps(true);
  Spine s;
  const bool ok = buildSpine(b, spec, s);
  INFO(b.error());
  REQUIRE(ok);
  CHECK(s.wheelbase == 200);
  const fs::path p = fs::temp_directory_path() / "car8_offroad_spine.ldr";
  std::ofstream(p) << b.ldr();
  const Model m = io::load(p, env()->library, &env()->cache);
  const auto kos = wheelKeepOuts(m, *env());
  CHECK(kos.size() == 4);
  const Allow allow = loadAllowFile(env()->repo / "native" / "data" / "car8" / "allow.json");
  const Report r = check(m, *env(), allow, {.certify = false, .keepOuts = kos});
  INFO(format(r, m));
  CHECK(r.pass());
}
