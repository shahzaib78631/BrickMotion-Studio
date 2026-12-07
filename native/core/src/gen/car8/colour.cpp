#include "bm/gen/car8/colour.h"

#include <fstream>
#include <nlohmann/json.hpp>
#include <sstream>

namespace bm::gen::car8 {
namespace {
std::string bare(std::string_view part) {
  std::string s(part);
  if (s.size() > 4 && s.compare(s.size() - 4, 4, ".dat") == 0) s.resize(s.size() - 4);
  for (char& ch : s)
    if (ch >= 'A' && ch <= 'Z') ch = static_cast<char>(ch - 'A' + 'a');
  return s;
}
}  // namespace

bool ColourTable::hasPart(std::string_view part) const { return legal.find(bare(part)) != legal.end(); }

bool ColourTable::isLegal(std::string_view part, int colour) const {
  const auto it = legal.find(bare(part));
  return it != legal.end() && it->second.count(colour) > 0;
}

const std::set<int>* ColourTable::coloursFor(std::string_view part) const {
  const auto it = legal.find(bare(part));
  return it != legal.end() ? &it->second : nullptr;
}

ColourTable ColourTable::load(std::string_view json) {
  ColourTable t;
  if (json.empty()) return t;
  const nlohmann::json j = nlohmann::json::parse(json);
  const nlohmann::json& parts = j.contains("parts") ? j["parts"] : j;
  for (const auto& [key, val] : parts.items()) {
    if (!val.is_array()) continue;
    auto& set = t.legal[bare(key)];
    for (const auto& c : val)
      if (c.is_number_integer()) set.insert(c.get<int>());
  }
  return t;
}

ColourTable ColourTable::loadFile(const std::filesystem::path& path) {
  std::ifstream in(path);
  if (!in) return {};
  std::stringstream s;
  s << in.rdbuf();
  return load(s.str());
}

ColourResolution resolveColour(std::string_view part, int wanted, const ColourTable& table, bool hidden,
                               bool requireKnownPart) {
  const std::string key = bare(part);
  const auto* avail = table.coloursFor(key);
  if (!avail) {
    if (requireKnownPart)
      return {false, wanted, false, "part " + key + " is missing from the colour legality table"};
    return {true, wanted, false, ""};
  }
  if (avail->count(wanted) > 0) return {true, wanted, false, ""};

  if (hidden) {
    // Cheapest / most common internal LEGO structural colours, Dark Bluish Grey first.
    static constexpr int kNeutrals[] = {72, 0, 71, 4, 14, 15, 7, 8, 19, 1};
    for (int n : kNeutrals)
      if (avail->count(n) > 0) return {true, n, true, ""};
    if (!avail->empty()) return {true, *avail->begin(), true, ""};
  }

  return {false, wanted, false, "part " + key + " has no legal moulding in LDraw colour " + std::to_string(wanted)};
}

}  // namespace bm::gen::car8
