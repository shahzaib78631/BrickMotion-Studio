#pragma once
// Exporters & build diagnostics for car8: BrickLink Wanted List XML, Bill of Materials, and visual metrics.
#include <cstddef>
#include <string>
#include <vector>
#include "bm/gen/car8/builder.h"

namespace bm::gen::car8 {

struct BomEntry {
  std::string part;  ///< bare LDraw / BrickLink base id (without ".dat")
  int ldrawColour = 16;
  int brickLinkColour = 0;
  size_t count = 0;
};

/// Maps an LDraw colour code to its BrickLink colour ID (common automotive + transparent + neutral palette).
int ldrawToBrickLinkColour(int ldrawColour);

/// Strips LDraw mold suffixes (`3069b` -> `3069b`, `18978a` -> `18978`, `.dat` removed) for BrickLink XML.
std::string ldrawToBrickLinkPart(std::string_view ldrawPart);

/// Returns sorted Bill of Materials (grouped by part + colour).
std::vector<BomEntry> billOfMaterials(const Builder& b);

/// Formats a standard BrickLink Wanted List XML document (`<INVENTORY>...</INVENTORY>`).
std::string writeBrickLinkXml(const Builder& b);

/// Visual quality metrics computed directly on the placed model.
struct VisualMetrics {
  size_t pieces = 0;
  size_t uniqueLots = 0;
  int exposedTopStuds = 0;
  double widthLdu = 0;
  double lengthLdu = 0;
  double heightLdu = 0;
};

/// Computes top exposed stud count and bounding box dimensions of `b`.
VisualMetrics measureVisuals(const Builder& b, Env& env);

}  // namespace bm::gen::car8
