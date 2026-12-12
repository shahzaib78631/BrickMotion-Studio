// Polygon triangulation by ear clipping: a C++ port of mapbox/earcut 3.0.2.
//
// ISC License. Copyright (c) 2024, Mapbox.
// Permission to use, copy, modify, and/or distribute this software for any purpose with or
// without fee is hereby granted, provided that the above copyright notice and this permission
// notice appear in all copies. THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL
// WARRANTIES WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
// AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT, INDIRECT, OR
// CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS,
// WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF OR IN
// CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.
#include "earcut.h"

#include <algorithm>
#include <cmath>
#include <deque>
#include <limits>

namespace bm::ldraw {
namespace {

struct Node {
  uint32_t i;
  double x, y;
  Node* prev = nullptr;
  Node* next = nullptr;
  int32_t z = 0;
  Node* prevZ = nullptr;
  Node* nextZ = nullptr;
  bool steiner = false;
};

double area(const Node* p, const Node* q, const Node* r) { return (q->y - p->y) * (r->x - q->x) - (q->x - p->x) * (r->y - q->y); }
bool same(const Node* a, const Node* b) { return a->x == b->x && a->y == b->y; }
int sign(double v) { return v > 0 ? 1 : v < 0 ? -1 : 0; }

bool inTriangle(double ax, double ay, double bx, double by, double cx, double cy, double px, double py) {
  return (cx - px) * (ay - py) >= (ax - px) * (cy - py) && (ax - px) * (by - py) >= (bx - px) * (ay - py) && (bx - px) * (cy - py) >= (cx - px) * (by - py);
}
bool inTriangleNotFirst(double ax, double ay, double bx, double by, double cx, double cy, double px, double py) {
  return !(ax == px && ay == py) && inTriangle(ax, ay, bx, by, cx, cy, px, py);
}
bool onSegment(const Node* p, const Node* q, const Node* r) {
  return q->x <= std::max(p->x, r->x) && q->x >= std::min(p->x, r->x) && q->y <= std::max(p->y, r->y) && q->y >= std::min(p->y, r->y);
}
bool intersects(const Node* p1, const Node* q1, const Node* p2, const Node* q2) {
  const int o1 = sign(area(p1, q1, p2)), o2 = sign(area(p1, q1, q2)), o3 = sign(area(p2, q2, p1)), o4 = sign(area(p2, q2, q1));
  if (o1 != o2 && o3 != o4) return true;
  return (o1 == 0 && onSegment(p1, p2, q1)) || (o2 == 0 && onSegment(p1, q2, q1)) || (o3 == 0 && onSegment(p2, p1, q2)) || (o4 == 0 && onSegment(p2, q1, q2));
}
bool locallyInside(const Node* a, const Node* b) {
  return area(a->prev, a, a->next) < 0 ? area(a, b, a->next) >= 0 && area(a, a->prev, b) >= 0 : area(a, b, a->prev) < 0 || area(a, a->next, b) < 0;
}

struct Earcut {
  std::deque<Node> pool;
  std::vector<uint32_t> out;
  double minX = 0, minY = 0, invSize = 0;

  Node* insert(uint32_t i, Point2 p, Node* last) {
    Node* n = &pool.emplace_back(Node{i, p.x, p.y});
    if (!last) {
      n->prev = n->next = n;
    } else {
      n->next = last->next;
      n->prev = last;
      last->next->prev = n;
      last->next = n;
    }
    return n;
  }
  static void remove(Node* p) {
    p->next->prev = p->prev;
    p->prev->next = p->next;
    if (p->prevZ) p->prevZ->nextZ = p->nextZ;
    if (p->nextZ) p->nextZ->prevZ = p->prevZ;
  }

  Node* list(const std::vector<Point2>& ring, uint32_t first, bool clockwise) {
    double sum = 0;
    for (size_t i = 0, j = ring.size() - 1; i < ring.size(); j = i++) sum += (ring[j].x - ring[i].x) * (ring[i].y + ring[j].y);
    Node* last = nullptr;
    const auto n = static_cast<uint32_t>(ring.size());
    if (clockwise == (sum > 0))
      for (uint32_t i = 0; i < n; i++) last = insert(first + i, ring[i], last);
    else
      for (uint32_t i = n; i-- > 0;) last = insert(first + i, ring[i], last);
    if (last && last != last->next && same(last, last->next)) {
      Node* next = last->next;
      remove(last);
      last = next;
    }
    return last;
  }

  static Node* filter(Node* start, Node* end = nullptr) {
    if (!start) return start;
    if (!end) end = start;
    Node* p = start;
    bool again;
    do {
      again = false;
      if (!p->steiner && (same(p, p->next) || area(p->prev, p, p->next) == 0)) {
        remove(p);
        p = end = p->prev;
        if (p == p->next) break;
        again = true;
      } else {
        p = p->next;
      }
    } while (again || p != end);
    return end;
  }

  int32_t order(double px, double py) const {
    auto spread = [](double v) {
      auto n = static_cast<uint32_t>(std::clamp(v, 0.0, 32767.0));
      n = (n | (n << 8)) & 0x00FF00FF;
      n = (n | (n << 4)) & 0x0F0F0F0F;
      n = (n | (n << 2)) & 0x33333333;
      return (n | (n << 1)) & 0x55555555;
    };
    return static_cast<int32_t>(spread((px - minX) * invSize) | (spread((py - minY) * invSize) << 1));
  }

  void index(Node* start) const {
    std::vector<Node*> all;
    Node* p = start;
    do {
      if (p->z == 0) p->z = order(p->x, p->y);
      all.push_back(p);
      p = p->next;
    } while (p != start);
    std::stable_sort(all.begin(), all.end(), [](const Node* a, const Node* b) { return a->z < b->z; });
    for (size_t i = 0; i < all.size(); i++) {
      all[i]->prevZ = i ? all[i - 1] : nullptr;
      all[i]->nextZ = i + 1 < all.size() ? all[i + 1] : nullptr;
    }
  }

  bool isEar(const Node* ear) const {
    const Node *a = ear->prev, *b = ear, *c = ear->next;
    if (area(a, b, c) >= 0) return false;
    const double x0 = std::min({a->x, b->x, c->x}), y0 = std::min({a->y, b->y, c->y}), x1 = std::max({a->x, b->x, c->x}), y1 = std::max({a->y, b->y, c->y});
    auto blocks = [&](const Node* p) {
      return p != a && p != c && p->x >= x0 && p->x <= x1 && p->y >= y0 && p->y <= y1 && inTriangleNotFirst(a->x, a->y, b->x, b->y, c->x, c->y, p->x, p->y) &&
             area(p->prev, p, p->next) >= 0;
    };
    if (invSize == 0) {
      for (const Node* p = c->next; p != a; p = p->next)
        if (blocks(p)) return false;
      return true;
    }
    const int32_t lo = order(x0, y0), hi = order(x1, y1);
    for (const Node* p = ear->prevZ; p && p->z >= lo; p = p->prevZ)
      if (blocks(p)) return false;
    for (const Node* p = ear->nextZ; p && p->z <= hi; p = p->nextZ)
      if (blocks(p)) return false;
    return true;
  }

  struct Job {
    Node* ear;
    int pass;
  };
  std::vector<Job> jobs;  // polygons still to be cut; a list, because recursion can outgrow a thread's stack

  void clip(Node* first) {
    jobs.push_back({first, 0});
    while (!jobs.empty()) {
      const Job job = jobs.back();
      jobs.pop_back();
      clip(job.ear, job.pass);
    }
  }

  void clip(Node* ear, int pass) {
    if (!ear) return;
    if (!pass && invSize != 0) index(ear);
    Node* stop = ear;
    while (ear->prev != ear->next) {
      Node *prev = ear->prev, *next = ear->next;
      if (isEar(ear)) {
        out.insert(out.end(), {prev->i, ear->i, next->i});
        remove(ear);
        ear = stop = next->next;
        continue;
      }
      ear = next;
      if (ear == stop) {
        if (!pass) jobs.push_back({filter(ear), 1});
        else if (pass == 1) jobs.push_back({cure(filter(ear)), 2});
        else split(ear);
        break;
      }
    }
  }

  /// Cuts off the small triangles at places where the outline crosses itself.
  Node* cure(Node* start) {
    Node* p = start;
    do {
      Node *a = p->prev, *b = p->next->next;
      if (!same(a, b) && intersects(a, p, p->next, b) && locallyInside(a, b) && locallyInside(b, a)) {
        out.insert(out.end(), {a->i, p->i, b->i});
        remove(p);
        remove(p->next);
        p = start = b;
      }
      p = p->next;
    } while (p != start);
    return filter(p);
  }

  static bool valid(const Node* a, const Node* b) {
    if (a->next->i == b->i || a->prev->i == b->i) return false;
    const Node* p = a;
    do {
      if (p->i != a->i && p->next->i != a->i && p->i != b->i && p->next->i != b->i && intersects(p, p->next, a, b)) return false;
      p = p->next;
    } while (p != a);
    if (locallyInside(a, b) && locallyInside(b, a) && middleInside(a, b) && (area(a->prev, a, b->prev) != 0 || area(a, b->prev, b) != 0)) return true;
    return same(a, b) && area(a->prev, a, a->next) > 0 && area(b->prev, b, b->next) > 0;
  }
  static bool middleInside(const Node* a, const Node* b) {
    const Node* p = a;
    bool inside = false;
    const double px = (a->x + b->x) / 2, py = (a->y + b->y) / 2;
    do {
      if ((p->y > py) != (p->next->y > py) && px < (p->next->x - p->x) * (py - p->y) / (p->next->y - p->y) + p->x) inside = !inside;
      p = p->next;
    } while (p != a);
    return inside;
  }

  void split(Node* start) {
    Node* a = start;
    do {
      for (Node* b = a->next->next; b != a->prev; b = b->next) {
        if (a->i == b->i || !valid(a, b)) continue;
        Node* c = bridge(a, b);
        a = filter(a, a->next);
        c = filter(c, c->next);
        jobs.push_back({c, 0});
        jobs.push_back({a, 0});
        return;
      }
      a = a->next;
    } while (a != start);
  }

  Node* bridge(Node* a, Node* b) {
    Node* a2 = &pool.emplace_back(Node{a->i, a->x, a->y});
    Node* b2 = &pool.emplace_back(Node{b->i, b->x, b->y});
    Node *an = a->next, *bp = b->prev;
    a->next = b, b->prev = a;
    a2->next = an, an->prev = a2;
    b2->next = a2, a2->prev = b2;
    bp->next = b2, b2->prev = bp;
    return b2;
  }

  static Node* holeBridge(const Node* hole, Node* outer) {
    Node* p = outer;
    const double hx = hole->x, hy = hole->y;
    double qx = -std::numeric_limits<double>::infinity();
    Node* m = nullptr;
    if (same(hole, p)) return p;
    do {
      if (same(hole, p->next)) return p->next;
      if (hy <= p->y && hy >= p->next->y && p->next->y != p->y) {
        const double x = p->x + (hy - p->y) * (p->next->x - p->x) / (p->next->y - p->y);
        if (x <= hx && x > qx) {
          qx = x;
          m = p->x < p->next->x ? p : p->next;
          if (x == hx) return m;
        }
      }
      p = p->next;
    } while (p != outer);
    if (!m) return nullptr;
    const Node* stop = m;
    const double mx = m->x, my = m->y;
    double best = std::numeric_limits<double>::infinity();
    p = m;
    do {
      if (hx >= p->x && p->x >= mx && hx != p->x && inTriangle(hy < my ? hx : qx, hy, mx, my, hy < my ? qx : hx, hy, p->x, p->y)) {
        const double slope = std::abs(hy - p->y) / (hx - p->x);
        const bool sector = area(m->prev, m, p->prev) < 0 && area(p->next, m, m->next) < 0;
        if (locallyInside(p, hole) && (slope < best || (slope == best && (p->x > m->x || (p->x == m->x && sector))))) {
          m = p;
          best = slope;
        }
      }
      p = p->next;
    } while (p != stop);
    return m;
  }

  void run(const std::vector<std::vector<Point2>>& rings) {
    if (rings.empty() || rings[0].size() < 3) return;
    Node* outer = list(rings[0], 0, true);
    if (!outer || outer->next == outer->prev) return;
    size_t total = rings[0].size();
    std::vector<Node*> holes;
    for (size_t r = 1; r < rings.size(); r++) {
      if (rings[r].empty()) continue;
      Node* l = list(rings[r], static_cast<uint32_t>(total), false);
      total += rings[r].size();
      if (l == l->next) l->steiner = true;
      Node *p = l, *left = l;
      do {
        if (p->x < left->x || (p->x == left->x && p->y < left->y)) left = p;
        p = p->next;
      } while (p != l);
      holes.push_back(left);
    }
    auto slope = [](const Node* a) {
      const double dx = a->next->x - a->x;
      return dx == 0 ? std::numeric_limits<double>::infinity() : (a->next->y - a->y) / dx;
    };
    std::stable_sort(holes.begin(), holes.end(), [&](const Node* a, const Node* b) {
      if (a->x != b->x) return a->x < b->x;
      if (a->y != b->y) return a->y < b->y;
      return slope(a) < slope(b);
    });
    for (Node* hole : holes) {
      Node* b = holeBridge(hole, outer);
      if (!b) continue;
      Node* back = bridge(b, hole);
      filter(back, back->next);
      outer = filter(b, b->next);
    }
    if (total > 80) {
      double maxX = -std::numeric_limits<double>::infinity(), maxY = maxX;
      minX = minY = std::numeric_limits<double>::infinity();
      for (const Point2& p : rings[0]) minX = std::min(minX, p.x), minY = std::min(minY, p.y), maxX = std::max(maxX, p.x), maxY = std::max(maxY, p.y);
      const double size = std::max(maxX - minX, maxY - minY);
      invSize = size != 0 ? 32767 / size : 0;
    }
    clip(outer);
  }
};

}  // namespace

std::vector<uint32_t> earcut(const std::vector<std::vector<Point2>>& rings) {
  Earcut e;
  e.run(rings);
  return std::move(e.out);
}

}  // namespace bm::ldraw
