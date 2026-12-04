#import "metal/path_impl.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include "bmr/tally_oracle.h"
#include "bmr/tolerances.h"

namespace bmr {

namespace {
/// As PtUniforms in path_trace.metal (and PtUniformsGpu in path_tracer.mm).
struct TlUniformsGpu {
  simd_float4 eye, right, up, forward;
  simd_float4 lights[4];
  simd_float4 rig, background, floorPlane, glass;
  simd_uint4 size, seed;
};
/// As TlParams in tally_oracle.metal.
struct TlParamsGpu {
  simd_uint4 work, seed;
};
constexpr int kSlots = 14;  // TlSlot::kTlSlots

simd_float4 f4(bm::Vec3 v, double w) { return simd_make_float4(static_cast<float>(v.x), static_cast<float>(v.y), static_cast<float>(v.z), static_cast<float>(w)); }

void basis(const Camera& c, bm::Vec3& right, bm::Vec3& up, bm::Vec3& forward) {
  forward = c.target - c.eye;
  forward = bm::length(forward) > 1e-12 ? bm::normalized(forward) : bm::Vec3{0, 0, -1};
  right = bm::cross(forward, c.up);
  if (!(bm::length(right) > 1e-9)) right = bm::cross(forward, std::abs(forward.x) < 0.9 ? bm::Vec3{1, 0, 0} : bm::Vec3{0, 0, 1});
  right = bm::normalized(right);
  up = bm::cross(right, forward);
}
}  // namespace

struct TallyOracle::Impl {
  Device* device = nullptr;
  id<MTLComputePipelineState> pipeline = nil, angular = nil;
  /// Runs `kernel` over the image, `primaries` times, into a fresh buffer of `slots` float4 a pixel.
  id<MTLBuffer> run(id<MTLComputePipelineState> kernel, int slots, PathScene& scene, const Camera& camera, const TallyOptions& o, double& ms);
};

std::unique_ptr<TallyOracle> TallyOracle::create(std::string* error) {
  Device* device = sharedDevice();
  if (!device) {
    if (error) *error = "no Metal device, or its shaders do not compile";
    return nullptr;
  }
  id<MTLFunction> function = [device->library newFunctionWithName:@"tallyOracle"];
  id<MTLFunction> angularFn = [device->library newFunctionWithName:@"tallyAngular"];
  NSError* failure = nil;
  id<MTLComputePipelineState> pipeline = function ? [device->device newComputePipelineStateWithFunction:function error:&failure] : nil;
  id<MTLComputePipelineState> angular = pipeline && angularFn ? [device->device newComputePipelineStateWithFunction:angularFn error:&failure] : nil;
  if (!pipeline || !angular) {
    if (error) *error = failure ? failure.localizedDescription.UTF8String : "no tallyOracle kernel";
    return nullptr;
  }
  auto impl = std::make_unique<Impl>();
  impl->device = device;
  impl->pipeline = pipeline;
  impl->angular = angular;
  return std::unique_ptr<TallyOracle>(new TallyOracle(std::move(impl)));
}

TallyOracle::TallyOracle(std::unique_ptr<Impl> impl) : impl_(std::move(impl)) {}
TallyOracle::~TallyOracle() = default;

id<MTLBuffer> TallyOracle::Impl::run(id<MTLComputePipelineState> kernel, int kSlots, PathScene& pathScene, const Camera& camera, const TallyOptions& o, double& gpuMs) {
  PathScene::Impl& s = pathScene.impl();
  id<MTLDevice> dev = device->device;
  const size_t pixels = static_cast<size_t>(o.width) * static_cast<size_t>(o.height);
  id<MTLBuffer> buf = [dev newBufferWithLength:pixels * kSlots * sizeof(simd_float4) options:MTLResourceStorageModeShared];
  std::fill_n(static_cast<float*>(buf.contents), pixels * kSlots * 4, 0.0f);

  TlUniformsGpu u{};
  bm::Vec3 right, up, forward;
  basis(camera, right, up, forward);
  u.eye = f4(camera.eye - s.origin, std::tan(camera.fovY / 2));
  u.right = f4(right, static_cast<double>(o.width) / o.height);
  u.up = f4(up, 0);
  u.forward = f4(forward, 0);
  const LightRig rig = studioLights(camera, o.lightsFollowCamera);
  for (int i = 0; i < 4; i++) u.lights[i] = f4(rig.toward[i], rig.strength[i] * (i == 0 ? 1.0f : kPathFillShare));
  u.rig = simd_make_float4(kWorldStrength, kRigSinSquared, std::sqrt(1.0f - kRigSinSquared), o.lights ? 1.0f : 0.0f);
  u.background = simd_make_float4(o.background[0], o.background[1], o.background[2], 1);
  u.floorPlane = simd_make_float4(s.floorY, o.floor ? 1.0f : 0.0f, kFloorKeyShare, 0);
  u.glass = simd_make_float4(kGlassIor, kGlassAbsorption, kGlassAbsorption / kPathGlassWall, kFloorThroughGlass);
  const bool hasScene = s.instances != nil;
  u.seed = simd_make_uint4(0, 0, hasScene ? 1u : 0u, kPathMaxBounces);
  u.size = simd_make_uint4(static_cast<uint32_t>(o.width), static_cast<uint32_t>(o.height), 1, 0);

  // About 2,000 rays a thread: bands of rows keep each command short.
  // The L1 kernel traces about 8x as many rays a thread, and more with more rays a cell: bands small
  // enough that no command buffer meets the GPU watchdog (a killed one drops its rows silently).
  const int heavy = kernel == angular ? 8 * std::max(1, o.fineRays) / 3 : 1;
  const int band = std::max(1, std::min(o.height, static_cast<int>(65536 / o.width) / std::max(1, heavy)));
  const auto t0 = std::chrono::steady_clock::now();
  NSMutableArray<id<MTLCommandBuffer>>* sent = [NSMutableArray array];
  for (int sample = 0; sample < o.primaries; sample++) {
    for (int row = 0; row < o.height; row += band) {
      TlParamsGpu p{};
      p.work = simd_make_uint4(static_cast<uint32_t>(o.indirect), static_cast<uint32_t>(o.ggx), static_cast<uint32_t>(sample), static_cast<uint32_t>(row));
      p.seed = simd_make_uint4(static_cast<uint32_t>(o.seed), static_cast<uint32_t>(o.seed >> 32), static_cast<uint32_t>(std::max(1, o.fineRays) | 1),  // odd: a majority, never a tie
                                 (static_cast<uint32_t>(o.bitSeed) & 0xffffu) | (static_cast<uint32_t>(std::max(1, o.coverLevels)) << 16) |
                                 (o.centrePrimary ? 0x80000000u : 0u));
      id<MTLCommandBuffer> commands = [device->queue commandBuffer];
      id<MTLComputeCommandEncoder> enc = [commands computeCommandEncoder];
      [enc setComputePipelineState:kernel];
      [enc setBytes:&u length:sizeof(u) atIndex:0];
      if (hasScene) {
        [enc setAccelerationStructure:s.instances atBufferIndex:1];
        for (const PartStructure& ps : s.structures) {
          [enc useResource:ps.structure usage:MTLResourceUsageRead];
          [enc useResource:ps.vertices usage:MTLResourceUsageRead];
          [enc useResource:ps.indices usage:MTLResourceUsageRead];
        }
        [enc setBuffer:s.instanceTable offset:0 atIndex:2];
        [enc setBuffer:s.meshTable offset:0 atIndex:3];
      }
      [enc setBuffer:s.materialTable offset:0 atIndex:4];
      [enc setBuffer:buf offset:0 atIndex:5];
      [enc setBytes:&p length:sizeof(p) atIndex:6];
      const int rows = std::min(band, o.height - row);
      [enc dispatchThreads:MTLSizeMake(static_cast<NSUInteger>(o.width), static_cast<NSUInteger>(rows), 1) threadsPerThreadgroup:MTLSizeMake(8, 8, 1)];
      [enc endEncoding];
      [commands commit];
      [sent addObject:commands];
    }
  }
  for (id<MTLCommandBuffer> c in sent) [c waitUntilCompleted];
  gpuMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
  for (id<MTLCommandBuffer> c in sent)
    if (c.status != MTLCommandBufferStatusCompleted) {
      std::fprintf(stderr, "tally: a command buffer failed (%s); the image is incomplete\n", c.error.localizedDescription.UTF8String);
      gpuMs = -1;  // callers must treat the image as invalid
      break;
    }

  return buf;
}

TallyImage TallyOracle::render(PathScene& pathScene, const Camera& camera, const TallyOptions& o) {
  TallyImage out;
  if (o.width <= 0 || o.height <= 0 || o.primaries <= 0) return out;
  const size_t pixels = static_cast<size_t>(o.width) * static_cast<size_t>(o.height);
  id<MTLBuffer> buf = impl_->run(impl_->pipeline, kSlots, pathScene, camera, o, out.gpuMs);
  out.width = o.width, out.height = o.height;
  const auto* d = static_cast<const simd_float4*>(buf.contents);
  const float inv = 1.0f / static_cast<float>(o.primaries);
  for (auto& v : out.variant) {
    v.width = o.width, v.height = o.height;
    v.beauty.assign(pixels * 3, 0.0f);
  }
  for (auto& l : out.ledger) l.assign(pixels * 3, 0.0f);
  out.openV0.assign(pixels, 0), out.openV1.assign(pixels, 0), out.diskOpen.assign(pixels, 0), out.opaqueShare.assign(pixels, 0);
  for (size_t i = 0; i < pixels; i++) {
    const simd_float4* px = d + i * kSlots;
    const simd_float4 c = px[5], w = px[6];
    for (int k = 0; k < 3; k++) {
      const float lights = c.w > 0 ? c[k] / c.w : 1.0f, world = w.w > 0 ? w[k] / w.w : 1.0f;
      const float ratio = lights * std::pow(world, kFloorSkyPower);
      for (int v = 0; v < TallyImage::kVariants; v++) {
        // As PathTracer::render: the floor's share of the samples times the background, darkened.
        out.variant[v].beauty[i * 3 + k] = (px[v][k] + px[v].w * o.background[k] * ratio) * inv;
      }
      for (int l = 0; l < TallyImage::kLedger; l++) out.ledger[l][i * 3 + k] = px[7 + l][k] * inv;
      // The floor's catcher goes in "other", as it is in the beauty.
      out.ledger[5][i * 3 + k] += px[0].w * o.background[k] * ratio * inv;
    }
    const simd_float4 op = px[13];
    out.opaqueShare[i] = op.z * inv;
    out.openV0[i] = op.z > 0 ? op.x / op.z : 0;
    out.openV1[i] = op.z > 0 ? op.y / op.z : 0;
    out.diskOpen[i] = op.z > 0 ? op.w / op.z : 0;
  }
  return out;
}

TallyAngularImage TallyOracle::renderAngular(PathScene& pathScene, const Camera& camera, const TallyOptions& o) {
  TallyAngularImage out;
  if (o.width <= 0 || o.height <= 0 || o.primaries <= 0) return out;
  constexpr int kAng = TallyAngularImage::kGrids + 4;  // kTlAngSlots
  constexpr int kV0 = TallyAngularImage::kGrids;
  const size_t pixels = static_cast<size_t>(o.width) * static_cast<size_t>(o.height);
  id<MTLBuffer> buf = impl_->run(impl_->angular, kAng, pathScene, camera, o, out.gpuMs);
  out.width = o.width, out.height = o.height;
  const auto* d = static_cast<const simd_float4*>(buf.contents);
  const float inv = 1.0f / static_cast<float>(o.primaries);
  for (auto& g : out.grid) {
    g.width = o.width, g.height = o.height;
    g.beauty.assign(pixels * 3, 0.0f);
  }
  out.opaqueShare.assign(pixels, 0);
  for (size_t i = 0; i < pixels; i++) {
    const simd_float4* px = d + i * kAng;
    const simd_float4 c = px[kV0 + 1], w = px[kV0 + 2];
    for (int k = 0; k < 3; k++) {
      const float lights = c.w > 0 ? c[k] / c.w : 1.0f, world = w.w > 0 ? w[k] / w.w : 1.0f;
      const float ratio = lights * std::pow(world, kFloorSkyPower);
      for (int g = 0; g <= kV0; g++) out.grid[g].beauty[i * 3 + k] = (px[g][k] + px[g].w * o.background[k] * ratio) * inv;
    }
    out.opaqueShare[i] = px[kV0 + 3].x * inv;
  }
  return out;
}

}  // namespace bmr
