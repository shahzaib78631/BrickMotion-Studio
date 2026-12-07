#include <catch2/catch_test_macros.hpp>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <memory>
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
}  // namespace

TEST_CASE("the spine alone passes every hard gate and is no wider than the kit's wheels", "[car8][data]") {
  if (!std::getenv("BM_LDRAW_DIR")) SKIP("BM_LDRAW_DIR is not set");
  Builder b(*env());
  Spine s;
  const bool built = buildSpine(b, CarSpec{}, s);
  INFO(b.error());
  REQUIRE(built);
  CHECK(b.pieces().size() == 3 + 4 * 5);
  CHECK(s.wheelbase == 200);
  const fs::path p = fs::temp_directory_path() / "car8_spine.ldr";
  std::ofstream(p) << b.ldr();
  const Model m = io::load(p, env()->library, &env()->cache);
  const Report r = check(m, *env(), loadAllowFile(env()->repo / "native" / "data" / "car8" / "allow.json"), {.certify = false});
  INFO(format(r, m));
  CHECK(r.pass());
  CHECK(r.find("connected")->suppressed == 0);
  CHECK(r.find("overlaps")->suppressed == 0);
  const Box box = m.bounds(env()->cache);
  CHECK(box.max.x - box.min.x <= 200);  // tyres stand 1 stud out each side of the 8-wide body
}
