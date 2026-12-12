#include "bm/ldraw/picture.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <unordered_map>
#include "earcut.h"
#include "miniz.h"

namespace bm::ldraw {
namespace {

constexpr int kMaxSide = 8192;       // a larger picture is refused
constexpr int kMaxColors = 24;
constexpr int kFlat = 10;            // neighbours this close (per channel) are one flat colour
constexpr double kSameColor = 14;    // colours this close (RGB distance) are one colour
constexpr size_t kMinArea = 6;       // smaller spots, in pixels of the traced image, are dropped

std::vector<uint8_t> fromBase64(std::string_view text) {
  std::vector<uint8_t> out;
  out.reserve(text.size() * 3 / 4);
  uint32_t bits = 0;
  int count = 0;
  for (char c : text) {
    int v;
    if (c >= 'A' && c <= 'Z') v = c - 'A';
    else if (c >= 'a' && c <= 'z') v = c - 'a' + 26;
    else if (c >= '0' && c <= '9') v = c - '0' + 52;
    else if (c == '+') v = 62;
    else if (c == '/') v = 63;
    else if (c == '=') break;
    else return {};
    bits = bits << 6 | static_cast<uint32_t>(v);
    if ((count += 6) >= 8) out.push_back(static_cast<uint8_t>(bits >> (count -= 8)));
  }
  return out;
}

using Rgb = std::array<double, 3>;
double distance(const Rgb& a, const Rgb& b) { return std::sqrt((a[0] - b[0]) * (a[0] - b[0]) + (a[1] - b[1]) * (a[1] - b[1]) + (a[2] - b[2]) * (a[2] - b[2])); }

/// Makes the image at most `side` across, averaging whole blocks of pixels by their opacity.
Image shrink(const Image& in, int side) {
  const int most = std::max(in.width, in.height);
  if (most <= side) return in;
  Image out;
  out.width = std::max(1, static_cast<int>(static_cast<int64_t>(in.width) * side / most));
  out.height = std::max(1, static_cast<int>(static_cast<int64_t>(in.height) * side / most));
  out.rgba.resize(static_cast<size_t>(out.width) * static_cast<size_t>(out.height) * 4);
  for (int y = 0; y < out.height; y++) {
    const int y0 = static_cast<int>(static_cast<int64_t>(y) * in.height / out.height), y1 = std::max(y0 + 1, static_cast<int>(static_cast<int64_t>(y + 1) * in.height / out.height));
    for (int x = 0; x < out.width; x++) {
      const int x0 = static_cast<int>(static_cast<int64_t>(x) * in.width / out.width), x1 = std::max(x0 + 1, static_cast<int>(static_cast<int64_t>(x + 1) * in.width / out.width));
      double sum[4] = {};
      for (int v = y0; v < y1; v++)
        for (int u = x0; u < x1; u++) {
          const uint8_t* p = &in.rgba[(static_cast<size_t>(v) * static_cast<size_t>(in.width) + static_cast<size_t>(u)) * 4];
          for (int k = 0; k < 3; k++) sum[k] += p[k] * p[3];
          sum[3] += p[3];
        }
      uint8_t* q = &out.rgba[(static_cast<size_t>(y) * static_cast<size_t>(out.width) + static_cast<size_t>(x)) * 4];
      for (int k = 0; k < 3; k++) q[k] = sum[3] > 0 ? static_cast<uint8_t>(std::lround(sum[k] / sum[3])) : 0;
      q[3] = static_cast<uint8_t>(std::lround(sum[3] / ((y1 - y0) * (x1 - x0))));
    }
  }
  return out;
}

/// One small number per pixel: 0 transparent, otherwise 1 + a colour of the palette.
struct Labels {
  int w = 0, h = 0;
  std::vector<uint8_t> at;
  std::vector<Rgb> palette;
};

/// What a pixel shows: up to two colours, and nothing (the rest of 1) where it is transparent.
struct Mix {
  uint8_t label[2] = {0, 0};
  float share[2] = {0, 0};
};

struct Entry {
  Rgb color;
  double weight;
  uint32_t key;
};

/// The commonest colour, then again and again the one that is both common and far from those
/// already taken, so that a photograph's many shades do not push out its one yellow word.
void addColors(std::unordered_map<uint32_t, std::pair<Rgb, double>>& bins, double least, std::vector<Rgb>& palette) {
  std::vector<Entry> left;
  for (const auto& [key, b] : bins) left.push_back({{b.first[0] / b.second, b.first[1] / b.second, b.first[2] / b.second}, b.second, key});
  std::sort(left.begin(), left.end(), [](const Entry& a, const Entry& b) { return a.weight != b.weight ? a.weight > b.weight : a.key < b.key; });
  while (!left.empty() && palette.size() < kMaxColors) {
    auto worth = [&](const Entry& e) {
      double d = 150;
      for (const Rgb& c : palette) d = std::min(d, distance(e.color, c));
      return e.weight * d * d;
    };
    size_t pick = 0;
    double most = -1;
    for (size_t k = 0; k < left.size(); k++)
      if (const double v = worth(left[k]); v > most) most = v, pick = k;
    const Rgb seed = left[pick].color;
    Rgb sum{};
    double weight = 0;
    std::vector<Entry> rest;
    for (const Entry& e : left) {
      if (distance(e.color, seed) > kSameColor) {
        rest.push_back(e);
        continue;
      }
      for (size_t k = 0; k < 3; k++) sum[k] += e.color[k] * e.weight;
      weight += e.weight;
    }
    if (weight >= least) palette.push_back({sum[0] / weight, sum[1] / weight, sum[2] / weight});
    left = std::move(rest);
  }
}

/// Finds the picture's colours and says what each pixel shows. A pixel on a soft edge shows
/// some of each of the two colours beside it, which tells where in the pixel the edge runs.
std::vector<Mix> unmix(const Image& im, std::vector<Rgb>& palette) {
  const auto w = static_cast<size_t>(im.width), h = static_cast<size_t>(im.height), n = w * h;
  auto alpha = [&](size_t i) { return im.rgba[i * 4 + 3]; };
  auto rgb = [&](size_t i) { return Rgb{double(im.rgba[i * 4]), double(im.rgba[i * 4 + 1]), double(im.rgba[i * 4 + 2])}; };
  // A pixel is flat when its neighbours look the same; the others are mostly on edges.
  std::vector<uint8_t> flat(n, 0);
  for (size_t y = 0; y < h; y++)
    for (size_t x = 0; x < w; x++) {
      const size_t i = y * w + x;
      if (alpha(i) < 250) continue;
      bool same = true;
      auto check = [&](size_t j) {
        for (size_t k = 0; k < 4; k++) same &= std::abs(int(im.rgba[i * 4 + k]) - int(im.rgba[j * 4 + k])) <= kFlat;
      };
      if (x) check(i - 1);
      if (x + 1 < w) check(i + 1);
      if (y) check(i - w);
      if (y + 1 < h) check(i + w);
      flat[i] = same;
    }
  std::unordered_map<uint32_t, std::pair<Rgb, double>> bins;
  auto count = [&](size_t i) {
    auto& b = bins[uint32_t(im.rgba[i * 4] >> 2) << 12 | uint32_t(im.rgba[i * 4 + 1] >> 2) << 6 | uint32_t(im.rgba[i * 4 + 2] >> 2)];
    const double weight = alpha(i) / 255.0;
    const Rgb c = rgb(i);
    for (size_t k = 0; k < 3; k++) b.first[k] += c[k] * weight;
    b.second += weight;
  };
  for (size_t i = 0; i < n; i++)
    if (flat[i]) count(i);
  const double least = std::min(static_cast<double>(n), std::max(3.0, static_cast<double>(n) * 2e-5));
  addColors(bins, least, palette);
  // Too few flat pixels to make a colour: judge them with the rest.
  if (palette.empty()) std::fill(flat.begin(), flat.end(), uint8_t{0});

  auto nearest = [&](const Rgb& c) {
    size_t best = 0;
    for (size_t k = 1; k < palette.size(); k++)
      if (distance(c, palette[k]) < distance(c, palette[best])) best = k;
    return static_cast<uint8_t>(best + 1);
  };
  std::vector<Mix> out(n);
  if (!palette.empty())
    for (size_t i = 0; i < n; i++)
      if (flat[i]) out[i] = {{nearest(rgb(i)), 0}, {1, 0}};
  // The closest match to a colour among the flat colours near a pixel and the blends of two of them.
  auto explain = [&](size_t i, Mix& mix) {
    const size_t x = i % w, y = i / w;
    uint8_t near[25];
    size_t nears = 0;
    for (size_t v = y < 2 ? 0 : y - 2; v <= std::min(h - 1, y + 2); v++)
      for (size_t u = x < 2 ? 0 : x - 2; u <= std::min(w - 1, x + 2); u++) {
        const size_t j = v * w + u;
        if (flat[j] && std::find(near, near + nears, out[j].label[0]) == near + nears) near[nears++] = out[j].label[0];
      }
    const Rgb c = rgb(i);
    double best = 1e9;
    for (size_t p = 0; p < nears; p++) {
      const Rgb& a = palette[near[p] - 1];
      if (const double d = distance(c, a); d < best) best = d, mix = {{near[p], 0}, {1, 0}};
      for (size_t q = p + 1; q < nears; q++) {
        const Rgb& b = palette[near[q] - 1];
        double along = 0, whole = 0;
        for (size_t k = 0; k < 3; k++) along += (c[k] - a[k]) * (b[k] - a[k]), whole += (b[k] - a[k]) * (b[k] - a[k]);
        const double t = std::clamp(along / std::max(whole, 1e-9), 0.0, 1.0);
        const double d = distance(c, {a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t}) + 2;
        if (d < best) best = d, mix = {{near[p], near[q]}, {static_cast<float>(1 - t), static_cast<float>(t)}};
      }
    }
    return best;
  };
  // Pixels that nothing beside them explains are thin lines and small marks of their own colour.
  constexpr double kExplained = 30;
  bins.clear();
  Mix mix;
  for (size_t i = 0; i < n; i++)
    if (!flat[i] && alpha(i) >= 64 && explain(i, mix) > kExplained) {
      const Rgb c = rgb(i);
      if (palette.empty() || distance(c, palette[nearest(c) - 1]) > kSameColor) count(i);
    }
  addColors(bins, least, palette);
  if (palette.empty()) return out;
  for (size_t i = 0; i < n; i++) {
    if (flat[i] || alpha(i) == 0) continue;
    const double d = explain(i, mix);
    const Rgb c = rgb(i);
    const uint8_t any = nearest(c);
    if (d > 12 && distance(c, palette[any - 1]) < d) mix = {{any, 0}, {1, 0}};
    for (float& s : mix.share) s *= static_cast<float>(alpha(i)) / 255;
    out[i] = mix;
  }
  return out;
}

/// Gives every pixel the colour it shows most of. Small pictures are traced at a multiple of
/// their size, so that soft edges come out as the smooth lines they were drawn from.
Labels label(const Image& im, int wanted) {
  Labels out;
  const std::vector<Mix> mixes = unmix(im, out.palette);
  const int side = std::max(im.width, im.height), scale = std::clamp((wanted + side - 1) / side, 1, 6);
  out.w = im.width * scale, out.h = im.height * scale;
  out.at.assign(static_cast<size_t>(out.w) * static_cast<size_t>(out.h), 0);
  auto get = [&](int x, int y) -> const Mix& { return mixes[static_cast<size_t>(std::clamp(y, 0, im.height - 1)) * static_cast<size_t>(im.width) + static_cast<size_t>(std::clamp(x, 0, im.width - 1))]; };
  constexpr double kSigma = 0.55;
  std::vector<double> bell(static_cast<size_t>(scale) * 5);  // weight of the pixels around, per place within a pixel
  for (int s = 0; s < scale; s++)
    for (int u = -2; u <= 2; u++) {
      const double d = u - ((s + 0.5) / scale - 0.5);
      bell[static_cast<size_t>(s * 5 + u + 2)] = std::exp(-d * d / (2 * kSigma * kSigma));
    }
  for (int cy = 0; cy < im.height; cy++)
    for (int cx = 0; cx < im.width; cx++) {
      const Mix& here = get(cx, cy);
      bool mixed = false;
      for (int v = -2; v <= 2; v++)
        for (int u = -2; u <= 2; u++) {
          const Mix& m = get(cx + u, cy + v);
          mixed |= m.label[0] != here.label[0] || m.share[0] != here.share[0] || m.share[1] != 0;
        }
      for (int t = 0; t < scale; t++)
        for (int s = 0; s < scale; s++) {
          uint8_t label = here.share[0] >= 0.5f ? here.label[0] : 0;
          if (mixed) {
            std::array<double, kMaxColors + 1> votes{};
            for (int v = -2; v <= 2; v++)
              for (int u = -2; u <= 2; u++) {
                const Mix& m = get(cx + u, cy + v);
                const double weight = bell[static_cast<size_t>(s * 5 + u + 2)] * bell[static_cast<size_t>(t * 5 + v + 2)];
                votes[m.label[0]] += weight * m.share[0];
                votes[m.label[1]] += weight * m.share[1];
                votes[0] += weight * (1 - m.share[0] - m.share[1]);
              }
            // Transparent or not first, then which colour: several together can outweigh nothing.
            double all = 0;
            for (double v : votes) all += v;
            label = votes[0] > all / 2 ? 0 : static_cast<uint8_t>(std::max_element(votes.begin() + 1, votes.end()) - votes.begin());
          }
          out.at[static_cast<size_t>(cy * scale + t) * static_cast<size_t>(out.w) + static_cast<size_t>(cx * scale + s)] = label;
        }
    }
  return out;
}

/// Areas of one label whose pixels touch side to side.
struct Areas {
  std::vector<int32_t> of;  // per pixel
  std::vector<size_t> size;
  std::vector<uint32_t> first;  // a pixel of each, its topmost row's leftmost
};

Areas findAreas(const Labels& l) {
  Areas a;
  a.of.assign(l.at.size(), -1);
  std::vector<uint32_t> todo;
  const auto w = static_cast<uint32_t>(l.w), h = static_cast<uint32_t>(l.h);
  for (uint32_t s = 0; s < l.at.size(); s++) {
    if (a.of[s] >= 0) continue;
    const auto id = static_cast<int32_t>(a.size.size());
    a.size.push_back(0);
    a.first.push_back(s);
    a.of[s] = id;
    todo.assign(1, s);
    while (!todo.empty()) {
      const uint32_t i = todo.back();
      todo.pop_back();
      a.size[static_cast<size_t>(id)]++;
      auto visit = [&](uint32_t j) {
        if (a.of[j] < 0 && l.at[j] == l.at[i]) a.of[j] = id, todo.push_back(j);
      };
      const uint32_t x = i % w, y = i / w;
      if (x) visit(i - 1);
      if (x + 1 < w) visit(i + 1);
      if (y) visit(i - w);
      if (y + 1 < h) visit(i + w);
    }
  }
  return a;
}

/// Gives every area smaller than `least` pixels the label it borders most. Where the two colours
/// are alike the area must be larger to stay: grain in a photograph goes before lettering does.
Areas dropSpots(Labels& l, size_t least) {
  struct Beside {
    uint32_t length = 0;
    int32_t biggest = -1;  // the largest area of this label it touches
  };
  const auto w = static_cast<size_t>(l.w);
  for (int round = 0;; round++) {
    Areas a = findAreas(l);
    std::vector<std::array<Beside, kMaxColors + 1>> border;
    std::vector<int32_t> slot(a.size.size(), -1);
    for (size_t k = 0; k < a.size.size(); k++)
      if (a.size[k] < least * 16) slot[k] = static_cast<int32_t>(border.size()), border.emplace_back();
    if (border.empty() || a.size.size() == 1 || round == 8) return a;
    auto larger = [&](int32_t p, int32_t q) { return std::pair(a.size[static_cast<size_t>(p)], p) > std::pair(a.size[static_cast<size_t>(q)], q); };
    auto touch = [&](size_t i, size_t j) {
      const int32_t s = slot[static_cast<size_t>(a.of[i])];
      if (s < 0) return;
      Beside& b = border[static_cast<size_t>(s)][l.at[j]];
      b.length++;
      if (b.biggest < 0 || larger(a.of[j], b.biggest)) b.biggest = a.of[j];
    };
    for (size_t i = 0; i < l.at.size(); i++) {
      if (i % w + 1 < w && l.at[i] != l.at[i + 1]) touch(i, i + 1), touch(i + 1, i);
      if (i + w < l.at.size() && l.at[i] != l.at[i + w]) touch(i, i + w), touch(i + w, i);
    }
    std::vector<int16_t> becomes(a.size.size(), -1);
    bool any = false;
    for (size_t k = 0; k < a.size.size(); k++) {
      if (slot[k] < 0) continue;
      const auto& b = border[static_cast<size_t>(slot[k])];
      const auto to = static_cast<uint8_t>(std::max_element(b.begin(), b.end(), [](const Beside& p, const Beside& q) { return p.length < q.length; }) - b.begin());
      // Only ever into a larger area, or two neighbours could swap colours for ever.
      if (b[to].biggest < 0 || !larger(b[to].biggest, static_cast<int32_t>(k))) continue;
      const uint8_t from = l.at[a.first[k]];
      const double contrast = from && to ? std::clamp(distance(l.palette[from - 1], l.palette[to - 1]) / 120, 0.25, 1.0) : 1;
      if (static_cast<double>(a.size[k]) * contrast * contrast < static_cast<double>(least)) becomes[k] = to, any = true;
    }
    if (!any) return a;
    for (size_t i = 0; i < l.at.size(); i++)
      if (const int16_t to = becomes[static_cast<size_t>(a.of[i])]; to >= 0) l.at[i] = static_cast<uint8_t>(to);
  }
}

/// In half pixels.
struct Corner {
  int32_t x, y;
  bool operator==(const Corner&) const = default;
  auto operator<=>(const Corner&) const = default;
};

/// Douglas-Peucker on run[from..to], both ends kept.
void simplify(const std::vector<Corner>& run, size_t from, size_t to, double tolerance, std::vector<uint8_t>& keep) {
  std::vector<std::pair<size_t, size_t>> todo{{from, to}};
  while (!todo.empty()) {
    const auto [a, b] = todo.back();
    todo.pop_back();
    if (b <= a + 1) continue;
    const double dx = run[b].x - run[a].x, dy = run[b].y - run[a].y, len = std::hypot(dx, dy);
    double most = -1;
    size_t at = a;
    for (size_t i = a + 1; i < b; i++) {
      const double ex = run[i].x - run[a].x, ey = run[i].y - run[a].y;
      const double d = len > 0 ? std::abs(ex * dy - ey * dx) / len : std::hypot(ex, ey);
      if (d > most) most = d, at = i;
    }
    if (most <= tolerance) continue;
    keep[at] = 1;
    todo.push_back({a, at});
    todo.push_back({at, b});
  }
}

/// The simplified line between two meeting points (or around a closed line, which starts and
/// ends at the same point). The same points come out whichever way round it is given, so two
/// areas that share a line still fit together. `fixed`: the ends must stay where they are.
std::vector<Corner> simplified(std::vector<Corner> run, double tolerance, bool fixed) {
  const bool closed = run.front() == run.back();
  if (run.size() > 3) {
    // Through the middles of the pixels' sides, which step half as far as their corners do.
    std::vector<Corner> middles;
    if (fixed) middles.push_back(run.front());
    for (size_t i = 0; i + 1 < run.size(); i++) middles.push_back({(run[i].x + run[i + 1].x) / 2, (run[i].y + run[i + 1].y) / 2});
    middles.push_back(fixed ? run.back() : middles.front());
    run = std::move(middles);
  }
  const size_t n = run.size();
  const bool backwards = closed ? run[n - 2] < run[1] : run.back() < run.front();
  if (backwards) std::reverse(run.begin(), run.end());
  std::vector<uint8_t> keep(n, 0);
  keep.front() = keep.back() = 1;
  if (closed) {
    size_t far = 0;
    int64_t most = -1;
    for (size_t i = 1; i + 1 < n; i++) {
      const int64_t dx = run[i].x - run[0].x, dy = run[i].y - run[0].y;
      if (dx * dx + dy * dy > most) most = dx * dx + dy * dy, far = i;
    }
    keep[far] = 1;
    simplify(run, 0, far, tolerance, keep);
    simplify(run, far, n - 1, tolerance, keep);
  } else {
    simplify(run, 0, n - 1, tolerance, keep);
  }
  std::vector<Corner> out;
  for (size_t i = 0; i < n; i++)
    if (keep[i]) out.push_back(run[i]);
  if (backwards) std::reverse(out.begin(), out.end());
  return out;
}

double signedArea(const std::vector<Point2>& r) {
  double s = 0;
  for (size_t i = 0, j = r.size() - 1; i < r.size(); j = i++) s += r[j].x * r[i].y - r[i].x * r[j].y;
  return s / 2;
}

struct Tracer {
  const Labels& l;
  const Areas& a;
  int32_t area(int x, int y) const { return x < 0 || y < 0 || x >= l.w || y >= l.h ? -1 : a.of[static_cast<size_t>(y) * static_cast<size_t>(l.w) + static_cast<size_t>(x)]; }
  /// Where more than two areas' borders meet, and the picture's corners.
  bool meeting(Corner c) const {
    c = {c.x / 2, c.y / 2};
    const bool sideX = c.x == 0 || c.x == l.w, sideY = c.y == 0 || c.y == l.h;
    if (sideX && sideY) return true;
    const int32_t q[4] = {area(c.x - 1, c.y - 1), area(c.x, c.y - 1), area(c.x, c.y), area(c.x - 1, c.y)};
    return (q[0] != q[1]) + (q[1] != q[2]) + (q[2] != q[3]) + (q[3] != q[0]) > 2;
  }

  Picture run(double tolerance) const {
    static constexpr int kDx[4] = {1, 0, -1, 0}, kDy[4] = {0, 1, 0, -1};
    // Directions: 0 along a pixel's top, 1 down its right, 2 back along its bottom, 3 up its left.
    std::vector<uint8_t> seen(l.at.size(), 0);
    std::vector<std::vector<std::vector<Point2>>> rings(a.size.size());
    auto border = [&](int x, int y, int d, int32_t id) {  // is there a border on side d of this pixel?
      static constexpr int nx[4] = {0, 1, 0, -1}, ny[4] = {-1, 0, 1, 0};
      return area(x + nx[d], y + ny[d]) != id;
    };
    std::vector<Corner> walk;
    for (int py = 0; py < l.h; py++)
      for (int px = 0; px < l.w; px++) {
        const int32_t id = area(px, py);
        for (int side = 0; side < 4; side++) {
          if (!border(px, py, side, id) || (seen[static_cast<size_t>(py) * static_cast<size_t>(l.w) + static_cast<size_t>(px)] >> side & 1)) continue;
          // Walk around with the area on the right, always turning towards it first.
          walk.clear();
          int x = px, y = py, d = side;
          do {
            seen[static_cast<size_t>(y) * static_cast<size_t>(l.w) + static_cast<size_t>(x)] |= static_cast<uint8_t>(1 << d);
            walk.push_back({2 * (x + (d == 1 || d == 2)), 2 * (y + (d == 2 || d == 3))});
            const int right = (d + 1) % 4;
            if (border(x, y, right, id)) {
              d = right;
            } else {
              const int ax = x + kDx[d], ay = y + kDy[d];  // the next pixel along
              if (border(ax, ay, d, id)) x = ax, y = ay;
              else x = ax + kDx[(d + 3) % 4], y = ay + kDy[(d + 3) % 4], d = (d + 3) % 4;
            }
          } while (x != px || y != py || d != side);
          rings[static_cast<size_t>(id)].push_back(ring(walk, tolerance));
        }
      }
    Picture out;
    std::unordered_map<uint64_t, uint32_t> named;
    auto name = [&](Point2 p) {
      const uint64_t key = static_cast<uint64_t>(p.x) << 32 | static_cast<uint64_t>(p.y);
      const auto [it, isNew] = named.emplace(key, static_cast<uint32_t>(out.points.size() / 2));
      if (isNew) out.points.insert(out.points.end(), {static_cast<float>(p.x / (2 * l.w)), static_cast<float>(p.y / (2 * l.h))});
      return it->second;
    };
    for (size_t k = 0; k < rings.size(); k++) {
      auto& r = rings[k];
      std::erase_if(r, [](const auto& ring) { return ring.size() < 3 || signedArea(ring) == 0; });
      if (r.empty()) continue;
      // The outline is the ring with the largest area of those that go the outline's way.
      const auto outline = std::max_element(r.begin(), r.end(), [](const auto& p, const auto& q) { return signedArea(p) < signedArea(q); });
      if (signedArea(*outline) <= 0) continue;
      std::iter_swap(r.begin(), outline);
      uint32_t color = 0;
      if (const uint8_t label = l.at[a.first[k]]) {
        const Rgb& c = l.palette[label - 1];
        color = 0xFF000000u | static_cast<uint32_t>(std::lround(c[0])) << 16 | static_cast<uint32_t>(std::lround(c[1])) << 8 | static_cast<uint32_t>(std::lround(c[2]));
      }
      std::vector<Point2> all;
      for (const auto& ring : r) all.insert(all.end(), ring.begin(), ring.end());
      const std::vector<uint32_t> cut = earcut(r);
      for (size_t t = 0; t + 2 < cut.size(); t += 3) {
        const uint32_t i = name(all[cut[t]]), j = name(all[cut[t + 1]]), m = name(all[cut[t + 2]]);
        if (i == j || j == m || i == m) continue;
        out.triangles.insert(out.triangles.end(), {i, j, m});
        out.colors.push_back(color);
      }
    }
    return out;
  }

  std::vector<Point2> ring(std::vector<Corner>& walk, double tolerance) const {
    // Begin at a meeting point, or failing that at a point that does not depend on the area.
    size_t start = walk.size();
    for (size_t i = 0; i < walk.size() && start == walk.size(); i++)
      if (meeting(walk[i])) start = i;
    const bool fixed = start < walk.size();
    if (!fixed) start = static_cast<size_t>(std::min_element(walk.begin(), walk.end()) - walk.begin());
    std::rotate(walk.begin(), walk.begin() + static_cast<ptrdiff_t>(start), walk.end());
    walk.push_back(walk.front());
    std::vector<Point2> out;
    std::vector<Corner> run{walk[0]};
    for (size_t i = 1; i < walk.size(); i++) {
      run.push_back(walk[i]);
      if (i + 1 < walk.size() && !meeting(walk[i])) continue;
      const std::vector<Corner> line = simplified(std::move(run), tolerance * 2, fixed);
      for (size_t k = 0; k + 1 < line.size(); k++) out.push_back({double(line[k].x), double(line[k].y)});
      run = {walk[i]};
    }
    return out;
  }
};

/// How far the triangles are from covering the picture exactly once, as a share of it.
double miss(const Picture& p) {
  double sum = 0;
  for (size_t t = 0; t + 2 < p.triangles.size(); t += 3) {
    const float *a = &p.points[p.triangles[t] * 2], *b = &p.points[p.triangles[t + 1] * 2], *c = &p.points[p.triangles[t + 2] * 2];
    sum += std::abs((double(b[0]) - a[0]) * (double(c[1]) - a[1]) - (double(c[0]) - a[0]) * (double(b[1]) - a[1])) / 2;
  }
  return std::abs(sum - 1);
}

}  // namespace

std::optional<Image> decodePicture(std::string_view base64) {
  const std::vector<uint8_t> file = fromBase64(base64);
  static constexpr uint8_t kSignature[8] = {0x89, 'P', 'N', 'G', '\r', '\n', 0x1A, '\n'};
  if (file.size() < 33 || std::memcmp(file.data(), kSignature, 8) != 0) return std::nullopt;
  auto word = [&](size_t at) { return uint32_t(file[at]) << 24 | uint32_t(file[at + 1]) << 16 | uint32_t(file[at + 2]) << 8 | file[at + 3]; };
  std::vector<uint8_t> packed;
  uint32_t width = 0, height = 0;
  for (size_t at = 8; at + 12 <= file.size();) {
    const size_t length = word(at);
    if (length > file.size() - at - 12) return std::nullopt;
    const uint8_t *type = &file[at + 4], *body = &file[at + 8];
    if (std::memcmp(type, "IHDR", 4) == 0) {
      if (length != 13) return std::nullopt;
      width = word(at + 8), height = word(at + 12);
      if (body[8] != 8 || body[9] != 6 || body[10] || body[11] || body[12]) return std::nullopt;
    } else if (std::memcmp(type, "IDAT", 4) == 0) {
      packed.insert(packed.end(), body, body + length);
    } else if (std::memcmp(type, "IEND", 4) == 0) {
      break;
    }
    at += length + 12;
  }
  if (!width || !height || width > kMaxSide || height > kMaxSide) return std::nullopt;
  const size_t stride = size_t(width) * 4;
  // Nothing packs better than about 1000 to 1: a small file cannot claim a huge picture.
  if ((stride + 1) * height / 1100 > packed.size()) return std::nullopt;
  std::vector<uint8_t> raw((stride + 1) * height);
  mz_ulong got = raw.size();
  if (mz_uncompress(raw.data(), &got, packed.data(), packed.size()) != MZ_OK || got != raw.size()) return std::nullopt;
  Image out{static_cast<int>(width), static_cast<int>(height), {}};
  out.rgba.resize(stride * height);
  for (size_t y = 0; y < height; y++) {
    const uint8_t filter = raw[y * (stride + 1)], *in = &raw[y * (stride + 1) + 1];
    uint8_t* row = &out.rgba[y * stride];
    const uint8_t* above = y ? row - stride : nullptr;
    if (filter > 4) return std::nullopt;
    for (size_t x = 0; x < stride; x++) {
      const int a = x >= 4 ? row[x - 4] : 0, b = above ? above[x] : 0, c = x >= 4 && above ? above[x - 4] : 0;
      int guess = 0;
      if (filter == 1) guess = a;
      else if (filter == 2) guess = b;
      else if (filter == 3) guess = (a + b) / 2;
      else if (filter == 4) {
        const int p = a + b - c, pa = std::abs(p - a), pb = std::abs(p - b), pc = std::abs(p - c);
        guess = pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
      }
      row[x] = static_cast<uint8_t>(in[x] + guess);
    }
  }
  return out;
}

Picture tracePicture(const Image& image, TraceDetail detail) {
  if (image.width <= 0 || image.height <= 0 || image.rgba.size() != static_cast<size_t>(image.width) * static_cast<size_t>(image.height) * 4) return {};
  Labels labels = label(shrink(image, detail.side), detail.side);
  double tolerance = 0.8;
  size_t least = kMinArea;
  for (;;) {
    const Areas areas = dropSpots(labels, least);
    const Tracer tracer{labels, areas};
    Picture p = tracer.run(tolerance);
    // Lines moved too far can cross: follow the pixels more closely where that covers better.
    for (double t = tolerance / 2, best = miss(p); best > 1e-3 && t > tolerance / 10; t /= 2) {
      Picture closer = tracer.run(t);
      if (const double m = miss(closer); m < best) best = m, p = std::move(closer);
    }
    p.lost = static_cast<float>(std::max(tolerance, std::sqrt(static_cast<double>(least))) / std::min(labels.w, labels.h));
    const size_t count = p.colors.size();
    // Once even the whole picture is a spot there is nothing left to drop.
    if (count <= detail.triangles || areas.size.size() <= 1 || least > labels.at.size() * 16) return p;
    const bool far = count > 2 * detail.triangles;
    tolerance *= far ? 1.5 : 1.2;
    least = least * (far ? 4 : 2);
  }
}

}  // namespace bm::ldraw
