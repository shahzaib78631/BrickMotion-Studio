#include "bm/gen/car8/builder.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <nlohmann/json.hpp>
#include <sstream>
#include "bm/collide/world.h"
#include "bm/connect/graph.h"
#include "bm/connect/mate.h"

namespace bm::gen::car8 {

namespace {
std::string dat(std::string part) {
  if (part.size() < 4 || part.compare(part.size() - 4, 4, ".dat") != 0) part += ".dat";
  return part;
}
double dist(Vec3 a, Vec3 b) { return length(a - b); }
/// A connector longer than a stud (an axle, a pin, a bar, a hole through a beam) can hold more
/// than one partner along its length; a stud or an anti-stud holds one.
bool shared(const connect::Connector& c) { return c.length > 8.5; }
/// A ring that slips over a stud (the minifig ring) leaves the stud free for what goes on top.
bool passThrough(const std::string& part) { return part == "11010.dat"; }

/// The frame (side, axis x side, axis) as columns.
Mat3 frame(Vec3 side, Vec3 axis) {
  const Vec3 s = normalized(side), a = normalized(axis), u = cross(a, s);
  Mat3 m;
  m.m[0] = s.x, m.m[1] = u.x, m.m[2] = a.x;
  m.m[3] = s.y, m.m[4] = u.y, m.m[5] = a.y;
  m.m[6] = s.z, m.m[7] = u.z, m.m[8] = a.z;
  return m;
}
Mat3 transposed(const Mat3& a) {
  Mat3 t;
  for (int i = 0; i < 3; i++)
    for (int j = 0; j < 3; j++) t.m[i * 3 + j] = a.m[j * 3 + i];
  return t;
}
/// Any unit vector square to `a`.
Vec3 square(Vec3 a) {
  const Vec3 t = std::abs(a.y) < 0.9 ? Vec3{0, 1, 0} : Vec3{1, 0, 0};
  return normalized(cross(a, t));
}
/// Snaps tiny float noise so the LDraw output stays exact.
double clean(double v) {
  const double r = std::round(v * 1000.0) / 1000.0;
  return std::abs(r) < 1e-9 ? 0.0 : r;
}

/// Proper reflection matrix (det = -1) across a part's local symmetry plane.
Mat3 localReflection(const std::string& plane) {
  Mat3 f;
  if (plane == "y") {
    f.m[4] = -1;
  } else if (plane == "z") {
    f.m[8] = -1;
  } else if (plane == "xz") {
    // Reflection across local x = z swaps X and Z.
    f.m[0] = 0; f.m[2] = 1;
    f.m[6] = 1; f.m[8] = 0;
  } else if (plane == "-xz") {
    // Reflection across local x = -z maps (x, y, z) -> (-z, y, -x).
    f.m[0] = 0;  f.m[2] = -1;
    f.m[6] = -1; f.m[8] = 0;
  } else {
    f.m[0] = -1;  // default "x": reflection across local x = 0
  }
  return f;
}
}  // namespace

Mat3 turnY(int quarters) {
  const int q = ((quarters % 4) + 4) % 4;
  static const double c[4] = {1, 0, -1, 0}, sn[4] = {0, 1, 0, -1};
  // LDraw: +X right, -Z away; a positive quarter takes +X to -Z (counter-clockwise from above).
  Mat3 m;
  m.m[0] = c[q], m.m[1] = 0, m.m[2] = sn[q];
  m.m[3] = 0, m.m[4] = 1, m.m[5] = 0;
  m.m[6] = -sn[q], m.m[7] = 0, m.m[8] = c[q];
  return m;
}

Mat3 rows(std::initializer_list<double> v) {
  Mat3 m;
  int i = 0;
  for (double x : v) m.m[i++] = x;
  return m;
}

Catalog Catalog::load(std::string_view json) {
  Catalog c;
  const nlohmann::json j = nlohmann::json::parse(json);
  if (j.contains("mirror"))
    for (const auto& pair : j["mirror"]) {
      const std::string a = dat(pair[0].get<std::string>()), b = dat(pair[1].get<std::string>());
      c.mirror[a] = b;
      c.mirror[b] = a;
    }
  if (j.contains("plane"))
    for (const auto& [part, axis] : j["plane"].items()) c.plane[dat(part)] = axis.get<std::string>();
  return c;
}

Builder::Builder(Env& env, Catalog catalog) : env_(env), catalog_(std::move(catalog)) {}

Builder::Builder(Env& env) : env_(env) {
  std::ifstream in(env.repo / "native" / "data" / "car8" / "catalog.json");
  std::stringstream text;
  text << in.rdbuf();
  if (!text.str().empty()) catalog_ = Catalog::load(text.str());
}

connect::Connector Builder::connector(uint32_t p, int c) {
  return connect::transformed(local(pieces_.at(p).part).at(static_cast<size_t>(c)), pieces_.at(p).world);
}

const std::vector<connect::Connector>& Builder::local(const std::string& part) {
  auto it = connectors_.find(part);
  if (it == connectors_.end()) it = connectors_.emplace(part, env_.db.get(part)).first;
  return *it->second;
}

bool Builder::fail(std::string why) {
  error_ = std::move(why);
  errors_.push_back(error_);
  return false;
}

int Builder::mates(uint32_t p) const {
  int n = 0;
  for (const Edge& e : edges_) n += (e.a == p || e.b == p);
  return n;
}

int Builder::find(const std::string& part, Vec3 at, int genderWanted) const {
  const auto it = connectors_.find(part);
  if (it == connectors_.end()) return -1;
  int best = -1;
  double bestD = 0.6;
  for (size_t i = 0; i < it->second->size(); i++) {
    const connect::Connector& c = (*it->second)[i];
    if (genderWanted >= 0 && static_cast<int>(c.gender) != genderWanted) continue;
    const double d = dist(c.start, at);
    if (d < bestD) bestD = d, best = static_cast<int>(i);
  }
  return best;
}

bool Builder::free(uint32_t p, Vec3 at) const {
  if (p >= pieces_.size()) return false;
  const int c = find(pieces_[p].part, at, -1);
  return c >= 0 && (!used_[p][c] || shared((*connectors_.at(pieces_[p].part))[c]));
}

uint32_t Builder::root(std::string part, int colour, const Xform& world, std::string g, std::string label) {
  part = dat(part);
  local(part);
  if (colourTable_) {
    const auto res = resolveColour(part, colour, *colourTable_, true, false);
    if (res.ok) colour = res.colour;
  }
  pieces_.push_back({part, colour, world, std::move(g), std::move(label), asymmetric_});
  used_.emplace_back(local(part).size(), 0);
  return static_cast<uint32_t>(pieces_.size() - 1);
}

bool Builder::checkClash(const Placed& p, std::string& clashWho) {
  Model::Data data{{}, {}, {}, env_.library.withInline({}), {}};
  std::vector<size_t> origIndex;
  const auto addPiece = [&](const std::string& name, int c, const Xform& w) {
    Piece pc;
    pc.id = std::to_string(data.pieces.size());
    pc.part = name;
    pc.color = c;
    pc.world = w;
    data.pieces.push_back(std::move(pc));
  };
  for (size_t k = 0; k < pieces_.size(); k++) {
    if (dist(pieces_[k].world.t, p.world.t) < 260.0) {
      addPiece(pieces_[k].part, pieces_[k].colour, pieces_[k].world);
      origIndex.push_back(k);
    }
  }
  addPiece(p.part, p.colour, p.world);
  const Model m(std::move(data));
  const connect::Graph graph = connect::buildGraph(m, env_.db, &env_.gears, &env_.cache);
  const uint32_t last = static_cast<uint32_t>(m.pieces().size() - 1);
  for (const collide::Overlap& o : collide::findOverlaps(m, graph, env_.cache, env_.shapes).overlaps) {
    if (o.a == last || o.b == last) {
      const uint32_t other = (o.a == last) ? o.b : o.a;
      const Placed& hit = pieces_[origIndex[other]];
      char buf[128];
      std::snprintf(buf, sizeof buf, "%s (%s) at (%.0f %.0f %.0f)", hit.part.c_str(), hit.label.c_str(),
                    o.point.x, o.point.y, o.point.z);
      clashWho = buf;
      return true;
    }
  }
  return false;
}

std::optional<uint32_t> Builder::add(Placed p, bool hidden) {
  if (colourTable_) {
    const ColourResolution res = resolveColour(p.part, p.colour, *colourTable_, hidden, strictColours_);
    if (!res.ok) {
      fail(p.label + ": " + res.error);
      return std::nullopt;
    }
    p.colour = res.colour;
  }

  const auto& mine = local(p.part);
  std::vector<connect::Connector> world;
  world.reserve(mine.size());
  for (const auto& c : mine) world.push_back(connect::transformed(c, p.world));
  std::vector<Edge> found;
  for (uint32_t q = 0; q < pieces_.size(); q++) {
    if (dist(pieces_[q].world.t, p.world.t) > 400) continue;
    const auto& theirs = local(pieces_[q].part);
    for (size_t j = 0; j < theirs.size(); j++) {
      const connect::Connector other = connect::transformed(theirs[j], pieces_[q].world);
      for (size_t i = 0; i < world.size(); i++) {
        if (world[i].gender == other.gender) continue;
        if (dist(world[i].start, other.start) > world[i].length + other.length + 2) continue;
        if (connect::mate(world[i], other)) found.push_back({q, static_cast<uint32_t>(pieces_.size()), static_cast<int>(j), static_cast<int>(i)});
      }
    }
  }
  if (found.empty()) {
    fail(p.label + ": " + p.part + " mates nothing");
    return std::nullopt;
  }
  for (const Edge& e : found)
    if (used_[e.a][e.ca] && !shared(local(pieces_[e.a].part)[e.ca]) && !passThrough(p.part) && !passThrough(pieces_[e.a].part)) {
      std::string by;
      for (const Edge& u : edges_)
        if ((u.a == e.a && u.ca == e.ca) || (u.b == e.a && u.cb == e.ca)) by += " " + pieces_[u.a == e.a ? u.b : u.a].label;
      const connect::Connector c = connect::transformed(local(pieces_[e.a].part)[e.ca], pieces_[e.a].world);
      fail(p.label + ": " + p.part + " would take connector " + std::to_string(e.ca) + " of " + pieces_[e.a].part + " (piece " + std::to_string(e.a) + ") at " +
           std::to_string(int(c.start.x)) + " " + std::to_string(int(c.start.y)) + " " + std::to_string(int(c.start.z)) + ", already used by" + by + " (mine " + std::to_string(e.cb) + ")");
      return std::nullopt;
    }

  if (checkOverlaps_) {
    std::string clashWho;
    if (checkClash(p, clashWho)) {
      fail(p.label + ": " + p.part + " clashes with " + clashWho);
      return std::nullopt;
    }
  }

  const uint32_t id = static_cast<uint32_t>(pieces_.size());
  p.asymmetric = p.asymmetric || asymmetric_;
  pieces_.push_back(std::move(p));
  used_.emplace_back(mine.size(), 0);
  for (const Edge& e : found) {
    if (!passThrough(pieces_[id].part)) used_[e.a][e.ca] = 1;
    used_[id][e.cb] = 1;
    edges_.push_back(e);
  }
  return id;
}

std::optional<uint32_t> Builder::mate(Port onto, std::string part, Vec3 mineAt, const Mat3& want, int colour,
                                      std::string label, bool hidden) {
  part = dat(part);
  if (label.empty()) label = part;
  if (onto.piece >= pieces_.size()) return fail(label + ": no piece " + std::to_string(onto.piece)), std::nullopt;
  const Placed& base = pieces_[onto.piece];
  const int tc = find(base.part, onto.at, -1);
  auto where = [](Vec3 p) {
    char b[64];
    std::snprintf(b, sizeof b, "(%g %g %g)", p.x, p.y, p.z);
    return std::string(b);
  };
  if (tc < 0) return fail(label + ": " + base.part + " has no connector starting at " + where(onto.at)), std::nullopt;
  if (used_[onto.piece][tc] && !shared(local(base.part)[tc])) return fail(label + ": that connector of " + base.part + " is already used"), std::nullopt;
  const connect::Connector target = connect::transformed(local(base.part)[tc], base.world);
  local(part);
  const int mc = find(part, mineAt, target.gender == connect::Gender::Male ? 1 : 0);
  if (mc < 0) return fail(label + ": " + part + " has no " + (target.gender == connect::Gender::Male ? "female" : "male") + " connector starting at " + where(mineAt)), std::nullopt;
  const connect::Connector& m = local(part)[mc];

  // Every way to lay the part's connector along the target's (8 turns about the axis, either way
  // along it); of those that seat (meeting starts, or slid along the axis), the nearest `want`.
  const Vec3 ta = normalized(target.axis);
  const Vec3 ts = target.side == Vec3{} ? square(ta) : normalized(target.side);
  const Vec3 tu = cross(ta, ts);
  const Vec3 ms = m.side == Vec3{} ? square(m.axis) : m.side;
  std::optional<Xform> best;
  double bestScore = 1e18;
  for (int flip = 0; flip < 2; flip++)
    for (int turn = 0; turn < 8; turn++) {
      const double a = turn * 3.14159265358979323846 / 4;
      const Vec3 axis = flip ? -ta : ta;
      const Vec3 side = ts * std::cos(a) + tu * std::sin(a);
      const Mat3 r = frame(side, axis) * transposed(frame(ms, m.axis));
      double agree = 0;
      for (int k = 0; k < 9; k++) agree += r.m[k] * want.m[k];
      for (double slide = 0; slide <= 40; slide += 0.5)
        for (int sign : {1, -1}) {
          if (slide == 0 && sign < 0) continue;
          Xform xf;
          xf.r = r;
          xf.t = target.start + ta * (slide * sign) - r * m.start;
          const auto mt = connect::mate(connect::transformed(m, xf), target);
          if (!mt) continue;
          // Orientation first (agree is 3 for the wanted rotation), then the deepest grip, then the nearest seat.
          const double score = -agree * 1000 - mt->grip + slide * 0.01;
          if (score < bestScore) bestScore = score, best = xf;
        }
    }
  if (!best) return fail(label + ": " + part + " does not mate " + base.part + " at " + where(onto.at)), std::nullopt;
  for (double& v : best->r.m) v = clean(v);
  best->t = {clean(best->t.x), clean(best->t.y), clean(best->t.z)};
  return add({part, colour, *best, group_, label, asymmetric_}, hidden);
}

std::optional<uint32_t> Builder::place(std::string part, int colour, const Xform& world, std::string label, bool hidden) {
  part = dat(part);
  if (label.empty()) label = part;
  return add({part, colour, world, group_, label, asymmetric_}, hidden);
}

bool Builder::mirrorX(const std::function<bool(Builder&)>& body, std::map<uint32_t, uint32_t>* copies) {
  const size_t first = pieces_.size();
  if (!body(*this)) return false;
  const size_t last = pieces_.size();
  Mat3 m;
  m.m[0] = -1;
  for (size_t i = first; i < last; i++) {
    const Placed p = pieces_[i];
    const auto twin = catalog_.mirror.find(p.part);
    // Mirrored in the world's X, then in the part's own mirror plane, so det(R) stays +1.
    // Always honour `catalog_.plane` even for handed twins (e.g. 5091/5092 mirror across local Z).
    const auto plane = catalog_.plane.find(p.part);
    const std::string planeName = plane == catalog_.plane.end() ? "x" : plane->second;
    const Mat3 flip = localReflection(planeName);
    Xform xf;
    xf.r = m * p.world.r * flip;
    for (double& v : xf.r.m) v = clean(v);
    xf.t = {clean(-p.world.t.x), clean(p.world.t.y), clean(p.world.t.z)};
    const bool own = twin == catalog_.mirror.end();
    if (own && std::abs(p.world.t.x) < 0.01) {  // on the centre line, its own mirror
      if (copies) (*copies)[static_cast<uint32_t>(i)] = static_cast<uint32_t>(i);
      continue;
    }
    const auto copy = add({own ? p.part : twin->second, p.colour, xf, p.group, p.label + " (mirror)", p.asymmetric});
    if (!copy) return false;
    if (copies) (*copies)[static_cast<uint32_t>(i)] = *copy;
  }
  return true;
}

std::vector<Builder::FreePort> Builder::freePorts() const {
  std::vector<FreePort> out;
  for (uint32_t p = 0; p < pieces_.size(); p++) {
    const auto& list = *connectors_.at(pieces_[p].part);
    for (size_t c = 0; c < list.size(); c++) {
      if (used_[p][c] || list[c].kind != connect::SnapKind::Cyl) continue;
      const connect::Connector w = connect::transformed(list[c], pieces_[p].world);
      out.push_back({p, list[c].start, w.start, w.axis, list[c].gender == connect::Gender::Male, list[c].length});
    }
  }
  return out;
}

namespace {
std::string line(const Placed& p) {
  char buf[256];
  const auto& r = p.world.r.m;
  std::snprintf(buf, sizeof buf, "1 %d %g %g %g %g %g %g %g %g %g %g %g %g %s\n", p.colour, clean(p.world.t.x), clean(p.world.t.y), clean(p.world.t.z), clean(r[0]), clean(r[1]), clean(r[2]), clean(r[3]), clean(r[4]),
                clean(r[5]), clean(r[6]), clean(r[7]), clean(r[8]), p.part.c_str());
  return buf;
}
}  // namespace

std::string Builder::ldr() const {
  std::string out;
  for (const Placed& p : pieces_) out += line(p);
  return out;
}

std::string Builder::mpd(const std::string& name) const {
  // Groups in order, chassis first; within each, steps in the order their first piece was placed.
  std::vector<std::string> groups;
  for (const Placed& p : pieces_)
    if (std::find(groups.begin(), groups.end(), p.group) == groups.end()) groups.push_back(p.group);
  std::stable_partition(groups.begin(), groups.end(), [](const std::string& g) { return g == "chassis"; });
  const auto stepOf = [](const std::string& label) {
    const std::string tail = " (mirror)";
    return label.size() >= tail.size() && label.compare(label.size() - tail.size(), tail.size(), tail) == 0 ? label.substr(0, label.size() - tail.size()) : label;
  };
  std::string out = "0 FILE " + name + "\n0 " + name + "\n0 Name: " + name + "\n";
  for (const std::string& g : groups) out += "1 16 0 0 0 1 0 0 0 1 0 0 0 1 " + g + ".ldr\n0 STEP\n";
  for (const std::string& g : groups) {
    out += "\n0 FILE " + g + ".ldr\n0 " + g + "\n0 Name: " + g + ".ldr\n";
    std::vector<std::string> steps;
    for (const Placed& p : pieces_)
      if (p.group == g && std::find(steps.begin(), steps.end(), stepOf(p.label)) == steps.end()) steps.push_back(stepOf(p.label));
    for (const std::string& step : steps) {
      for (const Placed& p : pieces_)
        if (p.group == g && stepOf(p.label) == step) out += line(p);
      out += "0 STEP\n";
    }
  }
  return out;
}

}  // namespace bm::gen::car8
