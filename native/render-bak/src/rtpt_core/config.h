#pragma once
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
namespace bmr {
struct RtptCoreConfig {
  bool gi = false, shadow = false, pipelines = false, init = false;
  unsigned mask() const { return (gi ? 1u : 0u) | (shadow ? 2u : 0u) | (pipelines ? 4u : 0u) | (init ? 8u : 0u); }
};
inline bool rtptCoreBool(const char* name, bool fallback) {
  const char* v = std::getenv(name);
  if (!v || !*v) return fallback;
  if (std::strcmp(v, "0") == 0) return false;
  if (std::strcmp(v, "1") == 0) return true;
  std::fprintf(stderr, "RTPT CORE: %s must be 0 or 1; retaining %d.\n", name, fallback ? 1 : 0);
  return fallback;
}
// Freeze once per process: the compiled shader layout and host dispatch MUST agree.
inline const RtptCoreConfig& rtptCoreConfig() {
  static const RtptCoreConfig cfg = [] {
    const bool all = rtptCoreBool("BM_RTPT_CORE", false); // opt-in until validated on target GPU
    return RtptCoreConfig{rtptCoreBool("BM_RTPT_CORE_GI", all),
                          rtptCoreBool("BM_RTPT_CORE_SHADOW", all),
                          rtptCoreBool("BM_RTPT_CORE_PIPELINES", false),  // off even with BM_RTPT_CORE=1: +0.6 ms on M1 Pro (2026-12-04)
                          rtptCoreBool("BM_RTPT_CORE_INIT", all)};
  }();
  return cfg;
}
struct RtptGlassConfig {
  bool pack = false, defer = false;
  unsigned group = 32;
  // Diagnostics, off by default: stats = per-frame glass-kernel counters (BM_RTPT_GLASS_STATS=1); x2 = issue the
  // glass-loop scene query twice, 1 every loop trace, 2 only traces started inside glass (BM_RTPT_GLASS_X2), to time
  // them in ordinary frames; skip = no glass pass at all (BM_RTPT_GLASS_SKIP=1, timing only, glass renders wrong).
  bool stats = false, skip = false;
  // overlap: glass pass on a second queue, 1 from the end of pass 3 (its tile list), 2 from the end of the G-buffer snap
  // over every 8x8 tile (non-glass pixels return at once). BM_RTPT_GLASS_OVERLAP=1|2.
  unsigned overlap = 0;
  bool floorCap = false;  // rtpt_floor_cap.patch: glass-loop queries capped at the floor (BM_RTPT_GLASS_FLOORCAP=1)
  unsigned x2 = 0;
  // Foundation test 1: behind-glass opaque hits read the cache. 1 = no exact-still warming branch; 2 = also no 8%
  // refresh, and any cell with data counts as warm (BM_RTPT_GLASS_CACHEONLY=1|2).
  unsigned cacheOnly = 0;
  // Step-cap test: glass-loop step budget (BM_RTPT_GLASS_MAXSTEPS=1..63; 0 = the kernel's own 28 still / 24 live).
  unsigned maxSteps = 0;
  // Queued-reflection tests: queue slots (BM_RTPT_GLASS_PENDSLOTS=0..3, default 3) and a step budget per queued
  // reflection (BM_RTPT_GLASS_PENDSTEPS=1..15, 0 = none).
  unsigned pendSlots = 3, pendSteps = 0;
  // Live fallback past the queue (first 4 frames: faint reflections dropped or guessed): BM_RTPT_GLASS_LIVEFB=0 picks by
  // Fresnel instead, as at rest.
  bool liveFallback = true;
  // Queued reflections at rest: 1 exact with the exterior cache, 2 as a Fresnel-picked reflection (BM_RTPT_GLASS_PENDEXACT).
  unsigned pendExact = 0;
  // Low-throughput cut by roulette (BM_RTPT_GLASS_RR=1; 2 = queued reflections cut relative to their start).
  unsigned rr = 0;
  // One queue slot after N still frames (BM_RTPT_GLASS_STILLSLOTS=N, 0 = off). On at 32 since 2026-12-05: moving and the
  // first 32 still frames unchanged; settled glass FLIP vs PT1024 0.062 -> 0.045 (glass scene), truck at rest -2.7 ms.
  unsigned stillSlots = 32;
  unsigned mask() const {
    return (pack ? 16u : 0u) | (defer ? 32u : 0u) | (pack && group == 64 ? 64u : 0u) | (stats ? 128u : 0u) | (x2 << 8) |
           (skip ? 1024u : 0u) | (overlap << 11) | (floorCap ? 8192u : 0u) | (cacheOnly << 14) | (maxSteps << 16) | ((3u - pendSlots) << 22) | (pendSteps << 24) | (liveFallback ? 0u : (1u << 28)) | (pendExact << 29);  // rr is not in the record (no free bits)
  }
};
inline const RtptGlassConfig& rtptGlassConfig() {
  static const RtptGlassConfig cfg = [] {
    const bool all = rtptCoreBool("BM_RTPT_GLASS", false);
    unsigned group = 32;
    const char* v = std::getenv("BM_RTPT_GLASS_GROUP");
    if (v && *v) {
      if (std::strcmp(v, "64") == 0) group = 64;
      else if (std::strcmp(v, "32") != 0)
        std::fprintf(stderr, "RTPT GLASS: BM_RTPT_GLASS_GROUP must be 32 or 64; retaining 32.\n");
    }
    RtptGlassConfig c{rtptCoreBool("BM_RTPT_GLASS_PACK", all), rtptCoreBool("BM_RTPT_GLASS_DEFER", all), group};
    c.stats = rtptCoreBool("BM_RTPT_GLASS_STATS", false);
    c.skip = rtptCoreBool("BM_RTPT_GLASS_SKIP", false);
    c.floorCap = rtptCoreBool("BM_RTPT_GLASS_FLOORCAP", false);
    const char* o = std::getenv("BM_RTPT_GLASS_OVERLAP");
    c.overlap = (o && (o[0] == '1' || o[0] == '2') && !o[1]) ? unsigned(o[0] - '0') : 0u;
    const char* x = std::getenv("BM_RTPT_GLASS_X2");
    c.x2 = (x && (x[0] == '1' || x[0] == '2') && !x[1]) ? unsigned(x[0] - '0') : 0u;
    const char* co = std::getenv("BM_RTPT_GLASS_CACHEONLY");
    c.cacheOnly = (co && (co[0] == '1' || co[0] == '2') && !co[1]) ? unsigned(co[0] - '0') : 0u;
    const char* ms = std::getenv("BM_RTPT_GLASS_MAXSTEPS");
    c.maxSteps = ms ? std::min(63u, unsigned(std::max(0, std::atoi(ms)))) : 0u;
    const char* ps = std::getenv("BM_RTPT_GLASS_PENDSLOTS");
    c.pendSlots = ps ? std::min(3u, unsigned(std::max(0, std::atoi(ps)))) : 3u;
    const char* pst = std::getenv("BM_RTPT_GLASS_PENDSTEPS");
    c.pendSteps = pst ? std::min(15u, unsigned(std::max(0, std::atoi(pst)))) : 0u;
    const char* lf = std::getenv("BM_RTPT_GLASS_LIVEFB");
    c.liveFallback = !(lf && lf[0] == '0');
    const char* pe = std::getenv("BM_RTPT_GLASS_PENDEXACT");
    c.pendExact = (pe && (pe[0] == '1' || pe[0] == '2') && !pe[1]) ? unsigned(pe[0] - '0') : 0u;
    const char* rr = std::getenv("BM_RTPT_GLASS_RR");
    c.rr = (rr && (rr[0] == '1' || rr[0] == '2') && !rr[1]) ? unsigned(rr[0] - '0') : 0u;
    const char* ss = std::getenv("BM_RTPT_GLASS_STILLSLOTS");
    c.stillSlots = ss ? std::min(4096u, unsigned(std::max(0, std::atoi(ss)))) : 32u;
    return c;
  }();
  return cfg;
}
inline unsigned rtptOptimizationMask() { return rtptCoreConfig().mask() | rtptGlassConfig().mask(); }
inline std::string rtptCoreShaderPrefix() {
  const auto& c = rtptCoreConfig();
  return std::string("#define BM_RTPT_CORE_GI ") + (c.gi ? "1\n" : "0\n") +
         "#define BM_RTPT_CORE_SHADOW " + (c.shadow ? "1\n" : "0\n") +
         "#define BM_RTPT_GLASS_PACK " + (rtptGlassConfig().pack ? "1\n" : "0\n") +
         "#define BM_RTPT_GLASS_DEFER " + (rtptGlassConfig().defer ? "1\n" : "0\n") +
         "#define BM_RTPT_GLASS_GROUP " + std::to_string(rtptGlassConfig().group) + "\n" +
         "#define BM_RTPT_GLASS_STATS " + (rtptGlassConfig().stats ? "1\n" : "0\n") +
         "#define BM_RTPT_GLASS_X2 " + std::to_string(rtptGlassConfig().x2) + "\n" +
         "#define BM_RTPT_GLASS_FLOORCAP " + (rtptGlassConfig().floorCap ? "1\n" : "0\n") +
         "#define BM_RTPT_GLASS_CACHEONLY " + std::to_string(rtptGlassConfig().cacheOnly) + "\n" +
         "#define BM_RTPT_GLASS_MAXSTEPS " + std::to_string(rtptGlassConfig().maxSteps) + "\n" +
         "#define BM_RTPT_GLASS_PENDSLOTS " + std::to_string(rtptGlassConfig().pendSlots) + "\n" +
         "#define BM_RTPT_GLASS_PENDSTEPS " + std::to_string(rtptGlassConfig().pendSteps) + "\n" +
         "#define BM_RTPT_GLASS_STILLSLOTS " + std::to_string(rtptGlassConfig().stillSlots) + "\n" +
         "#define BM_RTPT_GLASS_RR " + std::to_string(rtptGlassConfig().rr) + "\n" +
         "#define BM_RTPT_GLASS_PENDEXACT " + std::to_string(rtptGlassConfig().pendExact) + "\n" +
         "#define BM_RTPT_GLASS_LIVEFB " + (rtptGlassConfig().liveFallback ? "1\n" : "0\n") +
         "#define BM_RTPT_SPEC_HITKEEP " + std::to_string(std::getenv("BM_RTPT_SPEC_HITKEEP") ? std::atoi(std::getenv("BM_RTPT_SPEC_HITKEEP")) : 100) + "\n" +  // test: % of spec hits that trace their gloss
         "#define BM_RTPT_SPEC_HITGLOSS " + std::to_string(std::getenv("BM_RTPT_SPEC_HITGLOSS") ? std::atoi(std::getenv("BM_RTPT_SPEC_HITGLOSS")) : -1) + "\n" +  // test: gloss at the spec hit below roughness r/100
         "#define BM_RTPT_RSPEC " + std::to_string(std::getenv("BM_RTPT_RSPEC") ? std::atoi(std::getenv("BM_RTPT_RSPEC")) : 0) + "\n" +  // test: rough gloss estimate variant (0 traced)
         "#define BM_RTPT_GLASS_FULLGRID " + (rtptGlassConfig().overlap == 2 && !rtptGlassConfig().pack ? "1\n" : "0\n");
}
} // namespace bmr
