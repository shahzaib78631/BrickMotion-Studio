#include "bm/connect/graph.h"

#include <algorithm>
#include <cmath>
#include <numeric>
#include <unordered_map>
#include "bm/collide/tolerances.h"
#include "bm/connect/tolerances.h"

namespace bm::connect {
namespace {

// Points are entered into the hash this far apart along a connector, and each point is
// entered into every cell within kReach of it. Two mated connectors share an axis to within
// kAxisOffset, so some pair of their points is within kSampleStep/2 + kAxisOffset < kReach.
constexpr double kSampleStep = 8.0;
constexpr double kReach = 6.0;

struct Placed {
  Connector connector;
  uint32_t piece;
};

uint64_t cellKey(int64_t x, int64_t y, int64_t z) {
  // 21 bits per axis: +-16,000,000 LDU at a 16 LDU cell. Models are far smaller.
  const uint64_t mask = (1ull << 21) - 1;
  return ((static_cast<uint64_t>(x) & mask) << 42) | ((static_cast<uint64_t>(y) & mask) << 21) | (static_cast<uint64_t>(z) & mask);
}

struct UnionFind {
  std::vector<uint32_t> parent;
  explicit UnionFind(size_t n) : parent(n) { std::iota(parent.begin(), parent.end(), 0u); }
  uint32_t find(uint32_t i) {
    while (parent[i] != i) i = parent[i] = parent[parent[i]];
    return i;
  }
  void join(uint32_t a, uint32_t b) { parent[find(a)] = find(b); }
  /// Renumbers the sets 0..n-1 in order of first appearance; returns the count.
  uint32_t label(std::vector<uint32_t>& out) {
    std::unordered_map<uint32_t, uint32_t> ids;
    out.resize(parent.size());
    for (uint32_t i = 0; i < parent.size(); i++) out[i] = ids.emplace(find(i), static_cast<uint32_t>(ids.size())).first->second;
    return static_cast<uint32_t>(ids.size());
  }
};

/// Pieces that are exact duplicates of one another get the same number.
std::vector<uint32_t> twins(const Model& model) {
  std::vector<uint32_t> out(model.pieces().size());
  std::unordered_map<std::string, uint32_t> seen;
  for (uint32_t i = 0; i < out.size(); i++) {
    const Piece& p = model.pieces()[i];
    std::string key = p.part;
    auto add = [&](double v) { key += ' ' + std::to_string(std::llround(v * 1000)); };
    add(p.world.t.x);
    add(p.world.t.y);
    add(p.world.t.z);
    for (double v : p.world.r.m) add(v);
    out[i] = seen.emplace(std::move(key), i).first->second;
  }
  return out;
}

std::string lowerAscii(std::string_view s) {
  std::string out(s);
  for (char& c : out)
    if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
  return out;
}

bool hasWord(std::string_view text, const char* word) {
  return lowerAscii(text).find(word) != std::string::npos;
}

std::string embeddedName(const std::string& name) {
  const size_t at = name.rfind(" - ");
  return at == std::string::npos ? name : name.substr(at + 3);
}

bool isStickerFile(const ldraw::File* file, const ldraw::Library& lib, int depth = 0) {
  if (!file || depth >= 8) return false;
  const std::string cat = lowerAscii(file->category);
  if (cat == "sticker shortcut") return false;
  if (cat == "sticker") return true;
  const std::string& d = file->description;
  if (d.rfind("~Moved to", 0) == 0) {
    for (const ldraw::Command& c : file->cmds)
      if (c.type == ldraw::Cmd::Ref) return isStickerFile(lib.find(c.file), lib, depth + 1);
    return false;
  }
  std::string dl = lowerAscii(d);
  size_t s = 0;
  while (s < dl.size() && (dl[s] == '~' || dl[s] == '_' || dl[s] == ' ')) s++;
  if (dl.compare(s, 8, "sticker ") == 0 || dl.compare(s, dl.size() - s, "sticker") == 0) return true;
  for (const ldraw::Command& c : file->cmds)
    if (c.type == ldraw::Cmd::Ref && lowerAscii(c.file).rfind("s/stickerback", 0) == 0) return true;
  return false;
}

bool stickerPart(const std::string& part, const ldraw::Library& lib) {
  if (isStickerFile(lib.find(part), lib)) return true;
  if (lib.isInline(part)) {
    const std::string base = embeddedName(part);
    if (base != part && isStickerFile(lib.find(base), lib)) return true;
  }
  return false;
}

/// Whether a placed "part" is really a stretch of a flexible element or a bare primitive.
/// The library says so itself: a primitive lives under p/, and a part that is not meant to
/// be used alone has a description starting with '~' ("~Hose Flexible Segment",
/// "~Electric Cable 3LDU Twin"), excluding obsolete rigid parts ("~... (Obsolete)") and
/// bare stickers. Files that tools generate inside a model for bent hoses and cables are
/// named by their segment type ("LS60", "...wireseg"). A "~Moved to X" file is judged by
/// what it moved to.
bool segmentPart(const std::string& part, const ldraw::Library& lib, int depth = 0) {
  const ldraw::File* file = lib.find(part);
  if (!file) return false;
  if (!lib.isInline(part)) {
    if (const auto path = lib.resolve(part)) {
      const std::string dir = path->parent_path().generic_string();
      if (dir.size() >= 2 && (dir.find("/p/") != std::string::npos || dir.compare(dir.size() - 2, 2, "/p") == 0)) return true;
    }
  }
  const std::string& d = file->description;
  if (d.rfind("~Moved to", 0) == 0) {
    for (const ldraw::Command& c : file->cmds)
      if (c.type == ldraw::Cmd::Ref) return depth < 8 && segmentPart(c.file, lib, depth + 1);
    return false;
  }
  if (hasWord(file->category, "obsolete") || hasWord(d, "(obsolete)")) return false;
  if (isStickerFile(file, lib, depth)) return false;
  if (!d.empty() && d[0] == '~') return true;
  if (hasWord(d, "segment") || hasWord(part, "wireseg")) return true;
  if (lib.isInline(part)) {
    // Generated hose and cable stretches: "<set> - ls70.dat", or described as "LS70".
    const size_t at = part.rfind(" - ");
    const std::string tail = at == std::string::npos ? part : part.substr(at + 3);
    auto lsynth = [](const std::string& t) { return t.size() >= 3 && (t[0] == 'l' || t[0] == 'L') && (t[1] == 's' || t[1] == 'S') && t[2] >= '0' && t[2] <= '9'; };
    if (lsynth(tail) || lsynth(d)) return true;
  }
  return false;
}

double pointEdgeSq(Vec3 p, Vec3 a, Vec3 b) {
  const Vec3 ab = b - a;
  const double len2 = dot(ab, ab);
  const double u = len2 > 1e-20 ? std::clamp(dot(p - a, ab) / len2, 0.0, 1.0) : 0.0;
  const Vec3 d = p - (a + ab * u);
  return dot(d, d);
}

double pointTriSq(Vec3 p, Vec3 a, Vec3 b, Vec3 c, Vec3 n) {
  const double dist = dot(p - a, n);
  const Vec3 q = p - n * dist;
  if (dot(n, cross(b - a, q - a)) >= -1e-9 && dot(n, cross(c - b, q - b)) >= -1e-9 && dot(n, cross(a - c, q - c)) >= -1e-9)
    return dist * dist;
  return std::min({pointEdgeSq(p, a, b), pointEdgeSq(p, b, c), pointEdgeSq(p, c, a)});
}

bool boxesMeetPadded(const Box& a, const Box& b, double pad) {
  return !a.empty() && !b.empty() &&
         a.min.x - pad <= b.max.x && b.min.x - pad <= a.max.x &&
         a.min.y - pad <= b.max.y && b.min.y - pad <= a.max.y &&
         a.min.z - pad <= b.max.z && b.min.z - pad <= a.max.z;
}

MateZone stickerZone(const Box& box) {
  const Vec3 c = (box.min + box.max) * 0.5;
  const Vec3 s = box.max - box.min;
  const double e[3] = {s.x, s.y, s.z};
  int major = 0;
  if (e[1] > e[major]) major = 1;
  if (e[2] > e[major]) major = 2;
  const double crossR = 0.5 * std::hypot(e[(major + 1) % 3], e[(major + 2) % 3]);
  const double halfSpan = std::max(0.0, 0.5 * e[major] - crossR);
  Vec3 axis{};
  if (major == 0) axis.x = 1;
  else if (major == 1) axis.y = 1;
  else axis.z = 1;
  return {c - axis * halfSpan, c + axis * halfSpan, crossR + collide::kZonePad};
}

/// Bonds bare sticker parts (those with no mechanical connectors) to the rigid part(s) whose
/// outer surface directly underlies the sticker's interior area.
void bondStickers(const Model& model, const std::vector<uint32_t>& twin, ldraw::PartCache* parts, Graph& g) {
  const std::vector<Piece>& pieces = model.pieces();
  const uint32_t n = static_cast<uint32_t>(pieces.size());
  std::vector<uint8_t> isSticker(n, 0);
  std::vector<uint32_t> stickers;
  {
    std::unordered_map<std::string, bool> known;
    for (uint32_t i = 0; i < n; i++) {
      auto it = known.find(pieces[i].part);
      if (it == known.end()) it = known.emplace(pieces[i].part, stickerPart(pieces[i].part, model.library())).first;
      isSticker[i] = it->second;
      if (it->second && !g.hasConnectors[i] && !g.isSegment[i]) stickers.push_back(i);
    }
  }
  if (stickers.empty()) return;

  std::unordered_map<std::string, std::shared_ptr<const ldraw::Mesh>> localMeshes;
  auto meshOf = [&](const std::string& part) -> std::shared_ptr<const ldraw::Mesh> {
    if (parts) return model.mesh(part, *parts);
    auto it = localMeshes.find(part);
    if (it != localMeshes.end()) return it->second;
    auto m = std::make_shared<ldraw::Mesh>(ldraw::flatten(part, model.library()));
    return localMeshes.emplace(part, std::move(m)).first->second;
  };

  std::vector<std::shared_ptr<const ldraw::Mesh>> meshes(n);
  std::vector<Box> worldBoxes(n);
  for (uint32_t i = 0; i < n; i++) {
    if (g.isSegment[i]) continue;
    meshes[i] = meshOf(pieces[i].part);
    if (meshes[i] && !meshes[i]->bounds.empty()) worldBoxes[i] = meshes[i]->bounds.transformed(pieces[i].world);
  }

  struct Sample {
    Vec3 point;
    double weight;
  };
  struct Tri {
    Vec3 a, b, c, n;
    Box box;
  };
  struct Candidate {
    uint32_t host = 0;
    std::vector<double> distSq;
    double coveredArea = 0;
    double meanDist = 1e30;
  };

  const double primarySq = kStickerGap * kStickerGap;
  const double secondarySq = kStickerSecondaryGap * kStickerSecondaryGap;
  const double boxPad = kStickerGap + 0.25;

  std::vector<Sample> samples;
  std::vector<Tri> hostTris;
  std::vector<Candidate> candidates;

  for (uint32_t s : stickers) {
    const auto& sm = meshes[s];
    if (!sm || sm->triangles.empty() || worldBoxes[s].empty()) continue;
    samples.clear();
    const size_t triCount = sm->triangles.size() / 3;
    const size_t vCount = sm->positions.size() / 3;
    const bool threePerTri = triCount <= 64;
    const size_t stride = triCount > 256 ? (triCount + 255) / 256 : 1;
    double totalArea = 0;
    auto vOf = [&](const ldraw::Mesh& m, uint32_t idx, const Xform& xf) {
      return xf.apply({m.positions[idx * 3], m.positions[idx * 3 + 1], m.positions[idx * 3 + 2]});
    };
    for (size_t t = 0; t < triCount; t += stride) {
      const uint32_t i0 = sm->triangles[t * 3], i1 = sm->triangles[t * 3 + 1], i2 = sm->triangles[t * 3 + 2];
      if (i0 >= vCount || i1 >= vCount || i2 >= vCount) continue;
      const Vec3 a = vOf(*sm, i0, pieces[s].world);
      const Vec3 b = vOf(*sm, i1, pieces[s].world);
      const Vec3 c = vOf(*sm, i2, pieces[s].world);
      const double area = 0.5 * length(cross(b - a, c - a));
      if (!(area > 1e-6)) continue;
      totalArea += area;
      if (threePerTri) {
        const double w = area / 3.0;
        samples.push_back({a * 0.5 + b * 0.25 + c * 0.25, w});
        samples.push_back({a * 0.25 + b * 0.5 + c * 0.25, w});
        samples.push_back({a * 0.25 + b * 0.25 + c * 0.5, w});
      } else {
        samples.push_back({(a + b + c) * (1.0 / 3.0), area});
      }
    }
    if (samples.empty() || !(totalArea > 1e-6)) continue;

    candidates.clear();
    for (uint32_t h = 0; h < n; h++) {
      if (h == s || g.isSegment[h] || isSticker[h] || twin[h] == twin[s]) continue;
      if (!boxesMeetPadded(worldBoxes[s], worldBoxes[h], boxPad)) continue;
      const auto& hm = meshes[h];
      if (!hm || hm->triangles.empty()) continue;
      hostTris.clear();
      const size_t hTriCount = hm->triangles.size() / 3;
      const size_t hVCount = hm->positions.size() / 3;
      for (size_t t = 0; t < hTriCount; t++) {
        const uint32_t i0 = hm->triangles[t * 3], i1 = hm->triangles[t * 3 + 1], i2 = hm->triangles[t * 3 + 2];
        if (i0 >= hVCount || i1 >= hVCount || i2 >= hVCount) continue;
        const Vec3 a = vOf(*hm, i0, pieces[h].world);
        const Vec3 b = vOf(*hm, i1, pieces[h].world);
        const Vec3 c = vOf(*hm, i2, pieces[h].world);
        Box tb;
        tb.grow(a);
        tb.grow(b);
        tb.grow(c);
        if (!boxesMeetPadded(worldBoxes[s], tb, boxPad)) continue;
        const Vec3 cr = cross(b - a, c - a);
        const double nl = length(cr);
        if (!(nl > 1e-9)) continue;
        hostTris.push_back({a, b, c, cr * (1.0 / nl), tb});
      }
      if (hostTris.empty()) continue;

      Candidate cand;
      cand.host = h;
      cand.distSq.assign(samples.size(), 1e30);
      double covered = 0, weightedDist = 0;
      for (size_t k = 0; k < samples.size(); k++) {
        const Vec3& p = samples[k].point;
        double bestSq = 1e30;
        for (const Tri& tr : hostTris) {
          if (p.x < tr.box.min.x - kStickerGap || p.x > tr.box.max.x + kStickerGap ||
              p.y < tr.box.min.y - kStickerGap || p.y > tr.box.max.y + kStickerGap ||
              p.z < tr.box.min.z - kStickerGap || p.z > tr.box.max.z + kStickerGap) continue;
          const double d2 = pointTriSq(p, tr.a, tr.b, tr.c, tr.n);
          if (d2 < bestSq) bestSq = d2;
        }
        cand.distSq[k] = bestSq;
        if (bestSq <= primarySq) {
          covered += samples[k].weight;
          weightedDist += samples[k].weight * std::sqrt(bestSq);
        }
      }
      if (covered >= kStickerMinCoverage * totalArea) {
        cand.coveredArea = covered;
        cand.meanDist = weightedDist / covered;
        candidates.push_back(std::move(cand));
      }
    }
    if (candidates.empty()) continue;

    // Pick the primary host covering the most sticker area (closest surface breaks ties),
    // then add any secondary host covering significant remaining uncovered area (for multi-part
    // stickers) without falsely bonding adjacent non-host bricks that merely touch a seam.
    std::vector<uint8_t> claimed(samples.size(), 0);
    std::vector<uint8_t> used(candidates.size(), 0);
    const MateZone zone = stickerZone(worldBoxes[s]);
    auto addBond = [&](uint32_t host) {
      Connection c;
      c.a = std::min(s, host);
      c.b = std::max(s, host);
      c.joint.kind = JointKind::Fixed;
      c.joint.point = (worldBoxes[s].min + worldBoxes[s].max) * 0.5;
      c.joint.axis = {0, -1, 0};
      c.mates = 1;
      c.grip = 1.0;
      c.firstZone = static_cast<uint32_t>(g.zones.size());
      c.zoneCount = 1;
      g.zones.push_back(zone);
      Release rel;
      rel.kind = ReleaseKind::Any;
      g.releases.push_back(rel);
      g.connections.push_back(c);
    };

    for (int pass = 0; pass < 3; pass++) {
      const double threshSq = pass == 0 ? primarySq : secondarySq;
      size_t bestIdx = candidates.size();
      double bestCov = 0, bestMean = 1e30;
      for (size_t ci = 0; ci < candidates.size(); ci++) {
        if (used[ci]) continue;
        double cov = 0, wdist = 0;
        for (size_t k = 0; k < samples.size(); k++) {
          if (claimed[k]) continue;
          const double d2 = candidates[ci].distSq[k];
          if (d2 <= threshSq) {
            cov += samples[k].weight;
            wdist += samples[k].weight * std::sqrt(d2);
          }
        }
        if (cov < kStickerMinCoverage * totalArea) continue;
        const double mean = wdist / cov;
        if (bestIdx == candidates.size() || cov > bestCov + 1e-6 * totalArea ||
            (std::abs(cov - bestCov) <= 1e-6 * totalArea && mean < bestMean)) {
          bestIdx = ci;
          bestCov = cov;
          bestMean = mean;
        }
      }
      if (bestIdx == candidates.size()) break;
      used[bestIdx] = 1;
      addBond(candidates[bestIdx].host);
      for (size_t k = 0; k < samples.size(); k++)
        if (candidates[bestIdx].distSq[k] <= threshSq) claimed[k] = 1;
    }
  }
}

/// Where the teeth of a mesh interleave: the lens the two tip circles share, the length of
/// the shared tooth width.
MateZone meshZone(const kin::GearMesh& m) {
  const double tip = collide::kToothReach;
  auto offLine = [](Vec3 p, Vec3 origin, Vec3 axis) {
    const Vec3 v = p - origin;
    return length(v - axis * dot(v, axis));
  };
  const double ra = offLine(m.point, m.pointA, m.axisA);
  double half = 0;
  if (m.kind == kin::MeshKind::Rack) {
    half = std::sqrt(4 * ra * tip);  // a circle of ra + tip over a line ra - tip from its centre
    // A capsule along the rack, wide enough to take in the teeth across the gear's width.
    return {m.point - m.tangent * half, m.point + m.tangent * half, std::hypot(tip, m.width / 2) + collide::kZonePad};
  }
  const double rb = m.kind == kin::MeshKind::Worm ? ra : offLine(m.point, m.pointB, m.axisB);
  const double A = ra + tip, B = rb + tip, d = ra + rb;
  const double x = (d * d + A * A - B * B) / (2 * d);
  half = std::sqrt(std::max(0.0, A * A - x * x));
  const Vec3 along = m.axisA * (m.width / 2);
  return {m.point - along, m.point + along, half + collide::kZonePad};
}

}  // namespace

MateZone mateZone(const Connector& x, const Connector& y) {
  auto elastic = [](const Connector& c) {
    return (!c.profile.empty() && c.profile[0].shape == 'T') || c.group.rfind("studio-wheel-", 0) == 0;
  };
  if (elastic(x) || elastic(y)) return {x.start, x.start, collide::kElasticZone};
  if (x.kind == SnapKind::Generic || y.kind == SnapKind::Generic)
    return {x.start, y.start, std::max({x.radius, y.radius, collide::kGenericZone}) + collide::kZonePad};
  // Along the shorter connector (the clip, not the whole bar), slightly wider than both.
  const Connector& shorter = x.length <= y.length ? x : y;
  return {shorter.start, shorter.start + shorter.axis * shorter.length, std::max(x.radius, y.radius) + collide::kZonePad};
}

Graph buildGraph(const Model& model, ConnectorDb& db, const kin::GearDb* gears, ldraw::PartCache* parts) {
  const std::vector<Piece>& pieces = model.pieces();
  const uint32_t n = static_cast<uint32_t>(pieces.size());
  Graph g;
  g.hasConnectors.assign(n, 0);
  g.isSegment.assign(n, 0);
  {
    std::unordered_map<std::string, bool> known;
    for (uint32_t i = 0; i < n; i++) {
      auto it = known.find(pieces[i].part);
      if (it == known.end()) it = known.emplace(pieces[i].part, segmentPart(pieces[i].part, model.library())).first;
      g.isSegment[i] = it->second;
      g.segments += it->second;
    }
  }

  // Every connector of every piece, in model space.
  std::vector<Placed> placed;
  std::unordered_map<std::string, std::shared_ptr<const std::vector<Connector>>> byPart;
  for (uint32_t i = 0; i < n; i++) {
    auto it = byPart.find(pieces[i].part);
    if (it == byPart.end()) it = byPart.emplace(pieces[i].part, db.get(pieces[i].part, &model.library())).first;
    if (it->second->empty()) {
      g.withoutConnectors++;
      continue;
    }
    g.hasConnectors[i] = 1;
    for (const Connector& c : *it->second) placed.push_back({transformed(c, pieces[i].world), i});
  }

  // Spatial hash: (cell, connector) entries, sorted by cell.
  std::vector<std::pair<uint64_t, uint32_t>> entries;
  entries.reserve(placed.size() * 3);
  std::vector<uint64_t> cells;
  for (uint32_t ci = 0; ci < placed.size(); ci++) {
    const Connector& c = placed[ci].connector;
    cells.clear();
    const int steps = std::max(1, static_cast<int>(std::ceil(c.length / kSampleStep)));
    for (int s = 0; s <= steps; s++) {
      const Vec3 p = c.start + c.axis * (c.length * s / steps);
      for (int corner = 0; corner < 8; corner++) {
        const Vec3 q{p.x + (corner & 1 ? kReach : -kReach), p.y + (corner & 2 ? kReach : -kReach), p.z + (corner & 4 ? kReach : -kReach)};
        cells.push_back(cellKey(static_cast<int64_t>(std::floor(q.x / kHashCell)), static_cast<int64_t>(std::floor(q.y / kHashCell)), static_cast<int64_t>(std::floor(q.z / kHashCell))));
      }
    }
    std::sort(cells.begin(), cells.end());
    cells.erase(std::unique(cells.begin(), cells.end()), cells.end());
    for (uint64_t cell : cells) entries.emplace_back(cell, ci);
  }
  std::sort(entries.begin(), entries.end());

  // Candidate connector pairs: those sharing a cell, on different pieces that are not twins.
  const std::vector<uint32_t> twin = twins(model);
  std::vector<uint64_t> candidates;
  for (size_t lo = 0; lo < entries.size();) {
    size_t hi = lo;
    while (hi < entries.size() && entries[hi].first == entries[lo].first) hi++;
    for (size_t i = lo; i < hi; i++)
      for (size_t j = i + 1; j < hi; j++) {
        const uint32_t a = entries[i].second, b = entries[j].second;
        const uint32_t pa = placed[a].piece, pb = placed[b].piece;
        if (pa == pb || twin[pa] == twin[pb]) continue;
        candidates.push_back((static_cast<uint64_t>(a) << 32) | b);  // a < b: entries are sorted
      }
    lo = hi;
  }
  std::sort(candidates.begin(), candidates.end());
  candidates.erase(std::unique(candidates.begin(), candidates.end()), candidates.end());

  // Mates, gathered per piece pair.
  struct Pair {
    std::vector<Freedom> freedoms;
    std::vector<MateZone> zones;
    std::vector<Release> releases;  ///< in step with `zones`
    double grip = 0;
    bool cv = false;       ///< one of its mates is a constant-velocity joint
    Vec3 cvPoint, shaftLo, shaftHi;  ///< its centre, and the shafts of the lower and higher piece
  };
  std::unordered_map<uint64_t, Pair> pairs;
  for (uint64_t key : candidates) {
    const Placed& a = placed[key >> 32];
    const Placed& b = placed[key & 0xFFFFFFFFu];
    const std::optional<Mate> m = mate(a.connector, b.connector);
    if (!m) continue;
    const uint32_t lo = std::min(a.piece, b.piece), hi = std::max(a.piece, b.piece);
    Pair& pair = pairs[(static_cast<uint64_t>(lo) << 32) | hi];
    pair.freedoms.push_back(m->freedom);
    // Seats are kept as moves of the higher-numbered piece.
    if ((m->freedom.seatsMoveFirst ? a.piece : b.piece) != hi)
      for (double& seat : pair.freedoms.back().seats) seat = -seat;
    pair.zones.push_back(mateZone(a.connector, b.connector));
    pair.grip += m->grip;
    Release release = m->release;
    if ((release.maleIsFirst ? a.piece : b.piece) != hi) release.axis = -release.axis;  // kept as how `hi` leaves `lo`
    pair.releases.push_back(release);
    if (m->freedom.passesTurning) {
      pair.cv = true;
      pair.cvPoint = m->freedom.point;
      pair.shaftLo = a.piece == lo ? m->freedom.shaftFirst : m->freedom.shaftSecond;
      pair.shaftHi = a.piece == lo ? m->freedom.shaftSecond : m->freedom.shaftFirst;
    }
  }

  g.connections.reserve(pairs.size());
  for (auto& [key, pair] : pairs) {
    Connection c;
    c.a = static_cast<uint32_t>(key >> 32);
    c.b = static_cast<uint32_t>(key & 0xFFFFFFFFu);
    if (pair.cv) {
      // The joint is the measured one. Other sources describe the same ball at the same place
      // in their own terms (one as a plain ball, one as a hinge); those say nothing more.
      std::vector<Freedom> kept;
      for (const Freedom& f : pair.freedoms)
        if (f.passesTurning || length(f.point - pair.cvPoint) > kBallSeat * kCvReach) kept.push_back(f);
      pair.freedoms = std::move(kept);
      kin::GearMesh shaft;
      shaft.kind = kin::MeshKind::Cv;
      shaft.a = c.a;
      shaft.b = c.b;
      shaft.axisA = shaft.tangent = pair.shaftLo;
      shaft.axisB = pair.shaftHi;
      shaft.pointA = shaft.pointB = shaft.point = pair.cvPoint;
      g.shafts.push_back(shaft);
    }
    c.joint = combine(pair.freedoms);
    c.friction = std::any_of(pair.freedoms.begin(), pair.freedoms.end(), [](const Freedom& f) { return f.friction; });
    if (pair.freedoms.size() == 1 && (c.joint.kind == JointKind::Prismatic || c.joint.kind == JointKind::Cylindrical)) {
      const double way = dot(pair.freedoms[0].axis, c.joint.axis) < 0 ? -1 : 1;
      for (double seat : pair.freedoms[0].seats) c.seats.push_back(seat * way);
    }
    c.mates = static_cast<uint16_t>(std::min<size_t>(pair.freedoms.size(), 65535));
    c.grip = pair.grip;
    c.firstZone = static_cast<uint32_t>(g.zones.size());
    c.zoneCount = static_cast<uint32_t>(pair.zones.size());
    g.zones.insert(g.zones.end(), pair.zones.begin(), pair.zones.end());
    g.releases.insert(g.releases.end(), pair.releases.begin(), pair.releases.end());
    g.connections.push_back(c);
  }
  // Flexible elements. A bent hose or cable is stored as a run of short segment pieces, one
  // after another in the file. The run is one element: its segments are chained, and each end
  // is attached to the part it meets there (the piece next to it in the file if that is close,
  // otherwise whichever part has a connector at the end).
  auto flex = [&](uint32_t a, uint32_t b) {
    Connection c;
    c.a = std::min(a, b);
    c.b = std::max(a, b);
    c.joint.kind = JointKind::Flexible;
    c.joint.point = pieces[b].world.t;
    c.joint.axis = {0, -1, 0};
    g.connections.push_back(c);
  };
  auto near = [&](uint32_t a, uint32_t b, double reach) { return length(pieces[a].world.t - pieces[b].world.t) <= reach; };
  auto attachEnd = [&](uint32_t end, uint32_t neighbour, bool haveNeighbour) {
    if (haveNeighbour && !g.isSegment[neighbour] && pieces[neighbour].path == pieces[end].path && near(end, neighbour, kSegmentGap)) {
      flex(end, neighbour);
      return;
    }
    double best = kSegmentReach;
    uint32_t who = n;
    for (const Placed& p : placed) {
      if (g.isSegment[p.piece]) continue;
      const double d = std::min(length(p.connector.start - pieces[end].world.t), length(p.connector.start + p.connector.axis * p.connector.length - pieces[end].world.t));
      if (d < best) {
        best = d;
        who = p.piece;
      }
    }
    if (who != n) flex(end, who);
  };
  for (uint32_t i = 0; i < n;) {
    if (!g.isSegment[i]) {
      i++;
      continue;
    }
    uint32_t last = i;
    while (last + 1 < n && g.isSegment[last + 1] && pieces[last + 1].path == pieces[i].path && near(last, last + 1, kSegmentGap)) {
      flex(last, last + 1);
      last++;
    }
    if (last > i) g.flexibleRuns++;
    attachEnd(i, i - 1, i > 0);
    attachEnd(last, last + 1, last + 1 < n);
    i = last + 1;
  }

  bondStickers(model, twin, parts, g);
  regroup(g);
  if (gears) {
    g.meshes = kin::findMeshes(model, *gears);
    g.meshZones.reserve(g.meshes.size());
    for (const kin::GearMesh& m : g.meshes) g.meshZones.push_back(meshZone(m));
    // Screws: a housing with its input and its piston joined to it.
    for (uint32_t h = 0; h < n; h++) {
      const kin::GearDb::Screw* screw = gears->screw(pieces[h].part);
      if (!screw) continue;
      const Connection *input = nullptr, *piston = nullptr;
      for (const Connection& c : g.connections) {
        if (c.a != h && c.b != h) continue;
        const std::string other = kin::barePart(pieces[c.a == h ? c.b : c.a].part);
        if (other == screw->input) input = &c;
        else if (other == screw->piston) piston = &c;
      }
      if (!input || !piston) continue;
      kin::GearMesh m;
      m.kind = kin::MeshKind::Screw;
      m.a = input->a == h ? input->b : input->a;
      m.b = piston->a == h ? piston->b : piston->a;
      m.housing = h;
      m.travel = screw->lead;
      // The line is the piston's; it points the way the piston goes out.
      const Vec3 out = pieces[m.b].world.t - pieces[m.a].world.t;
      m.axisA = m.axisB = m.tangent = dot(piston->joint.axis, out) < 0 ? -piston->joint.axis : piston->joint.axis;
      m.pointA = m.pointB = m.point = piston->joint.point;
      g.screws.push_back(m);
    }
  }
  return g;
}

const char* name(Found found) {
  switch (found) {
    case Found::Connectors: return "connectors";
    case Found::Relaxed: return "relaxed";
    case Found::Documented: return "documented";
  }
  return "?";
}

void regroup(Graph& g) {
  const uint32_t n = static_cast<uint32_t>(g.isSegment.size());
  // A real joint sorts before a flexible attachment of the same pair, so it is the one kept.
  std::sort(g.connections.begin(), g.connections.end(), [](const Connection& x, const Connection& y) {
    if (x.a != y.a) return x.a < y.a;
    if (x.b != y.b) return x.b < y.b;
    return (x.joint.kind == JointKind::Flexible) < (y.joint.kind == JointKind::Flexible);
  });
  // An element's end can reach the same part by both routes, or reach a part it is already
  // pinned to (a shock absorber's rod is such a "~" part); keep one connection per pair.
  g.connections.erase(std::unique(g.connections.begin(), g.connections.end(), [](const Connection& x, const Connection& y) { return x.a == y.a && x.b == y.b; }), g.connections.end());
  UnionFind groups(n), bodies(n);
  std::vector<uint8_t> attached(n, 0);
  for (const Connection& c : g.connections) {
    groups.join(c.a, c.b);
    if (c.joint.kind == JointKind::Fixed) bodies.join(c.a, c.b);
    attached[c.a] = attached[c.b] = 1;
  }
  g.groups = groups.label(g.group);
  g.bodies = bodies.label(g.body);
  std::vector<uint32_t> sizes(g.groups, 0);
  for (uint32_t id : g.group) sizes[id]++;
  g.largestGroup = 0;
  for (uint32_t s : sizes) g.largestGroup = std::max(g.largestGroup, s);
  std::vector<uint32_t> partSizes(g.groups, 0);
  for (uint32_t i = 0; i < n; i++)
    if (!g.isSegment[i]) partSizes[g.group[i]]++;
  g.largestGroupParts = 0;
  for (uint32_t s : partSizes) g.largestGroupParts = std::max(g.largestGroupParts, s);
  g.attached = static_cast<uint32_t>(std::count(attached.begin(), attached.end(), 1));
}

std::vector<NearMiss> nearMisses(const Model& model, ConnectorDb& db, uint32_t piece, double within, size_t limit) {
  std::vector<NearMiss> out;
  const std::vector<Piece>& pieces = model.pieces();
  if (piece >= pieces.size()) return out;
  std::vector<Connector> mine;
  for (const Connector& c : *db.get(pieces[piece].part, &model.library())) mine.push_back(transformed(c, pieces[piece].world));
  // A linear scan: this is a diagnostic for single pieces, not part of building the graph.
  for (uint32_t i = 0; i < pieces.size(); i++) {
    if (i == piece) continue;
    const auto theirs = db.get(pieces[i].part, &model.library());
    for (const Connector& raw : *theirs) {
      const Connector c = transformed(raw, pieces[i].world);
      for (const Connector& m : mine) {
        // Closest approach of the two connector segments' ends, cheaply: start to start, start to end.
        const double d = std::min({length(c.start - m.start), length(c.start + c.axis * c.length - m.start), length(c.start - (m.start + m.axis * m.length))});
        if (d > within) continue;
        const std::string why = whyNot(m, c);
        if (why.empty() || why == "same gender") continue;
        out.push_back({i, d, why});
      }
    }
  }
  std::sort(out.begin(), out.end(), [](const NearMiss& a, const NearMiss& b) { return a.distance < b.distance; });
  if (out.size() > limit) out.resize(limit);
  return out;
}

}  // namespace bm::connect
