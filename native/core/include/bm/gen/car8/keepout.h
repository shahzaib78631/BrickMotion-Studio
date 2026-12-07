#pragma once
// Physical keep-out volume generators for car8 vehicles: wheel-well swept tyre cylinders and cockpit envelope.
#include <vector>
#include "bm/connect/graph.h"
#include "bm/gen/car8/gates.h"
#include "bm/ldraw/part_cache.h"
#include "bm/model.h"

namespace bm::gen::car8 {

/// Builds one swept-tyre cylindrical keep-out per tyre piece in `model`.
/// The cylinder is centred on the tyre's mesh along the vehicle's lateral (X) axis with
/// radius = outer tyre radius + `clearance` and axial half-length = half tyre width + `clearance * 0.5`.
/// Exempts the tyre itself and its wheel hub/rim/cap/pin assembly (connected neighbours that are wheel parts).
std::vector<KeepOut> wheelKeepOuts(const Model& model, const connect::Graph& graph, ldraw::PartCache& cache,
                                   double clearance = 1.5);

/// Convenience overload when the caller has not built the joint graph yet.
std::vector<KeepOut> wheelKeepOuts(const Model& model, Env& env, double clearance = 1.5);

/// Builds a minifig cockpit interior envelope box above `seatOrigin` (-Y is up).
/// Default dimensions reserve seated minifig torso + helmet space inside an 8-wide cabin.
KeepOut cockpitKeepOut(Vec3 seatOrigin, const std::vector<uint32_t>& exempt = {},
                       double halfWidth = 28.0, double height = 44.0, double halfDepth = 16.0);

}  // namespace bm::gen::car8
