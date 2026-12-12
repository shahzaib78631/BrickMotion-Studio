// Real-time studio path tracing (RTPT) for the viewport and the movie exporter.
// Direct light from the four-disk studio rig, a piece-keyed world-space radiance cache (SHARC) and
// surface cache for diffuse GI, separate traced clearcoat/gloss lobes, a world-space floor plate for
// the shadow catcher, a bounded glass pass (step caps in rtpt_core/config.h), demodulated SVGF and
// TAA/TAAU (fp16 history, stochastically rounded). The a-trous filter stops on settled pixels
// (rtpt_shared.h). It is biased: the caches, the a-trous filter, the clamped specular history, the baked floor
// plate and the glass step caps all trade exactness for speed. The offline path tracer (path_trace.metal)
// is the reference; tests/rtpt_reference_gate_test.mm measures the difference with each approximation
// switched off (BM_RTPT_NOCACHE, BM_RTPT_NOSVGF, BM_RTPT_SVGF_ALWAYS, BM_RTPT_NOSPECHIST, BM_RTPT_NOGLOSSB, BM_RTPT_GIFULL).
#import "metal/impl.h"
#import "metal/path_impl.h"

#include "rtpt_core/config.h"
#include "rtpt_shared.h"
#include <atomic>
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstring>
#include <vector>
#include "bmr/cull.h"
#include "bmr/material.h"
#include "bmr/tolerances.h"

namespace bmr {
namespace {
std::atomic<double> rtptGlassGpuStart{0}, rtptGlassGpuEnd{0};  // GPU clock of the last overlapped glass buffer
// BM_RTPT_GLASS_OVERLAP: the glass queue, its event, the event's last value, and the value the last glass pass signals.
id<MTLCommandQueue> glassQueue = nil;
id<MTLEvent> glassEvent = nil;
uint64_t glassEventValue = 0, glassLastDone = 0;
}

namespace {

// Strided plate refinement frames to reach weight 128 from a 16-sample cold bake (+8 per texel every 4 frames).
constexpr uint32_t kPlateRefineFrames = 60u;

// One layout for host and shader: shaders/rtpt_shared.h.
using RtptUniformsGpu = ::RtptUniforms;

struct RtptPrevPoseGpu {
  simd_float4 r0, r1, r2;
};

struct RtptSharcAccumGpu {
  uint32_t key, radR, radG, radB, count;
  float cellX, cellY, cellZ;
};
static_assert(sizeof(RtptSharcAccumGpu) == 32);

struct RtptSharcResolvedGpu {
  simd_float4 radSamples;
  simd_uint4 keyAge;
};

struct RtptSurfAccumGpu {
  uint32_t key, visQ, visCnt, bR, bG, bB, skyQ, giCnt;
};
static_assert(sizeof(RtptSurfAccumGpu) == 32);

struct RtptSurfResolvedGpu {
  simd_float4 giRgbSky;
  uint16_t visStats[4];
  simd_uint2 keyAge;
};
static_assert(sizeof(RtptSurfResolvedGpu) == 32);

// The BM_RTPT_* diagnostic switches, read once at the start of each frame (not once per process: tests
// turn them on and off between frames of one renderer).
struct RtptDiagnostics {
  bool noBox = false;     // BM_RTPT_NOBOX: low meshes in place of boxes
  bool noLights = false;  // BM_RTPT_NOLIGHTS: the white world alone (PathOptions::lights = false)
  bool giFull = false;    // BM_RTPT_GIFULL: one GI ray a pixel, no upsample
  bool orbitLock = false; // BM_RTPT_ORBITLOCK=1: as FrameOptions::orbitHistoryLock
  uint32_t modeBits = 0;  // the diagnostic bits of RtptUniforms::outSize.w

  static RtptDiagnostics read() {
    auto on = [](const char* name) { return std::getenv(name) != nullptr; };
    RtptDiagnostics d;
    d.noBox = on("BM_RTPT_NOBOX");
    d.noLights = on("BM_RTPT_NOLIGHTS");
    d.giFull = on("BM_RTPT_GIFULL");
    if (const char* lock = std::getenv("BM_RTPT_ORBITLOCK")) d.orbitLock = std::atoi(lock) != 0;
    if (const char* split = std::getenv("BM_RTPT_SPLIT"))
      d.modeBits |= (static_cast<uint32_t>(std::atoi(split)) & kRtptModeSplitMask) << kRtptModeSplitShift;
    if (on("BM_RTPT_NOCACHE")) d.modeBits |= kRtptModeNoCache;
    if (on("BM_RTPT_BIGEPS")) d.modeBits |= kRtptModeBigEps;
    if (on("BM_RTPT_NOSNAP")) d.modeBits |= kRtptModeNoSnap;
    if (on("BM_RTPT_NOGLOSSB")) d.modeBits |= kRtptModeNoGlossBounce;
    if (on("BM_RTPT_NOSPECHIST")) d.modeBits |= kRtptModeNoSpecHistory;
    if (on("BM_RTPT_NOSVGF")) d.modeBits |= kRtptModeNoSvgf;
    if (on("BM_RTPT_SVGF_ALWAYS")) d.modeBits |= kRtptModeSvgfAlways;
    return d;
  }
};

float halton(uint32_t index, uint32_t base) {
  float f = 1.0f, r = 0.0f;
  uint32_t i = index;
  while (i > 0u) {
    f /= static_cast<float>(base);
    r += f * static_cast<float>(i % base);
    i /= base;
  }
  return r;
}

bool sameRtptCamera(const Camera& a, const Camera& b) {
  auto eq = [](double x, double y) { return std::abs(x - y) <= 1e-6; };
  auto eq3 = [&](bm::Vec3 u, bm::Vec3 v) { return eq(u.x, v.x) && eq(u.y, v.y) && eq(u.z, v.z); };
  return eq3(a.eye, b.eye) && eq3(a.target, b.target) && eq3(a.up, b.up) && eq(a.fovY, b.fovY) &&
         eq(a.aspect, b.aspect) && eq(a.orthoHalfHeight, b.orthoHalfHeight);
}

void rtptCameraBasis(const Camera& c, bm::Vec3& right, bm::Vec3& up, bm::Vec3& forward) {
  forward = c.target - c.eye;
  forward = bm::length(forward) > 1e-12 ? bm::normalized(forward) : bm::Vec3{0, 0, -1};
  right = bm::cross(forward, c.up);
  if (!(bm::length(right) > 1e-9)) right = bm::cross(forward, std::abs(forward.x) < 0.9 ? bm::Vec3{1, 0, 0} : bm::Vec3{0, 0, 1});
  right = bm::normalized(right);
  up = bm::cross(right, forward);
}

simd_float4 rtptF4(bm::Vec3 v, double w) {
  return simd_make_float4(static_cast<float>(v.x), static_cast<float>(v.y), static_cast<float>(v.z), static_cast<float>(w));
}

}  // namespace

FrameStats Renderer::Impl::drawRealtimePathTraced(const Camera& camera, const FrameOptions& options, id<CAMetalDrawable> drawable) {
  FrameStats stats;
  const auto started = std::chrono::steady_clock::now();
  if (!rtptCoreLog) rtptCoreLog = RtptCoreFrameLog::open("brick");
  id<MTLTexture> target = drawable ? drawable.texture : final;
  if (!target || width < 1 || height < 1 || !pipelines.rtptGbufOpaque || !pipelines.rtptGbufGlass ||
      !pipelines.rtptGbufFloor || !pipelines.rtptMsaaOpaque || !pipelines.rtptMsaaGlass ||
      !pipelines.rtptMsaaFloor || !pipelines.rtptPresent || !pipelines.rtptSharcResolve ||
      !pipelines.rtptSurfCacheResolve ||
      !pipelines.rtptDirectPass || !pipelines.rtptSnapGbuffer || !pipelines.rtptFloorPlateBake || !pipelines.rtptFloorPlateAbsorb ||
      !pipelines.rtptFloorPlateCommit || !pipelines.rtptFloorPlateFilter || !pipelines.rtptTraceFloorDeltaHalf || !pipelines.rtptFilterFloorDeltaHalf ||
      !pipelines.rtptTraceFloor || !pipelines.rtptTraceGiQuarter ||
      !pipelines.rtptUpsampleGi || !pipelines.rtptTraceSpec || !pipelines.rtptTraceGlass ||
      !pipelines.rtptSvgfTemporal || !pipelines.rtptSvgfAtrous || !pipelines.rtptSvgfAtrousDiff ||
      !pipelines.rtptResolveTaa || !pipelines.rtptReModulateTrace || !pipelines.rtptResolveTaau) {
    // A missing pipeline is a shader compile failure (see the log from pipelines.mm): say so once, draw nothing.
    static std::atomic<bool> warned{false};
    if (target && width >= 1 && height >= 1 && !warned.exchange(true))
      std::fprintf(stderr, "[RTPT] disabled: a required compute pipeline failed to build (stats.submitted stays false)\n");
    return stats;
  }
  const RtptDiagnostics diag = RtptDiagnostics::read();
  // Allocation failures: log once a size, draw nothing this frame; the next frame tries again.
  auto allocFailed = [&](const char* what) {
    static std::atomic<int> lastW{0};
    if (lastW.exchange(width) != width) std::fprintf(stderr, "[RTPT] %s at %dx%d; frame skipped\n", what, width, height);
    return stats;
  };

  if (!ptInitTried) {
    ptInitTried = true;
    std::string err;
    ptScene = PathScene::create(&err);
  }
  if (!ptScene) return stats;

  const bool sceneChanged = (ptSceneRevision != lastChange);

  id<MTLDevice> dev = device->device;

  // Choose internal trace resolution:
  // - Offline 1-SPP movie export (options.exportOneSpp): 100% native 1:1 up to 1080p (<= 2.2M px), or at any size
  //   with options.exportFullTrace (the movie's Full tracing).
  // - Interactive viewport & benchmarks: 100% native 1:1 up to ~720p (<= 1.1M px), and crisp Quality TAAU on Retina/4K.
  double traceScale = 1.0;
  const bool nativeExport = options.exportOneSpp;
  const double totalPx = static_cast<double>(width) * static_cast<double>(height);
  const double nativeLimitPx = nativeExport ? 2200000.0 : 1100000.0;
  const double targetTracePx = nativeExport ? 2100000.0 : ((scene.where.size() > 800u) ? 1000000.0 : 1150000.0);
  if (const char* envScale = std::getenv("BM_RTPT_SCALE")) {
    const double s = std::atof(envScale);
    if (s >= 0.30 && s <= 1.0) traceScale = s;
  } else if (nativeExport && options.exportFullTrace) {
    traceScale = 1.0;  // the movie's Full tracing: every output pixel traced, no upscale
  } else if (totalPx > nativeLimitPx) {
    traceScale = std::clamp(std::sqrt(targetTracePx / totalPx), 0.38, 1.0);
  }
  int traceW = width, traceH = height;
  if (traceScale < 0.995) {
    traceW = std::clamp(static_cast<int>(std::lround(width * traceScale) + 1) & ~1, std::min(64, width), width);
    traceH = std::clamp(static_cast<int>(std::lround(height * traceScale) + 1) & ~1, std::min(64, height), height);
  }
  const bool taauActive = (traceW < width || traceH < height);

  // Allocate/resize GPU targets lazily (trace buffers at traceW x traceH, TAA output at full width x height).
  if (rtptW != width || rtptH != height || rtptTraceW != traceW || rtptTraceH != traceH || !rtptDepth || !rtptSharcAccum) {
    auto mkTex = [&](int tw, int th, MTLPixelFormat fmt, MTLTextureUsage usage) {
      MTLTextureDescriptor* d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:fmt
                                                                                   width:static_cast<NSUInteger>(tw)
                                                                                  height:static_cast<NSUInteger>(th)
                                                                               mipmapped:NO];
      d.usage = usage;
      d.storageMode = MTLStorageModePrivate;
      return [dev newTextureWithDescriptor:d];
    };
    const MTLTextureUsage gbufUsage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
    const MTLTextureUsage gbufRwUsage = gbufUsage | MTLTextureUsageShaderWrite;  // position and normals: put on the traced surface
    const MTLTextureUsage rwUsage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
    rtptDepth = mkTex(traceW, traceH, MTLPixelFormatDepth32Float, MTLTextureUsageRenderTarget);
    {
      auto mkMsaa = [&](MTLPixelFormat fmt, MTLTextureUsage usage, MTLStorageMode storage) {
        MTLTextureDescriptor* d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:fmt
                                                                                     width:static_cast<NSUInteger>(width)
                                                                                    height:static_cast<NSUInteger>(height)
                                                                                 mipmapped:NO];
        d.textureType = MTLTextureType2DMultisample;
        d.sampleCount = 4;
        d.usage = usage;
        d.storageMode = storage;
        return [dev newTextureWithDescriptor:d];
      };
      const MTLStorageMode tileMode = [dev supportsFamily:MTLGPUFamilyApple1] ? MTLStorageModeMemoryless : MTLStorageModePrivate;
      rtptMsaaId = mkMsaa(MTLPixelFormatRG32Uint, gbufUsage, MTLStorageModePrivate);
      rtptMsaaDepth = mkMsaa(MTLPixelFormatDepth32Float, MTLTextureUsageRenderTarget, tileMode);
    }
    for (int i = 0; i < 2; i++) {
      rtptPosId[i] = mkTex(traceW, traceH, MTLPixelFormatRGBA32Float, gbufRwUsage);
      rtptNorm[i] = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, gbufRwUsage);
      rtptDi[i] = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
      rtptDiffHist[i] = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
      rtptSpecHist[i] = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
      rtptMoments[i] = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
      rtptHLen[i] = mkTex(traceW, traceH, MTLPixelFormatRG16Float, rwUsage);
      rtptTaa[i] = mkTex(width, height, MTLPixelFormatRGBA16Float, rwUsage);  // stochastic-rounded writes: rtptTaaStore
    }
    rtptMat = mkTex(traceW, traceH, MTLPixelFormatRGBA8Unorm, gbufUsage);
    rtptMotion = mkTex(traceW, traceH, MTLPixelFormatRG16Float, gbufUsage);
    rtptGiQuarter = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);  // full size: the per-pixel GI mode uses all of it
    rtptDiffRaw = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
    rtptSpecRaw = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
    rtptDiffPing = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
    rtptSpecPing = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
    rtptDiffPong = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
    rtptSpecPong = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
    rtptVisPing = mkTex(traceW, traceH, MTLPixelFormatRG16Float, rwUsage);
    rtptVisPong = mkTex(traceW, traceH, MTLPixelFormatRG16Float, rwUsage);
    const int deltaDiv = (traceW > 640 || traceH > 640) ? 3 : 2;
    const int deltaW = std::max(1, (traceW + deltaDiv - 1) / deltaDiv);
    const int deltaH = std::max(1, (traceH + deltaDiv - 1) / deltaDiv);
    rtptFloorDeltaHalf[0] = mkTex(deltaW, deltaH, MTLPixelFormatRGBA16Float, rwUsage);
    rtptFloorDeltaHalf[1] = mkTex(deltaW, deltaH, MTLPixelFormatRGBA16Float, rwUsage);
    if (!rtptFloorPlateInner) {
      rtptFloorPlateInner = mkTex(640, 640, MTLPixelFormatRGBA16Float, rwUsage);
      rtptFloorPlateInnerTmp = mkTex(640, 640, MTLPixelFormatRGBA16Float, rwUsage);
      rtptFloorPlateInnerFilt = mkTex(640, 640, MTLPixelFormatRGBA16Float, rwUsage);
      rtptFloorPlateOuter = mkTex(256, 256, MTLPixelFormatRGBA16Float, rwUsage);
      rtptFloorPlateOuterTmp = mkTex(256, 256, MTLPixelFormatRGBA16Float, rwUsage);
      rtptFloorPlateOuterFilt = mkTex(256, 256, MTLPixelFormatRGBA16Float, rwUsage);
      rtptFloorPlateStageInner = mkTex(640, 640, MTLPixelFormatRG16Float, rwUsage);
      rtptFloorPlateStageOuter = mkTex(256, 256, MTLPixelFormatRG16Float, rwUsage);
      rtptFloorPlateValid = false;
    }

    const NSUInteger tilesX = static_cast<NSUInteger>((traceW + 7) / 8);
    const NSUInteger tilesY = static_cast<NSUInteger>((traceH + 7) / 8);
    const NSUInteger tileBytes = std::max<NSUInteger>(tilesX * tilesY * sizeof(uint32_t), 16);
    // Glass queue holds one coordinate per eligible pixel; no fixed-size truncation.
    if (rtptGlassConfig().pack && (traceW <= 0 || traceH <= 0 || traceW > 65535 || traceH > 65535))
      return allocFailed("packed glass queue cannot address this trace size (set BM_RTPT_GLASS_PACK=0)");
    const NSUInteger glassBytes = rtptGlassConfig().pack
        ? std::max<NSUInteger>(static_cast<NSUInteger>(traceW) * static_cast<NSUInteger>(traceH) * sizeof(uint32_t), 16)
        : tileBytes;
    rtptGlassTiles = [dev newBufferWithLength:glassBytes options:MTLResourceStorageModePrivate];
    if (!rtptGlassTiles) return allocFailed("glass queue allocation failed (BM_RTPT_GLASS_PACK=0 uses less memory)");
    rtptOpaqueTiles = [dev newBufferWithLength:tileBytes options:MTLResourceStorageModePrivate];
    rtptFloorTiles = [dev newBufferWithLength:tileBytes options:MTLResourceStorageModePrivate];
    rtptSpecTiles = [dev newBufferWithLength:tileBytes options:MTLResourceStorageModePrivate];
    if (!rtptTileIndirect) {
      const uint32_t initArgs[20] = {
          0u, 1u, 1u, 0u,  // offset  0: glassTiles
          0u, 1u, 1u, 0u,  // offset 16: opaqueTiles
          0u, 1u, 1u, 0u,  // offset 32: floorTiles
          0u, 1u, 1u, 0u,  // offset 48: specTiles
          0u, 1u, 1u, 0u,  // offset 64: packed diffuse GI groups
      };
      rtptTileIndirectZero = [dev newBufferWithBytes:initArgs length:sizeof(initArgs) options:MTLResourceStorageModeShared];
      rtptTileIndirect = [dev newBufferWithLength:sizeof(initArgs) options:MTLResourceStorageModePrivate];
    }

    if (!rtptSharcAccum || !rtptSurfAccum) {
      if (!rtptSharcAccum) {
        rtptSharcAccum = [dev newBufferWithLength:kRtptSharcCap * sizeof(RtptSharcAccumGpu) options:MTLResourceStorageModePrivate];
        rtptSharcResolved = [dev newBufferWithLength:kRtptSharcCap * sizeof(RtptSharcResolvedGpu) options:MTLResourceStorageModePrivate];
      }
      if (!rtptSurfAccum) {
        rtptSurfAccum = [dev newBufferWithLength:kRtptSurfCap * sizeof(RtptSurfAccumGpu) options:MTLResourceStorageModePrivate];
        rtptSurfResolved = [dev newBufferWithLength:kRtptSurfCap * sizeof(RtptSurfResolvedGpu) options:MTLResourceStorageModePrivate];
        rtptSurfCacheValid = false;
      }
      if (rtptCoreConfig().init) {
        rtptSharcInitPending = true;
        rtptSurfCacheValid = false;
      } else {
      id<MTLCommandBuffer> initCmd = [device->queue commandBuffer];
      id<MTLBlitCommandEncoder> blit = [initCmd blitCommandEncoder];
      [blit fillBuffer:rtptSharcAccum range:NSMakeRange(0, rtptSharcAccum.length) value:0];
      [blit fillBuffer:rtptSharcResolved range:NSMakeRange(0, rtptSharcResolved.length) value:0];
      [blit fillBuffer:rtptSurfAccum range:NSMakeRange(0, rtptSurfAccum.length) value:0];
      [blit fillBuffer:rtptSurfResolved range:NSMakeRange(0, rtptSurfResolved.length) value:0];
      [blit endEncoding];
      [initCmd commit];
      [initCmd waitUntilCompleted];
      }
    }
    // A nil target would fault in an encoder; leave rtptW unset so the next frame allocates again.
    for (int i = 0; i < 2; i++)
      if (!rtptPosId[i] || !rtptNorm[i] || !rtptDi[i] || !rtptDiffHist[i] || !rtptSpecHist[i] || !rtptMoments[i] || !rtptHLen[i] || !rtptTaa[i])
        return allocFailed("render target allocation failed");
    if (!rtptDepth || !rtptMat || !rtptMotion || !rtptOpaqueTiles || !rtptFloorTiles || !rtptSpecTiles || !rtptSharcAccum || !rtptSurfAccum)
      return allocFailed("buffer allocation failed");
    rtptW = width;
    rtptH = height;
    rtptTraceW = traceW;
    rtptTraceH = traceH;
    rtptHasHistory = false;
    rtptStillFrames = 0;
  }

  // Cull visible instances (reusing standard frustum + LOD culling so picking stays exact).
  cullInto(inView, scene, parts, camera, traceH, options.forceDetail, options.cull, false);
  auto& list = nextList;
  auto& seen = nextSeen;
  list.clear();
  seen.clear();
  auto add = [&](std::vector<Batch>& into, uint32_t g, Detail d, const std::vector<uint32_t>& instances, bool top = false) {
    const Group& group = scene.groups[g];
    for (int mirrored = 0; mirrored < 2; mirrored++) {
      const uint32_t first = static_cast<uint32_t>(list.size());
      for (uint32_t i : instances)
        if (((group.instances[i].flags & kMirrored) != 0) == (mirrored != 0)) list.push_back(i);
      if (list.size() > first) into.push_back({g, d, mirrored != 0, first, static_cast<uint32_t>(list.size()) - first, top});
    }
  };
  for (uint32_t g = 0; g < scene.groups.size(); g++) {
    for (int d = 0; d < 2; d++) {
      add(seen, g, static_cast<Detail>(d), inView[g].above[d], true);
      add(seen, g, static_cast<Detail>(d), inView[g].below[d]);
    }
    add(seen, g, diag.noBox ? Detail::Low : Detail::Box, inView[g].byDetail[2]);  // diagnostic: no boxes
    stats.culled += inView[g].culled;
  }

  bool hasPlaceholders = false;
  for (const Group& g : scene.groups) {
    if (g.placeholder && !g.instances.empty()) {
      hasPlaceholders = true;
      break;
    }
  }
  bool glassInView = false;
  for (const Batch& batch : seen) {
    const Group& group = scene.groups[batch.group];
    if (group.placeholder || (group.material.transparent() && !options.clay)) {
      glassInView = true;
      break;
    }
  }

  // Selected pieces for the editor's blue outline.
  std::vector<Batch> selected;
  for (const Batch& batch : seen) {
    const Group& group = scene.groups[batch.group];
    const uint32_t first = static_cast<uint32_t>(list.size());
    for (uint32_t k = 0; k < batch.count; k++) {
      const uint32_t i = list[batch.first + k];
      if (group.instances[i].flags & kSelected) list.push_back(i);
    }
    if (list.size() > first) selected.push_back({batch.group, batch.detail, batch.mirrored, first, static_cast<uint32_t>(list.size()) - first, batch.top});
  }

  // Detect look/camera/scene stability for seamless unbiased progressive convergence.
  const bool lookChanged = (rtptLastFloor != options.floor) || (rtptLastLightsFollow != options.lightsFollowCamera) ||
                           (rtptLastClay != options.clay) || (rtptLastBg[0] != options.background[0]) ||
                           (rtptLastBg[1] != options.background[1]) || (rtptLastBg[2] != options.background[2]);
  const bool geoMoved = (rtptLastChange != lastChange);
  const bool camSame = rtptHasHistory && sameRtptCamera(camera, rtptLastCamera);
  if (lookChanged) {
    rtptHasHistory = false;
    rtptStillFrames = 0;
  }
  if (camSame && !geoMoved && !lookChanged && rtptHasHistory) {
    rtptStillFrames++;
  } else {
    rtptStillFrames = 1;
  }
  rtptLastCamera = camera;
  rtptLastFloor = options.floor;
  rtptLastLightsFollow = options.lightsFollowCamera;
  rtptLastClay = options.clay;
  std::copy(std::begin(options.background), std::end(options.background), std::begin(rtptLastBg));

  const auto coreWaitStart = std::chrono::steady_clock::now();
  dispatch_semaphore_wait(inFlight, DISPATCH_TIME_FOREVER);
  const double coreWaitMs = std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-coreWaitStart).count();
  frame++;
  const int slot = static_cast<int>(frame % 3);
  flush(slot);

  // Maintain triple-buffered per-piece transforms & hardware TLAS instance masks:
  //   0x01 = active mover (flying/translating/rotating piece)
  //   0x02 = settled piece (baked into World-Space Floor Plate P)
  //   0x04 = newly seated piece (absorbing into P on this frame, then becomes 0x02 next frame)
  const uint32_t pieceCount = static_cast<uint32_t>(scene.where.size());
  bool bigSceneJump = false;
  bm::Box movedBox, moverBox, seatBox, liftedBox, settledBox;
  std::vector<uint32_t> seatPieces;
  std::vector<LiftedPrevInstance> liftedPrev;
  if (pieceCount > 0 && rtptPoseCapacity < pieceCount) {
    rtptPoseCapacity = std::max<uint32_t>(pieceCount, 64u);
    for (int i = 0; i < 3; i++) {
      rtptPoses[i] = [dev newBufferWithLength:rtptPoseCapacity * sizeof(RtptPrevPoseGpu) options:MTLResourceStorageModeShared];
    }
    rtptHasPrevPose = false;
    rtptPrevPoseSlot = -1;
    rtptPieceMask.clear();
    rtptFloorPlateValid = false;
    bigSceneJump = geoMoved;
  }
  bool hadActiveMoverOrSeat = false;
  for (uint8_t m : rtptPieceMask) {
    if (m == 0x01u || m == 0x04u) {
      hadActiveMoverOrSeat = true;
      break;
    }
  }
  const bool updatePoses = (pieceCount > 0) && (geoMoved || !rtptHasPrevPose || hadActiveMoverOrSeat || rtptPieceMask.size() != pieceCount);
  const int curPoseSlot = updatePoses ? ((rtptPrevPoseSlot + 1) % 3) : std::max(0, rtptPrevPoseSlot);
  bool maskChanged = false;
  if (updatePoses && rtptPoses[curPoseSlot]) {
    const bool hadPrev = rtptHasPrevPose && rtptPrevPoseSlot >= 0 && rtptPrevPoseCount == pieceCount &&
                         rtptPrevVisible.size() == pieceCount && rtptPieceMask.size() == pieceCount;
    if (geoMoved && rtptHasPrevPose && !hadPrev) bigSceneJump = true;
    const auto* prevOut = hadPrev ? static_cast<const RtptPrevPoseGpu*>(rtptPoses[rtptPrevPoseSlot].contents) : nullptr;
    auto* curOut = static_cast<RtptPrevPoseGpu*>(rtptPoses[curPoseSlot].contents);
    if (rtptPrevVisible.size() != pieceCount) rtptPrevVisible.assign(pieceCount, 2u);
    if (rtptPieceMask.size() != pieceCount) {
      rtptPieceMask.assign(pieceCount, 0x02u);
      maskChanged = true;
    }
    auto mergePoseInto = [&](bm::Box& dst, const simd_float4& r0, const simd_float4& r1, const simd_float4& r2, const bm::Box& partBounds) {
      if (partBounds.empty()) return;
      const bm::Vec3 c = (partBounds.min + partBounds.max) * 0.5;
      const bm::Vec3 h = (partBounds.max - partBounds.min) * 0.5;
      const bm::Vec3 at{r0.x * c.x + r0.y * c.y + r0.z * c.z + r0.w,
                        r1.x * c.x + r1.y * c.y + r1.z * c.z + r1.w,
                        r2.x * c.x + r2.y * c.y + r2.z * c.z + r2.w};
      const bm::Vec3 half{std::abs(r0.x) * h.x + std::abs(r0.y) * h.y + std::abs(r0.z) * h.z,
                          std::abs(r1.x) * h.x + std::abs(r1.y) * h.y + std::abs(r1.z) * h.z,
                          std::abs(r2.x) * h.x + std::abs(r2.y) * h.y + std::abs(r2.z) * h.z};
      dst.merge(bm::Box{at - half, at + half});
    };
    uint32_t movedCount = 0u, hiddenChangedCount = 0u, teleportCount = 0u;
    for (size_t gi = 0; gi < scene.groups.size(); gi++) {
      const Group& g = scene.groups[gi];
      const bm::Box& partBounds = (gi < parts.size()) ? parts[gi].bounds : bm::Box{};
      for (const Instance& in : g.instances) {
        if (in.piece < rtptPoseCapacity) {
          const simd_float4 r0 = simd_make_float4(in.model[0], in.model[1], in.model[2], in.model[3]);
          const simd_float4 r1 = simd_make_float4(in.model[4], in.model[5], in.model[6], in.model[7]);
          const simd_float4 r2 = simd_make_float4(in.model[8], in.model[9], in.model[10], in.model[11]);
          curOut[in.piece].r0 = r0;
          curOut[in.piece].r1 = r1;
          curOut[in.piece].r2 = r2;
          const uint8_t visNow = (in.flags & kNotShown) ? 0u : 1u;
          const uint8_t prevMask = rtptPieceMask[in.piece];
          uint8_t nextMask = 0x02u;
          if (hadPrev) {
            const uint8_t visPrev = rtptPrevVisible[in.piece];
            const RtptPrevPoseGpu& pr = prevOut[in.piece];
            if (visNow != visPrev) {
              hiddenChangedCount++;
              if (visPrev != 0u) {
                mergePoseInto(movedBox, pr.r0, pr.r1, pr.r2, partBounds);
                if (prevMask == 0x02u || prevMask == 0x04u) {
                  mergePoseInto(liftedBox, pr.r0, pr.r1, pr.r2, partBounds);
                  liftedPrev.push_back({g.placeholder ? kPlaceholderPart : g.part,
                                        {pr.r0.x, pr.r0.y, pr.r0.z, pr.r0.w, pr.r1.x, pr.r1.y, pr.r1.z, pr.r1.w,
                                         pr.r2.x, pr.r2.y, pr.r2.z, pr.r2.w}});
                }
              }
              if (visNow != 0u) {
                mergePoseInto(movedBox, r0, r1, r2, partBounds);
                // Newly appeared visible piece: absorb immediately via seating mask 0x04.
                nextMask = 0x04u;
                mergePoseInto(seatBox, r0, r1, r2, partBounds);
                seatPieces.push_back(in.piece);
              } else {
                nextMask = 0x02u;
              }
            } else if (visNow != 0u) {
              const float dx = r0.w - pr.r0.w, dy = r1.w - pr.r1.w, dz = r2.w - pr.r2.w;
              const float dPos2 = dx * dx + dy * dy + dz * dz;
              const bool poseChanged = (dPos2 > 1e-6f || simd_length_squared(r0.xyz - pr.r0.xyz) > 1e-6f ||
                                        simd_length_squared(r1.xyz - pr.r1.xyz) > 1e-6f || simd_length_squared(r2.xyz - pr.r2.xyz) > 1e-6f);
              if (poseChanged) {
                if (dPos2 > 32400.0f) teleportCount++;
                movedCount++;
                mergePoseInto(movedBox, pr.r0, pr.r1, pr.r2, partBounds);
                mergePoseInto(movedBox, r0, r1, r2, partBounds);
                if (prevMask == 0x02u || prevMask == 0x04u) {
                  mergePoseInto(liftedBox, pr.r0, pr.r1, pr.r2, partBounds);
                  liftedPrev.push_back({g.placeholder ? kPlaceholderPart : g.part,
                                        {pr.r0.x, pr.r0.y, pr.r0.z, pr.r0.w, pr.r1.x, pr.r1.y, pr.r1.z, pr.r1.w,
                                         pr.r2.x, pr.r2.y, pr.r2.z, pr.r2.w}});
                }
                nextMask = 0x01u;
                mergePoseInto(moverBox, r0, r1, r2, partBounds);
              } else if (prevMask == 0x01u) {
                // Piece was flying last frame and stopped at its seat this frame!
                nextMask = 0x04u;
                mergePoseInto(seatBox, r0, r1, r2, partBounds);
                seatPieces.push_back(in.piece);
              } else {
                nextMask = 0x02u;
              }
            }
          }
          if (visNow != 0u && nextMask != 0x01u) mergePoseInto(settledBox, r0, r1, r2, partBounds);
          if (nextMask != prevMask) maskChanged = true;
          rtptPieceMask[in.piece] = nextMask;
          rtptPrevVisible[in.piece] = visNow;
        }
      }
    }
    rtptPrevPoseCount = pieceCount;
    if (geoMoved && hadPrev &&
        (hiddenChangedCount > 12u || teleportCount > 12u || movedCount > 48u ||
         (movedCount + hiddenChangedCount) * 3u >= std::max<uint32_t>(pieceCount, 1u))) {
      bigSceneJump = true;
    }
  }
  if (bigSceneJump || lookChanged) {
    rtptHasHistory = false;
    rtptStillFrames = 1;
    rtptFloorPlateValid = false;
    if (!rtptPieceMask.empty()) {
      std::fill(rtptPieceMask.begin(), rtptPieceMask.end(), 0x02u);
      maskChanged = true;
    }
    moverBox = {};
    seatBox = {};
    seatPieces.clear();
    liftedBox = {};
    liftedPrev.clear();
    rtptPrebake = {};
  }
  if (!liftedBox.empty() && rtptPrebake.active) {
    const double dx = std::max({0.0, liftedBox.min.x - rtptPrebake.box.max.x, rtptPrebake.box.min.x - liftedBox.max.x});
    const double dz = std::max({0.0, liftedBox.min.z - rtptPrebake.box.max.z, rtptPrebake.box.min.z - liftedBox.max.z});
    if (dx < 100.0 && dz < 100.0) rtptPrebake = {};
  }
  if (!seatPieces.empty()) {
    std::sort(seatPieces.begin(), seatPieces.end());
    seatPieces.erase(std::unique(seatPieces.begin(), seatPieces.end()), seatPieces.end());
  }
  std::vector<LiftedPrevInstance> prebakeInsts;
  const bool wantPrebakeStep = !nativeExport && options.floor && !hasPlaceholders && rtptPrebake.active &&
                               rtptPrebake.phaseDone < 4 && seatBox.empty() && liftedBox.empty() &&
                               rtptFloorPlateValid && !bigSceneJump && !lookChanged;
  if (wantPrebakeStep) {
    prebakeInsts.reserve(rtptPrebake.instances.size());
    for (const auto& entry : rtptPrebake.instances) {
      LiftedPrevInstance inst;
      inst.part = entry.first;
      std::copy(entry.second.begin(), entry.second.end(), inst.model);
      prebakeInsts.push_back(std::move(inst));
    }
  }
  id<MTLBuffer> prevPoseBuf = (rtptHasPrevPose && rtptPrevPoseSlot >= 0) ? rtptPoses[rtptPrevPoseSlot] : rtptPoses[curPoseSlot];

  // Create command buffer early and encode ring-buffered fast TLAS update directly into it
  // (zero separate command buffer, zero waitUntilCompleted CPU stall, zero per-frame Metal allocs).
  id<MTLCommandBuffer> commands = [device->queue commandBuffer];
  // An overlapped glass pass of the previous frame still reads this frame's targets (rtptMat, the glass tile list, the
  // tile counters reset below): nothing of this frame may start before it ends.
  if (glassEvent && glassLastDone) [commands encodeWaitForEvent:glassEvent value:glassLastDone];
  PathScene::Impl& ps = ptScene->impl();
  if (sceneChanged || maskChanged || !liftedPrev.empty() || !prebakeInsts.empty()) {
    ps.prepareInto(scene, *meshes, commands, slot, true, &rtptPieceMask,
                   liftedPrev.empty() ? nullptr : &liftedPrev,
                   prebakeInsts.empty() ? nullptr : &prebakeInsts);
    ptSceneRevision = lastChange;
  }

  // Stage 3: On active interactive playback/orbit frames and 1-SPP Live Path Traced movie export
  // (plus 4-frame inter-flight pause hysteresis so 1-3 frame pauses never jolt Halton jitter back on),
  // disable Halton jitter (jx=jy=0) and use full-display-res 4x MSAA analytic coverage instead.
  const bool msaaActive = nativeExport || (rtptStillFrames <= 4u);
  const uint32_t jitterPeriod = taauActive ? 32u : 16u;
  const uint32_t jitterIdx = (rtptFrameIdx % jitterPeriod) + 1u;
  const float jx = (msaaActive || (rtptFrameIdx == 0u && !rtptHasHistory)) ? 0.0f : (halton(jitterIdx, 2u) - 0.5f);
  const float jy = (msaaActive || (rtptFrameIdx == 0u && !rtptHasHistory)) ? 0.0f : (halton(jitterIdx, 3u) - 0.5f);

  const Mat4 view = viewMatrix(camera, scene.origin);
  const Mat4 proj = projectionMatrix(camera);
  Mat4 projJittered = proj;
  const float dxNdc = (2.0f * jx) / static_cast<float>(traceW);
  const float dyNdc = (-2.0f * jy) / static_cast<float>(traceH);
  if (camera.orthoHalfHeight > 0) {
    projJittered.m[12] += dxNdc;
    projJittered.m[13] += dyNdc;
  } else {
    projJittered.m[8] -= dxNdc;
    projJittered.m[9] -= dyNdc;
  }
  const simd_float4x4 vpUnjittered = simdFrom(multiply(proj, view));
  const simd_float4x4 vpJittered = simdFrom(multiply(projJittered, view));

  bm::Vec3 right, up, forward;
  rtptCameraBasis(camera, right, up, forward);
  const LightRig rig = studioLights(camera, options.lightsFollowCamera);
  const bm::Box& b = scene.bounds;
  bm::Box fitted = liveBounds;
  fitted.merge(scene.bounds);
  const double restDiagonal = b.empty() ? 100.0 : std::max(10.0, length(b.max - b.min));
  const double diagonal = fitted.empty() ? restDiagonal : std::max(restDiagonal, length(fitted.max - fitted.min));
  const bm::Vec3 middle = b.empty() ? scene.origin : (b.min + b.max) * 0.5;
  const double floorY = (b.empty() ? 0.0 : b.max.y - scene.origin.y) + kFloorLift;
  const double restModelH = b.empty() ? 40.0 : std::max(1.0, floorY - (b.min.y - scene.origin.y));
  // Keep SHaRC base cell strictly constant from rest scene.bounds (NEVER from moving liveBounds!)
  // so flying bricks never shift world-space cell boundaries and thrash the entire SHaRC cache!
  const float sharcBase = std::clamp(static_cast<float>(restDiagonal / 96.0), 2.5f, 10.0f);
  const float surfBase = std::clamp(static_cast<float>(restDiagonal / 110.0), 1.8f, 4.5f);

  RtptUniformsGpu ru{};
  ru.viewProjJittered = vpJittered;
  ru.viewProjUnjittered = vpUnjittered;
  ru.prevViewProj = rtptHasHistory ? rtptPrevViewProj : vpUnjittered;
  const double camAspect = (camera.aspect > 1e-6 && std::isfinite(camera.aspect))
                               ? camera.aspect
                               : static_cast<double>(width) / height;
  ru.eye = rtptF4(camera.eye - scene.origin, std::tan(camera.fovY / 2));
  ru.right = rtptF4(right, camAspect);
  ru.up = rtptF4(up, camera.orthoHalfHeight);
  ru.forward = rtptF4(forward, camera.near);
  const bool noLights = diag.noLights;
  for (int i = 0; i < 4; i++) {
    ru.lights[i] = rtptF4(rig.toward[i], noLights ? 0.0f : rig.strength[i] * (i == 0 ? 1.0f : kPathFillShare));
  }
  const double cosR = std::sqrt(1.0 - kRigSinSquared);
  ru.rig = simd_make_float4(kWorldStrength, kRigSinSquared, static_cast<float>(cosR), 1.0f);
  ru.background = simd_make_float4(options.background[0], options.background[1], options.background[2], kFloorSkyPower);
  ru.floorPlane = simd_make_float4(static_cast<float>(floorY), options.floor ? 1.0f : 0.0f, kFloorKeyShare, static_cast<float>(std::max(kFloorExtent, 20.0) * diagonal));
  ru.floorCentre = simd_make_float4(static_cast<float>(middle.x - scene.origin.x), static_cast<float>(middle.z - scene.origin.z), static_cast<float>(restModelH), surfBase);
  const bm::Vec3 sMin = fitted.empty() ? bm::Vec3{-10, -10, -10} : (fitted.min - scene.origin - bm::Vec3{1, 1, 1});
  const bm::Vec3 sMax = fitted.empty() ? bm::Vec3{10, 10, 10} : (fitted.max - scene.origin + bm::Vec3{1, 1, 1});
  const uint32_t maxSamples = static_cast<uint32_t>(std::max(1, options.pathMaxSamples));
  const bool instantOneSpp = (!rtptHasHistory) || nativeExport;
  const bool camStill = camSame && rtptHasHistory && !lookChanged && !bigSceneJump;
  const bool giChecker = (rtptHasHistory && !geoMoved && !nativeExport);
  const bool hasMovedBox = geoMoved && !bigSceneJump && !movedBox.empty();
  const bool fullDynamic = geoMoved && (!hasMovedBox || bigSceneJump);

  // Floor source: the Dual-Tier World-Space Floor Plate (+ Mover Delta during playback) is used across
  // still, orbiting, zooming, and lights-follow-camera frames alike!
  // Because `skyVis` and `covered` are 100% invariant to light-rig rotation, turning `lightsFollowCamera`
  // keeps the converged 128-SPP `skyVis` untouched and updates only `lightsVis` (`mode = 3`) in world space.
  bool lightsChanged = false;
  double minCosRig = 1.0;
  if (rtptFloorPlateValid) {
    for (int i = 0; i < 4; i++) {
      const double c = bm::dot(rig.toward[i], rtptPlateLights[i]);
      minCosRig = std::min(minCosRig, c);
      if (c < 0.99995) lightsChanged = true;
    }
  }
  // Lights-follow turns the rig only with the camera's heading: a zoom or pan leaves every light in place.
  bool rigTurning = false;
  for (int i = 0; i < 4; i++) rigTurning = rigTurning || bm::dot(rig.toward[i], rtptLastRig[i]) < 0.99995;
  for (int i = 0; i < 4; i++) rtptLastRig[i] = rig.toward[i];
  const bool lightsRotated = lightsChanged || (options.lightsFollowCamera && rigTurning);
  const bool useScreenFloor = false;

  ru.sceneMin = rtptF4(sMin, sharcBase);
  ru.sceneMax = rtptF4(sMax, (lookChanged || bigSceneJump) ? 0.35f : (lightsRotated ? 0.45f : (geoMoved ? 0.90f : 1.0f)));
  ru.glass = simd_make_float4(kGlassIor, kGlassAbsorption, kGlassAbsorption / kPathGlassWall, kFloorThroughGlass);
  ru.jitter = simd_make_float4(jx, jy, rtptPrevJitter[0], rtptPrevJitter[1]);
  const simd_float3 accent = simd_make_float3(linearFromSrgb(kSelectionRgb[0]), linearFromSrgb(kSelectionRgb[1]), linearFromSrgb(kSelectionRgb[2]));
  ru.selection = simd_make_float4(accent.x, accent.y, accent.z, selected.empty() ? 0.0f : kSelectionWidth);
  ru.size = simd_make_uint4(static_cast<uint32_t>(traceW), static_cast<uint32_t>(traceH), rtptFrameIdx, rtptStillFrames);
  ru.flags = simd_make_uint4(ps.instances != nil ? 1u : 0u, rtptHasHistory ? 1u : 0u, geoMoved ? 1u : 0u, hasPlaceholders ? 1u : 0u);
  // BM_RTPT_GIFULL: one GI ray per pixel, no upsample (opt-in). Closer to PT1024 on dense models (the quarter pass
  // loses stud-scale bounce light at 540p) but 4x the GI rays and noisier per pixel: rejected as the default.
  const bool giFull = diag.giFull;
  const bool orbitLock = options.orbitHistoryLock || diag.orbitLock;
  const uint32_t modeBits = (options.clay ? kRtptModeClay : 0u) | (instantOneSpp ? kRtptModeInstantOneSpp : 0u) |
                            (giChecker ? kRtptModeGiChecker : 0u) | (camStill ? kRtptModeCamStill : 0u) |
                            (fullDynamic ? kRtptModeFullDynamic : 0u) | (msaaActive ? kRtptModeMsaa : 0u) |
                            (useScreenFloor ? kRtptModeScreenFloor : 0u) | (lightsRotated ? kRtptModeLightsRotated : 0u) |
                            (nativeExport ? kRtptModeMovie : 0u) | diag.modeBits | (giFull ? kRtptModeGiFull : 0u) |
                            (orbitLock ? kRtptModeOrbitLock : 0u);
  ru.params = simd_make_uint4(maxSamples, 1u, (geoMoved && rtptHasHistory && rtptHasPrevPose && prevPoseBuf != nil) ? 1u : 0u, pieceCount);
  ru.outSize = simd_make_uint4(static_cast<uint32_t>(width), static_cast<uint32_t>(height), taauActive ? 1u : 0u, modeBits);
  ru.movedMin = hasMovedBox ? rtptF4(movedBox.min, 1.0) : simd_make_float4(0.0f, 0.0f, 0.0f, 0.0f);
  ru.movedMax = hasMovedBox ? rtptF4(movedBox.max, 0.0) : simd_make_float4(0.0f, 0.0f, 0.0f, 0.0f);

  bool plateFullReset = !rtptFloorPlateValid || lookChanged || bigSceneJump ||
                        (std::abs(static_cast<float>(floorY) - rtptPlateFloorY) > 1e-3f);
  const bm::Vec3 restMinL = b.empty() ? bm::Vec3{-10, -10, -10} : (b.min - scene.origin - bm::Vec3{1, 1, 1});
  const bm::Vec3 restMaxL = b.empty() ? bm::Vec3{10, 10, 10} : (b.max - scene.origin + bm::Vec3{1, 1, 1});
  // Ensure all SETTLED bricks lie within the Inner Floor Plate (flying movers use screen-space deltaHalf and must NEVER reset the plate!).
  if (!plateFullReset && !settledBox.empty()) {
    const float sx0 = static_cast<float>(settledBox.min.x), sz0 = static_cast<float>(settledBox.min.z);
    const float sx1 = static_cast<float>(settledBox.max.x), sz1 = static_cast<float>(settledBox.max.z);
    if (sx0 < rtptPlateInnerMin[0] + 2.0f || sx1 > rtptPlateInnerMax[0] - 2.0f ||
        sz0 < rtptPlateInnerMin[1] + 2.0f || sz1 > rtptPlateInnerMax[1] - 2.0f) {
      plateFullReset = true;
    }
  }
  const bool plateLightsUpdate = !plateFullReset && lightsChanged;
  uint32_t lightsRetentionEnc = 0u;
  if (plateLightsUpdate) {
    const float turnRad = static_cast<float>(std::acos(std::clamp(minCosRig, -1.0, 1.0)));
    const float retention = std::clamp(1.0f - turnRad / 0.28f, 0.0f, 0.72f);
    lightsRetentionEnc = static_cast<uint32_t>(std::lround(retention * 1024.0f));
    for (int i = 0; i < 4; i++) rtptPlateLights[i] = rig.toward[i];
    rtptPlateRefineLeft = std::max(rtptPlateRefineLeft, 16u);
  }
  const float plateReach = std::clamp(static_cast<float>(restModelH * 3.2 + 40.0), 80.0f, std::max(static_cast<float>(restModelH * 3.8), 360.0f));
  if (useScreenFloor) {
    // Skip World-Space Floor Plate bake while using exact per-pixel screen-space floor!
    // Invalidate plate if scene geometry or lights changed so a future wide-shot playback rebakes cleanly.
    if (geoMoved || lightsRotated || bigSceneJump || lookChanged) {
      rtptFloorPlateValid = false;
      rtptPrebake = {};
    }
    plateFullReset = false;
  } else if (plateFullReset) {
    const float innerPad = std::clamp(static_cast<float>(restDiagonal * 0.16), 24.0f, 64.0f);
    const float ix0 = static_cast<float>(sMin.x) - innerPad;
    const float iz0 = static_cast<float>(sMin.z) - innerPad;
    const float ix1 = static_cast<float>(sMax.x) + innerPad;
    const float iz1 = static_cast<float>(sMax.z) + innerPad;
    // Keep square texels for uniform contact-crease resolution across X and Z.
    const float spanIn = std::max({ix1 - ix0, iz1 - iz0, 64.0f});
    const float cx = 0.5f * (ix0 + ix1), cz = 0.5f * (iz0 + iz1);
    rtptPlateInnerMin[0] = cx - 0.5f * spanIn;
    rtptPlateInnerMax[0] = cx + 0.5f * spanIn;
    rtptPlateInnerMin[1] = cz - 0.5f * spanIn;
    rtptPlateInnerMax[1] = cz + 0.5f * spanIn;
    const float spanOut = spanIn + 2.0f * plateReach;
    rtptPlateOuterMin[0] = cx - 0.5f * spanOut;
    rtptPlateOuterMax[0] = cx + 0.5f * spanOut;
    rtptPlateOuterMin[1] = cz - 0.5f * spanOut;
    rtptPlateOuterMax[1] = cz + 0.5f * spanOut;
    rtptPlateFloorY = static_cast<float>(floorY);
    for (int i = 0; i < 4; i++) rtptPlateLights[i] = rig.toward[i];
    rtptFloorPlateValid = true;
    rtptFloorPlateFrame = 0u;
    rtptPlateRefineLeft = kPlateRefineFrames;
    rtptPrebake = {};
    // Full plate bake includes all visible pieces (0x02 | 0x04 = 0x06), so no incremental absorb/dirty needed.
    seatBox = {};
    seatPieces.clear();
    liftedBox = {};
  }
  id<MTLAccelerationStructure> moverTlas = (!hasPlaceholders && ps.moverInstances) ? ps.moverInstances : ps.instances;
  id<MTLAccelerationStructure> seatTlas = (!hasPlaceholders && ps.seatInstances) ? ps.seatInstances : ps.instances;
  id<MTLAccelerationStructure> liftTlas = (!hasPlaceholders && ps.liftInstances) ? ps.liftInstances : ps.instances;
  const bool hasMovers = !moverBox.empty() && (hasPlaceholders ? (ps.instances != nil) : (ps.moverInstances != nil));
  const bool hasSeating = !seatBox.empty() && !plateFullReset && (hasPlaceholders ? (ps.instances != nil) : (ps.seatInstances != nil));
  const bool hasLifted = !liftedBox.empty() && !plateFullReset;
  const bool exactSeatDelta = hasSeating && !hasPlaceholders && (ps.seatInstances != nil);
  const bool exactLiftDelta = hasLifted && !hasPlaceholders && (ps.liftInstances != nil);
  if (hasSeating || hasLifted) rtptPlateRefineLeft = kPlateRefineFrames;
  const uint32_t settledMask = 0x06u;  // settled (0x02) + newly seated (0x04)
  ru.plateInner = simd_make_float4(rtptPlateInnerMin[0], rtptPlateInnerMin[1],
                                   1.0f / std::max(rtptPlateInnerMax[0] - rtptPlateInnerMin[0], 1e-3f),
                                   1.0f / std::max(rtptPlateInnerMax[1] - rtptPlateInnerMin[1], 1e-3f));
  ru.plateOuter = simd_make_float4(rtptPlateOuterMin[0], rtptPlateOuterMin[1],
                                   1.0f / std::max(rtptPlateOuterMax[0] - rtptPlateOuterMin[0], 1e-3f),
                                   1.0f / std::max(rtptPlateOuterMax[1] - rtptPlateOuterMin[1], 1e-3f));
  ru.moverMin = hasMovers ? rtptF4(moverBox.min, 1.0) : simd_make_float4(0.0f, 0.0f, 0.0f, 0.0f);
  ru.moverMax = hasMovers ? rtptF4(moverBox.max, plateFullReset ? 1.0 : 0.0) : simd_make_float4(0.0f, 0.0f, 0.0f, plateFullReset ? 1.0f : 0.0f);
  ru.dirtyMin = hasLifted ? rtptF4(liftedBox.min, 1.0) : simd_make_float4(0.0f, 0.0f, 0.0f, 0.0f);
  ru.dirtyMax = hasLifted ? rtptF4(liftedBox.max, hasSeating ? 1.0 : 0.0) : simd_make_float4(0.0f, 0.0f, 0.0f, hasSeating ? 1.0f : 0.0f);
  ru.seatMin = hasSeating ? rtptF4(seatBox.min, exactSeatDelta ? 1.0 : 0.0) : simd_make_float4(0.0f, 0.0f, 0.0f, 0.0f);
  ru.seatMax = hasSeating ? rtptF4(seatBox.max, exactLiftDelta ? 1.0 : 0.0) : simd_make_float4(0.0f, 0.0f, 0.0f, exactLiftDelta ? 1.0f : 0.0f);
  const bm::Vec3 setMinL = settledBox.empty() ? sMin : (settledBox.min - bm::Vec3{0.5, 0.5, 0.5});
  const bm::Vec3 setMaxL = settledBox.empty() ? sMax : (settledBox.max + bm::Vec3{0.5, 0.5, 0.5});
  ru.settledMin = rtptF4(setMinL, 0.0);
  ru.settledMax = rtptF4(setMaxL, 0.0);
  // Static rest scene bounds for settled-plate edgeFade (100% invariant to flying pieces & matches HEAD!).
  ru.restBoundsXZ = simd_make_float4(static_cast<float>(restMinL.x), static_cast<float>(restMinL.z),
                                     static_cast<float>(restMaxL.x), static_cast<float>(restMaxL.z));
  ru.plateParams = simd_make_uint4(640u, 256u, settledMask, rtptFloorPlateFrame);
  ru.plateRect = simd_make_uint4(0u, 0u, 0u, 0u);

  // Fill DrawUniforms and visible instance index buffer.
  const size_t batchCount = std::max<size_t>(1, seen.size());
  id<MTLBuffer> drawBuffer = drawUniforms.get(dev, frame, batchCount * sizeof(DrawUniforms));
  auto* du = static_cast<DrawUniforms*>(drawBuffer.contents);
  for (size_t i = 0; i < seen.size(); i++) {
    const Batch& batch = seen[i];
    const Group& group = scene.groups[batch.group];
    const Material& m = group.material;
    du[i].base = simd_make_float4(m.base[0], m.base[1], m.base[2], m.alpha);
    du[i].surface = simd_make_float4(m.roughness, m.metalness, m.clearcoat, group.placeholder ? 1.0f : 0.0f);
    du[i].edge = simd_make_float4(m.edge[0], m.edge[1], m.edge[2], kEdgeOpacity);
    if (options.clay && !group.placeholder) {
      du[i].base = simd_make_float4(0.56f, 0.58f, 0.6f, 1.0f);
      du[i].surface = simd_make_float4(0.57f, 0.0f, 0.1f, 0.0f);
    }
    du[i].flip = simd_make_float4(batch.mirrored ? -1.0f : 1.0f, batch.detail == Detail::Box ? 2.0f : 1.0f, 0.0f, 0.0f);
    du[i].sphere = simd_make_float4(0, 0, 0, 0);
  }
  id<MTLBuffer> visibleBuffer = visible.get(dev, frame, std::max<size_t>(1, list.size()) * sizeof(uint32_t));
  if (!list.empty()) std::memcpy(visibleBuffer.contents, list.data(), list.size() * sizeof(uint32_t));

  // Ping-pong indices for temporal textures.
  const int cur = static_cast<int>(rtptFrameIdx & 1u);
  const int prev = cur ^ 1;
  const MTLSize tg = MTLSizeMake(8, 8, 1);

  const bool profile = std::getenv("BM_RTPT_PROFILE") != nullptr;
  auto submitStage = [&](const char* label) {
    if (!profile) return;
    [commands commit];
    [commands waitUntilCompleted];
    const double ms = (commands.GPUEndTime - commands.GPUStartTime) * 1000.0;
    // BM_RTPT_PROFILE=all logs every frame (with the frame counter and still-frame count); anything else logs frame 15 only.
    static const bool profileAll = std::strcmp(std::getenv("BM_RTPT_PROFILE"), "all") == 0;
    if (profileAll) std::fprintf(stderr, "rtpt-prof f=%llu still=%u %-18s %6.2f ms\n", static_cast<unsigned long long>(frame), ru.size.w, label, ms);
    else if (rtptFrameIdx == 15u) std::fprintf(stderr, "rtpt-prof %-18s %6.2f ms\n", label, ms);
    commands = [device->queue commandBuffer];
  };

  // Reset indirect tile counters (and SHaRC / Surface Cache tables on look or scrub switches) in one tiny blit pass.
  // Keep Surface Cache alive across gentle camera-follow-light orbits so Stage 4 orbit GI/vis bridge stays warm!
  const bool surfReset = !rtptSurfCacheValid || lookChanged || bigSceneJump;
  if (surfReset) rtptSurfCacheValid = true;
  {
    id<MTLBlitCommandEncoder> blit = [commands blitCommandEncoder];
    [blit copyFromBuffer:rtptTileIndirectZero sourceOffset:0 toBuffer:rtptTileIndirect destinationOffset:0 size:rtptTileIndirectZero.length];
    if (lookChanged || bigSceneJump || rtptSharcInitPending) {
      rtptSharcInitPending = false;
      [blit fillBuffer:rtptSharcAccum range:NSMakeRange(0, rtptSharcAccum.length) value:0];
      [blit fillBuffer:rtptSharcResolved range:NSMakeRange(0, rtptSharcResolved.length) value:0];
    }
    if (surfReset) {
      [blit fillBuffer:rtptSurfAccum range:NSMakeRange(0, rtptSurfAccum.length) value:0];
      [blit fillBuffer:rtptSurfResolved range:NSMakeRange(0, rtptSurfResolved.length) value:0];
    }
    [blit endEncoding];
  }

  // ---- PASS 1: Rasterize Full-Resolution Primary G-Buffer + Motion Vectors ----
  {
    MTLRenderPassDescriptor* pass = [MTLRenderPassDescriptor new];
    pass.colorAttachments[0].texture = rtptPosId[cur];
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].clearColor = MTLClearColorMake(0, 0, 0, 0);
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    pass.colorAttachments[1].texture = rtptNorm[cur];
    pass.colorAttachments[1].loadAction = MTLLoadActionClear;
    pass.colorAttachments[1].clearColor = MTLClearColorMake(0, 0, 0, 0);
    pass.colorAttachments[1].storeAction = MTLStoreActionStore;
    pass.colorAttachments[2].texture = rtptMat;
    pass.colorAttachments[2].loadAction = MTLLoadActionClear;
    pass.colorAttachments[2].clearColor = MTLClearColorMake(0, 0, 0, 0);
    pass.colorAttachments[2].storeAction = MTLStoreActionStore;
    pass.colorAttachments[3].texture = rtptMotion;
    pass.colorAttachments[3].loadAction = MTLLoadActionClear;
    pass.colorAttachments[3].clearColor = MTLClearColorMake(0, 0, 0, 0);
    pass.colorAttachments[3].storeAction = MTLStoreActionStore;
    pass.depthAttachment.texture = rtptDepth;
    pass.depthAttachment.loadAction = MTLLoadActionClear;
    pass.depthAttachment.clearDepth = 0.0;  // reversed-Z
    pass.depthAttachment.storeAction = MTLStoreActionStore;

    id<MTLRenderCommandEncoder> enc = [commands renderCommandEncoderWithDescriptor:pass];
    [enc setDepthStencilState:pipelines.depthWrite];
    [enc setVertexBytes:&ru length:sizeof(ru) atIndex:1];
    [enc setFragmentBytes:&ru length:sizeof(ru) atIndex:1];
    [enc setVertexBuffer:drawBuffer offset:0 atIndex:2];
    [enc setFragmentBuffer:drawBuffer offset:0 atIndex:2];
    [enc setVertexBuffer:visibleBuffer offset:0 atIndex:4];
    if (prevPoseBuf) [enc setVertexBuffer:prevPoseBuf offset:0 atIndex:5];

    auto drawBatches = [&](bool transparentPass) {
      [enc setRenderPipelineState:transparentPass ? pipelines.rtptGbufGlass : pipelines.rtptGbufOpaque];
      [enc setCullMode:MTLCullModeBack];
      for (size_t i = 0; i < seen.size(); i++) {
        const Batch& batch = seen[i];
        const Group& group = scene.groups[batch.group];
        const bool isTrans = group.placeholder || (group.material.transparent() && !options.clay);
        if (isTrans != transparentPass) continue;
        const GpuMesh& gpu = mesh(group, batch.detail);
        if (!gpu.indexCount) continue;
        [enc setFrontFacingWinding:batch.mirrored ? MTLWindingClockwise : MTLWindingCounterClockwise];
        [enc setVertexBuffer:gpu.vertices offset:0 atIndex:0];
        [enc setVertexBuffer:instanceBuffers[batch.group][slot] offset:0 atIndex:3];
        [enc setVertexBufferOffset:i * sizeof(DrawUniforms) atIndex:2];
        [enc setFragmentBufferOffset:i * sizeof(DrawUniforms) atIndex:2];
        [enc setVertexBufferOffset:batch.first * sizeof(uint32_t) atIndex:4];
        const uint32_t indices = batch.top ? gpu.topIndexCount : gpu.indexCount;
        if (!indices) continue;
        [enc drawIndexedPrimitives:MTLPrimitiveTypeTriangle indexCount:indices indexType:MTLIndexTypeUInt32 indexBuffer:gpu.indices indexBufferOffset:0 instanceCount:batch.count];
        stats.drawCalls++;
        stats.instances += batch.count;
        stats.triangles += static_cast<uint64_t>(indices / 3) * batch.count;
        stats.byDetail[static_cast<int>(batch.detail)] += batch.count;
      }
    };

    // 1. Opaque bricks
    drawBatches(false);

    // 2. Floor shadow-catcher plane
    if (options.floor) {
      [enc setRenderPipelineState:pipelines.rtptGbufFloor];
      [enc setCullMode:MTLCullModeNone];
      [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:6];
    }

    // 3. Transparent glass & placeholder front faces
    drawBatches(true);
    [enc endEncoding];
  }
  submitStage("1_gbuffer");

  // ---- PASS 1b: Full-Display-Res 4x MSAA Analytic Visibility/Coverage (Playback & Orbit ONLY, ~0.35 ms!) ----
  if (msaaActive && rtptMsaaId && rtptMsaaDepth) {
    MTLRenderPassDescriptor* mp = [MTLRenderPassDescriptor new];
    mp.colorAttachments[0].texture = rtptMsaaId;
    mp.colorAttachments[0].loadAction = MTLLoadActionClear;
    mp.colorAttachments[0].clearColor = MTLClearColorMake(0, 0, 0, 0);
    mp.colorAttachments[0].storeAction = MTLStoreActionStore;
    mp.depthAttachment.texture = rtptMsaaDepth;
    mp.depthAttachment.loadAction = MTLLoadActionClear;
    mp.depthAttachment.clearDepth = 0.0;  // reversed-Z
    mp.depthAttachment.storeAction = MTLStoreActionDontCare;  // memoryless tile depth!

    id<MTLRenderCommandEncoder> enc = [commands renderCommandEncoderWithDescriptor:mp];
    [enc setDepthStencilState:pipelines.depthWrite];
    [enc setVertexBytes:&ru length:sizeof(ru) atIndex:1];
    [enc setFragmentBytes:&ru length:sizeof(ru) atIndex:1];
    [enc setVertexBuffer:drawBuffer offset:0 atIndex:2];
    [enc setFragmentBuffer:drawBuffer offset:0 atIndex:2];
    [enc setVertexBuffer:visibleBuffer offset:0 atIndex:4];
    if (prevPoseBuf) [enc setVertexBuffer:prevPoseBuf offset:0 atIndex:5];

    auto drawMsaaBatches = [&](bool transparentPass) {
      [enc setRenderPipelineState:transparentPass ? pipelines.rtptMsaaGlass : pipelines.rtptMsaaOpaque];
      [enc setCullMode:MTLCullModeBack];
      for (size_t i = 0; i < seen.size(); i++) {
        const Batch& batch = seen[i];
        const Group& group = scene.groups[batch.group];
        const bool isTrans = group.placeholder || (group.material.transparent() && !options.clay);
        if (isTrans != transparentPass) continue;
        const GpuMesh& gpu = mesh(group, batch.detail);
        if (!gpu.indexCount) continue;
        [enc setFrontFacingWinding:batch.mirrored ? MTLWindingClockwise : MTLWindingCounterClockwise];
        [enc setVertexBuffer:gpu.vertices offset:0 atIndex:0];
        [enc setVertexBuffer:instanceBuffers[batch.group][slot] offset:0 atIndex:3];
        [enc setVertexBufferOffset:i * sizeof(DrawUniforms) atIndex:2];
        [enc setFragmentBufferOffset:i * sizeof(DrawUniforms) atIndex:2];
        [enc setVertexBufferOffset:batch.first * sizeof(uint32_t) atIndex:4];
        const uint32_t indices = batch.top ? gpu.topIndexCount : gpu.indexCount;
        if (!indices) continue;
        [enc drawIndexedPrimitives:MTLPrimitiveTypeTriangle indexCount:indices indexType:MTLIndexTypeUInt32 indexBuffer:gpu.indices indexBufferOffset:0 instanceCount:batch.count];
      }
    };

    drawMsaaBatches(false);
    if (options.floor) {
      [enc setRenderPipelineState:pipelines.rtptMsaaFloor];
      [enc setCullMode:MTLCullModeNone];
      [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:6];
    }
    drawMsaaBatches(true);
    [enc endEncoding];
    submitStage("1b_msaa_cov");
  }

  // Optional selection mask (only when pieces are selected).
  if (!selected.empty() && mask) {
    FrameUniforms fu{};
    fu.viewProj = vpUnjittered;
    MTLRenderPassDescriptor* mp = [MTLRenderPassDescriptor new];
    mp.colorAttachments[0].texture = mask;
    mp.colorAttachments[0].loadAction = MTLLoadActionClear;
    mp.colorAttachments[0].clearColor = MTLClearColorMake(0, 0, 0, 0);
    mp.colorAttachments[0].storeAction = MTLStoreActionStore;
    id<MTLRenderCommandEncoder> enc = [commands renderCommandEncoderWithDescriptor:mp];
    [enc setRenderPipelineState:pipelines.mask];
    [enc setCullMode:MTLCullModeNone];
    [enc setVertexBytes:&fu length:sizeof(fu) atIndex:1];
    [enc setVertexBuffer:drawBuffer offset:0 atIndex:2];
    [enc setVertexBuffer:visibleBuffer offset:0 atIndex:4];
    for (const Batch& batch : selected) {
      const GpuMesh& gpu = mesh(scene.groups[batch.group], batch.detail);
      if (!gpu.indexCount) continue;
      [enc setVertexBuffer:gpu.vertices offset:0 atIndex:0];
      [enc setVertexBuffer:instanceBuffers[batch.group][slot] offset:0 atIndex:3];
      [enc setVertexBufferOffset:batch.first * sizeof(uint32_t) atIndex:4];
      [enc drawIndexedPrimitives:MTLPrimitiveTypeTriangle indexCount:gpu.indexCount indexType:MTLIndexTypeUInt32 indexBuffer:gpu.indices indexBufferOffset:0 instanceCount:batch.count];
    }
    [enc endEncoding];
  }

  // Helper to bind PathScene BLAS/TLAS resources to a compute encoder.
  auto bindScene = [&](id<MTLComputeCommandEncoder> ce) {
    if (ps.instances) {
      [ce setAccelerationStructure:ps.instances atBufferIndex:1];
      for (const PartStructure& p : ps.structures) {
        [ce useResource:p.structure usage:MTLResourceUsageRead];
        [ce useResource:p.vertices usage:MTLResourceUsageRead];
        [ce useResource:p.indices usage:MTLResourceUsageRead];
      }
      [ce setBuffer:ps.instanceTable offset:0 atIndex:2];
      [ce setBuffer:ps.meshTable offset:0 atIndex:3];
    }
    if (ps.materialTable) [ce setBuffer:ps.materialTable offset:0 atIndex:4];
  };

  // The glass pass (4c) is a few hundred SIMD groups of long serial ray chains: on its own it leaves the GPU mostly idle
  // (960x600 costs nearly what 1920x1200 does). BM_RTPT_GLASS_OVERLAP=1 runs it on a second queue from the end of pass 3
  // (which builds its tile list) alongside floor / GI / spec, which never write a glass pixel; the frame waits for it
  // before the cache resolve that reads its SHaRC inserts. Same kernel, same inputs: only the schedule changes.
  auto encodeGlass = [&](id<MTLComputeCommandEncoder> gce, id<MTLCommandBuffer> gcb) {
      const uint32_t glassSplit = (ru.outSize.w >> 9u) & 15u;  // no-diagnostic variant only for the normal view
      [gce setComputePipelineState:(glassSplit == 0u && pipelines.rtptTraceGlassNoDiag) ? pipelines.rtptTraceGlassNoDiag
                                                                                         : pipelines.rtptTraceGlass];
      if (rtptGlassConfig().stats) {
        // Four slots so a frame's counters are read (and cleared) by its completion handler while later frames run.
        static id<MTLBuffer> statBufs[4];
        static std::atomic<uint64_t>* totals = new std::atomic<uint64_t>[33]();
        static std::atomic<uint32_t> longest{0};
        const int slot = static_cast<int>(rtptFrameIdx & 3u);
        if (!statBufs[slot]) {
          statBufs[slot] = [device->device newBufferWithLength:32 * sizeof(uint32_t) options:MTLResourceStorageModeShared];
          std::memset(statBufs[slot].contents, 0, 32 * sizeof(uint32_t));
        }
        id<MTLBuffer> sb = statBufs[slot];
        [gce setBuffer:sb offset:0 atIndex:10];
        [gcb addCompletedHandler:^(id<MTLCommandBuffer>) {
          auto* c = static_cast<uint32_t*>(sb.contents);
          for (int i = 0; i < 32; i++)
            if (i != 19) totals[i] += c[i];
          if (c[19] > longest) longest = c[19];
          std::memset(c, 0, 32 * sizeof(uint32_t));
          const uint64_t frames = ++totals[32];
          if (frames % 60 == 0) {
            static const char* names[16] = {"pixels", "samples", "loop traces", "traces inside glass", "hit glass", "hit opaque",
                                            "miss", "floor", "alpha pass", "opaque cache fast", "opaque warming", "opaque after bounce",
                                            "gloss-at-hit calls", "secondary direct", "SHaRC queries", "metal hits"};
            const double f = double(frames);
            std::fprintf(stderr, "[glass-stats] frames %llu, per frame:", (unsigned long long)frames);
            for (int i = 0; i < 16; i++) std::fprintf(stderr, " %s=%.0f;", names[i], double(totals[i]) / f);
            std::fprintf(stderr, "\n[glass-stats] simd groups %.0f, active lanes/group %.1f of 32, lane use %.1f%% (loop steps / 32 x longest per group), longest chain %u\n",
                         double(totals[18]) / f, double(totals[17]) / std::max(1.0, double(totals[18])),
                         100.0 * double(totals[2]) / std::max(1.0, double(totals[16])), longest.load());
            std::fprintf(stderr, "[glass-stats] chains 0-4 %.0f | 5-8 %.0f | 9-12 %.0f | 13-16 %.0f | 17-24 %.0f | 25-32 %.0f | 33-48 %.0f | 49+ %.0f\n",
                         totals[20] / f, totals[21] / f, totals[22] / f, totals[23] / f, totals[24] / f, totals[25] / f, totals[26] / f, totals[27] / f);
            std::fprintf(stderr, "[glass-stats] steps main %.0f | queued reflections %.0f | after bounce %.0f | samples out of steps %.0f\n",
                         totals[28] / f, totals[29] / f, totals[30] / f, totals[31] / f);
          }
        }];
      }
      [gce setBytes:&ru length:sizeof(ru) atIndex:0];
      bindScene(gce);
      [gce setBuffer:rtptSharcResolved offset:0 atIndex:5];
      [gce setBuffer:rtptSharcAccum offset:0 atIndex:6];
      [gce setBuffer:rtptGlassTiles offset:0 atIndex:7];
      [gce setTexture:rtptPosId[cur] atIndex:0];
      [gce setTexture:rtptNorm[cur] atIndex:1];
      [gce setTexture:rtptMat atIndex:2];
      [gce setTexture:rtptSpecRaw atIndex:3];
      [gce setTexture:rtptTaa[prev] atIndex:4];
      if (rtptGlassConfig().pack) [gce setBuffer:rtptTileIndirect offset:0 atIndex:9];
      const MTLSize glassTg = rtptGlassConfig().pack ? MTLSizeMake(8, rtptGlassConfig().group / 8, 1) : tg;
      if (rtptGlassConfig().overlap == 2 && !rtptGlassConfig().pack)
        [gce dispatchThreadgroups:MTLSizeMake((static_cast<NSUInteger>(traceW) + 7) / 8, (static_cast<NSUInteger>(traceH) + 7) / 8, 1)
            threadsPerThreadgroup:glassTg];
      else
        [gce dispatchThreadgroupsWithIndirectBuffer:rtptTileIndirect indirectBufferOffset:0 threadsPerThreadgroup:glassTg];
  };
  const bool glassOverlap = rtptGlassConfig().overlap != 0 && !profile && glassInView && !rtptGlassConfig().skip;
  uint64_t glassDoneValue = 0;
  const bool glassSplitCommit = glassOverlap && std::getenv("BM_RTPT_GLASS_OVERLAP_SPLIT") != nullptr;
  id<MTLCommandBuffer> frameFirstCommands = nil;  // set when the frame is split into two main-queue buffers
  if (glassOverlap && !glassQueue) {
    glassQueue = [device->device newCommandQueue];
    glassEvent = [device->device newEvent];
  }

  auto launchGlass = [&](id<MTLComputeCommandEncoder> __strong& ce) {
      [ce endEncoding];
      const uint64_t ready = ++glassEventValue;
      glassDoneValue = ++glassEventValue;
      glassLastDone = glassDoneValue;
      [commands encodeSignalEvent:glassEvent value:ready];
      if (glassSplitCommit) {
        // End the main buffer here so the signal fires at a real buffer end (a mid-buffer signal may only be delivered
        // when the buffer stalls). The frame's GPU time is then measured from this buffer's start (see below).
        [commands commit];
        frameFirstCommands = commands;
        commands = [device->queue commandBuffer];
      }
      id<MTLCommandBuffer> glassCmd = [glassQueue commandBuffer];
      [glassCmd encodeWaitForEvent:glassEvent value:ready];
      id<MTLComputeCommandEncoder> gce = [glassCmd computeCommandEncoder];
      encodeGlass(gce, glassCmd);
      [gce endEncoding];
      [glassCmd encodeSignalEvent:glassEvent value:glassDoneValue];
      [glassCmd addCompletedHandler:^(id<MTLCommandBuffer> b) { rtptGlassGpuStart = b.GPUStartTime; rtptGlassGpuEnd = b.GPUEndTime; }];
      [glassCmd commit];
      ce = [commands computeCommandEncoder];
  };
  // ---- PASSES 3, 4, 5, 6: Compute Pipeline ----
  {
    const MTLSize traceGrid = MTLSizeMake(static_cast<NSUInteger>(traceW), static_cast<NSUInteger>(traceH), 1);
    const MTLSize traceTgGrid = MTLSizeMake((static_cast<NSUInteger>(traceW) + 7) / 8,
                                            (static_cast<NSUInteger>(traceH) + 7) / 8, 1);
    const MTLSize outGrid = MTLSizeMake(static_cast<NSUInteger>(width), static_cast<NSUInteger>(height), 1);
    id<MTLComputeCommandEncoder> ce = [commands computeCommandEncoder];

    // Pass 2b: the first hit put on the traced (Full) surface, whatever mesh drew it.
    [ce setComputePipelineState:pipelines.rtptSnapGbuffer];
    [ce setBytes:&ru length:sizeof(ru) atIndex:0];
    bindScene(ce);
    [ce setTexture:rtptPosId[cur] atIndex:0];
    [ce setTexture:rtptNorm[cur] atIndex:1];
    [ce dispatchThreads:traceGrid threadsPerThreadgroup:tg];
    if (profile) { [ce endEncoding]; submitStage("2b_snap"); ce = [commands computeCommandEncoder]; }
    if (pipelines.rtptReuseCensus) {
      // Foundation test 2 (BM_RTPT_CENSUS=1): reuse census, instrumentation only.
      static id<MTLTexture> vis[2];
      static id<MTLBuffer> bufs[4];
      static simd_float4 prevCam[5] = {};
      static std::atomic<uint64_t>* totals = new std::atomic<uint64_t>[17]();
      if (!vis[0] || vis[0].width != NSUInteger(traceW) || vis[0].height != NSUInteger(traceH)) {
        MTLTextureDescriptor* d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatR32Uint width:traceW height:traceH mipmapped:NO];
        d.usage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
        d.storageMode = MTLStorageModePrivate;
        vis[0] = [device->device newTextureWithDescriptor:d];
        vis[1] = [device->device newTextureWithDescriptor:d];
      }
      const int slot = static_cast<int>(rtptFrameIdx & 3u);
      if (!bufs[slot]) {
        bufs[slot] = [device->device newBufferWithLength:16 * sizeof(uint32_t) options:MTLResourceStorageModeShared];
        std::memset(bufs[slot].contents, 0, 16 * sizeof(uint32_t));
      }
      id<MTLBuffer> cb = bufs[slot];
      [ce setComputePipelineState:pipelines.rtptReuseCensus];
      [ce setBytes:&ru length:sizeof(ru) atIndex:0];
      bindScene(ce);
      [ce setBytes:prevCam length:sizeof(prevCam) atIndex:5];
      [ce setBuffer:cb offset:0 atIndex:6];
      [ce setTexture:rtptPosId[cur] atIndex:0];
      [ce setTexture:rtptPosId[1 - cur] atIndex:1];
      [ce setTexture:rtptNorm[cur] atIndex:2];
      [ce setTexture:rtptNorm[1 - cur] atIndex:3];
      [ce setTexture:rtptMotion atIndex:4];
      [ce setTexture:rtptMat atIndex:5];
      [ce setTexture:vis[1 - cur] atIndex:6];
      [ce setTexture:vis[cur] atIndex:7];
      [ce dispatchThreads:traceGrid threadsPerThreadgroup:tg];
      prevCam[0] = simd_make_float4(ru.eye.x, ru.eye.y, ru.eye.z, 0);
      for (int i = 0; i < 4; i++) prevCam[1 + i] = ru.lights[i];
      [commands addCompletedHandler:^(id<MTLCommandBuffer>) {
        auto* c = static_cast<uint32_t*>(cb.contents);
        for (int i = 0; i < 16; i++) totals[i] += c[i];
        std::memset(c, 0, 16 * sizeof(uint32_t));
        const uint64_t frames = ++totals[16];
        if (frames % 30 == 0) {
          std::fprintf(stderr, "[census] frame %llu", (unsigned long long)frames);
          for (int i = 0; i < 16; i++) std::fprintf(stderr, " %llu", (unsigned long long)totals[i].load());
          std::fprintf(stderr, "\n");
          for (int i = 0; i < 16; i++) totals[i] = 0;
        }
      }];
    }
    if (glassOverlap && rtptGlassConfig().overlap == 2) launchGlass(ce);

    // Pass 3: Exact Analytical Adaptive Control-Variate Direct Lighting + 8x8 Material Tile Classification
    [ce setComputePipelineState:pipelines.rtptDirectPass];
    [ce setBytes:&ru length:sizeof(ru) atIndex:0];
    bindScene(ce);
    [ce setBuffer:rtptTileIndirect offset:0 atIndex:5];
    [ce setBuffer:rtptGlassTiles offset:0 atIndex:6];
    [ce setBuffer:rtptOpaqueTiles offset:0 atIndex:7];
    [ce setBuffer:rtptFloorTiles offset:0 atIndex:8];
    [ce setBuffer:rtptSpecTiles offset:0 atIndex:9];
    if (moverTlas) [ce setAccelerationStructure:moverTlas atBufferIndex:10];
    [ce setBuffer:rtptSurfResolved offset:0 atIndex:11];
    [ce setBuffer:rtptSurfAccum offset:0 atIndex:12];
    if (seatTlas) [ce setAccelerationStructure:seatTlas atBufferIndex:13];
    if (liftTlas) [ce setAccelerationStructure:liftTlas atBufferIndex:14];
    [ce setTexture:rtptPosId[cur] atIndex:0];
    [ce setTexture:rtptNorm[cur] atIndex:1];
    [ce setTexture:rtptMotion atIndex:2];
    [ce setTexture:rtptPosId[prev] atIndex:3];
    [ce setTexture:rtptNorm[prev] atIndex:4];
    [ce setTexture:rtptDi[prev] atIndex:5];
    [ce setTexture:rtptDi[cur] atIndex:6];
    [ce setTexture:rtptMat atIndex:7];
    [ce dispatchThreadgroups:traceTgGrid threadsPerThreadgroup:tg];
    if (profile) { [ce endEncoding]; submitStage("3_direct_cv"); ce = [commands computeCommandEncoder]; }
    if (glassOverlap && rtptGlassConfig().overlap == 1) launchGlass(ce);

    // Pass 3b + 4a: Dual-Tier World-Space Floor Plate (wide-shot playback) OR Exact Per-Pixel Screen-Space Floor (orbit/zoom/still)!
    if (options.floor) {
      const uint32_t deltaDiv = (traceW > 640 || traceH > 640) ? 3u : 2u;
      const NSUInteger deltaW = static_cast<NSUInteger>(std::max(1, (traceW + static_cast<int>(deltaDiv) - 1) / static_cast<int>(deltaDiv)));
      const NSUInteger deltaH = static_cast<NSUInteger>(std::max(1, (traceH + static_cast<int>(deltaDiv) - 1) / static_cast<int>(deltaDiv)));

      if (!useScreenFloor) {
      auto boxFloorReach = [&](const bm::Box& bx) -> float {
        const float hTop = std::max(0.0f, static_cast<float>(floorY - bx.min.y));
        const float mHoriz = std::max(std::hypot(static_cast<float>(bx.max.x - bx.min.x), static_cast<float>(bx.max.z - bx.min.z)), 16.0f);
        return std::clamp(hTop * 2.4f + mHoriz * 1.4f + 48.0f, 56.0f, 360.0f);
      };
      auto boxTexelRect = [&](const bm::Box& bx, uint32_t tier, int padTexels, int& x0, int& y0, int& x1, int& y1) -> bool {
        const uint32_t res = (tier == 0u) ? 640u : 256u;
        const simd_float4 rect = (tier == 0u) ? ru.plateInner : ru.plateOuter;
        const float r = boxFloorReach(bx);
        const float u0 = (static_cast<float>(bx.min.x) - r - rect.x) * rect.z;
        const float v0 = (static_cast<float>(bx.min.z) - r - rect.y) * rect.w;
        const float u1 = (static_cast<float>(bx.max.x) + r - rect.x) * rect.z;
        const float v1 = (static_cast<float>(bx.max.z) + r - rect.y) * rect.w;
        x0 = std::clamp(static_cast<int>(std::floor(u0 * res)) - padTexels, 0, static_cast<int>(res) - 1);
        y0 = std::clamp(static_cast<int>(std::floor(v0 * res)) - padTexels, 0, static_cast<int>(res) - 1);
        x1 = std::clamp(static_cast<int>(std::ceil(u1 * res)) + padTexels, 0, static_cast<int>(res) - 1);
        y1 = std::clamp(static_cast<int>(std::ceil(v1 * res)) + padTexels, 0, static_cast<int>(res) - 1);
        return (x1 >= x0 && y1 >= y0);
      };
      auto dispatchPlateBox = [&](id<MTLComputePipelineState> pso, const bm::Box& bx, uint32_t tier, uint32_t mode,
                                  id<MTLAccelerationStructure> subTlas) {
        int x0, y0, x1, y1;
        if (!boxTexelRect(bx, tier, 0, x0, y0, x1, y1)) return;
        RtptUniformsGpu pu = ru;
        if (pso == pipelines.rtptFloorPlateBake && mode == 1u) {
          pu.dirtyMin = rtptF4(bx.min, 1.0);
          pu.dirtyMax = rtptF4(bx.max, 0.0);
        }
        pu.plateRect = simd_make_uint4(static_cast<uint32_t>(x0), static_cast<uint32_t>(y0), tier, mode);
        [ce setComputePipelineState:pso];
        [ce setBytes:&pu length:sizeof(pu) atIndex:0];
        bindScene(ce);
        if (subTlas) [ce setAccelerationStructure:subTlas atBufferIndex:5];
        [ce setTexture:(tier == 0u ? rtptFloorPlateInner : rtptFloorPlateOuter) atIndex:0];
        [ce dispatchThreads:MTLSizeMake(static_cast<NSUInteger>(x1 - x0 + 1), static_cast<NSUInteger>(y1 - y0 + 1), 1)
            threadsPerThreadgroup:tg];
      };
      auto dispatchPlateFilterRect = [&](uint32_t tier, int x0, int y0, int x1, int y1, bool extraWide) {
        if (x1 < x0 || y1 < y0) return;
        const int res = (tier == 0u) ? 640 : 256;
        id<MTLTexture> rawTex = (tier == 0u) ? rtptFloorPlateInner : rtptFloorPlateOuter;
        id<MTLTexture> tmpTex = (tier == 0u) ? rtptFloorPlateInnerTmp : rtptFloorPlateOuterTmp;
        id<MTLTexture> filtTex = (tier == 0u) ? rtptFloorPlateInnerFilt : rtptFloorPlateOuterFilt;
        auto runStep = [&](id<MTLTexture> src, id<MTLTexture> dst, uint32_t step, int pad) {
          const int ax0 = std::max(0, x0 - pad);
          const int ay0 = std::max(0, y0 - pad);
          const int ax1 = std::min(res - 1, x1 + pad);
          const int ay1 = std::min(res - 1, y1 + pad);
          RtptUniformsGpu pu = ru;
          pu.plateRect = simd_make_uint4(static_cast<uint32_t>(ax0), static_cast<uint32_t>(ay0), tier, step);
          [ce setComputePipelineState:pipelines.rtptFloorPlateFilter];
          [ce setBytes:&pu length:sizeof(pu) atIndex:0];
          [ce setTexture:src atIndex:0];
          [ce setTexture:dst atIndex:1];
          [ce dispatchThreads:MTLSizeMake(static_cast<NSUInteger>(ax1 - ax0 + 1), static_cast<NSUInteger>(ay1 - ay0 + 1), 1)
              threadsPerThreadgroup:tg];
        };
        (void)extraWide;
        // 2-pass exact gap-free 9x9 bilateral support ({-1,0,+1} + {-3,0,+3} = [-4..+4]):
        // writes filtTex strictly once on [x0..x1] -> zero half-filtered border ring on dirty sub-rects!
        runStep(rawTex, tmpTex, 1u, 3);
        runStep(tmpTex, filtTex, 3u, 0);
      };

      // 3b-1: Absorb newly seated piece (0x04) into World-Space Floor Plate:
      // - Movie export (`nativeExport`): bypass sparse 6-ray incremental absorb/commit completely and run an
      //   unbiased direct dirty rebake (`mode = 1`), then converge those dirty texels to 128 SPP below.
      //   Eliminates cumulative random-walk blotches/spots that grew across hundreds of piece seatings/lift-offs.
      // - Live fast path (Stage 4 Pillar 3): commit pre-flight look-ahead staging in ~0.04 ms, or Cone-IS absorb.
      if (hasSeating && seatTlas) {
        if (nativeExport) {
          dispatchPlateBox(pipelines.rtptFloorPlateBake, seatBox, 0u, 1u /* dirty rebake */, nil);
          dispatchPlateBox(pipelines.rtptFloorPlateBake, seatBox, 1u, 1u /* dirty rebake */, nil);
          rtptPrebake = {};
        } else {
        const bool prebakeCommitReady = !hasPlaceholders && rtptPrebake.active && rtptPrebake.phaseDone == 4 &&
                                        !seatPieces.empty() && seatPieces == rtptPrebake.pieces &&
                                        rtptFloorPlateStageInner && rtptFloorPlateStageOuter;
        if (prebakeCommitReady) {
          for (uint32_t tier = 0u; tier < 2u; tier++) {
            int x0, y0, x1, y1;
            if (!boxTexelRect(rtptPrebake.box, tier, 0, x0, y0, x1, y1)) continue;
            RtptUniformsGpu pu = ru;
            pu.seatMin = rtptF4(rtptPrebake.box.min, 1.0);
            pu.seatMax = rtptF4(rtptPrebake.box.max, 0.0);
            pu.plateRect = simd_make_uint4(static_cast<uint32_t>(x0), static_cast<uint32_t>(y0), tier, 0u);
            [ce setComputePipelineState:pipelines.rtptFloorPlateCommit];
            [ce setBytes:&pu length:sizeof(pu) atIndex:0];
            bindScene(ce);
            [ce setAccelerationStructure:seatTlas atBufferIndex:5];
            [ce setTexture:(tier == 0u ? rtptFloorPlateInner : rtptFloorPlateOuter) atIndex:0];
            [ce setTexture:(tier == 0u ? rtptFloorPlateStageInner : rtptFloorPlateStageOuter) atIndex:1];
            [ce dispatchThreads:MTLSizeMake(static_cast<NSUInteger>(x1 - x0 + 1), static_cast<NSUInteger>(y1 - y0 + 1), 1)
                threadsPerThreadgroup:tg];
          }
          rtptPrebake = {};
        } else {
          dispatchPlateBox(pipelines.rtptFloorPlateAbsorb, seatBox, 0u, 0u, seatTlas);
          dispatchPlateBox(pipelines.rtptFloorPlateAbsorb, seatBox, 1u, 0u, seatTlas);
          rtptPrebake = {};
        }
        }
      } else if (!plateFullReset && !hasLifted && wantPrebakeStep && ps.prebakeInstances &&
                 rtptFloorPlateStageInner && rtptFloorPlateStageOuter) {
        // Pre-flight look-ahead amortization: bake 1/4th (2x2 strided phase) of upcoming landing delta into staging!
        const uint32_t phase = static_cast<uint32_t>(rtptPrebake.phaseDone & 3);
        for (uint32_t tier = 0u; tier < 2u; tier++) {
          int x0, y0, x1, y1;
          if (!boxTexelRect(rtptPrebake.box, tier, 0, x0, y0, x1, y1)) continue;
          RtptUniformsGpu pu = ru;
          pu.seatMin = rtptF4(rtptPrebake.box.min, 1.0);
          pu.seatMax = rtptF4(rtptPrebake.box.max, 0.0);
          pu.plateRect = simd_make_uint4(static_cast<uint32_t>(x0), static_cast<uint32_t>(y0), tier, 2u | (phase << 2u));
          [ce setComputePipelineState:pipelines.rtptFloorPlateAbsorb];
          [ce setBytes:&pu length:sizeof(pu) atIndex:0];
          bindScene(ce);
          [ce setAccelerationStructure:ps.prebakeInstances atBufferIndex:5];
          [ce setTexture:(tier == 0u ? rtptFloorPlateStageInner : rtptFloorPlateStageOuter) atIndex:0];
          const NSUInteger gw = static_cast<NSUInteger>((x1 - x0 + 2) / 2);
          const NSUInteger gh = static_cast<NSUInteger>((y1 - y0 + 2) / 2);
          [ce dispatchThreads:MTLSizeMake(gw, gh, 1) threadsPerThreadgroup:tg];
        }
        rtptPrebake.phaseDone++;
      }

      // 3b-2: Bake full plate on reset, incremental lights-only update when `lightsFollowCamera` turns,
      // dirty sub-rect on settled lift-off, OR strided refinement on settled frames until weight reaches 128.
      // Wait for >4 still frames on fixed cameras so 1-3 frame inter-flight pauses during build playback stay frozen!
      // A movie frame converges the plate below instead, so it skips this live schedule.
      const bool refineFullPlate = !nativeExport && !plateFullReset && !plateLightsUpdate && !geoMoved &&
                                   (!camStill || rtptStillFrames > 4u) && rtptPlateRefineLeft > 0u;
      // A still camera refines all four strided phases per frame (converges in ~15 frames instead of ~60).
      const uint32_t refinePhases = camStill ? 4u : 1u;
      if (refineFullPlate) rtptPlateRefineLeft -= std::min(rtptPlateRefineLeft, refinePhases);
      if (plateFullReset) {
        for (uint32_t tier = 0u; tier < 2u; tier++) {
          const uint32_t res = (tier == 0u) ? 640u : 256u;
          RtptUniformsGpu pu = ru;
          pu.plateRect = simd_make_uint4(0u, 0u, tier, 0u /* full */);
          [ce setComputePipelineState:pipelines.rtptFloorPlateBake];
          [ce setBytes:&pu length:sizeof(pu) atIndex:0];
          bindScene(ce);
          [ce setTexture:(tier == 0u ? rtptFloorPlateInner : rtptFloorPlateOuter) atIndex:0];
          [ce dispatchThreads:MTLSizeMake(res, res, 1) threadsPerThreadgroup:tg];
          dispatchPlateFilterRect(tier, 0, 0, static_cast<int>(res) - 1, static_cast<int>(res) - 1, true);
        }
      } else {
        if (hasLifted) {
          if (!nativeExport && !hasPlaceholders && ps.liftInstances) {
            // Exact Cone-IS positive un-absorb (+E[V_0x06 * (1 - V_liftPrev)]) -> ZERO full-rebake jump & ZERO p95 spike!
            dispatchPlateBox(pipelines.rtptFloorPlateAbsorb, liftedBox, 0u, 1u /* un-absorb */, ps.liftInstances);
            dispatchPlateBox(pipelines.rtptFloorPlateAbsorb, liftedBox, 1u, 1u /* un-absorb */, ps.liftInstances);
          } else {
            dispatchPlateBox(pipelines.rtptFloorPlateBake, liftedBox, 0u, 1u /* dirty rebake */, nil);
            dispatchPlateBox(pipelines.rtptFloorPlateBake, liftedBox, 1u, 1u /* dirty rebake */, nil);
          }
        }
        if (plateLightsUpdate) {
          rtptPrebake = {};
          for (uint32_t tier = 0u; tier < 2u; tier++) {
            const uint32_t res = (tier == 0u) ? 640u : 256u;
            RtptUniformsGpu pu = ru;
            pu.plateParams.w = (rtptFloorPlateFrame & 0xFFFFu) | (lightsRetentionEnc << 16u);
            pu.plateRect = simd_make_uint4(0u, 0u, tier, 3u /* lights-only update */);
            [ce setComputePipelineState:pipelines.rtptFloorPlateBake];
            [ce setBytes:&pu length:sizeof(pu) atIndex:0];
            bindScene(ce);
            [ce setTexture:(tier == 0u ? rtptFloorPlateInner : rtptFloorPlateOuter) atIndex:0];
            [ce dispatchThreads:MTLSizeMake(res, res, 1) threadsPerThreadgroup:tg];
            dispatchPlateFilterRect(tier, 0, 0, static_cast<int>(res) - 1, static_cast<int>(res) - 1, false);
          }
        } else if (refineFullPlate) {
          // Strided 1/4th progressive refinement on settled frames (skips converged texels weight >= 128 in 0 rays!).
          for (uint32_t tier = 0u; tier < 2u; tier++) {
            const uint32_t res = (tier == 0u) ? 640u : 256u;
            for (uint32_t ph = 0u; ph < refinePhases; ph++) {
              RtptUniformsGpu pu = ru;
              pu.plateParams.w = rtptFloorPlateFrame + ph;
              pu.plateRect = simd_make_uint4(0u, 0u, tier, 2u /* refine 1/4 */);
              [ce setComputePipelineState:pipelines.rtptFloorPlateBake];
              [ce setBytes:&pu length:sizeof(pu) atIndex:0];
              bindScene(ce);
              [ce setTexture:(tier == 0u ? rtptFloorPlateInner : rtptFloorPlateOuter) atIndex:0];
              [ce dispatchThreads:MTLSizeMake(res / 2u, res / 2u, 1) threadsPerThreadgroup:tg];
            }
            dispatchPlateFilterRect(tier, 0, 0, static_cast<int>(res) - 1, static_cast<int>(res) - 1, false);
          }
        } else if (!nativeExport || rtptPlateRefineLeft == 0u) {
          // Active playback: filter ONLY the dirty seated/lifted sub-rects (0.00 ms on untouched settled floor!).
          if (hasSeating) {
            for (uint32_t tier = 0u; tier < 2u; tier++) {
              int x0, y0, x1, y1;
              if (boxTexelRect(seatBox, tier, 6, x0, y0, x1, y1)) dispatchPlateFilterRect(tier, x0, y0, x1, y1, true);
            }
          }
          if (hasLifted) {
            for (uint32_t tier = 0u; tier < 2u; tier++) {
              int x0, y0, x1, y1;
              if (boxTexelRect(liftedBox, tier, 6, x0, y0, x1, y1)) dispatchPlateFilterRect(tier, x0, y0, x1, y1, true);
            }
          }
        }
      }
      // A movie frame refines the plate to full weight (128) on the frame it changes. During a build every frame
      // moves geometry, so the live schedule above never refines it: the 16-sample cold bake and the noisy
      // seat/lift-off deltas stayed on the floor as soft blotches for the whole video. 14 strided visits take
      // any texel from its lowest weight (16) to 128; converged texels return at once, so frames with no
      // floor change cost nothing.
      if (nativeExport && rtptPlateRefineLeft > 0u) {
        const uint32_t movieRefinePhases = 56u;
        for (uint32_t tier = 0u; tier < 2u; tier++) {
          const uint32_t res = (tier == 0u) ? 640u : 256u;
          for (uint32_t ph = 0u; ph < movieRefinePhases; ph++) {
            RtptUniformsGpu pu = ru;
            pu.plateParams.w = rtptFloorPlateFrame + ph;
            pu.plateRect = simd_make_uint4(0u, 0u, tier, 2u /* refine 1/4 */);
            [ce setComputePipelineState:pipelines.rtptFloorPlateBake];
            [ce setBytes:&pu length:sizeof(pu) atIndex:0];
            bindScene(ce);
            [ce setTexture:(tier == 0u ? rtptFloorPlateInner : rtptFloorPlateOuter) atIndex:0];
            [ce dispatchThreads:MTLSizeMake(res / 2u, res / 2u, 1) threadsPerThreadgroup:tg];
          }
          dispatchPlateFilterRect(tier, 0, 0, static_cast<int>(res) - 1, static_cast<int>(res) - 1, false);
        }
        rtptPlateRefineLeft = 0u;
      }
      if (profile) { [ce endEncoding]; submitStage("3b_floor_plate"); ce = [commands computeCommandEncoder]; }

      // 4a-1 & 4a-2: 100%-SIMD-Dense Adaptive-Res Mover-Only Shadow Delta against dedicated tiny moverTlas + 2-pass bilateral polish!
      if (hasMovers && moverTlas) {
        RtptUniformsGpu duHalf = ru;
        duHalf.plateRect = simd_make_uint4(static_cast<uint32_t>(deltaW), static_cast<uint32_t>(deltaH), deltaDiv, 0u);
        [ce setComputePipelineState:pipelines.rtptTraceFloorDeltaHalf];
        [ce setBytes:&duHalf length:sizeof(duHalf) atIndex:0];
        bindScene(ce);
        [ce setAccelerationStructure:moverTlas atBufferIndex:5];
        [ce setTexture:rtptPosId[cur] atIndex:0];
        [ce setTexture:rtptFloorDeltaHalf[0] atIndex:1];
        [ce dispatchThreads:MTLSizeMake(deltaW, deltaH, 1) threadsPerThreadgroup:tg];
        if (profile) { [ce endEncoding]; submitStage("4a1_delta_half"); ce = [commands computeCommandEncoder]; }

        [ce setComputePipelineState:pipelines.rtptFilterFloorDeltaHalf];
        duHalf.plateRect.w = 1u;
        [ce setBytes:&duHalf length:sizeof(duHalf) atIndex:0];
        [ce setTexture:rtptFloorDeltaHalf[0] atIndex:0];
        [ce setTexture:rtptFloorDeltaHalf[1] atIndex:1];
        [ce dispatchThreads:MTLSizeMake(deltaW, deltaH, 1) threadsPerThreadgroup:tg];

        duHalf.plateRect.w = 2u;
        [ce setBytes:&duHalf length:sizeof(duHalf) atIndex:0];
        [ce setTexture:rtptFloorDeltaHalf[1] atIndex:0];
        [ce setTexture:rtptFloorDeltaHalf[0] atIndex:1];
        [ce dispatchThreads:MTLSizeMake(deltaW, deltaH, 1) threadsPerThreadgroup:tg];
        if (profile) { [ce endEncoding]; submitStage("4a2_delta_filt"); ce = [commands computeCommandEncoder]; }
      }
      }  // if (!useScreenFloor)
    }

    // BM_RTPT_GLASS_CONCURRENT: 1 = glass + spec in one concurrent encoder; 2 = glass + GI + GI upsample + spec, with
    // resource barriers for the GI chain's own dependencies (giQuarter, then the spec sentinel in rtptSpecRaw).
    const char* concEnv = std::getenv("BM_RTPT_GLASS_CONCURRENT");
    const int glassConcMode = (!glassOverlap && !profile && glassInView && !rtptGlassConfig().skip && concEnv && (concEnv[0] == '1' || concEnv[0] == '2') && !concEnv[1]) ? concEnv[0] - '0' : 0;
    if (glassConcMode == 2) {
      [ce endEncoding];
      ce = [commands computeCommandEncoderWithDispatchType:MTLDispatchTypeConcurrent];
      encodeGlass(ce, commands);
    }

    // Pass 4b-1: 100%-SIMD-Dense Checkerboard Control-Variate Half-Res GI -> Separated (bounceRgb, skyVis)
    {
      const NSUInteger qW = static_cast<NSUInteger>(giFull ? traceW : (traceW + 1) / 2);
      const NSUInteger qH = static_cast<NSUInteger>(giFull ? traceH : (traceH + 1) / 2);
      const NSUInteger dispW = (giChecker && !giFull) ? ((qW + 1) / 2) : qW;
      [ce setComputePipelineState:pipelines.rtptTraceGiQuarter];
      [ce setBytes:&ru length:sizeof(ru) atIndex:0];
      bindScene(ce);
      [ce setBuffer:rtptSharcResolved offset:0 atIndex:5];
      [ce setBuffer:rtptSharcAccum offset:0 atIndex:6];
      [ce setBuffer:rtptSurfAccum offset:0 atIndex:7];
      [ce setTexture:rtptPosId[cur] atIndex:0];
      [ce setTexture:rtptNorm[cur] atIndex:1];
      [ce setTexture:rtptDi[cur] atIndex:2];
      [ce setTexture:rtptGiQuarter atIndex:3];
      [ce setTexture:rtptPosId[prev] atIndex:4];
      [ce setTexture:rtptHLen[prev] atIndex:5];
      [ce setTexture:rtptDiffHist[prev] atIndex:6];
      [ce setTexture:rtptMotion atIndex:7];
      [ce setTexture:rtptNorm[prev] atIndex:8];
      if (rtptCoreConfig().gi && !giFull) {
        [ce setBuffer:rtptOpaqueTiles offset:0 atIndex:8];
        [ce setBuffer:rtptTileIndirect offset:0 atIndex:9];
        [ce dispatchThreadgroupsWithIndirectBuffer:rtptTileIndirect indirectBufferOffset:64 threadsPerThreadgroup:tg];
      } else {
      [ce dispatchThreads:MTLSizeMake(dispW, qH, 1) threadsPerThreadgroup:tg];
      }
      if (profile) { [ce endEncoding]; submitStage("4b1_gi_quarter"); ce = [commands computeCommandEncoder]; }
    }

    if (glassConcMode == 2) {
      id<MTLResource> giOut[] = {rtptGiQuarter};
      [ce memoryBarrierWithResources:giOut count:1];
    }

    // Pass 4b-2a: Zero-RT Bilateral Upsample of (bounceRgb, skyVis) + Specular Sentinel Init
    {
      [ce setComputePipelineState:pipelines.rtptUpsampleGi];
      [ce setBytes:&ru length:sizeof(ru) atIndex:0];
      [ce setBuffer:rtptOpaqueTiles offset:0 atIndex:1];
      [ce setTexture:rtptPosId[cur] atIndex:0];
      [ce setTexture:rtptNorm[cur] atIndex:1];
      [ce setTexture:rtptGiQuarter atIndex:2];
      [ce setTexture:rtptDiffRaw atIndex:3];
      [ce setTexture:rtptSpecRaw atIndex:4];
      [ce dispatchThreadgroupsWithIndirectBuffer:rtptTileIndirect indirectBufferOffset:16 threadsPerThreadgroup:tg];
    }
    if (profile) { [ce endEncoding]; submitStage("4b2a_up_gi"); ce = [commands computeCommandEncoder]; }

    // BM_RTPT_GLASS_CONCURRENT=1: glass (4c) and spec (4b-2b) in one concurrent encoder with no barrier between them,
    // glass first so its long chains start early. They write different pixels of rtptSpecRaw (glass kinds 2/4, spec
    // kind 1), read only what earlier passes wrote, and share only SHaRC atomics. The encoder's end is the barrier.
    const bool glassConcurrent = glassConcMode != 0;
    if (glassConcMode == 2) {
      id<MTLResource> sentinel[] = {rtptSpecRaw, rtptDiffRaw};
      [ce memoryBarrierWithResources:sentinel count:2];
    } else if (glassConcMode == 1) {
      [ce endEncoding];
      ce = [commands computeCommandEncoderWithDispatchType:MTLDispatchTypeConcurrent];
      encodeGlass(ce, commands);
    }

    // Pass 4b-2b: Indirect Tile-Compacted Glossy ABS/Metal VNDF Specular (skips matte clay & rubber!)
    if (!options.clay) {
      [ce setComputePipelineState:pipelines.rtptTraceSpec];
      [ce setBytes:&ru length:sizeof(ru) atIndex:0];
      bindScene(ce);
      [ce setBuffer:rtptSharcResolved offset:0 atIndex:5];
      [ce setBuffer:rtptSharcAccum offset:0 atIndex:6];
      [ce setBuffer:rtptSpecTiles offset:0 atIndex:7];
      [ce setTexture:rtptPosId[cur] atIndex:0];
      [ce setTexture:rtptNorm[cur] atIndex:1];
      [ce setTexture:rtptMat atIndex:2];
      [ce setTexture:rtptSpecRaw atIndex:3];
      [ce setTexture:rtptPosId[prev] atIndex:4];
      [ce setTexture:rtptHLen[prev] atIndex:5];
      [ce dispatchThreadgroupsWithIndirectBuffer:rtptTileIndirect indirectBufferOffset:48 threadsPerThreadgroup:tg];
    }
    if (profile) { [ce endEncoding]; submitStage("4b2b_spec"); ce = [commands computeCommandEncoder]; }

    // Pass 4c: Indirect Tile-Compacted Dielectric Glass RT (dispatches ONLY on tiles containing glass!)
    // With BM_RTPT_GLASS_OVERLAP=1 it was already encoded on the glass queue after pass 3; wait for it here.
    if (glassOverlap) {
      [ce endEncoding];
      [commands encodeWaitForEvent:glassEvent value:glassDoneValue];
      ce = [commands computeCommandEncoder];
    } else if (glassConcurrent) {
      [ce endEncoding];
      ce = [commands computeCommandEncoder];
    } else if (glassInView && !rtptGlassConfig().skip) {
      encodeGlass(ce, commands);
      if (profile) { [ce endEncoding]; submitStage("4c_trace_glass"); ce = [commands computeCommandEncoder]; }
    }

    // Pass 2b: Resolve SHaRC + World-Space Settled Brick Surface Cache atomic updates (256-wide -> ~0.14 ms total!)
    [ce setComputePipelineState:pipelines.rtptSharcResolve];
    [ce setBytes:&ru length:sizeof(ru) atIndex:0];
    [ce setBuffer:rtptSharcAccum offset:0 atIndex:1];
    [ce setBuffer:rtptSharcResolved offset:0 atIndex:2];
    [ce dispatchThreads:MTLSizeMake(kRtptSharcCap, 1, 1) threadsPerThreadgroup:MTLSizeMake(256, 1, 1)];

    [ce setComputePipelineState:pipelines.rtptSurfCacheResolve];
    [ce setBytes:&ru length:sizeof(ru) atIndex:0];
    [ce setBuffer:rtptSurfAccum offset:0 atIndex:1];
    [ce setBuffer:rtptSurfResolved offset:0 atIndex:2];
    [ce dispatchThreads:MTLSizeMake(kRtptSurfCap, 1, 1) threadsPerThreadgroup:MTLSizeMake(256, 1, 1)];
    if (profile) { [ce endEncoding]; submitStage("2b_cache_resolve"); ce = [commands computeCommandEncoder]; }

    // Pass 5a: Tile-Compacted Separated SVGF Temporal (runs ONLY on opaque/glass shadeTiles, skipping ~80% sky/floor!)
    [ce setComputePipelineState:pipelines.rtptSvgfTemporal];
    [ce setBytes:&ru length:sizeof(ru) atIndex:0];
    [ce setBuffer:rtptSurfResolved offset:0 atIndex:2];
    [ce setBuffer:rtptFloorTiles offset:0 atIndex:3];
    [ce setTexture:rtptPosId[cur] atIndex:0];
    [ce setTexture:rtptNorm[cur] atIndex:1];
    [ce setTexture:rtptMotion atIndex:2];
    [ce setTexture:rtptPosId[prev] atIndex:3];
    [ce setTexture:rtptNorm[prev] atIndex:4];
    [ce setTexture:rtptDiffRaw atIndex:5];
    [ce setTexture:rtptSpecRaw atIndex:6];
    [ce setTexture:rtptDiffHist[prev] atIndex:7];
    [ce setTexture:rtptSpecHist[prev] atIndex:8];
    [ce setTexture:rtptMoments[prev] atIndex:9];
    [ce setTexture:rtptHLen[prev] atIndex:10];
    [ce setTexture:rtptDiffHist[cur] atIndex:11];
    [ce setTexture:rtptSpecHist[cur] atIndex:12];
    [ce setTexture:rtptMoments[cur] atIndex:13];
    [ce setTexture:rtptHLen[cur] atIndex:14];
    [ce setTexture:rtptDi[cur] atIndex:15];
    [ce setTexture:rtptVisPong atIndex:16];
    [ce dispatchThreadgroupsWithIndirectBuffer:rtptTileIndirect indirectBufferOffset:32 threadsPerThreadgroup:tg];
    if (profile) { [ce endEncoding]; submitStage("5a_svgf_temporal"); ce = [commands computeCommandEncoder]; }

    // Pass 5b: Tile-Compacted Joint Edge-Stopping A-Trous (passes 0-1 on shadeTiles, passes 2-3 on opaqueTiles)!
    id<MTLTexture> diffSrc = rtptDiffHist[cur];
    id<MTLTexture> diffDst = rtptDiffPing;
    id<MTLTexture> visSrc = rtptVisPong;
    id<MTLTexture> visDst = rtptVisPing;
    const uint32_t steps[4] = {1u, 2u, 4u, 8u};
    const int numPasses = 4;
    ru.params.y = steps[0];
    [ce setComputePipelineState:pipelines.rtptSvgfAtrous];
    [ce setBytes:&ru length:sizeof(ru) atIndex:0];
    [ce setBuffer:rtptFloorTiles offset:0 atIndex:1];
    [ce setTexture:rtptPosId[cur] atIndex:0];
    [ce setTexture:rtptNorm[cur] atIndex:1];
    [ce setTexture:rtptMat atIndex:2];
    [ce setTexture:diffSrc atIndex:3];
    [ce setTexture:rtptSpecHist[cur] atIndex:4];
    [ce setTexture:rtptMoments[cur] atIndex:5];
    [ce setTexture:rtptHLen[cur] atIndex:6];
    [ce setTexture:diffDst atIndex:7];
    [ce setTexture:rtptSpecPing atIndex:8];
    [ce setTexture:visSrc atIndex:9];
    [ce setTexture:visDst atIndex:10];
    [ce dispatchThreadgroupsWithIndirectBuffer:rtptTileIndirect indirectBufferOffset:32 threadsPerThreadgroup:tg];
    diffSrc = diffDst;
    diffDst = rtptDiffPong;
    visSrc = visDst;
    visDst = rtptVisPong;

    [ce setComputePipelineState:pipelines.rtptSvgfAtrousDiff];
    [ce setTexture:rtptPosId[cur] atIndex:0];
    [ce setTexture:rtptNorm[cur] atIndex:1];
    [ce setTexture:rtptMoments[cur] atIndex:3];
    [ce setTexture:rtptHLen[cur] atIndex:4];
    [ce setTexture:rtptSpecPing atIndex:8];
    [ce setTexture:rtptSpecPong atIndex:9];
    for (int p = 1; p < numPasses; p++) {
      ru.params.y = steps[p] | (static_cast<uint32_t>(p) << 16u);
      [ce setBytes:&ru length:sizeof(ru) atIndex:0];
      [ce setBuffer:(p == 1 ? rtptFloorTiles : rtptOpaqueTiles) offset:0 atIndex:1];
      [ce setTexture:diffSrc atIndex:2];
      [ce setTexture:diffDst atIndex:5];
      [ce setTexture:visSrc atIndex:6];
      [ce setTexture:visDst atIndex:7];
      [ce dispatchThreadgroupsWithIndirectBuffer:rtptTileIndirect
                            indirectBufferOffset:(p == 1 ? 32 : 16)
                           threadsPerThreadgroup:tg];
      diffSrc = diffDst;
      diffDst = ((p & 1) == 0) ? rtptDiffPong : rtptDiffPing;
      visSrc = visDst;
      visDst = ((p & 1) == 0) ? rtptVisPong : rtptVisPing;
    }
    if (profile) { [ce endEncoding]; submitStage("5b_svgf_atrous"); ce = [commands computeCommandEncoder]; }

    // Pass 5c (movie frames): plastic's mirror image of its neighbours smoothed within each face, as the
    // denoised path-traced reference shows it. An even number of passes leaves the result in rtptSpecPong.
    if (nativeExport && pipelines.rtptMovieSpecBlur) {
      [ce setComputePipelineState:pipelines.rtptMovieSpecBlur];
      [ce setBuffer:rtptFloorTiles offset:0 atIndex:1];
      [ce setTexture:rtptPosId[cur] atIndex:0];
      [ce setTexture:rtptNorm[cur] atIndex:1];
      [ce setTexture:rtptMat atIndex:2];
      // Four face passes (short reach, stop at the reflection's own edges), then six lobe passes that reach as far as
      // each pixel's reflection spreads at its hit distance.
      const uint32_t blurSteps[10] = {2u, 4u, 8u, 16u, 0x80000004u, 0x80000008u, 0x80000010u, 0x80000020u, 0x80000040u, 0x80000080u};
      for (int b = 0; b < 10; b++) {
        ru.params.y = blurSteps[b];
        [ce setBytes:&ru length:sizeof(ru) atIndex:0];
        [ce setTexture:(b % 2 == 0) ? rtptSpecPong : rtptSpecPing atIndex:3];
        [ce setTexture:(b % 2 == 0) ? rtptSpecPing : rtptSpecPong atIndex:4];
        [ce dispatchThreadgroupsWithIndirectBuffer:rtptTileIndirect indirectBufferOffset:32 threadsPerThreadgroup:tg];
      }
      if (profile) { [ce endEncoding]; submitStage("5c_movie_spec"); ce = [commands computeCommandEncoder]; }
    }

    // Pass 6a: Native SRAM TAA (1:1) OR Sub-Pixel Halton TAAU (traceW x traceH -> full width x height!)
    // Pure floor pixels evaluate the unjittered World-Space Floor Plate directly at full display resolution!
    const uint32_t resolveDeltaDiv = (traceW > 640 || traceH > 640) ? 3u : 2u;
    const uint32_t resolveDeltaW = static_cast<uint32_t>(std::max(1, (traceW + static_cast<int>(resolveDeltaDiv) - 1) / static_cast<int>(resolveDeltaDiv)));
    const uint32_t resolveDeltaH = static_cast<uint32_t>(std::max(1, (traceH + static_cast<int>(resolveDeltaDiv) - 1) / static_cast<int>(resolveDeltaDiv)));
    ru.plateRect = simd_make_uint4(resolveDeltaW, resolveDeltaH, resolveDeltaDiv, 0u);
    if (!taauActive) {
      [ce setComputePipelineState:pipelines.rtptResolveTaa];
      [ce setBytes:&ru length:sizeof(ru) atIndex:0];
      [ce setTexture:rtptPosId[cur] atIndex:0];
      [ce setTexture:rtptNorm[cur] atIndex:1];
      [ce setTexture:rtptMat atIndex:2];
      [ce setTexture:rtptMotion atIndex:3];
      [ce setTexture:diffSrc atIndex:4];
      [ce setTexture:rtptSpecPong atIndex:5];
      [ce setTexture:rtptTaa[prev] atIndex:6];
      [ce setTexture:rtptTaa[cur] atIndex:7];
      [ce setTexture:rtptDi[cur] atIndex:8];
      [ce setTexture:visSrc atIndex:9];
      [ce setTexture:rtptHLen[cur] atIndex:10];
      [ce setTexture:rtptFloorPlateInnerFilt atIndex:11];
      [ce setTexture:rtptFloorPlateOuterFilt atIndex:12];
      [ce setTexture:rtptFloorDeltaHalf[0] atIndex:13];
      [ce setTexture:rtptMsaaId atIndex:14];
      [ce dispatchThreadgroups:traceTgGrid threadsPerThreadgroup:tg];
    } else {
      // Re-modulate once per trace pixel into dead rtptDiffRaw (zero extra VRAM!), then resolve at full display res!
      [ce setComputePipelineState:pipelines.rtptReModulateTrace];
      [ce setBytes:&ru length:sizeof(ru) atIndex:0];
      [ce setTexture:rtptPosId[cur] atIndex:0];
      [ce setTexture:rtptNorm[cur] atIndex:1];
      [ce setTexture:rtptMat atIndex:2];
      [ce setTexture:diffSrc atIndex:3];
      [ce setTexture:rtptSpecPong atIndex:4];
      [ce setTexture:rtptDiffRaw atIndex:5];
      [ce setTexture:rtptDi[cur] atIndex:6];
      [ce setTexture:visSrc atIndex:7];
      [ce setTexture:rtptHLen[cur] atIndex:8];
      [ce setTexture:rtptMotion atIndex:9];
      [ce setTexture:rtptFloorPlateInnerFilt atIndex:10];
      [ce setTexture:rtptFloorPlateOuterFilt atIndex:11];
      [ce setTexture:rtptFloorDeltaHalf[0] atIndex:12];
      [ce dispatchThreads:traceGrid threadsPerThreadgroup:tg];

      [ce setComputePipelineState:pipelines.rtptResolveTaau];
      [ce setBytes:&ru length:sizeof(ru) atIndex:0];
      [ce setTexture:rtptDiffRaw atIndex:0];
      [ce setTexture:rtptMotion atIndex:1];
      [ce setTexture:rtptTaa[prev] atIndex:2];
      [ce setTexture:rtptTaa[cur] atIndex:3];
      [ce setTexture:rtptFloorPlateInnerFilt atIndex:4];
      [ce setTexture:rtptFloorPlateOuterFilt atIndex:5];
      [ce setTexture:rtptFloorDeltaHalf[0] atIndex:6];
      [ce setTexture:rtptPosId[cur] atIndex:7];
      [ce setTexture:rtptMsaaId atIndex:8];
      [ce setTexture:rtptNorm[cur] atIndex:9];
      [ce setTexture:rtptMat atIndex:10];
      [ce setTexture:diffSrc atIndex:11];
      [ce setTexture:visSrc atIndex:12];
      [ce setTexture:rtptSpecPong atIndex:13];
      [ce dispatchThreads:outGrid threadsPerThreadgroup:tg];
    }
    [ce endEncoding];
    submitStage("6a_resolve_taa");
  }

  // Pass 6b: Present to BGRA8Unorm_sRGB target + selection outline
  {
    MTLRenderPassDescriptor* pass = [MTLRenderPassDescriptor new];
    pass.colorAttachments[0].texture = target;
    pass.colorAttachments[0].loadAction = MTLLoadActionDontCare;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    id<MTLRenderCommandEncoder> enc = [commands renderCommandEncoderWithDescriptor:pass];
    [enc setRenderPipelineState:pipelines.rtptPresent];
    [enc setFragmentBytes:&ru length:sizeof(ru) atIndex:0];
    [enc setFragmentTexture:rtptTaa[cur] atIndex:0];
    [enc setFragmentTexture:mask ? mask : rtptTaa[cur] atIndex:1];
    [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [enc endEncoding];
  }

  // Keep pick map & previous-frame pose state synchronized.
  drewFrame = true, idsReady = false, lastSlot = slot, lastCamera = camera;
  lastList.swap(list);
  lastSeen.swap(seen);

  if (updatePoses && rtptPoses[curPoseSlot]) {
    rtptPrevPoseSlot = curPoseSlot;
    rtptHasPrevPose = true;
  }

  rtptPrevViewProj = vpUnjittered;
  rtptPrevJitter[0] = jx;
  rtptPrevJitter[1] = jy;
  rtptHasHistory = true;
  rtptLastChange = lastChange;
  rtptFrameIdx++;
  if (!useScreenFloor) rtptFloorPlateFrame += (rtptFloorPlateValid && !geoMoved && camStill) ? 4u : 1u;

  dispatch_semaphore_t done = inFlight;
  std::atomic<double>* gpu = &gpuMs;
  id<MTLCommandBuffer> firstOfFrame = frameFirstCommands;
  const bool logOverlap = glassOverlap && std::getenv("BM_RTPT_GLASS_OVERLAP_LOG") != nullptr;
  const uint64_t logFrame = rtptFrameIdx;
  [commands addCompletedHandler:^(id<MTLCommandBuffer> finished) {
    // A split frame (BM_RTPT_GLASS_OVERLAP_SPLIT) is timed from its first buffer's start to the last buffer's end.
    const double start = firstOfFrame ? firstOfFrame.GPUStartTime : finished.GPUStartTime;
    gpu->store((finished.GPUEndTime - start) * 1000.0);
    if (logOverlap && logFrame % (std::getenv("BM_RTPT_GLASS_OVERLAP_LOG")[0] == 'a' ? 1 : 30) == 0)
      std::fprintf(stderr, "[glass-overlap] frame %llu: frame %.2f ms%s, glass buffer starts at +%.2f, ends at +%.2f ms\n",
                   (unsigned long long)logFrame, (finished.GPUEndTime - start) * 1e3, firstOfFrame ? " (split)" : "",
                   (rtptGlassGpuStart - start) * 1e3, (rtptGlassGpuEnd - start) * 1e3);
    dispatch_semaphore_signal(done);
  }];
  // Completion/presentation callbacks own only this small record and shared log.
  const auto coreLog = rtptCoreLog;
  RtptCoreFrameRecord coreRecord;
  if (coreLog) {
    coreRecord.sequence = coreLog->nextSequence();
    coreRecord.mask = rtptOptimizationMask();
    coreRecord.frame = ru.size.z; coreRecord.still = ru.size.w;
    coreRecord.width = uint32_t(width); coreRecord.height = uint32_t(height);
    coreRecord.traceWidth = uint32_t(traceW); coreRecord.traceHeight = uint32_t(traceH);
    coreRecord.maxSamples = ru.params.x;
    coreRecord.camera = rtptCoreHash(&ru.viewProjUnjittered, sizeof(ru.viewProjUnjittered));
    coreRecord.lighting = rtptCoreHash(&ru.lights, sizeof(ru.lights));
    coreRecord.lighting = rtptCoreHash(&ru.rig, sizeof(ru.rig), coreRecord.lighting);
    coreRecord.lighting = rtptCoreHash(&ru.background, sizeof(ru.background), coreRecord.lighting);
    coreRecord.revision = lastChange;
    coreRecord.split = profile; coreRecord.drawable = (drawable != nil);
    coreRecord.cpuMs = std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-started).count();
    coreRecord.waitMs = coreWaitMs;
    [commands addCompletedHandler:^(id<MTLCommandBuffer> finished) {
      const double duration = (finished.GPUEndTime-finished.GPUStartTime)*1000.0;
      coreLog->complete(coreRecord, finished.status == MTLCommandBufferStatusCompleted, duration);
    }];
    if (drawable) [drawable addPresentedHandler:^(id<MTLDrawable> shown) {
      coreLog->present(coreRecord, shown.presentedTime);
    }];
  }
  if (drawable) [commands presentDrawable:drawable];
  [commands commit];

  stats.submitted = true;
  stats.pathSamples = rtptStillFrames;
  stats.settling = (rtptStillFrames < maxSamples);
  stats.cpuMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - started).count();
  if (!drawable) {
    [commands waitUntilCompleted];
    // A split frame (BM_RTPT_GLASS_OVERLAP_SPLIT) runs as two main-queue buffers: time it from the first one's start.
    stats.gpuMs = (commands.GPUEndTime - (frameFirstCommands ? frameFirstCommands.GPUStartTime : commands.GPUStartTime)) * 1000.0;
    drewOffscreen = true;
  }
  return stats;
}

}  // namespace bmr
