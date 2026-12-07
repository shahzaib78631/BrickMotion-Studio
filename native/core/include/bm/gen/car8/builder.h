#pragma once
// Car8 builder: places parts only by mating one of their connectors onto a free connector of a
// piece already placed, with optional real-time clash rejection and colour-legality validation.
#include <functional>
#include <map>
#include <optional>
#include <string>
#include <vector>
#include "bm/gen/car8/colour.h"
#include "bm/gen/car8/gates.h"

namespace bm::gen::car8 {

/// Quarter turns about Y (looking down, counter-clockwise from +X toward -Z): the orientation a
/// part is wanted in. mate() picks, of the ways the connectors can seat, the one nearest it.
Mat3 turnY(int quarters);
/// A rotation from LDraw's a..i (row-major).
Mat3 rows(std::initializer_list<double> m);
/// For readability: Rot::Deg90 etc. are turnY(1) etc.
enum class Rot { Deg0 = 0, Deg90 = 1, Deg180 = 2, Deg270 = 3 };

struct Placed {
  std::string part;        ///< with ".dat"
  int colour = 16;
  Xform world;
  std::string group;       ///< sub-assembly: "chassis", "front_assembly", "cabin_mid", "rear_assembly", ...
  std::string label;       ///< what placed it, for diagnostics
  bool asymmetric = false; ///< intentionally non-mirrored detail (steering wheel, gear shifter, fuel cap)
};

/// One mate between two placed pieces: which connector of each.
struct Edge {
  uint32_t a = 0, b = 0;
  int ca = 0, cb = 0;
};

/// A connector of a placed piece, picked by where its start is in the piece's own space.
struct Port {
  uint32_t piece = 0;
  Vec3 at{};  ///< part space, LDU (a stud's start is at its base, an anti-stud's at the bottom face)
};

/// Part data the builder needs beyond connectors: mirror twins and local mirror planes.
struct Catalog {
  std::map<std::string, std::string> mirror;  ///< part -> its left/right twin (both ways), names with ".dat"
  std::map<std::string, std::string> plane;   ///< part -> local mirror plane: "x" (default), "y", "z", "xz", "-xz"
  /// Loads {"mirror": [["5091","5092"], ...], "plane": {"3749": "z", "35787": "xz"}}.
  static Catalog load(std::string_view json);
};

class Builder {
 public:
  /// With no catalog given, reads native/data/car8/catalog.json.
  Builder(Env& env);
  Builder(Env& env, Catalog catalog);

  /// When true, every mate()/place() rejects immediately if the new piece meshes through any placed piece.
  void setCheckOverlaps(bool on) { checkOverlaps_ = on; }
  bool checkOverlaps() const { return checkOverlaps_; }

  /// Attaches a colour legality table. When `strict` is true, unmoulded visible colours fail immediately;
  /// hidden structural pieces automatically fall back to a legal neutral colour.
  void setColourTable(const ColourTable* table, bool strict = false) {
    colourTable_ = table;
    strictColours_ = strict;
  }

  /// Marks subsequent placements as intentionally asymmetric (e.g. driver-side steering wheel).
  void setAsymmetric(bool on) { asymmetric_ = on; }
  bool asymmetric() const { return asymmetric_; }

  /// The first piece, placed where it is told. Every later piece mates onto what is there.
  uint32_t root(std::string part, int colour, const Xform& world, std::string group, std::string label = "root");

  /// Places `part` so its connector starting at `mine` (part space) mates the free connector
  /// starting at `onto.at` on piece `onto.piece`. Of the ways that can seat (turned about the
  /// mating axis, either way along it), the one whose rotation is nearest `want` is taken.
  std::optional<uint32_t> mate(Port onto, std::string part, Vec3 mine, const Mat3& want, int colour,
                               std::string label = "", bool hidden = false);
  std::optional<uint32_t> mate(Port onto, std::string part, Vec3 mine, Rot rot, int colour,
                               std::string label = "", bool hidden = false) {
    return mate(onto, std::move(part), mine, turnY(static_cast<int>(rot)), colour, std::move(label), hidden);
  }

  /// Places `part` at `world`, accepted only if it mates something already placed.
  std::optional<uint32_t> place(std::string part, int colour, const Xform& world, std::string label = "",
                                bool hidden = false);

  /// Runs `body`, then repeats every piece it placed mirrored across X = 0 (handed parts swap to
  /// their twin using the part's exact mirror plane, preserving det(R) = +1).
  bool mirrorX(const std::function<bool(Builder&)>& body, std::map<uint32_t, uint32_t>* copies = nullptr);

  /// The group new pieces go in.
  void group(std::string g) { group_ = std::move(g); }
  const std::string& currentGroup() const { return group_; }

  const std::vector<Placed>& pieces() const { return pieces_; }
  const std::vector<Edge>& edges() const { return edges_; }
  const Catalog& catalog() const { return catalog_; }
  /// How many mates piece `p` takes part in.
  int mates(uint32_t p) const;
  /// Whether the connector of `p` starting at `at` is still free.
  bool free(uint32_t p, Vec3 at) const;
  /// Why the last mate()/place() failed.
  const std::string& error() const { return error_; }
  /// All failures so far, in order.
  const std::vector<std::string>& errors() const { return errors_; }

  /// A free connector in the car's space: for listing where modules can attach.
  struct FreePort {
    uint32_t piece = 0;
    Vec3 local{}, start{}, axis{};
    bool male = true;
    double length = 0;
  };
  std::vector<FreePort> freePorts() const;
  /// Connector `c` of piece `p`, in the car's space.
  connect::Connector connector(uint32_t p, int c);

  /// The pieces as one LDraw file (".ldr" body, one line per piece).
  std::string ldr() const;
  /// The pieces as an LDraw multi-part file named `name`: a main model holding one submodel per
  /// group (chassis first, then in the order groups were started), each in the car's space. Each
  /// submodel has a STEP per placement, a piece and its mirrored copy sharing one.
  std::string mpd(const std::string& name) const;

 private:
  std::optional<uint32_t> add(Placed p, bool hidden = false);
  bool checkClash(const Placed& p, std::string& clashWho);
  const std::vector<connect::Connector>& local(const std::string& part);
  int find(const std::string& part, Vec3 at, int genderWanted) const;
  bool fail(std::string why);

  Env& env_;
  Catalog catalog_;
  std::vector<Placed> pieces_;
  std::vector<Edge> edges_;
  std::vector<std::vector<uint8_t>> used_;  ///< per piece, per connector
  std::map<std::string, std::shared_ptr<const std::vector<connect::Connector>>> connectors_;
  std::string group_ = "chassis";
  bool checkOverlaps_ = false;
  bool asymmetric_ = false;
  const ColourTable* colourTable_ = nullptr;
  bool strictColours_ = false;
  std::string error_;
  std::vector<std::string> errors_;
};

}  // namespace bm::gen::car8
