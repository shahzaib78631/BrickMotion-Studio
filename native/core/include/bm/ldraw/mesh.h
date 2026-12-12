#pragma once
// A part flattened out of its subfiles into one triangle mesh.
#include <cstdint>
#include <string>
#include <string_view>
#include <utility>
#include <vector>
#include "bm/ldraw/library.h"
#include "bm/ldraw/picture.h"
#include "bm/math.h"

namespace bm::ldraw {

/// A triangle of a mesh that a picture lies on.
struct Pictured {
  uint32_t corner[3];  ///< its vertices
  uint32_t picture;    ///< in Mesh::pictures
  float uv[6];         ///< per corner, where on the picture: x right, y down, 0..1 inside it
};

struct Mesh {
  std::vector<float> positions;     ///< xyz per vertex, part space, LDU; welded at 1e-4
  std::vector<uint32_t> triangles;  ///< 3 indices each, counter-clockwise seen from outside
  std::vector<int32_t> triColor;    ///< per triangle; 16 = the piece's own colour
  std::vector<float> edges;         ///< xyz pairs: the part's outline lines
  /// With FlattenOptions::lowResPrimitives: how far, in LDU, the 8-sided curves put in may be
  /// from the 16-sided ones they replace (kLowResError times the largest radius replaced).
  /// 0 when nothing was replaced. At least the size of what is missing from its pictures.
  float lowError = 0;
  /// The last `underside` triangles are the part's underside: the tubes, pins and rings under
  /// it (stud primitives placed upside down) that lie within the box of the rest of its
  /// geometry, so seen only through its open bottom, from below `bottom` (+y is down; the
  /// lowest point of that geometry). 0 when there are none.
  uint32_t underside = 0;
  float bottom = 0;
  Box bounds;                       ///< of triangles and edges; empty when there is no geometry
  Box body;                         ///< bounds without the studs on top; what grid placement measures
  std::vector<std::string> missing; ///< subfiles that were not found, or closed a reference loop
  /// Every file the part is made of with its Library::stamp (0 = missing), sorted by name.
  std::vector<std::pair<std::string, uint64_t>> deps;
  /// BrickLink Studio's printed pictures, and the triangles they lie on (later ones on top).
  /// Only for drawing: `triangles` and `triColor` are as if there were none. Empty with noStuds.
  std::vector<Picture> pictures;
  std::vector<Pictured> pictured;
  uint64_t sourceHash = 0;          ///< over `deps`: changes when any of those files changes
};

/// How far an 8-sided polygon's sides can be from a 16-sided one's, per unit of radius: an
/// 8-gon's side lies 1 - cos(pi / 8) of the radius inside the circle at its middle, where the
/// 16-gon has a corner on it.
inline constexpr double kLowResError = 0.0761;

struct FlattenOptions {
  bool hiResPrimitives = false;  ///< use p/48 curved primitives where they exist
  bool logoStuds = false;        ///< studs with the logo (stud-logo4.dat)
  /// Use the library's low-resolution files (p/8: 8-sided curves and studs) wherever one of
  /// the same name exists. For pieces drawn small. Wins over hiResPrimitives.
  bool lowResPrimitives = false;
  /// Leave out every stud primitive (p/stud*.dat: the studs on top and the tubes and rings
  /// under): what is left lies inside the whole part, so it can cast the part's shadow
  /// without shadowing the part's own faces. Only for casting shadows.
  bool noStuds = false;
};

/// Hash of a dependency list, as stored in Mesh::sourceHash.
uint64_t hashDeps(const std::vector<std::pair<std::string, uint64_t>>& deps);

/// Flattens `partName` (".dat" may be left off). Never throws on bad data: what is missing
/// is listed in Mesh::missing and the rest is returned.
///
/// Winding follows the LDraw BFC rules, so certified geometry faces outward whatever
/// mirroring its references apply; geometry that is not certified (or is in a NOCLIP
/// section) is emitted in both windings.
Mesh flatten(std::string_view partName, const Library& library, const FlattenOptions& options = {});

}  // namespace bm::ldraw
