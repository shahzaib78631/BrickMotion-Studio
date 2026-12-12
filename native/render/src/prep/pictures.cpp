#include <algorithm>
#include <array>
#include <cmath>
#include <vector>
#include "bmr/render_mesh.h"

namespace bmr {
namespace {

using bm::Vec3;

struct P2 {
  double x, y;
};
double cross2(P2 a, P2 b, P2 c) { return (b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y); }

Vec3 position(const Vertex& v) { return {v.px, v.py, v.pz}; }

/// A pictured triangle, ready to ask whether a piece of surface lies on it.
struct Face {
  Vec3 a, normal, du, dv;  // weights of the 2nd and 3rd corner at p: dot(p - a, du), dot(p - a, dv)
  bm::Box box;
  P2 uv[3];
  uint32_t picture;
  P2 at(Vec3 p) const {
    const double s = dot(p - a, du), t = dot(p - a, dv);
    return {uv[0].x + (uv[1].x - uv[0].x) * s + (uv[2].x - uv[0].x) * t, uv[0].y + (uv[1].y - uv[0].y) * s + (uv[2].y - uv[0].y) * t};
  }
  bool holds(Vec3 p, Vec3 n) const {
    constexpr double kNear = 2e-3;
    if (p.x < box.min.x - kNear || p.x > box.max.x + kNear || p.y < box.min.y - kNear || p.y > box.max.y + kNear || p.z < box.min.z - kNear || p.z > box.max.z + kNear) return false;
    if (dot(n, normal) < 0.999 || std::abs(dot(p - a, normal)) > kNear) return false;
    const double s = dot(p - a, du), t = dot(p - a, dv);
    return s > -1e-3 && t > -1e-3 && s + t < 1 + 1e-3;
  }
};

/// Keeps the part of a convex polygon on the left of the line from a to b.
void cut(std::vector<P2>& poly, P2 a, P2 b, std::vector<P2>& scratch) {
  scratch.clear();
  for (size_t i = 0; i < poly.size(); i++) {
    const P2 p = poly[i], q = poly[(i + 1) % poly.size()];
    const double dp = cross2(a, b, p), dq = cross2(a, b, q);
    if (dp >= 0) scratch.push_back(p);
    if ((dp > 0 && dq < 0) || (dp < 0 && dq > 0)) scratch.push_back({p.x + (q.x - p.x) * dp / (dp - dq), p.y + (q.y - p.y) * dp / (dp - dq)});
  }
  poly.swap(scratch);
}

using Tri = std::array<Vertex, 3>;

struct Cutter {
  std::vector<std::array<float, 4>> boxes;  // of the picture's triangles
  const bm::ldraw::Picture& picture;
  std::vector<P2> poly, scratch;

  explicit Cutter(const bm::ldraw::Picture& p) : picture(p) {
    for (size_t t = 0; t < p.colors.size(); t++) {
      std::array<float, 4> b{1e9f, 1e9f, -1e9f, -1e9f};
      for (size_t c = 0; c < 3; c++) {
        const float x = p.points[p.triangles[t * 3 + c] * 2], y = p.points[p.triangles[t * 3 + c] * 2 + 1];
        b = {std::min(b[0], x), std::min(b[1], y), std::max(b[2], x), std::max(b[3], y)};
      }
      boxes.push_back(b);
    }
  }

  P2 point(size_t triangle, size_t corner) const {
    const uint32_t i = picture.triangles[triangle * 3 + corner];
    return {picture.points[i * 2], picture.points[i * 2 + 1]};
  }

  void split(const Tri& tri, const Face& face, std::vector<Tri>& out) {
    const P2 uv[3] = {face.at(position(tri[0])), face.at(position(tri[1])), face.at(position(tri[2]))};
    const double area = cross2(uv[0], uv[1], uv[2]);
    const double x0 = std::min({uv[0].x, uv[1].x, uv[2].x}), x1 = std::max({uv[0].x, uv[1].x, uv[2].x});
    const double y0 = std::min({uv[0].y, uv[1].y, uv[2].y}), y1 = std::max({uv[0].y, uv[1].y, uv[2].y});
    auto colored = [](Tri t, uint32_t color) {
      if (color)
        for (Vertex& v : t) v.color = color;
      return t;
    };
    if (std::abs(area) < 1e-12) {  // all of it is one spot or line of the picture: its middle's colour
      const P2 m{(uv[0].x + uv[1].x + uv[2].x) / 3, (uv[0].y + uv[1].y + uv[2].y) / 3};
      out.push_back(colored(tri, colorAt(m)));
      return;
    }
    // The pieces, each a convex polygon in the picture's plane.
    struct Piece {
      size_t first, count;
      uint32_t color;
    };
    std::vector<Piece> pieces;
    std::vector<P2> points;
    auto keep = [&](uint32_t color) {
      if (poly.size() < 3) return;
      double a = 0;
      for (size_t i = 1; i + 1 < poly.size(); i++) a += cross2(poly[0], poly[i], poly[i + 1]);
      if (a < std::abs(area) * 1e-7) return;
      pieces.push_back({points.size(), poly.size(), color});
      points.insert(points.end(), poly.begin(), poly.end());
    };
    const P2 own[3] = {uv[0], area > 0 ? uv[1] : uv[2], area > 0 ? uv[2] : uv[1]};
    // What reaches beyond the picture, one side at a time.
    constexpr double kOver = 1e-4;
    if (x0 < -kOver || x1 > 1 + kOver || y0 < -kOver || y1 > 1 + kOver) {
      static constexpr P2 sides[4][2] = {{{0, 0}, {1, 0}}, {{1, 0}, {1, 1}}, {{1, 1}, {0, 1}}, {{0, 1}, {0, 0}}};
      std::vector<P2> inside(own, own + 3);
      for (const auto& s : sides) {
        poly = inside;
        cut(poly, s[1], s[0], scratch);
        keep(0);
        cut(inside, s[0], s[1], scratch);
      }
    }
    for (size_t t = 0; t < picture.colors.size(); t++) {
      const auto& b = boxes[t];
      if (b[2] < x0 || b[0] > x1 || b[3] < y0 || b[1] > y1) continue;
      poly = {point(t, 0), point(t, 1), point(t, 2)};
      if (cross2(poly[0], poly[1], poly[2]) < 0) std::swap(poly[1], poly[2]);
      for (int c = 0; c < 3 && poly.size() >= 3; c++) cut(poly, own[c], own[(c + 1) % 3], scratch);
      keep(picture.colors[t]);
    }
    const bool plain = std::all_of(pieces.begin(), pieces.end(), [&](const Piece& p) { return p.color == pieces.front().color; });
    if (pieces.empty() || plain) {
      out.push_back(colored(tri, pieces.empty() ? 0 : pieces.front().color));
      return;
    }
    auto vertex = [&](P2 p) {
      const double s = cross2(uv[0], p, uv[2]) / area, t = cross2(uv[0], uv[1], p) / area, r = 1 - s - t;
      auto mix = [&](float a, float b, float c) { return static_cast<float>(a * r + b * s + c * t); };
      Vertex v = tri[0];
      v.px = mix(tri[0].px, tri[1].px, tri[2].px), v.py = mix(tri[0].py, tri[1].py, tri[2].py), v.pz = mix(tri[0].pz, tri[1].pz, tri[2].pz);
      const Vec3 n = normalized(Vec3{tri[0].nx * r + tri[1].nx * s + tri[2].nx * t, tri[0].ny * r + tri[1].ny * s + tri[2].ny * t, tri[0].nz * r + tri[1].nz * s + tri[2].nz * t});
      v.nx = static_cast<float>(n.x), v.ny = static_cast<float>(n.y), v.nz = static_cast<float>(n.z);
      return v;
    };
    for (const Piece& p : pieces)
      for (size_t i = 1; i + 1 < p.count; i++) {
        Tri t{vertex(points[p.first]), vertex(points[p.first + i]), vertex(points[p.first + i + 1])};
        if (area < 0) std::swap(t[1], t[2]);  // the pieces run the other way round than the face
        if (length(cross(position(t[1]) - position(t[0]), position(t[2]) - position(t[0]))) < 1e-9) continue;
        out.push_back(colored(t, p.color));
      }
  }

  uint32_t colorAt(P2 p) const {
    for (size_t t = 0; t < picture.colors.size(); t++) {
      const P2 a = point(t, 0), b = point(t, 1), c = point(t, 2);
      const double u = cross2(a, b, p), v = cross2(b, c, p), w = cross2(c, a, p);
      if ((u >= 0 && v >= 0 && w >= 0) || (u <= 0 && v <= 0 && w <= 0)) return picture.colors[t];
    }
    return 0;
  }
};

}  // namespace

void applyPictures(RenderMesh& mesh, const bm::ldraw::Mesh& flat) {
  if (flat.pictured.empty() || mesh.empty()) return;
  std::vector<Face> faces;
  for (const bm::ldraw::Pictured& p : flat.pictured) {
    auto corner = [&](int c) { return Vec3{flat.positions[p.corner[c] * 3], flat.positions[p.corner[c] * 3 + 1], flat.positions[p.corner[c] * 3 + 2]}; };
    Face f;
    f.a = corner(0);
    const Vec3 e1 = corner(1) - f.a, e2 = corner(2) - f.a, n = cross(e1, e2);
    const double twice = dot(n, n);
    if (!(twice > 1e-18)) continue;
    f.normal = normalized(n);
    f.du = cross(e2, n) * (1 / twice);
    f.dv = cross(n, e1) * (1 / twice);
    for (int c = 0; c < 3; c++) f.box.grow(corner(c)), f.uv[c] = {p.uv[c * 2], p.uv[c * 2 + 1]};
    f.picture = p.picture;
    faces.push_back(f);
  }
  std::vector<Cutter> cutters;
  for (const bm::ldraw::Picture& p : flat.pictures) cutters.emplace_back(p);

  std::vector<Vertex> vertices = mesh.vertices;
  std::vector<uint32_t> indices;
  std::vector<Tri> now, next;
  uint32_t top = 0;
  for (size_t t = 0; t * 3 + 2 < mesh.indices.size(); t++) {
    if (t * 3 == mesh.topIndices) top = static_cast<uint32_t>(indices.size());
    const uint32_t* at = &mesh.indices[t * 3];
    const Tri whole{mesh.vertices[at[0]], mesh.vertices[at[1]], mesh.vertices[at[2]]};
    const Vec3 a = position(whole[0]), b = position(whole[1]), c = position(whole[2]);
    const Vec3 middle = (a + b + c) * (1.0 / 3), normal = normalized(cross(b - a, c - a));
    bool covered = false;
    for (const Face& f : faces) {
      if (!f.holds(middle, normal)) continue;
      if (!covered) now.assign(1, whole), covered = true;
      next.clear();
      for (const Tri& piece : now) cutters[f.picture].split(piece, f, next);
      now.swap(next);
    }
    if (!covered) {
      indices.insert(indices.end(), at, at + 3);
      continue;
    }
    for (const Tri& piece : now)
      for (const Vertex& v : piece) {
        indices.push_back(static_cast<uint32_t>(vertices.size()));
        vertices.push_back(v);
      }
  }
  if (mesh.topIndices == mesh.indices.size()) top = static_cast<uint32_t>(indices.size());
  mesh.vertices = std::move(vertices);
  mesh.indices = std::move(indices);
  mesh.topIndices = top;
}

}  // namespace bmr
