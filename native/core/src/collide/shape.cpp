#include "bm/collide/shape.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <mutex>
#include <numeric>
#include <unordered_map>

namespace bm::collide {
namespace {

constexpr uint32_t kLeafSize = 4;

struct Builder {
  const std::vector<Vec3f>& points;
  std::vector<uint32_t>& tris;   // 3 per triangle; reordered in place
  std::vector<Node>& nodes;
  std::vector<Vec3f> centroids;  // per triangle, moves with it
  std::vector<uint32_t> order;   // original triangle index, moves with it

  void bounds(uint32_t first, uint32_t count, Node& n) const {
    for (int k = 0; k < 3; k++) {
      n.min[k] = n.imin[k] = 1e30f;
      n.max[k] = n.imax[k] = -1e30f;
    }
    auto grow = [](float* lo, float* hi, const Vec3f& p) {
      const float v[3] = {p.x, p.y, p.z};
      for (int k = 0; k < 3; k++) {
        lo[k] = std::min(lo[k], v[k]);
        hi[k] = std::max(hi[k], v[k]);
      }
    };
    for (uint32_t t = first; t < first + count; t++)
      for (uint32_t c = 0; c < 3; c++) grow(n.min, n.max, points[tris[t * 3 + c]]);
  }

  void swapTriangles(uint32_t i, uint32_t j) {
    for (uint32_t c = 0; c < 3; c++) std::swap(tris[i * 3 + c], tris[j * 3 + c]);
    std::swap(centroids[i], centroids[j]);
    std::swap(order[i], order[j]);
  }

  void build(uint32_t node, uint32_t first, uint32_t count) {
    bounds(first, count, nodes[node]);
    if (count <= kLeafSize) {
      nodes[node].left = first;
      nodes[node].count = count;
      return;
    }
    // Split at the median centroid along the longest side.
    int axis = 0;
    float best = -1;
    for (int k = 0; k < 3; k++)
      if (nodes[node].max[k] - nodes[node].min[k] > best) {
        best = nodes[node].max[k] - nodes[node].min[k];
        axis = k;
      }
    auto key = [&](uint32_t t) { return axis == 0 ? centroids[t].x : axis == 1 ? centroids[t].y : centroids[t].z; };
    std::vector<float> keys(count);
    for (uint32_t t = 0; t < count; t++) keys[t] = key(first + t);
    std::nth_element(keys.begin(), keys.begin() + count / 2, keys.end());
    const float pivot = keys[count / 2];
    // Partition in place: triangles below the pivot first; ties fill up to the middle.
    uint32_t mid = first;
    for (uint32_t t = first; t < first + count; t++)
      if (key(t) < pivot) swapTriangles(t, mid++);
    for (uint32_t t = mid; t < first + count && mid < first + count / 2; t++)
      if (key(t) == pivot) swapTriangles(t, mid++);
    if (mid == first || mid == first + count) mid = first + count / 2;  // all on one side: split evenly
    const uint32_t left = static_cast<uint32_t>(nodes.size());
    nodes.emplace_back();
    nodes.emplace_back();
    nodes[node].left = left;
    nodes[node].count = 0;
    build(left, first, mid - first);
    build(left + 1, mid, first + count - mid);
  }
};

uint64_t edgeKey(uint32_t a, uint32_t b) { return (static_cast<uint64_t>(std::min(a, b)) << 32) | std::max(a, b); }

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

/// Whether the open segment (from, to) pierces any outer triangle of `shape` other than `skip`.
/// Catches thin walls (e.g. 0.25 LDU stickers, narrow fins) and runaway trims where an inset
/// point exits the solid through another face of the same part.
bool piercesOuter(const Shape& shape, Vec3 from, Vec3 to, uint32_t skip) {
  const Vec3 d = to - from;
  if (!(length(d) > 1e-9)) return false;
  const double od[3] = {from.x, from.y, from.z}, dd[3] = {d.x, d.y, d.z};
  uint32_t stack[128];
  size_t sp = 0;
  stack[sp++] = 0;
  while (sp > 0) {
    const Node& n = shape.nodes[stack[--sp]];
    double enter = 0.01, leave = 0.99;
    for (int i = 0; i < 3 && enter <= leave; i++) {
      if (std::abs(dd[i]) < 1e-12) {
        if (od[i] < n.min[i] - 1e-4 || od[i] > n.max[i] + 1e-4) enter = 2;
        continue;
      }
      double t0 = (n.min[i] - 1e-4 - od[i]) / dd[i], t1 = (n.max[i] + 1e-4 - od[i]) / dd[i];
      if (t0 > t1) std::swap(t0, t1);
      enter = std::max(enter, t0);
      leave = std::min(leave, t1);
    }
    if (enter > leave) continue;
    if (!n.count) {
      if (sp + 2 <= 128) {
        stack[sp++] = n.left;
        stack[sp++] = n.left + 1;
      }
      continue;
    }
    for (uint32_t t = n.left; t < n.left + n.count; t++) {
      if (t == skip) continue;
      const Vec3f &p0 = shape.outer[shape.triangles[t * 3]], &p1 = shape.outer[shape.triangles[t * 3 + 1]], &p2 = shape.outer[shape.triangles[t * 3 + 2]];
      const Vec3 v0{p0.x, p0.y, p0.z}, e1 = Vec3{p1.x, p1.y, p1.z} - v0, e2 = Vec3{p2.x, p2.y, p2.z} - v0;
      const Vec3 h = cross(d, e2);
      const double det = dot(e1, h);
      if (std::abs(det) < 1e-9 * length(e1) * length(e2) * length(d)) continue;
      const Vec3 s = from - v0;
      const double u = dot(s, h) / det;
      if (u < -1e-4 || u > 1 + 1e-4) continue;
      const Vec3 q = cross(s, e1);
      const double v = dot(d, q) / det;
      if (v < -1e-4 || u + v > 1 + 1e-4) continue;
      const double along = dot(e2, q) / det;
      if (along > 0.01 && along < 0.99) return true;
    }
  }
  return false;
}

/// Outer triangles whose surface passes within `tol` of `p` (includes shared-vertex triangles and
/// T-junction triangles whose edge or interior touches `p`).
void touchingOuter(const Shape& shape, const std::vector<Vec3>& normals, Vec3 p, double tol, std::vector<uint32_t>& out) {
  out.clear();
  const double tolSq = tol * tol;
  const float lo[3] = {static_cast<float>(p.x - tol), static_cast<float>(p.y - tol), static_cast<float>(p.z - tol)};
  const float hi[3] = {static_cast<float>(p.x + tol), static_cast<float>(p.y + tol), static_cast<float>(p.z + tol)};
  uint32_t stack[128];
  size_t sp = 0;
  stack[sp++] = 0;
  while (sp > 0) {
    const Node& n = shape.nodes[stack[--sp]];
    if (n.max[0] < lo[0] || n.min[0] > hi[0] || n.max[1] < lo[1] || n.min[1] > hi[1] || n.max[2] < lo[2] || n.min[2] > hi[2]) continue;
    if (!n.count) {
      if (sp + 2 <= 128) {
        stack[sp++] = n.left;
        stack[sp++] = n.left + 1;
      }
      continue;
    }
    for (uint32_t t = n.left; t < n.left + n.count; t++) {
      const Vec3f &a = shape.outer[shape.triangles[t * 3]], &b = shape.outer[shape.triangles[t * 3 + 1]], &c = shape.outer[shape.triangles[t * 3 + 2]];
      if (pointTriSq(p, {a.x, a.y, a.z}, {b.x, b.y, b.z}, {c.x, c.y, c.z}, normals[t]) <= tolSq) out.push_back(t);
    }
  }
}

void fillInnerBounds(Shape& shape, uint32_t nodeIdx) {
  Node& n = shape.nodes[nodeIdx];
  for (int k = 0; k < 3; k++) {
    n.imin[k] = 1e30f;
    n.imax[k] = -1e30f;
  }
  if (n.count) {
    for (uint32_t t = n.left; t < n.left + n.count; t++) {
      const Vec3f &a = shape.inner[t * 3], &b = shape.inner[t * 3 + 1];
      if (a.x == b.x && a.y == b.y && a.z == b.z) continue;
      for (uint32_t c = 0; c < 3; c++) {
        const Vec3f& p = shape.inner[t * 3 + c];
        const float v[3] = {p.x, p.y, p.z};
        for (int k = 0; k < 3; k++) {
          n.imin[k] = std::min(n.imin[k], v[k]);
          n.imax[k] = std::max(n.imax[k], v[k]);
        }
      }
    }
    return;
  }
  const uint32_t left = n.left;
  fillInnerBounds(shape, left);
  fillInnerBounds(shape, left + 1);
  const Node &l = shape.nodes[left], &r = shape.nodes[left + 1];
  for (int k = 0; k < 3; k++) {
    n.imin[k] = std::min(l.imin[k], r.imin[k]);
    n.imax[k] = std::max(l.imax[k], r.imax[k]);
  }
}

void buildInnerMetrics(Shape& shape) {
  std::array<std::array<int, 3>, 14> directions{};
  size_t count = 0;
  for (int x = -1; x <= 1; ++x)
    for (int y = -1; y <= 1; ++y)
      for (int z = -1; z <= 1; ++z) {
        const int axes = std::abs(x) + std::abs(y) + std::abs(z);
        if (axes == 1 || axes == 3) directions[count++] = {x, y, z};
      }
  std::array<double, 14> best;
  best.fill(-1e300);
  std::array<Vec3, 14> extrema{};
  for (size_t t = 0; t + 2 < shape.inner.size(); t += 3) {
    const auto& a = shape.inner[t];
    const auto& b = shape.inner[t + 1];
    const bool usable = a.x != b.x || a.y != b.y || a.z != b.z;
    for (size_t corner = 0; corner < 3; ++corner) {
      const auto& v = shape.inner[t + corner];
      shape.innerBounds.grow({v.x, v.y, v.z});
      if (!usable) continue;
      for (size_t d = 0; d < count; ++d) {
        const auto& dir = directions[d];
        const double reach = dir[0] * v.x + dir[1] * v.y + dir[2] * v.z;
        if (reach > best[d]) {
          best[d] = reach;
          extrema[d] = {v.x, v.y, v.z};
        }
      }
    }
  }
  for (size_t d = 0; d < count; ++d) {
    if (best[d] == -1e300) continue;
    const Vec3 point = extrema[d];
    if (std::none_of(shape.innerProbes.begin(), shape.innerProbes.end(), [&](Vec3 have) {
          return length(have - point) < 1e-6;
        })) shape.innerProbes.push_back(point);
  }
}

}  // namespace

Shape buildShape(const ldraw::Mesh& mesh) {
  Shape shape;
  const size_t vertexCount = mesh.positions.size() / 3;
  auto point = [&](uint32_t i) { return Vec3{mesh.positions[i * 3], mesh.positions[i * 3 + 1], mesh.positions[i * 3 + 2]}; };

  // Keep the triangles that have an area.
  for (size_t t = 0; t + 2 < mesh.triangles.size(); t += 3) {
    const uint32_t i = mesh.triangles[t], j = mesh.triangles[t + 1], k = mesh.triangles[t + 2];
    if (i >= vertexCount || j >= vertexCount || k >= vertexCount) continue;
    const Vec3 n = cross(point(j) - point(i), point(k) - point(i));
    if (!(length(n) > 1e-9)) continue;
    shape.triangles.insert(shape.triangles.end(), {i, j, k});
  }
  if (shape.triangles.empty()) return shape;
  const uint32_t count = static_cast<uint32_t>(shape.triangles.size() / 3);

  shape.outer.resize(vertexCount);
  for (uint32_t v = 0; v < vertexCount; v++) {
    const Vec3 p = point(v);
    shape.outer[v] = {static_cast<float>(p.x), static_cast<float>(p.y), static_cast<float>(p.z)};
  }

  // Build the outer BVH first so inner-surface construction can query touching T-junction faces
  // and reject inner triangles that pierce out through a thin wall of the same part.
  Builder b{shape.outer, shape.triangles, shape.nodes, {}, {}};
  b.centroids.resize(count);
  b.order.resize(count);
  std::iota(b.order.begin(), b.order.end(), 0u);
  for (uint32_t t = 0; t < count; t++) {
    const Vec3f& p = shape.outer[shape.triangles[t * 3]];
    const Vec3f& q = shape.outer[shape.triangles[t * 3 + 1]];
    const Vec3f& r = shape.outer[shape.triangles[t * 3 + 2]];
    b.centroids[t] = {(p.x + q.x + r.x) / 3, (p.y + q.y + r.y) / 3, (p.z + q.z + r.z) / 3};
    for (const Vec3f* c : {&p, &q, &r}) shape.bounds.grow({c->x, c->y, c->z});
  }
  shape.nodes.reserve(count * 2);
  shape.nodes.emplace_back();
  b.build(0, 0, count);

  // Unit normals in final BVH triangle order.
  std::vector<Vec3> normals(count);
  for (uint32_t t = 0; t < count; t++) {
    const Vec3 p0 = point(shape.triangles[t * 3]);
    const Vec3 n = cross(point(shape.triangles[t * 3 + 1]) - p0, point(shape.triangles[t * 3 + 2]) - p0);
    normals[t] = n * (1 / length(n));
  }

  // Which triangles share each edge.
  std::unordered_map<uint64_t, std::vector<uint32_t>> edges;
  edges.reserve(count * 3);
  for (uint32_t t = 0; t < count; t++)
    for (uint32_t e = 0; e < 3; e++) edges[edgeKey(shape.triangles[t * 3 + e], shape.triangles[t * 3 + (e + 1) % 3])].push_back(t);

  // How far each edge of each triangle must be trimmed back. Where the surface turns outward
  // across an edge by an angle a (between the two normals), a point a skin below this face
  // is a skin below the neighbouring face too only if it is skin * tan(a / 2) back from the
  // edge: nothing for a flat or inward-turning edge, one skin for a right angle, more for a
  // sharper one. An edge where the surface ends is trimmed by one skin.
  const double kNoInside = 1e6;
  std::vector<float> trim(static_cast<size_t>(count) * 3, 0);
  for (uint32_t t = 0; t < count; t++) {
    const Vec3& n = normals[t];
    for (uint32_t e = 0; e < 3; e++) {
      const uint32_t i = shape.triangles[t * 3 + e], j = shape.triangles[t * 3 + (e + 1) % 3];
      const std::vector<uint32_t>& share = edges[edgeKey(i, j)];
      double amount = share.size() < 2 ? kSkin : 0;
      for (uint32_t other : share) {
        if (other == t) continue;
        const double c = dot(n, normals[other]);
        if (c > 0.99999) continue;  // flat
        // Outward (convex) if the neighbour's far corner lies behind this triangle's plane.
        Vec3 far = point(i);
        for (uint32_t k = 0; k < 3; k++) {
          const uint32_t w = shape.triangles[other * 3 + k];
          if (w != i && w != j) far = point(w);
        }
        if (dot(far - point(i), n) > 1e-6) continue;  // turns inward: the neighbour is no closer
        // Back to back (a sheet with two sides): no distance is enough, the face has no inside.
        amount = std::max(amount, c <= -0.9999 ? kNoInside : kSkin * std::sqrt((1 - c) / (1 + c)));
      }
      trim[t * 3 + e] = static_cast<float>(amount);
    }
  }

  // The triangles around each vertex (by shared index, in original mesh order so cyclic projection
  // is unaffected by BVH partitioning), and all outer triangles touching each vertex (including
  // T-junctions where a curved facet meets a flat wall mid-edge).
  auto byOrigOrder = [&](uint32_t x, uint32_t y) { return b.order[x] < b.order[y]; };
  std::vector<std::vector<uint32_t>> around(vertexCount);
  for (uint32_t t = 0; t < count; t++)
    for (uint32_t c = 0; c < 3; c++) around[shape.triangles[t * 3 + c]].push_back(t);

  std::vector<std::vector<uint32_t>> touchingAt(vertexCount);
  for (uint32_t v = 0; v < vertexCount; v++) {
    if (around[v].empty()) continue;
    std::sort(around[v].begin(), around[v].end(), byOrigOrder);
    touchingOuter(shape, normals, point(v), 1e-3, touchingAt[v]);
    std::sort(touchingAt[v].begin(), touchingAt[v].end(), byOrigOrder);
  }

  // The inner surface. A flat face is usually several triangles; it is trimmed as one face:
  // each corner moves, within the face, until it is far enough from every trimmed edge of the
  // face AND every convex bounding plane touching that corner (including non-shared-edge curved
  // facets and T-junction walls). Triangles of one flat face therefore stay joined, while curved
  // parts never leak closer than kSkin to an adjacent outer wall.
  shape.inner.resize(static_cast<size_t>(count) * 3);
  struct Limit {
    Vec3 dir;       // into the face, across a trimmed edge or convex wall
    double amount;  // how far the corner must be from that boundary
  };
  std::vector<Limit> limits;  // for one corner
  auto addLimit = [&](Vec3 dir, double amount) {
    if (!(length(dir) > 0.5)) return;
    for (Limit& have : limits) {
      if (dot(have.dir, dir) > 0.9995) {
        have.amount = std::max(have.amount, amount);
        return;
      }
    }
    if (limits.size() < 32) limits.push_back({dir, amount});
  };
  const double boxLo[3] = {shape.bounds.min.x + kSkin - 1e-2, shape.bounds.min.y + kSkin - 1e-2, shape.bounds.min.z + kSkin - 1e-2};
  const double boxHi[3] = {shape.bounds.max.x - kSkin + 1e-2, shape.bounds.max.y - kSkin + 1e-2, shape.bounds.max.z - kSkin + 1e-2};
  const bool thickEnough = boxLo[0] <= boxHi[0] && boxLo[1] <= boxHi[1] && boxLo[2] <= boxHi[2];

  for (uint32_t t = 0; t < count; t++) {
    const Vec3& n = normals[t];
    const Vec3 outCorner[3] = {point(shape.triangles[t * 3]), point(shape.triangles[t * 3 + 1]), point(shape.triangles[t * 3 + 2])};
    Vec3 corner[3];
    bool ok = thickEnough;
    for (uint32_t c = 0; c < 3 && ok; c++) {
      const uint32_t v = shape.triangles[t * 3 + c];
      const Vec3& pv = outCorner[c];
      limits.clear();
      for (uint32_t o : around[v]) {
        if (dot(normals[o], n) < 0.9995) continue;  // not part of this flat face
        for (uint32_t e = 0; e < 3; e++) {
          if (trim[o * 3 + e] <= 0) continue;
          const uint32_t i = shape.triangles[o * 3 + e], j = shape.triangles[o * 3 + (e + 1) % 3];
          if (i != v && j != v) continue;
          addLimit(normalized(cross(n, point(j) - point(i))), trim[o * 3 + e]);
        }
      }
      // Convex bounding planes touching `pv` (curved-to-flat corners and T-junctions).
      for (uint32_t o : touchingAt[v]) {
        if (o == t) continue;
        const Vec3& no = normals[o];
        const double d = dot(n, no);
        if (d > 0.9995) continue;  // coplanar with t
        // Convex at pv if all corners of t lie behind or on o's plane.
        bool behind = true;
        for (uint32_t k = 0; k < 3 && behind; k++) behind = dot(outCorner[k] - pv, no) <= 1e-4;
        if (!behind) continue;
        if (d <= -0.9999) {
          ok = false;  // back-to-back zero-thickness sheet
          break;
        }
        const Vec3 proj = n * d - no;  // projection of -no onto t's plane
        const double plen = length(proj);
        if (plen > 1e-6) addLimit(proj * (1.0 / plen), kSkin * std::sqrt((1.0 - d) / (1.0 + d)));
      }
      if (!ok) break;
      // The smallest move that satisfies every limit (cyclic projection).
      Vec3 move;
      for (int pass = 0; pass < 64; pass++)
        for (const Limit& l : limits) {
          const double lack = l.amount - dot(move, l.dir);
          if (lack > 0) move = move + l.dir * lack;
        }
      for (const Limit& l : limits) ok = ok && dot(move, l.dir) >= l.amount - 1e-3;  // no such move: the face is too thin here
      ok = ok && length(move) < kNoInside / 2;
      corner[c] = pv + move - n * kSkin;
      // Every valid point at depth >= kSkin inside a solid stays inside its eroded AABB.
      ok = ok && corner[c].x >= boxLo[0] && corner[c].x <= boxHi[0] &&
           corner[c].y >= boxLo[1] && corner[c].y <= boxHi[1] &&
           corner[c].z >= boxLo[2] && corner[c].z <= boxHi[2];
    }
    // Trimming must leave a triangle the same way round; otherwise it was too small to keep.
    if (ok) {
      const Vec3 m = cross(corner[1] - corner[0], corner[2] - corner[0]);
      ok = dot(m, n) > 1e-6 && std::isfinite(m.x) && std::isfinite(m.y) && std::isfinite(m.z);
    }
    // Reject inner triangles whose inset path pierces out through an opposite wall of the same
    // part (curved 0.25 LDU stickers, thin fins, or runaway sliver trims).
    if (ok) {
      const Vec3 oMid = (outCorner[0] + outCorner[1] + outCorner[2]) * (1.0 / 3.0);
      const Vec3 iMid = (corner[0] + corner[1] + corner[2]) * (1.0 / 3.0);
      if (piercesOuter(shape, oMid, iMid, t)) ok = false;
      for (uint32_t c = 0; c < 3 && ok; c++) {
        if (piercesOuter(shape, outCorner[c], corner[c], t)) ok = false;
      }
    }
    for (uint32_t c = 0; c < 3; c++) {
      const Vec3 p = ok ? corner[c] : outCorner[0] - n * kSkin;  // three equal points: no area, never crosses anything
      shape.inner[t * 3 + c] = {static_cast<float>(p.x), static_cast<float>(p.y), static_cast<float>(p.z)};
    }
  }

  fillInnerBounds(shape, 0);
  buildInnerMetrics(shape);
  return shape;
}

struct ShapeCache::State {
  struct Entry {
    std::once_flag once;
    std::shared_ptr<const ldraw::Mesh> mesh;  // keeps the key's address from being reused
    std::shared_ptr<const Shape> shape;
  };
  std::mutex mutex;
  std::unordered_map<const ldraw::Mesh*, std::shared_ptr<Entry>> entries;
};

ShapeCache::ShapeCache() : state_(std::make_unique<State>()) {}
ShapeCache::~ShapeCache() = default;

std::shared_ptr<const Shape> ShapeCache::get(const std::shared_ptr<const ldraw::Mesh>& mesh) {
  static const auto empty = std::make_shared<const Shape>();
  if (!mesh) return empty;
  std::shared_ptr<State::Entry> entry;
  {
    std::lock_guard lock(state_->mutex);
    auto& slot = state_->entries[mesh.get()];
    if (!slot) {
      slot = std::make_shared<State::Entry>();
      slot->mesh = mesh;
    }
    entry = slot;
  }
  std::call_once(entry->once, [&] { entry->shape = std::make_shared<const Shape>(buildShape(*mesh)); });
  return entry->shape;
}

}  // namespace bm::collide
