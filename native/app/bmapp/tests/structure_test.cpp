// Step commands: insert, delete, move, split, merge, fields, move pieces to a step, reorder.
#include <catch2/catch_test_macros.hpp>
#include "bmapp/session.h"
#include "commands.h"
#include "session_impl.h"

#include "structure_fixture.h"

using namespace structure;


namespace {
struct Fixture {
  bmapp::Session s;
  Fixture() { REQUIRE(s.open(fixture().string()).ok); }
};
}  // namespace

TEST_CASE("insert, delete, move steps and undo", "[bmapp][structure]") {
  Fixture f;
  bmapp::Session& s = f.s;
  const std::string original = plan(s).dump();
  REQUIRE(s.stepCount() == 2);
  s.insertStep(1);
  CHECK(s.stepCount() == 3);
  CHECK(s.undoName() == "Insert Step");
  s.undo();
  CHECK(plan(s).dump() == original);

  s.deleteStep(0);
  CHECK(s.stepCount() == 1);
  CHECK(s.undoName() == "Delete Step");
  const Json p = plan(s);
  CHECK(ids(p["steps"][0]) == std::vector<std::string>{"a", "b", "u1", "u2", "c"});
  CHECK(p["steps"][0]["notes"] == "one\ntwo");
  const uint64_t v = s.version();
  const bmapp::Changed refused = s.deleteStep(0);
  CHECK(refused.refused == "A model needs at least one step.");
  CHECK(s.version() == v);
  s.undo();
  CHECK(plan(s).dump() == original);

  s.moveStep(0, 1);
  CHECK(s.undoName() == "Move Step");
  CHECK(ids(plan(s)["steps"][1]) == std::vector<std::string>{"a", "b"});
  s.undo();
  CHECK(plan(s).dump() == original);
}

TEST_CASE("split and merge", "[bmapp][structure]") {
  Fixture f;
  bmapp::Session& s = f.s;
  const std::string original = plan(s).dump();
  s.splitStep(0, pieces(s, "b"));
  CHECK(s.undoName() == "Split Step");
  Json p = plan(s);
  CHECK(ids(p["steps"][0]) == std::vector<std::string>{"a"});
  CHECK(ids(p["steps"][1]) == std::vector<std::string>{"b"});
  CHECK(p["steps"][0]["title"] == "First");
  CHECK_FALSE(p["steps"][1].contains("title"));
  s.mergeSteps(0);
  CHECK(s.undoName() == "Merge Steps");
  p = plan(s);
  CHECK(ids(p["steps"][0]) == std::vector<std::string>{"a", "b"});
  CHECK(p["steps"][0]["title"] == "First");
  CHECK(s.stepCount() == 2);
  s.undo();
  s.undo();
  CHECK(plan(s).dump() == original);
  CHECK_FALSE(s.splitStep(0, pieces(s, "c")).refused.empty());  // none of that step's pieces
  CHECK_FALSE(s.splitStep(0, {pieces(s, "a")[0], pieces(s, "b")[0]}).refused.empty());  // all of them
}

TEST_CASE("timeline split and new-step moves preserve order and undo atomically", "[bmapp][structure]") {
  Fixture f;
  bmapp::Session& s = f.s;
  auto f0 = s.stepFields(0);
  f0.pauseAfter = 1.6;
  s.setStepFields(0, f0, false);
  const auto original = plan(s).dump();
  const auto depth = s.undoDepth();

  REQUIRE(s.splitStepAt(0, 1).refused.empty());
  CHECK(s.undoDepth() == depth + 1);
  CHECK(s.stepFields(0).pauseAfter == 0);
  CHECK(s.stepFields(1).pauseAfter == 1.6);
  CHECK(ids(plan(s)["steps"][1]) == std::vector<std::string>{"b"});
  s.undo();
  CHECK(plan(s).dump() == original);

  auto moving = pieces(s, "b");
  const auto c = pieces(s, "c");
  moving.insert(moving.end(), c.begin(), c.end());
  REQUIRE(s.moveToNewStep(moving, 1).refused.empty());
  CHECK(s.undoDepth() == depth + 1);
  CHECK(s.stepCount() == 3);
  CHECK(ids(plan(s)["steps"][1]) == std::vector<std::string>{"b", "c"});
  s.undo();
  CHECK(plan(s).dump() == original);
}

TEST_CASE("several steps' pauses change as one edit", "[bmapp][structure]") {
  Fixture f;
  bmapp::Session& s = f.s;
  const auto original = plan(s).dump();
  const size_t depth = s.undoDepth();

  REQUIRE(s.setStepPauses({{0, 1.5}, {1, 0}}).refused.empty());
  CHECK(s.undoDepth() == depth + 1);
  CHECK(s.undoName() == "Change Pauses");
  CHECK(plan(s)["steps"][0]["pauseAfter"] == 1.5);
  CHECK(plan(s)["steps"][0]["noPause"] == true);
  CHECK_FALSE(plan(s)["steps"][1].contains("pauseAfter"));
  CHECK(plan(s)["steps"][1]["noPause"] == true);
  s.undo();
  CHECK(plan(s).dump() == original);

  // Nothing to do, or a step that is not there: no edit at all.
  s.setStepPauses({});
  s.setStepPauses({{0, 1}, {99, 1}});
  CHECK(plan(s).dump() == original);
  CHECK(s.undoDepth() == depth);

  s.setStepPauses({{0, 0}, {1, 0}});
  CHECK(s.undoName() == "Delete Pauses");
}

TEST_CASE("step fields coalesce while continuing", "[bmapp][structure]") {
  Fixture f;
  bmapp::Session& s = f.s;
  const size_t depth = s.undoDepth();
  bmapp::StepFields fields = s.stepFields(0);
  CHECK(fields.title == "First");
  fields.title = "A";
  s.setStepFields(0, fields, true);  // every call of one editing session continues, as a drag's do
  fields.title = "Ab";
  s.setStepFields(0, fields, true);
  fields.title = "Abc";
  s.setStepFields(0, fields, true);
  s.endGesture();
  CHECK(s.undoDepth() == depth + 1);
  CHECK(s.undoName() == "Edit Step");
  CHECK(plan(s)["steps"][0]["title"] == "Abc");
  s.undo();
  CHECK(plan(s)["steps"][0]["title"] == "First");

  fields = s.stepFields(0);
  fields.pauseAfter = 12.34;
  s.setStepFields(0, fields, false);
  CHECK(plan(s)["steps"][0]["pauseAfter"] == 10);
  fields.pauseAfter = 0.25;
  s.setStepFields(0, fields, false);
  CHECK(plan(s)["steps"][0]["pauseAfter"] == 0.3);
  fields.pauseAfter = 0;
  s.setStepFields(0, fields, false);
  CHECK_FALSE(plan(s)["steps"][0].contains("pauseAfter"));
  fields.title = std::string(100, 'x');
  s.setStepFields(0, fields, false);
  CHECK(plan(s)["steps"][0]["title"].get<std::string>().size() == 80);
  fields.title = "  ";
  s.setStepFields(0, fields, false);
  CHECK_FALSE(plan(s)["steps"][0].contains("title"));
  const uint64_t v = s.version();
  s.setStepFields(0, s.stepFields(0), false);  // no change: no undo step
  CHECK(s.version() == v);
}

TEST_CASE("arrival pins survive hold edits and a picked group moves in one undo", "[bmapp][structure]") {
  Fixture f;
  auto& s = f.s;
  const auto original = plan(s).dump();
  const auto a = pieces(s, "a");
  const auto c = pieces(s, "c");
  REQUIRE_FALSE(a.empty());
  REQUIRE_FALSE(c.empty());
  REQUIRE(s.setArrivalPinned(a, true).refused.empty());
  CHECK(s.arrivalPins() == a);
  auto fields = s.stepFields(0);
  fields.pauseAfter = 0.8;
  REQUIRE(s.setStepFields(0, fields, false).refused.empty());
  CHECK(s.arrivalPins() == a);
  s.undo();
  s.undo();
  CHECK(plan(s).dump() == original);

  auto group = a;
  group.insert(group.end(), c.begin(), c.end());
  const size_t depth = s.undoDepth();
  REQUIRE(s.moveArrival(group, 0, 1, true).refused.empty());
  CHECK(s.undoDepth() == depth + 1);
  CHECK(ids(plan(s)["steps"][0]) == std::vector<std::string>{"a", "c", "b"});
  CHECK(s.arrivalPins().size() == group.size());
  s.undo();
  CHECK(plan(s).dump() == original);
}

TEST_CASE("placing a catalogue part at a timeline insertion is one undo", "[bmapp][structure]") {
  Fixture fixture;
  auto& s = fixture.s;
  const auto original = plan(s).dump();
  const auto depth = s.undoDepth();
  const auto revision = s.version();
  const bmapp::PartPose pose{{}, {160, -24, 0}};
  REQUIRE(s.placePartBefore("3005.dat", 14, pose, 0, 1, s.generation(), revision).refused.empty());
  const auto items = s.stepItems(0);
  REQUIRE(items.size() == 3);
  CHECK(items[1].name == "3005.dat");
  CHECK(items[1].color == 14);
  CHECK(s.selection() == items[1].pieces);
  CHECK(s.undoDepth() == depth + 1);
  s.undo();
  CHECK(plan(s).dump() == original);
}

TEST_CASE("pin order marks the items", "[bmapp][structure]") {
  Fixture f;
  bmapp::Session& s = f.s;
  bmapp::StepFields fields = s.stepFields(0);
  fields.pinOrder = true;
  s.setStepFields(0, fields, false);
  Json p = plan(s);
  CHECK(p["steps"][0]["pinOrder"] == true);
  for (const Json& i : p["steps"][0]["pieces"]) CHECK(i["assembly"]["root"] == true);
  CHECK(s.stepFields(0).pinOrder);
  fields.pinOrder = false;
  s.setStepFields(0, fields, false);
  p = plan(s);
  CHECK_FALSE(p["steps"][0].contains("pinOrder"));
  for (const Json& i : p["steps"][0]["pieces"]) CHECK_FALSE(i.contains("assembly"));
}

TEST_CASE("releasing an arrival pin clears step pinOrder while keeping sibling pins", "[bmapp][structure]") {
  Fixture f;
  bmapp::Session& s = f.s;
  bmapp::StepFields fields = s.stepFields(0);
  fields.pinOrder = true;
  REQUIRE(s.setStepFields(0, fields, false).refused.empty());
  REQUIRE(s.stepFields(0).pinOrder);
  const auto a = pieces(s, "a");
  const auto b = pieces(s, "b");
  REQUIRE(s.setArrivalPinned(a, false).refused.empty());
  CHECK_FALSE(s.stepFields(0).pinOrder);
  CHECK(s.arrivalPins() == b);
}

TEST_CASE("toggling pinOrder on then off in one open gesture still invalidates planInputs", "[bmapp][structure]") {
  Fixture f;
  bmapp::Session& s = f.s;
  const uint64_t initialInputs = s.impl().planInputs;
  bmapp::StepFields fields = s.stepFields(0);
  fields.pinOrder = true;
  REQUIRE(s.setStepFields(0, fields, true).refused.empty());
  const uint64_t afterOn = s.impl().planInputs;
  CHECK(afterOn > initialInputs);
  fields.pinOrder = false;
  REQUIRE(s.setStepFields(0, fields, true).refused.empty());
  CHECK(s.impl().planInputs > afterOn);
}

TEST_CASE("timeline-ordered arrival pinning, moving and reordering align step items first", "[bmapp][structure]") {
  Fixture f;
  bmapp::Session& s = f.s;
  const auto a = pieces(s, "a");
  const auto b = pieces(s, "b");
  // Timeline order is [b, a], reversed from file order [a, b].
  bmapp::PieceList timelineOrder;
  timelineOrder.insert(timelineOrder.end(), b.begin(), b.end());
  timelineOrder.insert(timelineOrder.end(), a.begin(), a.end());

  // Pinning `a` in timeline order aligns step 0 to [b, a] before pinning `a`.
  REQUIRE(s.setArrivalPinnedInOrder(a, true, timelineOrder).refused.empty());
  CHECK(ids(plan(s)["steps"][0]) == std::vector<std::string>{"b", "a"});
  CHECK(s.arrivalPins() == pieces(s, "a"));
  s.undo();
  CHECK(ids(plan(s)["steps"][0]) == std::vector<std::string>{"a", "b"});

  // Moving `a` to timeline slot 0 (before `b`) with force aligns first, then moves `a` before `b` and pins it.
  REQUIRE(s.moveArrivalInOrder(a, 0, 0, true, timelineOrder).refused.empty());
  CHECK(ids(plan(s)["steps"][0]) == std::vector<std::string>{"a", "b"});
  CHECK(s.arrivalPins() == pieces(s, "a"));
  s.undo();

  // Reordering arrival 1 (`a` in timeline [b, a]) to slot 0 moves `a` before `b` and pins only `a`.
  REQUIRE(s.reorderArrivalInOrder(0, 1, 0, timelineOrder).refused.empty());
  CHECK(ids(plan(s)["steps"][0]) == std::vector<std::string>{"a", "b"});
  CHECK(s.arrivalPins() == pieces(s, "a"));
  CHECK_FALSE(s.stepFields(0).pinOrder);
}

TEST_CASE("move pieces to step", "[bmapp][structure]") {
  Fixture f;
  bmapp::Session& s = f.s;
  s.moveToStep(pieces(s, "a"), 1);
  CHECK(s.undoName() == "Move Piece to Step 2");
  CHECK(ids(plan(s)["steps"][1]) == std::vector<std::string>{"u1", "u2", "c", "a"});
  s.undo();
  // The whole of one use: the use moves.
  std::vector<uint32_t> use;
  for (uint32_t p = 0; p < s.pieceCount(); p++)
    if (idOf(s, p, 0) == "u2") use.push_back(p);
  REQUIRE(use.size() == 2);
  s.moveToStep(use, 0);
  CHECK(ids(plan(s)["steps"][0]) == std::vector<std::string>{"a", "b", "u2"});
  s.undo();
  // Part of a use: refused.
  const bmapp::Changed refused = s.moveToStep({use[0]}, 0);
  CHECK(refused.refused == "Pieces inside a submodel move with it. Open the submodel to change its steps.");
}

TEST_CASE("reorder in step", "[bmapp][structure]") {
  Fixture f;
  bmapp::Session& s = f.s;
  const std::string original = plan(s).dump();
  s.reorderInStep(0, 0, 1);
  CHECK(ids(plan(s)["steps"][0]) == std::vector<std::string>{"b", "a"});
  s.undo();
  CHECK(plan(s).dump() == original);
}

TEST_CASE("step edits in a shared submodel undo exactly", "[bmapp][structure]") {
  Fixture f;
  bmapp::Session& s = f.s;
  const std::string original = plan(s).dump();
  const size_t count = s.pieceCount();
  // Pair's step 1 (p2) merged into step 0, then p2 split back out on its own: both uses follow.
  bmapp::mergeStepsCommand(s.impl(), "Pair", 0);
  Json p = plan(s);
  REQUIRE(p["submodels"]["Pair"]["steps"].size() == 1);
  CHECK(s.pieceCount() == count);
  bmapp::splitStepCommand(s.impl(), "Pair", 0, pieces(s, "p2"));
  p = plan(s);
  CHECK(p["submodels"]["Pair"]["steps"].size() == 2);
  CHECK(ids(p["submodels"]["Pair"]["steps"][1]) == std::vector<std::string>{"p2"});
  s.undo();
  s.undo();
  CHECK(plan(s).dump() == original);
}

TEST_CASE("assembly planes place, coalesce drags, detect overlaps, persist and undo", "[bmapp][structure]") {
  Fixture f;
  bmapp::Session& s = f.s;
  const std::string original = plan(s).dump();

  auto state = s.assemblyPlanes();
  REQUIRE(state.rows.size() == 3);  // Main model + u1 + u2
  CHECK(state.rows[0].main);
  CHECK(state.rows[0].item == 0);
  CHECK_FALSE(state.rows[0].placed);
  CHECK(state.loosePiecesFollow);
  CHECK_FALSE(state.showModelAtSpot);
  const uint64_t subItem = state.rows[1].item;
  REQUIRE(subItem != 0);

  // Continuing drag on main model coalesces into a single undo step.
  const size_t depth0 = s.undoDepth();
  bmapp::AssemblySpot sp1{2.0, -1.0, 15.0};
  bmapp::AssemblySpot sp2{4.0, -2.0, 45.0};
  bmapp::AssemblySpot sp3{6.0, -4.0, 90.0};
  REQUIRE(s.setAssemblySpot(0, &sp1, true).refused.empty());
  REQUIRE(s.setAssemblySpot(0, &sp2, true).refused.empty());
  REQUIRE(s.setAssemblySpot(0, &sp3, true).refused.empty());
  s.endGesture();
  CHECK(s.undoDepth() == depth0 + 1);

  state = s.assemblyPlanes();
  REQUIRE(state.rows[0].placed);
  CHECK(state.rows[0].spot.x == 6.0);
  CHECK(state.rows[0].spot.z == -4.0);
  CHECK(state.rows[0].spot.angle == 90.0);

  // Turn off loosePiecesFollow and turn on showModelAtSpot.
  REQUIRE(s.setAssemblySpotOptions(false, true).refused.empty());
  state = s.assemblyPlanes();
  CHECK_FALSE(state.loosePiecesFollow);
  CHECK(state.showModelAtSpot);

  // Placing submodel at the same floor coordinates triggers overlap warnings on both rows.
  bmapp::AssemblySpot overlapSpot{6.0, -4.0, 0.0};
  REQUIRE(s.setAssemblySpot(subItem, &overlapSpot, false).refused.empty());
  state = s.assemblyPlanes();
  CHECK(state.rows[1].placed);
  CHECK_FALSE(state.rows[0].warning.empty());
  CHECK_FALSE(state.rows[1].warning.empty());

  // Moving submodel far away clears both warnings.
  bmapp::AssemblySpot clearSpot{30.0, 30.0, 45.0};
  REQUIRE(s.setAssemblySpot(subItem, &clearSpot, false).refused.empty());
  state = s.assemblyPlanes();
  CHECK(state.rows[0].warning.empty());
  CHECK(state.rows[1].warning.empty());

  // Persistence round-trip via .brickmotion JSON.
  const std::string saved = s.projectBytes();
  const auto tmp = std::filesystem::temp_directory_path() / "bmapp-assembly-planes-test.brickmotion";
  {
    std::ofstream out(tmp, std::ios::binary);
    out << saved;
  }
  bmapp::Session reopened;
  REQUIRE(reopened.open(tmp.string()).ok);
  std::filesystem::remove(tmp);
  const auto got = reopened.assemblyPlanes();
  REQUIRE(got.rows.size() == 3);
  CHECK(got.rows[0].placed);
  CHECK(got.rows[0].spot.x == 6.0);
  CHECK(got.rows[0].spot.z == -4.0);
  CHECK(got.rows[0].spot.angle == 90.0);
  CHECK(got.rows[1].placed);
  CHECK(got.rows[1].spot.x == 30.0);
  CHECK(got.rows[1].spot.z == 30.0);
  CHECK(got.rows[1].spot.angle == 45.0);
  CHECK_FALSE(got.loosePiecesFollow);
  CHECK(got.showModelAtSpot);

  // Reset main model to Auto, then undo all 5 edits back to exact original JSON.
  REQUIRE(s.setAssemblySpot(0, nullptr, false).refused.empty());
  CHECK_FALSE(s.assemblyPlanes().rows[0].placed);
  for (int i = 0; i < 5; i++) s.undo();
  CHECK(plan(s).dump() == original);
}
