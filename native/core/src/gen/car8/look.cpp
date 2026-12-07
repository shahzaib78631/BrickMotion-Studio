#include "bm/gen/car8/look.h"
#include <algorithm>
#include <cmath>
#include <limits>

namespace bm::gen::car8 {
namespace {

/// Fills grid cells (u, v) whose centres the triangle covers with its depth, keeping the
/// smallest `sign * depth` per cell.
void raster(const double (&u)[3], const double (&v)[3], const double (&d)[3], int nu, int nv, double sign, int colour, std::vector<float>& depth, std::vector<int>& colours) {
  const double area = (u[1] - u[0]) * (v[2] - v[0]) - (u[2] - u[0]) * (v[1] - v[0]);
  if (std::abs(area) < 1e-12) return;
  const int u0 = std::max(0, static_cast<int>(std::floor(std::min({u[0], u[1], u[2]}) - 0.5)));
  const int u1 = std::min(nu - 1, static_cast<int>(std::ceil(std::max({u[0], u[1], u[2]}))));
  const int v0 = std::max(0, static_cast<int>(std::floor(std::min({v[0], v[1], v[2]}) - 0.5)));
  const int v1 = std::min(nv - 1, static_cast<int>(std::ceil(std::max({v[0], v[1], v[2]}))));
  for (int j = v0; j <= v1; j++)
    for (int i = u0; i <= u1; i++) {
      const double pu = i + 0.5, pv = j + 0.5;
      const double w0 = ((u[1] - pu) * (v[2] - pv) - (u[2] - pu) * (v[1] - pv)) / area;
      const double w1 = ((u[2] - pu) * (v[0] - pv) - (u[0] - pu) * (v[2] - pv)) / area;
      const double w2 = 1 - w0 - w1;
      if (w0 < -1e-9 || w1 < -1e-9 || w2 < -1e-9) continue;
      const float z = static_cast<float>(w0 * d[0] + w1 * d[1] + w2 * d[2]);
      float& have = depth[static_cast<size_t>(j) * static_cast<size_t>(nu) + static_cast<size_t>(i)];
      if (std::isnan(have) || sign * z < sign * have) {
        have = z;
        colours[static_cast<size_t>(j) * static_cast<size_t>(nu) + static_cast<size_t>(i)] = colour;
      }
    }
}

}  // namespace

SurfaceMaps surfaceMaps(const Model& model, ldraw::PartCache& cache) {
  SurfaceMaps m;
  const float none = std::numeric_limits<float>::quiet_NaN();
  m.top.assign(static_cast<size_t>(m.nx) * m.nz, none);
  m.right.assign(static_cast<size_t>(m.ny) * m.nz, none);
  m.left.assign(static_cast<size_t>(m.ny) * m.nz, none);
  m.topColour.assign(m.top.size(), -1);
  m.rightColour.assign(m.right.size(), -1);
  m.leftColour.assign(m.left.size(), -1);
  for (const Piece& p : model.pieces()) {
    const auto mesh = model.mesh(p.part, cache);
    const auto& pos = mesh->positions;
    for (size_t t = 0; t + 2 < mesh->triangles.size(); t += 3) {
      Vec3 w[3];
      for (int k = 0; k < 3; k++) {
        const size_t i = 3 * static_cast<size_t>(mesh->triangles[t + static_cast<size_t>(k)]);
        w[k] = p.world.apply({pos[i], pos[i + 1], pos[i + 2]});
      }
      const int c = t / 3 < mesh->triColor.size() && mesh->triColor[t / 3] != 16 ? mesh->triColor[t / 3] : p.color;
      double gx[3], gy[3], gz[3], x[3], y[3];
      for (int k = 0; k < 3; k++) {
        gx[k] = (w[k].x - m.lo.x) / m.cell;
        gy[k] = (w[k].y - m.lo.y) / m.cell;
        gz[k] = (w[k].z - m.lo.z) / m.cell;
        x[k] = w[k].x;
        y[k] = w[k].y;
      }
      raster(gx, gz, y, m.nx, m.nz, 1, c, m.top, m.topColour);      // smallest y: highest
      raster(gy, gz, x, m.ny, m.nz, -1, c, m.right, m.rightColour);  // largest x
      raster(gy, gz, x, m.ny, m.nz, 1, c, m.left, m.leftColour);     // smallest x
    }
  }
  return m;
}

}  // namespace bm::gen::car8
