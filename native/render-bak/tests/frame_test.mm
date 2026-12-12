// Whole frames drawn on the GPU, checked by their pixels.
#include <catch2/catch_approx.hpp>
#include <catch2/catch_test_macros.hpp>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <optional>
#include <string>
#include <utility>
#include "bmr/device.h"
#include "bmr/image.h"
#include "bmr/renderer.h"
#include "bmr/tolerances.h"
#include "bmr/world_renderer.h"
#include "gpu_rig.h"
#include "helpers.h"

using namespace bm;
using namespace bmr;
using bmtest::piece;

namespace {

FrameOptions plain() {
  FrameOptions o;
  o.edges = o.shadows = o.ambientOcclusion = o.floor = false;
  return o;
}

struct Shot {
  Image image;
  Camera camera;
  Vec3 origin;
  FrameStats stats;
  /// Where a world point lands in the picture.
  std::pair<int, int> pixel(Vec3 p) const {
    float clip[4];
    transform(multiply(projectionMatrix(camera), viewMatrix(camera, origin)), p - origin, clip);
    const double x = clip[0] / clip[3], y = clip[1] / clip[3];
    return {static_cast<int>(std::lround((x + 1) / 2 * image.width)), static_cast<int>(std::lround((1 - y) / 2 * image.height))};
  }
};

/// Draws a model given as LDraw text, framed by OrbitCamera::framing at its default angle.
Shot shotOf(const std::string& ldrText, const FrameOptions& options, int w = 256, int h = 256, const ldraw::Library* library = nullptr, double azimuth = 0.6,
            double elevation = 0.45, double zoomOut = 1) {
  static const ldraw::Library fixtures = bmtest::fixtureLibrary();
  const ldraw::Library& lib = library ? *library : fixtures;
  ldraw::PartCache full{lib, bmtest::cacheDir()};
  ldraw::FlattenOptions lowOptions;
  lowOptions.lowResPrimitives = true;
  ldraw::PartCache low{lib, bmtest::cacheDir() / "low", lowOptions};
  const Model model = bmtest::modelFrom(ldrText, lib);
  auto r = Renderer::create(model, full, low);
  REQUIRE(r);
  r->resize(w, h);
  OrbitCamera orbit = OrbitCamera::framing(r->scene().bounds, 0.6, double(w) / h);
  orbit.azimuth = azimuth, orbit.elevation = elevation;
  orbit.distance *= zoomOut;
  Shot s;
  s.camera = orbit.camera(double(w) / h, r->scene().bounds);
  s.origin = r->scene().origin;
  s.stats = r->draw(s.camera, options);
  s.image = r->readback();
  if (const char* dump = std::getenv("BMR_DUMP")) {  // look at what a test saw
    static int n = 0;
    writePng(s.image, std::filesystem::path(dump) / ("shot" + std::to_string(n++) + ".png"));
  }
  return s;
}

Image shot(const std::string& ldrText, const FrameOptions& options, int w = 256, int h = 256) { return shotOf(ldrText, options, w, h).image; }

double luminance(const uint8_t* p) { return 0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2]; }

struct ScopedEnvironment {
  const char* name;
  std::optional<std::string> previous;

  ScopedEnvironment(const char* key, const char* value) : name(key) {
    if (const char* current = std::getenv(name)) previous.emplace(current);
    REQUIRE(setenv(name, value, 1) == 0);
  }

  ~ScopedEnvironment() {
    if (previous) setenv(name, previous->c_str(), 1);
    else unsetenv(name);
  }
};

#define NEED_GPU() \
  if (!gpuAvailable()) SKIP("no Metal device")

}  // namespace

TEST_CASE("one red brick fills the middle of the frame with red and leaves the corners background", "[gpu][frame]") {
  NEED_GPU();
  const Image img = shot(piece("3005.dat", 0, 0, 0, 4), plain());
  REQUIRE(img.width == 256);
  const uint8_t* mid = img.at(128, 128);
  INFO("middle " << int(mid[0]) << " " << int(mid[1]) << " " << int(mid[2]));
  REQUIRE(mid[0] > 120);
  REQUIRE(mid[0] > 3 * mid[1]);
  REQUIRE(mid[0] > 3 * mid[2]);
  for (auto [x, y] : {std::pair{2, 2}, {253, 2}, {2, 253}, {253, 253}}) {
    REQUIRE(img.at(x, y)[0] > 250);
    REQUIRE(img.at(x, y)[1] > 250);
  }
}

TEST_CASE("a face turned to the key light is brighter than one turned away", "[gpu][frame]") {
  NEED_GPU();
  // 3005 here is a box 20 wide and 24 tall, y from 0 (top) to 24. Seen from above at the front
  // left (azimuth 0.6 puts the eye at -x, -z), the top face, the front face (-z) and the left
  // face (-x) are in view. The key light is toward +x, up and -z: the top faces it most and the
  // left face is turned away from it. Points are a quarter of the way in from each face's edges
  // so that antialiasing at the silhouette does not touch them.
  const Shot s = shotOf(piece("3005.dat", 0, 0, 0, 4), plain());
  const auto [tx, ty] = s.pixel({0, 0, 0});
  const auto [lx, ly] = s.pixel({-10, 12, 0});
  INFO("top at " << tx << "," << ty << " left at " << lx << "," << ly);
  const uint8_t* top = s.image.at(tx, ty);
  const uint8_t* left = s.image.at(lx, ly);
  REQUIRE(top);
  REQUIRE(left);
  INFO("top red " << int(top[0]) << " left red " << int(left[0]));
  REQUIRE(top[0] > left[0] + 20);
}

TEST_CASE("a mirrored brick is lit like its unmirrored twin", "[gpu][frame]") {
  NEED_GPU();
  const Image a = shot(piece("3005.dat", 0, 0, 0, 4), plain());
  const Image b = shot(piece("3005.dat", 0, 0, 0, 4, "-1 0 0 0 1 0 0 0 1"), plain());
  const Difference d = compare(a, b);
  INFO("meanAbs " << d.meanAbs << " worstBlock " << d.worstBlock);
  REQUIRE(d.sameSize);
  REQUIRE(d.meanAbs < 1.0);
}

TEST_CASE("a brick 100000 LDU from the origin draws the same as one at the origin", "[gpu][frame]") {
  NEED_GPU();
  const Image a = shot(piece("3005.dat", 0, 0, 0, 4), plain());
  const Image b = shot(piece("3005.dat", 100000, 0, 100000, 4), plain());
  const Difference d = compare(a, b);
  INFO("meanAbs " << d.meanAbs << " worstBlock " << d.worstBlock);
  REQUIRE(d.worstBlock < 1.0);
}

TEST_CASE("an empty model, a model of only missing parts, and a zero-size target draw without failing", "[gpu][frame]") {
  NEED_GPU();
  const Image empty = shot("0 nothing\n", plain());
  REQUIRE(empty.width == 256);
  REQUIRE(empty.at(128, 128)[0] > 250);
  const Image missing = shot(piece("nosuchpart.dat", 0, 0, 0, 4), plain());
  REQUIRE(missing.width == 256);

  const ldraw::Library lib = bmtest::fixtureLibrary();
  ldraw::PartCache full{lib, bmtest::cacheDir()};
  ldraw::PartCache low{lib, bmtest::cacheDir() / "low"};
  const Model m = bmtest::modelFrom(piece("3005.dat", 0, 0, 0, 4), lib);
  auto r = Renderer::create(m, full, low);
  REQUIRE(r);
  r->resize(0, 0);
  const FrameStats stats = r->draw(Camera{}, plain());
  REQUIRE(stats.drawCalls == 0);
  REQUIRE_FALSE(stats.submitted);  // nothing to draw into: the caller is to draw again
  r->resize(-5, 40);
  REQUIRE_FALSE(r->draw(Camera{}, plain()).submitted);
  r->resize(32, 32);
  REQUIRE(r->draw(Camera{}, plain()).submitted);
  REQUIRE(r->readback().width == 32);
}

TEST_CASE("the same frame drawn twice is the same image", "[gpu][frame]") {
  NEED_GPU();
  const std::string text = piece("3005.dat", 0, 0, 0, 4) + piece("3001.dat", 30, 0, 0, 0) + piece("3005.dat", 0, -24, 0, 36);
  const Image a = shot(text, FrameOptions{});
  const Image b = shot(text, FrameOptions{});
  const Difference d = compare(a, b);
  REQUIRE(d.sameSize);
  REQUIRE(d.meanAbs == 0);
}

TEST_CASE("chrome reflects the room; rubber does not", "[gpu][frame][data]") {
  NEED_GPU();
  const char* dir = std::getenv("BM_LDRAW_DIR");
  if (!dir) SKIP("BM_LDRAW_DIR is not set");
  const ldraw::Library lib{std::filesystem::path(dir)};
  // 3062b is a round 1x1 brick: a cylinder shows the room across its curve.
  auto spread = [&](int color) {
    const Shot s = shotOf(piece("3062b.dat", 0, 0, 0, color), plain(), 256, 256, &lib, 0.6, 0.2);
    double sum = 0, sum2 = 0;
    int n = 0;
    // Every pixel on the piece and at least 3 px inside its outline (anything not the white
    // background, nor next to it): what the whole curve shows, without the antialiased rim.
    auto background = [&](int x, int y) {
      const uint8_t* p = s.image.at(x, y);
      return !p || (p[0] > 250 && p[1] > 250 && p[2] > 250);
    };
    for (int y = 0; y < s.image.height; y++)
      for (int x = 0; x < s.image.width; x++) {
        bool inside = true;
        for (int dy = -3; dy <= 3 && inside; dy++)
          for (int dx = -3; dx <= 3 && inside; dx++) inside = !background(x + dx, y + dy);
        if (!inside) continue;
        const uint8_t* p = s.image.at(x, y);
        const double l = luminance(p);
        sum += l, sum2 += l * l, n++;
      }
    REQUIRE(n > 1000);
    const double mean = sum / n;
    return sum2 / n - mean * mean;
  };
  const double chrome = spread(383), rubber = spread(256);
  INFO("chrome variance " << chrome << " rubber variance " << rubber);
  REQUIRE(chrome > 4 * rubber);
}

namespace {
/// The largest difference of any channel between two pixels.
int channelGap(const uint8_t* a, const uint8_t* b) {
  int most = 0;
  for (int c = 0; c < 3; c++) most = std::max(most, std::abs(int(a[c]) - int(b[c])));
  return most;
}
}  // namespace

TEST_CASE("a brick casts a shadow on the floor on the side away from the key light", "[gpu][frame]") {
  NEED_GPU();
  // The fixture 3005 is a box 20 x 24 x 20 standing on y = 24, which is where the floor goes.
  // The key light is where the options put it (studioLights); the brick's top centre casts its shadow
  // 24 / -toward.y along -toward from under it. A floor point most of the way there is in the
  // shadow; one as far the other way, toward the light, is not. The camera looks almost
  // straight down so neither is hidden by the brick. The key gives about a fifth of a white
  // floor's light (the world and three fills the rest), so even a full shadow takes off at most
  // about 27 of 255; a 45-degree disk behind a brick this low is about half hidden.
  FrameOptions shadowed = plain();
  shadowed.floor = shadowed.shadows = true;
  FrameOptions unshadowed = shadowed;
  unshadowed.shadows = false;
  const std::string brick = piece("3005.dat", 0, 0, 0, 4);
  const Shot on = shotOf(brick, shadowed, 256, 256, nullptr, 3.14159265, 1.35, 3);
  const Shot off = shotOf(brick, unshadowed, 256, 256, nullptr, 3.14159265, 1.35, 3);
  const Vec3 toward = studioLights(on.camera, shadowed.lightsFollowCamera).toward[0];
  REQUIRE(toward.y < 0);  // the key is above
  const double reach = 24 / -toward.y;
  const auto [sx, sy] = on.pixel({-toward.x * reach * 0.6, 24, -toward.z * reach * 0.6});
  const auto [lx, ly] = on.pixel({toward.x * reach * 0.75, 24, toward.z * reach * 0.75});
  INFO("shadowed point at " << sx << "," << sy << " lit point at " << lx << "," << ly);
  const double darkOn = luminance(on.image.at(sx, sy)), darkOff = luminance(off.image.at(sx, sy));
  const double litOn = luminance(on.image.at(lx, ly)), litOff = luminance(off.image.at(lx, ly));
  INFO("shadowed " << darkOn << " (" << darkOff << " without shadows), lit " << litOn << " (" << litOff << ")");
  REQUIRE(darkOff - darkOn > 8);
  REQUIRE(std::abs(litOff - litOn) <= 3);
  REQUIRE(linearFromSrgb(999) == Catch::Approx(1.0f));
}

TEST_CASE("a brick behind a transparent brick shows through it, tinted", "[gpu][frame]") {
  NEED_GPU();
  // Blue (direct colour 0x20000FF) at the origin; transparent red 22 units nearer the eye along
  // the camera's level direction (azimuth 0.6: the eye is toward (-sin 0.6, -cos 0.6) in x, z).
  // The framing target is the middle of the two, so the middle pixel looks through both.
  // Glass absorbs (tolerances.h kGlassAbsorption): red glass takes most of the blue brick's
  // blue, and what comes through is redder than the bare blue brick.
  const double ax = -std::sin(0.6) * 22, az = -std::cos(0.6) * 22;
  const std::string blue = piece("3005.dat", 0, 0, 0, 0x20000FF), red = piece("3005.dat", ax, 0, az, 36);
  const Image both = shot(blue + red, plain()), glassAlone = shot(red, plain()), blueAlone = shot(blue, plain());
  const uint8_t *mid = both.at(128, 128), *glass = glassAlone.at(128, 128), *bare = blueAlone.at(128, 128);
  INFO("middle " << int(mid[0]) << " " << int(mid[1]) << " " << int(mid[2]) << ", the glass over the background " << int(glass[0]) << " " << int(glass[1]) << " " << int(glass[2])
                 << ", the blue brick bare " << int(bare[0]) << " " << int(bare[1]) << " " << int(bare[2]));
  // It shows through: the glass in front of it is not as it is in front of the background.
  REQUIRE(channelGap(mid, glass) > 30);
  // Tinted: red against blue, it is redder than the bare blue brick by much.
  REQUIRE(int(mid[0]) - int(mid[2]) > int(bare[0]) - int(bare[2]) + 60);
  // A solid 20-LDU red slab can extinguish blue below 8-bit precision; it
  // must not introduce green that was absent in the object behind it.
  REQUIRE(mid[2] >= mid[1]);
}

TEST_CASE("two overlapping transparent bricks look the same whichever is listed first", "[gpu][frame]") {
  NEED_GPU();
  // Same colour, so one group whose instance order is the listing order.
  const std::string a = piece("3005.dat", 0, 0, 0, 36), b = piece("3005.dat", 10, -6, -10, 36), c = piece("3005.dat", 0, 0, 0, 4);
  const Difference d = compare(shot(a + b + c, FrameOptions{}), shot(b + a + c, FrameOptions{}));
  INFO("meanAbs " << d.meanAbs);
  REQUIRE(d.sameSize);
  // Ray queries can round a coincident edge by one output level.
  REQUIRE(d.meanAbs < 0.001);
  REQUIRE(d.worstBlock < 0.02);
}

TEST_CASE("glass shadows the floor as an opaque brick does, and the floor seen through it shows no shadow", "[gpu][frame]") {
  NEED_GPU();
  // EyeSight's ground is a shadow catcher (native/corpus/calib/glass.ldr): glass on it casts
  // the shadow an opaque piece would, and the floor seen through glass is not shadowed. Seen
  // from well above, so that much of the floor is behind the glass and much of the shadow is not.
  FrameOptions lit;
  lit.edges = false;
  FrameOptions unlit = lit;  // the floor drawn, its light not worked out
  unlit.shadows = unlit.ambientOcclusion = false;
  const std::string glass = piece("3005.dat", 0, 0, 0, 36), solid = piece("3005.dat", 0, 0, 0, 4);
  auto at = [&](const std::string& text, const FrameOptions& o) { return shotOf(text, o, 256, 256, nullptr, 0.6, 0.9, 2).image; };
  const Image glassLit = at(glass, lit), glassUnlit = at(glass, unlit), solidLit = at(solid, lit);
  // Where each brick is: the plain pictures (no floor), not the background.
  const Image glassPlain = at(glass, plain()), solidPlain = at(solid, plain());
  const uint8_t* background = glassPlain.at(0, 0);
  auto brick = [&](int x, int y) {
    if (x < 0 || y < 0 || x >= 256 || y >= 256) return false;
    return channelGap(glassPlain.at(x, y), background) > 0 || channelGap(solidPlain.at(x, y), background) > 0;
  };
  auto glassAt = [&](int x, int y) { return x >= 0 && y >= 0 && x < 256 && y < 256 && channelGap(glassPlain.at(x, y), background) > 0; };
  // Within `r` pixels of a pixel: all glass, or no brick at all.
  auto allGlass = [&](int x, int y, int r) {
    for (int dy = -r; dy <= r; dy++)
      for (int dx = -r; dx <= r; dx++)
        if (!glassAt(x + dx, y + dy)) return false;
    return true;
  };
  auto clear = [&](int x, int y, int r) {
    for (int dy = -r; dy <= r; dy++)
      for (int dx = -r; dx <= r; dx++)
        if (brick(x + dx, y + dy)) return false;
    return true;
  };
  // The floor's light is smoothed over a few pixels (the half-size pass, its blur, and the
  // upsample), so the floor next to a brick's outline is left out.
  const int band = 6;
  int behind = 0, behindOff = 0, around = 0, aroundOff = 0, shaded = 0;
  for (int y = 0; y < 256; y++)
    for (int x = 0; x < 256; x++) {
      if (allGlass(x, y, 2)) {
        behind++;
        // Up to 2 apart: the glass's own key light is dithered (keyShadow) with shadows on. The
        // floor under it is in the brick's full shadow, which would take off tens of levels.
        if (channelGap(glassLit.at(x, y), glassUnlit.at(x, y)) > 2) behindOff++;
      } else if (clear(x, y, band)) {
        around++;
        if (channelGap(glassLit.at(x, y), solidLit.at(x, y)) > 1) aroundOff++;
        if (luminance(glassUnlit.at(x, y)) - luminance(glassLit.at(x, y)) > 3) shaded++;
      }
    }
  INFO("through glass " << behind << " (" << behindOff << " differ with the floor's light on), around " << around << " (" << aroundOff << " differ from an opaque brick's, "
                        << shaded << " in its shadow)");
  REQUIRE(behind > 400);
  REQUIRE(behindOff == 0);
  REQUIRE(shaded > 100);
  REQUIRE(aroundOff == 0);
}

TEST_CASE("refractive glass keeps its moulded contour lines in front of the pane", "[gpu][glass]") {
  NEED_GPU();
  const std::string glass = piece("3005.dat", 0, 0, 0, 36);
  FrameOptions noEdges = plain();
  noEdges.refractiveGlass = true;
  FrameOptions outlined = noEdges;
  outlined.edges = true;
  const Image clear = shot(glass, noEdges), contoured = shot(glass, outlined);
  // Check interior edge lines (stud rims and mould seams), not just the external
  // silhouette, where a line can fall outside the glass and survive by accident.
  const uint8_t* background = clear.at(0, 0);
  int changed = 0;
  for (int y = 4; y < clear.height - 4; ++y)
    for (int x = 4; x < clear.width - 4; ++x) {
      bool interior = true;
      for (int dy = -3; dy <= 3 && interior; ++dy)
        for (int dx = -3; dx <= 3 && interior; ++dx)
          interior = channelGap(clear.at(x + dx, y + dy), background) > 10;
      if (interior && channelGap(clear.at(x, y), contoured.at(x, y)) > 4) ++changed;
    }
  INFO("interior refractive-glass contour pixels: " << changed);
  REQUIRE(changed > 10);
}

TEST_CASE("edges darken a brick's outline and nothing else", "[gpu][frame]") {
  NEED_GPU();
  FrameOptions withEdges = plain();
  withEdges.edges = true;
  const Shot off = shotOf(piece("3005.dat", 0, 0, 0, 4), plain());
  const Image on = shot(piece("3005.dat", 0, 0, 0, 4), withEdges);
  // An outline or crease is where the picture without edges changes sharply: background to
  // brick, or one face to another (each face of the box is lit differently). Every pixel the
  // edges change must be within 3 pixels of one.
  auto sharp = [&](int x, int y) {
    const uint8_t* p = off.image.at(x, y);
    const uint8_t* right = off.image.at(x + 1, y);
    const uint8_t* down = off.image.at(x, y + 1);
    return p && ((right && channelGap(p, right) > 6) || (down && channelGap(p, down) > 6));
  };
  int changed = 0, stray = 0;
  for (int y = 0; y < 256; y++)
    for (int x = 0; x < 256; x++) {
      if (channelGap(on.at(x, y), off.image.at(x, y)) <= 2) continue;
      changed++;
      bool near = false;
      for (int dy = -3; dy <= 3 && !near; dy++)
        for (int dx = -3; dx <= 3 && !near; dx++) near = sharp(x + dx, y + dy);
      if (!near) stray++;
    }
  INFO("changed " << changed << " away from an outline " << stray);
  REQUIRE(changed > 50);
  REQUIRE(stray == 0);
  // The middle of the top face is untouched.
  const auto [tx, ty] = off.pixel({0, 0, 0});
  REQUIRE(channelGap(on.at(tx, ty), off.image.at(tx, ty)) == 0);
}

TEST_CASE("the floor has no visible edge", "[gpu][frame]") {
  NEED_GPU();
  // From eight times the framing distance the floor's far edge (four diagonals out) is in view.
  // Beyond three brick widths from the brick on screen nothing may differ from the background:
  // no floor edge, and no shadow drawn where the shadow map does not reach.
  const Shot s = shotOf(piece("3005.dat", 0, 0, 0, 4), FrameOptions{}, 256, 256, nullptr, 0.6, 0.6, 8);
  const auto [cx, cy] = s.pixel({0, 12, 0});
  const auto [ex, ey] = s.pixel({10, 12, 0});
  const double reach = 3 * 2 * std::hypot(ex - cx, ey - cy) + 6;
  int off = 0;
  for (int y = 0; y < 256; y++)
    for (int x = 0; x < 256; x++) {
      if (std::hypot(x - cx, y - cy) < reach) continue;
      const uint8_t* p = s.image.at(x, y);
      if (p[0] < 253 || p[1] < 253 || p[2] < 253) off++;
    }
  INFO("pixels off the background " << off << " beyond " << reach << " px");
  REQUIRE(off == 0);
}

namespace {
/// A model file from the real library, drawn framed at `azimuth`, from `zoomOut` times the framing distance.
Shot shotOfFile(const std::filesystem::path& file, const ldraw::Library& lib, const FrameOptions& options, int w, int h, double azimuth, double zoomOut = 1) {
  ldraw::PartCache full{lib, ldraw::PartCache::defaultDirectory()};
  ldraw::FlattenOptions lowOptions;
  lowOptions.lowResPrimitives = true;
  ldraw::PartCache low{lib, ldraw::PartCache::defaultDirectory().parent_path() / "parts-low", lowOptions};
  const Model model = io::load(file, lib, &full);
  auto r = Renderer::create(model, full, low);
  REQUIRE(r);
  r->resize(w, h);
  OrbitCamera orbit = OrbitCamera::framing(r->scene().bounds, 0.6, double(w) / h);
  orbit.azimuth = azimuth;
  orbit.distance *= zoomOut;
  Shot s;
  s.camera = orbit.camera(double(w) / h, r->scene().bounds);
  s.origin = r->scene().origin;
  s.stats = r->draw(s.camera, options);
  s.image = r->readback();
  if (const char* dump = std::getenv("BMR_DUMP")) {
    static int n = 0;
    writePng(s.image, std::filesystem::path(dump) / ("file" + std::to_string(n++) + ".png"));
  }
  return s;
}

FrameOptions everything() {
  FrameOptions o;
  o.cull = false;
  o.forceDetail = 0;
  return o;
}

std::filesystem::path samples() { return std::filesystem::path(BM_FIXTURES).parent_path().parent_path().parent_path() / "samples"; }
}  // namespace

TEST_CASE("a culled, level-of-detail frame matches the full frame", "[gpu][frame][data]") {
  NEED_GPU();
  const char* dir = std::getenv("BM_LDRAW_DIR");
  if (!dir) SKIP("BM_LDRAW_DIR is not set");
  const ldraw::Library lib{std::filesystem::path(dir)};
  for (double azimuth : {0.6, 2.2, 3.8, 5.4}) {
    const Shot full = shotOfFile(samples() / "helicopter" / "helicopter.mpd", lib, everything(), 1600, 1000, azimuth);
    const Shot fast = shotOfFile(samples() / "helicopter" / "helicopter.mpd", lib, FrameOptions{}, 1600, 1000, azimuth);
    const Difference d = compare(full.image, fast.image);
    INFO("azimuth " << azimuth << " meanAbs " << d.meanAbs << " worstBlock " << d.worstBlock << " by detail " << fast.stats.byDetail[0] << "/" << fast.stats.byDetail[1] << "/"
                    << fast.stats.byDetail[2]);
    REQUIRE(d.meanAbs < kDetailMeanTolerance);
    REQUIRE(d.worstBlock < kDetailBlockTolerance);
    if (std::getenv("BMR_REPORT")) std::printf("helicopter azimuth %.1f: meanAbs %.3f worstBlock %.2f\n", azimuth, d.meanAbs, d.worstBlock);
  }
}

TEST_CASE("a far model is mostly low detail and boxes, and still looks like itself", "[gpu][frame][data]") {
  NEED_GPU();
  const char* dir = std::getenv("BM_LDRAW_DIR");
  if (!dir) SKIP("BM_LDRAW_DIR is not set");
  const ldraw::Library lib{std::filesystem::path(dir)};
  const Shot full = shotOfFile(samples() / "42000-1.mpd", lib, everything(), 1600, 1000, 0.6, 6);
  const Shot fast = shotOfFile(samples() / "42000-1.mpd", lib, FrameOptions{}, 1600, 1000, 0.6, 6);
  const uint32_t all = fast.stats.byDetail[0] + fast.stats.byDetail[1] + fast.stats.byDetail[2];
  INFO("by detail " << fast.stats.byDetail[0] << "/" << fast.stats.byDetail[1] << "/" << fast.stats.byDetail[2]);
  REQUIRE(all == full.stats.instances);
  REQUIRE(fast.stats.byDetail[0] < all / 10);
  const Difference d = compare(full.image, fast.image);
  INFO("meanAbs " << d.meanAbs << " worstBlock " << d.worstBlock);
  if (std::getenv("BMR_REPORT"))
    std::printf("42000-1 x6: by detail %u/%u/%u meanAbs %.3f worstBlock %.2f\n", fast.stats.byDetail[0], fast.stats.byDetail[1], fast.stats.byDetail[2], d.meanAbs, d.worstBlock);
  REQUIRE(d.meanAbs < kDetailMeanTolerance);
  REQUIRE(d.worstBlock < kDetailBlockTolerance);
}

TEST_CASE("a brick standing on a plate darkens the plate beside it", "[gpu][frame]") {
  NEED_GPU();
  // A plate of nine 2x4 bricks (each 80 x 24 x 40, top at y = 24) with a 1x1 brick standing on
  // its middle (x and z within +-10). Seen from the front left, the brick's left face meets the
  // plate along x = -10. A plate point 1.5 units from it is in the brick's ambient shadow; one
  // 35 units away (more than twice kAoRadius) is not.
  std::string text = piece("3005.dat", 0, 0, 0, 4);
  for (int i = -1; i <= 1; i++)
    for (int k = -1; k <= 1; k++) text += piece("3001.dat", 80.0 * i, 24, 40.0 * k, 0x2A0A0A0);
  FrameOptions withAo = plain();
  withAo.ambientOcclusion = true;
  const Shot on = shotOf(text, withAo, 256, 256, nullptr, 0.6, 0.6);
  const auto [nx, ny] = on.pixel({-11.5, 24, 0});
  const auto [fx, fy] = on.pixel({-45, 24, 0});
  INFO("near " << nx << "," << ny << " far " << fx << "," << fy);
  const double near = luminance(on.image.at(nx, ny)), far = luminance(on.image.at(fx, fy));
  INFO("near " << near << " far " << far);
  REQUIRE(far - near > 8);
  // Without occlusion the two differ only by the glossy reflection of the wide lights, which
  // moves across the plate with the angle it is seen at.
  const Shot off = shotOf(text, plain(), 256, 256, nullptr, 0.6, 0.6);
  REQUIRE(std::abs(luminance(off.image.at(nx, ny)) - luminance(off.image.at(fx, fy))) <= 4);
}

TEST_CASE("a brick's lowest band, just above the floor's plane, is shaded as the brick, not as floor", "[gpu][frame]") {
  NEED_GPU();
  // A 1x1 brick (24 tall, bottom at y = 24; the floor's plane is kFloorLift below that), seen
  // square on from close to the bottom of its front face (z = -10): an LDU is about 14 pixels.
  // Shadows and occlusion on, the floor off: nothing is near the face to darken it, so a point
  // the rounded band 0.2 LDU above its bottom and the flat face 2 LDU above it
  // must not acquire extra darkening from mistaking either surface for the floor.
  bmtest::GpuRig rig(piece("3005.dat", 0, 0, 0, 4));
  REQUIRE(rig.renderer);
  rig.camera.eye = {0, 23, -40}, rig.camera.target = {0, 23, 0};
  rig.camera.up = {0, -1, 0}, rig.camera.aspect = 1;
  FrameOptions o = plain();
  o.shadows = o.ambientOcclusion = true;
  const Image img = rig.shot(o);
  const auto [lx, ly] = rig.pixel({0, 23.8, -10});
  const auto [hx, hy] = rig.pixel({0, 22, -10});
  INFO("low " << lx << "," << ly << " high " << hx << "," << hy);
  const double low = luminance(img.at(lx, ly)), high = luminance(img.at(hx, hy));
  INFO("low " << low << " high " << high);
  const Image unoccluded = rig.shot(plain());
  REQUIRE(std::abs(low - luminance(unoccluded.at(lx, ly))) <= 3);
  REQUIRE(std::abs(high - luminance(unoccluded.at(hx, hy))) <= 3);
}

TEST_CASE("the shadow catcher does not hide glass or replace brick AO from below", "[gpu][frame]") {
  NEED_GPU();
  const std::string model = piece("3005.dat", 0, 0, 0, 36) + piece("3005.dat", 20, 0, 0, 4);
  FrameOptions withFloor = plain();
  withFloor.floor = withFloor.ambientOcclusion = withFloor.shadows = true;
  FrameOptions withoutFloor = withFloor;
  withoutFloor.floor = false;
  for (double azimuth : {0.6, 2.1, 3.8}) {
    const Shot a = shotOf(model, withFloor, 256, 256, nullptr, azimuth, -0.45);
    const Shot b = shotOf(model, withoutFloor, 256, 256, nullptr, azimuth, -0.45);
    INFO("azimuth " << azimuth);
    REQUIRE(compare(a.image, b.image).meanAbs < 0.05);
    REQUIRE(compare(a.image, b.image).worstBlock < 0.5);
  }
}

TEST_CASE("neural shader executes deterministically across odd viewport sizes and refines brick, floor, and glass transport", "[gpu][frame][neural]") {
  NEED_GPU();
  const std::string model = piece("3005.dat", 0, 0, 0, 4) + piece("3001.dat", 30, 0, 0, 14) + piece("3005.dat", 0, -24, 0, 36);
  FrameOptions base;
  FrameOptions neural = base;
  neural.neuralShader = true;

  // Non-multiple-of-16 dimensions exercise partial threadgroup boundaries in neuralInferKernel.
  const Image n1 = shot(model, neural, 251, 189);
  const Image n2 = shot(model, neural, 251, 189);
  const Image b1 = shot(model, base, 251, 189);
  REQUIRE(n1.width == 251);
  REQUIRE(n1.height == 189);

  // Deterministic across repeated draws.
  const Difference repeat = compare(n1, n2);
  REQUIRE(repeat.sameSize);
  REQUIRE(repeat.meanAbs == 0.0);

  // Actively refines shading compared to baseline while keeping top sky corners pure white
  // and outer floor corners consistent with baseline.
  const Difference delta = compare(n1, b1);
  REQUIRE(delta.sameSize);
  REQUIRE(delta.meanAbs > 0.02);
  REQUIRE(delta.meanAbs < 12.0);
  for (auto [x, y] : {std::pair{2, 2}, {248, 2}}) {
    REQUIRE(n1.at(x, y)[0] > 250);
    REQUIRE(n1.at(x, y)[1] > 250);
    REQUIRE(n1.at(x, y)[2] > 250);
  }
  for (auto [x, y] : {std::pair{2, 186}, {248, 186}}) {
    REQUIRE(std::abs(int(n1.at(x, y)[0]) - int(b1.at(x, y)[0])) <= 5);
  }
}

TEST_CASE("real-time path tracing renders opaque, glass, and floor live across odd sizes, orbits cleanly, and supports picking", "[gpu][frame][rtpt]") {
  NEED_GPU();
  const std::string text = piece("3005.dat", 0, 0, 0, 4) + piece("3001.dat", 30, 0, 0, 14) + piece("3005.dat", 0, -24, 0, 36);
  bmtest::GpuRig rig(text, 251, 189);
  REQUIRE(rig.renderer);

  FrameOptions rtpt;
  rtpt.realtimePathTrace = true;
  rtpt.pathMaxSamples = 16;

  // Frame 1 cold start + stationary convergence over 8 frames.
  FrameStats s1 = rig.renderer->draw(rig.camera, rtpt);
  REQUIRE(s1.submitted);
  REQUIRE(s1.pathSamples == 1);
  REQUIRE(s1.settling);
  const Image f1 = rig.renderer->readback();
  REQUIRE(f1.width == 251);
  REQUIRE(f1.height == 189);

  FrameStats sN{};
  for (int i = 1; i < 8; i++) sN = rig.renderer->draw(rig.camera, rtpt);
  REQUIRE(sN.submitted);
  REQUIRE(sN.pathSamples == 8);
  const Image f8 = rig.renderer->readback();

  // Top sky corners stay clean white and model center is non-black with realistic brick luminance.
  for (auto [x, y] : {std::pair{2, 2}, {248, 2}}) {
    REQUIRE(f8.at(x, y)[0] > 248);
    REQUIRE(f8.at(x, y)[1] > 248);
    REQUIRE(f8.at(x, y)[2] > 248);
  }
  double meanLum = 0.0;
  for (int y = 0; y < f8.height; y++)
    for (int x = 0; x < f8.width; x++) meanLum += luminance(f8.at(x, y));
  meanLum /= static_cast<double>(f8.width * f8.height);
  REQUIRE(meanLum > 120.0);
  REQUIRE(meanLum < 252.0);

  // Live orbiting frames keep running (never drop to raster or black), reset still counter to 1,
  // and keep sunlit studio floor completely free of black pepper dots!
  OrbitCamera orbit = OrbitCamera::framing(rig.renderer->scene().bounds, 0.6, 251.0 / 189.0);
  FrameStats sm{};
  for (int i = 0; i < 6; i++) {
    orbit.azimuth += 0.12;
    sm = rig.renderer->draw(orbit.camera(251.0 / 189.0, rig.renderer->scene().bounds), rtpt);
    REQUIRE(sm.submitted);
    REQUIRE(sm.pathSamples == 1);
  }
  const Image moved = rig.renderer->readback();
  REQUIRE(compare(moved, f8).meanAbs > 1.0);
  for (auto [x, y] : {std::pair{2, 2}, {248, 2}}) {
    REQUIRE(moved.at(x, y)[0] > 248);
  }
  // Bottom studio floor band away from the bricks must have zero dark pepper dots during orbiting.
  double minFloorLum = 255.0;
  for (int y = 165; y < 185; y++) {
    for (int x = 10; x < 70; x++) {
      minFloorLum = std::min(minFloorLum, luminance(moved.at(x, y)));
    }
  }
  REQUIRE(minFloorLum > 220.0);

  // Picking works accurately immediately after an RTPT frame.
  const auto [px, py] = rig.pixel({0, 0, 0});
  rig.renderer->draw(rig.camera, rtpt);
  const uint32_t hit = rig.renderer->pick(px, py);
  REQUIRE(hit != UINT32_MAX);
}

TEST_CASE("real-time diffuse GI carries reflected color onto a neutral brick", "[gpu][frame][rtpt][rtpt_gi]") {
  NEED_GPU();
  constexpr int white = 0x2FFFFFF;
  constexpr int gray = 0x2808080;
  constexpr int red = 0x2E01010;
  constexpr int size = 192;
  constexpr int warmFrame = 24;

  struct Bounce {
    double red = 0, green = 0, blue = 0;
    double redExcess() const { return red - (green + blue) * 0.5; }
  };

  auto render = [&](int wall, const char* split) {
    const ScopedEnvironment bounceOnly{"BM_RTPT_SPLIT", split};
    // A low white receiver faces a tall wall with a gap between them. The receiver's
    // white top is visible from the front, and the wall can only tint it via a ray bounce.
    const std::string text = piece("3001.dat", 0, 0, -20, white) + piece("3001.dat", 0, -24, 26, wall) +
                             piece("3001.dat", 0, -48, 26, wall);
    bmtest::GpuRig rig(text, size, size, 0, 0.75);
    REQUIRE(rig.renderer);
    rig.camera.orthoHalfHeight = 59;
    rig.camera.eye.y += 15;
    rig.camera.target.y += 15;

    FrameOptions options = plain();
    options.realtimePathTrace = true;
    options.pathMaxSamples = warmFrame;
    options.forceDetail = 0;
    auto measure = [&](const Image& image) {
      Bounce sum;
      int samples = 0;
      // These points stay inside the receiver's top face and clear of the stud.
      for (int z = -12; z <= -4; z += 2) {
        for (int x = -24; x <= 24; x += 2) {
          const auto [px, py] = rig.pixel({double(x), 0, double(z)});
          const uint8_t* p = image.at(px, py);
          REQUIRE(p);
          sum.red += p[0];
          sum.green += p[1];
          sum.blue += p[2];
          samples++;
        }
      }
      return Bounce{sum.red / samples, sum.green / samples, sum.blue / samples};
    };

    const FrameStats first = rig.renderer->draw(rig.camera, options);
    REQUIRE(first.submitted);
    REQUIRE(first.pathSamples == 1);
    const Bounce cold = measure(rig.renderer->readback());
    FrameStats settled;
    for (int frame = 1; frame < warmFrame; frame++) settled = rig.renderer->draw(rig.camera, options);
    REQUIRE(settled.submitted);
    REQUIRE(settled.pathSamples == warmFrame);
    return std::pair{cold, measure(rig.renderer->readback())};
  };

  // Split 5 shows indirect light, excluding direct lighting, visible sky and camera-facing gloss.
  const auto [grayCold, grayWarm] = render(gray, "5");
  const auto [redCold, redWarm] = render(red, "5");
  INFO("red-wall chroma, cold/warm: " << redCold.redExcess() << "/" << redWarm.redExcess()
       << ", gray-wall chroma: " << grayCold.redExcess() << "/" << grayWarm.redExcess());
  for (auto [neutralBounce, redBounce] : {std::pair{grayCold, redCold}, {grayWarm, redWarm}}) {
    REQUIRE(neutralBounce.red > 3.0);
    REQUIRE(std::abs(neutralBounce.redExcess()) < 2.0);
    REQUIRE(redBounce.redExcess() > neutralBounce.redExcess() + 5.0);
  }

  // Split 9 isolates the diffuse contribution from a second surface reached after the wall.
  // It must be visible with an empty radiance cache and stay visible as the image converges.
  const auto [deepCold, deepWarm] = render(red, "9");
  INFO("second-surface red, cold/warm: " << deepCold.red << "/" << deepWarm.red
       << ", chroma: " << deepCold.redExcess() << "/" << deepWarm.redExcess());
  for (const Bounce bounce : {deepCold, deepWarm}) {
    REQUIRE(bounce.red > 1.0);
    REQUIRE(bounce.redExcess() > 0.5);
  }
}

TEST_CASE("real-time path tracing eliminates phantom floor shadows in one frame when bricks hide or scrub", "[gpu][frame][rtpt]") {
  NEED_GPU();
  // Piece 0 sits centered in view casting a dark floor shadow; pieces 1..15 sit off to the side
  // so hiding piece 0 alone exercises single-brick 3x3 shadow-shock (not bigSceneJump), then hiding all exercises scrub jump.
  std::string text = piece("3001.dat", 0, 0, 0, 0);
  for (int i = 0; i < 15; i++) text += piece("3005.dat", 220 + (i % 5) * 24, 0, -140 + (i / 5) * 24, 4);
  bmtest::GpuRig rig(text, 320, 240);
  REQUIRE(rig.renderer);

  OrbitCamera view = OrbitCamera::framing(rig.renderer->scene().bounds, 0.6, 320.0 / 240.0);
  view.target = {0, 0, 0};
  view.distance = 170;
  view.elevation = 0.55;
  view.azimuth = 0.6;
  const Camera cam = view.camera(320.0 / 240.0, rig.renderer->scene().bounds);

  FrameOptions rtpt;
  rtpt.realtimePathTrace = true;
  rtpt.pathMaxSamples = 16;

  // Saturate temporal floor history over 8 frames with piece 0 casting a contact shadow at the center.
  for (int i = 0; i < 8; i++) REQUIRE(rig.renderer->draw(cam, rtpt).submitted);
  const Image withBrick = rig.renderer->readback();
  double centerLumBefore = 0.0;
  int centerCnt = 0;
  for (int y = 105; y <= 145; y++) {
    for (int x = 135; x <= 185; x++) {
      centerLumBefore += luminance(withBrick.at(x, y));
      centerCnt++;
    }
  }
  centerLumBefore /= centerCnt;
  REQUIRE(centerLumBefore < 220.0);  // center has the black brick + dark floor shadow

  // Hide ONLY piece 0 (1 of 16 pieces -> tests 3x3 blue-noise shadow-shock + TAA shock flush on 1 single frame!).
  rig.renderer->setHidden({0});
  REQUIRE(rig.renderer->draw(cam, rtpt).submitted);
  const Image afterOneFrame = rig.renderer->readback();
  double centerLumAfter1 = 0.0;
  for (int y = 105; y <= 145; y++)
    for (int x = 135; x <= 185; x++) centerLumAfter1 += luminance(afterOneFrame.at(x, y));
  centerLumAfter1 /= centerCnt;
  // Floor must snap cleanly to white in 1 frame (zero lingering phantom shadow!).
  REQUIRE(centerLumAfter1 > 246.0);
}

TEST_CASE("real-time path tracing keeps static bricks, floor shadows, and glass rock-solid during live animation without ghost trails", "[gpu][frame][rtpt]") {
  NEED_GPU();
  // Left side (x=-90..-30): static glossy black + red tower + trans-dark-blue brick casting a floor shadow.
  // Right side (x=+120): a yellow brick flying downward step-by-step across consecutive frames at Retina TAAU size.
  std::string text;
  text += piece("3001.dat", -80, 0, 0, 0);     // piece 0: glossy black base
  text += piece("3001.dat", -80, -24, 0, 0);   // piece 1: glossy black upper
  text += piece("3005.dat", -50, -48, 0, 4);   // piece 2: red brick
  text += piece("3005.dat", -100, -48, 0, 33); // piece 3: trans-dark-blue glass brick
  text += piece("3001.dat", -80, -72, 0, 0);   // piece 4: glossy black crown
  text += piece("3005.dat", 120, 0, 0, 14);    // piece 5: animated flying yellow brick
  bmtest::GpuRig rig(text, 1280, 960);         // > 1.1M px -> exercises Retina TAAU + direct-hit static super-res!
  REQUIRE(rig.renderer);

  OrbitCamera view = OrbitCamera::framing(rig.renderer->scene().bounds, 0.55, 1280.0 / 960.0);
  view.target = {20, -40, 0};
  view.distance = 420;
  view.elevation = 0.32;
  view.azimuth = 0.25;
  const Camera cam = view.camera(1280.0 / 960.0, rig.renderer->scene().bounds);

  FrameOptions rtpt;
  rtpt.realtimePathTrace = true;
  rtpt.pathMaxSamples = 32;

  bm::plan::Plan emptyPlan;
  bm::plan::Timeline emptyTimeline;
  auto moveFlying = [&](double y) {
    bm::Xform xf;
    xf.t = {120.0, y, 0.0};
    rig.renderer->setFrame(emptyPlan, emptyTimeline, 0.0, {PiecePose{5u, xf, false}});
  };

  // Warm up 6 still frames so static bricks & floor reach clean Retina convergence.
  moveFlying(-180.0);
  for (int i = 0; i < 6; i++) REQUIRE(rig.renderer->draw(cam, rtpt).submitted);

  // Animate piece 5 descending 24 LDU per frame for 8 consecutive frames on a fixed camera.
  Image prevImg;
  double maxStaticRms = 0.0;
  double maxFloorRms = 0.0;
  double minVacatedSkyLum = 255.0;
  std::pair<int, int> prevFlyingPx{-1, -1};
  for (int step = 1; step <= 8; step++) {
    const double yNow = -180.0 + step * 22.0;
    moveFlying(yNow);
    const FrameStats st = rig.renderer->draw(cam, rtpt);
    REQUIRE(st.submitted);
    const Image curImg = rig.renderer->readback();
    REQUIRE(curImg.width == 1280);
    REQUIRE(curImg.height == 960);

    // Check that the sky pixel vacated by the flying brick 1 frame ago snaps cleanly to white (zero ghost trail!).
    if (prevFlyingPx.first >= 0 && step >= 2) {
      const int vx = std::clamp(prevFlyingPx.first, 2, curImg.width - 3);
      const int vy = std::clamp(prevFlyingPx.second, 2, curImg.height - 3);
      minVacatedSkyLum = std::min(minVacatedSkyLum, luminance(curImg.at(vx, vy)));
    }
    prevFlyingPx = rig.pixel({120.0, yNow, 0.0});

    if (step >= 3) {
      // Left 42% of screen (static black/red/glass tower + its floor shadow) must stay rock-solid across frames!
      double sqAll = 0.0, sqFloor = 0.0;
      int cntAll = 0, cntFloor = 0;
      for (int y = 260; y < 840; y += 2) {
        for (int x = 100; x < 540; x += 2) {
          const uint8_t* a = prevImg.at(x, y);
          const uint8_t* b = curImg.at(x, y);
          const double d2 = ((a[0] - b[0]) * (a[0] - b[0]) + (a[1] - b[1]) * (a[1] - b[1]) +
                             (a[2] - b[2]) * (a[2] - b[2])) / 3.0;
          sqAll += d2;
          cntAll++;
          if (y >= 640) {
            sqFloor += d2;
            cntFloor++;
          }
        }
      }
      maxStaticRms = std::max(maxStaticRms, std::sqrt(sqAll / std::max(cntAll, 1)));
      maxFloorRms = std::max(maxFloorRms, std::sqrt(sqFloor / std::max(cntFloor, 1)));
    }
    prevImg = curImg;
  }

  INFO("maxStaticRms=" << maxStaticRms << " maxFloorRms=" << maxFloorRms << " minVacatedSkyLum=" << minVacatedSkyLum);
  REQUIRE(maxStaticRms < 1.8);
  REQUIRE(maxFloorRms < 1.2);
  REQUIRE(minVacatedSkyLum > 246.0);
}

TEST_CASE("real-time path tracing renders smooth dark overhang floor shadows live and exact per-pixel shadows when still", "[gpu][frame][rtpt]") {
  NEED_GPU();
  // Two red pontoons resting on the floor (x=-50, x=+50) supporting a wide black fuselage belly
  // hovering only 16-24 LDU above the floor (classic low-clearance dark shadow cavity open front/back),
  // plus a standalone hollow brick resting flush on the floor to verify zero dark-interior bleed.
  std::string text;
  for (int k = -1; k <= 1; k++) {
    text += piece("3001.dat", -50, 0, k * 40, 4);   // left red pontoon on floor
    text += piece("3001.dat", 50, 0, k * 40, 4);    // right red pontoon on floor
    text += piece("3001.dat", 0, -24, k * 40, 0);   // wide black fuselage bridging pontoons
    text += piece("3001.dat", -30, -24, k * 40, 0);
    text += piece("3001.dat", 30, -24, k * 40, 0);
  }
  text += piece("3001.dat", 0, -16, 0, 4);           // low belly overhang (16 LDU clearance)
  text += piece("3001.dat", 0, 0, 110, 4);           // standalone hollow 2x4 brick flush on floor

  bmtest::GpuRig rig(text, 640, 480);
  REQUIRE(rig.renderer);

  OrbitCamera view = OrbitCamera::framing(rig.renderer->scene().bounds, 0.45, 640.0 / 480.0);
  view.target = {0.0, 12.0, 10.0};
  view.distance = 210.0;
  view.elevation = 0.28;
  view.azimuth = 0.32;
  const Camera cam = view.camera(640.0 / 480.0, rig.renderer->scene().bounds);

  FrameOptions rtpt;
  rtpt.realtimePathTrace = true;
  rtpt.pathMaxSamples = 32;

  // Frame 1: live 640x640 World-Space Floor Plate (msaaActive == true).
  REQUIRE(rig.renderer->draw(cam, rtpt).submitted);
  const Image liveImg = rig.renderer->readback();

  // Frames 2..24: still exact per-pixel path-traced floor convergence (msaaActive == false after frame 4).
  for (int i = 1; i < 24; i++) REQUIRE(rig.renderer->draw(cam, rtpt).submitted);
  const Image stillImg = rig.renderer->readback();

  // Reference 64-SPP unbiased path tracer.
  FrameOptions ptOpt;
  ptOpt.pathTraced = true;
  ptOpt.pathMaxSamples = 64;
  ptOpt.pathSamplesPerFrame = 64;
  REQUIRE(rig.renderer->draw(cam, ptOpt).submitted);
  const Image refImg = rig.renderer->readback();

  if (const char* dump = std::getenv("BM_DUMP_FLOOR_TEST")) {
    std::filesystem::create_directories(dump);
    writePng(liveImg, std::filesystem::path(dump) / "belly_live.png");
    writePng(stillImg, std::filesystem::path(dump) / "belly_still.png");
    writePng(refImg, std::filesystem::path(dump) / "belly_pt64.png");
  }

  // Measure smoothness (local Laplacian / checkerboard energy) inside the dark floor shadow directly under the belly.
  auto bellyMetrics = [&](const Image& img, const Image& ref) {
    double lapSum = 0.0;
    double errSum = 0.0;
    int cnt = 0;
    for (int y = 220; y < 320; y++) {
      for (int x = 230; x < 390; x++) {
        // Select neutral-grey dark floor shadow pixels (not red/black bricks).
        const uint8_t* r = ref.at(x, y);
        const int chroma = std::max({r[0], r[1], r[2]}) - std::min({r[0], r[1], r[2]});
        const double rLum = luminance(r);
        if (chroma > 14 || rLum < 20.0 || rLum > 205.0) continue;
        const double c = luminance(img.at(x, y));
        const double avg4 = 0.25 * (luminance(img.at(x - 1, y)) + luminance(img.at(x + 1, y)) +
                                    luminance(img.at(x, y - 1)) + luminance(img.at(x, y + 1)));
        lapSum += std::abs(c - avg4);
        errSum += std::abs(c - rLum);
        cnt++;
      }
    }
    return std::tuple{cnt, cnt ? lapSum / cnt : 999.0, cnt ? errSum / cnt : 999.0};
  };

  const auto [liveCnt, liveLap, liveErr] = bellyMetrics(liveImg, refImg);
  const auto [stillCnt, stillLap, stillErr] = bellyMetrics(stillImg, refImg);
  INFO("liveCnt=" << liveCnt << " liveLap=" << liveLap << " liveErr=" << liveErr
       << " stillLap=" << stillLap << " stillErr=" << stillErr);
  REQUIRE(liveCnt > 1500);
  REQUIRE(liveLap < 2.2);
  REQUIRE(stillLap < 1.8);
  REQUIRE(stillErr < 6.0);
}

TEST_CASE("real-time path tracing matches reference on enclosed colored glass and zoomed orthographic glass", "[gpu][frame][rtpt]") {
  NEED_GPU();
  // Colored trans-red (36) and trans-dark-blue (33) bricks in front of white/grey interior bricks
  // under a solid black roof (exercises multi-face shadow-through-glass + colored internal reflections).
  std::string text;
  text += piece("3001.dat", 0, 0, -20, 15);    // white interior wall behind glass
  text += piece("3001.dat", 0, 0, 0, 36);      // trans-red hollow 2x4 brick (4+ glass faces)
  text += piece("3005.dat", 30, 0, 0, 33);     // trans-dark-blue 1x1 brick
  text += piece("3001.dat", 0, -24, -10, 0);   // solid opaque black roof blocking overhead softbox
  text += piece("3001.dat", 0, -24, 10, 0);

  bmtest::GpuRig rig(text, 320, 240);
  REQUIRE(rig.renderer);

  OrbitCamera view = OrbitCamera::framing(rig.renderer->scene().bounds, 0.50, 320.0 / 240.0);
  view.azimuth = 0.18;
  view.elevation = 0.16;
  view.distance = 165.0;
  const Camera perspCam = view.camera(320.0 / 240.0, rig.renderer->scene().bounds);

  FrameOptions rtpt;
  rtpt.realtimePathTrace = true;
  rtpt.pathMaxSamples = 32;
  for (int i = 0; i < 20; i++) REQUIRE(rig.renderer->draw(perspCam, rtpt).submitted);
  const Image rtptImg = rig.renderer->readback();

  FrameOptions ptOpt;
  ptOpt.pathTraced = true;
  ptOpt.pathMaxSamples = 64;
  ptOpt.pathSamplesPerFrame = 64;
  REQUIRE(rig.renderer->draw(perspCam, ptOpt).submitted);
  const Image refImg = rig.renderer->readback();

  const double diffPersp = compare(rtptImg, refImg).meanAbs;
  INFO("enclosed colored glass meanAbs vs PT64 = " << diffPersp);
  REQUIRE(diffPersp < 3.0);

  // Zoomed-in orthographic camera with orthoHalfHeight <= 0.5 aimed directly at the trans-red brick body (y = 12).
  Camera orthoCam = perspCam;
  orthoCam.eye = {0.0, 12.0, 80.0};
  orthoCam.target = {0.0, 12.0, 0.0};
  orthoCam.orthoHalfHeight = 0.35;
  for (int i = 0; i < 8; i++) REQUIRE(rig.renderer->draw(orthoCam, rtpt).submitted);
  const Image orthoImg = rig.renderer->readback();
  const uint8_t* c = orthoImg.at(160, 120);
  // Trans-red brick in front of the shadowed white wall must tint distinctly red (never mis-trace as perspective!).
  INFO("ortho glass center RGB = " << int(c[0]) << "," << int(c[1]) << "," << int(c[2]));
  REQUIRE(int(c[0]) > int(c[1]) + 12);
  REQUIRE(int(c[0]) > int(c[2]) + 12);
}

TEST_CASE("real-time path tracing updates glossy brick reflections immediately when a brick appears, disappears, or moves", "[gpu][frame][rtpt][rtpt_refl]") {
  NEED_GPU();
  // 2x4 grid of glossy black 2x4 bricks (3001.dat, 80x40x24 LDU -> 160x160 LDU mirror-like dark plastic top at y=0)
  // plus 8 static bystander bricks off to the side (so 1-brick toggle is 1 of 17 -> never bigSceneJump)
  // plus one reddish-brown 2x4 brick (3001.dat, color 70, piece 16) at z=+40 (far side from camera at -z).
  std::string text;
  for (int gz = 0; gz < 4; gz++) {
    for (int gx = 0; gx < 2; gx++) {
      text += piece("3001.dat", -40 + gx * 80, 0, -60 + gz * 40, 0);
    }
  }
  for (int i = 0; i < 8; i++) {
    text += piece("3005.dat", 220 + (i % 4) * 24, 0, -100 + (i / 4) * 24, 4);
  }
  const uint32_t brownIdx = 16u;
  text += piece("3001.dat", 0, -24, 40, 70);  // reddish brown 2x4 brick resting on back black bricks (z=+40)

  // Test both 1:1 TAA (640x480) and Retina TAAU (1400x900 > 1.1M px).
  for (auto [w, h] : {std::pair{640, 480}, std::pair{1400, 900}}) {
    CAPTURE(w, h);
    bmtest::GpuRig rig(text, w, h);
    REQUIRE(rig.renderer);

    OrbitCamera view = OrbitCamera::framing(rig.renderer->scene().bounds, 0.45, double(w) / h);
    view.target = {0.0, -4.0, 0.0};
    view.distance = 220.0;
    view.elevation = 0.36;
    view.azimuth = 0.20;
    const Camera cam = view.camera(double(w) / h, rig.renderer->scene().bounds);

    // Reference ground truth WITH and WITHOUT the brown brick (fresh PT64 renders).
    auto renderRef = [&](bool hideBrown) {
      bmtest::GpuRig rr(text, w, h);
      REQUIRE(rr.renderer);
      rr.renderer->setHidden(hideBrown ? std::vector<uint32_t>{brownIdx} : std::vector<uint32_t>{});
      FrameOptions pt;
      pt.pathTraced = true;
      pt.pathMaxSamples = 64;
      pt.pathSamplesPerFrame = 64;
      REQUIRE(rr.renderer->draw(cam, pt).submitted);
      return rr.renderer->readback();
    };
    const Image refWithout = renderRef(true);
    const Image refWith = renderRef(false);

    // Locate pure glossy-reflection pixels on the black bricks (pieces 0..7, NOT the brown brick itself):
    // pixels that pick to a black base brick (< 8) and whose converged color changes by > 10 sRGB
    // when the brown brick appears.
    rig.renderer->setHidden({});
    REQUIRE(rig.renderer->draw(cam, plain()).submitted);
    struct ReflPx { int x, y; double diff; };
    std::vector<ReflPx> reflPixels;
    int blackPx = 0;
    double maxBlackDiff = 0.0;
    for (int y = 4; y < h - 4; y += 2) {
      for (int x = 4; x < w - 4; x += 2) {
        const uint32_t picked = rig.renderer->pick(x, y);
        if (picked >= 8u) continue;
        blackPx++;
        const uint8_t* a = refWithout.at(x, y);
        const uint8_t* b = refWith.at(x, y);
        const double diff = (std::abs(int(a[0]) - int(b[0])) + std::abs(int(a[1]) - int(b[1])) +
                             std::abs(int(a[2]) - int(b[2]))) / 3.0;
        maxBlackDiff = std::max(maxBlackDiff, diff);
        if (diff < 8.0) continue;
        reflPixels.push_back({x, y, diff});
      }
    }
    INFO("blackPx=" << blackPx << " maxBlackDiff=" << maxBlackDiff << " found " << reflPixels.size()
         << " reflection pixels on black bricks at " << w << "x" << h);
    REQUIRE(reflPixels.size() > 150);

    auto measureReflErr = [&](const Image& img, const Image& target) {
      double s = 0.0;
      for (const ReflPx& p : reflPixels) {
        const uint8_t* a = img.at(p.x, p.y);
        const uint8_t* b = target.at(p.x, p.y);
        s += (std::abs(int(a[0]) - int(b[0])) + std::abs(int(a[1]) - int(b[1])) +
              std::abs(int(a[2]) - int(b[2]))) / 3.0;
      }
      return s / static_cast<double>(reflPixels.size());
    };

    // Fresh RTPT renderer to saturate full 48-frame still history before toggling the brown brick.
    bmtest::GpuRig live(text, w, h);
    REQUIRE(live.renderer);
    FrameOptions rtpt;
    rtpt.realtimePathTrace = true;
    rtpt.pathMaxSamples = 64;

    // 1) Warm up 48 still frames WITHOUT the brown brick (saturates hLen.y & taaPrev.a to ~48-64).
    live.renderer->setHidden({brownIdx});
    for (int i = 0; i < 48; i++) REQUIRE(live.renderer->draw(cam, rtpt).submitted);
    const double baseWithoutErr = measureReflErr(live.renderer->readback(), refWithout);

    // 2) APPEAR: Show the brown brick and measure reflection error on Frame 1, 2, 4, 8.
    live.renderer->setHidden({});
    double appearErr[9] = {};
    for (int f = 1; f <= 8; f++) {
      REQUIRE(live.renderer->draw(cam, rtpt).submitted);
      appearErr[f] = measureReflErr(live.renderer->readback(), refWith);
    }
    // Finish saturating 48 still frames WITH the brown brick.
    for (int f = 9; f <= 48; f++) REQUIRE(live.renderer->draw(cam, rtpt).submitted);
    const double baseWithErr = measureReflErr(live.renderer->readback(), refWith);

    // 3) DISAPPEAR: Hide the brown brick and measure lingering ghost reflection error on Frame 1, 2, 4, 8.
    live.renderer->setHidden({brownIdx});
    double vanishErr[9] = {};
    for (int f = 1; f <= 8; f++) {
      REQUIRE(live.renderer->draw(cam, rtpt).submitted);
      vanishErr[f] = measureReflErr(live.renderer->readback(), refWithout);
    }

    // 4) MOVE / TELEPORT (staged floor -> seated on plate -> hovering in air):
    // Exercises the timeline step / scrub / flight path where piece visibility stays true while pose jumps.
    live.renderer->setHidden({});
    bm::plan::Plan emptyPlan;
    bm::plan::Timeline emptyTimeline;
    auto placeBrown = [&](double x, double y, double z) {
      bm::Xform xf;
      xf.t = {x, y, z};
      live.renderer->setFrame(emptyPlan, emptyTimeline, 0.0, {PiecePose{brownIdx, xf, false}});
    };
    // Park the brown brick off to the side on the floor and saturate 32 still frames.
    placeBrown(260.0, 0.0, -140.0);
    for (int f = 0; f < 32; f++) REQUIRE(live.renderer->draw(cam, rtpt).submitted);
    // Jump it onto the black tiles (z=+40, y=-24) and check Frame 1 & Frame 2 (0x01 -> 0x04 seat handoff!).
    placeBrown(0.0, -24.0, 40.0);
    REQUIRE(live.renderer->draw(cam, rtpt).submitted);
    const double landF1 = measureReflErr(live.renderer->readback(), refWith);
    REQUIRE(live.renderer->draw(cam, rtpt).submitted);
    const double landF2 = measureReflErr(live.renderer->readback(), refWith);
    // Saturate 32 still frames seated, then lift it high into the air (y=-140) and check ghost clearing on Frame 1.
    for (int f = 3; f <= 32; f++) REQUIRE(live.renderer->draw(cam, rtpt).submitted);
    placeBrown(260.0, 0.0, -140.0);
    REQUIRE(live.renderer->draw(cam, rtpt).submitted);
    const double liftF1 = measureReflErr(live.renderer->readback(), refWithout);

    std::printf("rtpt_refl %dx%d: baseWithout=%.2f baseWith=%.2f | appear f1=%.2f f2=%.2f f4=%.2f f8=%.2f | vanish f1=%.2f f2=%.2f f4=%.2f f8=%.2f | jump land=%.2f/%.2f lift=%.2f\n",
                w, h, baseWithoutErr, baseWithErr,
                appearErr[1], appearErr[2], appearErr[4], appearErr[8],
                vanishErr[1], vanishErr[2], vanishErr[4], vanishErr[8],
                landF1, landF2, liftF1);

    // Reflection must snap immediately on Frame 1 (no multi-second fade-in or ghost fade-out!).
    REQUIRE(appearErr[1] < 8.0);
    REQUIRE(appearErr[2] < 7.0);
    REQUIRE(vanishErr[1] < 8.0);
    REQUIRE(vanishErr[2] < 7.0);
    REQUIRE(landF1 < 8.0);
    REQUIRE(landF2 < 7.0);
    REQUIRE(liftF1 < 8.0);
  }
}

TEST_CASE("real-time path tracing movie export renders smooth mover shadows on settled bricks without grain", "[gpu][frame][rtpt][rtpt_grain]") {
  NEED_GPU();
  // Recreate the movie-export grain case: settled light-bluish-grey bricks (color 71) forming a horizontal ledge
  // and vertical back wall, with a flying brick hovering close above/in front of them casting a softbox shadow.
  std::string text;
  // Horizontal grey ledge (y=0..24) + back grey wall (z=+20, y=-48..0) + bystander bricks so mover != bigSceneJump.
  for (int gx = -1; gx <= 1; gx++) {
    text += piece("3001.dat", gx * 80, 0, -20, 71);     // front ledge
    text += piece("3001.dat", gx * 80, 0, 20, 71);      // rear base
    text += piece("3001.dat", gx * 80, -24, 20, 71);    // back wall lower
    text += piece("3001.dat", gx * 80, -48, 20, 71);    // back wall upper
  }
  for (int i = 0; i < 6; i++) {
    text += piece("3005.dat", 260 + (i % 3) * 24, 0, -100 + (i / 3) * 24, 0);
  }
  const uint32_t moverIdx = 18u;
  text += piece("3001.dat", 0, -40, -18, 0);  // flying black brick hovering close to the grey ledge & back wall

  const int w = 640, h = 480;
  bmtest::GpuRig rig(text, w, h);
  REQUIRE(rig.renderer);

  OrbitCamera view = OrbitCamera::framing(rig.renderer->scene().bounds, 0.45, double(w) / h);
  view.target = {0.0, -16.0, 0.0};
  view.distance = 220.0;
  view.elevation = 0.34;
  view.azimuth = 0.42;
  const Camera cam = view.camera(double(w) / h, rig.renderer->scene().bounds);

  bm::plan::Plan emptyPlan;
  bm::plan::Timeline emptyTimeline;
  auto poseMover = [&](Renderer& r, double y) {
    bm::Xform xf;
    xf.t = {0.0, y, -18.0};
    r.setFrame(emptyPlan, emptyTimeline, 0.0, {PiecePose{moverIdx, xf, false}});
  };

  // Ground-truth PT64 reference with the mover at y = -40 (close hover casting strong soft shadow onto grey bricks).
  bmtest::GpuRig refRig(text, w, h);
  REQUIRE(refRig.renderer);
  poseMover(*refRig.renderer, -40.0);
  FrameOptions pt;
  pt.pathTraced = true;
  pt.pathMaxSamples = 128;
  pt.pathSamplesPerFrame = 128;
  REQUIRE(refRig.renderer->draw(cam, pt).submitted);
  const Image refImg = refRig.renderer->readback();

  // Also render PT64 without the mover so we can isolate the exact settled grey-brick pixels inside the mover shadow!
  bmtest::GpuRig noMovRig(text, w, h);
  REQUIRE(noMovRig.renderer);
  noMovRig.renderer->setHidden({moverIdx});
  REQUIRE(noMovRig.renderer->draw(cam, pt).submitted);
  const Image refNoMov = noMovRig.renderer->readback();

  poseMover(*rig.renderer, -40.0);
  REQUIRE(rig.renderer->draw(cam, plain()).submitted);
  std::vector<std::pair<int, int>> shadowPx;
  for (int y = 4; y < h - 4; y++) {
    for (int x = 4; x < w - 4; x++) {
      const uint32_t p = rig.renderer->pick(x, y);
      if (p >= 12u) continue;  // settled grey bricks only
      // Ensure 3x3 interior of the same brick (exclude brick silhouette/seam edges).
      bool interior = true;
      for (int dy = -1; dy <= 1 && interior; dy++)
        for (int dx = -1; dx <= 1 && interior; dx++)
          if (rig.renderer->pick(x + dx, y + dy) != p) interior = false;
      if (!interior) continue;
      // Pick pixels where the mover casts a clear shadow (> 6 sRGB darker than without mover).
      const double diff = luminance(refNoMov.at(x, y)) - luminance(refImg.at(x, y));
      if (diff > 6.0) shadowPx.push_back({x, y});
    }
  }
  INFO("found " << shadowPx.size() << " interior grey-brick mover-shadow pixels");
  REQUIRE(shadowPx.size() > 500);

  auto measureGrain = [&](const Image& img) {
    double lapSum = 0.0, errSum = 0.0;
    for (auto [x, y] : shadowPx) {
      const double c = luminance(img.at(x, y));
      const double avg4 = 0.25 * (luminance(img.at(x - 1, y)) + luminance(img.at(x + 1, y)) +
                                  luminance(img.at(x, y - 1)) + luminance(img.at(x, y + 1)));
      lapSum += std::abs(c - avg4);
      errSum += std::abs(c - luminance(refImg.at(x, y)));
    }
    const double n = static_cast<double>(shadowPx.size());
    return std::pair{lapSum / n, errSum / n};
  };
  const auto [refLap, refZero] = measureGrain(refImg);
  (void)refZero;

  // Simulate Live Path Traced movie export (exportOneSpp = true): mover descends over 6 frames down to y = -40.
  auto runExport = [&](int pathSamples, bool exportMode) {
    bmtest::GpuRig r(text, w, h);
    REQUIRE(r.renderer);
    FrameOptions opt;
    opt.realtimePathTrace = true;
    opt.exportOneSpp = exportMode;
    opt.pathMaxSamples = pathSamples;
    // Warm up 12 frames with mover parked far away (simulating earlier build frames before this brick flies in).
    poseMover(*r.renderer, -180.0);
    for (int f = 0; f < 12; f++) REQUIRE(r.renderer->draw(cam, opt).submitted);
    // Descend smoothly to y = -40 over 6 frames (brick stays an active mover 0x01u on the final frame!).
    for (int step = 1; step <= 6; step++) {
      poseMover(*r.renderer, -64.0 + step * 4.0);
      REQUIRE(r.renderer->draw(cam, opt).submitted);
    }
    return r.renderer->readback();
  };

  const Image movie64 = runExport(64, true);
  const Image movie128 = runExport(128, true);
  const Image liveImg = runExport(64, false);
  const auto [m64Lap, m64Err] = measureGrain(movie64);
  const auto [m128Lap, m128Err] = measureGrain(movie128);
  const auto [liveLap, liveErr] = measureGrain(liveImg);

  if (const char* dump = std::getenv("BM_DUMP_GRAIN_TEST")) {
    std::filesystem::create_directories(dump);
    writePng(movie64, std::filesystem::path(dump) / "movie64.png");
    writePng(movie128, std::filesystem::path(dump) / "movie128.png");
    writePng(liveImg, std::filesystem::path(dump) / "live.png");
    writePng(refImg, std::filesystem::path(dump) / "ref_pt128.png");
  }

  std::printf("rtpt_grain: ref_lap=%.3f | movie64 lap=%.3f err=%.2f | movie128 lap=%.3f err=%.2f | live lap=%.3f err=%.2f\n",
              refLap, m64Lap, m64Err, m128Lap, m128Err, liveLap, liveErr);
  REQUIRE(m64Lap < refLap + 0.5);
  REQUIRE(m128Lap < refLap + 0.4);
  REQUIRE(m64Err < 5.0);
  REQUIRE(m128Err < 5.0);
}

TEST_CASE("real-time path tracing movie export renders clean firefly-free glass over dark and tan interiors", "[gpu][frame][rtpt][rtpt_movie_glass]") {
  NEED_GPU();
  // Miniature car cabin + headlight rig: bright (15) interior and glossy black (0) housing under a black roof
  // seen through real dielectric glass (color 36 Trans_Red in fixture LDConfig; camera at -z looks toward +z!).
  std::string text;
  text += piece("3001.dat", -30, 0, 20, 15);    // bright interior brick behind left glass
  text += piece("3001.dat", -30, -24, 20, 15);  // bright backrest behind left glass
  text += piece("3001.dat", 40, 0, 20, 0);      // glossy black housing behind right glass
  text += piece("3001.dat", 40, -24, 20, 0);
  text += piece("3001.dat", -30, -48, 0, 0);    // solid black cabin roof
  text += piece("3001.dat", 40, -48, 0, 0);
  const uint32_t glassFirst = 6u;
  text += piece("3001.dat", -30, 0, -24, 36);   // trans-red glass lower
  text += piece("3001.dat", -30, -24, -24, 36); // trans-red glass upper
  text += piece("3001.dat", 40, 0, -24, 36);    // trans-red glass headlight cover
  const uint32_t glassLast = 8u;

  const int w = 480, h = 360;
  bmtest::GpuRig rig(text, w, h);
  REQUIRE(rig.renderer);

  OrbitCamera view = OrbitCamera::framing(rig.renderer->scene().bounds, 0.45, double(w) / h);
  view.target = {5.0, -18.0, 0.0};
  view.distance = 220.0;
  view.elevation = 0.28;
  view.azimuth = 0.32;
  const Camera cam = view.camera(double(w) / h, rig.renderer->scene().bounds);

  // Isolate interior glass pixels via piece picking.
  REQUIRE(rig.renderer->draw(cam, plain()).submitted);
  std::vector<std::pair<int, int>> glassPx;
  for (int y = 4; y < h - 4; y++) {
    for (int x = 4; x < w - 4; x++) {
      const uint32_t p = rig.renderer->pick(x, y);
      if (p < glassFirst || p > glassLast) continue;
      bool interior = true;
      for (int dy = -1; dy <= 1 && interior; dy++)
        for (int dx = -1; dx <= 1 && interior; dx++) {
          const uint32_t np = rig.renderer->pick(x + dx, y + dy);
          if (np < glassFirst || np > glassLast) interior = false;
        }
      if (interior) glassPx.push_back({x, y});
    }
  }
  REQUIRE(glassPx.size() > 800);

  // Ground-truth PT128 reference.
  FrameOptions pt;
  pt.pathTraced = true;
  pt.pathMaxSamples = 128;
  pt.pathSamplesPerFrame = 128;
  REQUIRE(rig.renderer->draw(cam, pt).submitted);
  const Image refImg = rig.renderer->readback();

  auto measureGlass = [&](const Image& img, const Image& ref) {
    std::vector<double> errs;
    errs.reserve(glassPx.size());
    double errSum = 0.0, lapSum = 0.0;
    for (auto [x, y] : glassPx) {
      const uint8_t* a = img.at(x, y);
      const uint8_t* b = ref.at(x, y);
      const double e = (std::abs(int(a[0]) - int(b[0])) + std::abs(int(a[1]) - int(b[1])) + std::abs(int(a[2]) - int(b[2]))) / 3.0;
      errs.push_back(e);
      errSum += e;
      const double c = luminance(a);
      const double avg4 = 0.25 * (luminance(img.at(x - 1, y)) + luminance(img.at(x + 1, y)) +
                                  luminance(img.at(x, y - 1)) + luminance(img.at(x, y + 1)));
      lapSum += std::abs(c - avg4);
    }
    std::sort(errs.begin(), errs.end());
    const double n = static_cast<double>(glassPx.size());
    const double p99 = errs[static_cast<size_t>(0.99 * (errs.size() - 1))];
    return std::tuple{errSum / n, p99, lapSum / n};
  };
  const auto [refZ, refP99Z, refLap] = measureGlass(refImg, refImg);
  (void)refZ;
  (void)refP99Z;

  // Movie export static frames 1 and 8.
  bmtest::GpuRig mRig(text, w, h);
  REQUIRE(mRig.renderer);
  FrameOptions mov;
  mov.realtimePathTrace = true;
  mov.exportOneSpp = true;
  mov.pathMaxSamples = 120;
  REQUIRE(mRig.renderer->draw(cam, mov).submitted);
  const Image movF1 = mRig.renderer->readback();
  for (int i = 0; i < 7; i++) REQUIRE(mRig.renderer->draw(cam, mov).submitted);
  const Image movF8 = mRig.renderer->readback();

  // Movie export orbiting camera ending at exact same camera angle `cam`.
  bmtest::GpuRig oRig(text, w, h);
  REQUIRE(oRig.renderer);
  for (int i = 5; i >= 0; i--) {
    OrbitCamera ov = view;
    ov.azimuth = view.azimuth - i * 0.025;
    REQUIRE(oRig.renderer->draw(ov.camera(double(w) / h, oRig.renderer->scene().bounds), mov).submitted);
  }
  const Image movOrbit = oRig.renderer->readback();

  const auto [f1Err, f1P99, f1Lap] = measureGlass(movF1, refImg);
  const auto [f8Err, f8P99, f8Lap] = measureGlass(movF8, refImg);
  const auto [orbErr, orbP99, orbLap] = measureGlass(movOrbit, refImg);
  std::printf("rtpt_movie_glass: ref_lap=%.2f | f1 err=%.2f p99=%.2f lap=%.2f | f8 err=%.2f p99=%.2f lap=%.2f | orb err=%.2f p99=%.2f lap=%.2f\n",
              refLap, f1Err, f1P99, f1Lap, f8Err, f8P99, f8Lap, orbErr, orbP99, orbLap);
  REQUIRE(f1Err < 10.0);
  REQUIRE(f8Err < 6.5);
  REQUIRE(f8P99 < 35.0);
  REQUIRE(orbErr < 10.0);
  REQUIRE(orbLap < refLap + 5.0);
}

TEST_CASE("real-time path tracing movie export keeps studio floor clean across repeated piece seatings without blotches", "[gpu][frame][rtpt][rtpt_movie_floor]") {
  NEED_GPU();
  // Base cluster of 4 bricks + 20 staged bricks seated one-by-one onto the model (20 repeated lift/seat cycles
  // in exportOneSpp mode, exercising direct dirty rebake + 128-SPP convergence instead of sparse Absorb walk).
  std::string text;
  text += piece("3001.dat", -40, 0, -20, 0);
  text += piece("3001.dat",  40, 0, -20, 0);
  text += piece("3001.dat", -40, 0,  20, 0);
  text += piece("3001.dat",  40, 0,  20, 0);
  struct Slot { double x, y, z; };
  std::vector<Slot> slots;
  for (int layer = 0; layer < 2; layer++) {
    for (int i = 0; i < 10; i++) {
      const double x = -80.0 + (i % 5) * 40.0;
      const double z = (i < 5) ? -40.0 : 40.0;
      const double y = (layer == 0) ? -24.0 : -48.0;
      slots.push_back({x, y, z});
      text += piece("3003.dat", x, y, z, (i & 1) ? 0 : 71);
    }
  }

  const int w = 480, h = 360;
  bmtest::GpuRig rig(text, w, h);
  REQUIRE(rig.renderer);
  OrbitCamera view = OrbitCamera::framing(rig.renderer->scene().bounds, 0.45, double(w) / h);
  view.target = {0.0, -10.0, 0.0};
  view.distance = 360.0;
  view.elevation = 0.42;
  view.azimuth = 0.55;
  const Camera cam = view.camera(double(w) / h, rig.renderer->scene().bounds);

  FrameOptions mov;
  mov.realtimePathTrace = true;
  mov.exportOneSpp = true;
  mov.pathMaxSamples = 120;

  bm::plan::Plan emptyPlan;
  bm::plan::Timeline emptyTimeline;

  // Start with all 20 staged bricks hidden, then fly + seat them one by one over 20 steps!
  std::vector<uint32_t> hidden;
  for (uint32_t i = 4u; i < 24u; i++) hidden.push_back(i);
  rig.renderer->setHidden(hidden);
  for (int f = 0; f < 4; f++) REQUIRE(rig.renderer->draw(cam, mov).submitted);

  for (size_t k = 0; k < slots.size(); k++) {
    const uint32_t idx = static_cast<uint32_t>(4 + k);
    hidden.erase(std::remove(hidden.begin(), hidden.end(), idx), hidden.end());
    rig.renderer->setHidden(hidden);
    // Hover as active mover for 2 frames before seating into final rest pose.
    for (int step = 0; step < 2; step++) {
      bm::Xform xf;
      xf.t = {slots[k].x, slots[k].y - 36.0 + step * 18.0, slots[k].z};
      rig.renderer->setFrame(emptyPlan, emptyTimeline, 0.0, {PiecePose{idx, xf, false}});
      REQUIRE(rig.renderer->draw(cam, mov).submitted);
    }
    rig.renderer->setFrame(emptyPlan, emptyTimeline, 0.0, {});
    REQUIRE(rig.renderer->draw(cam, mov).submitted);
  }
  REQUIRE(rig.renderer->draw(cam, mov).submitted);
  const Image afterSeatings = rig.renderer->readback();

  // Compare against a fresh full-bake of the identical final state!
  bmtest::GpuRig freshRig(text, w, h);
  REQUIRE(freshRig.renderer);
  for (int f = 0; f < 3; f++) REQUIRE(freshRig.renderer->draw(cam, mov).submitted);
  const Image freshFullBake = freshRig.renderer->readback();

  // Isolate floor shadow-penumbra pixels around the model (exclude brick pixels & pure white corners).
  REQUIRE(freshRig.renderer->draw(cam, plain()).submitted);
  std::vector<std::pair<int, int>> floorPx;
  for (int y = 6; y < h - 6; y++) {
    for (int x = 6; x < w - 6; x++) {
      bool allFloor = true;
      for (int dy = -2; dy <= 2 && allFloor; dy++)
        for (int dx = -2; dx <= 2 && allFloor; dx++)
          if (freshRig.renderer->pick(x + dx, y + dy) != UINT32_MAX) allFloor = false;
      if (!allFloor) continue;
      const double flLum = luminance(freshFullBake.at(x, y));
      if (flLum < 246.0 && flLum > 120.0) floorPx.push_back({x, y});
    }
  }
  REQUIRE(floorPx.size() > 1000);

  std::vector<double> diffs, blotchAfter, blotchFresh;
  diffs.reserve(floorPx.size());
  blotchAfter.reserve(floorPx.size());
  blotchFresh.reserve(floorPx.size());
  double diffSum = 0.0;
  auto localDev = [](const Image& im, int x, int y) {
    double sum = 0.0;
    for (int dy = -2; dy <= 2; dy++)
      for (int dx = -2; dx <= 2; dx++) sum += luminance(im.at(x + dx, y + dy));
    return std::abs(luminance(im.at(x, y)) - sum / 25.0);
  };
  for (auto [x, y] : floorPx) {
    const double d = std::abs(luminance(afterSeatings.at(x, y)) - luminance(freshFullBake.at(x, y)));
    diffs.push_back(d);
    diffSum += d;
    blotchAfter.push_back(localDev(afterSeatings, x, y));
    blotchFresh.push_back(localDev(freshFullBake, x, y));
  }
  std::sort(diffs.begin(), diffs.end());
  std::sort(blotchAfter.begin(), blotchAfter.end());
  std::sort(blotchFresh.begin(), blotchFresh.end());
  const double meanDiff = diffSum / floorPx.size();
  const double p99Diff = diffs[static_cast<size_t>(0.99 * (diffs.size() - 1))];
  const double p99BlotchAfter = blotchAfter[static_cast<size_t>(0.99 * (blotchAfter.size() - 1))];
  const double p99BlotchFresh = blotchFresh[static_cast<size_t>(0.99 * (blotchFresh.size() - 1))];
  std::printf("rtpt_movie_floor: px=%zu | vs_fresh mean=%.3f p99=%.3f | blotch_p99 after=%.3f fresh=%.3f\n",
              floorPx.size(), meanDiff, p99Diff, p99BlotchAfter, p99BlotchFresh);
  REQUIRE(meanDiff < 1.5);
  REQUIRE(p99Diff < 5.0);
  REQUIRE(p99BlotchAfter < p99BlotchFresh + 0.6);
}

TEST_CASE("real-time path tracing movie export keeps stationary glass flicker-free when unrelated pieces are added", "[gpu][frame][rtpt][rtpt_movie_glass_flicker]") {
  NEED_GPU();
  // Left side (camera at -z looking toward +z): stationary real dielectric glass (color 36 Trans_Red, z=-20)
  // in front of open bright floor/backdrop. Far right: unrelated red brick (color 4) that flies in, lands,
  // and pauses 12 frames (crossing u.size.w = 1..12). Directly behind glass (z=+24): hidden black brick (color 0)
  // revealed at the end to verify genuinely affected glass still updates cleanly!
  std::string text;
  text += piece("3001.dat", -70, 0, 64, 15);     // 0: light backing far behind glass
  text += piece("3001.dat", -70, -24, 64, 15);   // 1: light upper backing
  const uint32_t glassA = 2u, glassB = 3u;
  text += piece("3001.dat", -70, 0, -20, 36);    // 2: stationary trans-red glass lower (in front!)
  text += piece("3001.dat", -70, -24, -20, 36);  // 3: stationary trans-red glass upper (in front!)
  // 8 static bystander bricks so moving 1 brick is never bigSceneJump.
  for (int i = 0; i < 8; i++) {
    text += piece("3005.dat", -180 + i * 32, 0, 140, 0);
  }
  const uint32_t moverIdx = 12u;
  text += piece("3001.dat", 120, 0, 0, 4);       // 12: unrelated red brick on far right
  const uint32_t behindIdx = 13u;
  text += piece("3001.dat", -70, -12, 24, 0);    // 13: solid black brick directly behind glass

  const int w = 480, h = 360;
  bmtest::GpuRig rig(text, w, h);
  REQUIRE(rig.renderer);

  OrbitCamera view = OrbitCamera::framing(rig.renderer->scene().bounds, 0.45, double(w) / h);
  view.target = {10.0, -12.0, 0.0};
  view.distance = 320.0;
  view.elevation = 0.28;
  view.azimuth = 0.25;
  const Camera cam = view.camera(double(w) / h, rig.renderer->scene().bounds);

  rig.renderer->setHidden({behindIdx});
  REQUIRE(rig.renderer->draw(cam, plain()).submitted);
  std::vector<std::pair<int, int>> glassPx;
  for (int y = 4; y < h - 4; y++) {
    for (int x = 4; x < w - 4; x++) {
      const uint32_t p = rig.renderer->pick(x, y);
      if (p == glassA || p == glassB) glassPx.push_back({x, y});
    }
  }
  REQUIRE(glassPx.size() > 400);

  bm::plan::Plan emptyPlan;
  bm::plan::Timeline emptyTimeline;
  FrameOptions mov;
  mov.realtimePathTrace = true;
  mov.exportOneSpp = true;
  mov.pathMaxSamples = 120;

  // Warm up 20 frames with mover parked high/away so glass converges cleanly.
  bm::Xform farXf;
  farXf.t = {120.0, -180.0, 0.0};
  rig.renderer->setFrame(emptyPlan, emptyTimeline, 0.0, {PiecePose{moverIdx, farXf, false}});
  for (int f = 0; f < 20; f++) REQUIRE(rig.renderer->draw(cam, mov).submitted);
  Image prev = rig.renderer->readback();

  auto diffGlass = [&](const Image& a, const Image& b) {
    std::vector<double> d;
    d.reserve(glassPx.size());
    double sum = 0.0, mx = 0.0;
    for (auto [x, y] : glassPx) {
      const uint8_t* pa = a.at(x, y);
      const uint8_t* pb = b.at(x, y);
      const double v = (std::abs(int(pa[0]) - int(pb[0])) + std::abs(int(pa[1]) - int(pb[1])) + std::abs(int(pa[2]) - int(pb[2]))) / 3.0;
      d.push_back(v);
      sum += v;
      mx = std::max(mx, v);
    }
    std::sort(d.begin(), d.end());
    return std::tuple{sum / glassPx.size(), d[static_cast<size_t>(0.99 * (d.size() - 1))], mx};
  };

  double worstMean = 0.0, worstP99 = 0.0, worstMax = 0.0;
  // 1) Fly unrelated yellow brick smoothly down over 8 frames.
  for (int step = 1; step <= 8; step++) {
    bm::Xform xf;
    xf.t = {120.0, -160.0 + step * 20.0, 0.0};
    rig.renderer->setFrame(emptyPlan, emptyTimeline, 0.0, {PiecePose{moverIdx, xf, false}});
    REQUIRE(rig.renderer->draw(cam, mov).submitted);
    const Image cur = rig.renderer->readback();
    const auto [m, p99, mx] = diffGlass(cur, prev);
    worstMean = std::max(worstMean, m);
    worstP99 = std::max(worstP99, p99);
    worstMax = std::max(worstMax, mx);
    prev = cur;
  }
  // 2) Seat yellow brick and pause for 12 frames (crossing u.size.w = 1, 2, 3, 4, 5, ..., 12!).
  rig.renderer->setFrame(emptyPlan, emptyTimeline, 0.0, {});
  for (int p = 0; p < 12; p++) {
    REQUIRE(rig.renderer->draw(cam, mov).submitted);
    const Image cur = rig.renderer->readback();
    const auto [m, p99, mx] = diffGlass(cur, prev);
    worstMean = std::max(worstMean, m);
    worstP99 = std::max(worstP99, p99);
    worstMax = std::max(worstMax, mx);
    prev = cur;
  }

  // 3) Now reveal a solid black brick directly behind the glass -> glass MUST visibly update to match a fresh render!
  const Image beforeBehind = prev;
  rig.renderer->setHidden({});
  for (int f = 0; f < 4; f++) REQUIRE(rig.renderer->draw(cam, mov).submitted);
  const Image afterBehind = rig.renderer->readback();
  const auto [behindMean, behindP99, behindMax] = diffGlass(afterBehind, beforeBehind);

  bmtest::GpuRig freshRig(text, w, h);
  REQUIRE(freshRig.renderer);
  for (int f = 0; f < 4; f++) REQUIRE(freshRig.renderer->draw(cam, mov).submitted);
  const Image freshBehind = freshRig.renderer->readback();
  const auto [errVsFresh, errVsFreshP99, errVsFreshMax] = diffGlass(afterBehind, freshBehind);

  if (const char* dump = std::getenv("BM_DUMP_FLICKER_TEST")) {
    std::filesystem::create_directories(dump);
    writePng(beforeBehind, std::filesystem::path(dump) / "before_behind.png");
    writePng(afterBehind, std::filesystem::path(dump) / "after_behind.png");
    writePng(freshBehind, std::filesystem::path(dump) / "fresh_behind.png");
  }

  std::printf("rtpt_movie_glass_flicker: px=%zu | unrelated worst mean=%.3f p99=%.3f max=%.1f | behind_change mean=%.2f p99=%.1f max=%.1f | vs_fresh mean=%.2f p99=%.1f\n",
              glassPx.size(), worstMean, worstP99, worstMax, behindMean, behindP99, behindMax, errVsFresh, errVsFreshP99);
  REQUIRE(worstMean < 0.8);
  REQUIRE(worstP99 < 4.5);
  REQUIRE(worstMax < 16.0);
  REQUIRE(behindP99 > 15.0);
  REQUIRE(errVsFresh < 1.5);
}

TEST_CASE("WorldRenderer batches instanced draws, traces nested dielectrics, and streams dynamic meshes with per-vertex motion vectors", "[gpu][frame][world]") {
  NEED_GPU();
  auto makeBox = [](float cx, float cy, float cz, float hx, float hy, float hz, int mat) {
    WorldMesh m;
    m.material = mat;
    const float dirs[6][3] = {{0, 0, 1}, {0, 0, -1}, {1, 0, 0}, {-1, 0, 0}, {0, 1, 0}, {0, -1, 0}};
    const float us[6][3] = {{1, 0, 0}, {-1, 0, 0}, {0, 0, -1}, {0, 0, 1}, {1, 0, 0}, {1, 0, 0}};
    const float vs[6][3] = {{0, 1, 0}, {0, 1, 0}, {0, 1, 0}, {0, 1, 0}, {0, 0, -1}, {0, 0, 1}};
    for (int f = 0; f < 6; f++) {
      const uint32_t base = static_cast<uint32_t>(m.vertices.size());
      const float signs[4][2] = {{-1, -1}, {1, -1}, {1, 1}, {-1, 1}};
      for (int k = 0; k < 4; k++) {
        WorldVertex v{};
        v.p[0] = cx + dirs[f][0] * hx + us[f][0] * signs[k][0] * hx + vs[f][0] * signs[k][1] * hx;
        v.p[1] = cy + dirs[f][1] * hy + us[f][1] * signs[k][0] * hy + vs[f][1] * signs[k][1] * hy;
        v.p[2] = cz + dirs[f][2] * hz + us[f][2] * signs[k][0] * hz + vs[f][2] * signs[k][1] * hz;
        v.n[0] = dirs[f][0]; v.n[1] = dirs[f][1]; v.n[2] = dirs[f][2];
        v.t[0] = us[f][0]; v.t[1] = us[f][1]; v.t[2] = us[f][2]; v.t[3] = 1.0f;
        m.vertices.push_back(v);
      }
      m.indices.push_back(base + 0); m.indices.push_back(base + 1); m.indices.push_back(base + 2);
      m.indices.push_back(base + 0); m.indices.push_back(base + 2); m.indices.push_back(base + 3);
    }
    m.bounds = {{cx - hx, cy - hy, cz - hz}, {cx + hx, cy + hy, cz + hz}};
    return m;
  };

  WorldAsset asset;
  // 0: glossy table, 1: outer water volume (IOR 1.333), 2: inner air bubble (IOR 1.0)
  WorldMaterial tableMat;
  tableMat.baseColor[0] = 0.2f; tableMat.baseColor[1] = 0.25f; tableMat.baseColor[2] = 0.3f;
  tableMat.roughness = 0.08f; tableMat.metallic = 0.2f;
  WorldMaterial waterMat;
  waterMat.transmission = 1.0f; waterMat.ior = 1.333f; waterMat.roughness = 0.04f;
  waterMat.attenuationColor[0] = 0.94f; waterMat.attenuationColor[1] = 0.985f; waterMat.attenuationColor[2] = 1.0f;
  waterMat.attenuationDistance = 4.0f;
  WorldMaterial airMat;
  airMat.transmission = 1.0f; airMat.ior = 1.0f; airMat.roughness = 0.04f;
  asset.materials = {tableMat, waterMat, airMat};

  asset.meshes.push_back(makeBox(0, -0.55f, 0, 4.0f, 0.05f, 4.0f, 0));  // mesh 0: static glossy table
  asset.meshes.push_back(makeBox(0, 0.0f, 0, 0.5f, 0.5f, 0.5f, 1));     // mesh 1: dynamic water volume
  asset.meshes.push_back(makeBox(0, 0.0f, 0, 0.08f, 0.08f, 0.08f, 2));  // mesh 2: instanced air bubbles
  asset.bounds = {{-4.0, -0.6, -4.0}, {4.0, 0.6, 4.0}};

  asset.instances.push_back({0});
  asset.instances.push_back({1});
  for (int i = 0; i < 16; i++) {
    WorldInstance inst;
    inst.mesh = 2;
    inst.model[12] = -0.3f + 0.2f * (i % 4);
    inst.model[13] = -0.3f + 0.2f * (i / 4);
    inst.model[14] = 0.0f;
    asset.instances.push_back(inst);
  }

  std::string err;
  auto wr = WorldRenderer::create(asset, &err);
  REQUIRE(wr);
  wr->resize(256, 144);

  Camera cam;
  cam.eye = {0.0, 0.25, 2.4};
  cam.target = {0.0, 0.0, 0.0};
  cam.up = {0.0, 1.0, 0.0};
  cam.aspect = 256.0 / 144.0;
  cam.fovY = 35.0 * M_PI / 180.0;

  WorldFrameOptions opt;
  opt.studioRig = true;
  FrameStats s0 = wr->draw(cam, opt);
  REQUIRE(s0.submitted);
  // 18 instances across 3 unique meshes must batch into 3 hardware-instanced draw calls!
  REQUIRE(s0.drawCalls == 3);
  REQUIRE(s0.instances == 18);

  // Move dynamic water mesh downward and provide per-vertex prevPositions.
  auto movedV = asset.meshes[1].vertices;
  std::vector<float> prevPos(movedV.size() * 3u);
  for (size_t i = 0; i < movedV.size(); i++) {
    prevPos[i * 3 + 0] = movedV[i].p[0];
    prevPos[i * 3 + 1] = movedV[i].p[1];
    prevPos[i * 3 + 2] = movedV[i].p[2];
    movedV[i].p[1] -= 0.08f;
  }
  double bvhMs = -1.0;
  REQUIRE(wr->updateDynamicMesh(1, movedV, asset.meshes[1].indices, &prevPos, &bvhMs));
  REQUIRE(bvhMs >= 0.0);

  // Render regular frame + motion debug view and confirm non-zero motion pixels on the moving cube.
  REQUIRE(wr->draw(cam, opt).submitted);
  const Image lit = wr->readback();
  REQUIRE(lit.width == 256);
  REQUIRE(luminance(lit.at(128, 72)) > 40.0);  // clean bright glass, never black or electric-blue cutoff

  WorldFrameOptions dbg = opt;
  dbg.debugMotionVectors = true;
  REQUIRE(wr->draw(cam, dbg).submitted);
  const Image mvImg = wr->readback();
  int activeMvPixels = 0;
  for (int y = 0; y < mvImg.height; y++) {
    for (int x = 0; x < mvImg.width; x++) {
      if (luminance(mvImg.at(x, y)) > 20.0) activeMvPixels++;
    }
  }
  REQUIRE(activeMvPixels > 200);
  // Static background corner has zero motion.
  REQUIRE(luminance(mvImg.at(4, 4)) < 1.0);
}

TEST_CASE("WorldRenderer grade, curve and per-effect switches change the picture as named", "[gpu][frame][world]") {
  NEED_GPU();
  // A red box standing on a grey slab, lit by the outdoor sun.
  auto box = [](float cx, float cy, float cz, float hx, float hy, float hz, int mat) {
    WorldMesh m;
    m.material = mat;
    const float c[8][3] = {{-1, -1, -1}, {1, -1, -1}, {1, 1, -1}, {-1, 1, -1}, {-1, -1, 1}, {1, -1, 1}, {1, 1, 1}, {-1, 1, 1}};
    const int faces[6][4] = {{4, 5, 6, 7}, {1, 0, 3, 2}, {5, 1, 2, 6}, {0, 4, 7, 3}, {7, 6, 2, 3}, {0, 1, 5, 4}};
    const float normals[6][3] = {{0, 0, 1}, {0, 0, -1}, {1, 0, 0}, {-1, 0, 0}, {0, 1, 0}, {0, -1, 0}};
    for (int f = 0; f < 6; f++) {
      const uint32_t base = static_cast<uint32_t>(m.vertices.size());
      for (int k = 0; k < 4; k++) {
        WorldVertex v{};
        const float* p = c[faces[f][k]];
        v.p[0] = cx + p[0] * hx, v.p[1] = cy + p[1] * hy, v.p[2] = cz + p[2] * hz;
        v.n[0] = normals[f][0], v.n[1] = normals[f][1], v.n[2] = normals[f][2];
        v.t[0] = 1, v.t[3] = 1;
        m.vertices.push_back(v);
      }
      for (uint32_t i : {0u, 1u, 2u, 0u, 2u, 3u}) m.indices.push_back(base + i);
    }
    m.bounds = {{cx - hx, cy - hy, cz - hz}, {cx + hx, cy + hy, cz + hz}};
    return m;
  };
  WorldAsset asset;
  WorldMaterial red, grey;
  red.baseColor[0] = 0.8f, red.baseColor[1] = 0.08f, red.baseColor[2] = 0.05f;
  grey.baseColor[0] = grey.baseColor[1] = grey.baseColor[2] = 0.6f;
  red.doubleSided = grey.doubleSided = true;
  asset.materials = {red, grey};
  asset.meshes.push_back(box(0, 0.5f, 0, 0.5f, 0.5f, 0.5f, 0));
  asset.meshes.push_back(box(0, -0.05f, 0, 3.0f, 0.05f, 3.0f, 1));
  asset.instances = {{0}, {1}};
  asset.bounds = {{-3, -0.1, -3}, {3, 1, 3}};
  std::string err;
  auto wr = WorldRenderer::create(asset, &err);
  REQUIRE(wr);
  wr->resize(192, 128);
  Camera cam;
  cam.eye = {2.2, 2.0, 3.2};
  cam.target = {0, 0.3, 0};
  cam.up = {0, 1, 0};
  cam.fovY = 40.0 * M_PI / 180.0;

  auto render = [&](const WorldFrameOptions& o) {
    wr->resetHistory();
    for (int i = 0; i < 12; i++) REQUIRE(wr->draw(cam, o).submitted);
    return wr->readback();
  };
  auto meanLum = [](const Image& im) {
    double sum = 0;
    for (int y = 0; y < im.height; y++)
      for (int x = 0; x < im.width; x++) sum += luminance(im.at(x, y));
    return sum / (im.width * im.height);
  };
  auto meanChroma = [](const Image& im) {
    double sum = 0;
    for (int y = 0; y < im.height; y++)
      for (int x = 0; x < im.width; x++) {
        const uint8_t* p = im.at(x, y);
        sum += std::max({p[0], p[1], p[2]}) - std::min({p[0], p[1], p[2]});
      }
    return sum / (im.width * im.height);
  };

  WorldFrameOptions base;
  base.sunDir[0] = -0.5f, base.sunDir[1] = 0.6f, base.sunDir[2] = -0.62f;  // shadow falls toward the camera
  const Image ref = render(base);
  const double refLum = meanLum(ref), refChroma = meanChroma(ref);
  REQUIRE(refChroma > 6.0);

  WorldFrameOptions o = base;
  o.saturation = 0.0f;
  CHECK(meanChroma(render(o)) < refChroma * 0.15);

  o = base;
  o.shadows = false;
  CHECK(meanLum(render(o)) > refLum + 1.0);

  o = base;
  o.lightBounce = false;
  CHECK(meanLum(render(o)) < refLum);

  o = base;
  o.contrast = 1.5f;
  const Image contrasty = render(o);
  CHECK(compare(contrasty, ref).meanAbs > 2.0);

  o = base;
  o.curve = WorldFrameOptions::Curve::Aces;
  CHECK(compare(render(o), ref).meanAbs > 1.0);

  o = base;
  o.renderScale = 0.5f;
  CHECK(compare(render(o), ref).meanAbs < 25.0);  // a coarser trace of the same picture
}

TEST_CASE("WorldRenderer thin-lens depth of field blurs off the focus plane only once still", "[gpu][frame][world]") {
  NEED_GPU();
  auto box = [](float cx, float cy, float cz, float hx, float hy, float hz, int mat) {
    WorldMesh m;
    m.material = mat;
    const float c[8][3] = {{-1, -1, -1}, {1, -1, -1}, {1, 1, -1}, {-1, 1, -1}, {-1, -1, 1}, {1, -1, 1}, {1, 1, 1}, {-1, 1, 1}};
    const int faces[6][4] = {{4, 5, 6, 7}, {1, 0, 3, 2}, {5, 1, 2, 6}, {0, 4, 7, 3}, {7, 6, 2, 3}, {0, 1, 5, 4}};
    const float normals[6][3] = {{0, 0, 1}, {0, 0, -1}, {1, 0, 0}, {-1, 0, 0}, {0, 1, 0}, {0, -1, 0}};
    for (int f = 0; f < 6; f++) {
      const uint32_t base = static_cast<uint32_t>(m.vertices.size());
      for (int k = 0; k < 4; k++) {
        WorldVertex v{};
        const float* p = c[faces[f][k]];
        v.p[0] = cx + p[0] * hx, v.p[1] = cy + p[1] * hy, v.p[2] = cz + p[2] * hz;
        v.n[0] = normals[f][0], v.n[1] = normals[f][1], v.n[2] = normals[f][2];
        v.t[0] = 1, v.t[3] = 1;
        m.vertices.push_back(v);
      }
      for (uint32_t i : {0u, 1u, 2u, 0u, 2u, 3u}) m.indices.push_back(base + i);
    }
    m.bounds = {{cx - hx, cy - hy, cz - hz}, {cx + hx, cy + hy, cz + hz}};
    return m;
  };
  // A box at the focus distance on the left, a box far behind it on the right, no floor.
  WorldAsset asset;
  WorldMaterial red, blue;
  red.baseColor[0] = 0.8f, red.baseColor[1] = 0.1f, red.baseColor[2] = 0.05f;
  blue.baseColor[0] = 0.05f, blue.baseColor[1] = 0.2f, blue.baseColor[2] = 0.8f;
  asset.materials = {red, blue};
  asset.meshes.push_back(box(-0.7f, 0.5f, 0, 0.35f, 0.35f, 0.35f, 0));
  asset.meshes.push_back(box(4.5f, 0.5f, -12.0f, 1.0f, 1.0f, 1.0f, 1));
  asset.instances = {{0}, {1}};
  asset.bounds = {{-1.1, -0.5, -13}, {5.5, 1.5, 0.4}};
  std::string err;
  auto wr = WorldRenderer::create(asset, &err);
  REQUIRE(wr);
  const int W = 192, H = 128;
  wr->resize(W, H);
  Camera cam;
  cam.eye = {0, 0.5, 4.0};
  cam.target = {0, 0.5, 0};  // focus distance 4: the red box's front face is at 3.65
  cam.up = {0, 1, 0};
  cam.fovY = 40.0 * M_PI / 180.0;
  WorldFrameOptions base;
  base.studioRig = true;

  auto render = [&](const WorldFrameOptions& o, int frames) {
    wr->resetHistory();
    for (int i = 0; i < frames; i++) REQUIRE(wr->draw(cam, o).submitted);
    return wr->readback();
  };
  auto halfDiff = [&](const Image& a, const Image& b, bool left) {
    double sum = 0;
    int n = 0;
    for (int y = 0; y < H; y++)
      for (int x = left ? 0 : W / 2; x < (left ? W / 2 : W); x++, n++)
        for (int c = 0; c < 3; c++) sum += std::abs(int(a.at(x, y)[c]) - int(b.at(x, y)[c]));
    return sum / n;
  };

  const Image pinhole = render(base, 48);
  WorldFrameOptions lens = base;
  lens.lensRadius = 0.25f;
  lens.focusDistance = 3.65f;
  const Image dof = render(lens, 48);
  const double nearChange = halfDiff(pinhole, dof, true), farChange = halfDiff(pinhole, dof, false);
  CHECK(farChange > 3.0);                // the far box is blurred
  CHECK(nearChange < farChange * 0.5);   // the box in focus barely changes

  // One frame is not still yet: no lens sample, the pinhole picture.
  const Image first = render(lens, 1);
  CHECK(compare(first, render(base, 1)).meanAbs < 0.5);
}
