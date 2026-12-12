#include "bm/ldraw/mesh.h"

#include <algorithm>
#include <cmath>
#include <map>
#include <tuple>
#include <unordered_map>

namespace bm::ldraw {
namespace {

constexpr int kMaxDepth = 64;
constexpr double kWeld = 1e4;  // vertices closer than 1e-4 LDU are one vertex

struct Key {
  int64_t x, y, z;
  bool operator==(const Key&) const = default;
};
struct KeyHash {
  size_t operator()(const Key& k) const {
    uint64_t h = static_cast<uint64_t>(k.x) * 0x9E3779B97F4A7C15ull;
    h ^= static_cast<uint64_t>(k.y) * 0xC2B2AE3D27D4EB4Full + (h << 6) + (h >> 2);
    h ^= static_cast<uint64_t>(k.z) * 0x165667B19E3779F9ull + (h << 6) + (h >> 2);
    return static_cast<size_t>(h);
  }
};

/// Curved primitives named like "1-4cyli.dat" have a 48-segment version under p/48.
bool isCurvedPrimitive(std::string_view name) {
  size_t i = 0;
  auto digits = [&] {
    const size_t start = i;
    while (i < name.size() && name[i] >= '0' && name[i] <= '9') i++;
    return i > start;
  };
  return digits() && i < name.size() && name[i++] == '-' && digits() && name.find('/') == std::string_view::npos;
}

/// stud.dat, stud2.dat, stud-logo4.dat, ... in any directory.
bool isStudName(std::string_view name) {
  if (const size_t slash = name.rfind('/'); slash != std::string_view::npos) name.remove_prefix(slash + 1);
  return name.rfind("stud", 0) == 0 && name.size() > 4 && name.substr(name.size() - 4) == ".dat";
}

/// logo.dat, logo4.dat, ...: the raised logo a logo stud carries.
bool isLogoName(std::string_view name) {
  if (const size_t slash = name.rfind('/'); slash != std::string_view::npos) name.remove_prefix(slash + 1);
  return name.rfind("logo", 0) == 0 && name.size() > 4 && name.substr(name.size() - 4) == ".dat";
}

/// A picture on its way down to the file it lies on.
struct Laid {
  const PictureRef* from;
  uint32_t order;      // later ones lie on top
  size_t step = 0;     // how much of from->path has been followed; all of it: lies here
  bool below = false;  // lies on the files under this one too
  Xform toPicture;     // projected, once it lies: part space to the projector's cube
  Vec3 size, look;     // the cube's size in LDU, and the way it looks, in part space
};

struct Walker {
  const Library& lib;
  const FlattenOptions& opts;
  Mesh mesh;
  std::unordered_map<Key, uint32_t, KeyHash> welded;
  std::vector<std::string> stack;  // files being expanded, to stop reference loops
  std::map<std::string, uint64_t> deps;
  std::vector<uint8_t> kinds;  // per triangle: 0 the part's own, 1 in a stud on top, 2 in one placed upside down (under)
  /// Inside a stud's logo (logoStuds): its dozens of outline lines would clutter the edge lines,
  /// so they are left out, as the web does.
  int quiet = 0;
  std::vector<const PictureRef*> seen;  // every picture met, in order
  struct Found {
    Pictured at;  // `picture` is the place in `seen`
    bool sure;    // false: turned towards the projector but deeper than it reaches
    Vec3 normal;
  };
  std::vector<Found> found;

  void miss(const std::string& name) {
    if (std::find(mesh.missing.begin(), mesh.missing.end(), name) == mesh.missing.end()) mesh.missing.push_back(name);
  }

  uint32_t vertex(Vec3 p, bool inStud) {
    if (!inStud) mesh.body.grow(p);
    const Key key{std::llround(p.x * kWeld), std::llround(p.y * kWeld), std::llround(p.z * kWeld)};
    const auto [it, isNew] = welded.emplace(key, static_cast<uint32_t>(mesh.positions.size() / 3));
    if (isNew) {
      mesh.positions.insert(mesh.positions.end(), {static_cast<float>(p.x), static_cast<float>(p.y), static_cast<float>(p.z)});
      mesh.bounds.grow(p);
    }
    return it->second;
  }

  /// Where a point of part space is on a projected picture.
  static std::pair<float, float> project(const Laid& l, Vec3 p) {
    const Vec3 q = l.toPicture.apply(p);
    const double* e = l.from->extents;
    return {static_cast<float>((q.x * l.size.x - e[0]) / (e[2] - e[0])), static_cast<float>((-e[3] - q.z * l.size.z) / (e[1] - e[3]))};
  }

  /// Lays the pictures that lie on this file on one triangle, given as it faces outwards.
  void lay(const std::vector<Laid>& laid, uint32_t i, uint32_t j, uint32_t k, const Vec3 (&p)[3], const float* uv, const int (&order)[3]) {
    for (const Laid& l : laid) {
      if (l.step < l.from->path.size()) continue;
      Pictured out{{i, j, k}, l.order, {}};
      const Vec3 n = cross(p[1] - p[0], p[2] - p[0]);
      bool sure = true;
      if (!l.from->projected) {
        if (!uv) continue;
        for (int c = 0; c < 3; c++) out.uv[c * 2] = uv[order[c] * 2], out.uv[c * 2 + 1] = 1 - uv[order[c] * 2 + 1];
      } else {
        if (dot(n, l.look) >= -0.1 * length(n)) continue;  // seen edge on or from behind
        double lo = 1e9, hi = -1e9;
        for (int c = 0; c < 3; c++) {
          const double depth = l.toPicture.apply(p[c]).y;
          lo = std::min(lo, depth), hi = std::max(hi, depth);
          std::tie(out.uv[c * 2], out.uv[c * 2 + 1]) = project(l, p[c]);
        }
        if (!std::isfinite(lo + hi)) continue;
        sure = hi >= -0.5 && lo <= 0.5;
      }
      const auto [x0, x1] = std::minmax({out.uv[0], out.uv[2], out.uv[4]});
      const auto [y0, y1] = std::minmax({out.uv[1], out.uv[3], out.uv[5]});
      if (!std::isfinite(x0 + x1 + y0 + y1) || x1 < 0 || x0 > 1 || y1 < 0 || y0 > 1) continue;  // beside the picture
      found.push_back({out, sure, normalized(n)});
    }
  }

  void triangle(Vec3 a, Vec3 b, Vec3 c, int color, bool reverse, bool twoSided, bool inStud, bool under, const std::vector<Laid>& laid, const float* uv = nullptr) {
    const uint32_t i = vertex(a, inStud), j = vertex(b, inStud), k = vertex(c, inStud);
    if (i == j || j == k || i == k) return;  // collapsed by welding
    auto emit = [&](uint32_t p, uint32_t q, uint32_t r) {
      mesh.triangles.insert(mesh.triangles.end(), {p, q, r});
      mesh.triColor.push_back(color);
      kinds.push_back(under ? 2 : inStud ? 1 : 0);
    };
    if (twoSided || !reverse) {
      emit(i, j, k);
      if (!laid.empty()) lay(laid, i, j, k, {a, b, c}, uv, {0, 1, 2});
    }
    if (twoSided || reverse) {
      emit(i, k, j);
      if (!laid.empty()) lay(laid, i, k, j, {a, c, b}, uv, {0, 2, 1});
    }
  }

  /// The file a reference means, after the logo, low-res and hi-res substitutions.
  std::string substitute(const std::string& name) const {
    if (opts.logoStuds) {
      if (name == "stud.dat" && lib.find("stud-logo4.dat")) return "stud-logo4.dat";
      if (name == "stud2.dat" && lib.find("stud2-logo4.dat")) return "stud2-logo4.dat";
    }
    if (opts.lowResPrimitives) {
      if (name.find('/') == std::string::npos && lib.find("8/" + name)) return "8/" + name;
      return name;
    }
    if (opts.hiResPrimitives && isCurvedPrimitive(name) && lib.find("48/" + name)) return "48/" + name;
    return name;
  }

  /// The pictures that lie on a file, or somewhere under it: those handed down to it and its own.
  std::vector<Laid> picturesOf(const File& f, const std::vector<Laid>& handed, const Xform& xf) {
    std::vector<Laid> out = handed;
    if (!opts.noStuds)
      for (const PictureRef& p : f.pictures) {
        out.push_back({&p, static_cast<uint32_t>(seen.size()), 0, false, {}, {}, {}});
        seen.push_back(&p);
      }
    if (out.empty()) return out;
    bool own = false;
    for (const Command& c : f.cmds) own |= c.type == Cmd::Tri || c.type == Cmd::Quad;
    for (Laid& l : out) {
      const std::vector<int>& path = l.from->path;
      const bool here = l.step == path.size(), mine = !here && path[l.step] == -1;
      if ((!here && !mine) || l.below) continue;
      l.step = path.size();
      // A projector looks at the file's own triangles; a file with none is the files under it.
      l.below = !mine && (!l.from->projected || !own);
      if (!l.from->projected) continue;
      const Xform placed = xf * l.from->projector;
      const auto& m = placed.r.m;
      l.size = {length(Vec3{m[0], m[3], m[6]}), length(Vec3{m[1], m[4], m[7]}), length(Vec3{m[2], m[5], m[8]})};
      l.look = normalized(Vec3{m[1], m[4], m[7]});
      l.toPicture = placed.inverse();
    }
    return out;
  }

  /// Of the pictures on a file or under it, those for its `reference`th subfile.
  static std::vector<Laid> handDown(const std::vector<Laid>& laid, int reference) {
    std::vector<Laid> out;
    for (const Laid& l : laid) {
      const bool follows = l.step < l.from->path.size() && l.from->path[l.step] == reference;
      if (!follows && !l.below) continue;
      out.push_back(l);
      if (follows) out.back().step++;
    }
    return out;
  }

  /// A projector is only as deep as the middle of what it looks at, but its picture covers all of
  /// a curved surface: keeps what is joined to a sure triangle without a sharp turn between.
  void followSurfaces() {
    constexpr double kBend = 0.8;  // the cosine of the sharpest turn followed, 37 degrees
    std::map<std::tuple<uint32_t, uint32_t, uint32_t>, std::vector<size_t>> sides;
    std::vector<size_t> todo;
    auto side = [&](size_t f, int c) {
      const uint32_t a = found[f].at.corner[c], b = found[f].at.corner[(c + 1) % 3];
      return std::tuple(found[f].at.picture, std::min(a, b), std::max(a, b));
    };
    if (std::all_of(found.begin(), found.end(), [](const Found& f) { return f.sure; })) return;
    for (size_t f = 0; f < found.size(); f++) {
      for (int c = 0; c < 3; c++) sides[side(f, c)].push_back(f);
      if (found[f].sure) todo.push_back(f);
    }
    while (!todo.empty()) {
      const size_t f = todo.back();
      todo.pop_back();
      for (int c = 0; c < 3; c++)
        for (const size_t g : sides[side(f, c)])
          if (!found[g].sure && dot(found[f].normal, found[g].normal) > kBend) found[g].sure = true, todo.push_back(g);
    }
    std::erase_if(found, [](const Found& f) { return !f.sure; });
  }

  /// Traces the pictures that lie on something. One that is damaged, or all transparent, is left out.
  void tracePictures() {
    followSurfaces();
    std::stable_sort(found.begin(), found.end(), [](const Found& a, const Found& b) { return a.at.picture < b.at.picture; });
    constexpr uint32_t kUntried = ~0u, kNone = ~0u - 1;
    std::vector<uint32_t> number(seen.size(), kUntried);
    std::unordered_map<std::string_view, uint32_t> made;
    for (const Found& f : found) {
      Pictured p = f.at;
      uint32_t& n = number[p.picture];
      if (n == kUntried) {
        const auto [it, isNew] = made.emplace(seen[p.picture]->png, kNone);
        if (isNew) {
          if (const auto image = decodePicture(it->first)) {
            Picture traced = tracePicture(*image, opts.lowResPrimitives ? kLowTraceDetail : TraceDetail{});
            if (std::any_of(traced.colors.begin(), traced.colors.end(), [](uint32_t c) { return c != 0; })) {
              it->second = static_cast<uint32_t>(mesh.pictures.size());
              mesh.pictures.push_back(std::move(traced));
            }
          }
        }
        n = it->second;
      }
      p.picture = n;
      if (n == kNone) continue;
      mesh.pictured.push_back(p);
      // A coarse picture is as much an error of the low-resolution mesh as a coarse curve is.
      if (const float lost = mesh.pictures[n].lost; opts.lowResPrimitives && lost > 0)
        for (int c = 0; c < 3; c++) {
          const int e = (c + 1) % 3;
          const float *a = &mesh.positions[p.corner[c] * 3], *b = &mesh.positions[p.corner[e] * 3];
          const float across = std::hypot(p.uv[e * 2] - p.uv[c * 2], p.uv[e * 2 + 1] - p.uv[c * 2 + 1]);
          if (across > 1e-6f) mesh.lowError = std::max(mesh.lowError, lost * std::hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]) / across);
        }
    }
  }

  void file(const std::string& name, const Xform& xf, int color, bool flip, bool cullable, bool inStud, bool under, const std::vector<Laid>& handed = {}) {
    const File* f = lib.find(name);
    deps.emplace(name, f ? lib.stamp(name) : 0);
    if (!f || stack.size() >= static_cast<size_t>(kMaxDepth) || std::find(stack.begin(), stack.end(), name) != stack.end()) {
      miss(name);
      return;
    }
    stack.push_back(name);
    const std::vector<Laid> laid = picturesOf(*f, handed, xf);
    int reference = -1;
    bool certified = false, refused = false, clip = true, clockwise = false;
    auto point = [&](const double* p) { return xf.apply({p[0], p[1], p[2]}); };
    for (const Command& c : f->cmds) {
      const int own = c.color == 16 ? color : c.color;
      const bool twoSided = !(cullable && certified && clip);
      const bool reverse = flip != clockwise;
      switch (c.type) {
        case Cmd::Bfc:
          if (c.cert == Command::Cert::NoCertify) {
            refused = true;
            certified = false;
          } else if (!refused) {
            certified = true;  // any other BFC statement certifies the file
          }
          if (c.cert == Command::Cert::CW || c.winding == Command::Wind::CW) clockwise = true;
          if (c.cert == Command::Cert::CCW || c.winding == Command::Wind::CCW) clockwise = false;
          if (c.clip >= 0) clip = c.clip == 1;
          break;
        case Cmd::Tri:
          triangle(point(c.pts), point(c.pts + 3), point(c.pts + 6), own, reverse, twoSided, inStud, under, laid, c.hasUv ? c.uv : nullptr);
          break;
        case Cmd::Quad:
          triangle(point(c.pts), point(c.pts + 3), point(c.pts + 6), own, reverse, twoSided, inStud, under, laid);
          triangle(point(c.pts), point(c.pts + 6), point(c.pts + 9), own, reverse, twoSided, inStud, under, laid);
          break;
        case Cmd::Line: {
          const Vec3 a = point(c.pts), b = point(c.pts + 3);
          if (!quiet) mesh.edges.insert(mesh.edges.end(), {static_cast<float>(a.x), static_cast<float>(a.y), static_cast<float>(a.z), static_cast<float>(b.x), static_cast<float>(b.y), static_cast<float>(b.z)});
          mesh.bounds.grow(a);
          mesh.bounds.grow(b);
          if (!inStud) {
            mesh.body.grow(a);
            mesh.body.grow(b);
          }
          break;
        }
        case Cmd::Ref: {
          reference++;
          // A mirroring placement turns the subfile's faces inside out, as INVERTNEXT does.
          const Xform placed = xf * c.xf;
          // A stud standing on top of the part is not part of its body.
          if (opts.noStuds && isStudName(c.file)) break;
          const bool stud = inStud || (isStudName(c.file) && placed.r.m[4] > 0);
          // A stud placed upside down is a tube, pin or ring under the part.
          const bool down = !stud && (under || (isStudName(c.file) && placed.r.m[4] < 0));
          const std::string name = substitute(c.file);
          const size_t before = mesh.positions.size();
          const bool logo = opts.logoStuds && stud && isLogoName(name);
          quiet += logo;
          file(name, placed, own, flip != (c.invert != (determinant(c.xf.r) < 0)), !twoSided, stud, down, handDown(laid, reference));
          quiet -= logo;
          if (name != c.file && name.rfind("8/", 0) == 0) {
            // How big what was replaced is: its radius, whichever way its axis lies, is the
            // middle one of its three half-sizes (a cylinder's or a ring's two equal ones).
            Box swapped;
            for (size_t v = before; v + 2 < mesh.positions.size(); v += 3) swapped.grow({mesh.positions[v], mesh.positions[v + 1], mesh.positions[v + 2]});
            if (!swapped.empty()) {
              double h[3] = {(swapped.max.x - swapped.min.x) / 2, (swapped.max.y - swapped.min.y) / 2, (swapped.max.z - swapped.min.z) / 2};
              std::sort(h, h + 3);
              mesh.lowError = std::max(mesh.lowError, static_cast<float>(kLowResError * h[1]));
            }
          }
          break;
        }
        case Cmd::Step:
          break;
      }
    }
    stack.pop_back();
  }
};

}  // namespace

uint64_t hashDeps(const std::vector<std::pair<std::string, uint64_t>>& deps) {
  uint64_t h = 1469598103934665603ull;
  auto mix = [&](uint64_t v) {
    for (int i = 0; i < 8; i++) h = (h ^ ((v >> (i * 8)) & 0xFF)) * 1099511628211ull;
  };
  for (const auto& [name, hash] : deps) {
    for (unsigned char c : name) h = (h ^ c) * 1099511628211ull;
    mix(hash);
  }
  return h ? h : 1;
}

Mesh flatten(std::string_view partName, const Library& library, const FlattenOptions& options) {
  std::string name = normalizeName(partName);
  if (name.find('.') == std::string::npos) name += ".dat";
  Walker w{library, options, {}, {}, {}, {}, {}, 0, {}, {}};
  w.file(name, Xform::identity(), 16, false, true, false, false);
  if (w.mesh.body.empty()) w.mesh.body = w.mesh.bounds;
  // The underside last: the triangles under the part that lie within the box of its own
  // geometry (neither on top nor under), each corner within kWeld of it.
  Mesh& m = w.mesh;
  auto corner = [&](uint32_t t, int c) {
    const uint32_t v = m.triangles[t * 3 + static_cast<uint32_t>(c)];
    return Vec3{m.positions[v * 3], m.positions[v * 3 + 1], m.positions[v * 3 + 2]};
  };
  const uint32_t count = static_cast<uint32_t>(m.triColor.size());
  Box frame;
  for (uint32_t t = 0; t < count; t++)
    if (w.kinds[t] == 0)
      for (int c = 0; c < 3; c++) frame.grow(corner(t, c));
  if (!frame.empty()) {
    const double slack = 1 / kWeld;
    auto within = [&](uint32_t t) {
      for (int c = 0; c < 3; c++) {
        const Vec3 p = corner(t, c);
        if (p.x < frame.min.x - slack || p.x > frame.max.x + slack || p.y < frame.min.y - slack || p.y > frame.max.y + slack || p.z < frame.min.z - slack ||
            p.z > frame.max.z + slack)
          return false;
      }
      return true;
    };
    std::vector<uint32_t> order, last;
    for (uint32_t t = 0; t < count; t++) (w.kinds[t] == 2 && within(t) ? last : order).push_back(t);
    if (!last.empty()) {
      m.underside = static_cast<uint32_t>(last.size());
      m.bottom = static_cast<float>(frame.max.y);
      order.insert(order.end(), last.begin(), last.end());
      std::vector<uint32_t> triangles(m.triangles.size());
      std::vector<int32_t> colors(m.triColor.size());
      for (uint32_t t = 0; t < count; t++) {
        for (int c = 0; c < 3; c++) triangles[t * 3 + static_cast<uint32_t>(c)] = m.triangles[order[t] * 3 + static_cast<uint32_t>(c)];
        colors[t] = m.triColor[order[t]];
      }
      m.triangles = std::move(triangles), m.triColor = std::move(colors);
    }
  }
  w.tracePictures();
  w.mesh.deps.assign(w.deps.begin(), w.deps.end());
  w.mesh.sourceHash = hashDeps(w.mesh.deps);
  return std::move(w.mesh);
}

}  // namespace bm::ldraw
