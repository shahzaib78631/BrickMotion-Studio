#include <catch2/catch_test_macros.hpp>
#include <catch2/matchers/catch_matchers_floating_point.hpp>
#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <functional>
#include <set>
#include <thread>
#include <unistd.h>
#include "bm/ldraw/mesh.h"
#include "bm/ldraw/part_cache.h"
#include "bm/ldraw/picture.h"
#include "miniz.h"

using namespace bm;
using namespace bm::ldraw;
using Catch::Matchers::WithinAbs;
namespace fs = std::filesystem;

namespace {
constexpr uint32_t kRed = 0xFFC80000, kBlue = 0xFF0000C8;

Image paint(int w, int h, const std::function<uint32_t(int, int)>& argb) {
  Image im{w, h, {}};
  for (int y = 0; y < h; y++)
    for (int x = 0; x < w; x++) {
      const uint32_t c = argb(x, y);
      im.rgba.insert(im.rgba.end(), {static_cast<uint8_t>(c >> 16), static_cast<uint8_t>(c >> 8), static_cast<uint8_t>(c), static_cast<uint8_t>(c >> 24)});
    }
  return im;
}

std::string png64(const Image& im) {
  size_t n = 0;
  void* data = tdefl_write_image_to_png_file_in_memory(im.rgba.data(), im.width, im.height, 4, &n);
  const auto* b = static_cast<const uint8_t*>(data);
  static const char* k = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  std::string out;
  for (size_t i = 0; i < n; i += 3) {
    const uint32_t v = uint32_t(b[i]) << 16 | (i + 1 < n ? uint32_t(b[i + 1]) << 8 : 0) | (i + 2 < n ? b[i + 2] : 0);
    out += k[v >> 18];
    out += k[v >> 12 & 63];
    if (i + 1 < n) out += k[v >> 6 & 63];
    if (i + 2 < n) out += k[v & 63];
  }
  mz_free(data);
  return out;  // without '=' padding, as some of Studio's files are
}

double areaOf(const Picture& p, size_t t) {
  auto at = [&](int c, int k) { return double(p.points[p.triangles[t * 3 + size_t(c)] * 2 + size_t(k)]); };
  return std::abs((at(1, 0) - at(0, 0)) * (at(2, 1) - at(0, 1)) - (at(2, 0) - at(0, 0)) * (at(1, 1) - at(0, 1))) / 2;
}
double areaWith(const Picture& p, const std::function<bool(uint32_t)>& want) {
  double a = 0;
  for (size_t t = 0; t < p.colors.size(); t++)
    if (want(p.colors[t])) a += areaOf(p, t);
  return a;
}
bool reddish(uint32_t c) { return c >> 24 && (c >> 16 & 255) > 150 && (c & 255) < 60; }

Library parts(const std::string& top, const std::string& sub = "") {
  static const Library base{fs::path(BM_FIXTURES) / "lib"};
  std::string mpd = "0 FILE top.dat\n0 Top\n0 BFC CERTIFY CCW\n" + top;
  if (!sub.empty()) mpd += "0 FILE sub.dat\n0 Sub\n0 BFC CERTIFY CCW\n" + sub;
  return base.withInline(parseMpd(mpd, "m.mpd"));
}
/// left half red, right half blue
const std::string& halves() {
  static const std::string s = png64(paint(64, 64, [](int x, int) { return x < 32 ? kRed : kBlue; }));
  return s;
}
}  // namespace

TEST_CASE("a picture is read from its text, with or without padding", "[picture]") {
  const Image im = paint(5, 3, [](int x, int y) { return 0x80000000u | uint32_t(x * 40) << 16 | uint32_t(y * 70); });
  const auto back = decodePicture(png64(im));
  REQUIRE(back);
  REQUIRE(back->width == 5);
  REQUIRE(back->height == 3);
  REQUIRE(back->rgba == im.rgba);
}

TEST_CASE("damaged pictures are refused, not crashed on", "[picture]") {
  const std::string good = halves();
  REQUIRE_FALSE(decodePicture(""));
  REQUIRE_FALSE(decodePicture("!!!!"));
  for (size_t n = 0; n < good.size(); n += 7) decodePicture(good.substr(0, n));
  for (size_t i = 0; i < good.size(); i += 3) {
    std::string bad = good;
    bad[i] = bad[i] == 'A' ? 'B' : 'A';
    decodePicture(bad);
  }
  REQUIRE_FALSE(decodePicture(good.substr(0, good.size() / 2)));
}

TEST_CASE("tracing covers the whole picture once, with its colours", "[picture]") {
  // A red disc with a transparent hole, on blue.
  const Picture p = tracePicture(paint(200, 100, [](int x, int y) {
    const double r = std::hypot(x - 49.5, y - 49.5);
    return r < 15 ? 0u : r < 40 ? kRed : kBlue;
  }));
  REQUIRE(p.triangles.size() == p.colors.size() * 3);
  REQUIRE_THAT(areaWith(p, [](uint32_t) { return true; }), WithinAbs(1.0, 1e-3));
  REQUIRE_THAT(areaWith(p, reddish), WithinAbs(3.14159 * (40 * 40 - 15 * 15) / 20000, 0.004));
  REQUIRE_THAT(areaWith(p, [](uint32_t c) { return c == 0; }), WithinAbs(3.14159 * 15 * 15 / 20000, 0.002));
  REQUIRE(p.colors.size() < 400);
  // every colour is one of the picture's own
  for (uint32_t c : p.colors) REQUIRE((c == 0 || c == kRed || c == kBlue));
}

TEST_CASE("soft edges do not become a ring of in-between colours", "[picture]") {
  const Picture p = tracePicture(paint(128, 128, [](int x, int y) {
    const double in = std::min(1.0, std::max(0.0, 40.5 - std::hypot(x - 63.5, y - 63.5)));
    return 0xFF000000u | uint32_t(std::lround(200 * in)) << 16 | uint32_t(std::lround(200 * (1 - in)));
  }));
  REQUIRE(std::set<uint32_t>(p.colors.begin(), p.colors.end()).size() == 2);
}

TEST_CASE("the triangle limit holds, even for noise", "[picture]") {
  uint32_t s = 7;
  const Picture p = tracePicture(paint(300, 300, [&](int, int) { return s = s * 1664525 + 1013904223, (s >> 13 & 1) ? kRed : kBlue; }), {500, 1000});
  REQUIRE(p.colors.size() <= 500);
  REQUIRE_THAT(areaWith(p, [](uint32_t) { return true; }), WithinAbs(1.0, 0.02));
}

TEST_CASE("a picture with coordinates on its triangles is found through its path", "[picture][flatten]") {
  // v = 1 is the top of the picture.
  const std::string sub = "3 16 -10 0 -10 10 0 -10 10 0 10 0 0 1 0 1 1\n3 16 -10 0 -10 10 0 10 -10 0 10 0 0 1 1 0 1\n";
  const Library lib = parts("1 16 0 5 0 1 0 0 0 1 0 0 0 1 3005.dat\n0 PE_TEX_PATH 1\n0 PE_TEX_INFO " + halves() + "\n1 16 100 0 0 1 0 0 0 1 0 0 0 1 sub.dat\n", sub);
  const Mesh m = flatten("top.dat", lib);
  REQUIRE(m.pictures.size() == 1);
  REQUIRE(m.pictured.size() == 2);
  for (const Pictured& p : m.pictured)
    for (int c = 0; c < 3; c++) {
      const float x = m.positions[p.corner[c] * 3], z = m.positions[p.corner[c] * 3 + 2];
      REQUIRE_THAT(p.uv[c * 2], WithinAbs((x - 90) / 20, 1e-5));
      REQUIRE_THAT(p.uv[c * 2 + 1], WithinAbs(1 - (z + 10) / 20, 1e-5));  // stored from the top down
    }
}

TEST_CASE("a projected picture lands on the face it looks at, the right way up", "[picture][flatten]") {
  // 3005 is a 20 x 24 x 20 box with its top at y = 0. The projector looks down on the top,
  // is off centre by 3, and its extents run the other way along z.
  const Library lib = parts("0 PE_TEX_PATH 0\n0 PE_TEX_INFO 0 0 3 20.2 0 0 0 2.2 0 0 0 20.2 -10 13 10 -7 " + halves() + "\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 3005.dat\n");
  const Mesh m = flatten("top.dat", lib);
  REQUIRE(m.pictured.size() == 2);  // the top only: not its sides, not the bottom
  for (const Pictured& p : m.pictured)
    for (int c = 0; c < 3; c++) {
      REQUIRE(m.positions[p.corner[c] * 3 + 1] == 0);
      REQUIRE_THAT(p.uv[c * 2], WithinAbs((m.positions[p.corner[c] * 3] + 10) / 20, 1e-5));
      REQUIRE_THAT(p.uv[c * 2 + 1], WithinAbs((10 - m.positions[p.corner[c] * 3 + 2]) / 20, 1e-5));
    }
}

TEST_CASE("path -1 is the file's own triangles, and a nested path goes through files", "[picture][flatten]") {
  const std::string tri = "3 16 -10 0 -10 10 0 -10 10 0 10 0 0 1 0 1 1\n";
  const Mesh own = flatten("top.dat", parts("1 16 0 0 0 1 0 0 0 1 0 0 0 1 3005.dat\n0 PE_TEX_PATH -1\n0 PE_TEX_INFO " + halves() + "\n" + tri));
  REQUIRE(own.pictured.size() == 1);
  const std::string sub = "1 16 0 0 0 1 0 0 0 1 0 0 0 1 3005.dat\n1 16 0 50 0 1 0 0 0 1 0 0 0 1 3005.dat\n";
  const Mesh deep = flatten("top.dat", parts("0 PE_TEX_PATH 0 1\n0 PE_TEX_INFO 0 0 0 20.2 0 0 0 2.2 0 0 0 20.2 -10 10 10 -10 " + halves() + "\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 sub.dat\n", sub));
  REQUIRE(deep.pictured.size() == 2);
  for (const Pictured& p : deep.pictured) REQUIRE(deep.positions[p.corner[0] * 3 + 1] == 50);
}

TEST_CASE("a damaged picture or a path to nowhere leaves the part plain", "[picture][flatten]") {
  const Mesh bad = flatten("top.dat", parts("0 PE_TEX_PATH 0\n0 PE_TEX_INFO notapicture\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 3005.dat\n"));
  REQUIRE(bad.triangles.size() == 36);
  REQUIRE(bad.pictured.empty());
  const Mesh lost = flatten("top.dat", parts("0 PE_TEX_PATH 9 4\n0 PE_TEX_INFO " + halves() + "\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 3005.dat\n"));
  REQUIRE(lost.triangles.size() == 36);
  REQUIRE(lost.pictured.empty());
}

TEST_CASE("pictures leave the geometry alone and survive the cache", "[picture][cache]") {
  const fs::path dir = fs::temp_directory_path() / ("bm_picture_" + std::to_string(::getpid()));
  fs::create_directories(dir / "lib" / "parts");
  const std::string geometry = "3 16 -10 0 -10 10 0 -10 10 0 10";
  { std::ofstream(dir / "lib/parts/plain.dat") << "0 Plain\n0 BFC CERTIFY CCW\n" << geometry << "\n"; }
  { std::ofstream(dir / "lib/parts/printed.dat") << "0 Printed\n0 BFC CERTIFY CCW\n0 PE_TEX_PATH -1\n0 PE_TEX_INFO " << halves() << "\n" << geometry << " 0 0 1 0 1 1\n"; }
  const Library lib(dir / "lib");
  const Mesh plain = flatten("plain.dat", lib), printed = flatten("printed.dat", lib);
  REQUIRE(plain.positions == printed.positions);
  REQUIRE(plain.triangles == printed.triangles);
  REQUIRE(plain.triColor == printed.triColor);
  { PartCache cache(lib, dir / "cache"); cache.get("printed.dat"); }
  PartCache again(lib, dir / "cache");
  const auto m = again.get("printed.dat");
  REQUIRE(again.stats().diskHits == 1);
  REQUIRE(m->pictured.size() == 1);
  REQUIRE(m->pictures.at(0).points == printed.pictures.at(0).points);
  REQUIRE(m->pictures.at(0).triangles == printed.pictures.at(0).triangles);
  REQUIRE(m->pictures.at(0).colors == printed.pictures.at(0).colors);
  fs::remove_all(dir);
}

TEST_CASE("a coarse picture counts as an error of the low-resolution mesh", "[picture][flatten]") {
  // 900 dots cannot be kept within the low limit; two halves can.
  const std::string dots = png64(paint(600, 600, [](int x, int y) { return std::hypot(x % 20 - 9.5, y % 20 - 9.5) < 6 ? kRed : kBlue; }));
  auto part = [&](const std::string& png) {
    return parts("0 PE_TEX_PATH -1\n0 PE_TEX_INFO " + png + "\n3 16 -10 0 -10 10 0 -10 10 0 10 0 0 1 0 1 1\n");
  };
  const FlattenOptions low{.lowResPrimitives = true};
  const float simple = flatten("top.dat", part(halves()), low).lowError, rough = flatten("top.dat", part(dots), low).lowError;
  REQUIRE((simple > 0 && simple < 0.2f));  // of a part 20 LDU across
  REQUIRE(rough > 2 * simple);
  REQUIRE(flatten("top.dat", part(dots)).lowError == 0);
}

TEST_CASE("a small mark of its own colour keeps it", "[picture]") {
  const Picture p = tracePicture(paint(160, 100, [](int x, int y) {
    if (x >= 20 && x < 22 && y >= 40 && y < 46) return 0xFFD09060u;  // two pixels wide
    return x > 100 ? 0xFFF0F0F0u : 0u;
  }));
  REQUIRE(std::count_if(p.colors.begin(), p.colors.end(), [](uint32_t c) { return c == 0xFFD09060u; }) > 0);
}

TEST_CASE("any limit is reached, and quickly, whatever the picture", "[picture]") {
  uint32_t s = 3;
  auto noise = [&](int, int) { return (s = s * 1664525 + 1013904223) | 0xFF000000u; };
  auto board = [](int x, int y) { return (x / 8 + y / 8) % 2 ? kRed : kBlue; };
  auto halves = [](int x, int) { return x < 64 ? kRed : 0u; };
  for (size_t limit : {2, 40, 300}) {
    REQUIRE(tracePicture(paint(128, 128, noise), {limit, 500}).colors.size() <= limit);
    REQUIRE(tracePicture(paint(128, 128, board), {limit, 500}).colors.size() <= limit);
    REQUIRE(tracePicture(paint(128, 128, halves), {limit, 500}).colors.size() <= std::max<size_t>(limit, 4));
  }
}

TEST_CASE("a comb of thousands of teeth does not run out of stack on a worker thread", "[picture]") {
  Picture p;
  std::thread([&] {  // 512 KB of stack on macOS
    p = tracePicture(paint(1000, 1000, [](int x, int y) {
      const double wave = 3 * std::sin(x * 0.9) + 3 * std::sin(y * 1.1);
      return std::fmod(x + wave + 2000, 8) < 4 && y > 4 + int(x * 7919u % 5) ? kRed : kBlue;
    }), {1000000, 1000});
  }).join();
  REQUIRE_THAT(areaWith(p, [](uint32_t) { return true; }), WithinAbs(1.0, 1e-2));
}

TEST_CASE("a picture that is nearly blank is traced safely", "[picture]") {
  // One solid pixel among fainter ones of the same colour: too little to count as a colour.
  const Picture p = tracePicture(paint(300, 300, [](int x, int y) {
    const int d = std::abs(x - 150) + std::abs(y - 150);
    return d == 0 ? kRed : d == 1 ? 0xFAC80000u : 0u;
  }));
  REQUIRE_THAT(areaWith(p, [](uint32_t) { return true; }), WithinAbs(1.0, 1e-3));
  for (int n : {1, 2, 3}) REQUIRE_FALSE(tracePicture(paint(n, n, [](int, int) { return kRed; })).colors.empty());
}

TEST_CASE("a projected picture follows a surface that curves away, but does not reach a separate one behind", "[picture][flatten]") {
  // Four strips facing up, each bent 15 degrees more than the last, and a flat one far below.
  std::string strips;
  double z = -10, y = 0;
  auto strip = [&](double y0, double z0, double y1, double z1) {
    char line[200];
    std::snprintf(line, sizeof line, "4 16 -10 %f %f 10 %f %f 10 %f %f -10 %f %f\n", y0, z0, y0, z0, y1, z1, y1, z1);
    strips += line;
  };
  for (int i = 0; i < 4; i++) {
    const double a = i * 15 * 3.14159265 / 180, y1 = y + 5 * std::sin(a), z1 = z + 5 * std::cos(a);
    strip(y, z, y1, z1);
    y = y1, z = z1;
  }
  strip(40, -10, 40, 10);
  const Library lib = parts("0 PE_TEX_PATH 0\n0 PE_TEX_INFO 0 0.5 0 20.2 0 0 0 2.2 0 0 0 20.2 -10 10 10 -10 " + halves() + "\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 sub.dat\n", strips);
  const Mesh m = flatten("top.dat", lib);
  REQUIRE(m.triangles.size() == 30);
  REQUIRE(m.pictured.size() == 8);  // all of the curve, none of the strip below
  for (const Pictured& p : m.pictured) REQUIRE(m.positions[p.corner[0] * 3 + 1] < 20);
}
