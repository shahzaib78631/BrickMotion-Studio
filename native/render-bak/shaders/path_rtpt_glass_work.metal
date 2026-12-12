// Exact work scheduling only. This file is shared by Metal and portable C++ tests.
#ifndef BM_RTPT_GLASS_WORK_INCLUDED
#define BM_RTPT_GLASS_WORK_INCLUDED
#ifndef BM_RTPT_GLASS_PACK
#define BM_RTPT_GLASS_PACK 0
#endif
#ifndef BM_RTPT_GLASS_DEFER
#define BM_RTPT_GLASS_DEFER 0
#endif
#ifndef BM_RTPT_GLASS_GROUP
#define BM_RTPT_GLASS_GROUP 32
#endif
#if BM_RTPT_GLASS_GROUP != 32 && BM_RTPT_GLASS_GROUP != 64
#error BM_RTPT_GLASS_GROUP must be 32 or 64
#endif
#ifndef __METAL_VERSION__
#include <cstdint>
using uint = std::uint32_t;
#endif
inline uint rtptGlassGroups(uint pixels, uint threads) {
  return pixels / threads + (pixels % threads != 0u ? 1u : 0u);
}
// A contiguous reservation [first, first+count) owns exactly these new groups.
// Summing this over arbitrary atomic reservation order telescopes to ceil(total/threads).
inline uint rtptGlassAddedGroups(uint first, uint count, uint threads) {
  return rtptGlassGroups(first + count, threads) - rtptGlassGroups(first, threads);
}
inline uint rtptGlassPackPixel(uint x, uint y) { return x | (y << 16u); }
inline uint rtptGlassPixelX(uint packed) { return packed & 65535u; }
inline uint rtptGlassPixelY(uint packed) { return packed >> 16u; }
inline bool rtptGlassEligible(uint kind, bool world) { return kind == 2u || (!world && kind == 4u); }
#ifdef __METAL_VERSION__
// Called by ALL active lanes of every classifier SIMD group before any early return.
// Only the SIMD leader reserves storage. No extra kernel, CPU readback, or barrier.
// args[0..2] is the existing glass indirect dispatch; args[3] was unused padding.
inline void rtptGlassAppend(bool eligible, uint2 pixel,
                            device uint* pixels, device atomic_uint* args) {
  const uint count = simd_sum(eligible ? 1u : 0u);
  const uint rank = simd_prefix_exclusive_sum(eligible ? 1u : 0u);
  uint first = 0u;
  if (simd_is_first() && count != 0u) {
    first = atomic_fetch_add_explicit(&args[3], count, memory_order_relaxed);
    const uint added = rtptGlassAddedGroups(first, count, BM_RTPT_GLASS_GROUP);
    if (added) atomic_fetch_add_explicit(&args[0], added, memory_order_relaxed);
  }
  first = simd_broadcast_first(first);
  if (eligible) pixels[first + rank] = rtptGlassPackPixel(pixel.x, pixel.y);
}
#endif
#endif
