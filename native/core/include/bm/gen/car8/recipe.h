#pragma once
// Car8 recipes: parametric modules & universal socket-based add-ons written as data.
//
//   # comment
//   group front_assembly              new pieces go in this sub-assembly
//   alias hood_mount = hoodDeckM      export a standardized socket name for plug-in add-ons
//   name = mate ONTO x y z PART x y z ROT COLOUR
//          ONTO's connector starting at (x y z) in its own space, PART's connector at (x y z);
//          write ONTO's as @x y z to give it in the car's space instead
//   name = root PART x y z ROT COLOUR     (starts a freeform model with no pre-built spine)
//   name = place PART x y z ROT COLOUR    (accepted only if it mates something)
//   mirror { ... }                    lines inside are repeated mirrored across X = 0
//   asymmetric { ... }                lines inside are tagged intentionally non-mirrored (steering wheel)
//   if <expr> { ... } else { ... }    boolean expression over flags, `!`, `&&`, `||`, `has <piece>`
//
// ROT: r0 r1 r2 r3 (quarter turns about Y, as turnY) or nine numbers in brackets [a b c d e f g h i].
// COLOUR: an LDraw code or a slot: primary, secondary, accent, trim, structure, interior,
//         headlens, taillens, amber, glass, rim, chrome, engine.
#include <filesystem>
#include <map>
#include <set>
#include <string>
#include <string_view>
#include "bm/gen/car8/spine.h"

namespace bm::gen::car8 {

struct RecipeResult {
  bool ok = true;
  std::string error;  ///< "file:line: what"
  size_t lines = 0, placed = 0;
};

/// Runs one recipe. `names` holds the pieces/sockets named so far.
/// `flags` holds active conditional flags (e.g. "wing_gt", "stripe", "lhd", "hood_blower", "roof_police").
RecipeResult runRecipe(Builder& b, std::string_view text, std::string_view file, const Palette& palette,
                       std::map<std::string, uint32_t>& names, const std::set<std::string>& flags = {});

/// Names of the spine's pieces, for recipes.
std::map<std::string, uint32_t> spineNames(const Spine& s);

/// Builds a whole car into `b`: the spine, front/cabin/rear modules, and any active plug-in add-ons
/// (`addons/hood_<hoodMod>.car8`, `addons/roof_<roofMod>.car8`, plus `spec.addons`).
bool buildCar(Builder& b, const CarSpec& spec, const std::filesystem::path& modules, Spine& spine, std::string& error);

}  // namespace bm::gen::car8
