#pragma once
// BrickMotion Forge v3 — Layer 1: Continuous Parametric 3D Car SDF & Stage-0 Diagnostic Renderer.
//
// Authors any vehicle as an exact analytic 3D Signed Distance Field f(p) + Semantic Zone Field z(p)
// in LDraw coordinates (-Y up, -Z front, +X right, 1 stud = 20 LDU, 1 plate = 8 LDU), verifies
// automotive proportions quantitatively, and raymarches an 8-panel calibrated orthographic ruler-grid
// + surface normal map + subassembly color-ID sheet (QUINTA Q5-115 style) in < 300 ms BEFORE placing
// a single LEGO brick.
#include <array>
#include <cstdint>
#include <filesystem>
#include <nlohmann/json.hpp>
#include <string>
#include <vector>
#include "bm/gen/forge/sdf_solver.h"
#include "bm/math.h"

namespace bm::gen::forge {

/// Semantic automotive subassembly / surface zone tags returned by `CarSdf::evalFull(p)`.
enum class CarZone : uint8_t {
  ChassisUnderbody = 0,
  FrontBumperSplitter = 1,
  HeadlightBucket = 2,
  FrontFenderArch = 3,
  HoodBonnet = 4,
  DoorFlank = 5,
  RockerSill = 6,
  WindscreenGlass = 7,
  APillarMirror = 8,
  RoofCanopy = 9,
  CPillarSail = 10,
  SideGlass = 11,
  RearQuarterArch = 12,
  RearDeckWing = 13,
  RearFasciaTaillight = 14,
  DiffuserExhaust = 15,
  WheelTyre = 16,  ///< Reference wheel visual only (excluded from body skin)
};

const char* carZoneName(CarZone z);
std::array<uint8_t, 3> carZoneColor(CarZone z);

/// Control station along vehicle length Z (in LDU, -Z front -> +Z rear).
struct ProfileStation {
  double z = 0.0;
  double halfW = 160.0;    ///< outer body half-width at beltline (LDU)
  double yBottom = 0.0;    ///< lower body bottom Y (LDU; larger = closer to ground +32)
  double yBelt = -100.0;   ///< outer fender/door beltline top Y (LDU; more negative = higher)
  double yCenter = -96.0;  ///< center hood/deck top Y at X=0 (allows fender valley or power dome)
  double rockerTuck = 12.0;///< inward taper at bottom rocker edge (LDU)
  double shoulderRound = 14.0; ///< upper shoulder fillet radius (LDU)
};

/// Control station along the upper greenhouse / canopy Z span.
struct CanopyStation {
  double z = 0.0;
  double halfWBase = 134.0; ///< greenhouse half-width where it meets beltline
  double halfWTop = 112.0;  ///< roof-rail half-width (tumblehome taper!)
  double yRoof = -196.0;    ///< roof centerline peak Y (LDU; more negative = taller)
  double crownDrop = 10.0;  ///< lateral cross-roof curvature drop from X=0 to roof rail
};

/// Complete parametric specification for a continuous 3D automotive SDF.
struct CarSdfParams {
  std::string name = "touring_gt_16w";
  std::string archetype = "touring_gt";  ///< "touring_gt" | "mid_supercar" | "custom"

  // Running gear & stance
  double zFront = -380.0;
  double zRear = 380.0;
  double zFrontAxle = -230.0;
  double zRearAxle = 230.0;
  double axleY = -22.0;
  double tyreRadius = 54.0;
  double tyreWidth = 55.0;
  double halfTrackCenterX = 130.0;
  double archClearance = 8.0;     ///< radial clearance from tyre to inner arch lip (LDU)
  double archFlareBulge = 7.0;    ///< outward muscular wheel-arch flare swell (LDU)
  double archFlareWidth = 22.0;   ///< toroidal flare band width (LDU)

  // Sculpted longitudinal profiles
  std::vector<ProfileStation> bodyStations;
  std::vector<CanopyStation> canopyStations;

  // Automotive surface sculpture features
  double powerDomeHalfW = 54.0;   ///< raised hood dome half-width (0 = disabled)
  double powerDomeHeight = 7.0;   ///< extra height (-Y) on hood center
  double powerDomeZ0 = -310.0;
  double powerDomeZ1 = -120.0;

  double doorScallopDepth = 5.0;  ///< sculpted side door relief / crease depth
  double doorScallopZ0 = -135.0;
  double doorScallopZ1 = 125.0;

  // Mid-engine side air intake coves (0 depth = disabled)
  double sideIntakeDepth = 0.0;
  double sideIntakeZ0 = 45.0;
  double sideIntakeZ1 = 165.0;
  double sideIntakeYMin = -94.0;
  double sideIntakeYMax = -32.0;

  // Recessed front grille, headlight buckets, rear taillights, diffuser
  double grilleHalfW = 92.0;
  double grilleYTop = -54.0;
  double grilleYBot = -10.0;
  double grilleDepth = 15.0;

  double headlightX0 = 86.0;
  double headlightX1 = 150.0;
  double headlightYTop = -84.0;
  double headlightYBot = -54.0;
  double headlightDepth = 14.0;

  double taillightHalfW = 144.0;
  double taillightYTop = -92.0;
  double taillightYBot = -62.0;
  double taillightDepth = 14.0;

  double diffuserHalfW = 108.0;
  double diffuserYTop = -24.0;
  double diffuserDepth = 26.0;

  // Rear aerodynamic spoiler / wing
  bool hasWing = true;
  double wingZ0 = 330.0;
  double wingZ1 = 376.0;
  double wingY = -124.0;
  double wingThickness = 8.0;
  double wingHalfW = 146.0;
  bool wingPedestals = true;

  // Mid-engine rear flying buttresses (hollow recessed center engine bay behind canopy)
  bool flyingButtresses = false;
  double engineBayZ0 = 85.0;
  double engineBayZ1 = 280.0;
  double engineBayHalfW = 74.0;
  double engineBayDepth = 26.0;

  // Smooth CSG blend radii
  double canopyBlend = 12.0;
  double flareBlend = 10.0;

  static CarSdfParams presetTouringGt16w();
  static CarSdfParams presetMidSupercar16w();
  static CarSdfParams presetSpeedChamp8w(const std::string& style = "supercar");
  static CarSdfParams fromDnaJson(const nlohmann::json& dna, const std::string& targetScale = "8w");
  static CarSdfParams presetByName(const std::string& presetName);
  static CarSdfParams fromJson(const nlohmann::json& j);
  nlohmann::json toJson() const;
};

struct CarSdfSample {
  double dist = 1e6;               ///< signed distance (LDU): <0 inside, 0 surface, >0 air
  CarZone zone = CarZone::ChassisUnderbody;
};

/// Oriented target isosurface surfel `{p, n, curvature, zone}` sampled on a regular grid (default 4 LDU).
struct SurfaceSurfel {
  Vec3 pos{};
  Vec3 normal{};
  double curvature = 0.0;
  CarZone zone = CarZone::ChassisUnderbody;
};

/// Quantitative Stage-0 automotive proportion & stance check (run BEFORE any brick placement!).
struct CarProportionReport {
  double widthLdu = 0.0;
  double lengthLdu = 0.0;
  double heightLdu = 0.0;          ///< measured from ground plane (axleY + tyreRadius) to roof peak!
  double widthStuds = 0.0;
  double lengthStuds = 0.0;
  double heightBricks = 0.0;
  double wheelbaseLdu = 0.0;
  double hOverW = 0.0;
  double lOverW = 0.0;
  double roofWidthRatio = 0.0;     ///< roof top width / body width
  double frontFenderArchMargin = 0.0; ///< LDU of bodywork ABOVE front wheel-arch bore crown (must be > 8!)
  double rearFenderArchMargin = 0.0;  ///< LDU of bodywork ABOVE rear wheel-arch bore crown (must be > 8!)
  double groundClearanceLdu = 0.0;
  double groundY = 32.0;
  bool pass = false;
  std::vector<std::string> warnings;

  nlohmann::json toJson() const;
};

/// Continuous analytic 3D Automotive Signed Distance Field.
class CarSdf {
 public:
  explicit CarSdf(CarSdfParams params = CarSdfParams::presetTouringGt16w());

  const CarSdfParams& params() const { return p_; }

  /// Evaluates body-only SDF (without reference wheels) + exact semantic zone at `pt`.
  CarSdfSample evalBody(const Vec3& pt) const;

  /// Evaluates full scene SDF (body + reference tyres/rims) for Stage-0 diagnostic rendering.
  CarSdfSample evalScene(const Vec3& pt) const;

  /// Evaluates body-only signed distance `f(p)` (fast path for raymarching & solver scoring).
  double distBody(const Vec3& pt) const;

  /// Evaluates reference wheel signed distance.
  double distWheels(const Vec3& pt) const;

  /// Central-difference unit outward surface normal (pointing from inside <0 toward air >0).
  Vec3 normalBody(const Vec3& pt, double eps = 0.8) const;
  Vec3 normalScene(const Vec3& pt, double eps = 0.8) const;

  /// Estimates mean surface curvature kappa (1/LDU) at `pt` (positive = convex crown, negative = concave recess).
  double curvatureBody(const Vec3& pt, double eps = 3.0) const;

  /// Computes exact world bounding box of the vehicle (including tyres/ground).
  Box bounds(bool includeWheels = true) const;

  /// Verifies automotive proportions & stance invariants against real collector MOC benchmarks.
  CarProportionReport checkProportions() const;

  /// Samples the continuous CarSdf into a dense `SdfVolume` ready for Layer 4 brickification!
  /// Maps CarZone -> compact SdfVolume zone IDs (and marks wheel wells as zone 5 exclude).
  SdfVolume toSdfVolume(Vec3 step = {10.0, 4.0, 10.0}, double padLdu = 24.0) const;

  /// Samples oriented target isosurface surfels `{p, n, curvature, zone}` on a `gridStepLdu` grid
  /// (Newton-projected onto `f(p) = 0`), excluding wheel tyre volumes, for beam-search shell solving.
  std::vector<SurfaceSurfel> sampleSurface(double gridStepLdu = 4.0, bool halfXOnly = false) const;

 private:
  CarSdfParams p_;
  ProfileStation sampleBodyProfile(double z) const;
  bool sampleCanopyProfile(double z, CanopyStation& out) const;
  double evalBodyCoreDist(const Vec3& pt, double& outCanopyDist, double& outWingDist) const;
  CarZone classifyBodyZone(const Vec3& pt, double canopyDist, double wingDist) const;
};

/// Options for rendering the Stage-0 Image-#5-style 8-panel Engineering Diagnostic Sheet.
struct CarSdfSheetOptions {
  int panelW = 540;
  int panelH = 380;
  bool includeWheels = true;
  std::string title;
};

/// Multi-threaded C++20 raymarcher that renders an 8-panel (4x2) Image-#5 Engineering Diagnostic Sheet:
///   Row 1: [Perspective Front 3/4 Clay] [Perspective Rear 3/4 Clay] [Ortho Front + Stud Ruler Grid] [Ortho Side + Stud Ruler Grid]
///   Row 2: [Ortho Top + Stud Ruler Grid] [Ortho Rear + Stud Ruler Grid] [Surface Normal Map RGB] [SubAssembly Color-ID Map + Legend]
/// Writes PNG directly via miniz in < 350 ms!
bool renderCarSdfSheet(const CarSdf& sdf, const std::filesystem::path& outPng, const CarSdfSheetOptions& opts = {},
                       int* outElapsedMs = nullptr);

}  // namespace bm::gen::forge
