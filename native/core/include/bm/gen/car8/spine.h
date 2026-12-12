#pragma once
// Parametric vehicle chassis spines, curated palettes, CarSpec presets, and procedural synthesizer.
// Supports 8 physical LEGO chassis architectures + unconstrained freeform mode:
//  - speed_champ   : 8-wide Speed Champions kit (65634 + 65635 + mudguards + 6 alloy wheel faces)
//  - icons_16w     : 16-wide LEGO Icons / Creator Expert 1:13 collector chassis (56145 + 44309 ZR tyres +
//                    37195 28-spoke BBS covers, 14-wide monocoque floorpan, live Technic axles, 20..24 stud WB!)
//  - offroad_4x4   : lifted brick-built 4x4 ladder chassis with live solid axles & chunky 92402 tyres
//  - offroad_6x6   : heavy-duty 3-axle 6x6 tandem expedition ladder chassis (6 chunky 92402 tyres)
//  - formula_f1    : open-wheel long-wheelbase (240 LDU) F1 monocoque with wide 58090 VR racing slicks
//  - hotrod_drag   : pro-street staggered-wheel rake chassis (18977 front + fat 58090 rear drag slicks)
//  - dragster_rail : extreme 320-LDU NHRA Top-Fuel Nitro dragster rail (skinny 18977 front + fat 58090 rear)
//  - parametric    : universal configurable brick-built frame (any wheelbase 8..16 studs, ride height 0..3 plates,
//                    2/3/4 axles, street/slick/offroad/staggered/tracked/quad_tracks OR zero-wheel hover pods!)
//  - freeform      : empty canvas — starts from any recipe's `root` brick for total creative freedom!
#include <cstdint>
#include <optional>
#include <set>
#include <string>
#include <string_view>
#include <vector>
#include "bm/gen/car8/builder.h"

namespace bm::gen::car8 {

/// LDraw colour codes for every vehicle colour slot.
struct Palette {
  int primary = 4;      ///< body paint (default: Rosso Corsa red)
  int secondary = 0;    ///< roof / racing stripes / contrast aero
  int accent = 14;      ///< brake/aero highlights / rally stripe trim
  int trim = 0;         ///< splitter, side skirts, diffuser, grilles
  int structure = 72;   ///< hidden frame: dark bluish grey
  int interior = 0;     ///< seats, dashboard, console
  int headLens = 47;    ///< trans-clear headlights
  int tailLens = 36;    ///< trans-red taillights
  int amberLens = 57;   ///< trans-orange turn signals / fog lights
  int glass = 40;       ///< trans-black / trans-clear canopy
  int rim = 71;         ///< alloy wheel rims & face caps
  int chrome = 179;     ///< metallic / flat silver exhausts, grilles, badges
  int engine = 71;      ///< engine bay block / intake runners
};

/// Returns one of 18 curated automotive paint palettes by name.
std::optional<Palette> paletteByName(std::string_view name);
std::vector<std::string> availablePalettes();

/// Applies a named canopy glass tint ("smoke" | "clear" | "blue" | "amber") to `glass` colour.
int glassColourForTint(std::string_view tint);
/// Named headlight lens colour ("clear" | "yellow" | "blue" | "red").
int headLensColourByName(std::string_view name);
/// Named taillight / afterburner glow colour ("red" | "afterburner" | "blue" | "green").
int tailLensColourByName(std::string_view name);

/// Configurable parameters for the universal `parametric` brick-built chassis.
struct ChassisParams {
  int wheelbaseStuds = 10;           ///< even stud span between front & rear axle (8, 10, 12, 14, 16)
  int rideHeightPlates = 0;          ///< suspension lift in plates (0 = street/low, 1 = rally/baja, 2 = 4x4, 3 = monster)
  int axles = 2;                     ///< 2 (4x4), 3 (6x6), or 4 (8x8)
  std::string wheelStyle = "offroad"; ///< "street"|"slick"|"offroad"|"staggered"|"hover"|"tracked"|"quad_tracks"|"icons_bbs"|"icons_sport"
};

struct CarSpec {
  Palette palette;
  std::string chassis = "speed_champ";  ///< "speed_champ"|"icons_16w"|"offroad_4x4"|"offroad_6x6"|"formula_f1"|"hotrod_drag"|"dragster_rail"|"parametric"|"freeform"
  ChassisParams chassisParams;          ///< used when `chassis == "parametric"` or `"icons_16w"`
  std::string mudguard = "18974";       ///< "18974" | "35789" | "3387" | "1846" | ""
  std::string wheelFace = "18978a";     ///< "18978a" | "18978b" | "18979a" | "18979b" | "29117a" | "29117b"
  std::string front = "wedge_a";
  std::string cabin = "canopy_a";
  std::string rear = "deck_a";
  std::string wing = "gt";              ///< "gt" | "ducktail" | "rally" | "whaletail" | "none"
  std::string livery = "solid";         ///< "solid" | "stripe" | "two_tone"
  std::string drive = "lhd";            ///< "lhd" | "rhd"
  std::string hoodMod = "stock";        ///< "stock" | "blower" | "scoops" | "twin_turbo"
  std::string roofMod = "none";         ///< "none" | "police" | "taxi" | "rack" | "scifi_array" | "baja_lights"
  std::string glassTint = "smoke";      ///< "smoke" | "clear" | "blue" | "amber"
  std::vector<std::string> addons;      ///< extra add-on recipe stems in addons/<name>.car8
  std::vector<std::string> recipeFiles; ///< optional extra custom .car8 paths (relative to data dir or absolute)
  std::string inlineRecipe;             ///< optional inline .car8 DSL source (ideal for AI-authored MOCs!)
  bool checkOverlaps = true;            ///< reject any clashing placement immediately in Builder
  bool checkColours = false;            ///< validate real-world LEGO colour legality during build

  /// Active conditional flags exposed to recipe `if <expr> { ... }` blocks.
  std::set<std::string> flags() const;

  /// Loads one of the 12 curated flagship vehicle presets (or legacy "slice1").
  static std::optional<CarSpec> presetByName(std::string_view name);
  static std::vector<std::string> availablePresets();

  /// Synthesizes a coherent, buildable vehicle from `seed` and `theme`
  /// ("any" | "street" | "race" | "rally" | "classic" | "pursuit" | "utility" | "formula").
  static CarSpec synthesize(uint32_t seed, std::string_view theme = "any");

  /// Parses a JSON CarSpec object (optional "preset" and "palette" name expanded first, then overrides).
  static CarSpec fromJson(std::string_view json);
  std::string toJson() const;
};

/// Named structural anchor pieces of the chassis spine that modules build on.
/// Chassis frame: -Y up, -Z front, X = 0 centre line.
struct Spine {
  uint32_t base = 0;                                             ///< primary floor/frame root
  uint32_t axleFront = 0, axleRear = 0;                          ///< front/rear axle carriers
  uint32_t guardFL = 0, guardFR = 0, guardRL = 0, guardRR = 0;   ///< R is +X, F is -Z
  std::vector<uint32_t> wheels;                                  ///< pins/axles, rims, tyres, caps
  std::map<std::string, uint32_t> extraNames;                    ///< extra named anchors (keels, rails, decks)
  double wheelbase = 200;                                        ///< LDU between axles
  double frontAxleZ = -100, rearAxleZ = 100;
};

/// Builds the chassis specified by `spec.chassis` into `b` (group "chassis").
bool buildSpine(Builder& b, const CarSpec& spec, Spine& out);

}  // namespace bm::gen::car8
