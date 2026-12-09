// RTPT-OL (Orbit-Locked GI) shared scalar predicate. Compiled by Metal AND by the portable tests.
// Only the GI lock in rtptTraceGiQuarter uses it: the direct-visibility lock of the original patch was
// removed after it drifted dark over long orbits (2026-12-05, 96-frame orbit vs PT1024).
//
// RTPT already freezes a settled brick's direct visibility and diffuse GI when the camera is
// still (camStill): those terms are view-independent, so a converged estimate at a world point
// stays exact while that point, its normal and its occlusion are unchanged. During a camera
// orbit the same is true, but RTPT retraces every pixel because its lock is keyed to camStill.
//
// RTPT-OL extends the lock to camera motion. A pixel may reuse the previous frame's converged
// estimate only when the reprojected history is validated:
//   - the same piece is at the reprojected pixel (no disocclusion / piece swap),
//   - the previous surface lies in the current pixel's plane (no depth discontinuity),
//   - the previous normal agrees with the current one,
//   - the pixel's own piece did not move and its seating/lift topology did not change,
//   - the light rig did not turn (visibility is light-direction dependent),
//   - the reprojected taps carry nearly all the bilinear weight (no seam blending),
//   - every valid tap's history has at least kRtptOrbitMinLen samples.
// Otherwise the shader takes RTPT's exact per-frame path. The reused value is the same
// estimator's accumulated estimate at the same world point, so the image's expected value is
// unchanged; skipping the fresh sample only removes its noise (the history is already at least
// as converged as the sample it replaces).
#ifndef BM_RTPT_ORBIT_LOCK_INCLUDED
#define BM_RTPT_ORBIT_LOCK_INCLUDED
#ifndef __METAL_VERSION__
#include <cstdint>
using uint = std::uint32_t;
#endif

// A tap must carry at least this share of the 2x2 bilinear footprint. Below it the pixel is on
// a silhouette or a depth seam and the history belongs to another surface: retrace.
#ifdef __METAL_VERSION__
constant float kRtptOrbitMinWeight = 0.95f;
// History sample count a tap needs before its estimate may replace a fresh ray. RTPT caps a
// moving pixel's history at 8..22 samples (maxMoveLen / maxMoveD); 8 is reached after eight
// valid frames and has about a third of a 1-spp sample's standard deviation.
constant float kRtptOrbitMinLen = 8.0f;
#else
constexpr float kRtptOrbitMinWeight = 0.95f;
constexpr float kRtptOrbitMinLen = 8.0f;
#endif

// True when the reprojected history may stand in for this frame's rays.
inline bool rtptOrbitHistoryConverged(float weightSum, float minHistoryLen) {
  return weightSum >= kRtptOrbitMinWeight && minHistoryLen >= kRtptOrbitMinLen;
}

#endif
