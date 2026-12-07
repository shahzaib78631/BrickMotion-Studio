#pragma once
// BrickMotion Forge v3 — Layer 5: Quantitative LEGO-vs-SDF Surface Fidelity Evaluator
// & Image-#5-Style 8-Panel Calibrated Ruler-Grid + Error Heatmap Diagnostic Renderer (C++20).
#include <filesystem>
#include <map>
#include <nlohmann/json.hpp>
#include <string>
#include <vector>
#include "bm/gen/car8/builder.h"
#include "bm/gen/forge/car_sdf.h"

namespace bm::gen::forge {

struct ZoneFidelity {
  std::string zone;
  int sampleCount = 0;
  double meanErrLdu = 0.0;
  double p95ErrLdu = 0.0;
  double missingPct = 0.0;
  Vec3 worstPoint{};
  double worstErrLdu = 0.0;
};

struct DiagnosticPiece {
  std::string part;
  int colour = 16;
  std::string group = "body";
  Xform world{};
};

struct LegoSdfReport {
  int pieces = 0;
  int uniqueMolds = 0;
  int distinctFamilies = 0;
  double snotPct = 0.0;
  double angledPct = 0.0;
  double exposedStudPct = 0.0;
  double partEntropy = 0.0;       ///< Shannon entropy over part mold distribution (nats)
  double curvedRatio = 0.0;       ///< fraction of slopes, curves, wedges, tiles, arches, glass, grilles
  double slabVolumePct = 0.0;     ///< % of total piece volume from plain 2x4/2x6/2x8/4x6/4x8 flat slabs
  int maxCollinearRun = 0;        ///< longest straight axis-aligned run of identical parts

  // Forward geometric fidelity (visible LEGO exterior -> Target Car SDF)
  double meanSdfErrLdu = 0.0;
  double p95SdfErrLdu = 0.0;
  double meanProtrusionLdu = 0.0;
  double meanNormalAlign = 0.0;

  // Reverse coverage fidelity (Target Car SDF surface -> Nearest LEGO brick)
  double reverseMeanErrLdu = 0.0;
  double missingSurfacePct = 0.0;  ///< % of target Car SDF exterior > 10 LDU away from any LEGO brick!
  int seamGapCount = 0;            ///< number of distinct uncovered exterior seam/air-gap clusters

  // Orthographic Silhouette IoU against continuous CarSdf
  double iouFront = 0.0;
  double iouSide = 0.0;
  double iouTop = 0.0;
  double iouMean = 0.0;

  // Worst zone & auto-zoom target
  std::string worstZone;
  Vec3 worstFocusPoint{};
  std::vector<ZoneFidelity> perZone;

  bool fidelityPass = false;
  std::vector<std::string> notes;
  int elapsedMs = 0;

  nlohmann::json toJson() const;
};

struct DiagnosticSheetOptions {
  int panelW = 540;
  int panelH = 380;
  std::string title;
  bool showTargetContour = true;  ///< draws crisp cyan target CarSDF silhouette overlay on ortho views!
  double maxMeanErrGate = 5.0;    ///< quantitative mean SDF error pass threshold (LDU)
};

/// Evaluates an arbitrary list of placed LDraw pieces directly against `carSdf` using exact LDraw
/// triangle meshes, computing forward + reverse SDF surface errors, 3-view silhouette IoU, seam gaps,
/// part diversity/entropy/slab-volume metrics, and optionally rendering the 8-panel Error Heatmap PNG.
LegoSdfReport evaluateAndRenderPiecesDiagnostic(
    const std::vector<DiagnosticPiece>& pieces,
    ldraw::PartCache& cache,
    const CarSdf& carSdf,
    const std::filesystem::path& outPng = {},
    const DiagnosticSheetOptions& opts = {},
    double exposedStudPctOverride = -1.0);

/// Evaluates the live `builder` LEGO assembly directly against `carSdf` using exact LDraw triangle
/// meshes (`env.cache` / `env.shapes`), computes forward + reverse SDF surface errors, 3-view
/// orthographic silhouette IoU, per-zone breakdown, and optionally renders the 8-panel Image-#5
/// Diagnostic & Error Heatmap Sheet to `outPng` (if non-empty).
LegoSdfReport evaluateAndRenderLegoDiagnostic(
    const car8::Builder& builder,
    car8::Env& env,
    const CarSdf& carSdf,
    const std::filesystem::path& outPng = {},
    const DiagnosticSheetOptions& opts = {});

}  // namespace bm::gen::forge
