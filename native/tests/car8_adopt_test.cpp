#include <catch2/catch_test_macros.hpp>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <memory>
#include "bm/gen/car8/adopt.h"
#include "bm/gen/car8/look.h"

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

Model model(const std::vector<std::pair<std::string, Vec3>>& parts) {
  Model::Data d{{}, {}, {}, env()->library.withInline({}), {}};
  for (const auto& [part, at] : parts) {
    bm::Piece p;
    p.id = std::to_string(d.pieces.size());
    p.part = part;
    p.color = 4;
    p.world.t = at;
    d.pieces.push_back(std::move(p));
  }
  return Model(std::move(d));
}
}  // namespace

TEST_CASE("a piece standing where it fits is adopted; one floating half a plate off is left", "[car8][data][adopt]") {
  NEED_LDRAW;
  const Model m = model({{"3001.dat", {0, 0, 0}}, {"3023.dat", {-20, -8, -10}}, {"3023.dat", {-20, -12, 10}}});
  Builder b(*env());
  const Adopted a = adopt(b, *env(), m, 0);
  CHECK(a.order.size() == 2);
  CHECK(a.left.count(2) == 1);
  CHECK(a.moved.empty());
}

TEST_CASE("reseat moves a floating piece the nearest way onto what is there", "[car8][data][adopt]") {
  NEED_LDRAW;
  const Model m = model({{"3001.dat", {0, 0, 0}}, {"3023.dat", {-20, -12, 10}}});
  Builder b(*env());
  AdoptOptions o;
  o.reseat = true;
  const Adopted a = adopt(b, *env(), m, 0, o);
  REQUIRE(a.order.size() == 2);
  REQUIRE(a.moved.count(1) == 1);
  CHECK(std::abs(a.moved.at(1).t.y - -8) < 1e-9);  // down 4 onto the studs, not sideways
  CHECK(std::abs(a.moved.at(1).t.z - 10) < 1e-9);
}

TEST_CASE("passesThrough: a second brick in the same place does, one stacked on top does not", "[car8][data][adopt]") {
  NEED_LDRAW;
  Builder b(*env());
  b.root("3001", 4, Xform{}, "chassis");
  Xform same, above;
  above.t = {0, -24, 0};
  CHECK(passesThrough(*env(), b, "3001", 4, same));
  CHECK_FALSE(passesThrough(*env(), b, "3001", 4, above));
  Xform across;  // a 1x2 plate pushed half into the brick's side
  across.t = {-40, 4, 0};
  CHECK(passesThrough(*env(), b, "3023", 4, across));
}

TEST_CASE("passesThrough counts only the pieces it is told to judge against", "[car8][data][adopt]") {
  NEED_LDRAW;
  Builder b(*env());
  b.root("3001", 4, Xform{}, "chassis");
  const std::vector<bool> none{false}, all{true};
  CHECK_FALSE(passesThrough(*env(), b, "3001", 4, Xform{}, &none));  // the same car's own piece
  CHECK(passesThrough(*env(), b, "3001", 4, Xform{}, &all));
}

TEST_CASE("surface maps see a brick's top, its sides and nothing beside it", "[car8][data][look]") {
  NEED_LDRAW;
  const Model m = model({{"3001.dat", {0, 0, 0}}});
  const SurfaceMaps s = surfaceMaps(m, env()->cache);
  const auto cell = [&](double v, double lo) { return static_cast<size_t>((v - lo) / s.cell); };
  const size_t z0 = cell(0, s.lo.z);
  const size_t z10 = cell(10, s.lo.z);
  CHECK(std::abs(s.top[z0 * s.nx + cell(0, s.lo.x)] - 0) < 0.5);       // between the studs
  CHECK(std::abs(s.top[z10 * s.nx + cell(10, s.lo.x)] - -4) < 0.5);    // a stud's top (3001 is 4x2 along X)
  CHECK(std::isnan(s.top[z0 * s.nx + cell(-60, s.lo.x)]));             // beside the brick
  CHECK(s.topColour[z0 * s.nx + cell(0, s.lo.x)] == 4);
  CHECK(std::abs(s.right[z0 * s.ny + cell(12, s.lo.y)] - 40) < 0.5);   // its +X face
  CHECK(std::abs(s.left[z0 * s.ny + cell(12, s.lo.y)] - -40) < 0.5);
  CHECK(std::isnan(s.right[cell(60, s.lo.z) * s.ny + cell(12, s.lo.y)]));  // past its end
}
