#include "bm/gen/forge/sdf_diagnostics.h"

#include <miniz.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <limits>
#include <map>
#include <set>
#include <thread>
#include <unordered_map>
#include "bm/gen/car8/export.h"

namespace bm::gen::forge {
namespace {

using Clock = std::chrono::steady_clock;

inline double clampd(double v, double lo, double hi) { return std::max(lo, std::min(hi, v)); }

// Standard LDraw colour code -> sRGB lookup for crisp diagnostic renders.
std::array<uint8_t, 3> ldrawColorRgb(int code) {
  switch (code) {
    case 0:   return {34, 38, 44};     // Black
    case 1:   return {30, 90, 168};    // Blue
    case 2:   return {35, 120, 65};    // Green
    case 4:   return {201, 26, 9};     // Red
    case 7:   return {155, 161, 157};  // Light Gray
    case 8:   return {109, 110, 92};   // Dark Gray
    case 14:  return {242, 205, 55};   // Yellow
    case 15:  return {244, 246, 248};  // White
    case 19:  return {228, 205, 158};  // Tan
    case 25:  return {254, 138, 24};   // Orange
    case 26:  return {146, 57, 120};   // Magenta
    case 27:  return {187, 233, 11};   // Lime
    case 28:  return {149, 138, 115};  // Dark Tan
    case 36:  return {201, 26, 9};     // Trans-Red
    case 40:  return {68, 76, 88};     // Trans-Black (Smoked Glass)
    case 41:  return {118, 178, 230};  // Trans-Medium Blue
    case 42:  return {160, 224, 248};  // Trans-Light Blue
    case 46:  return {245, 205, 47};   // Trans-Yellow
    case 47:  return {222, 232, 242};  // Trans-Clear
    case 57:  return {240, 143, 28};   // Trans-Neon Orange
    case 70:  return {88, 42, 18};     // Reddish Brown
    case 71:  return {160, 165, 169};  // Light Bluish Gray
    case 72:  return {108, 110, 104};  // Dark Bluish Gray
    case 154: return {114, 14, 15};    // New Dark Red
    case 179: return {172, 178, 186};  // Flat Silver
    case 182: return {240, 143, 28};   // Trans-Orange
    case 191: return {248, 187, 61};   // Bright Light Orange
    case 212: return {134, 193, 225};  // Bright Light Blue
    case 272: return {13, 50, 91};     // Dark Blue
    case 288: return {24, 70, 50};     // Dark Green
    case 297: return {180, 132, 85};   // Pearl Gold
    case 308: return {53, 33, 0};      // Dark Brown
    case 320: return {114, 14, 15};    // Dark Red
    case 321: return {7, 139, 201};    // Dark Azure
    case 322: return {54, 174, 191};   // Medium Azure
    case 323: return {173, 195, 192};  // Light Aqua
    case 383: return {218, 224, 230};  // Chrome Silver
    default:  return {180, 184, 190};
  }
}

std::array<uint8_t, 3> groupColorPalette(int idx) {
  static constexpr std::array<std::array<uint8_t, 3>, 18> kPal = {{
      {72, 142, 228},  {232, 92, 68},   {68, 184, 104},  {242, 178, 44},
      {162, 98, 228},  {56, 196, 198},  {236, 96, 168},  {128, 208, 66},
      {240, 134, 48},  {96, 120, 236},  {218, 68, 92},   {74, 174, 154},
      {198, 132, 240}, {214, 198, 58},  {112, 164, 214}, {230, 122, 126},
      {94, 192, 138},  {172, 156, 114},
  }};
  return kPal[static_cast<size_t>(idx) % kPal.size()];
}

/// Maps absolute SDF error (LDU) to intuitive CAD inspection heatmap RGB:
///   0..2 LDU  -> Deep Blue -> Cyan-Blue (exact fit)
///   2..4 LDU  -> Cyan-Blue -> Emerald Green (tight collector fit)
///   4..7 LDU  -> Green -> Bright Amber Yellow (moderate deviation)
///   7..12+LDU -> Yellow -> Vivid Crimson Red (bad error / protrusion)
std::array<uint8_t, 3> errorHeatmapRgb(double absErrLdu) {
  auto lerpCol = [](std::array<double, 3> a, std::array<double, 3> b, double t) -> std::array<uint8_t, 3> {
    t = clampd(t, 0.0, 1.0);
    return {
        static_cast<uint8_t>(a[0] + (b[0] - a[0]) * t),
        static_cast<uint8_t>(a[1] + (b[1] - a[1]) * t),
        static_cast<uint8_t>(a[2] + (b[2] - a[2]) * t),
    };
  };
  if (absErrLdu <= 2.0) return lerpCol({26, 92, 224}, {36, 192, 220}, absErrLdu / 2.0);
  if (absErrLdu <= 4.0) return lerpCol({36, 192, 220}, {52, 204, 108}, (absErrLdu - 2.0) / 2.0);
  if (absErrLdu <= 7.0) return lerpCol({52, 204, 108}, {248, 208, 42}, (absErrLdu - 4.0) / 3.0);
  return lerpCol({248, 208, 42}, {232, 34, 42}, (absErrLdu - 7.0) / 5.0);
}

// Minimal 5x7 font & Image buffer (self-contained in this translation unit)
struct Img {
  int w = 0, h = 0;
  std::vector<uint8_t> rgb;

  Img(int width, int height, std::array<uint8_t, 3> bg = {246, 248, 251})
      : w(width), h(height), rgb(static_cast<size_t>(width) * height * 3) {
    for (int i = 0; i < w * h; ++i) {
      rgb[static_cast<size_t>(i) * 3 + 0] = bg[0];
      rgb[static_cast<size_t>(i) * 3 + 1] = bg[1];
      rgb[static_cast<size_t>(i) * 3 + 2] = bg[2];
    }
  }

  void setPixel(int x, int y, uint8_t r, uint8_t g, uint8_t b) {
    if (x < 0 || x >= w || y < 0 || y >= h) return;
    const size_t i = (static_cast<size_t>(y) * w + x) * 3;
    rgb[i + 0] = r;
    rgb[i + 1] = g;
    rgb[i + 2] = b;
  }

  void blendPixel(int x, int y, uint8_t r, uint8_t g, uint8_t b, double a) {
    if (x < 0 || x >= w || y < 0 || y >= h) return;
    const size_t i = (static_cast<size_t>(y) * w + x) * 3;
    a = clampd(a, 0.0, 1.0);
    rgb[i + 0] = static_cast<uint8_t>(rgb[i + 0] * (1.0 - a) + r * a);
    rgb[i + 1] = static_cast<uint8_t>(rgb[i + 1] * (1.0 - a) + g * a);
    rgb[i + 2] = static_cast<uint8_t>(rgb[i + 2] * (1.0 - a) + b * a);
  }

  void fillRect(int x0, int y0, int x1, int y1, std::array<uint8_t, 3> c) {
    for (int y = std::max(0, y0); y < std::min(h, y1); ++y)
      for (int x = std::max(0, x0); x < std::min(w, x1); ++x) setPixel(x, y, c[0], c[1], c[2]);
  }

  void drawHLine(int x0, int x1, int y, std::array<uint8_t, 3> c, double a = 1.0) {
    if (y < 0 || y >= h) return;
    for (int x = std::max(0, x0); x <= std::min(w - 1, x1); ++x) blendPixel(x, y, c[0], c[1], c[2], a);
  }

  void drawVLine(int x, int y0, int y1, std::array<uint8_t, 3> c, double a = 1.0) {
    if (x < 0 || x >= w) return;
    for (int y = std::max(0, y0); y <= std::min(h - 1, y1); ++y) blendPixel(x, y, c[0], c[1], c[2], a);
  }

  void drawBorder(int x0, int y0, int x1, int y1, std::array<uint8_t, 3> c) {
    drawHLine(x0, x1 - 1, y0, c);
    drawHLine(x0, x1 - 1, y1 - 1, c);
    drawVLine(x0, y0, y1 - 1, c);
    drawVLine(x1 - 1, y0, y1 - 1, c);
  }

  void blit(const Img& src, int dx, int dy) {
    for (int y = 0; y < src.h; ++y) {
      if (dy + y < 0 || dy + y >= h) continue;
      for (int x = 0; x < src.w; ++x) {
        if (dx + x < 0 || dx + x >= w) continue;
        const size_t si = (static_cast<size_t>(y) * src.w + x) * 3;
        setPixel(dx + x, dy + y, src.rgb[si], src.rgb[si + 1], src.rgb[si + 2]);
      }
    }
  }
};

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
    case '<': return {0x02, 0x04, 0x08, 0x10, 0x08, 0x04, 0x02};
    case '>': return {0x08, 0x04, 0x02, 0x01, 0x02, 0x04, 0x08};
    default:  return {0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00};
  }
}

void drawText(Img& img, int x, int y, const std::string& text, std::array<uint8_t, 3> col, int scale = 1) {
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

bool writePng(const std::filesystem::path& path, const Img& img) {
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

struct WorldTri {
  Vec3 a, b, c;
  Vec3 n;
  std::array<uint8_t, 3> legoRgb;
  std::array<uint8_t, 3> groupRgb;
  int pieceIdx = 0;
};

struct Cam {
  bool ortho = false;
  Vec3 eye{};
  Vec3 target{};
  Vec3 up{0, -1, 0};
  double fovDeg = 32.0;
  double orthoHalfW = 460.0;
  double orthoHalfH = 300.0;
  char hAxis = 0;
  char vAxis = 0;
  double hSign = 1.0;
  double vSign = 1.0;
};

struct RasterResult {
  Img img;
  std::vector<float> zbuf;
  std::vector<Vec3> wpos;
  std::vector<Vec3> wnorm;
  std::vector<int32_t> pid;  // -1 = background
};

enum class RasterMode { LegoColor, GroupId, ErrorHeatmap };

bool intersectBox(const Vec3& ro, const Vec3& rd, const Box& b, double& t0, double& t1) {
  double tmin = 0.0, tmax = 1e6;
  const double roA[3] = {ro.x, ro.y, ro.z};
  const double rdA[3] = {rd.x, rd.y, rd.z};
  const double bmin[3] = {b.min.x, b.min.y, b.min.z};
  const double bmax[3] = {b.max.x, b.max.y, b.max.z};
  for (int i = 0; i < 3; ++i) {
    if (std::abs(rdA[i]) < 1e-9) {
      if (roA[i] < bmin[i] || roA[i] > bmax[i]) return false;
    } else {
      const double inv = 1.0 / rdA[i];
      double a = (bmin[i] - roA[i]) * inv;
      double c = (bmax[i] - roA[i]) * inv;
      if (a > c) std::swap(a, c);
      tmin = std::max(tmin, a);
      tmax = std::min(tmax, c);
      if (tmin > tmax) return false;
    }
  }
  t0 = tmin;
  t1 = tmax;
  return true;
}

RasterResult rasterizeLego(const std::vector<WorldTri>& tris, int w, int h, const Cam& cam, RasterMode mode,
                           const CarSdf* carSdf = nullptr, const Box* sdfBox = nullptr,
                           double* outOrthoIou = nullptr, bool drawSdfContour = false) {
  const std::array<uint8_t, 3> bg =
      (mode == RasterMode::ErrorHeatmap) ? std::array<uint8_t, 3>{26, 29, 36} : std::array<uint8_t, 3>{244, 246, 250};
  RasterResult res{Img(w, h, bg), std::vector<float>(static_cast<size_t>(w) * h, 1e30f),
                   std::vector<Vec3>(static_cast<size_t>(w) * h), std::vector<Vec3>(static_cast<size_t>(w) * h),
                   std::vector<int32_t>(static_cast<size_t>(w) * h, -1)};

  const Vec3 fwd = normalized(cam.target - cam.eye);
  const Vec3 right = normalized(cross(fwd, cam.up));
  const Vec3 trueUp = normalized(cross(right, fwd));
  const double aspect = static_cast<double>(w) / std::max(1, h);
  const double tanHalf = std::tan(cam.fovDeg * 0.5 * 3.14159265358979323846 / 180.0);

  auto project = [&](const Vec3& p, double& sx, double& sy, double& depth) -> bool {
    const Vec3 rel = p - cam.eye;
    const double cx = dot(rel, right);
    const double cy = dot(rel, trueUp);
    const double cz = dot(rel, fwd);
    if (cz <= 1.0) return false;
    depth = cz;
    double ndcX = 0.0, ndcY = 0.0;
    if (cam.ortho) {
      ndcX = cx / cam.orthoHalfW;
      ndcY = cy / cam.orthoHalfH;
    } else {
      ndcX = cx / (cz * aspect * tanHalf);
      ndcY = cy / (cz * tanHalf);
    }
    sx = (ndcX + 1.0) * 0.5 * w;
    sy = (1.0 - ndcY) * 0.5 * h;
    return true;
  };

  const Vec3 keyDir = normalized({0.55, -0.78, -0.45});
  const Vec3 fillDir = normalized({-0.65, -0.35, 0.55});

  for (const WorldTri& t : tris) {
    double x0, y0, z0, x1, y1, z1, x2, y2, z2;
    if (!project(t.a, x0, y0, z0) || !project(t.b, x1, y1, z1) || !project(t.c, x2, y2, z2)) continue;

    const double area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0);
    if (std::abs(area) < 0.05) continue;
    const double invArea = 1.0 / area;

    const int minX = std::max(0, static_cast<int>(std::floor(std::min({x0, x1, x2}))));
    const int maxX = std::min(w - 1, static_cast<int>(std::ceil(std::max({x0, x1, x2}))));
    const int minY = std::max(0, static_cast<int>(std::floor(std::min({y0, y1, y2}))));
    const int maxY = std::min(h - 1, static_cast<int>(std::ceil(std::max({y0, y1, y2}))));
    if (minX > maxX || minY > maxY) continue;

    // Two-sided normal facing camera (handles non-BFC LDraw subparts cleanly)
    Vec3 n = t.n;
    if (dot(n, fwd) > 0.0) n = -n;
    const double ndl = std::max(0.0, dot(n, keyDir));
    const double fill = std::max(0.0, dot(n, fillDir));
    const double shade = clampd(0.36 + 0.56 * ndl + 0.16 * fill, 0.28, 1.08);
    const auto baseRgb = (mode == RasterMode::GroupId) ? t.groupRgb : t.legoRgb;
    const uint8_t cr = static_cast<uint8_t>(clampd(baseRgb[0] * shade, 0.0, 255.0));
    const uint8_t cg = static_cast<uint8_t>(clampd(baseRgb[1] * shade, 0.0, 255.0));
    const uint8_t cb = static_cast<uint8_t>(clampd(baseRgb[2] * shade, 0.0, 255.0));

    for (int py = minY; py <= maxY; ++py) {
      const double pyc = py + 0.5;
      for (int px = minX; px <= maxX; ++px) {
        const double pxc = px + 0.5;
        const double w0 = ((x1 - pxc) * (y2 - pyc) - (x2 - pxc) * (y1 - pyc)) * invArea;
        const double w1 = ((x2 - pxc) * (y0 - pyc) - (x0 - pxc) * (y2 - pyc)) * invArea;
        const double w2 = 1.0 - w0 - w1;
        if (w0 < -1e-4 || w1 < -1e-4 || w2 < -1e-4) continue;

        const float depth = static_cast<float>(w0 * z0 + w1 * z1 + w2 * z2);
        const size_t idx = static_cast<size_t>(py) * w + px;
        if (depth < res.zbuf[idx]) {
          res.zbuf[idx] = depth;
          res.pid[idx] = t.pieceIdx;
          res.wnorm[idx] = n;
          res.wpos[idx] = t.a * w0 + t.b * w1 + t.c * w2;
          if (mode != RasterMode::ErrorHeatmap) {
            res.img.setPixel(px, py, cr, cg, cb);
          }
        }
      }
    }
  }

  // Subtle brick-boundary edge darkening so individual LEGO pieces read razor-clearly!
  if (mode != RasterMode::ErrorHeatmap) {
    for (int py = 1; py < h - 1; ++py) {
      for (int px = 1; px < w - 1; ++px) {
        const size_t idx = static_cast<size_t>(py) * w + px;
        const int32_t me = res.pid[idx];
        if (me < 0) continue;
        if (res.pid[idx + 1] != me || res.pid[idx + w] != me) {
          res.img.blendPixel(px, py, 20, 24, 30, 0.24);
        }
      }
    }
  }

  // Error Heatmap Mode OR Orthographic Target-SDF Silhouette IoU + Cyan Contour Overlay!
  if (carSdf && sdfBox && (mode == RasterMode::ErrorHeatmap || outOrthoIou != nullptr || drawSdfContour)) {
    Box marchBox = *sdfBox;
    marchBox.min = marchBox.min - Vec3{14.0, 14.0, 14.0};
    marchBox.max = marchBox.max + Vec3{14.0, 14.0, 14.0};

    std::vector<uint8_t> sdfMask(static_cast<size_t>(w) * h, 0);
    const unsigned nThreads = std::max(1u, std::min(8u, std::thread::hardware_concurrency()));
    std::vector<std::thread> workers;
    workers.reserve(nThreads);

    auto procRows = [&](int y0, int y1) {
      for (int py = y0; py < y1; ++py) {
        const double v = 1.0 - 2.0 * (py + 0.5) / h;
        for (int px = 0; px < w; ++px) {
          const double u = 2.0 * (px + 0.5) / w - 1.0;
          const size_t idx = static_cast<size_t>(py) * w + px;
          Vec3 ro, rd;
          if (cam.ortho) {
            ro = cam.eye + right * (u * cam.orthoHalfW) + trueUp * (v * cam.orthoHalfH);
            rd = fwd;
          } else {
            ro = cam.eye;
            rd = normalized(fwd + right * (u * aspect * tanHalf) + trueUp * (v * tanHalf));
          }

          bool hitSdf = false;
          double sdfT = 1e6;
          Vec3 sdfPos{};
          double tb0 = 0.0, tb1 = 0.0;
          if (intersectBox(ro, rd, marchBox, tb0, tb1)) {
            double t = std::max(0.0, tb0);
            for (int step = 0; step < 72 && t <= tb1; ++step) {
              const Vec3 p = ro + rd * t;
              const double d = carSdf->evalScene(p).dist;
              if (d < 0.7) {
                hitSdf = true;
                sdfT = t;
                sdfPos = p;
                break;
              }
              t += std::max(0.7, d);
            }
          }
          if (hitSdf) sdfMask[idx] = 1;

          if (mode == RasterMode::ErrorHeatmap) {
            const bool hasLego = (res.pid[idx] >= 0);
            if (hasLego) {
              const Vec3 lp = res.wpos[idx];
              const double dSdf = carSdf->evalScene(lp).dist;
              const double absErr = std::abs(dSdf);
              // Check if target SDF sits significantly IN FRONT of the recessed LEGO surface (missing cover!)
              if (hitSdf && (res.zbuf[idx] - sdfT) > 14.0 && absErr > 7.5) {
                const Vec3 sn = carSdf->normalScene(sdfPos, 1.0);
                const double sh = 0.45 + 0.55 * std::max(0.0, dot(sn, keyDir));
                res.img.setPixel(px, py, static_cast<uint8_t>(250 * sh), static_cast<uint8_t>(38 * sh),
                                 static_cast<uint8_t>(210 * sh));
              } else {
                const auto hc = errorHeatmapRgb(absErr);
                const Vec3 ln = res.wnorm[idx];
                const double sh = 0.48 + 0.52 * std::max(0.0, dot(ln, keyDir));
                res.img.setPixel(px, py, static_cast<uint8_t>(clampd(hc[0] * sh, 0, 255)),
                                 static_cast<uint8_t>(clampd(hc[1] * sh, 0, 255)),
                                 static_cast<uint8_t>(clampd(hc[2] * sh, 0, 255)));
              }
            } else if (hitSdf) {
              // Missing target Car SDF surface (air gap / uncovered body!) -> VIVID MAGENTA!
              const Vec3 sn = carSdf->normalScene(sdfPos, 1.0);
              const double sh = 0.45 + 0.55 * std::max(0.0, dot(sn, keyDir));
              res.img.setPixel(px, py, static_cast<uint8_t>(250 * sh), static_cast<uint8_t>(42 * sh),
                               static_cast<uint8_t>(214 * sh));
            }
          }
        }
      }
    };

    for (unsigned ti = 0; ti < nThreads; ++ti) {
      const int y0 = static_cast<int>((h * ti) / nThreads);
      const int y1 = static_cast<int>((h * (ti + 1)) / nThreads);
      workers.emplace_back(procRows, y0, y1);
    }
    for (auto& th : workers) th.join();

    if (outOrthoIou) {
      size_t inter = 0, uni = 0;
      for (size_t i = 0; i < sdfMask.size(); ++i) {
        const bool a = (res.pid[i] >= 0);
        const bool b = (sdfMask[i] != 0);
        if (a && b) ++inter;
        if (a || b) ++uni;
      }
      *outOrthoIou = uni > 0 ? (static_cast<double>(inter) / static_cast<double>(uni)) : 0.0;
    }

    if (drawSdfContour && mode != RasterMode::ErrorHeatmap) {
      // Crisp 2px Cyan silhouette outline of the Target Car SDF overlaid directly on the LEGO ortho view!
      for (int py = 1; py < h - 1; ++py) {
        for (int px = 1; px < w - 1; ++px) {
          const size_t i = static_cast<size_t>(py) * w + px;
          if (!sdfMask[i]) continue;
          if (!sdfMask[i - 1] || !sdfMask[i + 1] || !sdfMask[i - w] || !sdfMask[i + w]) {
            res.img.setPixel(px, py, 0, 206, 232);
            res.img.blendPixel(px + 1, py, 0, 206, 232, 0.7);
            res.img.blendPixel(px, py + 1, 0, 206, 232, 0.7);
          }
        }
      }
    }
  }

  // Calibrated Stud/Brick Ruler Grid overlay for orthographic elevations
  if (cam.ortho && cam.hAxis != 0 && cam.vAxis != 0) {
    const double hCenter = (cam.hAxis == 'X') ? cam.target.x : cam.target.z;
    const double vCenter = (cam.vAxis == 'Y') ? cam.target.y : cam.target.z;
    const double hMin = hCenter - cam.orthoHalfW;
    const double hMax = hCenter + cam.orthoHalfW;
    const double vMin = vCenter - cam.orthoHalfH;
    const double vMax = vCenter + cam.orthoHalfH;

    auto w2sx = [&](double hv) -> int {
      return static_cast<int>(std::llround((((hv - hCenter) * cam.hSign) / cam.orthoHalfW + 1.0) * 0.5 * w));
    };
    auto w2sy = [&](double vv) -> int {
      return static_cast<int>(std::llround((1.0 - ((vv - vCenter) * cam.vSign) / cam.orthoHalfH) * 0.5 * h));
    };

    const int hs0 = static_cast<int>(std::floor(hMin / 20.0)) * 20;
    const int hs1 = static_cast<int>(std::ceil(hMax / 20.0)) * 20;
    for (int hv = hs0; hv <= hs1; hv += 20) {
      const int sx = w2sx(hv);
      if (sx < 26 || sx >= w - 4) continue;
      if (hv == 0) res.img.drawVLine(sx, 0, h - 18, {205, 42, 48}, 0.68);
      else if (hv % 80 == 0) res.img.drawVLine(sx, 0, h - 18, {212, 68, 72}, 0.36);
      else res.img.drawVLine(sx, 0, h - 18, {168, 178, 194}, 0.20);
      if (hv % 80 == 0 && sx >= 68 && sx <= w - 20) {
        char buf[16];
        std::snprintf(buf, sizeof buf, "%d", hv / 20);
        drawText(res.img, sx - 8, h - 12, buf, {148, 36, 42}, 1);
      }
    }

    const int vp = (cam.vAxis == 'Y') ? 24 : 20;
    const int vm = (cam.vAxis == 'Y') ? 48 : 80;
    const int vs0 = static_cast<int>(std::floor(vMin / vp)) * vp;
    const int vs1 = static_cast<int>(std::ceil(vMax / vp)) * vp;
    for (int vv = vs0; vv <= vs1; vv += vp) {
      const int sy = w2sy(vv);
      if (sy < 6 || sy >= h - 18) continue;
      if (vv == 0) res.img.drawHLine(22, w - 1, sy, {205, 42, 48}, 0.68);
      else if (vv % vm == 0) res.img.drawHLine(22, w - 1, sy, {212, 68, 72}, 0.36);
      else res.img.drawHLine(22, w - 1, sy, {168, 178, 194}, 0.20);
      if (vv % vm == 0) {
        char buf[16];
        std::snprintf(buf, sizeof buf, cam.vAxis == 'Y' ? "%+d" : "%d", cam.vAxis == 'Y' ? (-vv / 24) : (vv / 20));
        drawText(res.img, 3, sy - 3, buf, {148, 36, 42}, 1);
      }
    }

    if (cam.vAxis == 'Y' && carSdf) {
      const double groundY = carSdf->params().axleY + carSdf->params().tyreRadius;
      const int gy = w2sy(groundY);
      if (gy >= 0 && gy < h - 16) res.img.drawHLine(22, w - 1, gy, {36, 152, 74}, 0.85);
    }

    std::string axTag;
    axTag.push_back(cam.hAxis);
    axTag += "(S)/";
    axTag.push_back(cam.vAxis);
    axTag += (cam.vAxis == 'Y') ? "(B)" : "(S)";
    drawText(res.img, 3, h - 11, axTag, {60, 68, 82}, 1);
  }

  return res;
}

std::string stripPartStem(const std::string& raw) {
  std::string s = raw;
  for (char& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
  auto slash = s.rfind('/');
  if (slash != std::string::npos) s = s.substr(slash + 1);
  if (s.size() >= 4 && s.substr(s.size() - 4) == ".dat") s.resize(s.size() - 4);
  return s;
}

std::string classifyPartFamily(const std::string& stem, bool& outIsSculpted, bool& outIsSlab) {
  static const std::unordered_map<std::string, std::string> kKnown = {
      // Plain slabs (2x4/2x6/2x8/4x4/4x6/4x8 plates & bricks)
      {"3020", "plate"}, {"3795", "plate"}, {"3034", "plate"}, {"3031", "plate"}, {"3032", "plate"},
      {"3035", "plate"}, {"3036", "plate"}, {"3001", "brick"}, {"2456", "brick"}, {"3007", "brick"},
      // Smaller plates & bricks
      {"3024", "plate"}, {"3023", "plate"}, {"3623", "plate"}, {"3710", "plate"}, {"3666", "plate"},
      {"3460", "plate"}, {"3022", "plate"}, {"3021", "plate"}, {"2445", "plate"}, {"3832", "plate"},
      {"3028", "plate"}, {"3033", "plate"}, {"3005", "brick"}, {"3004", "brick"}, {"3622", "brick"},
      {"3010", "brick"}, {"3009", "brick"}, {"3008", "brick"}, {"3003", "brick"}, {"3002", "brick"},
      {"3065", "glass_panel"}, {"2362b", "glass_panel"}, {"87552", "glass_panel"},
      // Smooth tiles
      {"3070b", "tile"}, {"3069b", "tile"}, {"63864", "tile"}, {"2431", "tile"}, {"6636", "tile"},
      {"4162", "tile"}, {"3068b", "tile"}, {"87079", "tile"}, {"98138", "tile"}, {"25269", "tile"},
      {"35787", "wedge_tile"}, {"5091", "wedge_tile"}, {"5092", "wedge_tile"},
      // Curved slopes & bows
      {"11477", "curved_slope"}, {"15068", "curved_slope"}, {"93606", "curved_slope"}, {"24309", "curved_slope"},
      {"93273", "curved_slope"}, {"61678", "curved_slope"}, {"49307", "curved_slope"}, {"29119", "curved_wedge"},
      {"29120", "curved_wedge"}, {"24201", "curved_slope"}, {"6091", "curved_slope"}, {"80177", "curved_wedge"},
      {"80178", "curved_wedge"}, {"41747", "curved_wedge"}, {"41748", "curved_wedge"},
      // Straight & cheese slopes
      {"54200", "cheese_slope"}, {"85984", "cheese_slope"}, {"3040b", "straight_slope"}, {"3039", "straight_slope"},
      {"3037", "straight_slope"}, {"3044c", "straight_slope"}, {"3665", "inverted_slope"}, {"3660", "inverted_slope"},
      // Wedges & wing plates
      {"24299", "wedge_plate"}, {"24307", "wedge_plate"}, {"43722", "wedge_plate"}, {"43723", "wedge_plate"},
      {"41769", "wedge_plate"}, {"41770", "wedge_plate"}, {"54383", "wedge_plate"}, {"54384", "wedge_plate"},
      // Mudguards / wheel arches
      {"18974", "mudguard"}, {"3387", "mudguard"}, {"35789", "mudguard"}, {"62361", "mudguard"},
      {"50745", "mudguard"}, {"98282", "mudguard"}, {"49097", "mudguard"},
      // Running gear (wheels, rims, tyres, axles)
      {"30157", "running_gear"}, {"18976", "running_gear"}, {"18975", "running_gear"}, {"18977", "running_gear"},
      {"44309", "running_gear"}, {"56145", "running_gear"}, {"37195", "running_gear"}, {"3700", "running_gear"},
      {"3705", "running_gear"}, {"50945", "running_gear"}, {"58090", "running_gear"},
      // Windscreens / canopies
      {"65633", "windscreen"}, {"62360", "windscreen"}, {"6267", "windscreen"}, {"65735", "windscreen"},
      {"4176", "windscreen"}, {"84954", "windscreen"},
      // SNOT brackets, headlights, jumpers & modified bricks
      {"99207", "snot_mount"}, {"99780", "snot_mount"}, {"99781", "snot_mount"}, {"36840", "snot_mount"},
      {"36841", "snot_mount"}, {"4070", "snot_mount"}, {"87087", "snot_mount"}, {"22885", "snot_mount"},
      {"15573", "jumper"}, {"34103", "jumper"}, {"3794b", "jumper"}, {"44728", "snot_mount"},
      // Grilles, vents & round details
      {"2412b", "grille_vent"}, {"6141", "round_detail"}, {"4073", "round_detail"}, {"3062b", "round_detail"},
      {"4589", "round_detail"}, {"85861", "round_detail"}, {"4740", "round_detail"},
      // Hinges, clips & mirrors
      {"48336", "hinge_clip"}, {"60470b", "hinge_clip"}, {"2540", "hinge_clip"}, {"15712", "hinge_clip"},
      {"3937", "hinge_clip"}, {"3938", "hinge_clip"}, {"2429", "hinge_clip"}, {"2430", "hinge_clip"},
      {"32828", "hinge_clip"}, {"61252", "hinge_clip"},
      // Interior cockpit
      {"4079", "interior"}, {"3829c01", "interior"}, {"30663", "interior"}, {"3829", "interior"},
  };
  static const std::set<std::string> kSlabs = {
      "3020", "3795", "3034", "3031", "3032", "3035", "3036", "3001", "2456", "3007",
  };
  outIsSlab = (kSlabs.count(stem) > 0);
  auto it = kKnown.find(stem);
  const std::string fam = (it != kKnown.end()) ? it->second : "specialty";
  outIsSculpted = (fam == "tile" || fam == "wedge_tile" || fam == "curved_slope" || fam == "curved_wedge" ||
                   fam == "cheese_slope" || fam == "straight_slope" || fam == "inverted_slope" ||
                   fam == "wedge_plate" || fam == "mudguard" || fam == "windscreen" || fam == "grille_vent" ||
                   fam == "round_detail" || fam == "hinge_clip" || fam == "glass_panel");
  return fam;
}

}  // namespace

nlohmann::json LegoSdfReport::toJson() const {
  nlohmann::json pz = nlohmann::json::array();
  for (const auto& z : perZone) {
    pz.push_back({
        {"zone", z.zone},
        {"samples", z.sampleCount},
        {"mean_err_ldu", z.meanErrLdu},
        {"p95_err_ldu", z.p95ErrLdu},
        {"missing_pct", z.missingPct},
        {"worst_err_ldu", z.worstErrLdu},
        {"worst_point", {z.worstPoint.x, z.worstPoint.y, z.worstPoint.z}},
    });
  }
  return {
      {"pieces", pieces},
      {"unique_molds", uniqueMolds},
      {"distinct_families", distinctFamilies},
      {"snot_pct", snotPct},
      {"angled_pct", angledPct},
      {"exposed_stud_pct", exposedStudPct},
      {"part_entropy", partEntropy},
      {"curved_ratio", curvedRatio},
      {"slab_volume_pct", slabVolumePct},
      {"max_collinear_run", maxCollinearRun},
      {"mean_sdf_err_ldu", meanSdfErrLdu},
      {"p95_sdf_err_ldu", p95SdfErrLdu},
      {"mean_protrusion_ldu", meanProtrusionLdu},
      {"mean_normal_align", meanNormalAlign},
      {"reverse_mean_err_ldu", reverseMeanErrLdu},
      {"missing_surface_pct", missingSurfacePct},
      {"seam_gap_count", seamGapCount},
      {"iou_front", iouFront},
      {"iou_side", iouSide},
      {"iou_top", iouTop},
      {"iou_mean", iouMean},
      {"worst_zone", worstZone},
      {"worst_focus_point", {worstFocusPoint.x, worstFocusPoint.y, worstFocusPoint.z}},
      {"per_zone", pz},
      {"fidelity_pass", fidelityPass},
      {"notes", notes},
      {"elapsed_ms", elapsedMs},
  };
}

LegoSdfReport evaluateAndRenderPiecesDiagnostic(
    const std::vector<DiagnosticPiece>& pieces,
    ldraw::PartCache& cache,
    const CarSdf& carSdf,
    const std::filesystem::path& outPng,
    const DiagnosticSheetOptions& opts,
    double exposedStudPctOverride) {
  const auto t0 = Clock::now();
  LegoSdfReport rep;
  rep.pieces = static_cast<int>(pieces.size());
  if (pieces.empty()) {
    rep.notes.push_back("Assembly is empty");
    return rep;
  }

  // 1. Collect complexity, diversity, entropy, slab volume & world triangle soup!
  std::unordered_map<std::string, int> partCounts;
  std::set<std::string> families;
  std::map<std::string, int> groupIds;
  int snotCount = 0, angledCount = 0, sculptedCount = 0;
  double totalVol = 0.0, slabVol = 0.0;

  struct PieceBox {
    Box b;
    Vec3 c;
    std::string stem;
  };
  std::vector<PieceBox> pieceBoxes;
  pieceBoxes.reserve(pieces.size());
  std::vector<WorldTri> worldTris;
  worldTris.reserve(pieces.size() * 80);

  for (size_t pi = 0; pi < pieces.size(); ++pi) {
    const auto& pc = pieces[pi];
    const std::string stem = stripPartStem(pc.part);
    partCounts[stem]++;
    bool isSculpted = false, isSlab = false;
    families.insert(classifyPartFamily(stem, isSculpted, isSlab));
    if (isSculpted) ++sculptedCount;

    if (!groupIds.count(pc.group)) groupIds[pc.group] = static_cast<int>(groupIds.size());
    const auto gCol = groupColorPalette(groupIds[pc.group]);

    const Vec3 upW = pc.world.r * Vec3{0.0, -1.0, 0.0};
    const Vec3 xW = pc.world.r * Vec3{1.0, 0.0, 0.0};
    const double maxUp = std::max({std::abs(upW.x), std::abs(upW.y), std::abs(upW.z)});
    const double maxX = std::max({std::abs(xW.x), std::abs(xW.y), std::abs(xW.z)});
    if (maxUp < 0.94 || maxX < 0.94) {
      ++angledCount;
    } else if (std::abs(upW.y) < 0.85) {
      ++snotCount;
    }

    auto mesh = cache.get(pc.part);
    if (!mesh || mesh->triangles.empty()) continue;

    const Box wb = mesh->bounds.transformed(pc.world);
    const Vec3 sp = wb.max - wb.min;
    const double vol = std::max(1.0, sp.x * sp.y * sp.z);
    totalVol += vol;
    if (isSlab) slabVol += vol;
    pieceBoxes.push_back({wb, (wb.min + wb.max) * 0.5, stem});

    const size_t totalTris = mesh->triangles.size() / 3;
    const size_t outerTris = (mesh->underside < totalTris) ? (totalTris - mesh->underside) : totalTris;
    const auto defRgb = ldrawColorRgb(pc.colour);

    for (size_t ti = 0; ti < outerTris; ++ti) {
      const uint32_t i0 = mesh->triangles[ti * 3 + 0];
      const uint32_t i1 = mesh->triangles[ti * 3 + 1];
      const uint32_t i2 = mesh->triangles[ti * 3 + 2];
      const Vec3 a = pc.world.apply({mesh->positions[i0 * 3 + 0], mesh->positions[i0 * 3 + 1], mesh->positions[i0 * 3 + 2]});
      const Vec3 b = pc.world.apply({mesh->positions[i1 * 3 + 0], mesh->positions[i1 * 3 + 1], mesh->positions[i1 * 3 + 2]});
      const Vec3 c = pc.world.apply({mesh->positions[i2 * 3 + 0], mesh->positions[i2 * 3 + 1], mesh->positions[i2 * 3 + 2]});
      const Vec3 n = normalized(cross(b - a, c - a));
      if (length(n) < 1e-6) continue;
      int triCol = (ti < mesh->triColor.size()) ? mesh->triColor[ti] : 16;
      const auto rgb = (triCol == 16 || triCol == 24) ? defRgb : ldrawColorRgb(triCol);
      worldTris.push_back({a, b, c, n, rgb, gCol, static_cast<int>(pi)});
    }
  }

  rep.uniqueMolds = static_cast<int>(partCounts.size());
  rep.distinctFamilies = static_cast<int>(families.size());
  rep.snotPct = 100.0 * snotCount / std::max(1, rep.pieces);
  rep.angledPct = 100.0 * angledCount / std::max(1, rep.pieces);
  rep.curvedRatio = static_cast<double>(sculptedCount) / std::max(1, rep.pieces);
  rep.slabVolumePct = totalVol > 1.0 ? (100.0 * slabVol / totalVol) : 0.0;

  double ent = 0.0;
  for (const auto& [st, cnt] : partCounts) {
    (void)st;
    const double p = static_cast<double>(cnt) / std::max(1, rep.pieces);
    if (p > 1e-9) ent -= p * std::log(p);
  }
  rep.partEntropy = ent;

  // Compute max collinear axis-aligned run of identical part stems
  int maxRun = 1;
  std::unordered_map<std::string, std::vector<Vec3>> byStem;
  for (const auto& pb : pieceBoxes) byStem[pb.stem].push_back(pb.c);
  for (const auto& [st, pts] : byStem) {
    (void)st;
    if (static_cast<int>(pts.size()) <= maxRun) continue;
    // Group by quantized (y, z) -> count along X, and (x, y) -> count along Z
    std::map<std::pair<int, int>, int> lineX, lineZ;
    for (const auto& pt : pts) {
      lineX[{static_cast<int>(std::llround(pt.y / 8.0)), static_cast<int>(std::llround(pt.z / 20.0))}]++;
      lineZ[{static_cast<int>(std::llround(pt.x / 20.0)), static_cast<int>(std::llround(pt.y / 8.0))}]++;
    }
    for (const auto& [k, v] : lineX) { (void)k; maxRun = std::max(maxRun, v); }
    for (const auto& [k, v] : lineZ) { (void)k; maxRun = std::max(maxRun, v); }
  }
  rep.maxCollinearRun = maxRun;

  // Estimate exposed top-stud % if caller did not supply exact connector-level count
  if (exposedStudPctOverride >= 0.0) {
    rep.exposedStudPct = exposedStudPctOverride;
  } else {
    int uncovTop = 0;
    for (size_t i = 0; i < pieceBoxes.size(); ++i) {
      bool isSc = false, isSl = false;
      const std::string fam = classifyPartFamily(pieceBoxes[i].stem, isSc, isSl);
      if (fam == "tile" || fam == "wedge_tile" || fam == "curved_slope" || fam == "curved_wedge" ||
          fam == "cheese_slope" || fam == "straight_slope" || fam == "grille_vent" ||
          fam == "windscreen" || fam == "running_gear") {
        continue;
      }
      bool covered = false;
      const Box& a = pieceBoxes[i].b;
      for (size_t j = 0; j < pieceBoxes.size(); ++j) {
        if (i == j) continue;
        const Box& b = pieceBoxes[j].b;
        if (b.max.y <= a.min.y + 6.0 && b.max.y >= a.min.y - 10.0 &&
            b.min.x < a.max.x - 4.0 && b.max.x > a.min.x + 4.0 &&
            b.min.z < a.max.z - 4.0 && b.max.z > a.min.z + 4.0) {
          covered = true;
          break;
        }
      }
      if (!covered) ++uncovTop;
    }
    rep.exposedStudPct = 100.0 * uncovTop / std::max(1, rep.pieces);
  }

  // 2. Setup consistent world camera framing anchored on the Target Car SDF bounds!
  const Box sdfBox = carSdf.bounds(true);
  const Vec3 center = (sdfBox.min + sdfBox.max) * 0.5;
  const Vec3 span = sdfBox.max - sdfBox.min;
  const double maxSpan = std::max({span.x, span.y, span.z, 220.0});
  const double d = maxSpan * 1.48;
  const int pw = std::max(240, opts.panelW);
  const int ph = std::max(180, opts.panelH);
  const double aspect = static_cast<double>(pw) / ph;

  const double orthoSideHalfW = std::max(span.z * 0.64, 210.0);
  const double orthoSideHalfH = orthoSideHalfW / aspect;
  const double orthoEndHalfW = std::max(span.x * 0.90, 130.0);
  const double orthoEndHalfH = orthoEndHalfW / aspect;
  const double orthoTopHalfW = std::max(span.z * 0.64, 210.0);
  const double orthoTopHalfH = orthoTopHalfW / aspect;

  const Cam camFront{true, {0.0, center.y, center.z - 1200.0}, {0.0, center.y, 0.0}, {0, -1, 0}, 32.0,
                     orthoEndHalfW, orthoEndHalfH, 'X', 'Y', -1.0, -1.0};
  const Cam camSide{true, {center.x + 1200.0, center.y, center.z}, {0.0, center.y, center.z}, {0, -1, 0}, 32.0,
                    orthoSideHalfW, orthoSideHalfH, 'Z', 'Y', 1.0, -1.0};
  const Cam camTop{true, {0.0, center.y - 1200.0, center.z}, {0.0, 0.0, center.z}, {-1, 0, 0}, 32.0,
                   orthoTopHalfW, orthoTopHalfH, 'Z', 'X', 1.0, -1.0};
  const Cam camFront34{false, {center.x + d * 0.66, center.y - d * 0.28, center.z - d * 0.72}, center, {0, -1, 0}, 32.0,
                       0, 0, 0, 0, 1, 1};
  const Cam camRear34{false, {center.x - d * 0.66, center.y - d * 0.28, center.z + d * 0.72}, center, {0, -1, 0}, 32.0,
                      0, 0, 0, 0, 1, 1};

  auto rFront = rasterizeLego(worldTris, pw, ph, camFront, RasterMode::LegoColor, &carSdf, &sdfBox, &rep.iouFront,
                              opts.showTargetContour);
  auto rSide = rasterizeLego(worldTris, pw, ph, camSide, RasterMode::LegoColor, &carSdf, &sdfBox, &rep.iouSide,
                             opts.showTargetContour);
  auto rTop = rasterizeLego(worldTris, pw, ph, camTop, RasterMode::LegoColor, &carSdf, &sdfBox, &rep.iouTop,
                            opts.showTargetContour);
  rep.iouMean = (rep.iouFront + rep.iouSide + rep.iouTop) / 3.0;

  auto rF34 = rasterizeLego(worldTris, pw, ph, camFront34, RasterMode::LegoColor);
  auto rR34 = rasterizeLego(worldTris, pw, ph, camRear34, RasterMode::LegoColor);

  struct ZoneAcc {
    std::vector<double> errs;
    int revTotal = 0;
    int revMissing = 0;
    Vec3 worstPt{};
    double worstErr = -1.0;
  };
  std::map<CarZone, ZoneAcc> zoneAcc;
  std::vector<double> allFwdErrs;
  allFwdErrs.reserve(25000);
  double sumProt = 0.0, sumNorm = 0.0;
  int fwdSamples = 0;

  const std::array<const RasterResult*, 5> visViews = {&rF34, &rR34, &rFront, &rSide, &rTop};
  for (const RasterResult* rv : visViews) {
    for (int py = 0; py < ph; py += 3) {
      for (int px = 0; px < pw; px += 3) {
        const size_t idx = static_cast<size_t>(py) * pw + px;
        if (rv->pid[idx] < 0) continue;
        const Vec3 wp = rv->wpos[idx];
        const CarSdfSample s = carSdf.evalScene(wp);
        if (s.zone == CarZone::WheelTyre) continue;
        const double absE = std::abs(s.dist);
        allFwdErrs.push_back(absE);
        if (s.dist > 0.0) sumProt += s.dist;
        const Vec3 sn = carSdf.normalBody(wp, 1.0);
        sumNorm += std::max(0.0, dot(rv->wnorm[idx], sn));
        ++fwdSamples;

        auto& za = zoneAcc[s.zone];
        za.errs.push_back(absE);
        if (absE > za.worstErr) {
          za.worstErr = absE;
          za.worstPt = wp;
        }
      }
    }
  }

  if (!allFwdErrs.empty()) {
    std::sort(allFwdErrs.begin(), allFwdErrs.end());
    double sumE = 0.0;
    for (double e : allFwdErrs) sumE += e;
    rep.meanSdfErrLdu = sumE / static_cast<double>(allFwdErrs.size());
    rep.p95SdfErrLdu = allFwdErrs[static_cast<size_t>(0.95 * (allFwdErrs.size() - 1))];
    rep.meanProtrusionLdu = sumProt / std::max(1, fwdSamples);
    rep.meanNormalAlign = sumNorm / std::max(1, fwdSamples);
  }

  // 5. Quantitative Reverse Coverage + Seam-Gap Clustering
  auto pointBoxDist = [](const Vec3& p, const Box& b) -> double {
    const double dx = std::max({0.0, b.min.x - p.x, p.x - b.max.x});
    const double dy = std::max({0.0, b.min.y - p.y, p.y - b.max.y});
    const double dz = std::max({0.0, b.min.z - p.z, p.z - b.max.z});
    return std::sqrt(dx * dx + dy * dy + dz * dz);
  };

  double revSum = 0.0;
  int revTotal = 0, revMissing = 0;
  std::vector<Vec3> gapPoints;
  const double stepS = (carSdf.params().tyreRadius <= 36.0) ? 10.0 : 16.0;
  const double gapThresh = (carSdf.params().tyreRadius <= 36.0) ? 8.0 : 10.0;
  auto sampleRay = [&](const Vec3& ro, const Vec3& rd) {
    double t0 = 0.0, t1 = 0.0;
    if (!intersectBox(ro, rd, sdfBox, t0, t1)) return;
    double t = std::max(0.0, t0);
    for (int s = 0; s < 64 && t <= t1; ++s) {
      const Vec3 p = ro + rd * t;
      const CarSdfSample sc = carSdf.evalBody(p);
      if (sc.dist < 0.8) {
        if (sc.zone == CarZone::WheelTyre || sc.zone == CarZone::ChassisUnderbody) return;
        double bestD = 1e6;
        for (const auto& pb : pieceBoxes) {
          const double dBox = pointBoxDist(p, pb.b);
          if (dBox < bestD) {
            bestD = dBox;
            if (bestD < 1.0) break;
          }
        }
        revSum += bestD;
        ++revTotal;
        auto& za = zoneAcc[sc.zone];
        za.revTotal++;
        if (bestD > gapThresh) {
          ++revMissing;
          za.revMissing++;
          gapPoints.push_back(p);
          if (bestD > za.worstErr) {
            za.worstErr = bestD;
            za.worstPt = p;
          }
        }
        return;
      }
      t += std::max(0.8, sc.dist);
    }
  };

  for (double z = sdfBox.min.z; z <= sdfBox.max.z; z += stepS)
    for (double x = sdfBox.min.x; x <= sdfBox.max.x; x += stepS)
      sampleRay({x, sdfBox.min.y - 40.0, z}, {0, 1, 0});
  for (double z = sdfBox.min.z; z <= sdfBox.max.z; z += stepS)
    for (double y = sdfBox.min.y; y <= sdfBox.max.y - 12.0; y += stepS) {
      sampleRay({sdfBox.max.x + 40.0, y, z}, {-1, 0, 0});
      sampleRay({sdfBox.min.x - 40.0, y, z}, {1, 0, 0});
    }
  for (double x = sdfBox.min.x; x <= sdfBox.max.x; x += stepS)
    for (double y = sdfBox.min.y; y <= sdfBox.max.y - 12.0; y += stepS) {
      sampleRay({x, y, sdfBox.min.z - 40.0}, {0, 0, 1});
      sampleRay({x, y, sdfBox.max.z + 40.0}, {0, 0, -1});
    }

  if (revTotal > 0) {
    rep.reverseMeanErrLdu = revSum / revTotal;
    rep.missingSurfacePct = 100.0 * revMissing / revTotal;
  }

  // Connected-component clustering of missing gap points -> exact `seamGapCount`!
  const double clusterR2 = (stepS * 2.2) * (stepS * 2.2);
  std::vector<uint8_t> visGap(gapPoints.size(), 0);
  int gapClusters = 0;
  for (size_t i = 0; i < gapPoints.size(); ++i) {
    if (visGap[i]) continue;
    std::vector<size_t> q{i};
    visGap[i] = 1;
    for (size_t head = 0; head < q.size(); ++head) {
      const Vec3 a = gapPoints[q[head]];
      for (size_t j = 0; j < gapPoints.size(); ++j) {
        if (visGap[j]) continue;
        const Vec3 dv = gapPoints[j] - a;
        if (dot(dv, dv) <= clusterR2) {
          visGap[j] = 1;
          q.push_back(j);
        }
      }
    }
    if (q.size() >= 2) ++gapClusters;
  }
  rep.seamGapCount = gapClusters;

  double worstZoneScore = -1.0;
  rep.worstFocusPoint = center;
  rep.worstZone = "none";
  for (auto& [cz, acc] : zoneAcc) {
    if (acc.errs.empty() && acc.revTotal == 0) continue;
    ZoneFidelity zf;
    zf.zone = carZoneName(cz);
    zf.sampleCount = static_cast<int>(acc.errs.size());
    if (!acc.errs.empty()) {
      std::sort(acc.errs.begin(), acc.errs.end());
      double s = 0.0;
      for (double v : acc.errs) s += v;
      zf.meanErrLdu = s / static_cast<double>(acc.errs.size());
      zf.p95ErrLdu = acc.errs[static_cast<size_t>(0.95 * (acc.errs.size() - 1))];
    }
    zf.missingPct = acc.revTotal > 0 ? (100.0 * acc.revMissing / acc.revTotal) : 0.0;
    zf.worstPoint = acc.worstPt;
    zf.worstErrLdu = acc.worstErr;
    const double sev = zf.meanErrLdu + 0.18 * zf.missingPct;
    if (sev > worstZoneScore && (zf.sampleCount >= 12 || acc.revTotal >= 10)) {
      worstZoneScore = sev;
      rep.worstZone = zf.zone;
      rep.worstFocusPoint = zf.worstPoint;
    }
    rep.perZone.push_back(std::move(zf));
  }
  std::sort(rep.perZone.begin(), rep.perZone.end(), [](const ZoneFidelity& a, const ZoneFidelity& b) {
    return (a.meanErrLdu + 0.18 * a.missingPct) > (b.meanErrLdu + 0.18 * b.missingPct);
  });

  const double errGate = opts.maxMeanErrGate > 0.1 ? opts.maxMeanErrGate : 5.0;
  rep.fidelityPass = (rep.meanSdfErrLdu <= errGate && rep.iouMean >= 0.80 && rep.missingSurfacePct <= 16.0);
  if (rep.meanSdfErrLdu > errGate) rep.notes.push_back("Mean SDF surface error > gate");
  if (rep.iouMean < 0.80) rep.notes.push_back("3-View Silhouette IoU < 80%");
  if (rep.missingSurfacePct > 16.0) rep.notes.push_back("Missing target surface > 16% (magenta gaps)");

  if (!outPng.empty()) {
    auto rGroup = rasterizeLego(worldTris, pw, ph, camFront34, RasterMode::GroupId);
    auto rHeat = rasterizeLego(worldTris, pw, ph, camFront34, RasterMode::ErrorHeatmap, &carSdf, &sdfBox);

    const Vec3 focus = rep.worstFocusPoint;
    const double sideSign = (focus.x >= 0.0) ? 1.0 : -1.0;
    const double zSign = (focus.z <= 0.0) ? -1.0 : 1.0;
    const double macroDist = (carSdf.params().tyreRadius <= 36.0) ? 140.0 : 240.0;
    const Cam camMacro{
        false,
        {focus.x + sideSign * macroDist, focus.y - macroDist * 0.50, focus.z + zSign * macroDist * 0.92},
        focus,
        {0, -1, 0},
        30.0,
        0, 0, 0, 0, 1, 1,
    };
    auto rMacro = rasterizeLego(worldTris, pw, ph, camMacro, RasterMode::ErrorHeatmap, &carSdf, &sdfBox);

    const int cols = 4, rows = 2;
    const int pad = 12, hdrH = 54, lblH = 24, footH = 34;
    const int sheetW = cols * pw + (cols + 1) * pad;
    const int sheetH = hdrH + rows * (ph + lblH) + (rows + 1) * pad + footH;
    Img sheet(sheetW, sheetH, {232, 236, 242});

    sheet.fillRect(0, 0, sheetW, hdrH, {20, 24, 32});
    const std::string title = opts.title.empty() ? ("FORGE V3 LEGO-VS-SDF DIAGNOSTIC: " + carSdf.params().name) : opts.title;
    drawText(sheet, 16, 10, title, {242, 246, 252}, 2);
    char hdrStats[320];
    std::snprintf(hdrStats, sizeof hdrStats,
                  "PCS=%d (%d MOLDS/%d FAM) | CURV=%.0f%% SLAB=%.0f%% | MEAN=%.2f LDU (P95=%.1f) | GAPS=%d | IOU=%.1f%% | WORST=%s",
                  rep.pieces, rep.uniqueMolds, rep.distinctFamilies, rep.curvedRatio * 100.0, rep.slabVolumePct,
                  rep.meanSdfErrLdu, rep.p95SdfErrLdu, rep.seamGapCount, rep.iouMean * 100.0, rep.worstZone.c_str());
    drawText(sheet, 16, 36, hdrStats,
             rep.fidelityPass ? std::array<uint8_t, 3>{112, 234, 152} : std::array<uint8_t, 3>{250, 154, 96}, 1);

    char lbl3[96], lbl4[96], lbl5[96], lbl8[128];
    std::snprintf(lbl3, sizeof lbl3, "3. ORTHO FRONT + CYAN SDF CONTOUR (IOU=%.1f%%)", rep.iouFront * 100.0);
    std::snprintf(lbl4, sizeof lbl4, "4. ORTHO SIDE + CYAN SDF CONTOUR (IOU=%.1f%%)", rep.iouSide * 100.0);
    std::snprintf(lbl5, sizeof lbl5, "5. ORTHO TOP + CYAN SDF CONTOUR (IOU=%.1f%%)", rep.iouTop * 100.0);
    std::snprintf(lbl8, sizeof lbl8, "8. WORST-ZONE MACRO HEATMAP: %s", rep.worstZone.c_str());

    const std::array<std::pair<std::string, const Img*>, 8> panels = {{
        {"1. LEGO FRONT 3/4 (EXACT LDRAW MESH)", &rF34.img},
        {"2. LEGO REAR 3/4 (EXACT LDRAW MESH)", &rR34.img},
        {lbl3, &rFront.img},
        {lbl4, &rSide.img},
        {lbl5, &rTop.img},
        {"6. SUBASSEMBLY GROUP COLOR-ID MAP", &rGroup.img},
        {"7. SDF ERROR HEATMAP (BLUE<2 | GRN<4 | RED>7 | MAG=GAP)", &rHeat.img},
        {lbl8, &rMacro.img},
    }};

    for (size_t i = 0; i < panels.size(); ++i) {
      const int r = static_cast<int>(i) / cols;
      const int c = static_cast<int>(i) % cols;
      const int x = pad + c * (pw + pad);
      const int y = hdrH + pad + r * (ph + lblH + pad);
      sheet.fillRect(x, y, x + pw, y + lblH, {38, 44, 56});
      drawText(sheet, x + 10, y + 8, panels[i].first, {236, 240, 248}, 1);
      sheet.blit(*panels[i].second, x, y + lblH);
      sheet.drawBorder(x, y, x + pw, y + lblH + ph, {180, 188, 200});
    }

    const int ly = sheetH - footH;
    sheet.fillRect(0, ly, sheetW, sheetH, {26, 30, 38});
    drawText(sheet, 16, ly + 13, "ERROR SCALE (LDU):", {216, 222, 232}, 1);
    int gx = 136;
    for (int step = 0; step < 180; ++step) {
      const auto col = errorHeatmapRgb(step * (12.0 / 180.0));
      sheet.drawVLine(gx + step, ly + 9, ly + 24, col);
    }
    drawText(sheet, gx + 188, ly + 13, "0..2 EXACT   2..4 TIGHT   4..7 MED   >7 RED PROTRUDE", {208, 214, 224}, 1);
    sheet.fillRect(gx + 540, ly + 10, gx + 556, ly + 24, {250, 42, 214});
    drawText(sheet, gx + 564, ly + 13, "MAGENTA = MISSING TARGET SDF SURFACE (AIR GAP)", {250, 164, 232}, 1);

    writePng(outPng, sheet);
  }

  rep.elapsedMs = static_cast<int>(std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - t0).count());
  return rep;
}

LegoSdfReport evaluateAndRenderLegoDiagnostic(
    const car8::Builder& builder,
    car8::Env& env,
    const CarSdf& carSdf,
    const std::filesystem::path& outPng,
    const DiagnosticSheetOptions& opts) {
  std::vector<DiagnosticPiece> dpieces;
  const auto& bpieces = builder.pieces();
  dpieces.reserve(bpieces.size());
  for (const auto& pc : bpieces) {
    dpieces.push_back({pc.part, pc.colour, pc.group, pc.world});
  }
  const car8::VisualMetrics vis = car8::measureVisuals(builder, env);
  const double expPct = 100.0 * vis.exposedTopStuds / std::max(1, static_cast<int>(bpieces.size()) * 2);
  return evaluateAndRenderPiecesDiagnostic(dpieces, env.cache, carSdf, outPng, opts, expPct);
}

}  // namespace bm::gen::forge
