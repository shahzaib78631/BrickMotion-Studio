// Shared by shaders/rtpt.metal (embedded after common.metal by cmake/embed_shaders.cmake) and
// src/metal/rtpt.mm: the frame uniforms, the bits of RtptUniforms::outSize.w (the frame's mode)
// and the cache sizes.
// One definition, so host and shader cannot disagree about what a bit means.
#ifndef BMR_RTPT_SHARED_H
#define BMR_RTPT_SHARED_H

#ifdef __METAL_VERSION__
#define BMR_RTPT_CONST constant constexpr
#define BMR_RTPT_M4 float4x4
#define BMR_RTPT_F4 float4
#define BMR_RTPT_U4 uint4
#else
#include <simd/simd.h>
#include <cstdint>
#define BMR_RTPT_CONST inline constexpr
#define BMR_RTPT_M4 simd_float4x4
#define BMR_RTPT_F4 simd_float4
#define BMR_RTPT_U4 simd_uint4
#endif

// Hash-table sizes of the piece-keyed radiance cache (SHARC) and the surface cache.
BMR_RTPT_CONST uint32_t kRtptSharcCap = 262144u;
BMR_RTPT_CONST uint32_t kRtptSurfCap = 262144u;

// RtptUniforms::outSize.w
BMR_RTPT_CONST uint32_t kRtptModeClay = 1u;             // clay look
BMR_RTPT_CONST uint32_t kRtptModeInstantOneSpp = 2u;    // no history, or a movie frame
BMR_RTPT_CONST uint32_t kRtptModeGiChecker = 4u;        // GI traced on a checkerboard
BMR_RTPT_CONST uint32_t kRtptModeCamStill = 8u;         // camera unmoved since last frame
BMR_RTPT_CONST uint32_t kRtptModeFullDynamic = 16u;     // geometry moved with no usable moved box
BMR_RTPT_CONST uint32_t kRtptModeMsaa = 32u;            // MSAA G-buffer
BMR_RTPT_CONST uint32_t kRtptModeScreenFloor = 64u;     // screen-space floor (off: world plate)
BMR_RTPT_CONST uint32_t kRtptModeLightsRotated = 128u;  // light rig turned this frame
BMR_RTPT_CONST uint32_t kRtptModeMovie = 256u;          // native movie export frame (exportOneSpp)
BMR_RTPT_CONST uint32_t kRtptModeSplitShift = 9u;       // bits 9..12: BM_RTPT_SPLIT share (diagnostic)
BMR_RTPT_CONST uint32_t kRtptModeSplitMask = 15u;
BMR_RTPT_CONST uint32_t kRtptModeNoCache = 8192u;       // diagnostic: BM_RTPT_NOCACHE (no SHARC / surface cache)
BMR_RTPT_CONST uint32_t kRtptModeBigEps = 16384u;       // diagnostic: BM_RTPT_BIGEPS
BMR_RTPT_CONST uint32_t kRtptModeNoSnap = 32768u;       // diagnostic: BM_RTPT_NOSNAP
BMR_RTPT_CONST uint32_t kRtptModeGiFull = 65536u;       // BM_RTPT_GIFULL: one GI ray a pixel, no upsample
BMR_RTPT_CONST uint32_t kRtptModeNoGlossBounce = 131072u;  // diagnostic: BM_RTPT_NOGLOSSB
BMR_RTPT_CONST uint32_t kRtptModeNoSpecHistory = 262144u;  // diagnostic: BM_RTPT_NOSPECHIST
BMR_RTPT_CONST uint32_t kRtptModeOrbitLock = 1048576u;     // RTPT-OL orbit GI lock
BMR_RTPT_CONST uint32_t kRtptModeNoSvgf = 2097152u;        // diagnostic: BM_RTPT_NOSVGF (a-trous passes through)
BMR_RTPT_CONST uint32_t kRtptModeSvgfAlways = 4194304u;    // diagnostic: BM_RTPT_SVGF_ALWAYS (filter settled pixels too)

// The a-trous filter stops on a pixel once the picture has settled: the progressive TAA average is then
// closer to the path-traced reference without it (tests/rtpt_reference_gate_test.mm).
BMR_RTPT_CONST uint32_t kRtptSvgfSettleStillFrames = 64u;  // camera and scene unchanged this many frames
BMR_RTPT_CONST float kRtptSvgfSettleHistory = 48.0f;      // and the pixel's diffuse history at least this long

// The frame's uniforms (buffer 0 of every RTPT kernel). Scene-local positions.
struct RtptUniforms {
  BMR_RTPT_M4 viewProjJittered;
  BMR_RTPT_M4 viewProjUnjittered;
  BMR_RTPT_M4 prevViewProj;
  BMR_RTPT_F4 eye;          // xyz: eye (scene-local), w: tan(fovY / 2)
  BMR_RTPT_F4 right;        // xyz: camera right, w: aspect
  BMR_RTPT_F4 up;           // xyz: camera up, w: orthoHalfHeight (0 = perspective)
  BMR_RTPT_F4 forward;      // xyz: camera forward, w: near
  BMR_RTPT_F4 lights[4];    // xyz: toward each disk (unit), w: strength (kPathFillShare applied for i>0)
  BMR_RTPT_F4 rig;          // x: kWorldStrength, y: kRigSinSquared, z: cosRadius, w: lightsOn
  BMR_RTPT_F4 background;   // rgb: linear background, w: kFloorSkyPower
  BMR_RTPT_F4 floorPlane;   // x: floorY, y: floorOn, z: kFloorKeyShare, w: floorExtent
  BMR_RTPT_F4 floorCentre;  // xy: floor centre XZ, z: stable restModelH, w: unused
  BMR_RTPT_F4 sceneMin;     // xyz: scene AABB min (scene-local), w: sharcBaseCell
  BMR_RTPT_F4 sceneMax;     // xyz: scene AABB max (scene-local), w: sharcDecay
  BMR_RTPT_F4 glass;        // x: IOR, y: wallAbsorb, z: absorbPerLdu, w: kFloorThroughGlass
  BMR_RTPT_F4 jitter;       // xy: current pixel jitter (-0.5..0.5), zw: prev pixel jitter
  BMR_RTPT_F4 selection;    // rgb: selection accent linear, w: width px
  BMR_RTPT_U4 size;          // x: traceWidth, y: traceHeight, z: frameIndex, w: stillFrames
  BMR_RTPT_U4 flags;         // x: hasScene, y: hasHistory, z: sceneChanged, w: hasPlaceholders
  BMR_RTPT_U4 params;        // x: maxSamples, y: atrousStep (low 16) | passIdx (high 16), z: hasPrevPose, w: prevPoseCount
  BMR_RTPT_U4 outSize;       // x: displayWidth, y: displayHeight, z: taauActive, w: mode bits (kRtptMode* above)
  BMR_RTPT_F4 movedMin;     // xyz: scene-local AABB min of moved/toggled pieces (prev+cur), w: valid (>0.5)
  BMR_RTPT_F4 movedMax;     // xyz: scene-local AABB max of moved/toggled pieces (prev+cur), w: unused
  BMR_RTPT_F4 plateInner;   // xy: minXZ, zw: invSpanXZ
  BMR_RTPT_F4 plateOuter;   // xy: minXZ, zw: invSpanXZ
  BMR_RTPT_F4 moverMin;     // xyz: active movers (0x01) AABB min, w: hasMovers (>0.5)
  BMR_RTPT_F4 moverMax;     // xyz: active movers (0x01) AABB max, w: plateFullReset (>0.5)
  BMR_RTPT_F4 dirtyMin;     // xyz: lifted (invalidated settled) AABB min, w: hasLifted (>0.5)
  BMR_RTPT_F4 dirtyMax;     // xyz: lifted (invalidated settled) AABB max, w: hasSeating (>0.5)
  BMR_RTPT_F4 seatMin;      // xyz: seating (0x04) AABB min, w: unused
  BMR_RTPT_F4 seatMax;      // xyz: seating (0x04) AABB max, w: unused
  BMR_RTPT_F4 settledMin;   // xyz: settled-only (0x02|0x04) AABB min, w: unused
  BMR_RTPT_F4 settledMax;   // xyz: settled-only (0x02|0x04) AABB max, w: unused
  BMR_RTPT_F4 restBoundsXZ; // xy: static rest scene.bounds minXZ (scene-local), zw: maxXZ
  BMR_RTPT_U4 plateParams;   // x: innerRes, y: outerRes, z: settledMask (0x02 or 0x06), w: plateFrameIdx
  BMR_RTPT_U4 plateRect;     // xy: dispatch origin (texels), z: tier (0=inner, 1=outer), w: mode (0=full, 1=dirty, 2=refine)
};

#ifndef __METAL_VERSION__
static_assert(sizeof(RtptUniforms) == 768, "RtptUniforms layout changed: 3 matrices + 36 vectors");
#endif

#undef BMR_RTPT_CONST
#undef BMR_RTPT_M4
#undef BMR_RTPT_F4
#undef BMR_RTPT_U4
#endif
