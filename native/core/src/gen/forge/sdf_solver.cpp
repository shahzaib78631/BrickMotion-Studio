#include "bm/gen/forge/sdf_solver.h"
#include "bm/gen/forge/car_sdf.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <fstream>
#include <limits>
#include <map>
#include <nlohmann/json.hpp>
#include <set>
#include <unordered_map>
#include <unordered_set>

namespace bm::gen::forge {
namespace {

using Clock = std::chrono::steady_clock;
using json = nlohmann::json;

inline double lengthSq(const Vec3& v) { return dot(v, v); }

inline void expandBox(Box& b, const Vec3& p) {
  b.min.x = std::min(b.min.x, p.x);
  b.min.y = std::min(b.min.y, p.y);
  b.min.z = std::min(b.min.z, p.z);
  b.max.x = std::max(b.max.x, p.x);
  b.max.y = std::max(b.max.y, p.y);
  b.max.z = std::max(b.max.z, p.z);
}

Vec3 matMulVec(const Mat3& m, const Vec3& v) {
  return {
      m.m[0] * v.x + m.m[1] * v.y + m.m[2] * v.z,
      m.m[3] * v.x + m.m[4] * v.y + m.m[5] * v.z,
      m.m[6] * v.x + m.m[7] * v.y + m.m[8] * v.z,
  };
}

Mat3 matMul(const Mat3& a, const Mat3& b) {
  Mat3 r{};
  for (int row = 0; row < 3; ++row) {
    for (int col = 0; col < 3; ++col) {
      r.m[row * 3 + col] = a.m[row * 3 + 0] * b.m[0 * 3 + col] +
                           a.m[row * 3 + 1] * b.m[1 * 3 + col] +
                           a.m[row * 3 + 2] * b.m[2 * 3 + col];
    }
  }
  return r;
}

Mat3 rotAxis90(int axis, int quarters) {
  const int q = ((quarters % 4) + 4) % 4;
  constexpr double kC[4] = {1.0, 0.0, -1.0, 0.0};
  constexpr double kS[4] = {0.0, 1.0, 0.0, -1.0};
  const double c = kC[q], s = kS[q];
  if (axis == 0) return Mat3{{1, 0, 0, 0, c, -s, 0, s, c}};
  if (axis == 1) return Mat3{{c, 0, s, 0, 1, 0, -s, 0, c}};
  return Mat3{{c, -s, 0, s, c, 0, 0, 0, 1}};
}

/// 24 proper cubic rotations (det=+1), tagged with which world axis local -Y maps to:
/// 0: -Y (up), 1: +Y (down), 2: +X (right flank), 3: -X (left flank), 4: -Z (front nose), 5: +Z (rear tail).
struct CubicOrient {
  Mat3 r;
  int group = 0;
  int yaw = 0;
};

std::vector<CubicOrient> allCubicOrients() {
  const std::array<std::pair<Mat3, int>, 6> bases = {{
      {Mat3::identity(), 0},     // (0,-1,0) -> (0,-1,0) Up
      {rotAxis90(0, 2), 1},      // (0,-1,0) -> (0,+1,0) Down
      {rotAxis90(2, 1), 2},      // (0,-1,0) -> (+1,0,0) Right +X
      {rotAxis90(2, 3), 3},      // (0,-1,0) -> (-1,0,0) Left  -X
      {rotAxis90(0, 1), 4},      // (0,-1,0) -> (0,0,-1) Front -Z
      {rotAxis90(0, 3), 5},      // (0,-1,0) -> (0,0,+1) Rear  +Z
  }};
  std::vector<CubicOrient> out;
  out.reserve(24);
  for (const auto& [base, grp] : bases) {
    for (int q = 0; q < 4; ++q) {
      out.push_back({matMul(base, car8::turnY(q)), grp, q});
    }
  }
  return out;
}

double pointTriDistSq(const Vec3& p, const Vec3& a, const Vec3& b, const Vec3& c) {
  const Vec3 ab = b - a;
  const Vec3 ac = c - a;
  const Vec3 ap = p - a;
  const double d1 = dot(ab, ap), d2 = dot(ac, ap);
  if (d1 <= 0.0 && d2 <= 0.0) return lengthSq(ap);

  const Vec3 bp = p - b;
  const double d3 = dot(ab, bp), d4 = dot(ac, bp);
  if (d3 >= 0.0 && d4 <= d3) return lengthSq(bp);

  const double vc = d1 * d4 - d3 * d2;
  if (vc <= 0.0 && d1 >= 0.0 && d3 <= 0.0) {
    const double v = d1 / (d1 - d3);
    return lengthSq(p - (a + ab * v));
  }

  const Vec3 cp = p - c;
  const double d5 = dot(ab, cp), d6 = dot(ac, cp);
  if (d6 >= 0.0 && d5 <= d6) return lengthSq(cp);

  const double vb = d5 * d2 - d1 * d6;
  if (vb <= 0.0 && d2 >= 0.0 && d6 <= 0.0) {
    const double w = d2 / (d2 - d6);
    return lengthSq(p - (a + ac * w));
  }

  const double va = d3 * d6 - d5 * d4;
  if (va <= 0.0 && (d4 - d3) >= 0.0 && (d5 - d6) >= 0.0) {
    const double w = (d4 - d3) / ((d4 - d3) + (d5 - d6));
    return lengthSq(p - (b + (c - b) * w));
  }

  const double denom = 1.0 / (va + vb + vc);
  const double v = vb * denom;
  const double w = vc * denom;
  return lengthSq(p - (a + ab * v + ac * w));
}

struct SurfaceSample {
  Vec3 pos;
  Vec3 normal;
  double weight = 1.0;
};

struct PartSpecDef {
  std::string id;
  bool isInverted = false;
  bool isSmooth = true;
  bool allowSnot = true;
  double craftBonus = 1.5;
};

// Core guaranteed high-priority collector sculpting parts (enriched + expanded dynamically to 200-250+ via part_dict.json!)
std::vector<PartSpecDef> coreSculptSpecs() {
  return {
      // Sweeping curved bows (roofs, hoods, fenders, fastbacks!)
      {"93606", false, true, false, 3.6},  // 4x2 curved slope
      {"61678", false, true, true,  3.4},  // 4x1 curved slope
      {"93273", false, true, true,  3.2},  // 4x1 double curved slope
      {"24309", false, true, true,  3.4},  // 3x2 curved slope (Big Cossie roof/haunch!)
      {"50950", false, true, true,  3.0},  // 3x1 curved slope
      {"15068", false, true, true,  2.9},  // 2x2 curved slope (SNOT doors & roof edges!)
      {"11477", false, true, true,  2.7},  // 2x1 curved slope
      {"71771", false, true, true,  2.8},  // 4x1 curved w/ cutout
      {"71772", false, true, true,  2.8},
      // Handed cutout curved slopes (wheel arches, fender transitions, quarter windows!)
      {"29119", false, true, true,  3.2},  // 2x1 curved w/ cutout right
      {"29120", false, true, true,  3.2},  // 2x1 curved w/ cutout left
      {"80177", false, true, true,  3.1},  // 3x2 curved wedge left
      {"80178", false, true, true,  3.1},  // 3x2 curved wedge right
      {"5091",  false, true, true,  2.4},  // 1x2 cutout tile left
      {"5092",  false, true, true,  2.4},  // 1x2 cutout tile right
      // Curved-top bricks (rounded noses, bumpers, haunches!)
      {"6191",  false, true, false, 2.6},  // 1x4x1.333 curved top
      {"6091",  false, true, true,  2.2},  // 2x1x1.333 curved top
      {"37352", false, true, true,  2.3},  // 1x2 curved top
      {"79756", false, true, true,  2.6},  // 1x4x0.667 curved top
      {"49307", false, true, true,  1.8},  // 1x1x0.667 dome curved top (Big Cossie corners!)
      // Inverted curved slopes (wheel arch undercuts, front chins, diffusers, boat tails!)
      {"13547", true,  true, false, 3.2},  // 4x1 inverted curved
      {"32803", true,  true, true,  3.0},  // 2x2 inverted curved
      {"24201", true,  true, true,  2.8},  // 2x1 inverted curved
      {"78666", true,  true, true,  2.6},  // 2x1 arch inverted
      // Straight & cheese slopes (crisp automotive creases, windscreens, intakes!)
      {"85984", false, true, true,  2.1},  // 1x2 31deg cheese slope
      {"54200", false, true, true,  1.2},  // 1x1 31deg cheese slope
      {"92946", false, true, true,  2.0},  // 1x2 45deg slope
      {"3040b", false, true, false, 1.9},  // 1x2 45deg slope brick
      {"3039",  false, true, false, 2.0},  // 2x2 45deg slope brick
      {"3665",  true,  true, false, 1.9},  // 1x2 inverted 45deg slope
      // Cutout wedge plates & triangular tiles (tapered noses, C-pillar sails, arch lips!)
      {"26601", false, true, true,  2.4},  // 2x2 cut-corner wedge plate
      {"35787", false, true, true,  2.4},  // 2x2 triangular tile
      {"22385", false, true, true,  2.3},  // 2x3 pentagonal shield tile
      {"35480", false, true, true,  2.1},  // 1x2 rounded plate (door scoops & arch lips!)
      // Smooth large & rounded tiles (flanks, doors, flat hoods, roofs, wheel-arch corners!)
      {"87079", false, true, true,  3.4},  // 2x4 tile
      {"26603", false, true, true,  3.0},  // 2x3 tile
      {"3068b", false, true, true,  2.6},  // 2x2 tile
      {"4162",  false, true, true,  3.1},  // 1x8 tile
      {"6636",  false, true, true,  2.8},  // 1x6 tile
      {"2431",  false, true, true,  2.6},  // 1x4 tile
      {"63864", false, true, true,  2.2},  // 1x3 tile
      {"3069b", false, true, true,  1.8},  // 1x2 tile
      {"2412b", false, true, true,  1.7},  // 1x2 grille tile
      {"27925", false, true, true,  2.3},  // 2x2 corner round tile
      {"25269", false, true, true,  1.5},  // 1x1 corner round tile
      {"24246", false, true, true,  1.4},  // 1x1 rounded end tile
      {"14719", false, true, true,  2.1},  // 2x2 corner tile
      {"3070b", false, true, true,  0.6},  // 1x1 tile
  };
}

int zoneNameToIndex(const std::string& z) {
  static const std::unordered_map<std::string, int> kMap = {
      {"chassis", 0},       {"front_bumper", 1}, {"headlights", 2},    {"front_fender", 3},
      {"hood", 4},          {"door_flank", 5},   {"rocker_sill", 6},   {"windscreen", 7},
      {"a_pillar", 8},      {"roof_canopy", 9},  {"c_pillar_sail", 10},{"side_glass", 11},
      {"rear_quarter", 12}, {"rear_deck_wing", 13}, {"rear_fascia", 14}, {"diffuser", 15},
  };
  auto it = kMap.find(z);
  return it != kMap.end() ? it->second : -1;
}

int orientNameToIndex(const std::string& o) {
  if (o == "UP") return 0;
  if (o == "DOWN") return 1;
  if (o == "SNOT_OUT_X") return 2;
  if (o == "SNOT_IN_X") return 3;
  if (o == "SNOT_FRONT_Z") return 4;
  if (o == "SNOT_REAR_Z") return 5;
  if (o == "ANGLED") return 6;
  return -1;
}

struct PartTemplate {
  std::string id;
  std::string dat;
  bool isInverted = false;
  bool allowSnot = true;
  double craftBonus = 0.0;
  double approxArea = 0.0;
  Box bounds;
  std::vector<SurfaceSample> surface;
  std::vector<Vec3> interior;
  std::vector<Vec3> femaleAntiStuds;
  std::vector<Vec3> maleTopStuds;
  std::unordered_set<int> legalColours;

  // Empirical Part-Usage Atlas priors (mined from 303 real MOCs!)
  bool hasAtlasPrior = false;
  std::array<float, 16> zoneProb{};    ///< empirical P(zone | part)
  std::array<float, 7> orientProb{};   ///< empirical P(orient | part)
  float snotRatio = 0.0f;
};

struct OccGrid {
  int nx = 0, ny = 0, nz = 0;
  Vec3 origin{};
  Vec3 step{10.0, 4.0, 10.0};
  std::vector<uint8_t> bits;

  OccGrid(int x, int y, int z, Vec3 orig, Vec3 st)
      : nx(x), ny(y), nz(z), origin(orig), step(st), bits(static_cast<size_t>(x) * y * z, 0) {}

  explicit OccGrid(const SdfVolume& v)
      : nx(v.nx), ny(v.ny), nz(v.nz), origin(v.origin), step(v.step),
        bits(static_cast<size_t>(v.nx) * v.ny * v.nz, 0) {}

  size_t idx(int ix, int iy, int iz) const { return (static_cast<size_t>(iy) * nz + iz) * nx + ix; }

  void boxIndices(const Box& b, int& x0, int& x1, int& y0, int& y1, int& z0, int& z1, double shrink = 1.5) const {
    x0 = std::max(0, static_cast<int>(std::floor((b.min.x + shrink - origin.x) / step.x + 0.5)));
    x1 = std::min(nx - 1, static_cast<int>(std::floor((b.max.x - shrink - origin.x) / step.x + 0.5)));
    y0 = std::max(0, static_cast<int>(std::floor((b.min.y + shrink - origin.y) / step.y + 0.5)));
    y1 = std::min(ny - 1, static_cast<int>(std::floor((b.max.y - shrink - origin.y) / step.y + 0.5)));
    z0 = std::max(0, static_cast<int>(std::floor((b.min.z + shrink - origin.z) / step.z + 0.5)));
    z1 = std::min(nz - 1, static_cast<int>(std::floor((b.max.z - shrink - origin.z) / step.z + 0.5)));
  }

  bool overlapsBox(const Box& b) const {
    int x0, x1, y0, y1, z0, z1;
    boxIndices(b, x0, x1, y0, y1, z0, z1, 2.0);
    for (int iy = y0; iy <= y1; ++iy)
      for (int iz = z0; iz <= z1; ++iz)
        for (int ix = x0; ix <= x1; ++ix)
          if (bits[idx(ix, iy, iz)]) return true;
    return false;
  }

  void markBox(const Box& b, uint8_t val = 1) {
    int x0, x1, y0, y1, z0, z1;
    boxIndices(b, x0, x1, y0, y1, z0, z1, 1.5);
    for (int iy = y0; iy <= y1; ++iy)
      for (int iz = z0; iz <= z1; ++iz)
        for (int ix = x0; ix <= x1; ++ix)
          bits[idx(ix, iy, iz)] = val;
  }
};

Box transformedBox(const Box& b, const Xform& xf) {
  Box out;
  for (int i = 0; i < 8; ++i) {
    Vec3 c{
        (i & 1) ? b.max.x : b.min.x,
        (i & 2) ? b.max.y : b.min.y,
        (i & 4) ? b.max.z : b.min.z,
    };
    expandBox(out, xf.t + matMulVec(xf.r, c));
  }
  return out;
}

/// Pass 2 Automated SNOT-Skeleton & Support Backing Router:
/// Given a desired outward-facing skin piece `sp` that could not directly mate onto existing bricks,
/// attempts to legally route a hidden SNOT brick/bracket (`87087`, `4733`, `4070`, `99780`, `99781`,
/// `99207`, `36840`, `36841`, `44728`, `22885`) or vertical support pillar (`3024`, `3023`, `3005`, `15573`)
/// immediately behind `sp`'s anti-studs, then attaches `sp` onto it with 0 overlaps!
bool tryRouteSupportAndPlace(car8::Builder& builder, const SculptedPiece& sp, const PartTemplate* pt,
                             const SdfSculptOptions& opts, bool mirrorPair, int& bracketsAdded) {
  auto placeSkinOnly = [&](car8::Builder& b) -> bool {
    return b.place(sp.part, sp.colour, sp.world, sp.role, false).has_value();
  };
  // Fast path: directly attachable right now!
  if (mirrorPair ? builder.mirrorX(placeSkinOnly) : placeSkinOnly(builder)) return true;
  if (!opts.routeSnotBacking || !pt || pt->femaleAntiStuds.empty()) return false;

  // Pick a representative inward anti-stud in world space
  const Vec3 antiLocal = pt->femaleAntiStuds.front();
  const Vec3 antiW = sp.world.apply(antiLocal);
  const int supportCol = opts.structureColour;

  if (sp.orientGroup == 0) {
    // Upright skin brick needing vertical plate/brick riser underneath (`y + 8` or `y + 16` or `y + 24`):
    // Try snapping a 1x2 (`3023`) or 1x1 (`3024`) plate or 1x1 brick (`3005`) right below `antiW`!
    struct RiserTry { const char* part; double dy; };
    const RiserTry risers[] = {{"3023", 0.0}, {"3024", 0.0}, {"3005", 0.0}, {"15573", 0.0}};
    for (const auto& r : risers) {
      for (int yaw : {0, 1}) {
        const Xform rxf{car8::turnY(yaw), {antiW.x, antiW.y + r.dy, antiW.z}};
        car8::Builder trial = builder;
        auto attempt = [&](car8::Builder& b) -> bool {
          if (!b.place(r.part, supportCol, rxf, "sdf_support", true).has_value()) return false;
          return b.place(sp.part, sp.colour, sp.world, sp.role, false).has_value();
        };
        if (mirrorPair ? trial.mirrorX(attempt) : attempt(trial)) {
          if (mirrorPair) builder.mirrorX(attempt);
          else attempt(builder);
          bracketsAdded += mirrorPair ? 2 : 1;
          return true;
        }
      }
    }
    return false;
  }

  if (sp.orientGroup >= 2) {
    // Sideways SNOT skin (`+X`, `-X`, `-Z`, `+Z`):
    // Local -Y of `sp` points OUTWARD along `outDir`; its anti-studs sit at `antiW` facing INWARD (`-outDir`).
    const Vec3 outDir = matMulVec(sp.world.r, {0.0, -1.0, 0.0});
    // For SNOT bricks (`87087`, `4733`, `4070`, `22885`) and brackets (`99780`, `99781`, `99207`, `36840`, `36841`):
    // Place the SNOT adapter behind `antiW` shifted inward by `10..14 LDU` so its side stud plugs straight into `antiW`!
    struct SnotTry {
      const char* part;
      double inwardDist;
      double yShift;
    };
    const SnotTry adapters[] = {
        {"87087", 10.0, -12.0},  // 1x1 brick w/ 1 side stud (center at y=-12 relative to side stud at y=12!)
        {"4733",  10.0, -12.0},  // 1x1 brick w/ 4 side studs
        {"4070",  6.0,  -12.0},  // 1x1 headlight brick (4-LDU recessed micro-offset!)
        {"99780", 14.0,  -4.0},  // 1x2 - 1x2 Up thin bracket
        {"99781", 14.0, -12.0},  // 1x2 - 1x2 Down thin bracket
        {"36840", 14.0,  -4.0},  // 1x1 - 1x1 Up thin bracket
        {"36841", 14.0, -12.0},  // 1x1 - 1x1 Down thin bracket
        {"99207", 14.0,  -4.0},  // 1x2 - 2x2 Up bracket
    };

    // Determine yaw so the adapter's side stud faces `outDir`
    for (const auto& ad : adapters) {
      const Vec3 bPos = {
          std::round((antiW.x - outDir.x * ad.inwardDist) / 2.0) * 2.0,
          std::round((antiW.y + ad.yShift) / 4.0) * 4.0,
          std::round((antiW.z - outDir.z * ad.inwardDist) / 2.0) * 2.0,
      };
      for (int yaw = 0; yaw < 4; ++yaw) {
        const Xform bxf{car8::turnY(yaw), bPos};
        car8::Builder trial = builder;
        auto attempt = [&](car8::Builder& b) -> bool {
          if (!b.place(ad.part, supportCol, bxf, "sdf_snot_bracket", true).has_value()) return false;
          return b.place(sp.part, sp.colour, sp.world, sp.role, false).has_value();
        };
        if (mirrorPair ? trial.mirrorX(attempt) : attempt(trial)) {
          if (mirrorPair) builder.mirrorX(attempt);
          else attempt(builder);
          bracketsAdded += mirrorPair ? 2 : 1;
          return true;
        }
      }
    }
  }
  return false;
}

}  // namespace

// ═════════════════════════════════════════════════════════════════════════════
// SdfVolume Trilinear Evaluation & Mesh -> Volumetric SDF Conversion
// ═════════════════════════════════════════════════════════════════════════════

double SdfVolume::eval(const Vec3& p) const {
  if (!valid()) return 1e6;
  const double fx = (p.x - origin.x) / step.x;
  const double fy = (p.y - origin.y) / step.y;
  const double fz = (p.z - origin.z) / step.z;

  const int x0 = std::clamp(static_cast<int>(std::floor(fx)), 0, nx - 2);
  const int y0 = std::clamp(static_cast<int>(std::floor(fy)), 0, ny - 2);
  const int z0 = std::clamp(static_cast<int>(std::floor(fz)), 0, nz - 2);
  const double tx = std::clamp(fx - x0, 0.0, 1.0);
  const double ty = std::clamp(fy - y0, 0.0, 1.0);
  const double tz = std::clamp(fz - z0, 0.0, 1.0);

  auto at = [&](int ix, int iy, int iz) -> double { return static_cast<double>(sdf[idx(ix, iy, iz)]); };
  const double c000 = at(x0, y0, z0), c100 = at(x0 + 1, y0, z0);
  const double c010 = at(x0, y0 + 1, z0), c110 = at(x0 + 1, y0 + 1, z0);
  const double c001 = at(x0, y0, z0 + 1), c101 = at(x0 + 1, y0, z0 + 1);
  const double c011 = at(x0, y0 + 1, z0 + 1), c111 = at(x0 + 1, y0 + 1, z0 + 1);

  const double c00 = c000 * (1.0 - tx) + c100 * tx;
  const double c10 = c010 * (1.0 - tx) + c110 * tx;
  const double c01 = c001 * (1.0 - tx) + c101 * tx;
  const double c11 = c011 * (1.0 - tx) + c111 * tx;
  const double c0 = c00 * (1.0 - ty) + c10 * ty;
  const double c1 = c01 * (1.0 - ty) + c11 * ty;
  double val = c0 * (1.0 - tz) + c1 * tz;

  const double ox = std::max({0.0, origin.x - p.x, p.x - (origin.x + (nx - 1) * step.x)});
  const double oy = std::max({0.0, origin.y - p.y, p.y - (origin.y + (ny - 1) * step.y)});
  const double oz = std::max({0.0, origin.z - p.z, p.z - (origin.z + (nz - 1) * step.z)});
  if (ox > 0 || oy > 0 || oz > 0) val += std::sqrt(ox * ox + oy * oy + oz * oz);
  return val;
}

Vec3 SdfVolume::normal(const Vec3& p) const {
  const double hx = std::max(2.0, step.x * 0.5);
  const double hy = std::max(2.0, step.y * 0.5);
  const double hz = std::max(2.0, step.z * 0.5);
  Vec3 g{
      (eval({p.x + hx, p.y, p.z}) - eval({p.x - hx, p.y, p.z})) / (2.0 * hx),
      (eval({p.x, p.y + hy, p.z}) - eval({p.x, p.y - hy, p.z})) / (2.0 * hy),
      (eval({p.x, p.y, p.z + hz}) - eval({p.x, p.y, p.z - hz})) / (2.0 * hz),
  };
  const double len = length(g);
  return len > 1e-6 ? g * (1.0 / len) : Vec3{0, -1, 0};
}

uint8_t SdfVolume::zoneAt(const Vec3& p) const {
  if (zone.size() != sdf.size() || !valid()) return 0;
  const int ix = std::clamp(static_cast<int>(std::llround((p.x - origin.x) / step.x)), 0, nx - 1);
  const int iy = std::clamp(static_cast<int>(std::llround((p.y - origin.y) / step.y)), 0, ny - 1);
  const int iz = std::clamp(static_cast<int>(std::llround((p.z - origin.z) / step.z)), 0, nz - 1);
  return zone[idx(ix, iy, iz)];
}

SdfVolume buildSdfFromMesh(const std::vector<Vec3>& verts, const std::vector<std::array<int, 3>>& tris, Vec3 step,
                           double padLdu) {
  SdfVolume vol;
  if (verts.empty() || tris.empty()) return vol;

  Box b;
  for (const Vec3& v : verts) expandBox(b, v);
  vol.step = step;
  vol.origin = {
      std::floor((b.min.x - padLdu) / step.x) * step.x,
      std::floor((b.min.y - padLdu) / step.y) * step.y,
      std::floor((b.min.z - padLdu) / step.z) * step.z,
  };
  vol.nx = std::max(4, static_cast<int>(std::ceil((b.max.x + padLdu - vol.origin.x) / step.x)) + 1);
  vol.ny = std::max(4, static_cast<int>(std::ceil((b.max.y + padLdu - vol.origin.y) / step.y)) + 1);
  vol.nz = std::max(4, static_cast<int>(std::ceil((b.max.z + padLdu - vol.origin.z) / step.z)) + 1);
  vol.sdf.assign(static_cast<size_t>(vol.nx) * vol.ny * vol.nz, 1e6f);
  vol.zone.assign(vol.sdf.size(), 0);

  struct TriCache {
    Vec3 a, b, c;
    double minx, maxx, miny, maxy, minz, maxz;
  };
  std::vector<TriCache> tc;
  tc.reserve(tris.size());
  for (const auto& t : tris) {
    if (t[0] < 0 || t[1] < 0 || t[2] < 0 || static_cast<size_t>(t[0]) >= verts.size() ||
        static_cast<size_t>(t[1]) >= verts.size() || static_cast<size_t>(t[2]) >= verts.size())
      continue;
    const Vec3& a = verts[t[0]];
    const Vec3& b0 = verts[t[1]];
    const Vec3& c = verts[t[2]];
    tc.push_back({
        a, b0, c,
        std::min({a.x, b0.x, c.x}), std::max({a.x, b0.x, c.x}),
        std::min({a.y, b0.y, c.y}), std::max({a.y, b0.y, c.y}),
        std::min({a.z, b0.z, c.z}), std::max({a.z, b0.z, c.z}),
    });
  }

  std::vector<double> hitYs;
  hitYs.reserve(16);
  for (int iz = 0; iz < vol.nz; ++iz) {
    const double pz = vol.origin.z + iz * step.z;
    for (int ix = 0; ix < vol.nx; ++ix) {
      const double px = vol.origin.x + ix * step.x;
      hitYs.clear();
      for (const TriCache& t : tc) {
        if (px < t.minx || px > t.maxx || pz < t.minz || pz > t.maxz) continue;
        const double e1x = t.b.x - t.a.x, e1z = t.b.z - t.a.z;
        const double e2x = t.c.x - t.a.x, e2z = t.c.z - t.a.z;
        const double det = e1x * e2z - e1z * e2x;
        if (std::abs(det) < 1e-8) continue;
        const double inv = 1.0 / det;
        const double tx = px - t.a.x, tz = pz - t.a.z;
        const double u = (tx * e2z - tz * e2x) * inv;
        const double v = (e1x * tz - e1z * tx) * inv;
        if (u >= -1e-6 && v >= -1e-6 && u + v <= 1.0 + 1e-6) {
          hitYs.push_back((1.0 - u - v) * t.a.y + u * t.b.y + v * t.c.y);
        }
      }
      std::sort(hitYs.begin(), hitYs.end());
      std::vector<double> uniqHits;
      for (double y : hitYs) {
        if (uniqHits.empty() || std::abs(y - uniqHits.back()) > 0.25) uniqHits.push_back(y);
      }

      for (int iy = 0; iy < vol.ny; ++iy) {
        const double py = vol.origin.y + iy * step.y;
        const Vec3 p{px, py, pz};
        size_t above = 0;
        for (double hy : uniqHits) {
          if (hy < py) ++above;
        }
        const double sign = (above % 2 == 1) ? -1.0 : 1.0;

        double bestSq = 40.0 * 40.0;
        for (const TriCache& t : tc) {
          const double dx = std::max({0.0, t.minx - px, px - t.maxx});
          if (dx * dx >= bestSq) continue;
          const double dy = std::max({0.0, t.miny - py, py - t.maxy});
          if (dx * dx + dy * dy >= bestSq) continue;
          const double dz = std::max({0.0, t.minz - pz, pz - t.maxz});
          if (dx * dx + dy * dy + dz * dz >= bestSq) continue;
          const double d2 = pointTriDistSq(p, t.a, t.b, t.c);
          if (d2 < bestSq) bestSq = d2;
        }
        vol.sdf[vol.idx(ix, iy, iz)] = static_cast<float>(sign * std::sqrt(bestSq));
      }
    }
  }
  return vol;
}

// ═════════════════════════════════════════════════════════════════════════════
// SdfSculptLibrary — Dynamic 250-Part Collector Dictionary + Empirical Atlas Priors
// ═════════════════════════════════════════════════════════════════════════════

struct SdfSculptLibrary::Impl {
  car8::Env& env;
  const car8::ColourTable* colours = nullptr;
  std::vector<PartTemplate> parts;
  std::unordered_map<std::string, size_t> partIndex;
  std::vector<CubicOrient> orients;
  size_t atlasCount = 0;

  Impl(car8::Env& e, const car8::ColourTable* c) : env(e), colours(c), orients(allCubicOrients()) {
    std::vector<PartSpecDef> specs = coreSculptSpecs();
    std::unordered_set<std::string> seen;
    for (const auto& s : specs) seen.insert(s.id);

    // 1. Dynamically expand from 48 core molds -> up to 250+ real collector sculpting molds via part_dict.json!
    const auto pdPath = env.repo / "native" / "data" / "forge" / "part_dict.json";
    if (std::ifstream f(pdPath); f.good()) {
      try {
        json pd = json::parse(f);
        if (pd.contains("parts") && pd["parts"].is_object()) {
          static const std::unordered_set<std::string> kSkinCats = {
              "curved_slope", "inverted_slope", "straight_slope", "wedge_slope",
              "tile",         "grille_tile",    "arch",           "plate",
              "brick",        "detail",
          };
          for (const auto& [pid, info] : pd["parts"].items()) {
            if (seen.count(pid)) continue;
            if (specs.size() >= 256) break;
            const std::string cat = info.value("category", "");
            const std::string title = info.value("title", "");
            const double smooth = info.value("smoothness", 0.0);
            const int sx = info.value("studs_x", 0);
            const int sz = info.value("studs_z", 0);
            const int py = info.value("plates_y", 0);

            if (!kSkinCats.count(cat)) continue;
            if (sx > 8 || sz > 8 || py > 6 || sx <= 0 || sz <= 0) continue;
            // Skip windscreens, tyres, wheels, mudguards, minifigs, stickers, steering, seats
            if (title.find("Windscreen") != std::string::npos || title.find("Tyre") != std::string::npos ||
                title.find("Wheel") != std::string::npos || title.find("Mudguard") != std::string::npos ||
                title.find("Minifig") != std::string::npos || title.find("Steering") != std::string::npos ||
                title.find("Seat") != std::string::npos || title.find("Hinge") != std::string::npos ||
                title.find("Technic") != std::string::npos) {
              continue;
            }
            // Skip bulky plain studded bricks > 2 studs wide (keep curved/sloped/profile/1x bricks)
            if (cat == "brick" && sx >= 2 && sz >= 2 && title.find("Curved") == std::string::npos &&
                title.find("Round") == std::string::npos && title.find("Arch") == std::string::npos &&
                title.find("Profile") == std::string::npos) {
              continue;
            }

            PartSpecDef def;
            def.id = pid;
            def.isInverted = (cat == "inverted_slope" || title.find("Inverted") != std::string::npos);
            def.isSmooth = (smooth >= 0.65 || cat == "curved_slope" || cat == "tile" || cat == "grille_tile");
            def.allowSnot = (sx <= 4 && sz <= 4 && py <= 3);
            def.craftBonus = (cat == "curved_slope" ? 2.7
                              : (cat == "inverted_slope" ? 2.5
                                 : (cat == "wedge_slope" ? 2.4
                                    : (cat == "tile" || cat == "grille_tile" ? 2.0
                                       : (cat == "straight_slope" ? 1.9 : 1.1)))));
            specs.push_back(std::move(def));
            seen.insert(pid);
          }
        }
      } catch (...) {
      }
    }

    // 2. Load Empirical Part-Usage Atlas priors (WHERE / HOW / MOUNT mined from 303 real MOCs!)
    json atlasParts = json::object();
    const auto atlasPath = env.repo / "native" / "data" / "forge" / "part_usage_atlas.json";
    if (std::ifstream af(atlasPath); af.good()) {
      try {
        json aj = json::parse(af);
        if (aj.contains("parts") && aj["parts"].is_object()) atlasParts = std::move(aj["parts"]);
      } catch (...) {
      }
    }
    // Also promote high-craft curved/wedge/slope/tile gems directly from the 852-part Atlas up to 260 molds!
    for (const auto& [pid, ae] : atlasParts.items()) {
      if (specs.size() >= 260) break;
      if (seen.count(pid)) continue;
      if (ae.value("weighted_freq", 0.0) < 25.0) continue;
      const std::string title = ae.value("title", "");
      const bool isSculpt = (title.find("Slope") != std::string::npos || title.find("Wedge") != std::string::npos ||
                             title.find("Tile") != std::string::npos || title.find("Curved") != std::string::npos);
      if (!isSculpt || title.find("Windscreen") != std::string::npos || title.find("Sticker") != std::string::npos) {
        continue;
      }
      PartSpecDef def;
      def.id = pid;
      def.isInverted = (title.find("Inverted") != std::string::npos);
      def.isSmooth = true;
      def.allowSnot = (ae.value("snot_ratio", 0.0) >= 0.15);
      def.craftBonus = (title.find("Curved") != std::string::npos ? 2.6 : 1.8);
      specs.push_back(std::move(def));
      seen.insert(pid);
    }

    // 3. Precompute exact LDraw triangle surface samples & connectors for all 250+ molds!
    parts.reserve(specs.size());
    for (const PartSpecDef& def : specs) {
      const std::string dat = def.id + ".dat";
      auto mesh = env.cache.get(dat);
      if (!mesh) continue;
      auto shape = env.shapes.get(mesh);
      if (!shape || shape->triangles.empty() || shape->bounds.empty()) continue;

      PartTemplate pt;
      pt.id = def.id;
      pt.dat = dat;
      pt.isInverted = def.isInverted;
      pt.allowSnot = def.allowSnot;
      pt.craftBonus = def.craftBonus;
      pt.bounds = shape->bounds;

      const Vec3 center = (pt.bounds.min + pt.bounds.max) * 0.5;
      const Vec3 bsz = pt.bounds.max - pt.bounds.min;
      pt.approxArea = (bsz.x / 20.0) * (bsz.z / 20.0);

      if (auto list = env.db.get(dat)) {
        for (const connect::Connector& cn : *list) {
          if (cn.gender == connect::Gender::Female && std::abs(cn.axis.y) > 0.85) {
            pt.femaleAntiStuds.push_back(cn.start);
          } else if (cn.gender == connect::Gender::Male && cn.axis.y < -0.85) {
            pt.maleTopStuds.push_back(cn.start);
          }
        }
      }
      if (colours && !colours->empty()) {
        if (const auto* s = colours->coloursFor(pt.id)) {
          for (int col : *s) pt.legalColours.insert(col);
        }
      }

      // Attach empirical Part-Usage Atlas priors!
      if (atlasParts.contains(pt.id) && atlasParts[pt.id].is_object()) {
        const auto& ae = atlasParts[pt.id];
        pt.hasAtlasPrior = true;
        pt.snotRatio = ae.value("snot_ratio", 0.0f);
        if (pt.snotRatio >= 0.18f) pt.allowSnot = true;  // Data-driven SNOT unlock!
        if (ae.contains("zone_probs") && ae["zone_probs"].is_object()) {
          for (const auto& [zk, zv] : ae["zone_probs"].items()) {
            const int zi = zoneNameToIndex(zk);
            if (zi >= 0 && zi < 16 && zv.is_number()) pt.zoneProb[static_cast<size_t>(zi)] = zv.get<float>();
          }
        }
        if (ae.contains("orient_global") && ae["orient_global"].is_object()) {
          for (const auto& [ok, ov] : ae["orient_global"].items()) {
            const int oi = orientNameToIndex(ok);
            if (oi >= 0 && oi < 7 && ov.is_number()) pt.orientProb[static_cast<size_t>(oi)] = ov.get<float>();
          }
        }
        ++atlasCount;
      }

      struct TriInfo {
        Vec3 c;
        Vec3 n;
        double area;
      };
      std::vector<TriInfo> outerTris;
      outerTris.reserve(shape->triangles.size() / 3);
      for (size_t i = 0; i + 2 < shape->triangles.size(); i += 3) {
        const auto& a0 = shape->outer[shape->triangles[i + 0]];
        const auto& b0 = shape->outer[shape->triangles[i + 1]];
        const auto& c0 = shape->outer[shape->triangles[i + 2]];
        const Vec3 a{a0.x, a0.y, a0.z}, b{b0.x, b0.y, b0.z}, v2{c0.x, c0.y, c0.z};
        const Vec3 cr = cross(b - a, v2 - a);
        const double area = 0.5 * length(cr);
        if (area < 2.0) continue;
        Vec3 n = cr * (1.0 / (2.0 * area));
        const Vec3 cent = (a + b + v2) * (1.0 / 3.0);
        if (dot(n, cent - center) < 0.0) n = n * -1.0;

        if (!pt.isInverted) {
          if (cent.y > pt.bounds.max.y - 1.5 && n.y > 0.7) continue;
        } else {
          if (cent.y < pt.bounds.min.y + 4.5 && n.y < -0.85) continue;
        }
        outerTris.push_back({cent, n, area});
      }
      std::sort(outerTris.begin(), outerTris.end(), [](const TriInfo& x, const TriInfo& y) { return x.area > y.area; });
      const size_t keep = std::min<size_t>(20, outerTris.size());
      double totalA = 0.0;
      for (size_t i = 0; i < keep; ++i) totalA += outerTris[i].area;
      for (size_t i = 0; i < keep; ++i) {
        pt.surface.push_back({outerTris[i].c, outerTris[i].n, outerTris[i].area / std::max(1.0, totalA)});
      }

      for (double fx : {0.22, 0.78}) {
        for (double fy : {0.25, 0.75}) {
          for (double fz : {0.22, 0.78}) {
            pt.interior.push_back({
                pt.bounds.min.x + fx * bsz.x,
                pt.bounds.min.y + fy * bsz.y,
                pt.bounds.min.z + fz * bsz.z,
            });
          }
        }
      }
      if (!pt.surface.empty()) {
        partIndex[pt.id] = parts.size();
        parts.push_back(std::move(pt));
      }
    }
  }

  bool colourAllowed(const PartTemplate& pt, int colour) const {
    if (!colours || colours->empty() || pt.legalColours.empty()) return true;
    return pt.legalColours.count(colour) > 0;
  }

  double atlasBonus(const PartTemplate& pt, int carZoneIdx, int orientGroup) const {
    if (!pt.hasAtlasPrior) return 0.0;
    double b = 0.0;
    if (carZoneIdx >= 0 && carZoneIdx < 16) {
      b += std::log(static_cast<double>(pt.zoneProb[static_cast<size_t>(carZoneIdx)]) + 0.04) + 1.8;
    }
    int oi = 0;
    if (orientGroup == 0) oi = 0;
    else if (orientGroup == 1) oi = 1;
    else if (orientGroup == 2 || orientGroup == 3) oi = 2;
    else if (orientGroup == 4) oi = 4;
    else if (orientGroup == 5) oi = 5;
    b += 0.65 * (std::log(static_cast<double>(pt.orientProb[static_cast<size_t>(oi)]) + 0.05) + 1.5);
    return b;
  }

  const PartTemplate* findPart(const std::string& id) const {
    auto it = partIndex.find(id);
    return it != partIndex.end() ? &parts[it->second] : nullptr;
  }
};

SdfSculptLibrary::SdfSculptLibrary(car8::Env& env, const car8::ColourTable* colours)
    : impl_(std::make_unique<Impl>(env, colours)) {}

SdfSculptLibrary::~SdfSculptLibrary() = default;

size_t SdfSculptLibrary::partCount() const { return impl_->parts.size(); }
size_t SdfSculptLibrary::atlasPriorCount() const { return impl_->atlasCount; }
size_t SdfSculptLibrary::orientationCount() const { return impl_->orients.size(); }

SdfSculptStats SdfSculptLibrary::sculpt(const SdfVolume& vol, car8::Builder& builder, const SdfSculptOptions& opts,
                                        std::vector<SculptedPiece>* outPlan) const {
  const auto t0 = Clock::now();
  SdfSculptStats stats;
  stats.libraryParts = static_cast<int>(impl_->parts.size());
  stats.atlasPartsLoaded = static_cast<int>(impl_->atlasCount);
  if (!vol.valid()) return stats;

  OccGrid occ(vol);
  for (const car8::Placed& p : builder.pieces()) {
    auto mesh = impl_->env.cache.get(p.part);
    if (!mesh) continue;
    auto sh = impl_->env.shapes.get(mesh);
    if (!sh || sh->bounds.empty()) continue;
    occ.markBox(transformedBox(sh->bounds, p.world), 1);
  }

  auto colourForZone = [&](uint8_t z) -> int {
    switch (z) {
      case 1: return opts.trimColour;
      case 2: return opts.accentColour;
      case 3: return opts.glassColour;
      case 4: return opts.secondaryColour;
      default: return opts.primaryColour;
    }
  };

  struct Seed {
    Vec3 p;
    Vec3 n;
    int targetGroup;
    uint8_t zone;
    double absSdf;
  };
  std::vector<Seed> seeds;
  for (int iy = 1; iy < vol.ny - 1; ++iy) {
    const double wy = vol.origin.y + iy * vol.step.y;
    if (std::abs(std::remainder(wy, 8.0)) > 0.5) continue;
    for (int iz = 1; iz < vol.nz - 1; ++iz) {
      const double wz = vol.origin.z + iz * vol.step.z;
      if (std::abs(std::remainder(wz - 10.0, 20.0)) > 0.5) continue;
      for (int ix = 1; ix < vol.nx - 1; ++ix) {
        const double wx = vol.origin.x + ix * vol.step.x;
        if (opts.mirrorX && wx < -0.5) continue;
        if (std::abs(std::remainder(wx - 10.0, 20.0)) > 0.5) continue;
        if (occ.bits[occ.idx(ix, iy, iz)]) continue;

        const double d = static_cast<double>(vol.sdf[vol.idx(ix, iy, iz)]);
        if (d > 2.0 || d < -opts.shellBandLdu) continue;
        const uint8_t z = vol.zone[vol.idx(ix, iy, iz)];
        if (z == 5) continue;

        const Vec3 p{wx, wy, wz};
        const Vec3 n = vol.normal(p);
        int grp = 0;
        const double ax = std::abs(n.x), ay = std::abs(n.y), az = std::abs(n.z);
        if (ay >= ax && ay >= az) grp = (n.y <= 0.0) ? 0 : 1;
        else if (ax >= az) grp = (n.x >= 0.0) ? 2 : 3;
        else grp = (n.z <= 0.0) ? 4 : 5;
        seeds.push_back({p, n, grp, z, std::abs(d)});
      }
    }
  }

  std::sort(seeds.begin(), seeds.end(), [](const Seed& a, const Seed& b) {
    if (std::abs(a.p.y - b.p.y) > 4.0) return a.p.y < b.p.y;
    return a.absSdf < b.absSdf;
  });

  std::vector<SculptedPiece> selected;
  double sumErr = 0.0, sumNorm = 0.0;

  for (const Seed& s : seeds) {
    const int six = std::clamp(static_cast<int>(std::llround((s.p.x - vol.origin.x) / vol.step.x)), 0, vol.nx - 1);
    const int siy = std::clamp(static_cast<int>(std::llround((s.p.y - vol.origin.y) / vol.step.y)), 0, vol.ny - 1);
    const int siz = std::clamp(static_cast<int>(std::llround((s.p.z - vol.origin.z) / vol.step.z)), 0, vol.nz - 1);
    if (occ.bits[occ.idx(six, siy, siz)]) continue;

    if (s.targetGroup == 1 && !opts.allowInverted) continue;
    if (s.targetGroup >= 2 && !opts.allowSnotFlanks) continue;

    const int wantCol = colourForZone(s.zone);
    double bestScore = -1e9;
    SculptedPiece bestPiece;
    Box bestBox;
    bool found = false;

    for (const PartTemplate& pt : impl_->parts) {
      if (!impl_->colourAllowed(pt, wantCol)) continue;
      if (s.targetGroup == 1 && !pt.isInverted) continue;
      if (s.targetGroup != 1 && pt.isInverted && s.n.y < -0.3) continue;
      if (s.targetGroup >= 2 && !pt.allowSnot) continue;

      const int useOrientGrp = (s.targetGroup == 1 && pt.isInverted) ? 0 : s.targetGroup;
      for (const CubicOrient& co : impl_->orients) {
        if (co.group != useOrientGrp) continue;

        const Box rbox = transformedBox(pt.bounds, {co.r, {0, 0, 0}});
        const Vec3 rsize = rbox.max - rbox.min;
        Vec3 pos = s.p;
        if (useOrientGrp == 0) {
          const int sx = std::max(1, static_cast<int>(std::llround(rsize.x / 20.0)));
          const int sz = std::max(1, static_cast<int>(std::llround(rsize.z / 20.0)));
          pos.x = (sx % 2 == 0) ? std::round(s.p.x / 20.0) * 20.0 : (std::floor(s.p.x / 20.0) * 20.0 + 10.0);
          pos.z = (sz % 2 == 0) ? std::round(s.p.z / 20.0) * 20.0 : (std::floor(s.p.z / 20.0) * 20.0 + 10.0);
          pos.y = std::round((s.p.y - rbox.min.y) / 8.0) * 8.0;
        } else if (useOrientGrp == 2 || useOrientGrp == 3) {
          const double faceOff = (useOrientGrp == 2) ? rbox.max.x : rbox.min.x;
          pos.x = std::round((s.p.x - faceOff) / 4.0) * 4.0;
          const int sz = std::max(1, static_cast<int>(std::llround(rsize.z / 20.0)));
          pos.z = (sz % 2 == 0) ? std::round(s.p.z / 20.0) * 20.0 : (std::floor(s.p.z / 20.0) * 20.0 + 10.0);
          pos.y = std::round(s.p.y / 8.0) * 8.0;
        } else {
          const double faceOff = (useOrientGrp == 5) ? rbox.max.z : rbox.min.z;
          pos.z = std::round((s.p.z - faceOff) / 4.0) * 4.0;
          const int sx = std::max(1, static_cast<int>(std::llround(rsize.x / 20.0)));
          pos.x = (sx % 2 == 0) ? std::round(s.p.x / 20.0) * 20.0 : (std::floor(s.p.x / 20.0) * 20.0 + 10.0);
          pos.y = std::round(s.p.y / 8.0) * 8.0;
        }

        const Xform xf{co.r, pos};
        const Box wbox = transformedBox(pt.bounds, xf);
        if (opts.mirrorX && wbox.min.x < -1.0 && std::abs(wbox.min.x + wbox.max.x) > 2.0) continue;
        if (occ.overlapsBox(wbox)) continue;

        stats.candidatesEvaluated++;

        double sdfErrSq = 0.0, normAlign = 0.0, maxProt = 0.0;
        bool inExclude = false;
        for (const SurfaceSample& sp : pt.surface) {
          const Vec3 wp = xf.t + matMulVec(xf.r, sp.pos);
          if (vol.zoneAt(wp) == 5) {
            inExclude = true;
            break;
          }
          const double d = vol.eval(wp);
          if (d > maxProt) maxProt = d;
          sdfErrSq += sp.weight * (d * d);
          normAlign += sp.weight * dot(matMulVec(xf.r, sp.normal), vol.normal(wp));
        }
        if (inExclude || maxProt > opts.maxProtrusionLdu) continue;

        double interiorPenalty = 0.0;
        for (const Vec3& ip : pt.interior) {
          const double d = vol.eval(xf.t + matMulVec(xf.r, ip));
          if (d > 2.5) interiorPenalty += (d - 2.5) * (d - 2.5);
        }

        const double rmsErr = std::sqrt(sdfErrSq);
        if (rmsErr > 11.0) continue;

        const double aPrior = impl_->atlasBonus(pt, -1, useOrientGrp);
        const double score = normAlign * 6.5 + pt.craftBonus * 1.15 + std::min(3.5, pt.approxArea * 0.45) +
                             opts.atlasPriorWeight * 0.45 * aPrior - rmsErr * 0.85 - maxProt * 0.65 -
                             interiorPenalty * 0.08;
        if (score > bestScore) {
          bestScore = score;
          bestBox = wbox;
          bestPiece.part = pt.id;
          bestPiece.world = xf;
          bestPiece.colour = wantCol;
          bestPiece.orientGroup = useOrientGrp;
          bestPiece.sdfError = rmsErr;
          bestPiece.normalAlign = normAlign;
          bestPiece.atlasPrior = aPrior;
          bestPiece.role = pt.isInverted ? "skin_inverted"
                                         : (useOrientGrp == 0 ? "skin_top"
                                                              : (useOrientGrp <= 3 ? "skin_snot_x" : "skin_snot_z"));
          found = true;
        }
      }
    }

    if (found) {
      occ.markBox(bestBox, 1);
      selected.push_back(bestPiece);
      sumErr += bestPiece.sdfError;
      sumNorm += bestPiece.normalAlign;
      if (opts.mirrorX && bestBox.min.x >= -1.0) {
        Box mbox;
        mbox.min = {-bestBox.max.x, bestBox.min.y, bestBox.min.z};
        mbox.max = {-bestBox.min.x, bestBox.max.y, bestBox.max.z};
        occ.markBox(mbox, 1);
      }
    }
  }

  stats.skinSelected = static_cast<int>(selected.size());
  if (!selected.empty()) {
    stats.meanSdfError = sumErr / selected.size();
    stats.meanNormalAlign = sumNorm / selected.size();
  }

  // Pass 2: Multi-round bottom-up placement + Automated SNOT-Skeleton Backing Router!
  if (opts.commitToBuilder && !selected.empty()) {
    const std::string prevGrp = builder.currentGroup();
    builder.group(opts.group);

    std::vector<SculptedPiece> pending = selected;
    std::sort(pending.begin(), pending.end(), [](const SculptedPiece& a, const SculptedPiece& b) {
      return a.world.t.y > b.world.t.y;  // Bottom-up!
    });

    for (int round = 0; round < 3 && !pending.empty(); ++round) {
      std::vector<SculptedPiece> nextPending;
      int roundPlaced = 0;
      for (const SculptedPiece& sp : pending) {
        const bool centered = std::abs(sp.world.t.x) < 1.0;
        const bool mirrorPair = opts.mirrorX && !centered;
        // Round 0: fast direct attachment; Round 1+: invoke SNOT/riser backing router!
        SdfSculptOptions rOpts = opts;
        if (round == 0) rOpts.routeSnotBacking = false;
        int brAdded = 0;
        if (tryRouteSupportAndPlace(builder, sp, impl_->findPart(sp.part), rOpts, mirrorPair, brAdded)) {
          const int inc = mirrorPair ? 2 : 1;
          stats.skinPlaced += inc;
          stats.bracketsPlaced += brAdded;
          if (sp.orientGroup >= 2) stats.snotSkinPlaced += inc;
          if (sp.role == "skin_inverted") stats.invertedPlaced += inc;
          ++roundPlaced;
        } else {
          nextPending.push_back(sp);
        }
      }
      pending = std::move(nextPending);
      if (roundPlaced == 0 && round >= 1) break;
    }
    builder.group(prevGrp);
  }

  if (outPlan) *outPlan = std::move(selected);
  stats.elapsedMs = static_cast<int>(std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - t0).count());
  return stats;
}

SdfSculptStats SdfSculptLibrary::sculptCarSdf(const CarSdf& carSdf, car8::Builder& builder,
                                              const SdfSculptOptions& opts,
                                              std::vector<SculptedPiece>* outPlan) const {
  const auto t0 = Clock::now();
  SdfSculptStats stats;
  stats.libraryParts = static_cast<int>(impl_->parts.size());
  stats.atlasPartsLoaded = static_cast<int>(impl_->atlasCount);

  Box region = opts.hasRegionBox ? opts.regionBox : carSdf.bounds(false);
  const Vec3 step{10.0, 4.0, 10.0};
  const Vec3 orig{
      std::floor((region.min.x - 20.0) / step.x) * step.x,
      std::floor((region.min.y - 16.0) / step.y) * step.y,
      std::floor((region.min.z - 20.0) / step.z) * step.z,
  };
  const int nx = std::max(4, static_cast<int>(std::ceil((region.max.x + 20.0 - orig.x) / step.x)) + 1);
  const int ny = std::max(4, static_cast<int>(std::ceil((region.max.y + 16.0 - orig.y) / step.y)) + 1);
  const int nz = std::max(4, static_cast<int>(std::ceil((region.max.z + 20.0 - orig.z) / step.z)) + 1);
  OccGrid occ(nx, ny, nz, orig, step);

  for (const car8::Placed& p : builder.pieces()) {
    auto mesh = impl_->env.cache.get(p.part);
    if (!mesh) continue;
    auto sh = impl_->env.shapes.get(mesh);
    if (!sh || sh->bounds.empty()) continue;
    occ.markBox(transformedBox(sh->bounds, p.world), 1);
  }

  auto colourForCarZone = [&](CarZone cz) -> int {
    switch (cz) {
      case CarZone::FrontBumperSplitter:
      case CarZone::RockerSill:
      case CarZone::DiffuserExhaust:
        return opts.trimColour;
      case CarZone::HeadlightBucket:
      case CarZone::RearFasciaTaillight:
        return opts.accentColour;
      case CarZone::WindscreenGlass:
      case CarZone::SideGlass:
        return opts.glassColour;
      case CarZone::RoofCanopy:
      case CarZone::RearDeckWing:
        return opts.secondaryColour;
      default:
        return opts.primaryColour;
    }
  };

  struct Seed {
    Vec3 p;
    Vec3 n;
    int targetGroup;
    CarZone zone;
    double absSdf;
  };
  std::vector<Seed> seeds;
  for (int iy = 1; iy < ny - 1; ++iy) {
    const double wy = orig.y + iy * step.y;
    if (std::abs(std::remainder(wy, 8.0)) > 0.5) continue;
    for (int iz = 1; iz < nz - 1; ++iz) {
      const double wz = orig.z + iz * step.z;
      if (std::abs(std::remainder(wz - 10.0, 20.0)) > 0.5) continue;
      for (int ix = 1; ix < nx - 1; ++ix) {
        const double wx = orig.x + ix * step.x;
        if (opts.mirrorX && wx < -0.5) continue;
        if (std::abs(std::remainder(wx - 10.0, 20.0)) > 0.5) continue;
        if (occ.bits[occ.idx(ix, iy, iz)]) continue;

        const Vec3 p{wx, wy, wz};
        if (opts.hasRegionBox && (wx < region.min.x || wx > region.max.x || wy < region.min.y || wy > region.max.y ||
                                  wz < region.min.z || wz > region.max.z))
          continue;
        if (carSdf.distWheels(p) < 6.0) continue;  // Never sculpt into wheel keep-out wells!

        const CarSdfSample sc = carSdf.evalBody(p);
        if (sc.dist > 2.5 || sc.dist < -opts.shellBandLdu) continue;
        if (!opts.allowedZones.empty() && !opts.allowedZones.count(static_cast<int>(sc.zone))) continue;

        const Vec3 n = carSdf.normalBody(p);
        int grp = 0;
        const double ax = std::abs(n.x), ay = std::abs(n.y), az = std::abs(n.z);
        if (ay >= ax && ay >= az) grp = (n.y <= 0.0) ? 0 : 1;
        else if (ax >= az) grp = (n.x >= 0.0) ? 2 : 3;
        else grp = (n.z <= 0.0) ? 4 : 5;
        seeds.push_back({p, n, grp, sc.zone, std::abs(sc.dist)});
      }
    }
  }

  std::sort(seeds.begin(), seeds.end(), [](const Seed& a, const Seed& b) {
    if (std::abs(a.p.y - b.p.y) > 4.0) return a.p.y < b.p.y;
    return a.absSdf < b.absSdf;
  });

  std::vector<SculptedPiece> selected;
  double sumErr = 0.0, sumNorm = 0.0;

  for (const Seed& s : seeds) {
    const int six = std::clamp(static_cast<int>(std::llround((s.p.x - orig.x) / step.x)), 0, nx - 1);
    const int siy = std::clamp(static_cast<int>(std::llround((s.p.y - orig.y) / step.y)), 0, ny - 1);
    const int siz = std::clamp(static_cast<int>(std::llround((s.p.z - orig.z) / step.z)), 0, nz - 1);
    if (occ.bits[occ.idx(six, siy, siz)]) continue;

    if (s.targetGroup == 1 && !opts.allowInverted) continue;
    if (s.targetGroup >= 2 && !opts.allowSnotFlanks) continue;

    const int wantCol = colourForCarZone(s.zone);
    const int czIdx = static_cast<int>(s.zone);
    double bestScore = -1e9;
    SculptedPiece bestPiece;
    Box bestBox;
    bool found = false;

    for (const PartTemplate& pt : impl_->parts) {
      if (!impl_->colourAllowed(pt, wantCol)) continue;
      if (s.targetGroup == 1 && !pt.isInverted) continue;
      if (s.targetGroup != 1 && pt.isInverted && s.n.y < -0.3) continue;
      if (s.targetGroup >= 2 && !pt.allowSnot) continue;

      const int useOrientGrp = (s.targetGroup == 1 && pt.isInverted) ? 0 : s.targetGroup;
      const double aPrior = impl_->atlasBonus(pt, czIdx, useOrientGrp);

      for (const CubicOrient& co : impl_->orients) {
        if (co.group != useOrientGrp) continue;

        const Box rbox = transformedBox(pt.bounds, {co.r, {0, 0, 0}});
        const Vec3 rsize = rbox.max - rbox.min;
        Vec3 pos = s.p;
        if (useOrientGrp == 0) {
          const int sx = std::max(1, static_cast<int>(std::llround(rsize.x / 20.0)));
          const int sz = std::max(1, static_cast<int>(std::llround(rsize.z / 20.0)));
          pos.x = (sx % 2 == 0) ? std::round(s.p.x / 20.0) * 20.0 : (std::floor(s.p.x / 20.0) * 20.0 + 10.0);
          pos.z = (sz % 2 == 0) ? std::round(s.p.z / 20.0) * 20.0 : (std::floor(s.p.z / 20.0) * 20.0 + 10.0);
          pos.y = std::round((s.p.y - rbox.min.y) / 8.0) * 8.0;
        } else if (useOrientGrp == 2 || useOrientGrp == 3) {
          const double faceOff = (useOrientGrp == 2) ? rbox.max.x : rbox.min.x;
          pos.x = std::round((s.p.x - faceOff) / 4.0) * 4.0;
          const int sz = std::max(1, static_cast<int>(std::llround(rsize.z / 20.0)));
          pos.z = (sz % 2 == 0) ? std::round(s.p.z / 20.0) * 20.0 : (std::floor(s.p.z / 20.0) * 20.0 + 10.0);
          pos.y = std::round(s.p.y / 8.0) * 8.0;
        } else {
          const double faceOff = (useOrientGrp == 5) ? rbox.max.z : rbox.min.z;
          pos.z = std::round((s.p.z - faceOff) / 4.0) * 4.0;
          const int sx = std::max(1, static_cast<int>(std::llround(rsize.x / 20.0)));
          pos.x = (sx % 2 == 0) ? std::round(s.p.x / 20.0) * 20.0 : (std::floor(s.p.x / 20.0) * 20.0 + 10.0);
          pos.y = std::round(s.p.y / 8.0) * 8.0;
        }

        const Xform xf{co.r, pos};
        const Box wbox = transformedBox(pt.bounds, xf);
        if (opts.mirrorX && wbox.min.x < -1.0 && std::abs(wbox.min.x + wbox.max.x) > 2.0) continue;
        if (occ.overlapsBox(wbox)) continue;

        stats.candidatesEvaluated++;

        double sdfErrSq = 0.0, normAlign = 0.0, maxProt = 0.0;
        bool inWheel = false;
        for (const SurfaceSample& sp : pt.surface) {
          const Vec3 wp = xf.t + matMulVec(xf.r, sp.pos);
          if (carSdf.distWheels(wp) < 4.5) {
            inWheel = true;
            break;
          }
          const double d = carSdf.distBody(wp);
          if (d > maxProt) maxProt = d;
          sdfErrSq += sp.weight * (d * d);
          normAlign += sp.weight * dot(matMulVec(xf.r, sp.normal), carSdf.normalBody(wp));
        }
        if (inWheel || maxProt > opts.maxProtrusionLdu) continue;

        double interiorPenalty = 0.0;
        for (const Vec3& ip : pt.interior) {
          const double d = carSdf.distBody(xf.t + matMulVec(xf.r, ip));
          if (d > 2.5) interiorPenalty += (d - 2.5) * (d - 2.5);
        }

        const double rmsErr = std::sqrt(sdfErrSq);
        if (rmsErr > 10.5) continue;

        const double score = normAlign * 6.8 + pt.craftBonus * 1.15 + std::min(3.5, pt.approxArea * 0.45) +
                             opts.atlasPriorWeight * aPrior - rmsErr * 0.90 - maxProt * 0.70 - interiorPenalty * 0.09;
        if (score > bestScore) {
          bestScore = score;
          bestBox = wbox;
          bestPiece.part = pt.id;
          bestPiece.world = xf;
          bestPiece.colour = wantCol;
          bestPiece.orientGroup = useOrientGrp;
          bestPiece.sdfError = rmsErr;
          bestPiece.normalAlign = normAlign;
          bestPiece.atlasPrior = aPrior;
          bestPiece.role = pt.isInverted ? "skin_inverted"
                                         : (useOrientGrp == 0 ? "skin_top"
                                                              : (useOrientGrp <= 3 ? "skin_snot_x" : "skin_snot_z"));
          found = true;
        }
      }
    }

    if (found) {
      occ.markBox(bestBox, 1);
      selected.push_back(bestPiece);
      sumErr += bestPiece.sdfError;
      sumNorm += bestPiece.normalAlign;
      if (opts.mirrorX && bestBox.min.x >= -1.0) {
        Box mbox;
        mbox.min = {-bestBox.max.x, bestBox.min.y, bestBox.min.z};
        mbox.max = {-bestBox.min.x, bestBox.max.y, bestBox.max.z};
        occ.markBox(mbox, 1);
      }
    }
  }

  stats.skinSelected = static_cast<int>(selected.size());
  if (!selected.empty()) {
    stats.meanSdfError = sumErr / selected.size();
    stats.meanNormalAlign = sumNorm / selected.size();
  }

  if (opts.commitToBuilder && !selected.empty()) {
    const std::string prevGrp = builder.currentGroup();
    builder.group(opts.group);

    std::vector<SculptedPiece> pending = selected;
    std::sort(pending.begin(), pending.end(), [](const SculptedPiece& a, const SculptedPiece& b) {
      return a.world.t.y > b.world.t.y;
    });

    for (int round = 0; round < 3 && !pending.empty(); ++round) {
      std::vector<SculptedPiece> nextPending;
      int roundPlaced = 0;
      for (const SculptedPiece& sp : pending) {
        const bool centered = std::abs(sp.world.t.x) < 1.0;
        const bool mirrorPair = opts.mirrorX && !centered;
        SdfSculptOptions rOpts = opts;
        if (round == 0) rOpts.routeSnotBacking = false;
        int brAdded = 0;
        if (tryRouteSupportAndPlace(builder, sp, impl_->findPart(sp.part), rOpts, mirrorPair, brAdded)) {
          const int inc = mirrorPair ? 2 : 1;
          stats.skinPlaced += inc;
          stats.bracketsPlaced += brAdded;
          if (sp.orientGroup >= 2) stats.snotSkinPlaced += inc;
          if (sp.role == "skin_inverted") stats.invertedPlaced += inc;
          ++roundPlaced;
        } else {
          nextPending.push_back(sp);
        }
      }
      pending = std::move(nextPending);
      if (roundPlaced == 0 && round >= 1) break;
    }
    builder.group(prevGrp);
  }

  if (outPlan) *outPlan = std::move(selected);
  stats.elapsedMs = static_cast<int>(std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - t0).count());
  return stats;
}

}  // namespace bm::gen::forge
