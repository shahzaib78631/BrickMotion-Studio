#pragma once
// Real-world LEGO colour legality table and slot resolver for car8 parts.
#include <filesystem>
#include <map>
#include <set>
#include <string>
#include <string_view>
#include <vector>

namespace bm::gen::car8 {

/// Known legal LDraw colour IDs per part (bare part id without ".dat").
struct ColourTable {
  std::map<std::string, std::set<int>> legal;

  bool empty() const { return legal.empty(); }
  bool hasPart(std::string_view part) const;
  bool isLegal(std::string_view part, int colour) const;
  const std::set<int>* coloursFor(std::string_view part) const;

  static ColourTable load(std::string_view json);
  static ColourTable loadFile(const std::filesystem::path& path);
};

struct ColourResolution {
  bool ok = true;
  int colour = 16;
  bool substituted = false;
  std::string error;
};

/// Resolves `wanted` colour for `part` against `table`.
/// - If legal in `table`, returns `{true, wanted, false, ""}`.
/// - If `hidden` is true, picks the first legal cheap neutral colour from {72, 0, 71, 4, 14, 15, 7, 8}
///   (or the first known legal colour if none of those neutrals is listed).
/// - If visible and not legal in `table`, returns `{false, wanted, false, "..."}` naming part + colour.
/// - If `part` is not present in `table` at all: fails when `requireKnownPart` is true, else passes through.
ColourResolution resolveColour(std::string_view part, int wanted, const ColourTable& table, bool hidden = false,
                               bool requireKnownPart = false);

}  // namespace bm::gen::car8
