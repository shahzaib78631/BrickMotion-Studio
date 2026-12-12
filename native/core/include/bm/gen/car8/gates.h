#pragma once
// Car8 gates: the checks a generated 8-wide car must pass, built on the engine's own joint,
// overlap, mechanism, stability and plan checks, with an allowlist calibrated on real sets.
#include <filesystem>
#include <memory>
#include <string>
#include <string_view>
#include <vector>
#include "bm/collide/shape.h"
#include "bm/collide/world.h"
#include "bm/connect/connectors.h"
#include "bm/connect/graph.h"
#include "bm/connect/shadow.h"
#include "bm/connect/studio.h"
#include "bm/kin/gears.h"
#include "bm/ldraw/library.h"
#include "bm/ldraw/part_cache.h"
#include "bm/model.h"

namespace bm::gen::car8 {

/// Everything the checks need, set up the way the `bm` tool sets it up.
struct Env {
  /// `ldrawDir` holds parts/; the repo is two levels up from it (as for the `bm` tool).
  explicit Env(const std::filesystem::path& ldrawDir);
  ldraw::Library library;
  connect::ShadowLibrary shadow;
  connect::StudioLibrary studio;
  connect::ConnectorDb db;
  kin::GearDb gears;
  ldraw::PartCache cache;
  collide::ShapeCache shapes;
  std::filesystem::path repo;
};

struct Fault {
  std::string gate;
  std::vector<uint32_t> pieces;
  Vec3 at{};
  std::string what;
};

struct GateResult {
  std::string gate;
  bool hard = true;
  bool pass = true;
  std::vector<Fault> faults;
  size_t suppressed = 0;  ///< faults the allowlist hid
  std::string summary;    ///< one line of numbers
};

struct Report {
  std::vector<GateResult> gates;
  bool pass() const;  ///< every hard gate passes
  const GateResult* find(std::string_view gate) const;
};

/// Calibrated exceptions. Part patterns are names without ".dat"; a trailing '*' matches a prefix.
struct Allow {
  std::vector<std::string> ignore;   ///< left out of every gate (minifigs)
  struct Pair { std::string a, b, reason; };
  std::vector<Pair> overlapPairs;    ///< known mesh false positives
  std::vector<std::string> spins;    ///< single pieces that may turn on their one stud
  std::vector<std::string> articulated;  ///< a moving body holding one of these is intended
  struct Loose { std::vector<std::string> parts; std::string reason; };
  std::vector<Loose> unjoined;       ///< small groups made only of these parts (joints the engine misses)
};
/// Loads the allowlist. Entries under "realSet" (tolerances for official sets' files: placement
/// errors in the transcription, joints the engine misses) are added only when `realSet` is set;
/// a generated car is checked without them.
Allow loadAllow(std::string_view json, bool realSet = false);
Allow loadAllowFile(const std::filesystem::path& path, bool realSet = false);
bool matches(std::string_view pattern, std::string_view part);

/// Whether `unit`, turned a few degrees either way about the line (`point`, `axis`), runs into a
/// piece outside it, while clear where it is: a flush stop holds it.
bool heldByFlushStop(const collide::World& world, const std::vector<uint32_t>& unit, Vec3 point, Vec3 axis);

/// A volume no piece may enter.
struct KeepOut {
  enum Kind { Cylinder, Box } kind = Box;
  Vec3 a{}, b{};       ///< Cylinder: axis ends; Box: min and max corners
  double radius = 0;   ///< Cylinder
  std::string name;
  std::vector<uint32_t> exempt;  ///< pieces that belong there (the tyre, its rim)
};

struct CheckOptions {
  bool certify = true;  ///< run the build planner and certifier (slowest)
  /// Checking an official set's file (`bm car8 check --real`), not a generated car: pieces
  /// turning on one stud are reported without failing (official sets hold some by stud
  /// friction alone), and a large second group is taken as another model in the file.
  bool realSet = false;
  std::vector<KeepOut> keepOuts;
};

/// Runs every gate. Builds the joint graph itself.
Report check(const Model& model, Env& env, const Allow& allow, const CheckOptions& options = {});

/// The report as text, one line per gate then the faults.
std::string format(const Report& report, const Model& model, size_t maxFaults = 20);

}  // namespace bm::gen::car8
