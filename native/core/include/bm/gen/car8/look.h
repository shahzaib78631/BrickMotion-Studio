#pragma once
// What a car looks like from outside, as numbers: its surface seen straight down and straight in
// from each side, on a grid. Comparing these between a joined car and the cars it came from shows
// where the joined one lost surface (an open bay, a gap behind a wheel) without a render.
#include <vector>
#include "bm/ldraw/part_cache.h"
#include "bm/model.h"

namespace bm::gen::car8 {

/// Orthographic depth maps of a car in its own space (-Y up, -Z front), one cell per `cell` LDU.
/// A cell nothing covers holds NaN. Colours are LDraw codes of the surface seen (-1: none).
struct SurfaceMaps {
  double cell = 2;
  Vec3 lo{-110, -150, -230};  ///< the grid's low corner
  int nx = 110, ny = 100, nz = 240;
  std::vector<float> top;        ///< nx * nz, [z * nx + x]: the highest surface's y (smallest)
  std::vector<float> right;      ///< ny * nz, [z * ny + y]: the outermost surface's x seen from +X
  std::vector<float> left;       ///< the same seen from -X (smallest x)
  std::vector<int> topColour, rightColour, leftColour;
};

/// Rasterises every triangle of every piece (studs and all) into the three maps.
SurfaceMaps surfaceMaps(const Model& model, ldraw::PartCache& cache);

}  // namespace bm::gen::car8
