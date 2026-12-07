#include "bm/gen/car8/recipe.h"

#include <fstream>
#include <sstream>
#include <vector>

namespace bm::gen::car8 {

namespace {
struct Line {
  size_t number = 0;
  std::vector<std::string> words;
};

std::vector<std::string> split(const std::string& line) {
  std::vector<std::string> out;
  std::string cur;
  for (char ch : line) {
    if (ch == '#') break;
    if (ch == '[' || ch == ']' || ch == '{' || ch == '}') {
      if (!cur.empty()) out.push_back(cur), cur.clear();
      out.push_back(std::string(1, ch));
    } else if (ch == ' ' || ch == '\t' || ch == '\r') {
      if (!cur.empty()) out.push_back(cur), cur.clear();
    } else {
      cur += ch;
    }
  }
  if (!cur.empty()) out.push_back(cur);
  return out;
}

int colourOf(const std::string& w, const Palette& p, bool& ok, bool& hidden) {
  hidden = (w == "structure");
  static const std::map<std::string, int Palette::*> slots = {
      {"primary", &Palette::primary},     {"secondary", &Palette::secondary}, {"accent", &Palette::accent},
      {"trim", &Palette::trim},           {"structure", &Palette::structure}, {"interior", &Palette::interior},
      {"headlens", &Palette::headLens},   {"taillens", &Palette::tailLens},   {"amber", &Palette::amberLens},
      {"amberlens", &Palette::amberLens}, {"glass", &Palette::glass},         {"rim", &Palette::rim},
      {"chrome", &Palette::chrome},       {"engine", &Palette::engine},
  };
  const auto it = slots.find(w);
  if (it != slots.end()) return p.*(it->second);
  try {
    size_t used = 0;
    const int v = std::stoi(w, &used);
    if (used == w.size()) return v;
  } catch (...) {
  }
  ok = false;
  return 16;
}

class Runner {
 public:
  Runner(Builder& b, std::string_view file, const Palette& p, std::map<std::string, uint32_t>& names,
         const std::set<std::string>& flags)
      : b_(b), file_(file), palette_(p), names_(names), flags_(flags) {}

  bool run(const std::vector<Line>& lines, size_t& i, bool inBlock, bool inMirror, bool active,
           std::vector<std::pair<std::string, uint32_t>>* named) {
    bool lastIfMatched = false;
    bool hasLastIf = false;
    while (i < lines.size()) {
      const Line& l = lines[i++];
      const auto& w = l.words;
      line_ = l.number;
      if (w.empty()) continue;
      if (w[0] == "}") {
        if (!inBlock) return fail("'}' without opening '{'");
        return true;
      }
      if (w[0] == "if" && w.size() >= 3 && w.back() == "{") {
        bool condOk = true;
        const bool match = evalCond(w, 1, w.size() - 1, condOk);
        if (!condOk) return fail("malformed if condition");
        if (!run(lines, i, true, inMirror, active && match, named)) return false;
        lastIfMatched = match;
        hasLastIf = true;
        continue;
      }
      if (w[0] == "else" && w.size() == 2 && w[1] == "{") {
        if (!hasLastIf) return fail("'else' without preceding 'if'");
        const bool runElse = active && !lastIfMatched;
        hasLastIf = false;
        if (!run(lines, i, true, inMirror, runElse, named)) return false;
        continue;
      }
      hasLastIf = false;

      if (w[0] == "asymmetric" && w.size() == 2 && w[1] == "{") {
        if (inMirror && active) return fail("asymmetric block cannot be inside mirror block");
        const bool prev = b_.asymmetric();
        if (active) b_.setAsymmetric(true);
        const bool ok = run(lines, i, true, inMirror, active, named);
        if (active) b_.setAsymmetric(prev);
        if (!ok) return false;
        continue;
      }
      if (w[0] == "mirror" && w.size() == 2 && w[1] == "{") {
        if (inMirror) return fail("mirror blocks do not nest");
        if (!active) {
          if (!run(lines, i, true, true, false, nullptr)) return false;
          continue;
        }
        std::vector<std::pair<std::string, uint32_t>> inside;
        std::map<uint32_t, uint32_t> copies;
        bool ok = true;
        const bool done = b_.mirrorX(
            [&](Builder&) {
              ok = run(lines, i, true, true, true, &inside);
              return ok;
            },
            &copies);
        if (!ok) return false;
        if (!done) return fail(b_.error());
        for (const auto& [name, piece] : inside) names_[name + "'"] = copies.count(piece) ? copies[piece] : piece;
        continue;
      }
      if (!active) continue;
      if (w[0] == "group" && w.size() == 2) {
        b_.group(w[1]);
        continue;
      }
      if (w[0] == "alias" && w.size() == 4 && w[2] == "=") {
        const auto it = names_.find(w[3]);
        if (it == names_.end()) return fail("alias target '" + w[3] + "' does not exist");
        names_[w[1]] = it->second;
        continue;
      }
      if (w.size() >= 3 && w[1] == "=") {
        const auto piece = statement(w);
        if (!piece) return false;
        names_[w[0]] = *piece;
        if (named) named->push_back({w[0], *piece});
        placed_++;
        continue;
      }
      return fail("cannot read this line");
    }
    if (inBlock) return fail("unclosed '{' block");
    return true;
  }

  std::string error;
  size_t placed_ = 0;

 private:
  /// Evaluates boolean expressions with `||` (lowest precedence), `&&`, `!`, and `has <name>`.
  bool evalCond(const std::vector<std::string>& w, size_t lo, size_t hi, bool& ok) const {
    if (lo >= hi) {
      ok = false;
      return false;
    }
    // Split on `||` first.
    for (size_t k = lo; k < hi; k++) {
      if (w[k] == "||") {
        const bool lhs = evalCond(w, lo, k, ok);
        const bool rhs = evalCond(w, k + 1, hi, ok);
        return lhs || rhs;
      }
    }
    // Split on `&&` next.
    for (size_t k = lo; k < hi; k++) {
      if (w[k] == "&&") {
        const bool lhs = evalCond(w, lo, k, ok);
        const bool rhs = evalCond(w, k + 1, hi, ok);
        return lhs && rhs;
      }
    }
    // Atom: `has <name>`, `!has <name>`, `!flag`, or `flag`.
    if (hi - lo == 2 && (w[lo] == "has" || w[lo] == "!has")) {
      const bool present = names_.count(w[lo + 1]) > 0;
      return w[lo] == "has" ? present : !present;
    }
    if (hi - lo == 1) {
      std::string tok = w[lo];
      bool neg = false;
      if (!tok.empty() && tok[0] == '!') {
        neg = true;
        tok.erase(0, 1);
      }
      return (flags_.count(tok) > 0) != neg;
    }
    ok = false;
    return false;
  }

  bool fail(const std::string& why) {
    error = std::string(file_) + ":" + std::to_string(line_) + ": " + why;
    return false;
  }

  bool number(const std::string& s, double& out) {
    try {
      size_t used = 0;
      out = std::stod(s, &used);
      return used == s.size();
    } catch (...) {
      return false;
    }
  }

  bool vec(const std::vector<std::string>& w, size_t at, Vec3& out) {
    return at + 2 < w.size() && number(w[at], out.x) && number(w[at + 1], out.y) && number(w[at + 2], out.z);
  }

  bool rotation(const std::vector<std::string>& w, size_t at, Mat3& out, size_t& next) {
    if (at >= w.size()) return false;
    if (w[at].size() == 2 && w[at][0] == 'r' && w[at][1] >= '0' && w[at][1] <= '3') {
      out = turnY(w[at][1] - '0');
      next = at + 1;
      return true;
    }
    if (w[at] != "[" || at + 10 >= w.size() || w[at + 10] != "]") return false;
    for (int k = 0; k < 9; k++)
      if (!number(w[at + 1 + k], out.m[k])) return false;
    next = at + 11;
    return true;
  }

  std::optional<uint32_t> statement(const std::vector<std::string>& w) {
    const std::string& verb = w[2];
    const std::string label = std::string(file_) + ":" + std::to_string(line_) + " " + w[0];
    if (verb == "mate") {
      if (w.size() < 12) return fail("mate needs: ONTO x y z PART x y z ROT COLOUR"), std::nullopt;
      const auto onto = names_.find(w[3]);
      if (onto == names_.end()) return fail("no piece named '" + w[3] + "'"), std::nullopt;
      Vec3 at, mine;
      std::vector<std::string> v = w;
      const bool carSpace = !v[4].empty() && v[4][0] == '@';
      if (carSpace) v[4].erase(0, 1);
      if (!vec(v, 4, at) || !vec(v, 8, mine)) return fail("bad coordinates"), std::nullopt;
      if (carSpace) at = b_.pieces()[onto->second].world.inverse().apply(at);
      Mat3 r;
      size_t next = 0;
      if (!rotation(w, 11, r, next)) return fail("bad rotation"), std::nullopt;
      if (next >= w.size()) return fail("no colour"), std::nullopt;
      bool ok = true, hidden = false;
      const int colour = colourOf(w[next], palette_, ok, hidden);
      if (!ok) return fail("bad colour '" + w[next] + "'"), std::nullopt;
      const auto p = b_.mate({onto->second, at}, w[7], mine, r, colour, label, hidden);
      if (!p) return fail(b_.error()), std::nullopt;
      return p;
    }
    if (verb == "root") {
      if (w.size() < 9) return fail("root needs: PART x y z ROT COLOUR"), std::nullopt;
      Xform xf;
      if (!vec(w, 4, xf.t)) return fail("bad coordinates"), std::nullopt;
      size_t next = 0;
      if (!rotation(w, 7, xf.r, next)) return fail("bad rotation"), std::nullopt;
      if (next >= w.size()) return fail("no colour"), std::nullopt;
      bool ok = true, hidden = false;
      const int colour = colourOf(w[next], palette_, ok, hidden);
      if (!ok) return fail("bad colour '" + w[next] + "'"), std::nullopt;
      return b_.root(w[3], colour, xf, b_.currentGroup(), label);
    }
    if (verb == "place") {
      if (w.size() < 9) return fail("place needs: PART x y z ROT COLOUR"), std::nullopt;
      Xform xf;
      if (!vec(w, 4, xf.t)) return fail("bad coordinates"), std::nullopt;
      size_t next = 0;
      if (!rotation(w, 7, xf.r, next)) return fail("bad rotation"), std::nullopt;
      if (next >= w.size()) return fail("no colour"), std::nullopt;
      bool ok = true, hidden = false;
      const int colour = colourOf(w[next], palette_, ok, hidden);
      if (!ok) return fail("bad colour '" + w[next] + "'"), std::nullopt;
      const auto p = b_.place(w[3], colour, xf, label, hidden);
      if (!p) return fail(b_.error()), std::nullopt;
      return p;
    }
    return fail("unknown verb '" + verb + "'"), std::nullopt;
  }

  Builder& b_;
  std::string_view file_;
  const Palette& palette_;
  std::map<std::string, uint32_t>& names_;
  const std::set<std::string>& flags_;
  size_t line_ = 0;
};
}  // namespace

std::map<std::string, uint32_t> spineNames(const Spine& s) {
  std::map<std::string, uint32_t> m = {
      {"base", s.base},       {"axleF", s.axleFront}, {"axleR", s.axleRear},
      {"guardFL", s.guardFL}, {"guardFR", s.guardFR}, {"guardRL", s.guardRL}, {"guardRR", s.guardRR},
  };
  for (const auto& [k, v] : s.extraNames) m[k] = v;
  return m;
}

RecipeResult runRecipe(Builder& b, std::string_view text, std::string_view file, const Palette& palette,
                       std::map<std::string, uint32_t>& names, const std::set<std::string>& flags) {
  std::vector<Line> lines;
  std::istringstream in{std::string(text)};
  std::string raw;
  size_t n = 0;
  while (std::getline(in, raw)) lines.push_back({++n, split(raw)});
  Runner r(b, file, palette, names, flags);
  size_t i = 0;
  RecipeResult out;
  out.lines = lines.size();
  out.ok = r.run(lines, i, false, false, true, nullptr);
  out.error = r.error;
  out.placed = r.placed_;
  return out;
}

bool buildCar(Builder& b, const CarSpec& spec, const std::filesystem::path& modules, Spine& spine, std::string& error) {
  b.setCheckOverlaps(spec.checkOverlaps);
  std::map<std::string, uint32_t> names;
  if (spec.chassis != "freeform") {
    if (!buildSpine(b, spec, spine)) {
      error = "spine: " + b.error();
      return false;
    }
    names = spineNames(spine);
  }
  const auto flags = spec.flags();

  auto runFile = [&](const std::filesystem::path& file) -> bool {
    std::ifstream in(file);
    if (!in) {
      error = "no module " + file.string();
      return false;
    }
    std::stringstream text;
    text << in.rdbuf();
    const RecipeResult r = runRecipe(b, text.str(), file.filename().string(), spec.palette, names, flags);
    if (!r.ok) {
      error = r.error;
      return false;
    }
    return true;
  };

  for (const std::string& module : {spec.front, spec.cabin, spec.rear}) {
    if (module == "none" || module.empty()) continue;
    if (!runFile(modules / (module + ".car8"))) return false;
  }

  // Plug-in add-on overlays (hood induction, roof gear, and custom add-ons).
  const std::filesystem::path dataRoot = modules.parent_path();
  const std::filesystem::path addonsDir = dataRoot / "addons";
  std::vector<std::string> activeAddons;
  if (!spec.hoodMod.empty() && spec.hoodMod != "stock") activeAddons.push_back("hood_" + spec.hoodMod);
  if (!spec.roofMod.empty() && spec.roofMod != "none") activeAddons.push_back("roof_" + spec.roofMod);
  for (const auto& a : spec.addons)
    if (!a.empty() && a != "none") activeAddons.push_back(a);

  for (const std::string& addon : activeAddons) {
    const std::filesystem::path file = addonsDir / (addon + ".car8");
    if (!std::filesystem::exists(file)) continue;  // gracefully skip when addon dir has no file
    if (!runFile(file)) return false;
  }

  // Optional custom recipe files (full-vehicle or custom modules, relative or absolute).
  for (const std::string& rf : spec.recipeFiles) {
    if (rf.empty()) continue;
    namespace fs = std::filesystem;
    fs::path p(rf);
    if (!fs::exists(p)) {
      if (fs::exists(dataRoot / rf)) p = dataRoot / rf;
      else if (fs::exists(modules / (rf + ".car8"))) p = modules / (rf + ".car8");
      else if (fs::exists(addonsDir / (rf + ".car8"))) p = addonsDir / (rf + ".car8");
      else if (fs::exists(dataRoot / "custom" / (rf + ".car8"))) p = dataRoot / "custom" / (rf + ".car8");
    }
    if (!runFile(p)) return false;
  }

  // Optional inline .car8 DSL recipe embedded directly in CarSpec JSON (for AI-authored MOCs!).
  if (!spec.inlineRecipe.empty()) {
    const RecipeResult r = runRecipe(b, spec.inlineRecipe, "inline.car8", spec.palette, names, flags);
    if (!r.ok) {
      error = r.error;
      return false;
    }
  }
  return true;
}

}  // namespace bm::gen::car8
