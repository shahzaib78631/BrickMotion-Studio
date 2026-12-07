#include "bm/gen/forge/car_sdf.h"

#include <miniz.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <limits>
#include <thread>

namespace bm::gen::forge {
namespace {

using Clock = std::chrono::steady_clock;

inline double clampd(double v, double lo, double hi) { return std::max(lo, std::min(hi, v)); }

inline double smoothstep(double e0, double e1, double x) {
  const double t = clampd((x - e0) / (e1 - e0), 0.0, 1.0);
  return t * t * (3.0 - 2.0 * t);
}

inline double smin(double a, double b, double k) {
  if (k <= 1e-6) return std::min(a, b);
  const double h = std::max(k - std::abs(a - b), 0.0) / k;
  return std::min(a, b) - h * h * k * 0.25;
}

inline double smax(double a, double b, double k) { return -smin(-a, -b, k); }

inline double sdBox3(const Vec3& p, const Vec3& b) {
  const double qx = std::abs(p.x) - b.x;
  const double qy = std::abs(p.y) - b.y;
  const double qz = std::abs(p.z) - b.z;
  const double ox = std::max(qx, 0.0), oy = std::max(qy, 0.0), oz = std::max(qz, 0.0);
  const double out = std::sqrt(ox * ox + oy * oy + oz * oz);
  const double in = std::min(std::max({qx, qy, qz}), 0.0);
  return out + in;
}

inline double sdRoundBox3(const Vec3& p, const Vec3& b, double r) {
  return sdBox3(p, {std::max(0.1, b.x - r), std::max(0.1, b.y - r), std::max(0.1, b.z - r)}) - r;
}

/// Cylinder with axis along X, centered at `c`, radius `r`, half-length `halfLenX`.
inline double sdCylX(const Vec3& p, const Vec3& c, double r, double halfLenX) {
  const double dx = std::abs(p.x - c.x) - halfLenX;
  const double dy = p.y - c.y;
  const double dz = p.z - c.z;
  const double dr = std::sqrt(dy * dy + dz * dz) - r;
  const double ox = std::max(dx, 0.0), orr = std::max(dr, 0.0);
  return std::sqrt(ox * ox + orr * orr) + std::min(std::max(dx, dr), 0.0);
}

/// Smooth 2D rounded rectangle SDF (exact).
inline double sdRoundRect2(double x, double y, double hx, double hy, double r) {
  const double rr = clampd(r, 0.0, std::min(hx, hy) * 0.95);
  const double qx = std::abs(x) - (hx - rr);
  const double qy = std::abs(y) - (hy - rr);
  const double ox = std::max(qx, 0.0), oy = std::max(qy, 0.0);
  return std::sqrt(ox * ox + oy * oy) + std::min(std::max(qx, qy), 0.0) - rr;
}

/// Monotone cubic Hermite interpolation (Fritsch-Carlson) for smooth automotive profiles with ZERO ringing!
template <typename T, typename Getter>
double sampleSpline(const std::vector<T>& pts, double z, Getter getVal) {
  if (pts.empty()) return 0.0;
  if (pts.size() == 1) return getVal(pts[0]);
  if (z <= pts.front().z) return getVal(pts.front());
  if (z >= pts.back().z) return getVal(pts.back());

  size_t i = 0;
  while (i + 1 < pts.size() && pts[i + 1].z < z) ++i;
  const double z0 = pts[i].z;
  const double z1 = pts[i + 1].z;
  const double h = std::max(1e-6, z1 - z0);
  const double t = clampd((z - z0) / h, 0.0, 1.0);
  const double y0 = getVal(pts[i]);
  const double y1 = getVal(pts[i + 1]);
  const double sec = (y1 - y0) / h;

  auto slopeAt = [&](size_t k) -> double {
    if (k == 0) return (getVal(pts[1]) - getVal(pts[0])) / std::max(1e-6, pts[1].z - pts[0].z);
    if (k + 1 >= pts.size())
      return (getVal(pts[k]) - getVal(pts[k - 1])) / std::max(1e-6, pts[k].z - pts[k - 1].z);
    const double dL = (getVal(pts[k]) - getVal(pts[k - 1])) / std::max(1e-6, pts[k].z - pts[k - 1].z);
    const double dR = (getVal(pts[k + 1]) - getVal(pts[k])) / std::max(1e-6, pts[k + 1].z - pts[k].z);
    if (dL * dR <= 0.0) return 0.0;  // local extremum -> flat tangent (prevents overshoot!)
    return 2.0 * dL * dR / (dL + dR);
  };

  double m0 = slopeAt(i);
  double m1 = slopeAt(i + 1);
  // Clamp slopes to Fritsch-Carlson monotonicity cone
  if (std::abs(sec) < 1e-8) {
    m0 = 0.0;
    m1 = 0.0;
  } else {
    const double a = m0 / sec;
    const double b = m1 / sec;
    const double r2 = a * a + b * b;
    if (r2 > 9.0) {
      const double tau = 3.0 / std::sqrt(r2);
      m0 = tau * a * sec;
      m1 = tau * b * sec;
    }
  }

  const double t2 = t * t;
  const double t3 = t2 * t;
  return (2.0 * t3 - 3.0 * t2 + 1.0) * y0 + (t3 - 2.0 * t2 + t) * h * m0 + (-2.0 * t3 + 3.0 * t2) * y1 +
         (t3 - t2) * h * m1;
}

// ═════════════════════════════════════════════════════════════════════════════
// Crisp Built-In 5x7 Pixel Font & 2D Drawing Helpers (Zero External Font Deps)
// ═════════════════════════════════════════════════════════════════════════════

struct ImageBuf {
  int w = 0, h = 0;
  std::vector<uint8_t> rgb;

  ImageBuf(int width, int height, std::array<uint8_t, 3> bg = {245, 247, 250})
      : w(width), h(height), rgb(static_cast<size_t>(width) * height * 3) {
    for (int i = 0; i < w * h; ++i) {
      rgb[static_cast<size_t>(i) * 3 + 0] = bg[0];
      rgb[static_cast<size_t>(i) * 3 + 1] = bg[1];
      rgb[static_cast<size_t>(i) * 3 + 2] = bg[2];
    }
  }

  void setPixel(int x, int y, uint8_t r, uint8_t g, uint8_t b) {
    if (x < 0 || x >= w || y < 0 || y >= h) return;
    const size_t idx = (static_cast<size_t>(y) * w + x) * 3;
    rgb[idx + 0] = r;
    rgb[idx + 1] = g;
    rgb[idx + 2] = b;
  }

  void blendPixel(int x, int y, uint8_t r, uint8_t g, uint8_t b, double alpha) {
    if (x < 0 || x >= w || y < 0 || y >= h) return;
    const size_t idx = (static_cast<size_t>(y) * w + x) * 3;
    const double a = clampd(alpha, 0.0, 1.0);
    rgb[idx + 0] = static_cast<uint8_t>(rgb[idx + 0] * (1.0 - a) + r * a);
    rgb[idx + 1] = static_cast<uint8_t>(rgb[idx + 1] * (1.0 - a) + g * a);
    rgb[idx + 2] = static_cast<uint8_t>(rgb[idx + 2] * (1.0 - a) + b * a);
  }

  void fillRect(int x0, int y0, int x1, int y1, std::array<uint8_t, 3> col) {
    const int cx0 = std::max(0, x0), cy0 = std::max(0, y0);
    const int cx1 = std::min(w, x1), cy1 = std::min(h, y1);
    for (int y = cy0; y < cy1; ++y)
      for (int x = cx0; x < cx1; ++x) setPixel(x, y, col[0], col[1], col[2]);
  }

  void drawHLine(int x0, int x1, int y, std::array<uint8_t, 3> col, double alpha = 1.0) {
    if (y < 0 || y >= h) return;
    for (int x = std::max(0, x0); x <= std::min(w - 1, x1); ++x) blendPixel(x, y, col[0], col[1], col[2], alpha);
  }

  void drawVLine(int x, int y0, int y1, std::array<uint8_t, 3> col, double alpha = 1.0) {
    if (x < 0 || x >= w) return;
    for (int y = std::max(0, y0); y <= std::min(h - 1, y1); ++y) blendPixel(x, y, col[0], col[1], col[2], alpha);
  }

  void drawRectBorder(int x0, int y0, int x1, int y1, std::array<uint8_t, 3> col) {
    drawHLine(x0, x1 - 1, y0, col);
    drawHLine(x0, x1 - 1, y1 - 1, col);
    drawVLine(x0, y0, y1 - 1, col);
    drawVLine(x1 - 1, y0, y1 - 1, col);
  }

  void blit(const ImageBuf& src, int dstX, int dstY) {
    for (int y = 0; y < src.h; ++y) {
      if (dstY + y < 0 || dstY + y >= h) continue;
      for (int x = 0; x < src.w; ++x) {
        if (dstX + x < 0 || dstX + x >= w) continue;
        const size_t si = (static_cast<size_t>(y) * src.w + x) * 3;
        setPixel(dstX + x, dstY + y, src.rgb[si], src.rgb[si + 1], src.rgb[si + 2]);
      }
    }
  }
};

// Minimal 5x7 uppercase/digits/punctuation glyph table (each byte = 5-bit row, 7 rows).
std::array<uint8_t, 7> glyph5x7(char c) {
  if (c >= 'a' && c <= 'z') c = static_cast<char>(c - 'a' + 'A');
  switch (c) {
    case '0': return {0x0E, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0E};
    case '1': return {0x04, 0x0C, 0x04, 0x04, 0x04, 0x04, 0x0E};
    case '2': return {0x0E, 0x11, 0x01, 0x06, 0x08, 0x10, 0x1F};
    case '3': return {0x1F, 0x02, 0x04, 0x02, 0x01, 0x11, 0x0E};
    case '4': return {0x02, 0x06, 0x0A, 0x12, 0x1F, 0x02, 0x02};
    case '5': return {0x1F, 0x10, 0x1E, 0x01, 0x01, 0x11, 0x0E};
    case '6': return {0x06, 0x08, 0x10, 0x1E, 0x11, 0x11, 0x0E};
    case '7': return {0x1F, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08};
    case '8': return {0x0E, 0x11, 0x11, 0x0E, 0x11, 0x11, 0x0E};
    case '9': return {0x0E, 0x11, 0x11, 0x0F, 0x01, 0x02, 0x0C};
    case 'A': return {0x0E, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11};
    case 'B': return {0x1E, 0x11, 0x11, 0x1E, 0x11, 0x11, 0x1E};
    case 'C': return {0x0E, 0x11, 0x10, 0x10, 0x10, 0x11, 0x0E};
    case 'D': return {0x1C, 0x12, 0x11, 0x11, 0x11, 0x12, 0x1C};
    case 'E': return {0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x1F};
    case 'F': return {0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x10};
    case 'G': return {0x0E, 0x11, 0x10, 0x17, 0x11, 0x11, 0x0F};
    case 'H': return {0x11, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11};
    case 'I': return {0x0E, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E};
    case 'J': return {0x07, 0x02, 0x02, 0x02, 0x02, 0x12, 0x0C};
    case 'K': return {0x11, 0x12, 0x14, 0x18, 0x14, 0x12, 0x11};
    case 'L': return {0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x1F};
    case 'M': return {0x11, 0x1B, 0x15, 0x15, 0x11, 0x11, 0x11};
    case 'N': return {0x11, 0x19, 0x15, 0x13, 0x11, 0x11, 0x11};
    case 'O': return {0x0E, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E};
    case 'P': return {0x1E, 0x11, 0x11, 0x1E, 0x10, 0x10, 0x10};
    case 'Q': return {0x0E, 0x11, 0x11, 0x11, 0x15, 0x12, 0x0D};
    case 'R': return {0x1E, 0x11, 0x11, 0x1E, 0x14, 0x12, 0x11};
    case 'S': return {0x0F, 0x10, 0x10, 0x0E, 0x01, 0x01, 0x1E};
    case 'T': return {0x1F, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04};
    case 'U': return {0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E};
    case 'V': return {0x11, 0x11, 0x11, 0x11, 0x11, 0x0A, 0x04};
    case 'W': return {0x11, 0x11, 0x11, 0x15, 0x15, 0x1B, 0x11};
    case 'X': return {0x11, 0x11, 0x0A, 0x04, 0x0A, 0x11, 0x11};
    case 'Y': return {0x11, 0x11, 0x0A, 0x04, 0x04, 0x04, 0x04};
    case 'Z': return {0x1F, 0x01, 0x02, 0x04, 0x08, 0x10, 0x1F};
    case '-': return {0x00, 0x00, 0x00, 0x1F, 0x00, 0x00, 0x00};
    case '+': return {0x00, 0x04, 0x04, 0x1F, 0x04, 0x04, 0x00};
    case '.': return {0x00, 0x00, 0x00, 0x00, 0x00, 0x0C, 0x0C};
    case ':': return {0x00, 0x0C, 0x0C, 0x00, 0x0C, 0x0C, 0x00};
    case '/': return {0x01, 0x01, 0x02, 0x04, 0x08, 0x10, 0x10};
    case '=': return {0x00, 0x00, 0x1F, 0x00, 0x1F, 0x00, 0x00};
    case '|': return {0x04, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04};
    case '(': return {0x02, 0x04, 0x08, 0x08, 0x08, 0x04, 0x02};
    case ')': return {0x08, 0x04, 0x02, 0x02, 0x02, 0x04, 0x08};
    case '%': return {0x19, 0x19, 0x02, 0x04, 0x08, 0x13, 0x13};
    case '_': return {0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x1F};
    case ',': return {0x00, 0x00, 0x00, 0x00, 0x0C, 0x04, 0x08};
    default:  return {0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00};
  }
}

void drawText(ImageBuf& img, int x, int y, const std::string& text, std::array<uint8_t, 3> col, int scale = 1) {
  int cx = x;
  for (char ch : text) {
    const auto g = glyph5x7(ch);
    for (int row = 0; row < 7; ++row) {
      for (int bit = 0; bit < 5; ++bit) {
        if ((g[static_cast<size_t>(row)] >> (4 - bit)) & 1) {
          for (int sy = 0; sy < scale; ++sy)
            for (int sx = 0; sx < scale; ++sx)
              img.setPixel(cx + bit * scale + sx, y + row * scale + sy, col[0], col[1], col[2]);
        }
      }
    }
    cx += 6 * scale;
  }
}

bool writePng(const std::filesystem::path& path, const ImageBuf& img) {
  if (path.has_parent_path()) std::filesystem::create_directories(path.parent_path());
  size_t pngLen = 0;
  void* pngData = tdefl_write_image_to_png_file_in_memory(img.rgb.data(), img.w, img.h, 3, &pngLen);
  if (!pngData || pngLen == 0) return false;
  std::ofstream out(path, std::ios::binary);
  if (!out) {
    mz_free(pngData);
    return false;
  }
  out.write(static_cast<const char*>(pngData), static_cast<std::streamsize>(pngLen));
  mz_free(pngData);
  return out.good();
}

/// Exact ray-AABB intersection (slab test). Returns false if ray misses box.
bool intersectBox(const Vec3& ro, const Vec3& rd, const Box& b, double& tMinOut, double& tMaxOut) {
  double tmin = 0.0;
  double tmax = 1e6;
  const double roA[3] = {ro.x, ro.y, ro.z};
  const double rdA[3] = {rd.x, rd.y, rd.z};
  const double bmin[3] = {b.min.x, b.min.y, b.min.z};
  const double bmax[3] = {b.max.x, b.max.y, b.max.z};
  for (int i = 0; i < 3; ++i) {
    if (std::abs(rdA[i]) < 1e-9) {
      if (roA[i] < bmin[i] || roA[i] > bmax[i]) return false;
    } else {
      const double inv = 1.0 / rdA[i];
      double t1 = (bmin[i] - roA[i]) * inv;
      double t2 = (bmax[i] - roA[i]) * inv;
      if (t1 > t2) std::swap(t1, t2);
      tmin = std::max(tmin, t1);
      tmax = std::min(tmax, t2);
      if (tmin > tmax) return false;
    }
  }
  tMinOut = tmin;
  tMaxOut = tmax;
  return true;
}

}  // namespace

// ═════════════════════════════════════════════════════════════════════════════
// Semantic Zones & Palette
// ═════════════════════════════════════════════════════════════════════════════

const char* carZoneName(CarZone z) {
  switch (z) {
    case CarZone::ChassisUnderbody: return "chassis";
    case CarZone::FrontBumperSplitter: return "front_bumper";
    case CarZone::HeadlightBucket: return "headlights";
    case CarZone::FrontFenderArch: return "front_fender";
    case CarZone::HoodBonnet: return "hood";
    case CarZone::DoorFlank: return "door_flank";
    case CarZone::RockerSill: return "rocker_sill";
    case CarZone::WindscreenGlass: return "windscreen";
    case CarZone::APillarMirror: return "a_pillar";
    case CarZone::RoofCanopy: return "roof_canopy";
    case CarZone::CPillarSail: return "c_pillar_sail";
    case CarZone::SideGlass: return "side_glass";
    case CarZone::RearQuarterArch: return "rear_quarter";
    case CarZone::RearDeckWing: return "rear_deck_wing";
    case CarZone::RearFasciaTaillight: return "rear_fascia";
    case CarZone::DiffuserExhaust: return "diffuser";
    case CarZone::WheelTyre: return "wheels";
  }
  return "unknown";
}

std::array<uint8_t, 3> carZoneColor(CarZone z) {
  switch (z) {
    case CarZone::ChassisUnderbody:    return {70, 76, 86};
    case CarZone::FrontBumperSplitter: return {230, 82, 62};   // Coral Red
    case CarZone::HeadlightBucket:     return {250, 224, 92};  // Bright Amber/Yellow
    case CarZone::FrontFenderArch:     return {242, 148, 44};  // Warm Orange
    case CarZone::HoodBonnet:          return {66, 178, 102};  // Emerald Green
    case CarZone::DoorFlank:           return {52, 146, 232};  // Cobalt Blue
    case CarZone::RockerSill:          return {54, 198, 204};  // Teal
    case CarZone::WindscreenGlass:     return {142, 212, 248}; // Ice Sky
    case CarZone::APillarMirror:       return {236, 94, 172};  // Magenta
    case CarZone::RoofCanopy:          return {154, 98, 232};  // Royal Violet
    case CarZone::CPillarSail:         return {198, 128, 246}; // Lavender
    case CarZone::SideGlass:           return {108, 186, 228}; // Steel Sky
    case CarZone::RearQuarterArch:     return {232, 188, 56};  // Gold
    case CarZone::RearDeckWing:        return {114, 212, 74};  // Lime
    case CarZone::RearFasciaTaillight: return {214, 48, 72};   // Crimson
    case CarZone::DiffuserExhaust:     return {110, 118, 134}; // Slate
    case CarZone::WheelTyre:           return {44, 46, 52};    // Rubber Charcoal
  }
  return {160, 160, 160};
}

// ═════════════════════════════════════════════════════════════════════════════
// Automotive Presets (Verified 16w Collector Proportions!)
// ═════════════════════════════════════════════════════════════════════════════

CarSdfParams CarSdfParams::presetTouringGt16w() {
  // 16-stud Collector Touring / Muscle Fastback GT (Big Cossie / Modern GT benchmark):
  //   38.0L x 16.0w x 9.75H | H/W = 0.73 | L/W = 2.38 | WB = 23.0 studs
  //   Fender crowns (-102/-112 LDU) wrap smoothly 18..28 LDU ABOVE wheel-arch bore crowns (-84 LDU)!
  CarSdfParams p;
  p.name = "touring_gt_16w";
  p.archetype = "touring_gt";
  p.zFront = -380.0;
  p.zRear = 380.0;
  p.zFrontAxle = -230.0;
  p.zRearAxle = 230.0;
  p.axleY = -22.0;
  p.tyreRadius = 54.0;
  p.tyreWidth = 55.0;
  p.halfTrackCenterX = 130.0;
  p.archClearance = 8.0;
  p.archFlareBulge = 6.0;
  p.archFlareWidth = 20.0;

  p.bodyStations = {
      //   z      halfW  yBot  yBelt  yCtr  rockerTuck  shoulderRound
      {-380.0, 134.0,   5.0,  -52.0,  -48.0,   6.0, 11.0},  // Sleek tapered GT nose & chin splitter
      {-348.0, 155.0,   2.0,  -80.0,  -74.0,   8.0, 14.0},  // Front corner wrap & headlamp hood drop
      {-290.0, 162.0,   0.0,  -98.0,  -90.0,  10.0, 15.0},  // Leading front fender shoulder
      {-230.0, 164.0,   0.0, -104.0,  -95.0,  10.0, 15.0},  // Front axle peak (20 LDU over -84 arch bore!)
      {-150.0, 160.0,   0.0, -102.0,  -97.0,  12.0, 14.0},  // Cowl / A-pillar transition
      { -50.0, 158.0,   0.0, -101.0,  -98.0,  13.0, 13.0},  // Taut coke-bottle door waist
      {  65.0, 160.0,   0.0, -104.0, -100.0,  12.0, 14.0},  // Door trailing edge / rising haunch
      { 155.0, 166.0,   0.0, -110.0, -104.0,  10.0, 15.0},  // Muscular rear quarter swell
      { 230.0, 166.0,  -2.0, -112.0, -106.0,  10.0, 15.0},  // Rear axle peak (28 LDU over -84 arch bore!)
      { 315.0, 160.0,  -8.0, -108.0, -104.0,   9.0, 13.0},  // Rear deck & diffuser kick-up
      { 380.0, 144.0, -16.0, -102.0,  -98.0,   8.0, 11.0},  // Clean Kamm tail / recessed fascia
  };

  p.canopyStations = {
      //   z     halfWBase  halfWTop  yRoof   crownDrop
      {-120.0,   136.0,    122.0,   -102.0,   4.0},  // Windscreen cowl base
      { -78.0,   136.0,    118.0,   -156.0,   7.0},  // Mid raked windscreen
      { -34.0,   136.0,    115.0,   -196.0,   9.0},  // Windscreen header / front roof rail
      {  20.0,   136.0,    114.0,   -202.0,  10.0},  // Roof peak (H = 234 LDU -> H/W = 0.731!)
      {  95.0,   134.0,    112.0,   -198.0,   9.0},  // Rear roof header / B-C transition
      { 178.0,   132.0,    106.0,   -166.0,   8.0},  // Fastback mid-sail / C-pillar sweep
      { 255.0,   128.0,     98.0,   -128.0,   6.0},  // Lower fastback deck merge
      { 305.0,   122.0,     92.0,   -108.0,   4.0},  // Seamless flush tail merge
  };

  p.powerDomeHalfW = 54.0;
  p.powerDomeHeight = 7.0;
  p.powerDomeZ0 = -315.0;
  p.powerDomeZ1 = -125.0;

  p.doorScallopDepth = 5.0;
  p.doorScallopZ0 = -130.0;
  p.doorScallopZ1 = 120.0;
  p.sideIntakeDepth = 0.0;

  p.grilleHalfW = 94.0;
  p.grilleYTop = -52.0;
  p.grilleYBot = -10.0;
  p.grilleDepth = 15.0;

  p.headlightX0 = 84.0;
  p.headlightX1 = 148.0;
  p.headlightYTop = -84.0;
  p.headlightYBot = -54.0;
  p.headlightDepth = 13.0;

  p.taillightHalfW = 140.0;
  p.taillightYTop = -92.0;
  p.taillightYBot = -62.0;
  p.taillightDepth = 14.0;

  p.diffuserHalfW = 108.0;
  p.diffuserYTop = -24.0;
  p.diffuserDepth = 24.0;

  p.hasWing = true;
  p.wingZ0 = 336.0;
  p.wingZ1 = 378.0;
  p.wingY = -128.0;
  p.wingThickness = 7.0;
  p.wingHalfW = 146.0;
  p.wingPedestals = true;
  p.flyingButtresses = false;
  p.canopyBlend = 12.0;
  p.flareBlend = 10.0;
  return p;
}

CarSdfParams CarSdfParams::presetMidSupercar16w() {
  // 16-stud Unique Original Mid-Engine Exotic Supercar (Cab-Forward Wedge + Side Air Scoops + Buttresses):
  //   39.0L x 16.8w x 8.75H | H/W = 0.63 | L/W = 2.32 | WB = 24.0 studs
  //   Dramatic low front hood valley (-82 LDU) flanked by muscular high front fenders (-100 LDU over -84 arch)!
  CarSdfParams p;
  p.name = "mid_supercar_16w";
  p.archetype = "mid_supercar";
  p.zFront = -390.0;
  p.zRear = 390.0;
  p.zFrontAxle = -235.0;
  p.zRearAxle = 245.0;
  p.axleY = -22.0;
  p.tyreRadius = 54.0;
  p.tyreWidth = 55.0;
  p.halfTrackCenterX = 132.0;
  p.archClearance = 8.0;
  p.archFlareBulge = 8.0;
  p.archFlareWidth = 22.0;

  p.bodyStations = {
      //   z      halfW  yBot  yBelt  yCtr  rockerTuck  shoulderRound
      {-390.0, 128.0,   6.0,  -48.0,  -44.0,   4.0, 10.0},  // Razor-low exotic splitter & nose cone
      {-350.0, 156.0,   4.0,  -76.0,  -64.0,   7.0, 14.0},  // Swept exotic nose corners
      {-295.0, 165.0,   2.0,  -95.0,  -78.0,  10.0, 16.0},  // Rising front fender humps + low frunk valley!
      {-235.0, 168.0,   2.0, -100.0,  -82.0,  11.0, 16.0},  // Front axle peak (16 LDU over -84 arch bore!)
      {-155.0, 160.0,   2.0,  -94.0,  -84.0,  14.0, 15.0},  // Pinched cab-forward waist
      { -55.0, 156.0,   2.0,  -94.0,  -88.0,  15.0, 14.0},  // Sculpted door waist leading into side intake
      {  55.0, 164.0,   2.0, -102.0,  -96.0,  13.0, 15.0},  // Side air scoop flare-out!
      { 155.0, 170.0,   0.0, -112.0, -104.0,  10.0, 16.0},  // Broad mid-engine rear haunch
      { 245.0, 170.0,  -4.0, -116.0, -108.0,   9.0, 16.0},  // Rear axle peak (32 LDU over -84 arch bore!)
      { 330.0, 162.0, -12.0, -110.0, -104.0,   8.0, 13.0},  // Tapered aero rear deck & tall diffuser
      { 390.0, 146.0, -22.0, -102.0,  -96.0,   7.0, 10.0},  // Venturi rear fascia
  };

  p.canopyStations = {
      //   z     halfWBase  halfWTop  yRoof   crownDrop
      {-165.0,   134.0,    118.0,    -86.0,   4.0},  // Cab-forward windscreen base
      {-112.0,   134.0,    115.0,   -136.0,   8.0},  // Steeply raked exotic glass (~40 deg)
      { -55.0,   132.0,    110.0,   -174.0,  10.0},  // Windscreen header
      {  10.0,   130.0,    108.0,   -178.0,  10.0},  // Low exotic teardrop roof peak (H = 210 -> H/W = 0.62!)
      {  80.0,   126.0,    102.0,   -172.0,   9.0},  // Canopy rear trailing edge / buttress start
      { 165.0,   124.0,     96.0,   -144.0,   7.0},  // Flying buttress mid-span
      { 245.0,   120.0,     90.0,   -120.0,   5.0},  // Buttress rear touchdown
      { 295.0,   116.0,     86.0,   -110.0,   4.0},  // Flush engine-deck merge
  };

  p.powerDomeHalfW = 0.0;
  p.powerDomeHeight = 0.0;

  p.doorScallopDepth = 7.0;
  p.doorScallopZ0 = -125.0;
  p.doorScallopZ1 = 50.0;

  // Deep mid-engine side air intake coves!
  p.sideIntakeDepth = 20.0;
  p.sideIntakeZ0 = 45.0;
  p.sideIntakeZ1 = 165.0;
  p.sideIntakeYMin = -92.0;
  p.sideIntakeYMax = -28.0;

  p.grilleHalfW = 104.0;
  p.grilleYTop = -38.0;
  p.grilleYBot = -4.0;
  p.grilleDepth = 18.0;

  p.headlightX0 = 88.0;
  p.headlightX1 = 148.0;
  p.headlightYTop = -76.0;
  p.headlightYBot = -46.0;
  p.headlightDepth = 14.0;

  p.taillightHalfW = 142.0;
  p.taillightYTop = -94.0;
  p.taillightYBot = -68.0;
  p.taillightDepth = 16.0;

  p.diffuserHalfW = 116.0;
  p.diffuserYTop = -28.0;
  p.diffuserDepth = 30.0;

  p.hasWing = true;
  p.wingZ0 = 334.0;
  p.wingZ1 = 382.0;
  p.wingY = -138.0;
  p.wingThickness = 7.0;
  p.wingHalfW = 154.0;
  p.wingPedestals = true;

  p.flyingButtresses = true;
  p.engineBayZ0 = 85.0;
  p.engineBayZ1 = 278.0;
  p.engineBayHalfW = 72.0;
  p.engineBayDepth = 26.0;

  p.canopyBlend = 14.0;
  p.flareBlend = 11.0;
  return p;
}

CarSdfParams CarSdfParams::presetSpeedChamp8w(const std::string& style) {
  // 8-stud Collector Speed Champions scale (`3700` + `3749` + `18976` + `18977` 60-LDU tyre + `18974` 4x2.5x2.333 mudguard!):
  //   Ground plane y = 0.0 | axleY = -30.0 | tyreRadius = 30.0 | tyreWidth = 28.0 | halfTrack = 76.0 LDU (±3.8s, outer 90 LDU!)
  //   `18974` mudguard outer lip sits flush at ±89.8 LDU (±4.49s), y=[-76..-16] LDU (`2..9.5p`)!
  CarSdfParams p;
  const std::string st = style.empty() ? "supercar" : style;
  p.name = "speed_champ_8w_" + st;
  p.archetype = st;
  p.zFront = -200.0;
  p.zRear = 200.0;
  p.zFrontAxle = -120.0;
  p.zRearAxle = 120.0;
  p.axleY = -30.0;
  p.tyreRadius = 30.0;
  p.tyreWidth = 28.0;
  p.halfTrackCenterX = 76.0;
  p.archClearance = 4.0;
  p.archFlareBulge = 3.0;
  p.archFlareWidth = 10.0;

  // Style-specific authentic silhouettes!
  const bool isMuscle = (st == "muscle" || st == "gt_coupe" || st == "jdm");
  const bool isRally = (st == "rally" || st == "wagon");
  const bool isWedge = (st == "wedge_80s" || st == "lemans");
  const bool isSuper = (!isMuscle && !isRally && !isWedge);

  const double noseY = isWedge ? -44.0 : (isSuper ? -48.0 : (isRally ? -56.0 : -52.0));
  const double hoodY = isWedge ? -66.0 : (isSuper ? -68.0 : (isRally ? -74.0 : -72.0));
  const double beltY = isSuper ? -74.0 : (isWedge ? -72.0 : (isRally ? -78.0 : -76.0));
  const double rearY = isSuper ? -80.0 : (isWedge ? -78.0 : (isRally ? -82.0 : -78.0));
  const double roofY = isWedge ? -108.0 : (isSuper ? -112.0 : (isRally ? -126.0 : -118.0));
  const double halfW = isSuper ? 90.0 : (isWedge ? 90.0 : 88.0);
  const double zCowl = (isSuper || isWedge) ? -72.0 : (isRally ? -56.0 : -52.0);
  const double zHdr = zCowl + 48.0;
  const double zRoofEnd = isRally ? 92.0 : (isMuscle ? 72.0 : 54.0);
  const double zCanopyEnd = isRally ? 156.0 : (isSuper ? 148.0 : 152.0);

  p.bodyStations = {
      //   z      halfW          yBot    yBelt         yCtr          rockerTuck  shoulderRound
      {-200.0, halfW - 10.0,  -16.0, noseY,        noseY + 2.0,  3.0,        6.0},
      {-172.0, halfW - 2.0,   -16.0, hoodY + 8.0,  hoodY + 10.0, 4.0,        8.0},
      {-120.0, halfW,         -16.0, beltY,        hoodY + 4.0,  5.0,        8.0},
      { -60.0, halfW - 2.0,   -16.0, beltY + 2.0,  beltY + 4.0,  6.0,        7.0},
      {   0.0, halfW - 2.0,   -16.0, beltY + 1.0,  beltY + 3.0,  6.0,        7.0},
      {  65.0, halfW,         -16.0, rearY + 3.0,  rearY + 5.0,  5.0,        8.0},
      { 120.0, halfW + 1.0,   -16.0, rearY,        rearY + 3.0,  5.0,        8.0},
      { 170.0, halfW - 2.0,   -20.0, rearY + 2.0,  rearY + 4.0,  4.0,        7.0},
      { 200.0, halfW - 8.0,   -24.0, rearY + 8.0,  rearY + 10.0, 3.0,        6.0},
  };

  p.canopyStations = {
      //   z           halfWBase  halfWTop  yRoof         crownDrop
      {zCowl,          64.0,      60.0,     beltY + 2.0,  2.5},
      {0.5*(zCowl+zHdr), 64.0,    58.0,     0.5*(beltY+roofY), 4.0},
      {zHdr,           64.0,      58.0,     roofY + 2.0,  4.5},
      {0.5*(zHdr+zRoofEnd), 64.0, 58.0,     roofY,        5.0},
      {zRoofEnd,       64.0,      56.0,     roofY + 2.0,  4.5},
      {0.5*(zRoofEnd+zCanopyEnd), 62.0, 52.0, 0.5*(roofY+rearY), 3.5},
      {zCanopyEnd,     60.0,      48.0,     rearY + 2.0,  2.5},
  };

  p.powerDomeHalfW = isMuscle ? 26.0 : 0.0;
  p.powerDomeHeight = isMuscle ? 4.5 : 0.0;
  p.powerDomeZ0 = -165.0;
  p.powerDomeZ1 = zCowl;

  p.doorScallopDepth = isSuper ? 4.0 : 2.0;
  p.doorScallopZ0 = -60.0;
  p.doorScallopZ1 = 60.0;

  p.sideIntakeDepth = (isSuper || isWedge) ? 9.0 : 0.0;
  p.sideIntakeZ0 = 25.0;
  p.sideIntakeZ1 = 80.0;
  p.sideIntakeYMin = -62.0;
  p.sideIntakeYMax = -26.0;

  p.grilleHalfW = 48.0;
  p.grilleYTop = noseY + 8.0;
  p.grilleYBot = -20.0;
  p.grilleDepth = 7.0;

  p.headlightX0 = 46.0;
  p.headlightX1 = halfW - 6.0;
  p.headlightYTop = noseY - 4.0;
  p.headlightYBot = noseY + 12.0;
  p.headlightDepth = 6.0;

  p.taillightHalfW = halfW - 10.0;
  p.taillightYTop = rearY + 6.0;
  p.taillightYBot = rearY + 22.0;
  p.taillightDepth = 7.0;

  p.diffuserHalfW = 56.0;
  p.diffuserYTop = -28.0;
  p.diffuserDepth = 12.0;

  p.hasWing = (isSuper || isWedge || isRally || st == "jdm");
  p.wingZ0 = 174.0;
  p.wingZ1 = 198.0;
  p.wingY = rearY - (isWedge ? 20.0 : 14.0);
  p.wingThickness = 4.5;
  p.wingHalfW = halfW - 4.0;
  p.wingPedestals = true;

  p.flyingButtresses = isSuper;
  p.engineBayZ0 = zRoofEnd + 6.0;
  p.engineBayZ1 = 154.0;
  p.engineBayHalfW = 36.0;
  p.engineBayDepth = 12.0;

  p.canopyBlend = 6.0;
  p.flareBlend = 5.0;
  return p;
}

CarSdfParams CarSdfParams::fromDnaJson(const nlohmann::json& dna, const std::string& targetScale) {
  std::string genre = "supercar";
  if (dna.contains("genres") && dna["genres"].is_array() && !dna["genres"].empty() && dna["genres"][0].is_string()) {
    genre = dna["genres"][0].get<std::string>();
  }
  const bool use16w = (targetScale == "16w" || targetScale == "icons");
  CarSdfParams p = use16w
      ? ((genre == "supercar" || genre == "lemans" || genre == "wedge_80s") ? presetMidSupercar16w()
                                                                            : presetTouringGt16w())
      : presetSpeedChamp8w(genre);

  if (dna.contains("label") && dna["label"].is_string()) {
    p.name = dna["label"].get<std::string>();
  } else if (dna.contains("id") && dna["id"].is_string()) {
    p.name = dna["id"].get<std::string>();
  }
  p.archetype = genre;

  if (dna.contains("car8_mapping") && dna["car8_mapping"].is_object()) {
    const std::string wing = dna["car8_mapping"].value("wing", "gt");
    p.hasWing = (wing != "none" && wing != "stock");
  }

  // Modulate longitudinal profile smoothly using the real MOC's empirical dimensions & envelopes!
  if (!use16w && dna.contains("dimensions") && dna["dimensions"].is_object()) {
    const auto& d = dna["dimensions"];
    const double lw = clampd(d.value("aspect_lw", 2.25), 2.05, 2.55);
    const double halfL = std::round((lw * 88.0) / 20.0) * 20.0;  // Stud-aligned half-length (180..220 LDU)
    const double scaleZ = halfL / 200.0;
    const double cabFrac = clampd(d.value("cabin_center_frac", 0.50), 0.38, 0.62);
    const double cabShiftZ = (cabFrac - 0.50) * 80.0;
    const double tumble = clampd(d.value("tumblehome", 0.78), 0.65, 0.90);

    p.zFront = -halfL;
    p.zRear = halfL;
    p.zFrontAxle = -std::round((halfL * 0.60) / 20.0) * 20.0;
    p.zRearAxle = std::round((halfL * 0.60) / 20.0) * 20.0;
    for (auto& bs : p.bodyStations) {
      bs.z *= scaleZ;
    }
    for (auto& cs : p.canopyStations) {
      cs.z = cs.z * scaleZ + cabShiftZ;
      cs.halfWTop = clampd(88.0 * tumble * 0.88, 56.0, 64.0);
    }
    p.wingZ0 = p.zRear - 26.0;
    p.wingZ1 = p.zRear - 2.0;

    // Blend subtle empirical height & width modulation from the real MOC's 16-bin side/plan envelopes!
    if (dna.contains("envelopes") && dna["envelopes"].is_object()) {
      const auto& env = dna["envelopes"];
      if (env.contains("side_profile") && env["side_profile"].is_array() && env["side_profile"].size() >= 8) {
        const auto& sp = env["side_profile"];
        const size_t n = sp.size();
        const double frontAvg = 0.5 * (sp[0].get<double>() + sp[1].get<double>());
        const double rearAvg = 0.5 * (sp[n - 1].get<double>() + sp[n - 2].get<double>());
        const double hoodAdj = clampd((frontAvg - 0.45) * 24.0, -8.0, 10.0);
        const double tailAdj = clampd((rearAvg - 0.55) * 24.0, -8.0, 10.0);
        if (p.bodyStations.size() >= 9) {
          p.bodyStations[0].yBelt -= hoodAdj * 0.6;
          p.bodyStations[1].yBelt -= hoodAdj * 0.5;
          p.bodyStations[7].yBelt -= tailAdj * 0.5;
          p.bodyStations[8].yBelt -= tailAdj * 0.6;
        }
      }
      if (env.contains("plan_profile") && env["plan_profile"].is_array() && env["plan_profile"].size() >= 8) {
        const auto& pp = env["plan_profile"];
        const size_t n = pp.size();
        const double waistRatio = clampd(pp[n / 2].get<double>(), 0.82, 1.0);
        if (p.bodyStations.size() >= 9) {
          p.bodyStations[4].halfW = clampd(82.0 * waistRatio, 74.0, 84.0);
        }
      }
    }
  }
  return p;
}

CarSdfParams CarSdfParams::presetByName(const std::string& presetName) {
  if (presetName == "mid_supercar_16w" || presetName == "supercar" || presetName == "mid_supercar") {
    return presetMidSupercar16w();
  }
  if (presetName.rfind("speed_champ_8w", 0) == 0 || presetName == "8w" || presetName == "sc8w") {
    std::string style = "supercar";
    if (presetName.size() > 15 && presetName[14] == '_') style = presetName.substr(15);
    return presetSpeedChamp8w(style);
  }
  return presetTouringGt16w();
}

CarSdfParams CarSdfParams::fromJson(const nlohmann::json& j) {
  if (j.contains("dna") && j["dna"].is_object()) {
    return fromDnaJson(j["dna"], j.value("scale", "8w"));
  }
  CarSdfParams p = presetByName(j.value("preset", j.value("archetype", "touring_gt_16w")));
  if (j.contains("name") && j["name"].is_string()) p.name = j["name"].get<std::string>();
  if (j.contains("archetype") && j["archetype"].is_string()) p.archetype = j["archetype"].get<std::string>();

  auto rd = [&](const char* k, double& dst) {
    if (j.contains(k) && j[k].is_number()) dst = j[k].get<double>();
  };
  auto rb = [&](const char* k, bool& dst) {
    if (j.contains(k) && j[k].is_boolean()) dst = j[k].get<bool>();
  };

  rd("z_front", p.zFront);
  rd("z_rear", p.zRear);
  rd("z_front_axle", p.zFrontAxle);
  rd("z_rear_axle", p.zRearAxle);
  rd("axle_y", p.axleY);
  rd("tyre_radius", p.tyreRadius);
  rd("tyre_width", p.tyreWidth);
  rd("half_track_center_x", p.halfTrackCenterX);
  rd("arch_clearance", p.archClearance);
  rd("arch_flare_bulge", p.archFlareBulge);
  rd("arch_flare_width", p.archFlareWidth);

  rd("power_dome_half_w", p.powerDomeHalfW);
  rd("power_dome_height", p.powerDomeHeight);
  rd("door_scallop_depth", p.doorScallopDepth);
  rd("side_intake_depth", p.sideIntakeDepth);
  rd("grille_half_w", p.grilleHalfW);
  rd("grille_depth", p.grilleDepth);
  rd("headlight_depth", p.headlightDepth);
  rd("taillight_depth", p.taillightDepth);
  rd("diffuser_depth", p.diffuserDepth);

  rb("has_wing", p.hasWing);
  rd("wing_y", p.wingY);
  rd("wing_half_w", p.wingHalfW);
  rb("wing_pedestals", p.wingPedestals);
  rb("flying_buttresses", p.flyingButtresses);
  rd("canopy_blend", p.canopyBlend);
  rd("flare_blend", p.flareBlend);

  if (j.contains("body_stations") && j["body_stations"].is_array() && j["body_stations"].size() >= 2) {
    p.bodyStations.clear();
    for (const auto& s : j["body_stations"]) {
      ProfileStation st;
      st.z = s.value("z", 0.0);
      st.halfW = s.value("half_w", 160.0);
      st.yBottom = s.value("y_bottom", 0.0);
      st.yBelt = s.value("y_belt", -100.0);
      st.yCenter = s.value("y_center", st.yBelt + 4.0);
      st.rockerTuck = s.value("rocker_tuck", 10.0);
      st.shoulderRound = s.value("shoulder_round", 14.0);
      p.bodyStations.push_back(st);
    }
    std::sort(p.bodyStations.begin(), p.bodyStations.end(),
              [](const ProfileStation& a, const ProfileStation& b) { return a.z < b.z; });
    p.zFront = p.bodyStations.front().z;
    p.zRear = p.bodyStations.back().z;
  }

  if (j.contains("canopy_stations") && j["canopy_stations"].is_array() && j["canopy_stations"].size() >= 2) {
    p.canopyStations.clear();
    for (const auto& s : j["canopy_stations"]) {
      CanopyStation st;
      st.z = s.value("z", 0.0);
      st.halfWBase = s.value("half_w_base", 134.0);
      st.halfWTop = s.value("half_w_top", 112.0);
      st.yRoof = s.value("y_roof", -196.0);
      st.crownDrop = s.value("crown_drop", 8.0);
      p.canopyStations.push_back(st);
    }
    std::sort(p.canopyStations.begin(), p.canopyStations.end(),
              [](const CanopyStation& a, const CanopyStation& b) { return a.z < b.z; });
  }
  return p;
}

nlohmann::json CarSdfParams::toJson() const {
  nlohmann::json bs = nlohmann::json::array();
  for (const auto& s : bodyStations) {
    bs.push_back({{"z", s.z},
                  {"half_w", s.halfW},
                  {"y_bottom", s.yBottom},
                  {"y_belt", s.yBelt},
                  {"y_center", s.yCenter},
                  {"rocker_tuck", s.rockerTuck},
                  {"shoulder_round", s.shoulderRound}});
  }
  nlohmann::json cs = nlohmann::json::array();
  for (const auto& s : canopyStations) {
    cs.push_back({{"z", s.z},
                  {"half_w_base", s.halfWBase},
                  {"half_w_top", s.halfWTop},
                  {"y_roof", s.yRoof},
                  {"crown_drop", s.crownDrop}});
  }
  return {
      {"name", name},
      {"archetype", archetype},
      {"z_front", zFront},
      {"z_rear", zRear},
      {"z_front_axle", zFrontAxle},
      {"z_rear_axle", zRearAxle},
      {"axle_y", axleY},
      {"tyre_radius", tyreRadius},
      {"tyre_width", tyreWidth},
      {"half_track_center_x", halfTrackCenterX},
      {"arch_clearance", archClearance},
      {"arch_flare_bulge", archFlareBulge},
      {"has_wing", hasWing},
      {"flying_buttresses", flyingButtresses},
      {"body_stations", bs},
      {"canopy_stations", cs},
  };
}

// ═════════════════════════════════════════════════════════════════════════════
// Continuous 3D Automotive SDF Evaluation
// ═════════════════════════════════════════════════════════════════════════════

CarSdf::CarSdf(CarSdfParams params) : p_(std::move(params)) {
  if (p_.bodyStations.size() < 2) p_ = CarSdfParams::presetTouringGt16w();
}

ProfileStation CarSdf::sampleBodyProfile(double z) const {
  ProfileStation s;
  s.z = z;
  s.halfW = sampleSpline(p_.bodyStations, z, [](const ProfileStation& k) { return k.halfW; });
  s.yBottom = sampleSpline(p_.bodyStations, z, [](const ProfileStation& k) { return k.yBottom; });
  s.yBelt = sampleSpline(p_.bodyStations, z, [](const ProfileStation& k) { return k.yBelt; });
  s.yCenter = sampleSpline(p_.bodyStations, z, [](const ProfileStation& k) { return k.yCenter; });
  s.rockerTuck = sampleSpline(p_.bodyStations, z, [](const ProfileStation& k) { return k.rockerTuck; });
  s.shoulderRound = sampleSpline(p_.bodyStations, z, [](const ProfileStation& k) { return k.shoulderRound; });
  return s;
}

bool CarSdf::sampleCanopyProfile(double z, CanopyStation& out) const {
  if (p_.canopyStations.size() < 2) return false;
  out.z = z;
  out.halfWBase = sampleSpline(p_.canopyStations, z, [](const CanopyStation& k) { return k.halfWBase; });
  out.halfWTop = sampleSpline(p_.canopyStations, z, [](const CanopyStation& k) { return k.halfWTop; });
  out.yRoof = sampleSpline(p_.canopyStations, z, [](const CanopyStation& k) { return k.yRoof; });
  out.crownDrop = sampleSpline(p_.canopyStations, z, [](const CanopyStation& k) { return k.crownDrop; });
  return true;
}

double CarSdf::evalBodyCoreDist(const Vec3& pt, double& outCanopyDist, double& outWingDist) const {
  const double ax = std::abs(pt.x);
  const double zClamped = clampd(pt.z, p_.zFront, p_.zRear);
  const ProfileStation st = sampleBodyProfile(zClamped);

  // 1. Sculpted lateral top deck Y(x, z): smoothly blends center hood/deck (`yCenter`) to outer fender
  //    crest (`yBelt`), PLUS optional muscular center hood power dome!
  const double xFrac = clampd(ax / std::max(20.0, st.halfW), 0.0, 1.0);
  const double fenderRidge = smoothstep(0.32, 0.85, xFrac);
  double yTop = st.yCenter * (1.0 - fenderRidge) + st.yBelt * fenderRidge;
  if (p_.powerDomeHeight > 0.1 && p_.powerDomeHalfW > 1.0) {
    const double domeZ = smoothstep(p_.powerDomeZ0, p_.powerDomeZ0 + 38.0, pt.z) *
                         (1.0 - smoothstep(p_.powerDomeZ1 - 30.0, p_.powerDomeZ1, pt.z));
    const double domeX = 1.0 - smoothstep(p_.powerDomeHalfW * 0.55, p_.powerDomeHalfW, ax);
    yTop -= p_.powerDomeHeight * domeZ * domeX;
  }

  // 2. Vertical cross-section half-width W(y, z): lower rocker tuck + sculpted side door scallop!
  const double bodyH = std::max(24.0, st.yBottom - yTop);
  const double vFrac = clampd((st.yBottom - pt.y) / bodyH, 0.0, 1.0);  // 0 at bottom, 1 at beltline
  // Lower body tucks inward near bottom rocker, swells slightly at mid-belt, rounds softly into shoulder
  double localHalfW = st.halfW - st.rockerTuck * (1.0 - smoothstep(0.0, 0.32, vFrac));
  // Subtle lower body crown curvature (realistic door barrel!)
  localHalfW += 3.5 * std::sin(vFrac * 3.14159265) * smoothstep(-320.0, -180.0, pt.z) *
                (1.0 - smoothstep(260.0, 360.0, pt.z));

  // Side door character scallop crease
  if (p_.doorScallopDepth > 0.1) {
    const double scZ = smoothstep(p_.doorScallopZ0, p_.doorScallopZ0 + 36.0, pt.z) *
                       (1.0 - smoothstep(p_.doorScallopZ1 - 36.0, p_.doorScallopZ1, pt.z));
    const double scY = smoothstep(0.18, 0.42, vFrac) * (1.0 - smoothstep(0.58, 0.82, vFrac));
    localHalfW -= p_.doorScallopDepth * scZ * scY;
  }

  // 2D cross-section SDF in (x, y)
  const double yMid = 0.5 * (yTop + st.yBottom);
  const double hy = 0.5 * (st.yBottom - yTop);
  const double dCross = sdRoundRect2(ax, pt.y - yMid, std::max(10.0, localHalfW), std::max(8.0, hy), st.shoulderRound);

  // Combine with rounded front/rear longitudinal endcaps (smooth nose/tail rounding!)
  const double zHalf = 0.5 * (p_.zRear - p_.zFront);
  const double zMid = 0.5 * (p_.zRear + p_.zFront);
  const double dz = std::abs(pt.z - zMid) - zHalf;
  // Soft corner bevel along Z ends
  double dLower = smax(dCross, dz, 10.0);

  // 3. Muscular toroidal wheel-arch flares around all 4 wheels (blended smoothly into fenders!)
  const double archR = p_.tyreRadius + p_.archClearance;
  if (p_.archFlareBulge > 0.1) {
    for (double za : {p_.zFrontAxle, p_.zRearAxle}) {
      const double dy = pt.y - p_.axleY;
      const double dzw = pt.z - za;
      const double radial = std::sqrt(dy * dy + dzw * dzw);
      // Only flare upper 210 degrees of the arch (not below rocker)
      const double flareRing = std::abs(radial - (archR + 6.0)) - (p_.archFlareWidth * 0.5);
      const double xBand = std::abs(ax - (st.halfW + p_.archFlareBulge - 10.0)) - 12.0;
      const double upperMask = pt.y - (p_.axleY + 18.0);
      const double dFlare = std::max({flareRing, xBand, upperMask});
      dLower = smin(dLower, dFlare, p_.flareBlend);
    }
  }

  // 4. Lofted Greenhouse Canopy with real Tumblehome + Cross-Roof Crown Arch!
  outCanopyDist = 1e6;
  if (p_.canopyStations.size() >= 2) {
    const double cz0 = p_.canopyStations.front().z;
    const double cz1 = p_.canopyStations.back().z;
    CanopyStation cs{};
    sampleCanopyProfile(clampd(pt.z, cz0, cz1), cs);

    const double baseY = st.yBelt + 12.0;  // roots cleanly into lower body
    const double roofLocalY = cs.yRoof + cs.crownDrop * std::pow(clampd(ax / std::max(20.0, cs.halfWTop), 0.0, 1.0), 2.0);
    const double cabH = std::max(10.0, baseY - roofLocalY);
    const double hFrac = clampd((baseY - pt.y) / cabH, 0.0, 1.0);
    // Continuous tumblehome: wide at beltline (`halfWBase`), tapering smoothly to roof rail (`halfWTop`)!
    const double cabW = cs.halfWBase * (1.0 - hFrac) + cs.halfWTop * hFrac;

    const double cyMid = 0.5 * (roofLocalY + baseY);
    const double chy = 0.5 * (baseY - roofLocalY);
    const double dCabCross = sdRoundRect2(ax, pt.y - cyMid, std::max(10.0, cabW), std::max(6.0, chy), 11.0);
    const double dzCab = std::max(cz0 - pt.z, pt.z - cz1);
    outCanopyDist = smax(dCabCross, dzCab, 10.0);

    // Subtle glass recess on side windows so A/B/C pillars read crisply in clay & normal map!
    const double zWin0 = cz0 + 62.0;
    const double zWin1 = p_.flyingButtresses ? (p_.engineBayZ0 - 12.0) : (cz1 - 95.0);
    if (zWin1 > zWin0 + 20.0) {
      const double yWinMid = 0.5 * (cs.yRoof + 16.0 + st.yBelt - 4.0);
      const double yWinH = std::max(8.0, 0.5 * ((st.yBelt - 4.0) - (cs.yRoof + 16.0)));
      const double dSideWin = sdRoundBox3(
          {ax - (cabW + 10.0), pt.y - yWinMid, pt.z - 0.5 * (zWin0 + zWin1)},
          {13.5, yWinH, 0.5 * (zWin1 - zWin0)}, 5.0);
      outCanopyDist = smax(outCanopyDist, -dSideWin, 3.0);
    }

    // Optional mid-engine flying buttresses (hollow recessed center rear engine deck!)
    if (p_.flyingButtresses) {
      const double dEngineCavity = sdRoundBox3(
          {ax, pt.y - (cs.yRoof - 6.0), pt.z - 0.5 * (p_.engineBayZ0 + p_.engineBayZ1)},
          {p_.engineBayHalfW, p_.engineBayDepth + 24.0, 0.5 * (p_.engineBayZ1 - p_.engineBayZ0)}, 8.0);
      outCanopyDist = smax(outCanopyDist, -dEngineCavity, 6.0);
    }
  }

  double dBody = smin(dLower, outCanopyDist, p_.canopyBlend);

  // 5. Subtract Cylindrical Wheel-Arch Wells (`smax`) so wheels nest flush inside fenders!
  for (double za : {p_.zFrontAxle, p_.zRearAxle}) {
    // Bore starts inward at `halfTrackCenterX - tyreWidth*0.5 - 12` and exits cleanly through outer fender!
    const double innerX = p_.halfTrackCenterX - p_.tyreWidth * 0.5 - 12.0;
    const double boreHalfX = 60.0;
    const double boreCx = innerX + boreHalfX;
    const double dWell = sdCylX({ax, pt.y, pt.z}, {boreCx, p_.axleY, za}, archR, boreHalfX);
    dBody = smax(dBody, -dWell, 4.5);
  }

  // 6. Subtract Recessed Automotive Functional Cavities (Grille, Headlights, Side Intakes, Taillights, Diffuser)
  // Front grille intake cavity
  if (p_.grilleDepth > 0.5) {
    const double dGrille = sdRoundBox3(
        {ax, pt.y - 0.5 * (p_.grilleYTop + p_.grilleYBot), pt.z - (p_.zFront - 12.0)},
        {p_.grilleHalfW, 0.5 * (p_.grilleYBot - p_.grilleYTop), 12.0 + p_.grilleDepth}, 4.5);
    dBody = smax(dBody, -dGrille, 3.0);
  }

  // Left/Right wrap-around recessed headlight buckets
  if (p_.headlightDepth > 0.5) {
    const double hxMid = 0.5 * (p_.headlightX0 + p_.headlightX1);
    const double hxHalf = 0.5 * (p_.headlightX1 - p_.headlightX0);
    const double hyMid = 0.5 * (p_.headlightYTop + p_.headlightYBot);
    const double hyHalf = 0.5 * (p_.headlightYBot - p_.headlightYTop);
    const double dHL = sdRoundBox3(
        {ax - hxMid, pt.y - hyMid, pt.z - (p_.zFront - 10.0)},
        {hxHalf, hyHalf, 28.0 + p_.headlightDepth}, 4.5);
    dBody = smax(dBody, -dHL, 3.0);
  }

  // Mid-engine deep side air intake coves
  if (p_.sideIntakeDepth > 0.5) {
    const double iyMid = 0.5 * (p_.sideIntakeYMin + p_.sideIntakeYMax);
    const double iyHalf = 0.5 * (p_.sideIntakeYMax - p_.sideIntakeYMin);
    const double izMid = 0.5 * (p_.sideIntakeZ0 + p_.sideIntakeZ1);
    const double izHalf = 0.5 * (p_.sideIntakeZ1 - p_.sideIntakeZ0);
    const double dIntake = sdRoundBox3(
        {ax - (st.halfW + 18.0 - p_.sideIntakeDepth), pt.y - iyMid, pt.z - izMid},
        {18.0, iyHalf, izHalf}, 7.0);
    dBody = smax(dBody, -dIntake, 5.0);
  }

  // Rear recessed taillight housing
  if (p_.taillightDepth > 0.5) {
    const double tyMid = 0.5 * (p_.taillightYTop + p_.taillightYBot);
    const double tyHalf = 0.5 * (p_.taillightYBot - p_.taillightYTop);
    const double dTL = sdRoundBox3(
        {ax, pt.y - tyMid, pt.z - (p_.zRear + 12.0)},
        {p_.taillightHalfW, tyHalf, 12.0 + p_.taillightDepth}, 4.0);
    dBody = smax(dBody, -dTL, 3.0);
  }

  // Rear underbody diffuser tunnel
  if (p_.diffuserDepth > 0.5) {
    const double dDiff = sdRoundBox3(
        {ax, pt.y - (p_.diffuserYTop + 26.0), pt.z - (p_.zRear + 10.0)},
        {p_.diffuserHalfW, 26.0, 10.0 + p_.diffuserDepth}, 4.0);
    dBody = smax(dBody, -dDiff, 3.5);
  }

  // 7. Rear Aerodynamic Wing + Sculpted Pedestals
  outWingDist = 1e6;
  if (p_.hasWing) {
    const double wzMid = 0.5 * (p_.wingZ0 + p_.wingZ1);
    const double wzHalf = 0.5 * (p_.wingZ1 - p_.wingZ0);
    // Slight wing airfoil camber & endplates
    const double dBlade = sdRoundBox3(
        {ax, pt.y - p_.wingY, pt.z - wzMid},
        {p_.wingHalfW, p_.wingThickness * 0.5, wzHalf}, 2.2);
    const double dEndplate = sdRoundBox3(
        {ax - (p_.wingHalfW - 2.0), pt.y - (p_.wingY + 2.0), pt.z - wzMid},
        {3.5, p_.wingThickness * 1.4, wzHalf + 4.0}, 1.8);
    outWingDist = smin(dBlade, dEndplate, 2.0);
    if (p_.wingPedestals) {
      const double pedX = p_.wingHalfW * 0.55;
      const double pedYTop = p_.wingY + 2.0;
      const double pedYBot = st.yBelt + 6.0;
      const double dPed = sdRoundBox3(
          {ax - pedX, pt.y - 0.5 * (pedYTop + pedYBot), pt.z - (wzMid - 4.0)},
          {5.0, std::max(6.0, 0.5 * (pedYBot - pedYTop)), wzHalf * 0.6}, 2.0);
      outWingDist = smin(outWingDist, dPed, 3.0);
    }
    dBody = smin(dBody, outWingDist, 3.0);
  }

  // Scale slightly by 0.92 for conservative Lipschitz bound on lofted splines during sphere-tracing
  return dBody * 0.92;
}

double CarSdf::distBody(const Vec3& pt) const {
  double c = 0.0, w = 0.0;
  return evalBodyCoreDist(pt, c, w);
}

double CarSdf::distWheels(const Vec3& pt) const {
  const double ax = std::abs(pt.x);
  double dBest = 1e6;
  for (double za : {p_.zFrontAxle, p_.zRearAxle}) {
    // Main tyre barrel with rounded sidewall shoulder
    const double dTyre = sdCylX({ax, pt.y, pt.z}, {p_.halfTrackCenterX, p_.axleY, za}, p_.tyreRadius - 3.0,
                                p_.tyreWidth * 0.5 - 3.0) - 3.0;
    // Slight concave rim dish inset on outer wheel face so wheels look crisp in diagnostic views!
    const double dDish = sdCylX({ax, pt.y, pt.z}, {p_.halfTrackCenterX + p_.tyreWidth * 0.5 + 3.0, p_.axleY, za},
                                p_.tyreRadius * 0.58, 7.0);
    const double dWheel = smax(dTyre, -dDish, 2.0);
    dBest = std::min(dBest, dWheel);
  }
  return dBest;
}

CarZone CarSdf::classifyBodyZone(const Vec3& pt, double canopyDist, double wingDist) const {
  const double ax = std::abs(pt.x);
  const ProfileStation st = sampleBodyProfile(clampd(pt.z, p_.zFront, p_.zRear));

  if (p_.hasWing && wingDist < 3.5) return CarZone::RearDeckWing;

  // Canopy / greenhouse regions
  if (canopyDist < 5.5 && pt.y < st.yBelt - 4.0 && !p_.canopyStations.empty()) {
    const double cz0 = p_.canopyStations.front().z;
    const double cz1 = p_.canopyStations.back().z;
    CanopyStation cs{};
    sampleCanopyProfile(clampd(pt.z, cz0, cz1), cs);

    // Windscreen slope & A-pillars (front of canopy)
    const double zHeader = p_.canopyStations.size() >= 3 ? p_.canopyStations[2].z : (cz0 + 80.0);
    const double zRearHdr = p_.canopyStations.size() >= 5 ? p_.canopyStations[4].z : (cz1 - 160.0);
    if (pt.z < zHeader + 6.0) {
      // Outer edge along windscreen = A-pillar; interior = WindscreenGlass
      if (ax > cs.halfWTop - 10.0) return CarZone::APillarMirror;
      return CarZone::WindscreenGlass;
    }
    // Roof crown top
    if (pt.z <= zRearHdr + 8.0 && pt.y < cs.yRoof + 16.0) {
      return CarZone::RoofCanopy;
    }
    // Rear fastback / C-pillar sails / rear deck engine bay
    if (pt.z > zRearHdr + 8.0) {
      if (p_.flyingButtresses && ax < p_.engineBayHalfW - 4.0) return CarZone::RearDeckWing;
      if (ax > cs.halfWTop - 26.0) return CarZone::CPillarSail;
      return CarZone::WindscreenGlass;  // rear fastback glass
    }
    // Mid-cabin side windows
    return CarZone::SideGlass;
  }

  // Front fascia, splitter & headlights
  if (pt.z < p_.zFront + 68.0) {
    if (ax >= p_.headlightX0 - 6.0 && pt.y <= p_.headlightYBot + 4.0 && pt.y >= p_.headlightYTop - 6.0) {
      return CarZone::HeadlightBucket;
    }
    if (pt.z < p_.zFront + 44.0 || pt.y > st.yBelt + 26.0) {
      return CarZone::FrontBumperSplitter;
    }
  }

  // Rear fascia, taillights & diffuser
  if (pt.z > p_.zRear - 48.0) {
    if (pt.y > p_.diffuserYTop - 4.0 && ax < p_.diffuserHalfW + 10.0) return CarZone::DiffuserExhaust;
    if (pt.z > p_.zRear - 22.0 && pt.y <= p_.taillightYBot + 4.0 && pt.y >= p_.taillightYTop - 4.0 &&
        ax < p_.taillightHalfW + 4.0) {
      return CarZone::RearFasciaTaillight;
    }
  }

  // Lower rocker sill along bottom edge
  if (pt.y > st.yBottom - 20.0) return CarZone::RockerSill;

  // Front fenders vs center hood
  if (pt.z < p_.zFrontAxle + 102.0) {
    if (ax < st.halfW * 0.64 && pt.y < st.yBelt + 18.0) return CarZone::HoodBonnet;
    return CarZone::FrontFenderArch;
  }

  // Rear quarters vs rear deck
  if (pt.z > p_.zRearAxle - 102.0) {
    if (ax < st.halfW * 0.58 && pt.y < st.yBelt + 18.0) return CarZone::RearDeckWing;
    return CarZone::RearQuarterArch;
  }

  // Mid doors / flanks
  return CarZone::DoorFlank;
}

CarSdfSample CarSdf::evalBody(const Vec3& pt) const {
  double cDist = 1e6, wDist = 1e6;
  const double d = evalBodyCoreDist(pt, cDist, wDist);
  return {d, classifyBodyZone(pt, cDist, wDist)};
}

CarSdfSample CarSdf::evalScene(const Vec3& pt) const {
  const CarSdfSample body = evalBody(pt);
  const double dw = distWheels(pt);
  if (dw < body.dist) return {dw, CarZone::WheelTyre};
  return body;
}

Vec3 CarSdf::normalBody(const Vec3& pt, double eps) const {
  const double dx = distBody({pt.x + eps, pt.y, pt.z}) - distBody({pt.x - eps, pt.y, pt.z});
  const double dy = distBody({pt.x, pt.y + eps, pt.z}) - distBody({pt.x, pt.y - eps, pt.z});
  const double dz = distBody({pt.x, pt.y, pt.z + eps}) - distBody({pt.x, pt.y, pt.z - eps});
  return normalized({dx, dy, dz});
}

Vec3 CarSdf::normalScene(const Vec3& pt, double eps) const {
  const double dx = evalScene({pt.x + eps, pt.y, pt.z}).dist - evalScene({pt.x - eps, pt.y, pt.z}).dist;
  const double dy = evalScene({pt.x, pt.y + eps, pt.z}).dist - evalScene({pt.x, pt.y - eps, pt.z}).dist;
  const double dz = evalScene({pt.x, pt.y, pt.z + eps}).dist - evalScene({pt.x, pt.y, pt.z - eps}).dist;
  return normalized({dx, dy, dz});
}

double CarSdf::curvatureBody(const Vec3& pt, double eps) const {
  // Discrete Laplacian of signed distance ~ 2 * mean curvature near SDF = 0
  const double f0 = distBody(pt);
  const double lap = (distBody({pt.x + eps, pt.y, pt.z}) + distBody({pt.x - eps, pt.y, pt.z}) +
                      distBody({pt.x, pt.y + eps, pt.z}) + distBody({pt.x, pt.y - eps, pt.z}) +
                      distBody({pt.x, pt.y, pt.z + eps}) + distBody({pt.x, pt.y, pt.z - eps}) - 6.0 * f0) /
                     (eps * eps);
  return 0.5 * lap;
}

Box CarSdf::bounds(bool includeWheels) const {
  double maxHalfW = 0.0;
  double minY = 1e6;
  double maxY = -1e6;
  for (const auto& s : p_.bodyStations) {
    maxHalfW = std::max(maxHalfW, s.halfW + p_.archFlareBulge);
    minY = std::min(minY, std::min(s.yBelt, s.yCenter));
    maxY = std::max(maxY, s.yBottom);
  }
  for (const auto& c : p_.canopyStations) {
    minY = std::min(minY, c.yRoof);
  }
  if (p_.hasWing) {
    minY = std::min(minY, p_.wingY - p_.wingThickness);
    maxHalfW = std::max(maxHalfW, p_.wingHalfW);
  }
  if (includeWheels) {
    maxY = std::max(maxY, p_.axleY + p_.tyreRadius);
    maxHalfW = std::max(maxHalfW, p_.halfTrackCenterX + p_.tyreWidth * 0.5);
  }
  Box b;
  b.min = {-maxHalfW - 6.0, minY - 6.0, p_.zFront - 6.0};
  b.max = {maxHalfW + 6.0, maxY + 4.0, p_.zRear + 6.0};
  return b;
}

CarProportionReport CarSdf::checkProportions() const {
  CarProportionReport r;
  double maxBodyHalfW = 0.0;
  double minBodyY = 1e6;
  double maxBodyBottomY = -1e6;
  for (const auto& s : p_.bodyStations) {
    maxBodyHalfW = std::max(maxBodyHalfW, s.halfW);
    minBodyY = std::min(minBodyY, std::min(s.yBelt, s.yCenter));
    maxBodyBottomY = std::max(maxBodyBottomY, s.yBottom);
  }
  double roofPeakY = minBodyY;
  double maxRoofTopHalfW = 0.0;
  const double roofThresh = (p_.tyreRadius <= 36.0) ? 18.0 : 40.0;
  for (const auto& c : p_.canopyStations) {
    roofPeakY = std::min(roofPeakY, c.yRoof);
    if (c.yRoof < minBodyY - roofThresh) maxRoofTopHalfW = std::max(maxRoofTopHalfW, c.halfWTop);
  }
  r.groundY = p_.axleY + p_.tyreRadius;
  r.widthLdu = 2.0 * maxBodyHalfW;
  r.lengthLdu = p_.zRear - p_.zFront;
  r.heightLdu = r.groundY - roofPeakY;
  r.widthStuds = r.widthLdu / 20.0;
  r.lengthStuds = r.lengthLdu / 20.0;
  r.heightBricks = r.heightLdu / 24.0;
  r.wheelbaseLdu = p_.zRearAxle - p_.zFrontAxle;
  r.hOverW = r.heightLdu / std::max(1.0, r.widthLdu);
  r.lOverW = r.lengthLdu / std::max(1.0, r.widthLdu);
  r.roofWidthRatio = (2.0 * maxRoofTopHalfW) / std::max(1.0, r.widthLdu);
  r.groundClearanceLdu = r.groundY - maxBodyBottomY;

  const double archBoreTopY = p_.axleY - (p_.tyreRadius + p_.archClearance);
  const ProfileStation sf = sampleBodyProfile(p_.zFrontAxle);
  const ProfileStation sr = sampleBodyProfile(p_.zRearAxle);
  r.frontFenderArchMargin = archBoreTopY - sf.yBelt;  // positive = fender rises ABOVE wheel arch!
  r.rearFenderArchMargin = archBoreTopY - sr.yBelt;

  const double minArchMargin = (p_.tyreRadius <= 36.0) ? 2.0 : 8.0;
  r.pass = true;
  if (r.lOverW < 2.00 || r.lOverW > 2.85) {
    r.warnings.push_back("L/W outside realistic automotive range [2.00, 2.85]");
    r.pass = false;
  }
  if (r.hOverW < 0.56 || r.hOverW > 0.92) {
    r.warnings.push_back("H/W outside realistic automotive range [0.56, 0.92]");
    r.pass = false;
  }
  if (r.frontFenderArchMargin < minArchMargin) {
    r.warnings.push_back("Front fender crown does not cleanly enclose front wheel arch");
    r.pass = false;
  }
  if (r.rearFenderArchMargin < minArchMargin) {
    r.warnings.push_back("Rear fender crown does not cleanly enclose rear wheel arch");
    r.pass = false;
  }
  if (r.roofWidthRatio < 0.58) {
    r.warnings.push_back("Roof too narrow (< 58% of body width — risks postage-stamp canopy)");
    r.pass = false;
  }
  return r;
}

nlohmann::json CarProportionReport::toJson() const {
  return {
      {"pass", pass},
      {"width_ldu", widthLdu},
      {"length_ldu", lengthLdu},
      {"height_ldu", heightLdu},
      {"width_studs", widthStuds},
      {"length_studs", lengthStuds},
      {"height_bricks", heightBricks},
      {"wheelbase_ldu", wheelbaseLdu},
      {"wheelbase_studs", wheelbaseLdu / 20.0},
      {"h_over_w", hOverW},
      {"l_over_w", lOverW},
      {"roof_width_ratio", roofWidthRatio},
      {"front_fender_arch_margin_ldu", frontFenderArchMargin},
      {"rear_fender_arch_margin_ldu", rearFenderArchMargin},
      {"ground_clearance_ldu", groundClearanceLdu},
      {"ground_y", groundY},
      {"warnings", warnings},
  };
}

SdfVolume CarSdf::toSdfVolume(Vec3 step, double padLdu) const {
  const Box b = bounds(false);
  SdfVolume vol;
  vol.step = step;
  vol.origin = {
      std::floor((b.min.x - padLdu) / step.x) * step.x,
      std::floor((b.min.y - padLdu) / step.y) * step.y,
      std::floor((b.min.z - padLdu) / step.z) * step.z,
  };
  vol.nx = std::max(4, static_cast<int>(std::ceil((b.max.x + padLdu - vol.origin.x) / step.x)) + 1);
  vol.ny = std::max(4, static_cast<int>(std::ceil((b.max.y + padLdu - vol.origin.y) / step.y)) + 1);
  vol.nz = std::max(4, static_cast<int>(std::ceil((b.max.z + padLdu - vol.origin.z) / step.z)) + 1);
  const size_t n = static_cast<size_t>(vol.nx) * vol.ny * vol.nz;
  vol.sdf.resize(n);
  vol.zone.resize(n);

  const auto mapZone = [](CarZone cz) -> uint8_t {
    switch (cz) {
      case CarZone::FrontBumperSplitter:
      case CarZone::RockerSill:
      case CarZone::DiffuserExhaust:
        return 1;  // trim
      case CarZone::HeadlightBucket:
      case CarZone::RearFasciaTaillight:
        return 2;  // accent / lights
      case CarZone::WindscreenGlass:
      case CarZone::SideGlass:
        return 3;  // glass
      case CarZone::RoofCanopy:
      case CarZone::RearDeckWing:
        return 4;  // secondary roof/wing
      case CarZone::WheelTyre:
        return 5;  // exclude
      default:
        return 0;  // primary body
    }
  };

  for (int iy = 0; iy < vol.ny; ++iy) {
    const double wy = vol.origin.y + iy * step.y;
    for (int iz = 0; iz < vol.nz; ++iz) {
      const double wz = vol.origin.z + iz * step.z;
      for (int ix = 0; ix < vol.nx; ++ix) {
        const double wx = vol.origin.x + ix * step.x;
        const Vec3 pt{wx, wy, wz};
        const CarSdfSample s = evalBody(pt);
        const size_t idx = vol.idx(ix, iy, iz);
        vol.sdf[idx] = static_cast<float>(s.dist);
        // Mark wheel-well cavities explicitly as zone 5 (exclude) so solver never puts skin in tyres!
        const double dw = distWheels(pt);
        vol.zone[idx] = (dw < 4.5) ? uint8_t(5) : mapZone(s.zone);
      }
    }
  }
  return vol;
}

std::vector<SurfaceSurfel> CarSdf::sampleSurface(double gridStepLdu, bool halfXOnly) const {
  const double h = std::max(2.0, gridStepLdu);
  const Box b = bounds(false);
  const double x0 = halfXOnly ? 0.0 : (std::floor((b.min.x - h) / h) * h);
  const double x1 = std::ceil((b.max.x + h) / h) * h;
  const double y0 = std::floor((b.min.y - h) / h) * h;
  const double y1 = std::ceil((b.max.y + h) / h) * h;
  const double z0 = std::floor((b.min.z - h) / h) * h;
  const double z1 = std::ceil((b.max.z + h) / h) * h;
  const double band = h * 0.72;

  std::vector<SurfaceSurfel> out;
  out.reserve(16384);
  for (double y = y0; y <= y1 + 1e-6; y += h) {
    for (double z = z0; z <= z1 + 1e-6; z += h) {
      for (double x = x0; x <= x1 + 1e-6; x += h) {
        Vec3 pt{x, y, z};
        double d = distBody(pt);
        if (std::abs(d) > band) continue;
        // Exclude underside facing straight down into ground & wheel-well tyres
        if (distWheels(pt) < 2.0) continue;
        // 2 Newton projection iterations onto exact zero isosurface f(p) = 0
        for (int it = 0; it < 2; ++it) {
          const Vec3 n = normalBody(pt, 0.8);
          pt = pt - n * d;
          d = distBody(pt);
        }
        if (std::abs(d) > 2.0) continue;
        const Vec3 n = normalBody(pt, 0.8);
        if (n.y > 0.82 && pt.y > p_.axleY) continue;  // skip flat bottom floor underside
        const CarSdfSample s = evalBody(pt);
        const double kap = curvatureBody(pt, std::max(2.5, h * 0.75));
        out.push_back({pt, n, kap, s.zone});
      }
    }
  }
  return out;
}

// ═════════════════════════════════════════════════════════════════════════════
// Multi-Threaded Stage-0 Raymarched 8-Panel Diagnostic Sheet (Image #5 Style!)
// ═════════════════════════════════════════════════════════════════════════════

namespace {

enum class ShadeMode { Clay, NormalMap, ZoneId };

struct PanelCamera {
  bool ortho = false;
  Vec3 eye{};
  Vec3 target{};
  Vec3 up{0, -1, 0};  // LDraw -Y is up!
  double fovDeg = 34.0;
  double orthoHalfW = 450.0;
  double orthoHalfH = 260.0;
  // For calibrated ruler overlays on ortho views:
  char hAxis = 0;     // 'X' or 'Z'
  char vAxis = 0;     // 'Y' or 'Z'
  double hSign = 1.0; // world axis sign along +screenX
  double vSign = 1.0; // world axis sign along +screenY
};

double calcAO(const CarSdf& sdf, const Vec3& pos, const Vec3& nor, bool includeWheels) {
  double occ = 0.0;
  double sca = 1.0;
  for (int i = 1; i <= 4; ++i) {
    const double h = 4.0 + 7.5 * i;
    const Vec3 q = pos + nor * h;
    const double d = includeWheels ? sdf.evalScene(q).dist : sdf.distBody(q);
    occ += (h - d) * sca;
    sca *= 0.65;
  }
  return clampd(1.0 - 0.025 * occ, 0.25, 1.0);
}

double calcSoftShadow(const CarSdf& sdf, const Vec3& ro, const Vec3& rd, double maxT, bool includeWheels) {
  double res = 1.0;
  double t = 4.0;
  for (int i = 0; i < 36 && t < maxT; ++i) {
    const Vec3 p = ro + rd * t;
    const double h = includeWheels ? sdf.evalScene(p).dist : sdf.distBody(p);
    if (h < 0.4) return 0.18;
    res = std::min(res, 6.0 * h / t);
    t += clampd(h, 3.0, 28.0);
  }
  return clampd(res, 0.18, 1.0);
}

ImageBuf renderPanel(const CarSdf& sdf, int w, int h, const PanelCamera& cam, ShadeMode mode, bool includeWheels,
                     const Box& sceneBox) {
  ImageBuf img(w, h, {246, 248, 251});
  const Vec3 fwd = normalized(cam.target - cam.eye);
  const Vec3 right = normalized(cross(fwd, cam.up));
  const Vec3 trueUp = normalized(cross(right, fwd));
  const double aspect = static_cast<double>(w) / std::max(1, h);
  const double tanHalfFov = std::tan(cam.fovDeg * 0.5 * 3.14159265358979323846 / 180.0);

  const double groundY = sdf.params().axleY + sdf.params().tyreRadius;
  const Vec3 keyDir = normalized({0.55, -0.78, -0.45});
  const Vec3 fillDir = normalized({-0.65, -0.35, 0.55});

  Box marchBox = sceneBox;
  marchBox.min = marchBox.min - Vec3{18.0, 18.0, 18.0};
  marchBox.max = marchBox.max + Vec3{18.0, 18.0, 18.0};

  const unsigned nThreads = std::max(1u, std::min(8u, std::thread::hardware_concurrency()));
  std::vector<std::thread> workers;
  workers.reserve(nThreads);

  auto renderRows = [&](int yStart, int yEnd) {
    for (int py = yStart; py < yEnd; ++py) {
      const double v = 1.0 - 2.0 * (py + 0.5) / h;  // +1 top -> -1 bottom
      for (int px = 0; px < w; ++px) {
        const double u = 2.0 * (px + 0.5) / w - 1.0;  // -1 left -> +1 right
        Vec3 ro, rd;
        if (cam.ortho) {
          ro = cam.eye + right * (u * cam.orthoHalfW) + trueUp * (v * cam.orthoHalfH);
          rd = fwd;
        } else {
          ro = cam.eye;
          rd = normalized(fwd + right * (u * aspect * tanHalfFov) + trueUp * (v * tanHalfFov));
        }

        // Subtle studio vertical backdrop gradient
        const double bgT = clampd((py + 0.5) / h, 0.0, 1.0);
        double cr = (mode == ShadeMode::NormalMap) ? 28.0 : (246.0 - 16.0 * bgT);
        double cg = (mode == ShadeMode::NormalMap) ? 31.0 : (248.0 - 15.0 * bgT);
        double cb = (mode == ShadeMode::NormalMap) ? 38.0 : (252.0 - 12.0 * bgT);

        // Ground contact shadow plane for perspective clay renders
        bool hitObj = false;
        double hitT = 1e6;
        CarZone hitZone = CarZone::ChassisUnderbody;
        Vec3 hitPos{};

        double tBox0 = 0.0, tBox1 = 0.0;
        if (intersectBox(ro, rd, marchBox, tBox0, tBox1)) {
          double t = std::max(0.0, tBox0);
          for (int step = 0; step < 92 && t <= tBox1; ++step) {
            const Vec3 p = ro + rd * t;
            const CarSdfSample s = includeWheels ? sdf.evalScene(p) : sdf.evalBody(p);
            if (s.dist < 0.45) {
              hitObj = true;
              hitT = t;
              hitPos = p;
              hitZone = s.zone;
              break;
            }
            t += std::max(0.45, s.dist);
          }
        }

        if (hitObj) {
          const Vec3 n = includeWheels ? sdf.normalScene(hitPos, 0.9) : sdf.normalBody(hitPos, 0.9);
          if (mode == ShadeMode::NormalMap) {
            // Standard CAD tangent/world normal map: +X right = Red, -Y up = Green, -Z front = Blue
            cr = clampd(n.x * 0.5 + 0.5, 0.0, 1.0) * 255.0;
            cg = clampd(-n.y * 0.5 + 0.5, 0.0, 1.0) * 255.0;
            cb = clampd(-n.z * 0.5 + 0.5, 0.0, 1.0) * 255.0;
          } else if (mode == ShadeMode::ZoneId) {
            const auto zc = carZoneColor(hitZone);
            const double diff = 0.48 + 0.45 * std::max(0.0, dot(n, keyDir)) + 0.14 * std::max(0.0, dot(n, fillDir));
            const double ao = calcAO(sdf, hitPos, n, includeWheels);
            const double shade = clampd(diff * (0.55 + 0.45 * ao), 0.25, 1.15);
            cr = clampd(zc[0] * shade, 0.0, 255.0);
            cg = clampd(zc[1] * shade, 0.0, 255.0);
            cb = clampd(zc[2] * shade, 0.0, 255.0);
          } else {
            // Studio CAD Clay shader (clean automotive clay with crisp dark glass/grille/wheels & subtle specular!)
            std::array<double, 3> baseCol = {206.0, 212.0, 222.0};  // Cool silver-gray industrial CAD clay
            double specPow = 28.0, specStr = 0.28;
            if (hitZone == CarZone::WheelTyre) {
              baseCol = {46.0, 48.0, 54.0};
              specPow = 14.0;
              specStr = 0.14;
            } else if (hitZone == CarZone::WindscreenGlass || hitZone == CarZone::SideGlass) {
              baseCol = {56.0, 74.0, 96.0};
              specPow = 64.0;
              specStr = 0.65;
            } else if (hitZone == CarZone::DiffuserExhaust || hitZone == CarZone::RockerSill) {
              baseCol = {82.0, 88.0, 98.0};
              specStr = 0.18;
            } else if (hitZone == CarZone::HeadlightBucket) {
              baseCol = {232.0, 238.0, 246.0};
              specPow = 48.0;
              specStr = 0.50;
            } else if (hitZone == CarZone::RearFasciaTaillight) {
              baseCol = {178.0, 54.0, 62.0};
              specPow = 36.0;
              specStr = 0.40;
            } else if (hitZone == CarZone::RoofCanopy) {
              baseCol = {184.0, 192.0, 204.0};
            }

            const double ndl = std::max(0.0, dot(n, keyDir));
            const double fill = std::max(0.0, dot(n, fillDir));
            const double ao = calcAO(sdf, hitPos, n, includeWheels);
            const double sh = (ndl > 0.05 && !cam.ortho) ? calcSoftShadow(sdf, hitPos + n * 1.5, keyDir, 380.0, includeWheels) : 1.0;
            const Vec3 hVec = normalized(keyDir - rd);
            const double spec = std::pow(std::max(0.0, dot(n, hVec)), specPow) * specStr * sh;
            const double fres = std::pow(clampd(1.0 - std::max(0.0, dot(n, -rd)), 0.0, 1.0), 3.0) * 0.14;

            const double lit = 0.30 * ao + 0.62 * ndl * sh + 0.18 * fill * ao;
            cr = clampd(baseCol[0] * lit + (spec + fres) * 255.0, 0.0, 255.0);
            cg = clampd(baseCol[1] * lit + (spec + fres) * 255.0, 0.0, 255.0);
            cb = clampd(baseCol[2] * lit + (spec + fres) * 255.0, 0.0, 255.0);
          }
        } else if (!cam.ortho && mode == ShadeMode::Clay && rd.y > 0.01) {
          // Subtle soft floor shadow under the car in perspective views!
          const double tg = (groundY - ro.y) / rd.y;
          if (tg > 0.0 && tg < 4500.0) {
            const Vec3 gp = ro + rd * tg;
            const double gx = std::abs(gp.x), gz = std::abs(gp.z);
            if (gx < 550.0 && gz < 650.0) {
              const double sh = calcSoftShadow(sdf, gp + Vec3{0, -1.0, 0}, keyDir, 340.0, includeWheels);
              const double dNear = sdf.evalScene(gp + Vec3{0, -4.0, 0}).dist;
              const double contact = smoothstep(0.0, 48.0, dNear);
              const double fade = (1.0 - smoothstep(260.0, 540.0, gx)) * (1.0 - smoothstep(380.0, 640.0, gz));
              const double floorShade = 1.0 - fade * (0.28 * (1.0 - sh) + 0.24 * (1.0 - contact));
              cr *= floorShade;
              cg *= floorShade;
              cb *= floorShade;
            }
          }
        }
        (void)hitT;
        img.setPixel(px, py, static_cast<uint8_t>(cr), static_cast<uint8_t>(cg), static_cast<uint8_t>(cb));
      }
    }
  };

  for (unsigned ti = 0; ti < nThreads; ++ti) {
    const int y0 = static_cast<int>((h * ti) / nThreads);
    const int y1 = static_cast<int>((h * (ti + 1)) / nThreads);
    workers.emplace_back(renderRows, y0, y1);
  }
  for (auto& th : workers) th.join();

  // Overlay Calibrated Stud/LDU Orthographic Ruler Grid (QUINTA Image #5 style!)
  if (cam.ortho && cam.hAxis != 0 && cam.vAxis != 0) {
    const double hCenter = (cam.hAxis == 'X') ? cam.target.x : cam.target.z;
    const double vCenter = (cam.vAxis == 'Y') ? cam.target.y : cam.target.z;
    const double hMin = hCenter - cam.orthoHalfW;
    const double hMax = hCenter + cam.orthoHalfW;
    const double vMin = vCenter - cam.orthoHalfH;
    const double vMax = vCenter + cam.orthoHalfH;

    auto worldToScreenX = [&](double hv) -> int {
      const double u = ((hv - hCenter) * cam.hSign) / cam.orthoHalfW;
      return static_cast<int>(std::llround((u + 1.0) * 0.5 * w));
    };
    auto worldToScreenY = [&](double vv) -> int {
      const double vNorm = ((vv - vCenter) * cam.vSign) / cam.orthoHalfH;
      return static_cast<int>(std::llround((1.0 - vNorm) * 0.5 * h));
    };

    // Vertical grid lines every 20 LDU (1 stud); bold red major lines every 80 LDU (4 studs)
    const int hStep0 = static_cast<int>(std::floor(hMin / 20.0)) * 20;
    const int hStep1 = static_cast<int>(std::ceil(hMax / 20.0)) * 20;
    for (int hv = hStep0; hv <= hStep1; hv += 20) {
      const int sx = worldToScreenX(hv);
      if (sx < 26 || sx >= w - 4) continue;
      const bool isZero = (hv == 0);
      const bool isMajor = (hv % 80 == 0);
      if (isZero) {
        img.drawVLine(sx, 0, h - 18, {205, 42, 48}, 0.72);
      } else if (isMajor) {
        img.drawVLine(sx, 0, h - 18, {212, 68, 72}, 0.42);
      } else {
        img.drawVLine(sx, 0, h - 18, {168, 178, 194}, 0.24);
      }
      if (isMajor && sx >= 68 && sx <= w - 20) {
        char buf[16];
        std::snprintf(buf, sizeof buf, "%d", hv / 20);  // Exact world stud coordinate!
        drawText(img, sx - 8, h - 12, buf, {148, 36, 42}, 1);
      }
    }

    // Horizontal grid lines every 20 LDU (or 24 LDU = 1 brick for Y axis!)
    const int vPitch = (cam.vAxis == 'Y') ? 24 : 20;
    const int vMajor = (cam.vAxis == 'Y') ? 48 : 80;
    const int vStep0 = static_cast<int>(std::floor(vMin / vPitch)) * vPitch;
    const int vStep1 = static_cast<int>(std::ceil(vMax / vPitch)) * vPitch;
    for (int vv = vStep0; vv <= vStep1; vv += vPitch) {
      const int sy = worldToScreenY(vv);
      if (sy < 6 || sy >= h - 18) continue;
      const bool isZero = (vv == 0);
      const bool isMajor = (vv % vMajor == 0);
      if (isZero) {
        img.drawHLine(22, w - 1, sy, {205, 42, 48}, 0.72);
      } else if (isMajor) {
        img.drawHLine(22, w - 1, sy, {212, 68, 72}, 0.42);
      } else {
        img.drawHLine(22, w - 1, sy, {168, 178, 194}, 0.24);
      }
      if (isMajor) {
        char buf[16];
        if (cam.vAxis == 'Y') {
          // Display height ABOVE ground in bricks or LDU
          std::snprintf(buf, sizeof buf, "%+d", -vv / 24);
        } else {
          std::snprintf(buf, sizeof buf, "%d", vv / 20);
        }
        drawText(img, 3, sy - 3, buf, {148, 36, 42}, 1);
      }
    }

    // Ground plane green line & axle crosshairs on side/front/rear elevations!
    if (cam.vAxis == 'Y') {
      const int gy = worldToScreenY(groundY);
      if (gy >= 0 && gy < h - 16) {
        img.drawHLine(22, w - 1, gy, {36, 152, 74}, 0.85);
        img.drawHLine(22, w - 1, gy + 1, {36, 152, 74}, 0.55);
      }
      if (cam.hAxis == 'Z') {
        const int ay = worldToScreenY(sdf.params().axleY);
        for (double za : {sdf.params().zFrontAxle, sdf.params().zRearAxle}) {
          const int axPx = worldToScreenX(za);
          img.drawVLine(axPx, ay - 14, ay + 14, {32, 118, 224}, 0.90);
          img.drawHLine(axPx - 14, axPx + 14, ay, {32, 118, 224}, 0.90);
        }
      }
    }
    // Axis unit tag in bottom-left corner
    std::string axTag;
    axTag.push_back(cam.hAxis);
    axTag += "(S)/";
    axTag.push_back(cam.vAxis);
    axTag += (cam.vAxis == 'Y') ? "(B)" : "(S)";
    drawText(img, 3, h - 11, axTag, {60, 68, 82}, 1);
  }

  return img;
}

}  // namespace

bool renderCarSdfSheet(const CarSdf& sdf, const std::filesystem::path& outPng, const CarSdfSheetOptions& opts,
                       int* outElapsedMs) {
  const auto t0 = Clock::now();
  const int pw = std::max(240, opts.panelW);
  const int ph = std::max(180, opts.panelH);
  const Box b = sdf.bounds(opts.includeWheels);
  const Vec3 center = (b.min + b.max) * 0.5;
  const Vec3 span = b.max - b.min;
  const double maxSpan = std::max({span.x, span.y, span.z, 220.0});
  const double d = maxSpan * 1.48;
  const double aspect = static_cast<double>(pw) / ph;
  const CarProportionReport rep = sdf.checkProportions();

  struct ShotDef {
    std::string label;
    PanelCamera cam;
    ShadeMode mode;
  };

  const double orthoSideHalfW = std::max(span.z * 0.64, 210.0);
  const double orthoSideHalfH = orthoSideHalfW / aspect;
  const double orthoEndHalfW = std::max(span.x * 0.90, 130.0);
  const double orthoEndHalfH = orthoEndHalfW / aspect;
  const double orthoTopHalfW = std::max(span.z * 0.64, 210.0);
  const double orthoTopHalfH = orthoTopHalfW / aspect;

  std::vector<ShotDef> shots = {
      // 1. Perspective Front 3/4 Clay
      {"1. FRONT 3/4 CLAY (STAGE-0 SDF)",
       {false, {center.x + d * 0.66, center.y - d * 0.28, center.z - d * 0.72}, center, {0, -1, 0}, 32.0, 0, 0, 0, 0, 1, 1},
       ShadeMode::Clay},
      // 2. Perspective Rear 3/4 Clay
      {"2. REAR 3/4 CLAY (STAGE-0 SDF)",
       {false, {center.x - d * 0.66, center.y - d * 0.28, center.z + d * 0.72}, center, {0, -1, 0}, 32.0, 0, 0, 0, 0, 1, 1},
       ShadeMode::Clay},
      // 3. Calibrated Ortho Front Elevation (right = +X on viewer's left -> hSign = +1 maps +X right!)
      {"3. ORTHO FRONT + STUD RULER GRID",
       {true, {0.0, center.y, center.z - 1200.0}, {0.0, center.y, 0.0}, {0, -1, 0}, 32.0, orthoEndHalfW, orthoEndHalfH, 'X', 'Y', -1.0, -1.0},
       ShadeMode::Clay},
      // 4. Calibrated Ortho Side Elevation (+X looking toward -X; front -Z is on LEFT -> hSign = +1!)
      {"4. ORTHO SIDE + STUD/BRICK RULER GRID",
       {true, {center.x + 1200.0, center.y, center.z}, {0.0, center.y, center.z}, {0, -1, 0}, 32.0, orthoSideHalfW, orthoSideHalfH, 'Z', 'Y', 1.0, -1.0},
       ShadeMode::Clay},
      // 5. Calibrated Ortho Top Plan View (front -Z on LEFT, matching Ortho Side directly above!)
      {"5. ORTHO TOP PLAN + STUD RULER GRID",
       {true, {0.0, center.y - 1200.0, center.z}, {0.0, 0.0, center.z}, {-1, 0, 0}, 32.0, orthoTopHalfW, orthoTopHalfH, 'Z', 'X', 1.0, -1.0},
       ShadeMode::Clay},
      // 6. Calibrated Ortho Rear Elevation
      {"6. ORTHO REAR + STUD RULER GRID",
       {true, {0.0, center.y, center.z + 1200.0}, {0.0, center.y, 0.0}, {0, -1, 0}, 32.0, orthoEndHalfW, orthoEndHalfH, 'X', 'Y', 1.0, -1.0},
       ShadeMode::Clay},
      // 7. Surface Normal Map (exposes compound curves, tumblehome & creases)
      {"7. SURFACE NORMAL MAP (RGB = N)",
       {false, {center.x + d * 0.64, center.y - d * 0.30, center.z - d * 0.70}, center, {0, -1, 0}, 32.0, 0, 0, 0, 0, 1, 1},
       ShadeMode::NormalMap},
      // 8. SubAssembly Color-ID Decomposition Map
      {"8. SUBASSEMBLY COLOR-ID MAP (16 ZONES)",
       {false, {center.x + d * 0.64, center.y - d * 0.30, center.z - d * 0.70}, center, {0, -1, 0}, 32.0, 0, 0, 0, 0, 1, 1},
       ShadeMode::ZoneId},
  };

  const int cols = 4, rows = 2;
  const int pad = 12, hdrH = 52, lblH = 24, footH = 34;
  const int sheetW = cols * pw + (cols + 1) * pad;
  const int sheetH = hdrH + rows * (ph + lblH) + (rows + 1) * pad + footH;
  ImageBuf sheet(sheetW, sheetH, {232, 236, 242});

  // Top dark CAD title banner with verified quantitative automotive metrics!
  sheet.fillRect(0, 0, sheetW, hdrH, {22, 26, 34});
  const std::string title = opts.title.empty() ? ("FORGE V3 STAGE-0 CAR SDF: " + sdf.params().name) : opts.title;
  drawText(sheet, 16, 10, title, {242, 246, 252}, 2);
  char statsBuf[256];
  std::snprintf(statsBuf, sizeof statsBuf,
                "W=%.1fS  L=%.1fS  H=%.2fB  |  H/W=%.3f  L/W=%.2f  WB=%.1fS  ROOF/W=%.0f%%  ARCH-MARGIN F=%.0f/R=%.0f LDU  |  GATE: %s",
                rep.widthStuds, rep.lengthStuds, rep.heightBricks, rep.hOverW, rep.lOverW, rep.wheelbaseLdu / 20.0,
                rep.roofWidthRatio * 100.0, rep.frontFenderArchMargin, rep.rearFenderArchMargin,
                rep.pass ? "PASS" : "WARN");
  drawText(sheet, 16, 34, statsBuf, rep.pass ? std::array<uint8_t, 3>{112, 234, 152} : std::array<uint8_t, 3>{250, 178, 88}, 1);

  for (size_t i = 0; i < shots.size(); ++i) {
    const int r = static_cast<int>(i) / cols;
    const int c = static_cast<int>(i) % cols;
    const int x = pad + c * (pw + pad);
    const int y = hdrH + pad + r * (ph + lblH + pad);
    sheet.fillRect(x, y, x + pw, y + lblH, {38, 44, 56});
    drawText(sheet, x + 10, y + 8, shots[i].label, {236, 240, 248}, 1);

    ImageBuf panel = renderPanel(sdf, pw, ph, shots[i].cam, shots[i].mode, opts.includeWheels, b);
    sheet.blit(panel, x, y + lblH);
    sheet.drawRectBorder(x, y, x + pw, y + lblH + ph, {180, 188, 200});
  }

  // Bottom color-ID zone legend strip
  const int ly = sheetH - footH;
  sheet.fillRect(0, ly, sheetW, sheetH, {28, 32, 42});
  int lx = 14;
  const CarZone legendZones[] = {
      CarZone::FrontBumperSplitter, CarZone::HeadlightBucket, CarZone::FrontFenderArch, CarZone::HoodBonnet,
      CarZone::DoorFlank,           CarZone::RockerSill,      CarZone::WindscreenGlass, CarZone::APillarMirror,
      CarZone::RoofCanopy,          CarZone::CPillarSail,     CarZone::SideGlass,       CarZone::RearQuarterArch,
      CarZone::RearDeckWing,        CarZone::RearFasciaTaillight, CarZone::DiffuserExhaust,
  };
  for (CarZone cz : legendZones) {
    const auto col = carZoneColor(cz);
    sheet.fillRect(lx, ly + 11, lx + 12, ly + 23, col);
    const std::string nm = carZoneName(cz);
    drawText(sheet, lx + 16, ly + 14, nm, {218, 224, 234}, 1);
    lx += 24 + static_cast<int>(nm.size()) * 6;
    if (lx > sheetW - 100) break;
  }

  const bool ok = writePng(outPng, sheet);
  if (outElapsedMs) {
    *outElapsedMs = static_cast<int>(std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - t0).count());
  }
  return ok;
}

}  // namespace bm::gen::forge
