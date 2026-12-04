#pragma once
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
  unsigned mask() const {
    return (pack ? 16u : 0u) | (defer ? 32u : 0u) | (pack && group == 64 ? 64u : 0u) | (stats ? 128u : 0u) | (x2 << 8) |
           (skip ? 1024u : 0u) | (overlap << 11) | (floorCap ? 8192u : 0u);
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
         "#define BM_RTPT_GLASS_FULLGRID " + (rtptGlassConfig().overlap == 2 && !rtptGlassConfig().pack ? "1\n" : "0\n");
}
} // namespace bmr
