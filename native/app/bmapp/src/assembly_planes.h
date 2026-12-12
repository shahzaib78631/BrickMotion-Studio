#pragma once

#include <optional>
#include <vector>
#include <nlohmann/json.hpp>
#include "bm/doc/source.h"
#include "bm/plan/timeline.h"
#include "bmapp/session.h"
#include "bmapp/types.h"
#include "bmr/scene.h"

namespace bmapp {

std::optional<AssemblySpot> readAssemblySpot(const nlohmann::ordered_json& value);
nlohmann::ordered_json writeAssemblySpot(const AssemblySpot& spot);
AssemblySpot normalizeAssemblySpot(const AssemblySpot& spot);
bool sameAssemblySpot(const AssemblySpot& a, const AssemblySpot& b);

bool loosePiecesFollowOf(const Session::Impl& s);
bool showModelAtSpotOf(const Session::Impl& s);
std::optional<AssemblySpot> mainAssemblySpotOf(const Session::Impl& s);
std::optional<AssemblySpot> buildSpotOf(const bm::doc::Item& item);

/// Converts a spot between stored unmoved-model coordinates and displayed scene coordinates.
AssemblySpot sceneSpotOf(const std::optional<AssemblySpot>& mainSpot, bool loosePiecesFollow,
                         const bm::Box& mainBox, const AssemblySpot& stored);
AssemblySpot storedSpotOf(const std::optional<AssemblySpot>& mainSpot, bool loosePiecesFollow,
                          const bm::Box& mainBox, const AssemblySpot& shown);

/// Recomputes 2D floor overlap warnings across all rows with `hasDisplay`.
void fillAssemblyPlaneOverlaps(AssemblyPlanesState& state);

/// Reads all assembly planes (main model + submodel uses), boxes, displayed spots and overlaps.
AssemblyPlanesState assemblyPlanesOf(const Session::Impl& s);

/// Fills automatic submodel floor positions from the current planned timeline and updates overlaps.
void enrichAssemblyPlanesFromTimeline(AssemblyPlanesState& state, const bm::Model& model,
                                      const bm::plan::Plan& plan, const bm::plan::Timeline& timeline,
                                      const std::vector<bm::Box>& restBoxes);

/// Per-piece display poses when `showModelAtSpot` is enabled in Build view; empty when unused.
std::vector<bmr::PiecePose> assemblySpotRestPoses(const Session::Impl& s,
                                                  const std::vector<bm::Box>& restBoxes);

/// Computes the root model's assembled bounding box (LDU) from `restBoxes` or part cache.
bm::Box modelBoundsOf(const Session::Impl& s);

/// Returns a model copy whose pieces are rigidly transformed by `xf`.
bm::Model transformedModel(const bm::Model& model, const bm::Xform& xf);

}  // namespace bmapp
