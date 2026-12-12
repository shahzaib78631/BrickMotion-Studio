#pragma once
#include <cstdint>
#include <vector>

namespace bm::ldraw {

struct Point2 {
  double x = 0, y = 0;
  bool operator==(const Point2&) const = default;
};

/// Triangulates a polygon with holes (rings[0] is the outline, the rest are holes). Indices
/// count through the rings' points in order. Never fails: a bad polygon gives a best effort.
std::vector<uint32_t> earcut(const std::vector<std::vector<Point2>>& rings);

}  // namespace bm::ldraw
