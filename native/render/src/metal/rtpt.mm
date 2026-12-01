// Real-Time Path Tracing (RTPT): Adaptive Control-Variate Direct Studio Lighting +
// SHaRC World-Space Radiance Cache + Separate Dual-Lobe Bounded-VNDF Clearcoat/Glossy RT +
// Full-Res Contact-Sharp Floor Shadow Catcher + Deterministic-Fresnel 16-Bounce Glass RT +
// Demodulated SVGF 5-Tap A-Trous + SRAM Halton TAA / Unbiased Progressive Convergence.
#import "metal/impl.h"
#import "metal/path_impl.h"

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

constexpr uint32_t kRtptSharcCap = 262144u;

// Must match RtptUniforms in shaders/rtpt.metal field for field.
struct RtptUniformsGpu {
  simd_float4x4 viewProjJittered;
  simd_float4x4 viewProjUnjittered;
  simd_float4x4 prevViewProj;
  simd_float4 eye;
  simd_float4 right;
  simd_float4 up;
  simd_float4 forward;
  simd_float4 lights[4];
  simd_float4 rig;
  simd_float4 background;
  simd_float4 floorPlane;
  simd_float4 floorCentre;
  simd_float4 sceneMin;
  simd_float4 sceneMax;
  simd_float4 glass;
  simd_float4 jitter;
  simd_float4 selection;
  simd_uint4 size;
  simd_uint4 flags;
  simd_uint4 params;
  simd_uint4 outSize;
  simd_float4 movedMin;
  simd_float4 movedMax;
  simd_float4 plateInner;   // xy: minXZ, zw: invSpanXZ
  simd_float4 plateOuter;   // xy: minXZ, zw: invSpanXZ
  simd_float4 moverMin;     // xyz: active movers (0x01) AABB min, w: hasMovers (>0.5)
  simd_float4 moverMax;     // xyz: active movers (0x01) AABB max, w: plateFullReset (>0.5)
  simd_float4 dirtyMin;     // xyz: lifted (invalidated settled) AABB min, w: hasLifted (>0.5)
  simd_float4 dirtyMax;     // xyz: lifted (invalidated settled) AABB max, w: hasSeating (>0.5)
  simd_float4 seatMin;      // xyz: seating (0x04) AABB min, w: unused
  simd_float4 seatMax;      // xyz: seating (0x04) AABB max, w: unused
  simd_uint4 plateParams;   // x: innerRes, y: outerRes, z: settledMask (0x02 or 0x06), w: plateFrameIdx
  simd_uint4 plateRect;     // xy: dispatch origin (texels), zw: tier (0=inner, 1=outer) | mode (0=full, 1=dirty, 2=refine)
};

struct RtptPrevPoseGpu {
  simd_float4 r0, r1, r2;
};

struct RtptSharcAccumGpu {
  uint32_t key, radR, radG, radB, count, pad0, pad1, pad2;
};

struct RtptSharcResolvedGpu {
  simd_float4 radSamples;
  simd_uint4 keyAge;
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
  id<MTLTexture> target = drawable ? drawable.texture : final;
  if (!target || width < 1 || height < 1 || !pipelines.rtptGbufOpaque || !pipelines.rtptGbufGlass ||
      !pipelines.rtptGbufFloor || !pipelines.rtptPresent || !pipelines.rtptSharcResolve ||
      !pipelines.rtptDirectPass || !pipelines.rtptFloorPlateBake || !pipelines.rtptFloorPlateAbsorb ||
      !pipelines.rtptTraceFloor || !pipelines.rtptTraceGiQuarter ||
      !pipelines.rtptUpsampleGi || !pipelines.rtptTraceSpec || !pipelines.rtptTraceGlass ||
      !pipelines.rtptSvgfTemporal || !pipelines.rtptSvgfAtrous || !pipelines.rtptSvgfAtrousDiff ||
      !pipelines.rtptResolveTaa || !pipelines.rtptReModulateTrace || !pipelines.rtptResolveTaau) {
    return stats;
  }

  if (!ptInitTried) {
    ptInitTried = true;
    std::string err;
    ptScene = PathScene::create(&err);
  }
  if (!ptScene) return stats;

  const bool sceneChanged = (ptSceneRevision != lastChange);

  id<MTLDevice> dev = device->device;

  // Choose internal trace resolution:
  // - Offline 1-SPP movie export (options.exportOneSpp): 100% native 1:1 up to 1080p (<= 2.2M px)!
  // - Interactive viewport & benchmarks: 100% native 1:1 up to ~720p (<= 1.1M px), and crisp Quality TAAU on Retina/4K.
  double traceScale = 1.0;
  const bool nativeExport = options.exportOneSpp;
  const double totalPx = static_cast<double>(width) * static_cast<double>(height);
  const double nativeLimitPx = nativeExport ? 2200000.0 : 1100000.0;
  const double targetTracePx = nativeExport ? 2100000.0 : ((scene.where.size() > 800u) ? 1000000.0 : 1150000.0);
  if (const char* envScale = std::getenv("BM_RTPT_SCALE")) {
    const double s = std::atof(envScale);
    if (s >= 0.30 && s <= 1.0) traceScale = s;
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
    const MTLTextureUsage rwUsage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
    rtptDepth = mkTex(traceW, traceH, MTLPixelFormatDepth32Float, MTLTextureUsageRenderTarget);
    for (int i = 0; i < 2; i++) {
      rtptPosId[i] = mkTex(traceW, traceH, MTLPixelFormatRGBA32Float, gbufUsage);
      rtptNorm[i] = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, gbufUsage);
      rtptDi[i] = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
      rtptDiffHist[i] = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
      rtptSpecHist[i] = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
      rtptMoments[i] = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
      rtptHLen[i] = mkTex(traceW, traceH, MTLPixelFormatRG16Float, rwUsage);
      rtptTaa[i] = mkTex(width, height, MTLPixelFormatRGBA16Float, rwUsage);
    }
    rtptMat = mkTex(traceW, traceH, MTLPixelFormatRGBA8Unorm, gbufUsage);
    rtptMotion = mkTex(traceW, traceH, MTLPixelFormatRG16Float, gbufUsage);
    rtptGiQuarter = mkTex((traceW + 1) / 2, (traceH + 1) / 2, MTLPixelFormatRGBA16Float, rwUsage);
    rtptDiffRaw = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
    rtptSpecRaw = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
    rtptDiffPing = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
    rtptSpecPing = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
    rtptDiffPong = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
    rtptSpecPong = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float, rwUsage);
    rtptVisPing = mkTex(traceW, traceH, MTLPixelFormatRG16Float, rwUsage);
    rtptVisPong = mkTex(traceW, traceH, MTLPixelFormatRG16Float, rwUsage);
    rtptFloorDelta = mkTex(traceW, traceH, MTLPixelFormatRG16Float, rwUsage);
    if (!rtptFloorPlateInner) {
      rtptFloorPlateInner = mkTex(1024, 1024, MTLPixelFormatRGBA16Float, rwUsage);
      rtptFloorPlateOuter = mkTex(512, 512, MTLPixelFormatRGBA16Float, rwUsage);
      rtptFloorPlateValid = false;
    }

    const NSUInteger tilesX = static_cast<NSUInteger>((traceW + 7) / 8);
    const NSUInteger tilesY = static_cast<NSUInteger>((traceH + 7) / 8);
    const NSUInteger tileBytes = std::max<NSUInteger>(tilesX * tilesY * sizeof(uint32_t), 16);
    rtptGlassTiles = [dev newBufferWithLength:tileBytes options:MTLResourceStorageModePrivate];
    rtptOpaqueTiles = [dev newBufferWithLength:tileBytes options:MTLResourceStorageModePrivate];
    rtptFloorTiles = [dev newBufferWithLength:tileBytes options:MTLResourceStorageModePrivate];
    rtptSpecTiles = [dev newBufferWithLength:tileBytes options:MTLResourceStorageModePrivate];
    if (!rtptTileIndirect) {
      const uint32_t initArgs[16] = {
          0u, 1u, 1u, 0u,  // offset  0: glassTiles
          0u, 1u, 1u, 0u,  // offset 16: opaqueTiles
          0u, 1u, 1u, 0u,  // offset 32: floorTiles
          0u, 1u, 1u, 0u,  // offset 48: specTiles
      };
      rtptTileIndirectZero = [dev newBufferWithBytes:initArgs length:sizeof(initArgs) options:MTLResourceStorageModeShared];
      rtptTileIndirect = [dev newBufferWithLength:sizeof(initArgs) options:MTLResourceStorageModePrivate];
    }

    if (!rtptSharcAccum) {
      rtptSharcAccum = [dev newBufferWithLength:kRtptSharcCap * sizeof(RtptSharcAccumGpu) options:MTLResourceStorageModePrivate];
      rtptSharcResolved = [dev newBufferWithLength:kRtptSharcCap * sizeof(RtptSharcResolvedGpu) options:MTLResourceStorageModePrivate];
      id<MTLCommandBuffer> initCmd = [device->queue commandBuffer];
      id<MTLBlitCommandEncoder> blit = [initCmd blitCommandEncoder];
      [blit fillBuffer:rtptSharcAccum range:NSMakeRange(0, rtptSharcAccum.length) value:0];
      [blit fillBuffer:rtptSharcResolved range:NSMakeRange(0, rtptSharcResolved.length) value:0];
      [blit endEncoding];
      [initCmd commit];
      [initCmd waitUntilCompleted];
    }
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
    add(seen, g, Detail::Box, inView[g].byDetail[2]);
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

  dispatch_semaphore_wait(inFlight, DISPATCH_TIME_FOREVER);
  frame++;
  const int slot = static_cast<int>(frame % 3);
  flush(slot);

  // Maintain triple-buffered per-piece transforms & hardware TLAS instance masks:
  //   0x01 = active mover (flying/translating/rotating piece)
  //   0x02 = settled piece (baked into World-Space Floor Plate P)
  //   0x04 = newly seated piece (absorbing into P on this frame, then becomes 0x02 next frame)
  const uint32_t pieceCount = static_cast<uint32_t>(scene.where.size());
  bool bigSceneJump = false;
  bm::Box movedBox, moverBox, seatBox, liftedBox;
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
                if (prevMask == 0x02u || prevMask == 0x04u) mergePoseInto(liftedBox, pr.r0, pr.r1, pr.r2, partBounds);
              }
              if (visNow != 0u) {
                mergePoseInto(movedBox, r0, r1, r2, partBounds);
                // Newly appeared visible piece: absorb immediately via seating mask 0x04.
                nextMask = 0x04u;
                mergePoseInto(seatBox, r0, r1, r2, partBounds);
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
                if (prevMask == 0x02u || prevMask == 0x04u) mergePoseInto(liftedBox, pr.r0, pr.r1, pr.r2, partBounds);
                nextMask = 0x01u;
                mergePoseInto(moverBox, r0, r1, r2, partBounds);
              } else if (prevMask == 0x01u) {
                // Piece was flying last frame and stopped at its seat this frame!
                nextMask = 0x04u;
                mergePoseInto(seatBox, r0, r1, r2, partBounds);
              } else {
                nextMask = 0x02u;
              }
            }
          }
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
    liftedBox = {};
  }
  id<MTLBuffer> prevPoseBuf = (rtptHasPrevPose && rtptPrevPoseSlot >= 0) ? rtptPoses[rtptPrevPoseSlot] : rtptPoses[curPoseSlot];

  // Create command buffer early and encode ring-buffered fast TLAS update directly into it
  // (zero separate command buffer, zero waitUntilCompleted CPU stall, zero per-frame Metal allocs).
  id<MTLCommandBuffer> commands = [device->queue commandBuffer];
  PathScene::Impl& ps = ptScene->impl();
  if (sceneChanged || maskChanged) {
    ps.prepareInto(scene, *meshes, commands, slot, true, &rtptPieceMask);
    ptSceneRevision = lastChange;
  }

  // Halton(2, 3) subpixel jitter (16x native, 32x under TAAU for dense sub-pixel reconstruction!).
  const uint32_t jitterPeriod = taauActive ? 32u : 16u;
  const uint32_t jitterIdx = (rtptFrameIdx % jitterPeriod) + 1u;
  const float jx = (rtptFrameIdx == 0u && !rtptHasHistory) ? 0.0f : (halton(jitterIdx, 2u) - 0.5f);
  const float jy = (rtptFrameIdx == 0u && !rtptHasHistory) ? 0.0f : (halton(jitterIdx, 3u) - 0.5f);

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

  RtptUniformsGpu ru{};
  ru.viewProjJittered = vpJittered;
  ru.viewProjUnjittered = vpUnjittered;
  ru.prevViewProj = rtptHasHistory ? rtptPrevViewProj : vpUnjittered;
  ru.eye = rtptF4(camera.eye - scene.origin, std::tan(camera.fovY / 2));
  ru.right = rtptF4(right, static_cast<double>(width) / height);
  ru.up = rtptF4(up, camera.orthoHalfHeight);
  ru.forward = rtptF4(forward, camera.near);
  for (int i = 0; i < 4; i++) {
    ru.lights[i] = rtptF4(rig.toward[i], rig.strength[i] * (i == 0 ? 1.0f : kPathFillShare));
  }
  const double cosR = std::sqrt(1.0 - kRigSinSquared);
  ru.rig = simd_make_float4(kWorldStrength, kRigSinSquared, static_cast<float>(cosR), 1.0f);
  ru.background = simd_make_float4(options.background[0], options.background[1], options.background[2], kFloorSkyPower);
  ru.floorPlane = simd_make_float4(static_cast<float>(floorY), options.floor ? 1.0f : 0.0f, kFloorKeyShare, static_cast<float>(std::max(kFloorExtent, 20.0) * diagonal));
  ru.floorCentre = simd_make_float4(static_cast<float>(middle.x - scene.origin.x), static_cast<float>(middle.z - scene.origin.z), static_cast<float>(restModelH), 0.0f);
  const bm::Vec3 sMin = fitted.empty() ? bm::Vec3{-10, -10, -10} : (fitted.min - scene.origin - bm::Vec3{1, 1, 1});
  const bm::Vec3 sMax = fitted.empty() ? bm::Vec3{10, 10, 10} : (fitted.max - scene.origin + bm::Vec3{1, 1, 1});
  ru.sceneMin = rtptF4(sMin, sharcBase);
  ru.sceneMax = rtptF4(sMax, (lookChanged || bigSceneJump) ? 0.35f : (geoMoved ? 0.90f : 0.96f));
  ru.glass = simd_make_float4(kGlassIor, kGlassAbsorption, kGlassAbsorption / kPathGlassWall, kFloorThroughGlass);
  ru.jitter = simd_make_float4(jx, jy, rtptPrevJitter[0], rtptPrevJitter[1]);
  const simd_float3 accent = simd_make_float3(linearFromSrgb(kSelectionRgb[0]), linearFromSrgb(kSelectionRgb[1]), linearFromSrgb(kSelectionRgb[2]));
  ru.selection = simd_make_float4(accent.x, accent.y, accent.z, selected.empty() ? 0.0f : kSelectionWidth);
  ru.size = simd_make_uint4(static_cast<uint32_t>(traceW), static_cast<uint32_t>(traceH), rtptFrameIdx, rtptStillFrames);
  ru.flags = simd_make_uint4(ps.instances != nil ? 1u : 0u, rtptHasHistory ? 1u : 0u, geoMoved ? 1u : 0u, hasPlaceholders ? 1u : 0u);
  const uint32_t maxSamples = static_cast<uint32_t>(std::max(1, options.pathMaxSamples));
  const bool instantOneSpp = (!rtptHasHistory) || nativeExport;
  const bool giChecker = (rtptHasHistory && !geoMoved && !nativeExport);
  const bool camStill = camSame && rtptHasHistory && !lookChanged && !bigSceneJump;
  const bool hasMovedBox = geoMoved && !bigSceneJump && !movedBox.empty();
  const bool fullDynamic = geoMoved && (!hasMovedBox || bigSceneJump);
  const uint32_t modeBits = (options.clay ? 1u : 0u) | (instantOneSpp ? 2u : 0u) | (giChecker ? 4u : 0u) |
                            (camStill ? 8u : 0u) | (fullDynamic ? 16u : 0u);
  ru.params = simd_make_uint4(maxSamples, 1u, (geoMoved && rtptHasHistory && rtptHasPrevPose && prevPoseBuf != nil) ? 1u : 0u, pieceCount);
  ru.outSize = simd_make_uint4(static_cast<uint32_t>(width), static_cast<uint32_t>(height), taauActive ? 1u : 0u, modeBits);
  ru.movedMin = hasMovedBox ? rtptF4(movedBox.min, 1.0) : simd_make_float4(0.0f, 0.0f, 0.0f, 0.0f);
  ru.movedMax = hasMovedBox ? rtptF4(movedBox.max, 0.0) : simd_make_float4(0.0f, 0.0f, 0.0f, 0.0f);

  // Dual-tier World-Space Floor Plate bounds & invalidation check (holds across orbits AND flying pieces!).
  bool plateFullReset = !rtptFloorPlateValid || lookChanged || bigSceneJump ||
                        (std::abs(static_cast<float>(floorY) - rtptPlateFloorY) > 1e-3f);
  if (!plateFullReset) {
    for (int i = 0; i < 4; i++) {
      if (bm::dot(rig.toward[i], rtptPlateLights[i]) < 0.9999) {
        plateFullReset = true;
        break;
      }
    }
  }
  // Ensure all currently visible bricks (including staged bricks) lie within the Inner Floor Plate.
  if (!plateFullReset && !fitted.empty()) {
    const float sx0 = static_cast<float>(sMin.x), sz0 = static_cast<float>(sMin.z);
    const float sx1 = static_cast<float>(sMax.x), sz1 = static_cast<float>(sMax.z);
    if (sx0 < rtptPlateInnerMin[0] + 8.0f || sx1 > rtptPlateInnerMax[0] - 8.0f ||
        sz0 < rtptPlateInnerMin[1] + 8.0f || sz1 > rtptPlateInnerMax[1] - 8.0f) {
      plateFullReset = true;
    }
  }
  const float plateReach = std::clamp(static_cast<float>(restModelH * 3.2 + 40.0), 80.0f, std::max(static_cast<float>(restModelH * 3.8), 360.0f));
  if (plateFullReset) {
    const float innerPad = std::max(48.0f, static_cast<float>(restDiagonal * 0.25));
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
    // Full plate bake includes all visible pieces (0x02 | 0x04 = 0x06), so no incremental absorb/dirty needed.
    seatBox = {};
    liftedBox = {};
  }
  const bool hasMovers = !moverBox.empty();
  const bool hasSeating = !seatBox.empty() && !plateFullReset;
  const bool hasLifted = !liftedBox.empty() && !plateFullReset;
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
  ru.seatMin = hasSeating ? rtptF4(seatBox.min, 1.0) : simd_make_float4(0.0f, 0.0f, 0.0f, 0.0f);
  ru.seatMax = hasSeating ? rtptF4(seatBox.max, 0.0) : simd_make_float4(0.0f, 0.0f, 0.0f, 0.0f);
  ru.plateParams = simd_make_uint4(1024u, 512u, settledMask, rtptFloorPlateFrame);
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
    if (rtptFrameIdx == 15u) std::fprintf(stderr, "rtpt-prof %-18s %6.2f ms\n", label, ms);
    commands = [device->queue commandBuffer];
  };

  // Reset indirect tile counters (and SHaRC table on look switches) in one tiny blit pass.
  {
    id<MTLBlitCommandEncoder> blit = [commands blitCommandEncoder];
    [blit copyFromBuffer:rtptTileIndirectZero sourceOffset:0 toBuffer:rtptTileIndirect destinationOffset:0 size:64];
    if (lookChanged || bigSceneJump) {
      [blit fillBuffer:rtptSharcAccum range:NSMakeRange(0, rtptSharcAccum.length) value:0];
      [blit fillBuffer:rtptSharcResolved range:NSMakeRange(0, rtptSharcResolved.length) value:0];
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

  // ---- PASSES 3, 4, 5, 6: Compute Pipeline ----
  {
    const MTLSize traceGrid = MTLSizeMake(static_cast<NSUInteger>(traceW), static_cast<NSUInteger>(traceH), 1);
    const MTLSize traceTgGrid = MTLSizeMake((static_cast<NSUInteger>(traceW) + 7) / 8,
                                            (static_cast<NSUInteger>(traceH) + 7) / 8, 1);
    const MTLSize outGrid = MTLSizeMake(static_cast<NSUInteger>(width), static_cast<NSUInteger>(height), 1);
    id<MTLComputeCommandEncoder> ce = [commands computeCommandEncoder];

    // Pass 3: Exact Analytical Adaptive Control-Variate Direct Lighting + 8x8 Material Tile Classification
    [ce setComputePipelineState:pipelines.rtptDirectPass];
    [ce setBytes:&ru length:sizeof(ru) atIndex:0];
    bindScene(ce);
    [ce setBuffer:rtptTileIndirect offset:0 atIndex:5];
    [ce setBuffer:rtptGlassTiles offset:0 atIndex:6];
    [ce setBuffer:rtptOpaqueTiles offset:0 atIndex:7];
    [ce setBuffer:rtptFloorTiles offset:0 atIndex:8];
    [ce setBuffer:rtptSpecTiles offset:0 atIndex:9];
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

    // Pass 3b + 4a: Dual-Tier World-Space Floor Plate Update (Settled Only) + Exact Mover-Only Delta Floor Trace!
    if (options.floor) {
      auto boxFloorReach = [&](const bm::Box& bx) -> float {
        const float hTop = std::max(0.0f, static_cast<float>(floorY - bx.min.y));
        const float mHoriz = std::max(std::hypot(static_cast<float>(bx.max.x - bx.min.x), static_cast<float>(bx.max.z - bx.min.z)), 16.0f);
        return std::clamp(hTop * 1.8f + mHoriz * 1.2f + 40.0f, 48.0f, 220.0f);
      };
      auto dispatchPlateBox = [&](id<MTLComputePipelineState> pso, const bm::Box& bx, uint32_t tier, uint32_t mode) {
        const uint32_t res = (tier == 0u) ? 1024u : 512u;
        const simd_float4 rect = (tier == 0u) ? ru.plateInner : ru.plateOuter;
        const float r = boxFloorReach(bx);
        const float u0 = (static_cast<float>(bx.min.x) - r - rect.x) * rect.z;
        const float v0 = (static_cast<float>(bx.min.z) - r - rect.y) * rect.w;
        const float u1 = (static_cast<float>(bx.max.x) + r - rect.x) * rect.z;
        const float v1 = (static_cast<float>(bx.max.z) + r - rect.y) * rect.w;
        const int x0 = std::clamp(static_cast<int>(std::floor(u0 * res)), 0, static_cast<int>(res) - 1);
        const int y0 = std::clamp(static_cast<int>(std::floor(v0 * res)), 0, static_cast<int>(res) - 1);
        const int x1 = std::clamp(static_cast<int>(std::ceil(u1 * res)), 0, static_cast<int>(res) - 1);
        const int y1 = std::clamp(static_cast<int>(std::ceil(v1 * res)), 0, static_cast<int>(res) - 1);
        if (x1 < x0 || y1 < y0) return;
        RtptUniformsGpu pu = ru;
        pu.plateRect = simd_make_uint4(static_cast<uint32_t>(x0), static_cast<uint32_t>(y0), tier, mode);
        [ce setComputePipelineState:pso];
        [ce setBytes:&pu length:sizeof(pu) atIndex:0];
        bindScene(ce);
        [ce setTexture:(tier == 0u ? rtptFloorPlateInner : rtptFloorPlateOuter) atIndex:0];
        [ce dispatchThreads:MTLSizeMake(static_cast<NSUInteger>(x1 - x0 + 1), static_cast<NSUInteger>(y1 - y0 + 1), 1)
            threadsPerThreadgroup:tg];
      };

      // 3b-1: Absorb newly seated piece (0x04) cleanly into World-Space Floor Plate via exact delta (-V_0x02 * (1 - V_0x04))!
      if (hasSeating) {
        dispatchPlateBox(pipelines.rtptFloorPlateAbsorb, seatBox, 0u, 0u);
        dispatchPlateBox(pipelines.rtptFloorPlateAbsorb, seatBox, 1u, 0u);
      }

      // 3b-2: Bake full plate on reset, dirty sub-rect on settled lift-off, OR 1/8th strided refinement toward 128 SPP!
      if (plateFullReset) {
        for (uint32_t tier = 0u; tier < 2u; tier++) {
          const NSUInteger res = (tier == 0u) ? 1024u : 512u;
          RtptUniformsGpu pu = ru;
          pu.plateRect = simd_make_uint4(0u, 0u, tier, 0u /* full */);
          [ce setComputePipelineState:pipelines.rtptFloorPlateBake];
          [ce setBytes:&pu length:sizeof(pu) atIndex:0];
          bindScene(ce);
          [ce setTexture:(tier == 0u ? rtptFloorPlateInner : rtptFloorPlateOuter) atIndex:0];
          [ce dispatchThreads:MTLSizeMake(res, res, 1) threadsPerThreadgroup:tg];
        }
      } else {
        if (hasLifted) {
          dispatchPlateBox(pipelines.rtptFloorPlateBake, liftedBox, 0u, 1u /* dirty rebake */);
          dispatchPlateBox(pipelines.rtptFloorPlateBake, liftedBox, 1u, 1u /* dirty rebake */);
        }
        // Strided 1/8th progressive refinement (skips converged texels weight >= 128 in 0 rays!).
        for (uint32_t tier = 0u; tier < 2u; tier++) {
          const NSUInteger res = (tier == 0u) ? 1024u : 512u;
          RtptUniformsGpu pu = ru;
          pu.plateRect = simd_make_uint4(0u, 0u, tier, 2u /* refine 1/8 */);
          [ce setComputePipelineState:pipelines.rtptFloorPlateBake];
          [ce setBytes:&pu length:sizeof(pu) atIndex:0];
          bindScene(ce);
          [ce setTexture:(tier == 0u ? rtptFloorPlateInner : rtptFloorPlateOuter) atIndex:0];
          [ce dispatchThreads:MTLSizeMake(res / 4u, res / 2u, 1) threadsPerThreadgroup:tg];
        }
      }
      if (profile) { [ce endEncoding]; submitStage("3b_floor_plate"); ce = [commands computeCommandEncoder]; }

      // 4a: Screen-Space Floor Read (Masked Dual-Tier Plate) + Exact Mover-Only (0x01) Correlated Shadow Delta!
      [ce setComputePipelineState:pipelines.rtptTraceFloor];
      [ce setBytes:&ru length:sizeof(ru) atIndex:0];
      bindScene(ce);
      [ce setBuffer:rtptFloorTiles offset:0 atIndex:5];
      [ce setTexture:rtptPosId[cur] atIndex:0];
      [ce setTexture:rtptFloorPlateInner atIndex:1];
      [ce setTexture:rtptFloorPlateOuter atIndex:2];
      [ce setTexture:rtptDiffRaw atIndex:3];
      [ce setTexture:rtptFloorDelta atIndex:4];
      [ce dispatchThreadgroupsWithIndirectBuffer:rtptTileIndirect indirectBufferOffset:32 threadsPerThreadgroup:tg];
      if (profile) { [ce endEncoding]; submitStage("4a_trace_floor"); ce = [commands computeCommandEncoder]; }
    }

    // Pass 4b-1: 100%-SIMD-Dense Checkerboard Control-Variate Half-Res GI -> Separated (bounceRgb, skyVis)
    {
      const NSUInteger qW = static_cast<NSUInteger>((traceW + 1) / 2);
      const NSUInteger qH = static_cast<NSUInteger>((traceH + 1) / 2);
      const NSUInteger dispW = giChecker ? ((qW + 1) / 2) : qW;
      [ce setComputePipelineState:pipelines.rtptTraceGiQuarter];
      [ce setBytes:&ru length:sizeof(ru) atIndex:0];
      bindScene(ce);
      [ce setBuffer:rtptSharcResolved offset:0 atIndex:5];
      [ce setBuffer:rtptSharcAccum offset:0 atIndex:6];
      [ce setTexture:rtptPosId[cur] atIndex:0];
      [ce setTexture:rtptNorm[cur] atIndex:1];
      [ce setTexture:rtptDi[cur] atIndex:2];
      [ce setTexture:rtptGiQuarter atIndex:3];
      [ce dispatchThreads:MTLSizeMake(dispW, qH, 1) threadsPerThreadgroup:tg];
      if (profile) { [ce endEncoding]; submitStage("4b1_gi_quarter"); ce = [commands computeCommandEncoder]; }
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
      [ce dispatchThreadgroupsWithIndirectBuffer:rtptTileIndirect indirectBufferOffset:48 threadsPerThreadgroup:tg];
    }
    if (profile) { [ce endEncoding]; submitStage("4b2_up_spec"); ce = [commands computeCommandEncoder]; }

    // Pass 4c: Indirect Tile-Compacted Dielectric Glass RT (dispatches ONLY on tiles containing glass!)
    if (glassInView) {
      [ce setComputePipelineState:pipelines.rtptTraceGlass];
      [ce setBytes:&ru length:sizeof(ru) atIndex:0];
      bindScene(ce);
      [ce setBuffer:rtptSharcResolved offset:0 atIndex:5];
      [ce setBuffer:rtptSharcAccum offset:0 atIndex:6];
      [ce setBuffer:rtptGlassTiles offset:0 atIndex:7];
      [ce setTexture:rtptPosId[cur] atIndex:0];
      [ce setTexture:rtptNorm[cur] atIndex:1];
      [ce setTexture:rtptMat atIndex:2];
      [ce setTexture:rtptSpecRaw atIndex:3];
      [ce dispatchThreadgroupsWithIndirectBuffer:rtptTileIndirect indirectBufferOffset:0 threadsPerThreadgroup:tg];
      if (profile) { [ce endEncoding]; submitStage("4c_trace_glass"); ce = [commands computeCommandEncoder]; }
    }

    // Pass 2b: Resolve SHaRC atomic radiance updates (256-wide threadgroups -> ~0.09 ms!)
    [ce setComputePipelineState:pipelines.rtptSharcResolve];
    [ce setBytes:&ru length:sizeof(ru) atIndex:0];
    [ce setBuffer:rtptSharcAccum offset:0 atIndex:1];
    [ce setBuffer:rtptSharcResolved offset:0 atIndex:2];
    [ce dispatchThreads:MTLSizeMake(kRtptSharcCap, 1, 1) threadsPerThreadgroup:MTLSizeMake(256, 1, 1)];
    if (profile) { [ce endEncoding]; submitStage("2b_sharc_resolve"); ce = [commands computeCommandEncoder]; }

    // Pass 5a: 2D-Morton L2-Coherent Separated SVGF Temporal + Virtual-Depth Parallax Specular + SHaRC Disocclusion Bridge
    [ce setComputePipelineState:pipelines.rtptSvgfTemporal];
    [ce setBytes:&ru length:sizeof(ru) atIndex:0];
    [ce setBuffer:rtptSharcResolved offset:0 atIndex:1];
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
    [ce setTexture:rtptFloorDelta atIndex:17];
    [ce dispatchThreads:traceGrid threadsPerThreadgroup:tg];
    if (profile) { [ce endEncoding]; submitStage("5a_svgf_temporal"); ce = [commands computeCommandEncoder]; }

    // Pass 5b: Unified Joint Edge-Stopping A-Trous: Indirect GI (steps 1,2,4,8) + Direct Shadow Vis (steps 1,2,4,8) + Hit-Distance Specular (steps 1,2)!
    id<MTLTexture> diffSrc = rtptDiffHist[cur];
    id<MTLTexture> diffDst = rtptDiffPing;
    id<MTLTexture> visSrc = rtptVisPong;
    id<MTLTexture> visDst = rtptVisPing;
    const uint32_t steps[4] = {1u, 2u, 4u, 8u};
    const int numPasses = 4;
    ru.params.y = steps[0];
    [ce setComputePipelineState:pipelines.rtptSvgfAtrous];
    [ce setBytes:&ru length:sizeof(ru) atIndex:0];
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
    [ce dispatchThreads:traceGrid threadsPerThreadgroup:tg];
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
      [ce setTexture:diffSrc atIndex:2];
      [ce setTexture:diffDst atIndex:5];
      [ce setTexture:visSrc atIndex:6];
      [ce setTexture:visDst atIndex:7];
      [ce dispatchThreads:traceGrid threadsPerThreadgroup:tg];
      diffSrc = diffDst;
      diffDst = ((p & 1) == 0) ? rtptDiffPong : rtptDiffPing;
      visSrc = visDst;
      visDst = ((p & 1) == 0) ? rtptVisPong : rtptVisPing;
    }
    if (profile) { [ce endEncoding]; submitStage("5b_svgf_atrous"); ce = [commands computeCommandEncoder]; }

    // Pass 6a: Native SRAM TAA (1:1) OR Sub-Pixel Halton TAAU (traceW x traceH -> full width x height!)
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
      [ce dispatchThreads:traceGrid threadsPerThreadgroup:tg];

      [ce setComputePipelineState:pipelines.rtptResolveTaau];
      [ce setBytes:&ru length:sizeof(ru) atIndex:0];
      [ce setTexture:rtptDiffRaw atIndex:0];
      [ce setTexture:rtptMotion atIndex:1];
      [ce setTexture:rtptTaa[prev] atIndex:2];
      [ce setTexture:rtptTaa[cur] atIndex:3];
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
  rtptFloorPlateFrame++;

  dispatch_semaphore_t done = inFlight;
  std::atomic<double>* gpu = &gpuMs;
  [commands addCompletedHandler:^(id<MTLCommandBuffer> finished) {
    gpu->store((finished.GPUEndTime - finished.GPUStartTime) * 1000.0);
    dispatch_semaphore_signal(done);
  }];
  if (drawable) [commands presentDrawable:drawable];
  [commands commit];

  stats.submitted = true;
  stats.pathSamples = rtptStillFrames;
  stats.settling = (rtptStillFrames < maxSamples);
  stats.cpuMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - started).count();
  if (!drawable) {
    [commands waitUntilCompleted];
    stats.gpuMs = (commands.GPUEndTime - commands.GPUStartTime) * 1000.0;
    drewOffscreen = true;
  }
  return stats;
}

}  // namespace bmr
