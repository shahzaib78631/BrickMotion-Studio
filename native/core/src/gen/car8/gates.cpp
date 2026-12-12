#include "bm/gen/car8/gates.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <map>
#include <nlohmann/json.hpp>
#include <sstream>
#include "bm/collide/world.h"
#include "bm/kin/mobility.h"
#include "bm/kin/system.h"
#include "bm/plan/certify.h"
#include "bm/plan/plan.h"
#include "bm/stable/stability.h"

namespace bm::gen::car8 {
namespace fs = std::filesystem;

namespace {
std::string readFile(const fs::path& p) {
  std::ifstream in(p);
  std::stringstream s;
  s << in.rdbuf();
  return s.str();
}
std::string bare(std::string_view part) {
  std::string s(part);
  if (s.size() > 4 && s.compare(s.size() - 4, 4, ".dat") == 0) s.resize(s.size() - 4);
  return s;
}
bool any(const std::vector<std::string>& patterns, std::string_view part) {
  for (const std::string& p : patterns)
    if (matches(p, part)) return true;
  return false;
}
}  // namespace

Env::Env(const fs::path& ldrawDir)
    : library(ldrawDir),
      shadow([&] {
        const char* env = std::getenv("BM_SHADOW_DIR");
        const fs::path absLdraw = fs::weakly_canonical(fs::absolute(ldrawDir));
        return env ? fs::path(env) : absLdraw.parent_path().parent_path() / "vendor" / "LDCadShadowLibrary";
      }()),
      studio(connect::StudioLibrary::defaultDirectory()),
      db(library, shadow),
      cache(library, ldraw::PartCache::defaultDirectory()),
      repo(fs::weakly_canonical(fs::absolute(ldrawDir)).parent_path().parent_path()) {
  db.setStudio(&studio);
  const fs::path data = repo / "native" / "data";
  auto readOrThrow = [&](const fs::path& p) {
    const std::string text = readFile(p);
    if (text.empty()) throw std::runtime_error("missing or empty car8 data file: " + p.string());
    return text;
  };
  connect::loadWheelSeats(readOrThrow(data / "wheel-seats.json"), db);
  connect::loadBricknetJoints(readOrThrow(data / "bricknet-joints.json"), db);
  connect::loadExtraConnectors(readOrThrow(data / "extra-connectors.json"), db);
  gears.load(readOrThrow(data / "gears.json"));
  gears.loadScrews(readOrThrow(data / "screws.json"));
}

bool matches(std::string_view pattern, std::string_view part) {
  const std::string p = bare(pattern), q = bare(part);
  if (p.size() > 2 && p.front() == '*' && p.back() == '*') return q.find(p.substr(1, p.size() - 2)) != std::string::npos;
  if (!p.empty() && p.back() == '*') return q.compare(0, p.size() - 1, p, 0, p.size() - 1) == 0;
  return p == q;
}

namespace {
void addAllow(Allow& a, const nlohmann::json& j) {
  auto strings = [&](const char* key, std::vector<std::string>& out) {
    if (j.contains(key))
      for (const auto& v : j[key]) out.push_back(v.is_string() ? v.get<std::string>() : v.at("part").get<std::string>());
  };
  strings("ignore", a.ignore);
  strings("spins", a.spins);
  strings("articulated", a.articulated);
  if (j.contains("overlapPairs"))
    for (const auto& v : j["overlapPairs"]) a.overlapPairs.push_back({v.at("pair")[0], v.at("pair")[1], v.value("reason", "")});
  if (j.contains("unjoined"))
    for (const auto& v : j["unjoined"]) a.unjoined.push_back({v.at("parts").get<std::vector<std::string>>(), v.value("reason", "")});
}
}  // namespace

Allow loadAllow(std::string_view text, bool realSet) {
  const nlohmann::json j = nlohmann::json::parse(text);
  Allow a;
  addAllow(a, j);
  if (realSet && j.contains("realSet")) addAllow(a, j["realSet"]);
  return a;
}

Allow loadAllowFile(const fs::path& path, bool realSet) { return loadAllow(readFile(path), realSet); }

bool Report::pass() const {
  for (const GateResult& g : gates)
    if (g.hard && !g.pass) return false;
  return true;
}

const GateResult* Report::find(std::string_view gate) const {
  for (const GateResult& g : gates)
    if (g.gate == gate) return &g;
  return nullptr;
}

namespace {

GateResult connectedGate(const Model& model, const connect::Graph& graph, const Allow& allow, bool realSet) {
  GateResult r;
  r.gate = "connected";
  const auto& pieces = model.pieces();
  std::map<uint32_t, std::vector<uint32_t>> groups;
  for (uint32_t i = 0; i < pieces.size(); i++)
    if (!any(allow.ignore, pieces[i].part)) groups[graph.group[i]].push_back(i);
  uint32_t main = UINT32_MAX;
  size_t best = 0, others = 0;
  for (const auto& [id, list] : groups)
    if (list.size() > best) best = list.size(), main = id;
  for (const auto& [id, list] : groups) {
    if (id == main) continue;
    // A group half the size of the car or more is another model in the same file (a set with two cars).
    if (realSet && list.size() >= 50 && list.size() * 2 >= best) {
      others++;
      continue;
    }
    bool excused = false;
    for (const Allow::Loose& loose : allow.unjoined)
      excused = excused || std::all_of(list.begin(), list.end(), [&](uint32_t p) { return any(loose.parts, pieces[p].part); });
    if (excused) {
      r.suppressed++;
      continue;
    }
    Fault f{"connected", list, pieces[list.front()].world.t, std::to_string(list.size()) + " pieces not joined to the car"};
    r.faults.push_back(std::move(f));
  }
  r.pass = r.faults.empty();
  r.summary = std::to_string(groups.size()) + " groups, main " + std::to_string(best) + " pieces" + (others ? ", " + std::to_string(others) + " other models" : "");
  return r;
}

GateResult overlapsGate(const Model& model, const connect::Graph& graph, Env& env, const Allow& allow) {
  GateResult r;
  r.gate = "overlaps";
  const auto& pieces = model.pieces();
  const collide::Report rep = collide::findOverlaps(model, graph, env.cache, env.shapes);
  size_t duplicates = 0;
  for (const collide::Overlap& o : rep.overlaps) {
    const std::string& a = pieces[o.a].part;
    const std::string& b = pieces[o.b].part;
    if (any(allow.ignore, a) || any(allow.ignore, b)) continue;
    if (o.duplicate) {
      duplicates++;
      r.faults.push_back({"overlaps", {o.a, o.b}, o.point, "the same part placed twice: " + bare(a)});
      continue;
    }
    bool excused = false;
    for (const Allow::Pair& p : allow.overlapPairs)
      excused = excused || (matches(p.a, a) && matches(p.b, b)) || (matches(p.a, b) && matches(p.b, a));
    if (excused) {
      r.suppressed++;
      continue;
    }
    r.faults.push_back({"overlaps", {o.a, o.b}, o.point, bare(a) + " passes through " + bare(b)});
  }
  r.pass = r.faults.empty();
  r.summary = std::to_string(rep.overlaps.size()) + " overlaps (" + std::to_string(duplicates) + " duplicates)";
  return r;
}

/// How far a piece on one link is turned each way to look for a flush stop.
constexpr double kStopDegrees = 4.0;

Mat3 rotationAbout(Vec3 axis, double degrees) {
  const Vec3 k = normalized(axis);
  const double a = degrees * 3.14159265358979323846 / 180.0, c = std::cos(a), s = std::sin(a), t = 1 - c;
  Mat3 m;
  m.m[0] = t * k.x * k.x + c;       m.m[1] = t * k.x * k.y - s * k.z; m.m[2] = t * k.x * k.z + s * k.y;
  m.m[3] = t * k.x * k.y + s * k.z; m.m[4] = t * k.y * k.y + c;       m.m[5] = t * k.y * k.z - s * k.x;
  m.m[6] = t * k.x * k.z - s * k.y; m.m[7] = t * k.y * k.z + s * k.x; m.m[8] = t * k.z * k.z + c;
  return m;
}

/// Whether turning `unit` by `degrees` about the line (`point`, `axis`) runs any of it into a piece outside it.
bool stopped(const collide::World& world, const std::vector<uint32_t>& unit, Vec3 point, Vec3 axis, double degrees) {
  Xform turn;
  turn.r = rotationAbout(axis, degrees);
  turn.t = point - turn.r * point;
  for (uint32_t p : unit)
    if (world.hits(world.shape(p), turn * world.pose(p), unit)) return true;
  return false;
}

}  // namespace

bool heldByFlushStop(const collide::World& world, const std::vector<uint32_t>& unit, Vec3 point, Vec3 axis) {
  // A unit already crossing something where it stands would "hit" at any angle: that is no stop.
  return !stopped(world, unit, point, axis, 0) && stopped(world, unit, point, axis, kStopDegrees) && stopped(world, unit, point, axis, -kStopDegrees);
}

namespace {

GateResult pivotsGate(const Model& model, const connect::Graph& graph, Env& env, const Allow& allow) {
  GateResult r;
  r.gate = "pivots";
  const auto& pieces = model.pieces();
  kin::SystemOptions options;
  const kin::System sys = kin::buildSystem(model, graph, &env.cache, &env.shapes, options);
  const kin::Mobility mob = kin::mobility(sys);
  const collide::World world(model, env.cache, env.shapes);
  size_t locked = 0;
  for (const kin::Freedom& f : mob.freedoms) {
    std::vector<uint32_t> moved;
    for (uint32_t b : f.bodies)
      for (uint32_t p : sys.pieces[b]) moved.push_back(p);
    const bool ignored = std::all_of(moved.begin(), moved.end(), [&](uint32_t p) { return any(allow.ignore, pieces[p].part); });
    if (ignored || moved.empty()) continue;
    const bool articulated = std::any_of(moved.begin(), moved.end(), [&](uint32_t p) { return any(allow.articulated, pieces[p].part); });
    const bool spinner = moved.size() == 1 && any(allow.spins, pieces[moved.front()].part);
    if (articulated || spinner) {
      r.suppressed++;
      continue;
    }
    // A flush stop: turned a little either way about its one link, it runs into a neighbour.
    if (f.local && f.link < sys.links.size() && sys.links[f.link].kind != connect::JointKind::Prismatic) {
      const kin::Link& link = sys.links[f.link];
      if (heldByFlushStop(world, moved, link.point, link.axis)) {
        locked++;
        continue;
      }
    }
    std::string names;
    for (size_t k = 0; k < moved.size() && k < 6; k++) names += (k ? " " : "") + bare(pieces[moved[k]].part);
    if (moved.size() > 6) names += " ...";
    r.faults.push_back({"pivots", moved, pieces[moved.front()].world.t, std::to_string(moved.size()) + " pieces turn freely: " + names});
  }
  r.pass = r.faults.empty();
  r.summary = std::to_string(mob.freedoms.size()) + " freedoms, " + std::to_string(locked) + " held by a flush stop";
  return r;
}

GateResult keepOutGate(const Model& model, Env& env, const Allow& allow, const std::vector<KeepOut>& keepOuts) {
  GateResult r;
  r.gate = "keepout";
  const auto& pieces = model.pieces();
  for (const KeepOut& k : keepOuts) {
    for (uint32_t i = 0; i < pieces.size(); i++) {
      if (std::find(k.exempt.begin(), k.exempt.end(), i) != k.exempt.end() || any(allow.ignore, pieces[i].part)) continue;
      const auto mesh = model.mesh(pieces[i].part, env.cache);
      const auto& pos = mesh->positions;
      for (size_t v = 0; v + 2 < pos.size(); v += 3) {
        const Vec3 p = pieces[i].world.apply(Vec3{pos[v], pos[v + 1], pos[v + 2]});
        bool inside = false;
        if (k.kind == KeepOut::Box) {
          inside = p.x > k.a.x && p.x < k.b.x && p.y > k.a.y && p.y < k.b.y && p.z > k.a.z && p.z < k.b.z;
        } else {
          const Vec3 axis = k.b - k.a;
          const double len2 = dot(axis, axis);
          const double t = len2 > 0 ? dot(p - k.a, axis) / len2 : 0;
          if (t > 0 && t < 1) {
            const Vec3 q = k.a + axis * t;
            const Vec3 d = p - q;
            inside = dot(d, d) < k.radius * k.radius;
          }
        }
        if (inside) {
          r.faults.push_back({"keepout", {i}, p, bare(pieces[i].part) + " enters " + k.name});
          break;
        }
      }
    }
  }
  r.pass = r.faults.empty();
  r.summary = std::to_string(keepOuts.size()) + " volumes";
  return r;
}

GateResult stabilityGate(const Model& model, const connect::Graph& graph, Env& env) {
  GateResult r;
  r.gate = "stability";
  r.hard = false;
  const stable::Result s = stable::check(model, graph, env.cache);
  r.pass = s.stands;
  for (uint32_t p : s.unsupported) r.faults.push_back({"stability", {p}, model.pieces()[p].world.t, bare(model.pieces()[p].part) + " reaches the floor through no joint"});
  char buf[96];
  std::snprintf(buf, sizeof buf, "stands %s, margin %.1f LDU, %.0f g", s.stands ? "yes" : "no", s.margin, s.mass);
  r.summary = buf;
  return r;
}

GateResult craftsmanshipGate(const Model& model) {
  GateResult r;
  r.gate = "craft";
  r.hard = true;
  const auto& pieces = model.pieces();
  int wheels = 0, iconsWheels = 0, seats = 0, snot = 0, angled = 0, halfStud = 0;
  for (uint32_t i = 0; i < pieces.size(); i++) {
    const Piece& p = pieces[i];
    const std::string b = bare(p.part);
    const double uy = std::abs(p.world.r.m[4]);
    if (uy < 0.01) snot++;
    else if (uy < 0.99) angled++;
    const double mx = std::abs(std::fmod(std::abs(p.world.t.x), 20.0) - 10.0);
    const double mz = std::abs(std::fmod(std::abs(p.world.t.z), 20.0) - 10.0);
    if (mx < 0.6 || mz < 0.6) halfStud++;

    if (b == "3829c01") {
      wheels++;
      // Under r0 (Deg0), steering column +Z points backward toward the driver (+Z in car space).
      if (p.world.r.m[8] <= 0.5) {
        r.faults.push_back({"craft", {i}, p.world.t, "steering wheel 3829c01 faces windscreen (must use r0 toward driver)"});
      }
    } else if (b == "2819") {
      iconsWheels++;
    } else if (b == "4079") {
      seats++;
    }
  }
  if (wheels > 0 && seats == 0) {
    r.faults.push_back({"craft", {}, {}, "cockpit has steering wheel (3829c01) but no bucket seat (4079)"});
  }
  r.pass = r.faults.empty();
  const double n = std::max<double>(1.0, static_cast<double>(pieces.size()));
  char buf[128];
  std::snprintf(buf, sizeof buf, "SNOT %.0f%%, half-stud %.0f%%, %d wheel, %d seats",
                100.0 * (snot + angled) / n, 100.0 * halfStud / n, wheels + iconsWheels, seats);
  r.summary = buf;
  return r;
}

GateResult certifyGate(const Model& model, Env& env) {
  GateResult r;
  r.gate = "certify";
  r.hard = false;
  Model copy = model;
  connect::Graph graph;
  plan::Options options;
  const plan::Plan p = plan::planModel(copy, graph, env.db, &env.gears, env.cache, env.shapes, options);
  const plan::Certificate c = plan::certify(copy, graph, env.cache, env.shapes, p);
  r.pass = c.ok();
  r.summary = std::to_string(c.certified) + " of " + std::to_string(c.total) + " moves certified";
  return r;
}

}  // namespace

Report check(const Model& model, Env& env, const Allow& allow, const CheckOptions& options) {
  Report report;
  const connect::Graph graph = connect::buildGraph(model, env.db, &env.gears, &env.cache);
  report.gates.push_back(connectedGate(model, graph, allow, options.realSet));
  report.gates.push_back(overlapsGate(model, graph, env, allow));
  report.gates.push_back(pivotsGate(model, graph, env, allow));
  report.gates.back().hard = !options.realSet;
  report.gates.push_back(keepOutGate(model, env, allow, options.keepOuts));
  report.gates.push_back(craftsmanshipGate(model));
  report.gates.back().hard = !options.realSet;
  report.gates.push_back(stabilityGate(model, graph, env));
  if (options.certify) report.gates.push_back(certifyGate(model, env));
  return report;
}

std::string format(const Report& report, const Model& model, size_t maxFaults) {
  std::string out;
  char buf[256];
  for (const GateResult& g : report.gates) {
    std::snprintf(buf, sizeof buf, "%-10s %-4s %-4s faults %-3zu suppressed %-3zu %s\n", g.gate.c_str(), g.hard ? "hard" : "soft", g.pass ? "PASS" : "FAIL", g.faults.size(), g.suppressed, g.summary.c_str());
    out += buf;
  }
  out += report.pass() ? "verdict    PASS\n" : "verdict    FAIL\n";
  size_t shown = 0;
  for (const GateResult& g : report.gates)
    for (const Fault& f : g.faults) {
      if (shown++ >= maxFaults) return out + "  ...\n";
      std::snprintf(buf, sizeof buf, "  %-10s at %.0f %.0f %.0f  %s\n", f.gate.c_str(), f.at.x, f.at.y, f.at.z, f.what.c_str());
      out += buf;
    }
  (void)model;
  return out;
}

}  // namespace bm::gen::car8
