#include <catch2/catch_test_macros.hpp>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <string>
#include <unistd.h>
#include "bm/connect/graph.h"
#include "bm/io.h"

using namespace bm;
using namespace bm::connect;
namespace fs = std::filesystem;

namespace {
struct World {
  ldraw::Library lib{fs::path(BM_FIXTURES) / "lib"};
  ShadowLibrary shadow{fs::path(BM_FIXTURES) / "shadow"};
  ConnectorDb db{lib, shadow};

  Graph graph(const std::string& ldrawText) {
    static int counter = 0;
    const fs::path file = fs::temp_directory_path() / ("bm_graph_test_" + std::to_string(::getpid()) + "_" + std::to_string(counter++) + ".ldr");
    { std::ofstream out(file); out << ldrawText; }
    const Model model = io::load(file, lib);
    fs::remove(file);
    return buildGraph(model, db);
  }
};
const char* kId = "1 0 0 0 1 0 0 0 1";
std::string piece(const char* part, double x, double y, double z, const char* matrix = kId) {
  return "1 4 " + std::to_string(x) + " " + std::to_string(y) + " " + std::to_string(z) + " " + matrix + " " + part + "\n";
}
}  // namespace

TEST_CASE("two stacked bricks are one rigid body", "[graph]") {
  World w;
  const Graph g = w.graph(piece("c2x4.dat", 0, 0, 0) + piece("c2x4.dat", 0, -24, 0));
  REQUIRE(g.connections.size() == 1);
  REQUIRE((g.connections[0].a == 0 && g.connections[0].b == 1));
  REQUIRE(g.connections[0].joint.kind == JointKind::Fixed);
  REQUIRE(g.connections[0].mates == 8);
  REQUIRE((g.groups == 1 && g.bodies == 1 && g.largestGroup == 2 && g.attached == 2 && g.withoutConnectors == 0));
  REQUIRE(g.group[0] == g.group[1]);
  REQUIRE(g.body[0] == g.body[1]);
}

TEST_CASE("a brick on a single stud can turn: one group, two bodies", "[graph]") {
  World w;
  const Graph g = w.graph(piece("c2x4.dat", 0, 0, 0) + piece("c1x1.dat", -30, -24, -10));
  REQUIRE(g.connections.size() == 1);
  REQUIRE(g.connections[0].joint.kind == JointKind::Revolute);
  REQUIRE((g.groups == 1 && g.bodies == 2));
  REQUIRE(g.body[0] != g.body[1]);
}

TEST_CASE("a brick on a sideways stud joins", "[graph]") {
  World w;
  const Graph g = w.graph(piece("snot.dat", 0, 0, 0) + piece("c1x1.dat", 34, 12, 0, "0 -1 0 1 0 0 0 0 1"));
  REQUIRE(g.connections.size() == 1);
  REQUIRE(g.groups == 1);
}

TEST_CASE("separate stacks are separate groups", "[graph]") {
  World w;
  const Graph g = w.graph(piece("c2x4.dat", 0, 0, 0) + piece("c2x4.dat", 0, -24, 0) + piece("c2x4.dat", 500, 0, 0) + piece("c2x4.dat", 500, -24, 0) + piece("c1x1.dat", 1000, 0, 0));
  REQUIRE(g.connections.size() == 2);
  REQUIRE((g.groups == 3 && g.largestGroup == 2 && g.attached == 4));
  REQUIRE(g.group[0] != g.group[2]);
}

TEST_CASE("bricks side by side, or just not touching, are not joined", "[graph]") {
  World w;
  REQUIRE(w.graph(piece("c2x4.dat", 0, 0, 0) + piece("c2x4.dat", 80, 0, 0)).connections.empty());
  REQUIRE(w.graph(piece("c2x4.dat", 0, 0, 0) + piece("c2x4.dat", 0, -30, 0)).connections.empty());   // 6 LDU of air between
  REQUIRE(w.graph(piece("c2x4.dat", 0, 0, 0) + piece("c2x4.dat", 10, -24, 0)).connections.empty());   // half a stud off
}

TEST_CASE("a duplicated piece is not joined to its twin", "[graph][focus]") {
  World w;
  const Graph g = w.graph(piece("c2x4.dat", 0, 0, 0) + piece("c2x4.dat", 0, 0, 0) + piece("c2x4.dat", 0, -24, 0));
  REQUIRE(g.connections.size() == 2);
  for (const Connection& c : g.connections) REQUIRE(c.b == 2);
  REQUIRE(g.groups == 1);
}

TEST_CASE("a part with no connector data is counted", "[graph]") {
  World w;
  const Graph g = w.graph(piece("plain.dat", 0, 0, 0) + piece("c1x1.dat", 0, -24, 0) + piece("nosuch.dat", 0, -48, 0));
  REQUIRE(g.withoutConnectors == 2);
  REQUIRE(g.connections.empty());
  REQUIRE(g.groups == 3);
  REQUIRE(w.graph("").groups == 0);
}

TEST_CASE("ten thousand bricks build quickly", "[graph][focus]") {
  World w;
  std::string text;
  for (int i = 0; i < 100; i++)
    for (int j = 0; j < 50; j++) text += piece("c2x4.dat", i * 80, 0, j * 40) + piece("c2x4.dat", i * 80, -24, j * 40);
  const auto t0 = std::chrono::steady_clock::now();
  const Graph g = w.graph(text);
  const double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
  REQUIRE(g.connections.size() == 5000);
  REQUIRE((g.groups == 5000 && g.bodies == 5000));
#ifndef BM_SANITIZED
  REQUIRE(seconds < 2.0);
#else
  (void)seconds;
#endif
}

TEST_CASE("flexible segments and primitives placed as pieces are marked", "[graph][segments]") {
  World w;
  const Graph g = w.graph(piece("c2x4.dat", 0, 0, 0) + piece("seg.dat", 200, 0, 0) + piece("segold.dat", 300, 0, 0) + piece("box.dat", 400, 0, 0) + piece("plain.dat", 500, 0, 0));
  REQUIRE(g.isSegment == std::vector<uint8_t>{0, 1, 1, 1, 0});
  REQUIRE(g.segments == 3);
}

TEST_CASE("anything the library marks as not for use on its own is a segment", "[graph][segments]") {
  World w;
  const ldraw::Library model = w.lib.withInline(ldraw::parseMpd("0 FILE main.ldr\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 8258 - ls70.dat\n1 4 50 0 0 1 0 0 0 1 0 0 0 1 cable.dat\n1 4 90 0 0 1 0 0 0 1 0 0 0 1 mine.dat\n0 FILE 8258 - ls70.dat\n3 16 0 0 0 1 0 0 0 0 1\n0 FILE mine.dat\n0 My own part\n3 16 0 0 0 1 0 0 0 0 1\n", "m.mpd"));
  const Graph g = w.graph("0 FILE main.ldr\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 8258 - ls70.dat\n1 4 50 0 0 1 0 0 0 1 0 0 0 1 cable.dat\n1 4 90 0 0 1 0 0 0 1 0 0 0 1 mine.dat\n0 FILE 8258 - ls70.dat\n3 16 0 0 0 1 0 0 0 0 1\n0 FILE mine.dat\n0 My own part\n3 16 0 0 0 1 0 0 0 0 1\n");
  REQUIRE(g.isSegment == std::vector<uint8_t>{1, 1, 0});
}

TEST_CASE("a run of hose segments is one flexible element joined to the parts at its ends", "[graph][flexible]") {
  World w;
  const Graph g = w.graph(piece("c1x1.dat", 0, 0, 0) + piece("seg.dat", 20, 0, 0) + piece("seg.dat", 30, 0, 0) + piece("seg.dat", 40, 0, 0) + piece("c1x1.dat", 60, 0, 0));
  REQUIRE(g.groups == 1);
  REQUIRE(g.flexibleRuns == 1);
  REQUIRE(g.bodies == 5);  // nothing here is rigidly joined
  REQUIRE(std::count_if(g.connections.begin(), g.connections.end(), [](const Connection& c) { return c.joint.kind == JointKind::Flexible; }) == 4);
  REQUIRE(g.attached == 5);
}

TEST_CASE("a hose that reaches nothing is still one element, and two hoses are two", "[graph][flexible]") {
  World w;
  const Graph g = w.graph(piece("seg.dat", 0, 0, 0) + piece("seg.dat", 10, 0, 0) + piece("seg.dat", 500, 0, 0) + piece("seg.dat", 510, 0, 0) + piece("c2x4.dat", 2000, 0, 0));
  REQUIRE(g.flexibleRuns == 2);
  REQUIRE(g.groups == 3);
  // A lone segment next to a part does not get glued to something far away.
  const Graph far = w.graph(piece("c1x1.dat", 0, 0, 0) + piece("seg.dat", 300, 0, 0));
  REQUIRE(far.groups == 2);
}

TEST_CASE("each mate leaves a zone around it for the collision check", "[graph][zones]") {
  World w;
  const Graph g = w.graph(piece("c2x4.dat", 0, 0, 0) + piece("c2x4.dat", 0, -24, 0));
  REQUIRE(g.connections.size() == 1);
  REQUIRE(g.connections[0].zoneCount == 8);
  REQUIRE(g.zones.size() == 8);
  for (uint32_t i = g.connections[0].firstZone; i < g.connections[0].firstZone + g.connections[0].zoneCount; i++) {
    const MateZone& z = g.zones[i];
    REQUIRE(z.radius == 8);  // a stud's 6 plus the pad
    REQUIRE(std::abs(length(z.b - z.a) - 4) < 1e-9);  // a stud's length
    REQUIRE((std::min(z.a.y, z.b.y) > -4.01 && std::max(z.a.y, z.b.y) < 0.01));  // between the two bricks
  }
  REQUIRE(w.graph(piece("c2x4.dat", 0, 0, 0) + piece("c2x4.dat", 500, 0, 0)).zones.empty());
}

TEST_CASE("gears in mesh are a coupling, not a joint", "[graph][meshes]") {
  World w;
  kin::GearDb gears;
  // The 1x1 fixture brick stands in for a gear on a vertical shaft: radius 9.5, so two of them mesh 19 apart.
  REQUIRE(gears.load(R"({"parts":{"3005":[{"kind":"spur","teeth":8,"axis":[0,1,0],"centre":[0,12,0],"pitchRadius":9.5,"width":24}]}})") == 1);
  static int counter = 0;
  const fs::path file = fs::temp_directory_path() / ("bm_graph_mesh_test_" + std::to_string(::getpid()) + "_" + std::to_string(counter++) + ".ldr");
  { std::ofstream out(file); out << piece("3005.dat", 0, 0, 0) + piece("3005.dat", 19, 0, 0) + piece("3005.dat", 200, 0, 0); }
  const Model model = io::load(file, w.lib);
  fs::remove(file);
  const Graph g = buildGraph(model, w.db, &gears);
  REQUIRE(g.meshes.size() == 1);
  REQUIRE((g.meshes[0].a == 0 && g.meshes[0].b == 1));
  REQUIRE(g.meshZones.size() == 1);
  REQUIRE(g.meshZones[0].radius > 8);
  REQUIRE(g.group[0] != g.group[1]);  // each gear is held by its own shaft
  REQUIRE(buildGraph(model, w.db).meshes.empty());
}

TEST_CASE("obsolete tilde parts are rigid parts, not flexible segments", "[graph][segments]") {
  World w;
  const std::string mpd =
      "0 FILE main.ldr\n"
      "1 4 0 0 0 1 0 0 0 1 0 0 0 1 c1x1.dat\n"
      "1 4 10 0 0 1 0 0 0 1 0 0 0 1 obs_desc.dat\n"
      "1 4 20 0 0 1 0 0 0 1 0 0 0 1 obs_cat.dat\n"
      "1 4 30 0 0 1 0 0 0 1 0 0 0 1 seg.dat\n"
      "0 FILE obs_desc.dat\n"
      "0 ~Plate 1 x 1 (Obsolete)\n"
      "3 16 0 0 0 1 0 0 0 0 1\n"
      "0 FILE obs_cat.dat\n"
      "0 ~Legacy Part\n"
      "0 !CATEGORY Obsolete\n"
      "3 16 0 0 0 1 0 0 0 0 1\n";
  const Graph g = w.graph(mpd);
  REQUIRE(g.isSegment == std::vector<uint8_t>{0, 0, 0, 1});
  REQUIRE(g.segments == 1);
  // Only the true flexible segment gets a flexible edge; obsolete parts must not.
  for (const Connection& c : g.connections) {
    if (c.joint.kind == JointKind::Flexible) REQUIRE((c.a == 3 || c.b == 3));
  }
}

TEST_CASE("bare stickers bond to their host surface without welding touching neighbours", "[graph][stickers]") {
  World w;
  // Two adjacent 1x1 bricks (c1x1: x in [-10..10], y in [0..24], z in [-10..10]), brick 0 at x=0,
  // brick 1 touching it at x=20. Sticker A sits flush on the front wall (z=-10) of brick 0;
  // Sticker B floats 3 LDU in front of brick 0 (z=-13).
  const std::string mpd =
      "0 FILE main.ldr\n"
      "1 4 0 0 0 1 0 0 0 1 0 0 0 1 c1x1.dat\n"
      "1 4 20 0 0 1 0 0 0 1 0 0 0 1 c1x1.dat\n"
      "1 15 0 12 -10 1 0 0 0 1 0 0 0 1 test_sticker.dat\n"
      "1 15 0 12 -13 1 0 0 0 1 0 0 0 1 test_sticker.dat\n"
      "0 FILE test_sticker.dat\n"
      "0 Sticker 1 x 1 Test\n"
      "0 !CATEGORY Sticker\n"
      "4 16 -8 -8 0 8 -8 0 8 8 0 -8 8 0\n"
      "4 16 -8 8 -0.25 8 8 -0.25 8 -8 -0.25 -8 -8 -0.25\n";
  const Graph g = w.graph(mpd);
  REQUIRE(g.isSegment == std::vector<uint8_t>{0, 0, 0, 0});
  REQUIRE(g.connections.size() == 1);
  REQUIRE(g.connections[0].a == 0);
  REQUIRE(g.connections[0].b == 2);
  REQUIRE(g.connections[0].joint.kind == JointKind::Fixed);
  REQUIRE(g.connections[0].zoneCount == 1);
  REQUIRE(g.releases.size() == g.zones.size());
  REQUIRE(g.releases[g.connections[0].firstZone].kind == ReleaseKind::Any);
  REQUIRE(g.group[0] == g.group[2]);  // sticker bonded to host brick 0
  REQUIRE(g.body[0] == g.body[2]);    // rigid body with host
  REQUIRE(g.group[0] != g.group[1]);  // touching neighbour brick 1 not welded
  REQUIRE(g.group[3] != g.group[0]);  // floating sticker stays unjoined
}
