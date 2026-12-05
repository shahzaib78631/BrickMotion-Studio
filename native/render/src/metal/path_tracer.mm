#import "metal/path_impl.h"

#include <cstdlib>
#include <algorithm>
#include <cmath>
#include "bmr/path_tracer.h"
#include "bmr/tolerances.h"

namespace bmr {

namespace {
/// As uniforms in path_trace.metal (PtUniforms).
struct PtUniformsGpu {
  simd_float4 eye, right, up, forward;
  simd_float4 lights[4];
  simd_float4 rig, background, floorPlane, glass;
  simd_uint4 size, seed;
};

simd_float4 f4(bm::Vec3 v, double w) { return simd_make_float4(static_cast<float>(v.x), static_cast<float>(v.y), static_cast<float>(v.z), static_cast<float>(w)); }

/// The camera's right, up and forward, as viewMatrix makes them.
void cameraBasis(const Camera& c, bm::Vec3& right, bm::Vec3& up, bm::Vec3& forward) {
  forward = c.target - c.eye;
  forward = bm::length(forward) > 1e-12 ? bm::normalized(forward) : bm::Vec3{0, 0, -1};
  right = bm::cross(forward, c.up);
  if (!(bm::length(right) > 1e-9)) right = bm::cross(forward, std::abs(forward.x) < 0.9 ? bm::Vec3{1, 0, 0} : bm::Vec3{0, 0, 1});
  right = bm::normalized(right);
  up = bm::cross(right, forward);
}
}  // namespace

struct PathTracer::Impl {
  Device* device = nullptr;
  id<MTLComputePipelineState> pipeline = nil;
};

std::unique_ptr<PathTracer> PathTracer::create(std::string* error) {
  Device* device = sharedDevice();
  if (!device) {
    if (error) *error = "no Metal device, or its shaders do not compile";
    return nullptr;
  }
  id<MTLFunction> function = [device->library newFunctionWithName:@"pathTrace"];
  NSError* failure = nil;
  id<MTLComputePipelineState> pipeline = function ? [device->device newComputePipelineStateWithFunction:function error:&failure] : nil;
  if (!pipeline) {
    if (error) *error = failure ? failure.localizedDescription.UTF8String : "no pathTrace kernel";
    return nullptr;
  }
  auto impl = std::make_unique<Impl>();
  impl->device = device;
  impl->pipeline = pipeline;
  return std::unique_ptr<PathTracer>(new PathTracer(std::move(impl)));
}

PathTracer::PathTracer(std::unique_ptr<Impl> impl) : impl_(std::move(impl)) {}
PathTracer::~PathTracer() = default;

double gPathLastGpuMs = 0;
double pathTracerLastGpuMs() { return gPathLastGpuMs; }

PathImage PathTracer::render(PathScene& pathScene, const Camera& camera, const PathOptions& o) {
  PathImage out;
  if (o.width <= 0 || o.height <= 0 || o.samples <= 0) return out;
  PathScene::Impl& s = pathScene.impl();
  id<MTLDevice> dev = impl_->device->device;
  const size_t pixels = static_cast<size_t>(o.width) * static_cast<size_t>(o.height);
  auto zeroed = [&]() {
    id<MTLBuffer> b = [dev newBufferWithLength:pixels * sizeof(simd_float4) options:MTLResourceStorageModeShared];
    std::fill_n(static_cast<float*>(b.contents), pixels * 4, 0.0f);
    return b;
  };
  id<MTLBuffer> accum = zeroed(), catcher = zeroed(), sky = zeroed(), albedo = zeroed(), normal = zeroed();

  PtUniformsGpu u{};
  bm::Vec3 right, up, forward;
  cameraBasis(camera, right, up, forward);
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
  u.seed = simd_make_uint4(static_cast<uint32_t>(o.seed), static_cast<uint32_t>(o.seed >> 32), (hasScene ? 1u : 0u) | (std::getenv("BM_PT_SPLIT") ? (static_cast<uint32_t>(std::atoi(std::getenv("BM_PT_SPLIT"))) & 15u) << 8 : 0u),  // diagnostic split
                           kPathMaxBounces);

  // Foundation test 3 (BM_PT_STORE=<mode>:<cell LDU>[:<cap>[:<cell px>]]): an ideal light store, kept between
  // renders. Modes: build (cleared first, full paths, at most <cap> samples a record), read, readsky, update (one
  // record a path, the tail reads the store; past <cap> samples a moving average), clear. <cell px>: cells grow with
  // distance to about that many pixels at BM_PT_STORE_HREF rows (1200); 0 or absent: one size. BM_PT_STORE_STRIDE=k:
  // one pixel in k traces (the update's budget).
  static id<MTLBuffer> store = nil;
  constexpr size_t kStoreCap = size_t(1) << 23, kSlot = 32;
  static id<MTLBuffer> hits = nil;
  if (!hits) hits = [dev newBufferWithLength:16 options:MTLResourceStorageModeShared];
  std::memset(hits.contents, 0, 16);
  uint32_t storeMode = 0, storeCap = 0;
  float storeCell = 0, storePx = 0;
  bool storeClear = false;
  if (const char* st = std::getenv("BM_PT_STORE")) {
    std::vector<std::string> f;
    for (std::string v = st; ;) {
      const size_t c = v.find(':');
      f.push_back(v.substr(0, c));
      if (c == std::string::npos) break;
      v = v.substr(c + 1);
    }
    const std::string& mode = f[0];
    storeCell = f.size() > 1 ? std::strtof(f[1].c_str(), nullptr) : 1.0f;
    storeCap = f.size() > 2 ? static_cast<uint32_t>(std::atoi(f[2].c_str())) : 0u;
    storePx = f.size() > 3 ? std::strtof(f[3].c_str(), nullptr) : 0.0f;
    storeMode = mode == "build" ? 1u : mode == "read" ? 2u : mode == "readsky" ? 3u : mode == "update" ? 4u : 0u;
    storeClear = mode == "clear";
  }
  if (!store) store = [dev newBufferWithLength:kStoreCap * kSlot options:MTLResourceStorageModeShared];
  if (storeMode == 1u || storeClear) std::memset(store.contents, 0, kStoreCap * kSlot);
  if (storeClear) return out;
  u.seed.z |= (storeMode << 12) | (std::min(storeCap, 65535u) << 16);
  if (std::getenv("BM_PT_STORE_DEBUG")) u.seed.z |= 1u << 15;
  u.floorPlane.w = storeCell;
  const float href = std::getenv("BM_PT_STORE_HREF") ? std::strtof(std::getenv("BM_PT_STORE_HREF"), nullptr) : 1200.0f;
  u.up.w = storePx > 0 ? static_cast<float>(storePx * 2.0 * std::tan(camera.fovY / 2) / href) : 0.0f;
  u.forward.w = std::getenv("BM_PT_STORE_STRIDE") ? std::strtof(std::getenv("BM_PT_STORE_STRIDE"), nullptr) : 1.0f;

  // A few samples a dispatch, so no one command runs long; each pixel sums its own samples in order.
  const int perPass = std::max(1, std::min(o.samples, static_cast<int>(kPathRaysPerPass / pixels)));
  id<MTLCommandBuffer> last = nil, firstCmd = nil;
  for (int first = 0; first < o.samples; first += perPass) {
    u.size = simd_make_uint4(static_cast<uint32_t>(o.width), static_cast<uint32_t>(o.height), static_cast<uint32_t>(std::min(perPass, o.samples - first)), static_cast<uint32_t>(first));
    id<MTLCommandBuffer> commands = [impl_->device->queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = [commands computeCommandEncoder];
    [enc setComputePipelineState:impl_->pipeline];
    [enc setBytes:&u length:sizeof(u) atIndex:0];
    if (hasScene) {
      [enc setAccelerationStructure:s.instances atBufferIndex:1];
      for (const PartStructure& p : s.structures) {
        [enc useResource:p.structure usage:MTLResourceUsageRead];
        [enc useResource:p.vertices usage:MTLResourceUsageRead];
        [enc useResource:p.indices usage:MTLResourceUsageRead];
      }
      [enc setBuffer:s.instanceTable offset:0 atIndex:2];
      [enc setBuffer:s.meshTable offset:0 atIndex:3];
    }
    [enc setBuffer:s.materialTable offset:0 atIndex:4];
    [enc setBuffer:accum offset:0 atIndex:5];
    [enc setBuffer:catcher offset:0 atIndex:6];
    [enc setBuffer:albedo offset:0 atIndex:7];
    [enc setBuffer:normal offset:0 atIndex:8];
    [enc setBuffer:sky offset:0 atIndex:9];
    [enc setBuffer:store offset:0 atIndex:10];
    [enc setBuffer:hits offset:0 atIndex:11];
    [enc dispatchThreads:MTLSizeMake(static_cast<NSUInteger>(o.width), static_cast<NSUInteger>(o.height), 1) threadsPerThreadgroup:MTLSizeMake(8, 8, 1)];
    [enc endEncoding];
    [commands commit];
    if (!firstCmd) firstCmd = commands;
    last = commands;
  }
  [last waitUntilCompleted];
  gPathLastGpuMs = (last.GPUEndTime - firstCmd.GPUStartTime) * 1000.0;
  if (storeMode >= 2u && !std::getenv("BM_PT_STORE_QUIET")) {
    const auto* hc = static_cast<const uint32_t*>(hits.contents);
    std::fprintf(stderr, "[store] %s %.2f LDU: %u answered, %u missed (%.2f%% traced on)\n", storeMode == 4u ? "update" : "read", storeCell, hc[0], hc[1],
                 100.0 * hc[1] / std::max(1u, hc[0] + hc[1]));
  }
  if (storeMode == 1u || (storeMode == 4u && std::getenv("BM_PT_STORE_STATS"))) {
    const auto* w = static_cast<const uint32_t*>(store.contents);
    size_t used = 0;
    double samples = 0;
    for (size_t i = 0; i < kStoreCap; i++)
      if (w[i * 8]) used++, samples += reinterpret_cast<const float*>(w)[i * 8 + 1];
    std::fprintf(stderr, "[store] cell %.2f LDU: %zu records (%.1f MB at 32 B, %.1f%% of capacity), %.0f samples each on average\n",
                 storeCell, used, used * 32.0 / 1048576.0, 100.0 * used / kStoreCap, samples / std::max<size_t>(used, 1));
  }

  out.width = o.width, out.height = o.height;
  out.beauty.resize(pixels * 3), out.albedo.resize(pixels * 3), out.normal.resize(pixels * 3);
  const auto* a = static_cast<const simd_float4*>(accum.contents);
  const auto* c = static_cast<const simd_float4*>(catcher.contents);
  const auto* w = static_cast<const simd_float4*>(sky.contents);
  const auto* al = static_cast<const simd_float4*>(albedo.contents);
  const auto* n = static_cast<const simd_float4*>(normal.contents);
  const float inv = 1.0f / static_cast<float>(o.samples);
  for (size_t i = 0; i < pixels; i++) {
    const float floorShare = a[i].w;
    for (int k = 0; k < 3; k++) {
      // EyeSight's ground: the lights' shadow times the share of the white world seen, raised to kFloorSkyPower.
      const float lights = c[i].w > 0 ? c[i][k] / c[i].w : 1.0f, world = w[i].w > 0 ? w[i][k] / w[i].w : 1.0f;
      const float ratio = lights * std::pow(world, kFloorSkyPower);
      out.beauty[i * 3 + k] = (a[i][k] + floorShare * o.background[k] * ratio) * inv;
      out.albedo[i * 3 + k] = al[i][k] * inv;
    }
    const simd_float3 sum = simd_make_float3(n[i].x, n[i].y, n[i].z);
    const float len = simd_length(sum);
    for (int k = 0; k < 3; k++) out.normal[i * 3 + k] = len > 1e-6f ? sum[k] / len : 0.0f;
  }
  return out;
}

}  // namespace bmr
