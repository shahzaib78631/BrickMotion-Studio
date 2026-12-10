// Dragging a selection seats it by any of its free connectors, not only the grabbed piece's:
// the front of a foot (from a sheep build) slid away and dragged back, grabbed by each piece the
// pointer can take, settles back on the heel's studs under its hidden 2x3 plate.
#include <catch2/catch_test_macros.hpp>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <thread>
#include "bmapp/gizmo.h"
#include "bmapp/viewport.h"
#include "session_impl.h"

namespace {

struct FootPiece { const char* part; int color; double m[9]; double t[3]; bool front; };
const FootPiece kFoot[] = {
  {"3005.dat", 0, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {18.4515, 15.9997, 91.3144}, false},
  {"3005.dat", 0, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {78.4515, 15.9997, 91.3144}, false},
  {"85080.dat", 0, {-1, 0, 0, 0, 1, 0, 0, 0, -1}, {38.4515, 15.9997, 111.314}, false},
  {"85080.dat", 0, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {58.4515, 15.9997, 111.314}, false},
  {"60474.dat", 0, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {48.4515, 47.9997, 101.314}, false},
  {"60474.dat", 0, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {48.4515, 39.9997, 101.314}, false},
  {"27925.dat", 0, {-1, 0, 0, 0, 1, 0, 0, 0, -1}, {38.4515, 7.9997, 111.314}, false},
  {"27925.dat", 0, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {58.4515, 7.9997, 111.314}, false},
  {"25269.dat", 0, {1, 0, 0, 0, 1, 0, 0, 0, 1}, {78.4515, 7.9997, 91.3144}, false},
  {"25269.dat", 0, {0, 0, 1, 0, 1, 0, -1, 0, 0}, {18.4515, 7.9997, 91.3144}, false},
  {"3941.dat", 321, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {48.4515, 15.9997, 101.314}, false},
  {"18674.dat", 322, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {48.4515, 7.9997, 101.314}, false},
  {"6091.dat", 0, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {58.4515, 7.9997, 51.3144}, true},
  {"67810.dat", 0, {1, 0, 0, 0, 1, 0, 0, 0, 1}, {38.4514, 7.9997, 31.3139}, true},
  {"3710.dat", 0, {-1, 0, 0, 0, 1, 0, 0, 0, -1}, {48.4515, 47.9997, 51.3144}, true},
  {"2420.dat", 0, {0, 0, 1, 0, 1, 0, -1, 0, 0}, {58.4515, 39.9997, 51.3144}, true},
  {"2420.dat", 0, {-1, 0, 0, 0, 1, 0, 0, 0, -1}, {38.4515, 39.9997, 51.3144}, true},
  {"79491.dat", 0, {1, 0, 0, 0, 1, 0, 0, 0, 1}, {18.4514, 47.9997, 11.3144}, true},
  {"79491.dat", 0, {1, 0, 0, 0, 1, 0, 0, 0, 1}, {18.4514, 39.9997, 11.3139}, true},
  {"26603.dat", 0, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {48.4515, 7.9997, 51.3144}, true},
  {"3021.dat", 25, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {48.4515, 31.9997, 51.3144}, true},
  {"3021.dat", 25, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {48.4515, 23.9997, 51.3144}, true},
  {"6091.dat", 0, {0, 0, 1, 0, 1, 0, -1, 0, 0}, {38.4515, 7.9997, 51.3144}, true},
  {"67810.dat", 0, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {58.4514, 7.9997, 31.3144}, true},
  {"79491.dat", 0, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {78.4514, 47.9997, 11.3144}, true},
  {"79491.dat", 0, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {78.4514, 39.9997, 11.3144}, true},
  {"6091.dat", 0, {0, 0, -1, 0, 1, 0, 1, 0, 0}, {58.4515, 7.9997, 71.3144}, true},
  {"6091.dat", 0, {0, 0, 1, 0, 1, 0, -1, 0, 0}, {38.4515, 7.9997, 71.3144}, true},
};

bmapp::PlacementPreview awaitPreview(bmapp::Viewport& v, uint64_t id) {
  const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(10);
  while (std::chrono::steady_clock::now() < deadline) {
    v.draw(nullptr);
    const auto p = v.placementPreview();
    if (p.request >= id) return p;
    std::this_thread::sleep_for(std::chrono::microseconds(300));
  }
  return {};
}

}  // namespace

TEST_CASE("a dragged selection seats by a hidden piece's sockets", "[bmapp][placement][aim]") {
  int tried = 0, home = 0;
  // Views from the front, where the spot the front came from can be pointed at.
  for (const auto& [dx, dy] : {std::pair{0.0, 0.0}, std::pair{-200.0, 40.0}}) {
    bmapp::Session s;
    REQUIRE(s.newBlank().ok);
    std::vector<uint32_t> front;
    for (const auto& p : kFoot) {
      bmapp::PartPose pose;
      std::copy_n(p.m, 9, pose.rotation.m);
      pose.position = {p.t[0], p.t[1], p.t[2]};
      REQUIRE(s.placePart(p.part, p.color, pose, 0, s.generation(), s.version()).refused.empty());
      if (p.front) front.push_back(s.pieceCount() - 1);
    }
    auto& impl = s.impl();
    std::vector<bm::Xform> before;
    for (const auto& piece : impl.model->pieces()) before.push_back(piece.world);
    REQUIRE(s.move(front, {0, 0, -100}, false).refused.empty());
    bmapp::Viewport v(s);
    if (!v.ok()) SKIP("no Metal device");
    const double W = 1200, H = 800;
    v.resize(W, H, 1);
    if (dx != 0 || dy != 0) v.orbit(dx, dy);
    v.fitAll();
    for (int f = 0; f < 30; f++) {
      v.draw(nullptr);
      std::this_thread::sleep_for(std::chrono::milliseconds(20));
    }
    const auto camera = v.camera();
    for (uint32_t anchor : front) {
      v.clearPlacementPreview();
      for (int f = 0; f < 3; f++) v.draw(nullptr);
      const auto& piece = impl.model->pieces()[anchor];
      const auto box = impl.model->mesh(piece.part, *impl.full)->bounds.transformed(piece.world);
      // A point of the piece the pointer can take.
      bool found = false;
      bm::Vec3 point;
      bmapp::Vec2 grab{};
      for (int i = 1; i < 6 && !found; i++)
        for (int j = 1; j < 6 && !found; j++)
          for (int k = 0; k < 3 && !found; k++) {
            point = {box.min.x + (box.max.x - box.min.x) * i / 6, box.min.y + (box.max.y - box.min.y) * k / 2,
                     box.min.z + (box.max.z - box.min.z) * j / 6};
            grab = bmapp::projectPoint(camera, {W, H}, {point.x, point.y, point.z});
            found = v.pick(grab.x, grab.y) == anchor;
          }
      if (!found) continue;
      ++tried;
      bmapp::PlacementInput input;
      input.part = piece.part;
      input.anchor = anchor;
      input.grab = grab;
      input.selection = front;
      const auto at = bmapp::projectPoint(camera, {W, H}, {point.x, point.y, point.z + 100});
      const auto p = awaitPreview(v, v.previewPart(input, at));
      const auto& want = before[anchor].t;
      const double off = std::hypot(p.pose.position.x - want.x, p.pose.position.y - want.y, p.pose.position.z - want.z);
      if (p.state == bmapp::PlacementState::Snapped && off < 0.5) ++home;
    }
  }
  std::fprintf(stderr, "foot front back home %d/%d\n", home, tried);
  REQUIRE(tried >= 15);
  // Before carried connectors counted: 1 of 21. With them: 15 of 21.
  CHECK(home * 10 >= tried * 6);
}
