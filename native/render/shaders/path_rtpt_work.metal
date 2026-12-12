// Shared scalar scheduling arithmetic: compiled by Metal AND portable C++ tests.
#ifndef BM_RTPT_CORE_WORK_INCLUDED
#define BM_RTPT_CORE_WORK_INCLUDED
#ifndef BM_RTPT_CORE_GI
#define BM_RTPT_CORE_GI 0
#endif
#ifndef BM_RTPT_CORE_SHADOW
#define BM_RTPT_CORE_SHADOW 0
#endif
#ifndef __METAL_VERSION__
#include <cstdint>
using uint = std::uint32_t;
#endif

struct RtptCoreGiLane { uint tileIndex, qx, qy; };
inline uint rtptCoreGiSamplesPerTile(bool checker) { return checker ? 8u : 16u; }
inline uint rtptCoreGiTilesPerGroup(bool checker) { return checker ? 8u : 4u; }
inline uint rtptCoreGiGroupCount(uint tiles, bool checker) {
  uint n = rtptCoreGiTilesPerGroup(checker);
  return tiles / n + ((tiles % n) != 0u ? 1u : 0u);
}
inline uint rtptCoreGiTileIndex(uint group, uint lane, bool checker) {
  return group * rtptCoreGiTilesPerGroup(checker) + lane / rtptCoreGiSamplesPerTile(checker);
}
// packedTile uses the EXISTING 8x8 opaque-tile list. No additional visibility cull.
inline RtptCoreGiLane rtptCoreGiLane(uint group, uint lane, uint packedTile,
                                    bool checker, uint frame) {
  uint inTile = lane % rtptCoreGiSamplesPerTile(checker);
  uint y = checker ? (inTile >> 1u) : (inTile >> 2u);
  uint x = checker ? ((inTile & 1u) * 2u + ((y ^ frame) & 1u)) : (inTile & 3u);
  RtptCoreGiLane out;
  out.tileIndex = rtptCoreGiTileIndex(group, lane, checker);
  out.qx = (packedTile & 0xFFFFu) * 4u + x;
  out.qy = (packedTile >> 16u) * 4u + y;
  return out;
}
#ifdef __METAL_VERSION__
#include <metal_raytracing>
// Visibility/distance/material queries do not consume barycentric coordinates.
// Alpha-tested world geometry and full shading queries KEEP triangle_data.
#if BM_RTPT_CORE_SHADOW
using RtptCoreVisibilityIntersector = metal::raytracing::intersector<metal::raytracing::instancing>;
#else
using RtptCoreVisibilityIntersector = metal::raytracing::intersector<metal::raytracing::triangle_data, metal::raytracing::instancing>;
#endif
#endif
#endif
