#pragma once
// V14 TALLY gate L0 (research): the oracle's light at each pixel, split as a stored-light device
// would hold it (open-direction bits, disk bits, indirect irradiance) and put back together five
// ways. See shaders/tally_oracle.metal. Per-pixel, so it measures the representation's angular
// loss at unlimited texel density: an upper bound on what any texture-stored version can reach.
#include <array>
#include <memory>
#include <string>
#include <vector>
#include "bmr/camera.h"
#include "bmr/path_scene.h"
#include "bmr/path_tracer.h"

namespace bmr {

struct TallyOptions {
  int width = 0, height = 0;
  int primaries = 8;   ///< jittered camera samples a pixel
  int indirect = 32;   ///< cosine paths a primary, for the indirect term
  int ggx = 32;        ///< samples a lobe a primary (at most 32)
  int fineRays = 3;    ///< gate L1: rays in each finest dome cell and finest disk bit (odd)
  int bitSeed = 0;     ///< gate L1: seeds the bits' rays (0 as before), for seed spreads
  int coverLevels = 1; ///< gate L1: coverage a cell, 1 (a bit) or 3 (two bits: 0, 1/3, 2/3, 1)
  bool centrePrimary = false; ///< gate L1 diagnostic: primaries through the pixel centre (no jitter)
  uint64_t seed = 0x7A11;
  bool floor = true, lights = true, lightsFollowCamera = false;
  float background[3] = {1, 1, 1};
};

struct TallyImage {
  static constexpr int kVariants = 5;  ///< V0..V4
  static constexpr int kLedger = 6;    ///< dome diffuse, disk diffuse, indirect diffuse, open specular, neighbour specular, other (glass, placeholder, floor, background)
  int width = 0, height = 0;
  std::array<PathImage, kVariants> variant;  ///< beauty only, composed as PathTracer::render does
  std::array<std::vector<float>, kLedger> ledger;  ///< V0's terms, linear rgb, 3 a pixel
  std::vector<float> openV0, openV1, diskOpen, opaqueShare;  ///< a pixel each
  double gpuMs = 0;
};

/// Gate L1: the image at dome N in {256, 1024} with six disk layouts (rings x sectors 2x8, 1x16,
/// 4x8, 2x16, 8x8, 4x16: K = 16, 16, 32, 32, 64, 64 bits a disk), each with three neighbour terms
/// (exact in the closed cells; the mean closed radiance; the same per azimuth quadrant):
/// grid[(d * kLayouts + k) * kModes + m]; then V0, grid[kGrids]. The bits are compiled at the
/// pixel centre's hit, shared by every primary of the pixel.
struct TallyAngularImage {
  static constexpr int kDomeCells[2] = {256, 1024};
  static constexpr int kLayouts = 6, kModes = 3, kGrids = 2 * kLayouts * kModes;
  static constexpr int kDiskRings[kLayouts] = {2, 1, 4, 2, 8, 4};
  static constexpr int kDiskSectors[kLayouts] = {8, 16, 8, 16, 8, 16};
  static constexpr const char* kModeName[kModes] = {"", "_mean", "_quad"};
  int width = 0, height = 0;
  std::array<PathImage, kGrids + 1> grid;
  std::vector<float> opaqueShare;
  double gpuMs = 0;
};

class TallyOracle {
 public:
  static std::unique_ptr<TallyOracle> create(std::string* error);
  ~TallyOracle();
  TallyOracle(const TallyOracle&) = delete;
  TallyOracle& operator=(const TallyOracle&) = delete;
  TallyImage render(PathScene& scene, const Camera& camera, const TallyOptions& options);
  TallyAngularImage renderAngular(PathScene& scene, const Camera& camera, const TallyOptions& options);

  struct Impl;

 private:
  explicit TallyOracle(std::unique_ptr<Impl> impl);
  std::unique_ptr<Impl> impl_;
};

}  // namespace bmr
