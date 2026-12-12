// New-Era Universal Metal 3.1 Bindless Real-Time Path Tracing Host Pipeline (WorldRenderer).
// Directly accelerates native .glb / .gltf / .obj scenes with Metal 3.1 bindless PBR textures,
// alpha-cutout hardware RT, SHaRC multi-bounce GI, 16-bounce Beer-Lambert volume glass,
// Radiance .hdr skyboxes, 2D-Morton SVGF, direct-hit Halton TAAU, and ACES filmic tone mapping.
#import <Metal/Metal.h>
#import <QuartzCore/QuartzCore.h>
#import <MetalFX/MetalFX.h>
#include <simd/simd.h>

#include "bmr/world_renderer.h"
#include "bmr/tolerances.h"
#include "metal/device.h"

#include "rtpt_core/config.h"
#include "rtpt_core/telemetry.h"
#include <algorithm>
#include <stdexcept>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <vector>
#if defined(__aarch64__)
#include <arm_neon.h>
#endif

namespace bmr {
namespace {

constexpr uint32_t kWrSharcCap = 262144u;

// Must match WrMeshGpu in shaders/rtpt_world.metal.
struct WrMeshGpuHost {
  uint64_t vertices;
  uint64_t indices;
  uint32_t material;
  uint32_t flags;
};
static_assert(sizeof(WrMeshGpuHost) == 24);

// Must match WrInstanceGpu in shaders/rtpt_world.metal.
struct WrInstanceGpuHost {
  simd_float4 model0, model1, model2, model3;
  simd_float4 ncol0, ncol1, ncol2;
  uint32_t meshIndex;
  uint32_t material;
  uint32_t flags;  // bit 0: alphaMask, bit 1: doubleSided, bit 2: glass
  uint32_t pad0;
};
static_assert(sizeof(WrInstanceGpuHost) == 128);

// Must match WrMaterialGpu in shaders/rtpt_world.metal (Metal 3.1 bindless texture handles).
struct WrMaterialGpuHost {
  uint64_t albedoTex;
  uint64_t normalTex;
  uint64_t mrTex;
  uint64_t emissiveTex;
  uint64_t alphaTex;
  uint64_t coatTex;  // clearcoat factor mask (R)
  simd_float4 baseColor;
  simd_float4 emissive;
  simd_float4 pbr;
  simd_float4 glass;
  simd_float4 attenuation;
  simd_float4 meanAlbedo;
  simd_float4 uvScale;
  simd_float4 sheen;  // rgb: sheenColor, w: sheenRoughness (KHR_materials_sheen)
};
static_assert(sizeof(MTLResourceID) == 8);
static_assert(sizeof(WrMaterialGpuHost) == 176);

// Must match WrUniforms in shaders/rtpt_world.metal field for field.
struct WrUniformsGpu {
  simd_float4x4 viewProjJittered;
  simd_float4x4 viewProjUnjittered;
  simd_float4x4 prevViewProj;
  simd_float4 eye;
  simd_float4 right;
  simd_float4 up;
  simd_float4 forward;
  simd_float4 sun;
  simd_float4 sky;
  simd_float4 studioLights[4];
  simd_float4 background;
  simd_float4 sceneMin;
  simd_float4 sceneMax;
  simd_float4 jitter;
  simd_uint4 size;
  simd_uint4 flags;
  simd_uint4 params;
  simd_uint4 outSize;
  simd_float4 grade;  // x: contrast, y: saturation, z: curve (0 neutral, 1 ACES, 2 standard), w: unused
  simd_float4 sunColor;  // rgb: sun colour (unit luminance), w: 1 when the sun was extracted from the HDR
};

// Must match WrCine in shaders/rtpt_world.metal field for field.
struct WrCineGpu {
  simd_float4 fog;        // x: extinction at base height, y: height falloff, z: base height, w: HG g
  simd_float4 fogAlbedo;  // rgb: albedo, w: sky fog distance
  simd_float4 sunE;       // rgb: sun irradiance the fog scatters
  simd_float4 shafts;     // x: strength, y: facing fade
  simd_float4 bloom;      // x: strength, y: levels
  simd_float4 lift;       // rgb, w: grade on
  simd_float4 gamma;
  simd_float4 gain;
};

struct WrSharcAccumGpu {
  uint32_t key, radR, radG, radB, count, pad0, pad1, pad2;
};

struct WrSharcResolvedGpu {
  simd_float4 radSamples;
  simd_uint4 keyAge;
};

struct WrGpuMesh {
  id<MTLBuffer> vertices = nil;
  id<MTLBuffer> indices = nil;
  id<MTLBuffer> prevPos = nil;
  id<MTLAccelerationStructure> blas = nil;
  id<MTLBuffer> dynamicScratch = nil;
  uint32_t indexCount = 0;
  uint32_t material = 0;
  uint32_t dynamicBlasIdx = UINT32_MAX;
  int staticBucket = -1;
  bool hasPrevPos = false;
  bm::Box bounds;
};

struct WrDrawBatch {
  uint32_t meshIndex = 0;
  uint32_t firstInstance = 0;
  uint32_t instanceCount = 0;
  bool isGlass = false;
};

uint64_t texHandle(id<MTLTexture> tex) {
  uint64_t out = 0;
  MTLResourceID rid = tex.gpuResourceID;
  std::memcpy(&out, &rid, sizeof(out));
  return out;
}

simd_float4x4 simdMat(const Mat4& m) {
  simd_float4x4 out;
  for (int c = 0; c < 4; c++) {
    out.columns[c] = simd_make_float4(m.m[c * 4 + 0], m.m[c * 4 + 1], m.m[c * 4 + 2], m.m[c * 4 + 3]);
  }
  return out;
}

simd_float4 f4(bm::Vec3 v, double w) {
  return simd_make_float4(static_cast<float>(v.x), static_cast<float>(v.y), static_cast<float>(v.z), static_cast<float>(w));
}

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

bool sameCam(const Camera& a, const Camera& b) {
  auto eq = [](double x, double y) { return std::abs(x - y) <= 1e-6; };
  auto eq3 = [&](bm::Vec3 u, bm::Vec3 v) { return eq(u.x, v.x) && eq(u.y, v.y) && eq(u.z, v.z); };
  return eq3(a.eye, b.eye) && eq3(a.target, b.target) && eq3(a.up, b.up) && eq(a.fovY, b.fovY) &&
         eq(a.aspect, b.aspect) && eq(a.orthoHalfHeight, b.orthoHalfHeight);
}

bool sameOpt(const WorldFrameOptions& a, const WorldFrameOptions& b) {
  auto eq = [](float x, float y) { return std::abs(x - y) <= 1e-5f; };
  return a.clay == b.clay && a.studioRig == b.studioRig && a.floor == b.floor &&
         a.debugMotionVectors == b.debugMotionVectors &&
         eq(a.sunDir[0], b.sunDir[0]) && eq(a.sunDir[1], b.sunDir[1]) && eq(a.sunDir[2], b.sunDir[2]) &&
         eq(a.sunIntensity, b.sunIntensity) && eq(a.sunAngularRadius, b.sunAngularRadius) &&
         eq(a.skyIntensity, b.skyIntensity) && eq(a.background[0], b.background[0]) &&
         eq(a.background[1], b.background[1]) && eq(a.background[2], b.background[2]) &&
         a.lightBounce == b.lightBounce && a.reflections == b.reflections && a.shadows == b.shadows &&
         a.relief == b.relief && eq(a.lensRadius, b.lensRadius) && eq(a.focusDistance, b.focusDistance);
}

// Fog runs ahead of TAA, so changing it must restart accumulation (the post-TAA effects need not).
bool sameFog(const WorldFrameOptions::Cinematic& a, const WorldFrameOptions::Cinematic& b) {
  if (a.fog != b.fog) return false;
  if (!a.fog) return true;
  auto eq = [](float x, float y) { return std::abs(x - y) <= 1e-5f; };
  return eq(a.fogDensity, b.fogDensity) && eq(a.fogHeight, b.fogHeight) && eq(a.fogFalloff, b.fogFalloff) &&
         eq(a.fogAnisotropy, b.fogAnisotropy) && eq(a.fogSkyDistance, b.fogSkyDistance) &&
         eq(a.fogColor[0], b.fogColor[0]) && eq(a.fogColor[1], b.fogColor[1]) && eq(a.fogColor[2], b.fogColor[2]);
}

void camBasis(const Camera& c, bm::Vec3& right, bm::Vec3& up, bm::Vec3& forward) {
  forward = c.target - c.eye;
  forward = bm::length(forward) > 1e-12 ? bm::normalized(forward) : bm::Vec3{0, 0, -1};
  right = bm::cross(forward, c.up);
  if (!(bm::length(right) > 1e-9)) right = bm::cross(forward, std::abs(forward.x) < 0.9 ? bm::Vec3{1, 0, 0} : bm::Vec3{0, 0, 1});
  right = bm::normalized(right);
  up = bm::cross(right, forward);
}

// IEEE-754 float -> half (for Radiance .hdr RGBA16Float upload).
uint16_t floatToHalf(float f) {
  uint32_t bits = 0;
  std::memcpy(&bits, &f, 4);
  const uint32_t sign = (bits >> 16) & 0x8000u;
  int exp = static_cast<int>((bits >> 23) & 0xFFu) - 127 + 15;
  uint32_t mant = bits & 0x7FFFFFu;
  if (exp <= 0) {
    if (exp < -10) return static_cast<uint16_t>(sign);
    mant = (mant | 0x800000u) >> (1 - exp);
    return static_cast<uint16_t>(sign | ((mant + 0x1000u) >> 13));
  }
  if (exp >= 31) return static_cast<uint16_t>(sign | 0x7BFFu);  // clamp to finite half max
  return static_cast<uint16_t>(sign | (static_cast<uint32_t>(exp) << 10) | ((mant + 0x1000u) >> 13));
}

struct HdrSunInfo {
  bool found = false;
  float dir[3] = {0, 1, 0};
  float irradiance[3] = {0, 0, 0};  // RGB irradiance on a surface facing the sun
  float angularRadius = 0.0f;       // radians
};

// BM_WR_HDR_SUN (default 1): a captured sun is a few texels far above half-float range (spruit_sunrise peaks at 161k,
// 78% of the map's energy). Find a compact blob far brighter than its surroundings, move its energy above the
// surrounding level into an analytic sun (direction, RGB irradiance, angular radius), and leave the rest in the map.
// Energy is conserved exactly. Large soft sources (lightroom_14b's window, peak 54) are left alone.
// BM_WR_DEBUG_VIEW: 1 diffuse IBL radiance, 2 sky visibility, 3 shading normal, 4 traced bounce, 5 diffuse lighting,
// 6 specular, 7 diffuse albedo, 8 sun diffuse, 9 bounce share (exact), 10 bounce share (old estimate) (diagnostics; 0 = off).
static uint32_t debugViewMode() {
  static const uint32_t m = [] {
    const char* e = std::getenv("BM_WR_DEBUG_VIEW");
    return e ? static_cast<uint32_t>(std::atoi(e)) : 0u;
  }();
  return m;
}

static int hdrSunMode() {  // 0 off, 1 on, 2 extract but drop the sun (debug: environment-only lighting)
  static const int mode = [] {
    const char* e = std::getenv("BM_WR_HDR_SUN");
    return e ? std::atoi(e) : 1;
  }();
  return mode;
}
static bool hdrSunEnabled() { return hdrSunMode() != 0; }

static HdrSunInfo extractHdrSun(std::vector<float>& rgb, int w, int h) {
  HdrSunInfo out;
  auto lum = [](const float* c) { return 0.2126f * c[0] + 0.7152f * c[1] + 0.0722f * c[2]; };
  auto dirOf = [&](int x, int y, double d[3]) {
    const double th = (y + 0.5) / h * M_PI, ph = ((x + 0.5) / w - 0.5) * 2.0 * M_PI;  // inverse of wrDirToEquirect
    d[0] = std::sin(th) * std::cos(ph);
    d[1] = std::cos(th);
    d[2] = std::sin(th) * std::sin(ph);
  };
  size_t peakIdx = 0;
  float peak = -1.0f;
  for (size_t i = 0; i < static_cast<size_t>(w) * h; i++) {
    const float l = lum(&rgb[i * 3]);
    if (l > peak) peak = l, peakIdx = i;
  }
  if (peak <= 0.0f) return out;
  double pk[3];
  dirOf(static_cast<int>(peakIdx % w), static_cast<int>(peakIdx / w), pk);
  const int py = static_cast<int>(peakIdx / w);
  // Only rows within the outer ring can matter; columns are tested by angle.
  const double kCone = 3.0 * M_PI / 180.0, kRing0 = 4.0 * M_PI / 180.0, kRing1 = 8.0 * M_PI / 180.0;
  const int dy = static_cast<int>(std::ceil(kRing1 / M_PI * h)) + 1;
  const int y0 = std::max(0, py - dy), y1 = std::min(h - 1, py + dy);
  std::vector<float> ringR, ringG, ringB;
  for (int y = y0; y <= y1; y++)
    for (int x = 0; x < w; x++) {
      double d[3];
      dirOf(x, y, d);
      const double a = std::acos(std::clamp(d[0] * pk[0] + d[1] * pk[1] + d[2] * pk[2], -1.0, 1.0));
      if (a >= kRing0 && a < kRing1) {
        const float* c = &rgb[(static_cast<size_t>(y) * w + x) * 3];
        ringR.push_back(c[0]), ringG.push_back(c[1]), ringB.push_back(c[2]);
      }
    }
  if (ringR.empty()) return out;
  auto median = [](std::vector<float>& v) {
    std::nth_element(v.begin(), v.begin() + v.size() / 2, v.end());
    return v[v.size() / 2];
  };
  const float fill[3] = {median(ringR), median(ringG), median(ringB)};
  const float ring = lum(fill);
  // A real sun peaks in the thousands even in a 1k map (venice_sunset 2.1e3, spruit 1.6e5); studio softboxes and
  // windows peak in the hundreds (studio_small_09 518, empty_warehouse 400, bricklink_pano040 292) and keep their shape.
  if (peak < 50.0f * std::max(ring, 1e-4f) || peak < 1000.0f) return out;
  double e[3] = {0, 0, 0}, wd[3] = {0, 0, 0}, omega = 0, wsum = 0;
  for (int y = y0; y <= y1; y++) {
    const double dO = std::sin((y + 0.5) / h * M_PI) * (M_PI / h) * (2.0 * M_PI / w);
    for (int x = 0; x < w; x++) {
      double d[3];
      dirOf(x, y, d);
      const double a = std::acos(std::clamp(d[0] * pk[0] + d[1] * pk[1] + d[2] * pk[2], -1.0, 1.0));
      float* c = &rgb[(static_cast<size_t>(y) * w + x) * 3];
      if (a >= kCone || lum(c) <= 4.0f * ring) continue;
      double exl = 0;
      for (int k = 0; k < 3; k++) {
        const float ex = std::max(c[k] - fill[k], 0.0f);
        e[k] += ex * dO;
        c[k] -= ex;
        exl += (k == 0 ? 0.2126 : (k == 1 ? 0.7152 : 0.0722)) * ex;
      }
      for (int k = 0; k < 3; k++) wd[k] += d[k] * exl * dO;
      wsum += exl * dO;
      omega += dO;
    }
  }
  const double len = std::sqrt(wd[0] * wd[0] + wd[1] * wd[1] + wd[2] * wd[2]);
  if (wsum <= 0.0 || len <= 0.0) return out;
  out.found = true;
  for (int k = 0; k < 3; k++) out.dir[k] = static_cast<float>(wd[k] / len), out.irradiance[k] = static_cast<float>(e[k]);
  out.angularRadius = static_cast<float>(std::sqrt(omega / M_PI));
  return out;
}

// Decodes a Radiance .hdr (RGBE, raw or RLE) image into half-float RGBA pixels (sun extracted when one is found).
bool decodeRadianceHdr(const std::filesystem::path& path, int& outW, int& outH, std::vector<uint16_t>& outRgba16,
                       HdrSunInfo* outSun = nullptr) {
  std::ifstream f(path, std::ios::binary);
  if (!f) return false;

  std::string line;
  if (!std::getline(f, line)) return false;
  if (line.rfind("#?RADIANCE", 0) != 0 && line.rfind("#?RGBE", 0) != 0) return false;

  // Read header until empty line.
  while (std::getline(f, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line.empty()) break;
  }
  // Read resolution line: e.g. "-Y 1024 +X 2048"
  if (!std::getline(f, line)) return false;
  int w = 0, h = 0;
  if (std::sscanf(line.c_str(), "-Y %d +X %d", &h, &w) != 2 &&
      std::sscanf(line.c_str(), "+Y %d +X %d", &h, &w) != 2) {
    return false;
  }
  if (w <= 0 || h <= 0 || w > 16384 || h > 8192) return false;

  outW = w;
  outH = h;
  std::vector<float> rgb(static_cast<size_t>(w) * static_cast<size_t>(h) * 3u, 0.0f);
  std::vector<uint8_t> scanline(static_cast<size_t>(w) * 4u);

  for (int y = 0; y < h; y++) {
    uint8_t hdr[4] = {};
    if (!f.read(reinterpret_cast<char*>(hdr), 4)) return false;
    if (hdr[0] == 2 && hdr[1] == 2 && (hdr[2] & 0x80) == 0 && ((static_cast<int>(hdr[2]) << 8) | hdr[3]) == w) {
      // New-style per-channel RLE scanline.
      for (int c = 0; c < 4; c++) {
        int x = 0;
        while (x < w) {
          uint8_t code = 0;
          if (!f.read(reinterpret_cast<char*>(&code), 1)) return false;
          if (code > 128) {
            const int run = code - 128;
            uint8_t val = 0;
            if (!f.read(reinterpret_cast<char*>(&val), 1)) return false;
            if (x + run > w) return false;
            for (int k = 0; k < run; k++) scanline[static_cast<size_t>(x + k) * 4u + c] = val;
            x += run;
          } else {
            const int count = code;
            if (count == 0 || x + count > w) return false;
            for (int k = 0; k < count; k++) {
              uint8_t val = 0;
              if (!f.read(reinterpret_cast<char*>(&val), 1)) return false;
              scanline[static_cast<size_t>(x + k) * 4u + c] = val;
            }
            x += count;
          }
        }
      }
    } else {
      // Uncompressed RGBE scanline.
      scanline[0] = hdr[0];
      scanline[1] = hdr[1];
      scanline[2] = hdr[2];
      scanline[3] = hdr[3];
      if (w > 1 && !f.read(reinterpret_cast<char*>(scanline.data() + 4), static_cast<std::streamsize>((w - 1) * 4))) {
        return false;
      }
    }

    float* dst = rgb.data() + static_cast<size_t>(y) * static_cast<size_t>(w) * 3u;
    for (int x = 0; x < w; x++) {
      const uint8_t* p = scanline.data() + static_cast<size_t>(x) * 4u;
      if (p[3] == 0) continue;
      const float scale = std::ldexp(1.0f, static_cast<int>(p[3]) - 136);
      for (int k = 0; k < 3; k++) dst[x * 3 + k] = static_cast<float>(p[k]) * scale;
    }
  }
  HdrSunInfo sun;
  if (hdrSunEnabled()) sun = extractHdrSun(rgb, w, h);
  if (outSun) *outSun = sun;
  outRgba16.assign(static_cast<size_t>(w) * static_cast<size_t>(h) * 4u, 0);
  for (size_t i = 0; i < static_cast<size_t>(w) * h; i++) {
    for (int k = 0; k < 3; k++) outRgba16[i * 4 + k] = floatToHalf(rgb[i * 3 + k]);
    outRgba16[i * 4 + 3] = floatToHalf(1.0f);
  }
  return true;
}

MTLPixelFormat metalFormatFor(WorldTexFormat fmt, bool srgb) {
  switch (fmt) {
    case WorldTexFormat::RGBA8: return srgb ? MTLPixelFormatRGBA8Unorm_sRGB : MTLPixelFormatRGBA8Unorm;
    case WorldTexFormat::BC1_RGBA: return srgb ? MTLPixelFormatBC1_RGBA_sRGB : MTLPixelFormatBC1_RGBA;
    case WorldTexFormat::BC3_RGBA: return srgb ? MTLPixelFormatBC3_RGBA_sRGB : MTLPixelFormatBC3_RGBA;
    case WorldTexFormat::BC5_RG: return MTLPixelFormatBC5_RGUnorm;
    case WorldTexFormat::BC7_RGBA: return srgb ? MTLPixelFormatBC7_RGBAUnorm_sRGB : MTLPixelFormatBC7_RGBAUnorm;
  }
  return MTLPixelFormatRGBA8Unorm;
}

id<MTLTexture> uploadWorldTexture(id<MTLDevice> dev, id<MTLCommandQueue> queue, const WorldTextureData& td) {
  if (td.width < 1 || td.height < 1 || td.bytes.empty()) return nil;
  const MTLPixelFormat fmt = metalFormatFor(td.format, td.srgb);
  const bool isRgba = (td.format == WorldTexFormat::RGBA8);
  const int mipCount = isRgba
      ? static_cast<int>(std::floor(std::log2(static_cast<double>(std::max(td.width, td.height))))) + 1
      : std::max(1, td.mipCount);

  MTLTextureDescriptor* desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:fmt
                                                                                  width:static_cast<NSUInteger>(td.width)
                                                                                 height:static_cast<NSUInteger>(td.height)
                                                                              mipmapped:mipCount > 1];
  desc.mipmapLevelCount = static_cast<NSUInteger>(mipCount);
  desc.usage = MTLTextureUsageShaderRead;
  desc.storageMode = MTLStorageModePrivate;
  id<MTLTexture> gpuTex = [dev newTextureWithDescriptor:desc];
  if (!gpuTex) return nil;

  id<MTLBuffer> staging = [dev newBufferWithBytes:td.bytes.data() length:td.bytes.size() options:MTLResourceStorageModeShared];
  if (!staging) return nil;

  id<MTLCommandBuffer> cmd = [queue commandBuffer];
  id<MTLBlitCommandEncoder> blit = [cmd blitCommandEncoder];
  if (isRgba) {
    [blit copyFromBuffer:staging
               sourceOffset:0
          sourceBytesPerRow:static_cast<NSUInteger>(td.width) * 4u
        sourceBytesPerImage:static_cast<NSUInteger>(td.width) * static_cast<NSUInteger>(td.height) * 4u
                 sourceSize:MTLSizeMake(static_cast<NSUInteger>(td.width), static_cast<NSUInteger>(td.height), 1)
                  toTexture:gpuTex
           destinationSlice:0
           destinationLevel:0
          destinationOrigin:MTLOriginMake(0, 0, 0)];
    if (mipCount > 1) [blit generateMipmapsForTexture:gpuTex];
  } else {
    int mw = td.width, mh = td.height;
    const size_t nMips = std::min<size_t>(static_cast<size_t>(mipCount), td.mipOffsets.size());
    for (size_t m = 0; m < nMips; m++) {
      const NSUInteger rowBytes = td.mipRowBytes[m];
      const NSUInteger blockRows = static_cast<NSUInteger>((mh + 3) / 4);
      [blit copyFromBuffer:staging
                 sourceOffset:td.mipOffsets[m]
            sourceBytesPerRow:rowBytes
          sourceBytesPerImage:rowBytes * blockRows
                   sourceSize:MTLSizeMake(static_cast<NSUInteger>(mw), static_cast<NSUInteger>(mh), 1)
                    toTexture:gpuTex
             destinationSlice:0
             destinationLevel:m
            destinationOrigin:MTLOriginMake(0, 0, 0)];
      mw = std::max(1, mw >> 1);
      mh = std::max(1, mh >> 1);
    }
  }
  [blit endEncoding];
  [cmd commit];
  [cmd waitUntilCompleted];
  return gpuTex;
}

}  // namespace

struct WorldRenderer::Impl {
  Device* device = nullptr;
  bm::Box bounds;
  uint64_t totalTriangles = 0;
  uint32_t numMeshes = 0;
  uint32_t numTextures = 0;
  bool hasAlphaMask = false;
  bool hasGlass = false;

  // Pipelines
  id<MTLRenderPipelineState> gbufOpaque = nil, gbufGlass = nil, gbufFloor = nil, present = nil;
  id<MTLComputePipelineState> prefilterEnv = nil, sharcResolve = nil, directPass = nil, traceFloor = nil, traceGi = nil, upsampleGi = nil, traceSpec = nil, traceGlass = nil;
  id<MTLComputePipelineState> restirTemporal = nil, restirSpatial = nil;
  id<MTLComputePipelineState> svgfTemporal = nil, svgfAtrous = nil, svgfAtrousDiff = nil, reModulate = nil, resolveTaau = nil;
  // Live view, opt-in (BM_WR_MFX=1, macOS 26): MetalFX temporal denoised scaler in place of the a-trous filter and TAA.
  // It takes the unfiltered frame and the guides below; export (converge mode) never uses it.
  id<MTLComputePipelineState> mfxGuides = nil;
  id mfxScaler = nil;  // id<MTLFXTemporalDenoisedScaler>
  id<MTLTexture> mfxNormal = nil, mfxDiffAlb = nil, mfxSpecAlb = nil, mfxRough = nil, mfxOut = nil;
  bool mfxReset = true;
  id<MTLDepthStencilState> depthWrite = nil, depthNone = nil;
  // Cinematic layer (opt-in; allocated on first use).
  id<MTLComputePipelineState> cineFog = nil, cineShaftMask = nil, cineShaftBlur = nil, cineBloomDown = nil, cineBloomUp = nil,
                              cineComposite = nil;
  static constexpr int kCineBloomMaxLevels = 7;
  id<MTLTexture> cineFogTex = nil, cineShaftMaskTex = nil, cineShaftTex = nil, cinePost[2] = {nil, nil};
  id<MTLTexture> cineBloomDownTex[kCineBloomMaxLevels] = {}, cineBloomUpTex[kCineBloomMaxLevels] = {};
  int cineBloomLevels = 0;
  int cineW = 0, cineH = 0, cineTW = 0, cineTH = 0;
  void ensureCineTargets();

  // Scene GPU resources
  std::vector<WrGpuMesh> meshes;
  std::vector<uint32_t> assetMeshToGpu;
  std::vector<WrMeshGpuHost> gpuMeshTable;
  std::vector<uint32_t> meshMatFlags;
  std::vector<WrInstanceGpuHost> hostInstances;
  std::vector<WrDrawBatch> drawBatches;
  std::vector<bool> instanceIsGlass;
  std::vector<uint32_t> staticBuckets[3];
  uint32_t bucketBlasIdx[3] = {UINT32_MAX, UINT32_MAX, UINT32_MAX};
  uint32_t bucketTlasIdx[3] = {UINT32_MAX, UINT32_MAX, UINT32_MAX};
  std::vector<WrInstanceGpuHost> rtInstances;
  std::vector<uint32_t> rtGeomMeshesHost;
  std::vector<MTLAccelerationStructureInstanceDescriptor> tlasDescs;
  std::vector<id<MTLAccelerationStructure>> blasList;
  id<MTLBuffer> meshTable = nil;
  id<MTLBuffer> instanceTable = nil;
  id<MTLBuffer> rtInstanceTable = nil;
  id<MTLBuffer> rtGeomMeshes = nil;
  id<MTLBuffer> materialTable = nil;
  id<MTLBuffer> tlasInstanceDesc = nil;
  id<MTLBuffer> tlasScratch = nil;
  id<MTLAccelerationStructure> tlas = nil;
  bool dynamicSceneMoved = false;
  bool hasDynamicMotion = false;
  id<MTLTexture> dummyWhite = nil;
  id<MTLTexture> envTex = nil;
  id<MTLTexture> envMips = nil;
  bool hasHdr = false;
  HdrSunInfo hdrSun;  // the loaded HDR's extracted sun (found = false: none, or not an HDR)
  float envSunDir[3] = {0.22f, 0.82f, 0.52f};
  std::vector<id<MTLTexture>> bindlessTextures;
  std::vector<id<MTLResource>> allRayResources;

  // Render targets (lazy-allocated / resized)
  int width = 0, height = 0;
  int traceW = 0, traceH = 0;
  id<MTLTexture> finalTex = nil;
  id<MTLTexture> gDepth = nil;
  id<MTLTexture> gPosId[2] = {nil, nil}, gNorm[2] = {nil, nil};
  id<MTLTexture> gMat = nil, gMotion = nil;
  id<MTLTexture> diTex[2] = {nil, nil}, giQuarter = nil, diffRaw = nil, specRaw = nil;
  // Visible-sky part of the traced diffuse, carried apart from the bounce (quarter, upsampled, temporal history) so
  // shading can split the filtered indirect exactly instead of assuming the visible sky is of average brightness.
  id<MTLTexture> giSkyQ = nil, skyRaw = nil, skyHist[2] = {nil, nil};
  id<MTLTexture> rawAcc = nil;  // converge mode: per-pixel sum of unfiltered GI (rgb) and its sample count (a)
  id<MTLTexture> diffHist[2] = {nil, nil}, specHist[2] = {nil, nil};
  id<MTLTexture> moments[2] = {nil, nil}, hLen[2] = {nil, nil};
  // ReSTIR GI reservoirs (moving view): candidate, and temporal reservoirs ping-ponged across frames.
  id<MTLTexture> rsCandPos = nil, rsCandAux = nil, rsCandL = nil;
  id<MTLTexture> rsPos[2] = {nil, nil}, rsAux[2] = {nil, nil}, rsL[2] = {nil, nil};
  bool restirPrevValid = false;
  id<MTLTexture> diffPing = nil, specPing = nil, diffPong = nil;
  id<MTLTexture> visPing = nil, visPong = nil;
  id<MTLTexture> colorTrace = nil;
  id<MTLTexture> taa[2] = {nil, nil};
  id<MTLBuffer> sharcAccum = nil, sharcResolved = nil;
  bool sharcInitPending = false;
  std::shared_ptr<RtptCoreFrameLog> rtptCoreLog;
  id<MTLBuffer> tileIndirect = nil, tileIndirectZero = nil;
  id<MTLBuffer> glassTiles = nil, opaqueTiles = nil, floorTiles = nil, specTiles = nil;

  // Temporal state
  uint32_t frameIdx = 0;
  uint32_t stillFrames = 0;
  bool hasHistory = false;
  bool drewOffscreen = false;
  simd_float4x4 prevViewProj = matrix_identity_float4x4;
  float prevJitter[2] = {0.0f, 0.0f};
  Camera lastCamera;
  WorldFrameOptions lastOptions;
  dispatch_semaphore_t inFlight = nil;
  std::atomic<double> gpuMs{0.0};

  bool buildPipelines(std::string& err);
  bool uploadScene(const WorldAsset& asset, std::string& err);
  bool updateDynamicMesh(uint32_t assetMeshIdx, const std::vector<WorldVertex>& vertices,
                         const std::vector<uint32_t>& indices, const std::vector<float>* prevPositions,
                         double* bvhBuildMs);
  void refreshRayResources();
  void rebuildEnvMips(const float sunDir[3]);
  void ensureTargets(int w, int h, int tw, int th);
  FrameStats drawFrame(const Camera& camera, const WorldFrameOptions& options, id<CAMetalDrawable> drawable);
};

bool WorldRenderer::Impl::buildPipelines(std::string& err) {
  id<MTLDevice> dev = device->device;
  id<MTLLibrary> lib = device->library;

  auto fn = [&](NSString* name) -> id<MTLFunction> {
    id<MTLFunction> f = [lib newFunctionWithName:name];
    if (!f && err.empty()) err = std::string("missing shader function: ") + name.UTF8String;
    return f;
  };
  auto makeCompute = [&](NSString* name) -> id<MTLComputePipelineState> {
    id<MTLFunction> f = fn(name);
    if (!f) return nil;
    NSError* e = nil;
    id<MTLComputePipelineState> pso = nil;
    if (rtptCoreConfig().pipelines) {
      MTLComputePipelineDescriptor* d = [MTLComputePipelineDescriptor new];
      d.computeFunction = f;
      d.label = name;
      d.maxTotalThreadsPerThreadgroup = [name isEqualToString:@"wrSharcResolve"] ? 256 : 64;
      pso = [dev newComputePipelineStateWithDescriptor:d options:MTLPipelineOptionNone reflection:nil error:&e];
    } else {
      pso = [dev newComputePipelineStateWithFunction:f error:&e];
    }
    if (!pso && err.empty()) err = e ? e.localizedDescription.UTF8String : (std::string("failed compute pipeline: ") + name.UTF8String);
    return pso;
  };
  auto makeGbuf = [&](NSString* vName, NSString* fName) -> id<MTLRenderPipelineState> {
    id<MTLFunction> vf = fn(vName);
    id<MTLFunction> ff = fn(fName);
    if (!vf || !ff) return nil;
    MTLRenderPipelineDescriptor* d = [MTLRenderPipelineDescriptor new];
    d.vertexFunction = vf;
    d.fragmentFunction = ff;
    d.colorAttachments[0].pixelFormat = MTLPixelFormatRGBA32Float;
    d.colorAttachments[1].pixelFormat = MTLPixelFormatRGBA16Float;
    d.colorAttachments[2].pixelFormat = MTLPixelFormatRGBA16Float;
    d.colorAttachments[3].pixelFormat = MTLPixelFormatRG16Float;
    d.depthAttachmentPixelFormat = MTLPixelFormatDepth32Float;
    NSError* e = nil;
    id<MTLRenderPipelineState> pso = [dev newRenderPipelineStateWithDescriptor:d error:&e];
    if (!pso && err.empty()) err = e ? e.localizedDescription.UTF8String : (std::string("failed render pipeline: ") + fName.UTF8String);
    return pso;
  };

  gbufOpaque = makeGbuf(@"wrGbufVertex", @"wrGbufOpaqueFragment");
  gbufGlass = makeGbuf(@"wrGbufVertex", @"wrGbufGlassFragment");
  gbufFloor = makeGbuf(@"wrGbufFloorVertex", @"wrGbufFloorFragment");
  {
    id<MTLFunction> vf = fn(@"screenVertex");
    id<MTLFunction> ff = fn(@"wrPresentFragment");
    if (vf && ff) {
      MTLRenderPipelineDescriptor* d = [MTLRenderPipelineDescriptor new];
      d.vertexFunction = vf;
      d.fragmentFunction = ff;
      d.colorAttachments[0].pixelFormat = MTLPixelFormatBGRA8Unorm_sRGB;
      NSError* e = nil;
      present = [dev newRenderPipelineStateWithDescriptor:d error:&e];
      if (!present && err.empty()) err = e ? e.localizedDescription.UTF8String : "failed wrPresent pipeline";
    }
  }
  prefilterEnv = makeCompute(@"wrPrefilterEnv");
  sharcResolve = makeCompute(@"wrSharcResolve");
  directPass = makeCompute(@"wrDirectPass");
  traceFloor = makeCompute(@"wrTraceFloor");
  traceGi = makeCompute(@"wrTraceGi");
  upsampleGi = makeCompute(@"wrUpsampleGi");
  traceSpec = makeCompute(@"wrTraceSpec");
  traceGlass = makeCompute(@"wrTraceGlass");
  svgfTemporal = makeCompute(@"wrSvgfTemporal");
  restirTemporal = makeCompute(@"wrRestirTemporal");
  restirSpatial = makeCompute(@"wrRestirSpatial");
  svgfAtrous = makeCompute(@"wrSvgfAtrous");
  svgfAtrousDiff = makeCompute(@"wrSvgfAtrousDiff");
  reModulate = makeCompute(@"wrReModulateTrace");
  mfxGuides = makeCompute(@"wrMfxGuides");
  resolveTaau = makeCompute(@"wrResolveTaau");
  cineFog = makeCompute(@"wrCineFog");
  cineShaftMask = makeCompute(@"wrCineShaftMask");
  cineShaftBlur = makeCompute(@"wrCineShaftBlur");
  cineBloomDown = makeCompute(@"wrCineBloomDown");
  cineBloomUp = makeCompute(@"wrCineBloomUp");
  cineComposite = makeCompute(@"wrCineComposite");

  MTLDepthStencilDescriptor* ds = [MTLDepthStencilDescriptor new];
  ds.depthCompareFunction = MTLCompareFunctionGreaterEqual;  // Reverse-Z (near=1, far=0)
  ds.depthWriteEnabled = YES;
  depthWrite = [dev newDepthStencilStateWithDescriptor:ds];
  ds.depthCompareFunction = MTLCompareFunctionAlways;
  ds.depthWriteEnabled = NO;
  depthNone = [dev newDepthStencilStateWithDescriptor:ds];

  return gbufOpaque && gbufGlass && gbufFloor && present && prefilterEnv && sharcResolve && directPass && traceFloor &&
         traceGi && upsampleGi && traceSpec && traceGlass && svgfTemporal && svgfAtrous && svgfAtrousDiff && reModulate &&
         resolveTaau && depthWrite && depthNone;
}

// BM_WR_ENV_FIS (HDR environments only; procedural sky and studio rig are unchanged): 1 = filtered importance sampled GGX/diffuse env mips (no clamps, roughness 1.0 mip),
// +2 = drop the warm below-horizon fill in the diffuse mip, +4 = trace visible HDR radiance and unscaled bounce,
// +8 = split-sum DFG for IBL specular. Default 15; BM_WR_ENV_FIS=0 uses the legacy prefilter and diffuse transfer.
static uint32_t envFisBits() {
  static const uint32_t bits = [] {
    const char* e = std::getenv("BM_WR_ENV_FIS");
    return e ? static_cast<uint32_t>(std::atoi(e)) & 15u : 15u;  // default on (owner, 2026-12-05)
  }();
  return bits;
}

void WorldRenderer::Impl::rebuildEnvMips(const float sunDir[3]) {
  if (!prefilterEnv || !envTex) return;
  id<MTLDevice> dev = device->device;
  // With BM_WR_ENV_FIS the base is 2048x1024 so the diffuse mip (5) is 64x32: at 16x8, bilinear interpolation of
  // a studio HDR's irradiance was 12% off (lightroom_14b, +z normal) against Cycles.
  const uint32_t envW = (hasHdr && (envFisBits() & 1u)) ? 2048u : 512u, envH = envW / 2u;
  if (envMips && envMips.width != envW) envMips = nil;
  if (!envMips) {
    MTLTextureDescriptor* d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA16Float
                                                                                 width:envW
                                                                                height:envH
                                                                             mipmapped:YES];
    d.mipmapLevelCount = 6;
    d.usage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
    d.storageMode = MTLStorageModePrivate;
    envMips = [dev newTextureWithDescriptor:d];
  }
  struct WrEnvPrefilterParamsGpu {
    simd_float4 sunDirHasHdr;
    simd_uint4 mipInfo;
  };
  envSunDir[0] = sunDir[0];
  envSunDir[1] = sunDir[1];
  envSunDir[2] = sunDir[2];
  id<MTLCommandBuffer> cmd = [device->queue commandBuffer];
  id<MTLComputeCommandEncoder> ce = [cmd computeCommandEncoder];
  [ce setComputePipelineState:prefilterEnv];
  [ce setTexture:envTex atIndex:0];
  for (uint32_t mip = 0; mip < 6u; mip++) {
    const uint32_t mw = std::max(1u, envW >> mip);
    const uint32_t mh = std::max(1u, envH >> mip);
    id<MTLTexture> view = [envMips newTextureViewWithPixelFormat:MTLPixelFormatRGBA16Float
                                                     textureType:MTLTextureType2D
                                                          levels:NSMakeRange(mip, 1)
                                                          slices:NSMakeRange(0, 1)];
    WrEnvPrefilterParamsGpu p{};
    p.sunDirHasHdr = simd_make_float4(sunDir[0], sunDir[1], sunDir[2], hasHdr ? 1.0f : 0.0f);
    p.mipInfo = simd_make_uint4(mw, mh, mip, envFisBits());
    [ce setBytes:&p length:sizeof(p) atIndex:0];
    [ce setTexture:view atIndex:1];
    [ce dispatchThreads:MTLSizeMake(mw, mh, 1) threadsPerThreadgroup:MTLSizeMake(8, 8, 1)];
  }
  [ce endEncoding];
  [cmd commit];
  [cmd waitUntilCompleted];
}

bool WorldRenderer::Impl::uploadScene(const WorldAsset& asset, std::string& err) {
  id<MTLDevice> dev = device->device;
  id<MTLCommandQueue> queue = device->queue;
  if (!dev.supportsRaytracing) {
    err = "this Mac GPU does not support Metal hardware ray tracing";
    return false;
  }

  bounds = asset.bounds;

  // 1x1 dummy white texture for unused bindless material slots & fallback env map.
  {
    MTLTextureDescriptor* d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm width:1 height:1 mipmapped:NO];
    d.usage = MTLTextureUsageShaderRead;
    d.storageMode = MTLStorageModeShared;
    dummyWhite = [dev newTextureWithDescriptor:d];
    const uint8_t white[4] = {255, 255, 255, 255};
    [dummyWhite replaceRegion:MTLRegionMake2D(0, 0, 1, 1) mipmapLevel:0 withBytes:white bytesPerRow:4];

    MTLTextureDescriptor* ed = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA16Float width:1 height:1 mipmapped:NO];
    ed.usage = MTLTextureUsageShaderRead;
    ed.storageMode = MTLStorageModeShared;
    envTex = [dev newTextureWithDescriptor:ed];
    const uint16_t black[4] = {0, 0, 0, floatToHalf(1.0f)};
    [envTex replaceRegion:MTLRegionMake2D(0, 0, 1, 1) mipmapLevel:0 withBytes:black bytesPerRow:8];
  }

  // 1. Upload all bindless PBR textures!
  bindlessTextures.reserve(asset.textures.size() + 1);
  bindlessTextures.push_back(dummyWhite);
  std::vector<id<MTLTexture>> texList(asset.textures.size(), nil);
  for (size_t i = 0; i < asset.textures.size(); i++) {
    id<MTLTexture> t = uploadWorldTexture(dev, queue, asset.textures[i]);
    if (t) {
      texList[i] = t;
      bindlessTextures.push_back(t);
    }
  }
  numTextures = static_cast<uint32_t>(bindlessTextures.size() - 1);

  // 2. Pack bindless Metal 3.1 material table.
  std::vector<WrMaterialGpuHost> gpuMats;
  gpuMats.reserve(std::max<size_t>(1, asset.materials.size()));
  auto pickTex = [&](int idx, bool& hasFlag) -> uint64_t {
    if (idx >= 0 && static_cast<size_t>(idx) < texList.size() && texList[idx] != nil) {
      hasFlag = true;
      return texHandle(texList[idx]);
    }
    hasFlag = false;
    return texHandle(dummyWhite);
  };
  for (const WorldMaterial& m : asset.materials) {
    WrMaterialGpuHost gm{};
    bool hasAlb = false, hasNrm = false, hasMr = false, hasEm = false, hasAlp = false, hasCoat = false;
    gm.albedoTex = pickTex(m.albedoTex, hasAlb);
    gm.normalTex = pickTex(m.normalTex, hasNrm);
    gm.mrTex = pickTex(m.mrTex, hasMr);
    gm.emissiveTex = pickTex(m.emissiveTex, hasEm);
    gm.alphaTex = pickTex(m.alphaTex, hasAlp);
    gm.coatTex = pickTex(m.coatTex, hasCoat);

    gm.baseColor = simd_make_float4(m.baseColor[0], m.baseColor[1], m.baseColor[2], m.baseColor[3]);
    gm.emissive = simd_make_float4(m.emissive[0], m.emissive[1], m.emissive[2], 0.0f);
    gm.pbr = simd_make_float4(std::clamp(m.metallic, 0.0f, 1.0f),
                              std::clamp(m.roughness, 0.04f, 0.98f),
                              std::clamp(m.clearcoat, 0.0f, 1.0f),
                              std::clamp(m.clearcoatRoughness, 0.02f, 0.98f));
    gm.glass = simd_make_float4(std::clamp(m.transmission, 0.0f, 1.0f),
                                std::clamp(m.ior, 1.0f, 2.8f),
                                m.normalScale,
                                m.alphaCutoff);

    const bool isGlass = (m.transmission > 0.12f);
    if (isGlass) hasGlass = true;
    const bool isMask = m.alphaMode == WorldAlphaMode::Mask;
    if (isMask) hasAlphaMask = true;

    // Exact Beer-Lambert attenuation sigma_a = -ln(attenuationColor) / attenuationDistance (KHR_materials_volume).
    float sigR = 0.0f, sigG = 0.0f, sigB = 0.0f;
    if (isGlass && !m.thinGlass && m.attenuationDistance > 1e-5f && m.attenuationDistance < 1e5f) {
      sigR = -std::log(std::clamp(m.attenuationColor[0], 1e-4f, 1.0f)) / m.attenuationDistance;
      sigG = -std::log(std::clamp(m.attenuationColor[1], 1e-4f, 1.0f)) / m.attenuationDistance;
      sigB = -std::log(std::clamp(m.attenuationColor[2], 1e-4f, 1.0f)) / m.attenuationDistance;
    }

    uint32_t mFlags = 0u;
    if (isMask) mFlags |= 1u;
    if (m.alphaMode == WorldAlphaMode::Blend) mFlags |= 2u;
    if (m.doubleSided) mFlags |= 4u;
    if (m.normalIsBc5) mFlags |= 8u;
    if (hasAlb) mFlags |= 16u;
    if (hasNrm) mFlags |= 32u;
    if (hasMr) mFlags |= 64u;
    if (hasEm) mFlags |= 128u;
    if (hasAlp) mFlags |= 256u;
    if (m.mrIsObjSpecular) mFlags |= 512u;
    if (isGlass) mFlags |= 1024u;
    if (m.thinGlass) mFlags |= 2048u;
    if (hasCoat) mFlags |= 4096u;

    float flagsAsFloat = 0.0f;
    std::memcpy(&flagsAsFloat, &mFlags, sizeof(uint32_t));
    gm.attenuation = simd_make_float4(sigR, sigG, sigB, flagsAsFloat);
    float mR = m.baseColor[0], mG = m.baseColor[1], mB = m.baseColor[2];
    if (m.albedoTex >= 0 && static_cast<size_t>(m.albedoTex) < asset.textures.size()) {
      const auto& td = asset.textures[m.albedoTex];
      mR *= td.meanRgb[0];
      mG *= td.meanRgb[1];
      mB *= td.meanRgb[2];
    }
    // Texture-free bounce shading needs the material's average metalness and roughness too, not the bare factors:
    // glTF puts the real values in the MR texture and leaves metallicFactor at 1, so 24 of Sponza's 25 materials
    // bounced as pure metal (no diffuse light) and indirect light in its gallery came out at ~25% of Cycles.
    float meanMetal = std::clamp(m.metallic, 0.0f, 1.0f);
    float meanRough = std::clamp(m.roughness, 0.04f, 0.98f);
    if (hasMr && m.mrTex >= 0 && static_cast<size_t>(m.mrTex) < asset.textures.size()) {
      const auto& td = asset.textures[m.mrTex];
      if (m.mrIsObjSpecular) {  // same heuristic as wrEvalMaterial, applied to the texture mean
        const float specLum = 0.2126f * td.meanRgb[0] + 0.7152f * td.meanRgb[1] + 0.0722f * td.meanRgb[2];
        meanRough = std::clamp(1.0f - specLum * 0.65f, 0.22f, 0.94f);
      } else {  // glTF 2.0: G = roughness, B = metallic
        meanRough = std::clamp(meanRough * td.meanRgb[1], 0.04f, 0.98f);
        meanMetal = std::clamp(meanMetal * td.meanRgb[2], 0.0f, 1.0f);
      }
    }
    gm.meanAlbedo = simd_make_float4(mR, mG, mB, meanMetal);
    gm.emissive.w = meanRough;
    gm.uvScale = simd_make_float4(m.normalUvScale[0], m.normalUvScale[1], m.albedoUvScale[0], m.albedoUvScale[1]);
    gm.sheen = simd_make_float4(std::max(m.sheenColor[0], 0.0f), std::max(m.sheenColor[1], 0.0f), std::max(m.sheenColor[2], 0.0f),
                                std::clamp(m.sheenRoughness, 0.0f, 1.0f));
    gpuMats.push_back(gm);
  }
  if (gpuMats.empty()) {
    WrMaterialGpuHost def{};
    def.albedoTex = def.normalTex = def.mrTex = def.emissiveTex = def.alphaTex = def.coatTex = texHandle(dummyWhite);
    def.baseColor = simd_make_float4(0.75f, 0.75f, 0.75f, 1.0f);
    def.meanAlbedo = simd_make_float4(0.75f, 0.75f, 0.75f, 0.0f);  // w: mean metalness
    def.emissive = simd_make_float4(0.0f, 0.0f, 0.0f, 0.5f);        // w: mean roughness
    def.uvScale = simd_make_float4(1.0f, 1.0f, 1.0f, 1.0f);
    def.pbr = simd_make_float4(0.0f, 0.5f, 0.0f, 0.05f);
    def.glass = simd_make_float4(0.0f, 1.5f, 1.0f, 0.5f);
    gpuMats.push_back(def);
  }
  materialTable = [dev newBufferWithBytes:gpuMats.data() length:gpuMats.size() * sizeof(WrMaterialGpuHost) options:MTLResourceStorageModeShared];

  // 3. Upload meshes into GPU vertex/index buffers!
  assetMeshToGpu.assign(asset.meshes.size(), UINT32_MAX);
  gpuMeshTable.clear();
  meshMatFlags.clear();
  for (size_t i = 0; i < asset.meshes.size(); i++) {
    const WorldMesh& wm = asset.meshes[i];
    if (wm.vertices.empty() || wm.indices.size() < 3) continue;
    WrGpuMesh gm;
    gm.vertices = [dev newBufferWithBytes:wm.vertices.data() length:wm.vertices.size() * sizeof(WorldVertex) options:MTLResourceStorageModeShared];
    gm.indices = [dev newBufferWithBytes:wm.indices.data() length:wm.indices.size() * sizeof(uint32_t) options:MTLResourceStorageModeShared];
    if (wm.prevPositions.size() == wm.vertices.size() * 3u) {
      gm.prevPos = [dev newBufferWithBytes:wm.prevPositions.data() length:wm.prevPositions.size() * sizeof(float) options:MTLResourceStorageModeShared];
      gm.hasPrevPos = true;
      hasDynamicMotion = true;
    }
    gm.indexCount = static_cast<uint32_t>(wm.indices.size());
    gm.material = static_cast<uint32_t>(std::clamp(wm.material, 0, static_cast<int>(gpuMats.size()) - 1));
    gm.bounds = wm.bounds;
    uint32_t mFlags = 0u;
    const float wf = gpuMats[gm.material].attenuation.w;
    std::memcpy(&mFlags, &wf, sizeof(uint32_t));
    const uint32_t meshFlags = ((mFlags & 1u) ? 1u : 0u) | ((mFlags & 4u) ? 2u : 0u) | ((mFlags & 1024u) ? 4u : 0u);
    assetMeshToGpu[i] = static_cast<uint32_t>(meshes.size());
    gpuMeshTable.push_back({gm.vertices.gpuAddress, gm.indices.gpuAddress, gm.material, meshFlags});
    meshMatFlags.push_back(mFlags);
    meshes.push_back(gm);
  }
  numMeshes = static_cast<uint32_t>(meshes.size());
  if (meshes.empty()) {
    err = "world asset contains no renderable triangles";
    return false;
  }
  meshTable = [dev newBufferWithBytes:gpuMeshTable.data() length:gpuMeshTable.size() * sizeof(WrMeshGpuHost) options:MTLResourceStorageModeShared];

  // 4. Build draw instances + ZERO-OVERLAP Unified Multi-Geometry BLASes for static meshes!
  // Static identity-transform meshes (e.g. all 132 meshes of Bistro, all 25 of Sponza) are merged into
  // at most 3 unified global SAH BVHs (0x01 Opaque, 0x02 Foliage Alpha-Mask, 0x04 Glass) -> eliminates
  // 132-way TLAS bounding-box overlap and gives 15x-30x faster hardware ray traversal!
  auto isIdentity = [](const float* m) {
    constexpr float eps = 1e-5f;
    return std::abs(m[0] - 1.0f) < eps && std::abs(m[5] - 1.0f) < eps &&
           std::abs(m[10] - 1.0f) < eps && std::abs(m[15] - 1.0f) < eps &&
           std::abs(m[1]) < eps && std::abs(m[2]) < eps && std::abs(m[3]) < eps &&
           std::abs(m[4]) < eps && std::abs(m[6]) < eps && std::abs(m[7]) < eps &&
           std::abs(m[8]) < eps && std::abs(m[9]) < eps && std::abs(m[11]) < eps &&
           std::abs(m[12]) < eps && std::abs(m[13]) < eps && std::abs(m[14]) < eps;
  };

  for (int b = 0; b < 3; b++) {
    staticBuckets[b].clear();
    bucketBlasIdx[b] = UINT32_MAX;
    bucketTlasIdx[b] = UINT32_MAX;
  }
  std::vector<size_t> dynamicInstIndices;
  hostInstances.reserve(asset.instances.size());
  instanceIsGlass.reserve(asset.instances.size());
  totalTriangles = 0;

  for (const WorldInstance& wi : asset.instances) {
    if (wi.mesh >= assetMeshToGpu.size() || assetMeshToGpu[wi.mesh] == UINT32_MAX) continue;
    const uint32_t gMesh = assetMeshToGpu[wi.mesh];
    const WrGpuMesh& gm = meshes[gMesh];
    const uint32_t matIdx = gm.material;
    const uint32_t mFlags = meshMatFlags[gMesh];

    const float* m = wi.model;
    const simd_float3 c0 = simd_make_float3(m[0], m[1], m[2]);
    const simd_float3 c1 = simd_make_float3(m[4], m[5], m[6]);
    const simd_float3 c2 = simd_make_float3(m[8], m[9], m[10]);
    const float det = simd_dot(c0, simd_cross(c1, c2));
    // The cofactor columns scale with s^2: at ToyCar's node scale of 1e-4 they were ~1e-8, under the shader's 1e-12
    // squared-length guard, so every normal fell back to +Y (black chrome, flat paint). Normalise them to unit scale;
    // the shader renormalises after the transform anyway.
    const float cofScale = std::abs(det) > 0.0f ? std::pow(std::abs(det), -2.0f / 3.0f) : 1.0f;
    const float sign = ((det < 0.0f) ? -1.0f : 1.0f) * cofScale;

    WrInstanceGpuHost gi{};
    gi.model0 = simd_make_float4(m[0], m[1], m[2], m[3]);
    gi.model1 = simd_make_float4(m[4], m[5], m[6], m[7]);
    gi.model2 = simd_make_float4(m[8], m[9], m[10], m[11]);
    gi.model3 = simd_make_float4(m[12], m[13], m[14], m[15]);
    gi.ncol0 = simd_make_float4(simd_cross(c1, c2) * sign, 0.0f);
    gi.ncol1 = simd_make_float4(simd_cross(c2, c0) * sign, 0.0f);
    gi.ncol2 = simd_make_float4(simd_cross(c0, c1) * sign, 0.0f);
    gi.meshIndex = gMesh;
    gi.material = matIdx;
    gi.flags = ((mFlags & 1u) ? 1u : 0u) | ((mFlags & 4u) ? 2u : 0u) | ((mFlags & 1024u) ? 4u : 0u) |
               (gm.hasPrevPos ? 8u : 0u);
    const size_t drawIdx = hostInstances.size();
    hostInstances.push_back(gi);
    instanceIsGlass.push_back((mFlags & 1024u) != 0u);
    totalTriangles += gm.indexCount / 3;

    if (isIdentity(m)) {
      const int bucket = (mFlags & 1024u) ? 2 : ((mFlags & 1u) ? 1 : 0);
      staticBuckets[bucket].push_back(gMesh);
      meshes[gMesh].staticBucket = bucket;
    } else {
      dynamicInstIndices.push_back(drawIdx);
    }
  }
  if (hostInstances.empty()) {
    err = "world asset contains no renderable instances";
    return false;
  }

  auto makeTriGeom = [&](uint32_t gMesh) {
    const WrGpuMesh& gm = meshes[gMesh];
    auto geom = [MTLAccelerationStructureTriangleGeometryDescriptor descriptor];
    geom.vertexBuffer = gm.vertices;
    geom.vertexStride = sizeof(WorldVertex);
    geom.vertexFormat = MTLAttributeFormatFloat3;
    geom.indexBuffer = gm.indices;
    geom.indexType = MTLIndexTypeUInt32;
    geom.triangleCount = gm.indexCount / 3;
    geom.opaque = (meshMatFlags[gMesh] & 1u) == 0u;
    return geom;
  };

  auto buildAndCompactBlas = [&](NSArray<MTLAccelerationStructureGeometryDescriptor*>* geoms) -> id<MTLAccelerationStructure> {
    auto desc = [MTLPrimitiveAccelerationStructureDescriptor descriptor];
    desc.geometryDescriptors = geoms;
    const MTLAccelerationStructureSizes need = [dev accelerationStructureSizesWithDescriptor:desc];
    id<MTLAccelerationStructure> raw = [dev newAccelerationStructureWithSize:need.accelerationStructureSize];
    id<MTLBuffer> scratch = [dev newBufferWithLength:std::max<NSUInteger>(need.buildScratchBufferSize, 16) options:MTLResourceStorageModePrivate];
    id<MTLBuffer> sizeBuf = [dev newBufferWithLength:sizeof(uint32_t) options:MTLResourceStorageModeShared];
    id<MTLCommandBuffer> c1 = [queue commandBuffer];
    id<MTLAccelerationStructureCommandEncoder> e1 = [c1 accelerationStructureCommandEncoder];
    [e1 buildAccelerationStructure:raw descriptor:desc scratchBuffer:scratch scratchBufferOffset:0];
    [e1 writeCompactedAccelerationStructureSize:raw toBuffer:sizeBuf offset:0];
    [e1 endEncoding];
    [c1 commit];
    [c1 waitUntilCompleted];
    const uint32_t compSize = *static_cast<const uint32_t*>(sizeBuf.contents);
    id<MTLAccelerationStructure> small = [dev newAccelerationStructureWithSize:std::max<uint32_t>(compSize, 64u)];
    id<MTLCommandBuffer> c2 = [queue commandBuffer];
    id<MTLAccelerationStructureCommandEncoder> e2 = [c2 accelerationStructureCommandEncoder];
    [e2 copyAndCompactAccelerationStructure:raw toAccelerationStructure:small];
    [e2 endEncoding];
    [c2 commit];
    [c2 waitUntilCompleted];
    return small;
  };

  blasList.clear();
  rtInstances.clear();
  rtGeomMeshesHost.clear();
  tlasDescs.clear();

  // 4a. Unified Multi-Geometry BLASes for static buckets (at most 3 TLAS nodes total for all of Bistro/Sponza!)
  const uint32_t bucketMasks[3] = {0x01u, 0x02u, 0x04u};
  const uint32_t bucketFlags[3] = {0u, 1u, 4u};
  for (int b = 0; b < 3; b++) {
    if (staticBuckets[b].empty()) continue;
    NSMutableArray<MTLAccelerationStructureGeometryDescriptor*>* geoms =
        [NSMutableArray arrayWithCapacity:staticBuckets[b].size()];
    const uint32_t geomBase = static_cast<uint32_t>(rtGeomMeshesHost.size());
    for (uint32_t gMesh : staticBuckets[b]) {
      [geoms addObject:makeTriGeom(gMesh)];
      rtGeomMeshesHost.push_back(gMesh);
    }
    const uint32_t blasIdx = static_cast<uint32_t>(blasList.size());
    blasList.push_back(buildAndCompactBlas(geoms));
    bucketBlasIdx[b] = blasIdx;
    bucketTlasIdx[b] = static_cast<uint32_t>(tlasDescs.size());

    WrInstanceGpuHost rti{};
    rti.model0 = simd_make_float4(1, 0, 0, 0);
    rti.model1 = simd_make_float4(0, 1, 0, 0);
    rti.model2 = simd_make_float4(0, 0, 1, 0);
    rti.model3 = simd_make_float4(0, 0, 0, 1);
    rti.ncol0 = simd_make_float4(1, 0, 0, 0);
    rti.ncol1 = simd_make_float4(0, 1, 0, 0);
    rti.ncol2 = simd_make_float4(0, 0, 1, 0);
    rti.meshIndex = geomBase;
    rti.material = 0u;
    rti.flags = bucketFlags[b];
    rtInstances.push_back(rti);

    MTLAccelerationStructureInstanceDescriptor td{};
    td.transformationMatrix.columns[0] = MTLPackedFloat3Make(1, 0, 0);
    td.transformationMatrix.columns[1] = MTLPackedFloat3Make(0, 1, 0);
    td.transformationMatrix.columns[2] = MTLPackedFloat3Make(0, 0, 1);
    td.transformationMatrix.columns[3] = MTLPackedFloat3Make(0, 0, 0);
    td.mask = bucketMasks[b];
    td.intersectionFunctionTableOffset = 0;
    td.accelerationStructureIndex = blasIdx;
    tlasDescs.push_back(td);
  }

  // 4b. Instanced per-mesh BLASes for transformed glTF node hierarchies (CarConcept, ChronographWatch, etc.).
  if (!dynamicInstIndices.empty()) {
    std::vector<uint32_t> meshToDynBlas(meshes.size(), UINT32_MAX);
    std::vector<uint32_t> needMeshes;
    for (size_t idx : dynamicInstIndices) {
      const uint32_t gMesh = hostInstances[idx].meshIndex;
      if (meshToDynBlas[gMesh] == UINT32_MAX) {
        meshToDynBlas[gMesh] = static_cast<uint32_t>(blasList.size() + needMeshes.size());
        meshes[gMesh].dynamicBlasIdx = meshToDynBlas[gMesh];
        needMeshes.push_back(gMesh);
      }
    }
    // Batch build & compact all dynamic mesh BLASes.
    constexpr size_t kBatch = 64;
    for (size_t start = 0; start < needMeshes.size(); start += kBatch) {
      const size_t end = std::min(needMeshes.size(), start + kBatch);
      const size_t n = end - start;
      id<MTLBuffer> sizes = [dev newBufferWithLength:n * sizeof(uint32_t) options:MTLResourceStorageModeShared];
      id<MTLCommandBuffer> c1 = [queue commandBuffer];
      id<MTLAccelerationStructureCommandEncoder> e1 = [c1 accelerationStructureCommandEncoder];
      std::vector<id<MTLAccelerationStructure>> rawList(n);
      std::vector<id<MTLBuffer>> scratches;
      scratches.reserve(n);
      for (size_t k = 0; k < n; k++) {
        auto desc = [MTLPrimitiveAccelerationStructureDescriptor descriptor];
        desc.geometryDescriptors = @[makeTriGeom(needMeshes[start + k])];
        const MTLAccelerationStructureSizes need = [dev accelerationStructureSizesWithDescriptor:desc];
        rawList[k] = [dev newAccelerationStructureWithSize:need.accelerationStructureSize];
        scratches.push_back([dev newBufferWithLength:std::max<NSUInteger>(need.buildScratchBufferSize, 16) options:MTLResourceStorageModePrivate]);
        [e1 buildAccelerationStructure:rawList[k] descriptor:desc scratchBuffer:scratches.back() scratchBufferOffset:0];
        [e1 writeCompactedAccelerationStructureSize:rawList[k] toBuffer:sizes offset:k * sizeof(uint32_t)];
      }
      [e1 endEncoding];
      [c1 commit];
      [c1 waitUntilCompleted];
      id<MTLCommandBuffer> c2 = [queue commandBuffer];
      id<MTLAccelerationStructureCommandEncoder> e2 = [c2 accelerationStructureCommandEncoder];
      const uint32_t* compacted = static_cast<const uint32_t*>(sizes.contents);
      for (size_t k = 0; k < n; k++) {
        id<MTLAccelerationStructure> small = [dev newAccelerationStructureWithSize:std::max<uint32_t>(compacted[k], 64u)];
        [e2 copyAndCompactAccelerationStructure:rawList[k] toAccelerationStructure:small];
        blasList.push_back(small);
      }
      [e2 endEncoding];
      [c2 commit];
      [c2 waitUntilCompleted];
    }

    for (size_t idx : dynamicInstIndices) {
      WrInstanceGpuHost rti = hostInstances[idx];
      const uint32_t gMesh = rti.meshIndex;
      const uint32_t mFlags = meshMatFlags[gMesh];
      const uint32_t geomBase = static_cast<uint32_t>(rtGeomMeshesHost.size());
      rtGeomMeshesHost.push_back(gMesh);
      rti.meshIndex = geomBase;
      rtInstances.push_back(rti);

      MTLAccelerationStructureInstanceDescriptor td{};
      td.transformationMatrix.columns[0] = MTLPackedFloat3Make(rti.model0.x, rti.model0.y, rti.model0.z);
      td.transformationMatrix.columns[1] = MTLPackedFloat3Make(rti.model1.x, rti.model1.y, rti.model1.z);
      td.transformationMatrix.columns[2] = MTLPackedFloat3Make(rti.model2.x, rti.model2.y, rti.model2.z);
      td.transformationMatrix.columns[3] = MTLPackedFloat3Make(rti.model3.x, rti.model3.y, rti.model3.z);
      td.mask = (mFlags & 1024u) ? 0x04u : ((mFlags & 1u) ? 0x02u : 0x01u);
      td.intersectionFunctionTableOffset = 0;
      td.accelerationStructureIndex = meshToDynBlas[gMesh];
      tlasDescs.push_back(td);
    }
  }

  // Group G-buffer draw instances by (isGlass, meshIndex) for hardware-instanced draw calls!
  // Collapses 6,468 droplet instances into 1 drawIndexedPrimitives:...instanceCount: call.
  {
    std::vector<size_t> order(hostInstances.size());
    for (size_t i = 0; i < order.size(); i++) order[i] = i;
    std::stable_sort(order.begin(), order.end(), [&](size_t a, size_t b) {
      if (instanceIsGlass[a] != instanceIsGlass[b]) return !instanceIsGlass[a];
      return hostInstances[a].meshIndex < hostInstances[b].meshIndex;
    });
    std::vector<WrInstanceGpuHost> sortedInst;
    std::vector<bool> sortedGlass;
    sortedInst.reserve(order.size());
    sortedGlass.reserve(order.size());
    drawBatches.clear();
    for (size_t idx : order) {
      const uint32_t mi = hostInstances[idx].meshIndex;
      const bool ig = instanceIsGlass[idx];
      if (!drawBatches.empty() && drawBatches.back().meshIndex == mi && drawBatches.back().isGlass == ig) {
        drawBatches.back().instanceCount++;
      } else {
        drawBatches.push_back({mi, static_cast<uint32_t>(sortedInst.size()), 1u, ig});
      }
      sortedInst.push_back(hostInstances[idx]);
      sortedGlass.push_back(ig);
    }
    hostInstances = std::move(sortedInst);
    instanceIsGlass = std::move(sortedGlass);
  }

  instanceTable = [dev newBufferWithBytes:hostInstances.data() length:hostInstances.size() * sizeof(WrInstanceGpuHost) options:MTLResourceStorageModeShared];
  rtInstanceTable = [dev newBufferWithBytes:rtInstances.data() length:rtInstances.size() * sizeof(WrInstanceGpuHost) options:MTLResourceStorageModeShared];
  rtGeomMeshes = [dev newBufferWithBytes:rtGeomMeshesHost.data() length:rtGeomMeshesHost.size() * sizeof(uint32_t) options:MTLResourceStorageModeShared];
  tlasInstanceDesc = [dev newBufferWithBytes:tlasDescs.data() length:tlasDescs.size() * sizeof(MTLAccelerationStructureInstanceDescriptor) options:MTLResourceStorageModeShared];

  NSMutableArray<id<MTLAccelerationStructure>>* blasArray = [NSMutableArray arrayWithCapacity:blasList.size()];
  for (id<MTLAccelerationStructure> as : blasList) [blasArray addObject:as];

  auto tlasDesc = [MTLInstanceAccelerationStructureDescriptor descriptor];
  tlasDesc.instancedAccelerationStructures = blasArray;
  tlasDesc.instanceCount = tlasDescs.size();
  tlasDesc.instanceDescriptorBuffer = tlasInstanceDesc;
  tlasDesc.instanceDescriptorType = MTLAccelerationStructureInstanceDescriptorTypeDefault;
  const MTLAccelerationStructureSizes tlasNeed = [dev accelerationStructureSizesWithDescriptor:tlasDesc];
  tlas = [dev newAccelerationStructureWithSize:tlasNeed.accelerationStructureSize];
  tlasScratch = [dev newBufferWithLength:std::max<NSUInteger>(tlasNeed.buildScratchBufferSize, 16) options:MTLResourceStorageModePrivate];
  id<MTLCommandBuffer> cmd = [queue commandBuffer];
  id<MTLAccelerationStructureCommandEncoder> enc = [cmd accelerationStructureCommandEncoder];
  [enc buildAccelerationStructure:tlas descriptor:tlasDesc scratchBuffer:tlasScratch scratchBufferOffset:0];
  [enc endEncoding];
  [cmd commit];
  [cmd waitUntilCompleted];

  refreshRayResources();

  // Precompute 6-mip GGX specular + diffuse irradiance IBL pyramid for procedural sky (rebuilt on loadEnvironmentHdr).
  const float defaultSun[3] = {0.22f, 0.82f, 0.52f};
  rebuildEnvMips(defaultSun);

  return true;
}

void WorldRenderer::Impl::refreshRayResources() {
  allRayResources.clear();
  allRayResources.reserve(blasList.size() + meshes.size() * 2 + bindlessTextures.size());
  for (id<MTLAccelerationStructure> as : blasList) {
    if (as) allRayResources.push_back(as);
  }
  for (const WrGpuMesh& gm : meshes) {
    if (gm.vertices) allRayResources.push_back(gm.vertices);
    if (gm.indices) allRayResources.push_back(gm.indices);
  }
  for (id<MTLTexture> t : bindlessTextures) {
    if (t) allRayResources.push_back(t);
  }
}

bool WorldRenderer::Impl::updateDynamicMesh(uint32_t assetMeshIdx, const std::vector<WorldVertex>& vertices,
                                            const std::vector<uint32_t>& indices,
                                            const std::vector<float>* prevPositions, double* bvhBuildMs) {
  if (assetMeshIdx >= assetMeshToGpu.size() || assetMeshToGpu[assetMeshIdx] == UINT32_MAX) return false;
  if (vertices.empty() || indices.size() < 3) return false;
  const uint32_t gMesh = assetMeshToGpu[assetMeshIdx];
  WrGpuMesh& gm = meshes[gMesh];

  // Wait for any in-flight frames before mutating shared geometry/BLAS buffers.
  for (int i = 0; i < 3; i++) dispatch_semaphore_wait(inFlight, DISPATCH_TIME_FOREVER);
  for (int i = 0; i < 3; i++) dispatch_semaphore_signal(inFlight);

  id<MTLDevice> dev = device->device;
  id<MTLCommandQueue> queue = device->queue;

  // 1. Update vertex, index, and optional previous-position buffers (reusing capacity to avoid alloc churn).
  const size_t vBytes = vertices.size() * sizeof(WorldVertex);
  const size_t iBytes = indices.size() * sizeof(uint32_t);
  bool buffersReallocated = false;
  if (!gm.vertices || gm.vertices.length < vBytes) {
    gm.vertices = [dev newBufferWithLength:std::max(vBytes, vBytes + (vBytes >> 2)) options:MTLResourceStorageModeShared];
    buffersReallocated = true;
  }
  std::memcpy(gm.vertices.contents, vertices.data(), vBytes);

  if (!gm.indices || gm.indices.length < iBytes) {
    gm.indices = [dev newBufferWithLength:std::max(iBytes, iBytes + (iBytes >> 2)) options:MTLResourceStorageModeShared];
    buffersReallocated = true;
  }
  std::memcpy(gm.indices.contents, indices.data(), iBytes);

  const uint32_t oldTris = gm.indexCount / 3;
  const uint32_t newTris = static_cast<uint32_t>(indices.size() / 3);
  gm.indexCount = static_cast<uint32_t>(indices.size());

  const bool wantPrev = prevPositions && prevPositions->size() == vertices.size() * 3u;
  if (wantPrev) {
    const size_t pBytes = prevPositions->size() * sizeof(float);
    if (!gm.prevPos || gm.prevPos.length < pBytes) {
      gm.prevPos = [dev newBufferWithLength:std::max(pBytes, pBytes + (pBytes >> 2)) options:MTLResourceStorageModeShared];
    }
    std::memcpy(gm.prevPos.contents, prevPositions->data(), pBytes);
    gm.hasPrevPos = true;
    hasDynamicMotion = true;
  } else {
    gm.hasPrevPos = false;
  }

  // Update per-instance hasPrevPos bit (bit 3) and totalTriangles count.
  uint32_t instCountForMesh = 0;
  WrInstanceGpuHost* instPtr = static_cast<WrInstanceGpuHost*>(instanceTable.contents);
  for (size_t i = 0; i < hostInstances.size(); i++) {
    if (hostInstances[i].meshIndex == gMesh) {
      instCountForMesh++;
      if (gm.hasPrevPos) hostInstances[i].flags |= 8u;
      else hostInstances[i].flags &= ~8u;
      instPtr[i].flags = hostInstances[i].flags;
    }
  }
  const uint64_t oldTotal = static_cast<uint64_t>(oldTris) * instCountForMesh;
  const uint64_t newTotal = static_cast<uint64_t>(newTris) * instCountForMesh;
  totalTriangles = (totalTriangles >= oldTotal) ? (totalTriangles - oldTotal + newTotal) : newTotal;

  gpuMeshTable[gMesh].vertices = gm.vertices.gpuAddress;
  gpuMeshTable[gMesh].indices = gm.indices.gpuAddress;
  std::memcpy(meshTable.contents, gpuMeshTable.data(), gpuMeshTable.size() * sizeof(WrMeshGpuHost));

  auto makeTriGeom = [&](uint32_t meshId) {
    const WrGpuMesh& m = meshes[meshId];
    auto geom = [MTLAccelerationStructureTriangleGeometryDescriptor descriptor];
    geom.vertexBuffer = m.vertices;
    geom.vertexStride = sizeof(WorldVertex);
    geom.vertexFormat = MTLAttributeFormatFloat3;
    geom.indexBuffer = m.indices;
    geom.indexType = MTLIndexTypeUInt32;
    geom.triangleCount = m.indexCount / 3;
    geom.opaque = (meshMatFlags[meshId] & 1u) == 0u;
    return geom;
  };

  // 2. On first dynamic update of a mesh previously merged into a static bucket, promote it to its own BLAS/TLAS slot.
  bool topologyPromoted = false;
  if (gm.dynamicBlasIdx == UINT32_MAX) {
    topologyPromoted = true;
    if (gm.staticBucket >= 0 && gm.staticBucket < 3) {
      const int b = gm.staticBucket;
      auto& vec = staticBuckets[b];
      vec.erase(std::remove(vec.begin(), vec.end(), gMesh), vec.end());
      gm.staticBucket = -1;
      const uint32_t bBlas = bucketBlasIdx[b];
      const uint32_t bTlas = bucketTlasIdx[b];
      if (bBlas < blasList.size() && bTlas < tlasDescs.size()) {
        if (vec.empty()) {
          // Disable the empty static bucket in TLAS without shifting existing indices.
          tlasDescs[bTlas].mask = 0u;
        } else {
          NSMutableArray<MTLAccelerationStructureGeometryDescriptor*>* geoms =
              [NSMutableArray arrayWithCapacity:vec.size()];
          const uint32_t geomBase = static_cast<uint32_t>(rtGeomMeshesHost.size());
          for (uint32_t mId : vec) {
            [geoms addObject:makeTriGeom(mId)];
            rtGeomMeshesHost.push_back(mId);
          }
          rtInstances[bTlas].meshIndex = geomBase;
          auto bDesc = [MTLPrimitiveAccelerationStructureDescriptor descriptor];
          bDesc.geometryDescriptors = geoms;
          const MTLAccelerationStructureSizes bNeed = [dev accelerationStructureSizesWithDescriptor:bDesc];
          id<MTLAccelerationStructure> bAs = [dev newAccelerationStructureWithSize:bNeed.accelerationStructureSize];
          id<MTLBuffer> bSc = [dev newBufferWithLength:std::max<NSUInteger>(bNeed.buildScratchBufferSize, 16) options:MTLResourceStorageModePrivate];
          id<MTLCommandBuffer> bc = [queue commandBuffer];
          id<MTLAccelerationStructureCommandEncoder> be = [bc accelerationStructureCommandEncoder];
          [be buildAccelerationStructure:bAs descriptor:bDesc scratchBuffer:bSc scratchBufferOffset:0];
          [be endEncoding];
          [bc commit];
          [bc waitUntilCompleted];
          blasList[bBlas] = bAs;
        }
      }
    }

    gm.dynamicBlasIdx = static_cast<uint32_t>(blasList.size());
    blasList.push_back(nil);

    const uint32_t mFlags = meshMatFlags[gMesh];
    const uint32_t geomBase = static_cast<uint32_t>(rtGeomMeshesHost.size());
    rtGeomMeshesHost.push_back(gMesh);

    WrInstanceGpuHost rti{};
    rti.model0 = simd_make_float4(1, 0, 0, 0);
    rti.model1 = simd_make_float4(0, 1, 0, 0);
    rti.model2 = simd_make_float4(0, 0, 1, 0);
    rti.model3 = simd_make_float4(0, 0, 0, 1);
    rti.ncol0 = simd_make_float4(1, 0, 0, 0);
    rti.ncol1 = simd_make_float4(0, 1, 0, 0);
    rti.ncol2 = simd_make_float4(0, 0, 1, 0);
    rti.meshIndex = geomBase;
    rti.material = gm.material;
    rti.flags = ((mFlags & 1u) ? 1u : 0u) | ((mFlags & 4u) ? 2u : 0u) | ((mFlags & 1024u) ? 4u : 0u);
    rtInstances.push_back(rti);

    MTLAccelerationStructureInstanceDescriptor td{};
    td.transformationMatrix.columns[0] = MTLPackedFloat3Make(1, 0, 0);
    td.transformationMatrix.columns[1] = MTLPackedFloat3Make(0, 1, 0);
    td.transformationMatrix.columns[2] = MTLPackedFloat3Make(0, 0, 1);
    td.transformationMatrix.columns[3] = MTLPackedFloat3Make(0, 0, 0);
    td.mask = (mFlags & 1024u) ? 0x04u : ((mFlags & 1u) ? 0x02u : 0x01u);
    td.intersectionFunctionTableOffset = 0;
    td.accelerationStructureIndex = gm.dynamicBlasIdx;
    tlasDescs.push_back(td);

    rtInstanceTable = [dev newBufferWithBytes:rtInstances.data() length:rtInstances.size() * sizeof(WrInstanceGpuHost) options:MTLResourceStorageModeShared];
    rtGeomMeshes = [dev newBufferWithBytes:rtGeomMeshesHost.data() length:rtGeomMeshesHost.size() * sizeof(uint32_t) options:MTLResourceStorageModeShared];
    tlasInstanceDesc = [dev newBufferWithBytes:tlasDescs.data() length:tlasDescs.size() * sizeof(MTLAccelerationStructureInstanceDescriptor) options:MTLResourceStorageModeShared];
  }

  // 3. Rebuild this dynamic mesh's PreferFastBuild BLAS + rebuild TLAS in a single Metal command buffer!
  auto blasDesc = [MTLPrimitiveAccelerationStructureDescriptor descriptor];
  blasDesc.geometryDescriptors = @[makeTriGeom(gMesh)];
  blasDesc.usage = MTLAccelerationStructureUsagePreferFastBuild;
  const MTLAccelerationStructureSizes bNeed = [dev accelerationStructureSizesWithDescriptor:blasDesc];
  if (!blasList[gm.dynamicBlasIdx] || blasList[gm.dynamicBlasIdx].size < bNeed.accelerationStructureSize) {
    const NSUInteger allocSz = std::max<NSUInteger>(bNeed.accelerationStructureSize, bNeed.accelerationStructureSize + (bNeed.accelerationStructureSize >> 2));
    blasList[gm.dynamicBlasIdx] = [dev newAccelerationStructureWithSize:allocSz];
    buffersReallocated = true;
  }
  if (!gm.dynamicScratch || gm.dynamicScratch.length < bNeed.buildScratchBufferSize) {
    gm.dynamicScratch = [dev newBufferWithLength:std::max<NSUInteger>(bNeed.buildScratchBufferSize, 16) options:MTLResourceStorageModePrivate];
  }

  NSMutableArray<id<MTLAccelerationStructure>>* blasArray = [NSMutableArray arrayWithCapacity:blasList.size()];
  for (id<MTLAccelerationStructure> as : blasList) [blasArray addObject:as];
  auto tlasDesc = [MTLInstanceAccelerationStructureDescriptor descriptor];
  tlasDesc.instancedAccelerationStructures = blasArray;
  tlasDesc.instanceCount = tlasDescs.size();
  tlasDesc.instanceDescriptorBuffer = tlasInstanceDesc;
  tlasDesc.instanceDescriptorType = MTLAccelerationStructureInstanceDescriptorTypeDefault;
  tlasDesc.usage = MTLAccelerationStructureUsagePreferFastBuild;
  const MTLAccelerationStructureSizes tNeed = [dev accelerationStructureSizesWithDescriptor:tlasDesc];
  if (!tlas || tlas.size < tNeed.accelerationStructureSize) {
    tlas = [dev newAccelerationStructureWithSize:tNeed.accelerationStructureSize];
  }
  if (!tlasScratch || tlasScratch.length < tNeed.buildScratchBufferSize) {
    tlasScratch = [dev newBufferWithLength:std::max<NSUInteger>(tNeed.buildScratchBufferSize, 16) options:MTLResourceStorageModePrivate];
  }

  id<MTLCommandBuffer> cmd = [queue commandBuffer];
  id<MTLAccelerationStructureCommandEncoder> enc = [cmd accelerationStructureCommandEncoder];
  [enc buildAccelerationStructure:blasList[gm.dynamicBlasIdx] descriptor:blasDesc scratchBuffer:gm.dynamicScratch scratchBufferOffset:0];
  [enc buildAccelerationStructure:tlas descriptor:tlasDesc scratchBuffer:tlasScratch scratchBufferOffset:0];
  [enc endEncoding];
  [cmd commit];
  [cmd waitUntilCompleted];
  if (bvhBuildMs) {
    *bvhBuildMs = (cmd.GPUEndTime > cmd.GPUStartTime) ? (cmd.GPUEndTime - cmd.GPUStartTime) * 1000.0 : 0.0;
  }

  if (buffersReallocated || topologyPromoted) {
    refreshRayResources();
  }
  dynamicSceneMoved = true;
  return true;
}

void WorldRenderer::Impl::ensureCineTargets() {
  if (cineW == width && cineH == height && cineTW == traceW && cineTH == traceH && cinePost[0]) return;
  id<MTLDevice> dev = device->device;
  auto mkTex = [&](int cw, int ch, MTLPixelFormat fmt) {
    MTLTextureDescriptor* d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:fmt
                                                                                 width:static_cast<NSUInteger>(std::max(cw, 1))
                                                                                height:static_cast<NSUInteger>(std::max(ch, 1))
                                                                             mipmapped:NO];
    d.usage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
    d.storageMode = MTLStorageModePrivate;
    return [dev newTextureWithDescriptor:d];
  };
  cineFogTex = mkTex(traceW, traceH, MTLPixelFormatRGBA16Float);
  cineShaftMaskTex = mkTex((width + 1) / 2, (height + 1) / 2, MTLPixelFormatR16Float);
  cineShaftTex = mkTex((width + 1) / 2, (height + 1) / 2, MTLPixelFormatR16Float);
  cinePost[0] = mkTex(width, height, MTLPixelFormatRGBA16Float);
  cinePost[1] = mkTex(width, height, MTLPixelFormatRGBA16Float);
  cineBloomLevels = 0;
  int bw = (width + 1) / 2, bh = (height + 1) / 2;
  while (cineBloomLevels < kCineBloomMaxLevels && std::min(bw, bh) >= 4) {
    cineBloomDownTex[cineBloomLevels] = mkTex(bw, bh, MTLPixelFormatRGBA16Float);
    cineBloomUpTex[cineBloomLevels] = mkTex(bw, bh, MTLPixelFormatRGBA16Float);
    cineBloomLevels++;
    bw = (bw + 1) / 2;
    bh = (bh + 1) / 2;
  }
  cineW = width; cineH = height; cineTW = traceW; cineTH = traceH;
}

void WorldRenderer::Impl::ensureTargets(int w, int h, int tw, int th) {
  if (width == w && height == h && traceW == tw && traceH == th && gDepth && sharcAccum && finalTex) return;
  id<MTLDevice> dev = device->device;
  auto mkTex = [&](int cw, int ch, MTLPixelFormat fmt, MTLTextureUsage usage, MTLStorageMode mode = MTLStorageModePrivate) {
    MTLTextureDescriptor* d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:fmt
                                                                                 width:static_cast<NSUInteger>(cw)
                                                                                height:static_cast<NSUInteger>(ch)
                                                                             mipmapped:NO];
    d.usage = usage;
    d.storageMode = mode;
    return [dev newTextureWithDescriptor:d];
  };
  const MTLTextureUsage gbufUsage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
  const MTLTextureUsage rwUsage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;

  finalTex = mkTex(w, h, MTLPixelFormatBGRA8Unorm_sRGB, MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead, MTLStorageModeShared);
  gDepth = mkTex(tw, th, MTLPixelFormatDepth32Float, MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead);
  for (int i = 0; i < 2; i++) {
    gPosId[i] = mkTex(tw, th, MTLPixelFormatRGBA32Float, gbufUsage);
    gNorm[i] = mkTex(tw, th, MTLPixelFormatRGBA16Float, gbufUsage);
    diTex[i] = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
    diffHist[i] = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
    skyHist[i] = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
    specHist[i] = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
    moments[i] = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
    hLen[i] = mkTex(tw, th, MTLPixelFormatRG16Float, rwUsage);
    rsPos[i] = mkTex(tw, th, MTLPixelFormatRGBA32Float, rwUsage);
    rsAux[i] = mkTex(tw, th, MTLPixelFormatRGBA32Float, rwUsage);
    rsL[i] = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
    // fp32: a still export averages hundreds of frames, and at 1/N half precision rounds each new frame away.
    taa[i] = mkTex(w, h, MTLPixelFormatRGBA32Float, rwUsage);
  }
  gMat = mkTex(tw, th, MTLPixelFormatRGBA16Float, gbufUsage);
  gMotion = mkTex(tw, th, MTLPixelFormatRG16Float, gbufUsage);
  giQuarter = mkTex((tw + 1) / 2, (th + 1) / 2, MTLPixelFormatRGBA16Float, rwUsage);
  giSkyQ = mkTex((tw + 1) / 2, (th + 1) / 2, MTLPixelFormatRGBA16Float, rwUsage);
  skyRaw = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
  rawAcc = mkTex(tw, th, MTLPixelFormatRGBA32Float, rwUsage);
  diffRaw = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
  rsCandPos = mkTex(tw, th, MTLPixelFormatRGBA32Float, rwUsage);
  rsCandAux = mkTex(tw, th, MTLPixelFormatRGBA32Float, rwUsage);
  rsCandL = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
  restirPrevValid = false;
  specRaw = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
  diffPing = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
  specPing = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
  diffPong = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
  visPing = mkTex(tw, th, MTLPixelFormatRG16Float, rwUsage);
  visPong = mkTex(tw, th, MTLPixelFormatRG16Float, rwUsage);
  colorTrace = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
  mfxScaler = nil;
  if (const char* e = std::getenv("BM_WR_MFX"); e && std::atoi(e) != 0) {
    if (@available(macOS 26.0, *)) {
      MTLFXTemporalDenoisedScalerDescriptor* sd = [[MTLFXTemporalDenoisedScalerDescriptor alloc] init];
      sd.colorTextureFormat = MTLPixelFormatRGBA16Float;
      sd.outputTextureFormat = MTLPixelFormatRGBA16Float;
      sd.depthTextureFormat = MTLPixelFormatDepth32Float;
      sd.motionTextureFormat = MTLPixelFormatRG16Float;
      sd.diffuseAlbedoTextureFormat = MTLPixelFormatRGBA16Float;
      sd.specularAlbedoTextureFormat = MTLPixelFormatRGBA16Float;
      sd.normalTextureFormat = MTLPixelFormatRGBA16Float;
      sd.roughnessTextureFormat = MTLPixelFormatR16Float;
      sd.autoExposureEnabled = YES;
      sd.inputWidth = static_cast<NSUInteger>(tw);
      sd.inputHeight = static_cast<NSUInteger>(th);
      sd.outputWidth = static_cast<NSUInteger>(w);
      sd.outputHeight = static_cast<NSUInteger>(h);
      id<MTLFXTemporalDenoisedScaler> sc = [sd newTemporalDenoisedScalerWithDevice:dev];
      if (sc) {
        mfxScaler = sc;
        mfxNormal = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
        mfxDiffAlb = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
        mfxSpecAlb = mkTex(tw, th, MTLPixelFormatRGBA16Float, rwUsage);
        mfxRough = mkTex(tw, th, MTLPixelFormatR16Float, rwUsage);
        mfxOut = mkTex(w, h, MTLPixelFormatRGBA16Float, sc.outputTextureUsage | rwUsage | MTLTextureUsageRenderTarget);
        mfxReset = true;
      } else {
        std::fprintf(stderr, "world-rtpt: MetalFX denoised scaler unavailable for %dx%d -> %dx%d\n", tw, th, w, h);
      }
    }
  }

  const NSUInteger tilesX = static_cast<NSUInteger>((tw + 7) / 8);
  const NSUInteger tilesY = static_cast<NSUInteger>((th + 7) / 8);
  const NSUInteger tileBytes = std::max<NSUInteger>(tilesX * tilesY * sizeof(uint32_t), 16);
  // Glass queue holds one coordinate per eligible pixel; no fixed-size truncation.
  if (rtptGlassConfig().pack && (tw <= 0 || th <= 0 || tw > 65535 || th > 65535))
    throw std::runtime_error("RTPT packed glass dimensions exceed the lossless coordinate format");
  const NSUInteger glassBytes = rtptGlassConfig().pack
      ? std::max<NSUInteger>(static_cast<NSUInteger>(tw) * static_cast<NSUInteger>(th) * sizeof(uint32_t), 16)
      : tileBytes;
  glassTiles = [dev newBufferWithLength:glassBytes options:MTLResourceStorageModePrivate];
  if (!glassTiles) throw std::runtime_error("RTPT glass queue allocation failed; restart with BM_RTPT_GLASS_PACK=0");
  opaqueTiles = [dev newBufferWithLength:tileBytes options:MTLResourceStorageModePrivate];
  floorTiles = [dev newBufferWithLength:tileBytes options:MTLResourceStorageModePrivate];
  specTiles = [dev newBufferWithLength:tileBytes options:MTLResourceStorageModePrivate];
  if (!tileIndirect) {
    const uint32_t initArgs[20] = {
        0u, 1u, 1u, 0u,
        0u, 1u, 1u, 0u,
        0u, 1u, 1u, 0u,
        0u, 1u, 1u, 0u,
        0u, 1u, 1u, 0u,  // offset 64: packed diffuse GI groups
    };
    tileIndirectZero = [dev newBufferWithBytes:initArgs length:sizeof(initArgs) options:MTLResourceStorageModeShared];
    tileIndirect = [dev newBufferWithLength:sizeof(initArgs) options:MTLResourceStorageModePrivate];
  }
  if (!sharcAccum) {
    sharcAccum = [dev newBufferWithLength:kWrSharcCap * sizeof(WrSharcAccumGpu) options:MTLResourceStorageModePrivate];
    sharcResolved = [dev newBufferWithLength:kWrSharcCap * sizeof(WrSharcResolvedGpu) options:MTLResourceStorageModePrivate];
    if (rtptCoreConfig().init) {
      sharcInitPending = true;
    } else {
    id<MTLCommandBuffer> cmd = [device->queue commandBuffer];
    id<MTLBlitCommandEncoder> blit = [cmd blitCommandEncoder];
    [blit fillBuffer:sharcAccum range:NSMakeRange(0, sharcAccum.length) value:0];
    [blit fillBuffer:sharcResolved range:NSMakeRange(0, sharcResolved.length) value:0];
    [blit endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    }
  }

  width = w;
  height = h;
  traceW = tw;
  traceH = th;
  hasHistory = false;
  stillFrames = 0;
}

FrameStats WorldRenderer::Impl::drawFrame(const Camera& cameraIn, const WorldFrameOptions& options, id<CAMetalDrawable> drawable) {
  FrameStats stats;
  const auto started = std::chrono::steady_clock::now();
  if (!rtptCoreLog) rtptCoreLog = RtptCoreFrameLog::open("world");
  if (width < 1 || height < 1) return stats;

  // Adaptive internal trace resolution: native 1:1 up to ~720p, Quality-mode Halton TAAU on 1080p/Retina/4K.
  // Floor at 0.35 on 7.7M-px 2x HiDPI Retina screens (= 70% logical Retina Quality TAAU, ~915k trace px -> 30-45+ FPS live!).
  double traceScale = 1.0;
  const double totalPx = static_cast<double>(width) * static_cast<double>(height);
  const double targetTracePx = (totalTriangles > 1500000ULL) ? 920000.0 : 1250000.0;
  if (options.renderScale > 0.0f) {
    traceScale = std::clamp(static_cast<double>(options.renderScale), 0.25, 1.0);
  } else if (const char* envScale = std::getenv("BM_RTPT_SCALE")) {
    const double s = std::atof(envScale);
    if (s >= 0.30 && s <= 1.0) traceScale = s;
  } else if (totalPx > targetTracePx) {
    traceScale = std::clamp(std::sqrt(targetTracePx / totalPx), 0.35, 1.0);
  }
  int tw = width, th = height;
  if (traceScale < 0.995) {
    tw = std::clamp(static_cast<int>(std::lround(width * traceScale) + 1) & ~1, std::min(64, width), width);
    th = std::clamp(static_cast<int>(std::lround(height * traceScale) + 1) & ~1, std::min(64, height), height);
  }
  ensureTargets(width, height, tw, th);
  const bool taauActive = (traceW < width || traceH < height);

  id<MTLTexture> target = drawable ? drawable.texture : finalTex;
  if (!target) return stats;
  if (drawable && (static_cast<int>(target.width) != width || static_cast<int>(target.height) != height)) {
    return stats;
  }

  // Ensure standard right-handed +Y up even if caller constructed a default LDraw Camera.
  Camera camera = cameraIn;
  if (camera.up.y < 0.0 && std::abs(camera.up.x) < 1e-6 && std::abs(camera.up.z) < 1e-6) {
    camera.up = {0.0, 1.0, 0.0};
  }
  camera.aspect = static_cast<double>(width) / static_cast<double>(height);
  if (!bounds.empty()) {
    const double diag = std::max(1e-2, bm::length(bounds.max - bounds.min));
    const double eyeDist = bm::length((bounds.min + bounds.max) * 0.5 - camera.eye);
    if (camera.far < eyeDist + diag * 1.5) camera.far = std::max(camera.far, (eyeDist + diag) * 2.5);
    if (camera.near <= 0.0 || camera.near > diag * 0.05) camera.near = std::max(diag * 2e-4, 0.01);
  }

  const bool lookChanged = hasHistory && !sameOpt(options, lastOptions);
  const bool camSame = hasHistory && sameCam(camera, lastCamera);
  if (lookChanged) {
    hasHistory = false;
    stillFrames = 0;
  }
  if (hasHistory && !sameFog(options.cinematic, lastOptions.cinematic)) {
    hasHistory = false;  // TAA history only; the light caches stay valid
    stillFrames = 0;
  }
  const bool sceneMoving = dynamicSceneMoved;
  dynamicSceneMoved = false;
  stillFrames = (camSame && !lookChanged && !sceneMoving && hasHistory) ? (stillFrames + 1u) : 1u;
  lastCamera = camera;
  lastOptions = options;

  const auto coreWaitStart = std::chrono::steady_clock::now();
  dispatch_semaphore_wait(inFlight, DISPATCH_TIME_FOREVER);
  const double coreWaitMs = std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-coreWaitStart).count();

  // Halton(2, 3) subpixel jitter.
  const uint32_t jitterPeriod = taauActive ? 32u : 16u;
  const uint32_t jitterIdx = (frameIdx % jitterPeriod) + 1u;
  const float jx = (frameIdx == 0u && !hasHistory) ? 0.0f : (halton(jitterIdx, 2u) - 0.5f);
  const float jy = (frameIdx == 0u && !hasHistory) ? 0.0f : (halton(jitterIdx, 3u) - 0.5f);

  Mat4 view = viewMatrix(camera, {0, 0, 0});
  const Mat4 proj = projectionMatrix(camera);
  // Thin lens: once the view is still, each frame looks from a point on the lens disk, sheared so
  // the focus plane stays put; the still-frame accumulation averages them into the blur.
  bm::Vec3 lensEye = camera.eye;
  if (options.lensRadius > 0.0f && camera.orthoHalfHeight <= 0 && stillFrames >= 2u) {
    const double focus = options.focusDistance > 0.0f ? static_cast<double>(options.focusDistance)
                                                      : std::max(1e-3, bm::length(camera.target - camera.eye));
    // Concentric (Shirley-Chiu) map of a Halton (5, 7) point onto the unit disk.
    const double a = 2.0 * halton(stillFrames, 5u) - 1.0, b = 2.0 * halton(stillFrames, 7u) - 1.0;
    double r = 0, phi = 0;
    if (a != 0 || b != 0) {
      if (std::abs(a) > std::abs(b)) r = a, phi = (M_PI / 4) * (b / a);
      else r = b, phi = (M_PI / 2) - (M_PI / 4) * (a / b);
    }
    const double ox = options.lensRadius * r * std::cos(phi), oy = options.lensRadius * r * std::sin(phi);
    Mat4 lens{{1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1}};
    lens.m[8] = static_cast<float>(-ox / focus);  // x += -ox * z / F (z is negative ahead)
    lens.m[9] = static_cast<float>(-oy / focus);
    lens.m[12] = static_cast<float>(-ox);
    lens.m[13] = static_cast<float>(-oy);
    view = multiply(lens, view);
    bm::Vec3 r0, u0, f0;
    camBasis(camera, r0, u0, f0);
    lensEye = camera.eye + r0 * ox + u0 * oy;
  }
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
  const simd_float4x4 vpUnjittered = simdMat(multiply(proj, view));
  const simd_float4x4 vpJittered = simdMat(multiply(projJittered, view));

  bm::Vec3 right, up, forward;
  camBasis(camera, right, up, forward);

  // Normalize sun direction and rebuild procedural sky IBL mip pyramid if sun moved without HDRI.
  bm::Vec3 sunD{options.sunDir[0], options.sunDir[1], options.sunDir[2]};
  sunD = bm::length(sunD) > 1e-6 ? bm::normalized(sunD) : bm::Vec3{0.22, 0.82, 0.52};
  if (!hasHdr && (std::abs(envSunDir[0] - static_cast<float>(sunD.x)) > 1e-3f ||
                  std::abs(envSunDir[1] - static_cast<float>(sunD.y)) > 1e-3f ||
                  std::abs(envSunDir[2] - static_cast<float>(sunD.z)) > 1e-3f)) {
    const float sd[3] = {static_cast<float>(sunD.x), static_cast<float>(sunD.y), static_cast<float>(sunD.z)};
    rebuildEnvMips(sd);
  }

  // Studio 4-softbox rig in +Y UP space (matching BrickMotion's crisp white-studio product look!).
  bm::Vec3 ahead = {forward.x, 0.0, forward.z};
  ahead = bm::length(ahead) > 1e-6 ? bm::normalized(ahead) : bm::Vec3{0, 0, -1};
  const bm::Vec3 upY{0, 1, 0};
  const bm::Vec3 rigRight = bm::normalized(bm::cross(ahead, upY));

  const double diag = bounds.empty() ? 10.0 : std::max(0.1, bm::length(bounds.max - bounds.min));
  const float sharcBase = std::max(0.015f, static_cast<float>(diag / 140.0));
  const double floorY = bounds.empty() ? 0.0 : (bounds.min.y - diag * 1e-4);

  const float sunCosR = options.studioRig
      ? static_cast<float>(std::sqrt(1.0 - kRigSinSquared))
      : std::cos(std::clamp(options.sunAngularRadius, 0.003f, 0.25f));
  const float sunSinSq = options.studioRig
      ? static_cast<float>(kRigSinSquared)
      : (1.0f - sunCosR * sunCosR);

  WrUniformsGpu u{};
  u.viewProjJittered = vpJittered;
  u.viewProjUnjittered = vpUnjittered;
  u.prevViewProj = hasHistory ? prevViewProj : vpUnjittered;
  u.eye = f4(lensEye, std::tan(camera.fovY * 0.5));
  u.right = f4(right, camera.aspect);
  u.up = f4(up, camera.orthoHalfHeight);
  u.forward = f4(forward, camera.near);
  // An HDR's own sun replaces the synthetic one: it is part of the environment, so the sky intensity scales it and
  // options.sunDir / sunIntensity do not apply.
  const bool hdrSunOn = hasHdr && hdrSun.found && !options.studioRig;
  float sunCosRUse = sunCosR, sunSinSqUse = sunSinSq;
  if (hdrSunOn) {
    const float* E = hdrSun.irradiance;
    const float lumE = std::max(0.2126f * E[0] + 0.7152f * E[1] + 0.0722f * E[2], 1e-6f);
    u.sun = simd_make_float4(hdrSun.dir[0], hdrSun.dir[1], hdrSun.dir[2],
                             hdrSunMode() == 2 ? 0.0f : lumE * options.skyIntensity);
    u.sunColor = simd_make_float4(E[0] / lumE, E[1] / lumE, E[2] / lumE, 1.0f);
    const float r = std::clamp(hdrSun.angularRadius, 0.003f, 0.25f);
    sunCosRUse = std::cos(r);
    sunSinSqUse = 1.0f - sunCosRUse * sunCosRUse;
  } else {
    u.sun = f4(sunD, options.sunIntensity);
    u.sunColor = simd_make_float4(1.0f, 1.0f, 1.0f, 0.0f);
  }
  u.sky = simd_make_float4(options.studioRig ? static_cast<float>(kWorldStrength) : options.skyIntensity,
                           sunCosRUse,
                           std::max(options.exposure, 0.05f),
                           sunSinSqUse);
  for (int i = 0; i < 4; i++) {
    const bm::Vec3 d = bm::normalized(rigRight * kRigToward[i][0] + ahead * kRigToward[i][1] + upY * kRigToward[i][2]);
    u.studioLights[i] = f4(d, kRigStrength[i] * (i == 0 ? 1.0f : kPathFillShare));
  }
  u.background = simd_make_float4(options.background[0], options.background[1], options.background[2], static_cast<float>(floorY));
  const double aabbPad = std::max(diag * 0.005, 1e-4);
  const bm::Vec3 sMin = bounds.empty() ? bm::Vec3{-1, -1, -1} : (bounds.min - bm::Vec3{aabbPad, aabbPad, aabbPad});
  const bm::Vec3 sMax = bounds.empty() ? bm::Vec3{1, 1, 1} : (bounds.max + bm::Vec3{aabbPad, aabbPad, aabbPad});
  u.sceneMin = f4(sMin, sharcBase);
  u.sceneMax = f4(sMax, lookChanged ? 0.35f : 0.96f);
  u.jitter = simd_make_float4(jx, jy, prevJitter[0], prevJitter[1]);
  u.size = simd_make_uint4(static_cast<uint32_t>(traceW), static_cast<uint32_t>(traceH), frameIdx, stillFrames);
  const uint32_t modeBits = (options.clay ? 1u : 0u) | (options.studioRig ? 2u : 0u) |
                            (options.floor ? 4u : 0u) | (hasHdr ? 8u : 0u) |
                            (hasDynamicMotion ? 16u : 0u) | (options.debugMotionVectors ? 32u : 0u) |
                            (options.lightBounce ? 0u : 64u) | (options.reflections ? 0u : 128u) |
                            (options.shadows ? 0u : 256u) | (options.relief ? 0u : 512u) |
                            ((hasHdr && (envFisBits() & 1u)) ? 1024u : 0u) | ((hasHdr && (envFisBits() & 4u)) ? 2048u : 0u) |
                            ((hasHdr && (envFisBits() & 8u)) ? 4096u : 0u);
  // ReSTIR GI on the moving view (BM_WR_RESTIR=1). Needs last frame's reservoirs to have been written too.
  static const bool restirOn = [] { const char* e = std::getenv("BM_WR_RESTIR"); return e && std::atoi(e) != 0; }();
  const bool restirNow = restirOn && stillFrames <= 1u && restirTemporal && restirSpatial;
  const uint32_t restirBits = restirNow ? (8192u | ((restirPrevValid && hasHistory) ? 16384u : 0u)) : 0u;
  restirPrevValid = restirNow;
  u.flags = simd_make_uint4(tlas != nil ? 1u : 0u, hasHistory ? 1u : 0u, hasAlphaMask ? 1u : 0u, modeBits | restirBits);
  u.params = simd_make_uint4(static_cast<uint32_t>(std::max(1, options.maxSamples)), 1u, static_cast<uint32_t>(hostInstances.size()), debugViewMode());
  u.outSize = simd_make_uint4(static_cast<uint32_t>(width), static_cast<uint32_t>(height), taauActive ? 1u : 0u,
                              options.converge ? 1u : 0u);
  u.grade = simd_make_float4(options.contrast, options.saturation, static_cast<float>(static_cast<int>(options.curve)), 0.0f);

  // Cinematic layer: lengths scale with the scene diagonal, so one setting suits any asset size.
  const WorldFrameOptions::Cinematic& cin = options.cinematic;
  const bool cineFogOn = cin.fog && cineFog != nil;
  const bool mfxOn = mfxScaler != nil && !options.converge;
  const bool cineShaftsOn = cin.shafts && cineShaftMask != nil && cineShaftBlur != nil && cineComposite != nil;
  const bool cineBloomOn = cin.bloom && cineBloomDown != nil && cineBloomUp != nil && cineComposite != nil;
  WrCineGpu cine{};
  {
    const float d = static_cast<float>(diag);
    const float sceneH = bounds.empty() ? d : static_cast<float>(std::max(bounds.max.y - bounds.min.y, 1e-6));
    const float baseY = static_cast<float>(floorY) + std::max(cin.fogHeight, 0.0f) * sceneH;
    cine.fog = simd_make_float4(std::max(cin.fogDensity, 0.0f) / d, cin.fogFalloff / d, baseY,
                                std::clamp(cin.fogAnisotropy, -0.95f, 0.95f));
    cine.fogAlbedo = simd_make_float4(cin.fogColor[0], cin.fogColor[1], cin.fogColor[2], std::max(cin.fogSkyDistance, 0.0f) * d);
    // The sun the shading uses: the HDR's own (its irradiance even when it is left in the environment), else the
    // synthetic one with the renderer's warm daylight tint. The studio rig has no sun to scatter.
    simd_float3 sunE = simd_make_float3(0.0f, 0.0f, 0.0f);
    if (hdrSunOn) {
      sunE = simd_make_float3(hdrSun.irradiance[0], hdrSun.irradiance[1], hdrSun.irradiance[2]) * options.skyIntensity;
    } else if (!options.studioRig) {
      const float p = options.clay ? std::min(options.sunIntensity, 4.2f) : options.sunIntensity;
      sunE = options.clay ? simd_make_float3(1.0f, 0.99f, 0.97f) * p : simd_make_float3(1.0f, 0.96f, 0.89f) * p;
    }
    cine.sunE = simd_make_float4(sunE.x, sunE.y, sunE.z, 0.0f);
    const float facing = static_cast<float>(bm::dot(forward, bm::Vec3{u.sun.x, u.sun.y, u.sun.z}));
    const float fade = std::clamp((facing - 0.05f) / 0.35f, 0.0f, 1.0f);
    cine.shafts = simd_make_float4(std::max(cin.shaftStrength, 0.0f), fade * fade * (3.0f - 2.0f * fade), 0.0f, 0.0f);
    cine.bloom = simd_make_float4(std::clamp(cin.bloomStrength, 0.0f, 1.0f), 0.0f, 0.0f, 0.0f);
    cine.lift = simd_make_float4(cin.lift[0], cin.lift[1], cin.lift[2], cin.grade ? 1.0f : 0.0f);
    cine.gamma = simd_make_float4(cin.gamma[0], cin.gamma[1], cin.gamma[2], 0.0f);
    cine.gain = simd_make_float4(cin.gain[0], cin.gain[1], cin.gain[2], 0.0f);
  }
  if (cineFogOn || cineShaftsOn || cineBloomOn) {
    ensureCineTargets();
    cine.bloom.y = static_cast<float>(cineBloomLevels);
  }

  const int cur = static_cast<int>(frameIdx & 1u);
  const int prev = cur ^ 1;
  const MTLSize tg = MTLSizeMake(8, 8, 1);

  id<MTLCommandBuffer> cmd = [device->queue commandBuffer];
  const bool profile = std::getenv("BM_RTPT_PROFILE") != nullptr;
  auto submitStage = [&](const char* label) {
    if (!profile) return;
    [cmd commit];
    [cmd waitUntilCompleted];
    const double ms = (cmd.GPUEndTime - cmd.GPUStartTime) * 1000.0;
    // BM_RTPT_PROFILE=all logs every frame (with the frame counter); anything else logs frame 15 only.
    static const bool profileAll = std::strcmp(std::getenv("BM_RTPT_PROFILE"), "all") == 0;
    if (profileAll) std::fprintf(stderr, "world-rtpt-prof f=%u %-18s %6.2f ms\n", static_cast<unsigned>(frameIdx), label, ms);
    else if (frameIdx == 15u) std::fprintf(stderr, "world-rtpt-prof %-18s %6.2f ms\n", label, ms);
    cmd = [device->queue commandBuffer];
  };

  // Reset indirect tile counters (and SHaRC cache on look switches).
  {
    id<MTLBlitCommandEncoder> blit = [cmd blitCommandEncoder];
    [blit copyFromBuffer:tileIndirectZero sourceOffset:0 toBuffer:tileIndirect destinationOffset:0 size:tileIndirectZero.length];
    if (lookChanged || sharcInitPending) {
      sharcInitPending = false;
      [blit fillBuffer:sharcAccum range:NSMakeRange(0, sharcAccum.length) value:0];
      [blit fillBuffer:sharcResolved range:NSMakeRange(0, sharcResolved.length) value:0];
    }
    [blit endEncoding];
  }

  // PASS 1: 32-byte/px Bindless PBR G-Buffer + Alpha-Cutout + Glass + Optional Studio Floor.
  {
    MTLRenderPassDescriptor* rp = [MTLRenderPassDescriptor renderPassDescriptor];
    id<MTLTexture> cols[4] = {gPosId[cur], gNorm[cur], gMat, gMotion};
    for (int i = 0; i < 4; i++) {
      rp.colorAttachments[i].texture = cols[i];
      rp.colorAttachments[i].loadAction = MTLLoadActionClear;
      rp.colorAttachments[i].clearColor = MTLClearColorMake(0, 0, 0, 0);
      rp.colorAttachments[i].storeAction = MTLStoreActionStore;
    }
    rp.depthAttachment.texture = gDepth;
    rp.depthAttachment.loadAction = MTLLoadActionClear;
    rp.depthAttachment.clearDepth = 0.0;
    rp.depthAttachment.storeAction = mfxOn ? MTLStoreActionStore : MTLStoreActionDontCare;

    id<MTLRenderCommandEncoder> re = [cmd renderCommandEncoderWithDescriptor:rp];
    [re setDepthStencilState:depthWrite];
    [re setCullMode:MTLCullModeNone];
    [re setVertexBytes:&u length:sizeof(u) atIndex:1];
    [re setFragmentBytes:&u length:sizeof(u) atIndex:1];
    [re setFragmentBuffer:materialTable offset:0 atIndex:2];
    if (!bindlessTextures.empty()) {
      [re useResources:reinterpret_cast<id<MTLResource> const*>(bindlessTextures.data())
                 count:bindlessTextures.size()
                 usage:MTLResourceUsageRead
                stages:MTLRenderStageFragment];
    }

    // 1a. Opaque + Alpha-Cutout meshes (hardware-instanced by mesh!)
    [re setRenderPipelineState:gbufOpaque];
    for (const WrDrawBatch& b : drawBatches) {
      if (b.isGlass && !options.clay) continue;
      const WrGpuMesh& gm = meshes[b.meshIndex];
      [re setVertexBuffer:gm.vertices offset:0 atIndex:0];
      [re setVertexBuffer:instanceTable offset:b.firstInstance * sizeof(WrInstanceGpuHost) atIndex:2];
      [re setVertexBuffer:(gm.prevPos ? gm.prevPos : gm.vertices) offset:0 atIndex:3];
      [re drawIndexedPrimitives:MTLPrimitiveTypeTriangle
                     indexCount:gm.indexCount
                      indexType:MTLIndexTypeUInt32
                    indexBuffer:gm.indices
              indexBufferOffset:0
                  instanceCount:b.instanceCount];
      stats.drawCalls++;
      stats.instances += b.instanceCount;
      stats.triangles += static_cast<uint64_t>(gm.indexCount / 3) * b.instanceCount;
    }

    // 1b. Refractive/Volumetric Glass meshes (hardware-instanced by mesh!)
    if (hasGlass && !options.clay) {
      [re setRenderPipelineState:gbufGlass];
      for (const WrDrawBatch& b : drawBatches) {
        if (!b.isGlass) continue;
        const WrGpuMesh& gm = meshes[b.meshIndex];
        [re setVertexBuffer:gm.vertices offset:0 atIndex:0];
        [re setVertexBuffer:instanceTable offset:b.firstInstance * sizeof(WrInstanceGpuHost) atIndex:2];
        [re setVertexBuffer:(gm.prevPos ? gm.prevPos : gm.vertices) offset:0 atIndex:3];
        [re drawIndexedPrimitives:MTLPrimitiveTypeTriangle
                       indexCount:gm.indexCount
                        indexType:MTLIndexTypeUInt32
                      indexBuffer:gm.indices
                indexBufferOffset:0
                    instanceCount:b.instanceCount];
        stats.drawCalls++;
        stats.instances += b.instanceCount;
        stats.triangles += static_cast<uint64_t>(gm.indexCount / 3) * b.instanceCount;
      }
    }

    // 1c. Optional Studio Shadow-Catcher Floor
    if (options.floor) {
      [re setRenderPipelineState:gbufFloor];
      [re drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:6];
    }
    [re endEncoding];
  }
  submitStage("1. G-Buffer");

  const MTLSize tileGroups = MTLSizeMake(static_cast<NSUInteger>((traceW + 7) / 8),
                                         static_cast<NSUInteger>((traceH + 7) / 8), 1);
  const MTLSize traceGrid = MTLSizeMake(static_cast<NSUInteger>(traceW), static_cast<NSUInteger>(traceH), 1);
  const MTLSize outGrid = MTLSizeMake(static_cast<NSUInteger>(width), static_cast<NSUInteger>(height), 1);

  auto bindRayResources = [&](id<MTLComputeCommandEncoder> ce) {
    if (!allRayResources.empty()) {
      [ce useResources:allRayResources.data() count:allRayResources.size() usage:MTLResourceUsageRead];
    }
  };

  // Unified Single-Command-Encoder Compute Pipeline (PASSES 2 -> 6b): eliminates 10 redundant encoder boundaries!
  {
    id<MTLComputeCommandEncoder> ce = [cmd computeCommandEncoder];
    bindRayResources(ce);

    // PASS 2: SHaRC World-Space Radiance Cache Resolve
    [ce setComputePipelineState:sharcResolve];
    [ce setBytes:&u length:sizeof(u) atIndex:0];
    [ce setBuffer:sharcAccum offset:0 atIndex:1];
    [ce setBuffer:sharcResolved offset:0 atIndex:2];
    [ce dispatchThreads:MTLSizeMake(kWrSharcCap, 1, 1) threadsPerThreadgroup:MTLSizeMake(256, 1, 1)];
    if (profile) { [ce endEncoding]; submitStage("2. SHaRC"); ce = [cmd computeCommandEncoder]; bindRayResources(ce); }

    // PASS 3: Blue-Noise Cosine-Weighted Direct Sun / Studio Lighting + 8x8 Tile Compaction
    [ce setComputePipelineState:directPass];
    [ce setBytes:&u length:sizeof(u) atIndex:0];
    [ce setAccelerationStructure:tlas atBufferIndex:1];
    [ce setBuffer:rtInstanceTable offset:0 atIndex:2];
    [ce setBuffer:meshTable offset:0 atIndex:3];
    [ce setBuffer:materialTable offset:0 atIndex:4];
    [ce setBuffer:tileIndirect offset:0 atIndex:5];
    [ce setBuffer:glassTiles offset:0 atIndex:6];
    [ce setBuffer:opaqueTiles offset:0 atIndex:7];
    [ce setBuffer:floorTiles offset:0 atIndex:8];
    [ce setBuffer:rtGeomMeshes offset:0 atIndex:9];
    [ce setBuffer:specTiles offset:0 atIndex:10];
    [ce setTexture:gPosId[cur] atIndex:0];
    [ce setTexture:gNorm[cur] atIndex:1];
    [ce setTexture:gMotion atIndex:2];
    [ce setTexture:gPosId[prev] atIndex:3];
    [ce setTexture:gNorm[prev] atIndex:4];
    [ce setTexture:diTex[prev] atIndex:5];
    [ce setTexture:diTex[cur] atIndex:6];
    [ce setTexture:gMat atIndex:7];
    [ce dispatchThreadgroups:tileGroups threadsPerThreadgroup:tg];
    if (profile) { [ce endEncoding]; submitStage("3. Direct+Tiles"); ce = [cmd computeCommandEncoder]; bindRayResources(ce); }

    // PASS 4a: Indirect Tile-Compacted Floor Shadow Catcher
    if (options.floor) {
      [ce setComputePipelineState:traceFloor];
      [ce setBytes:&u length:sizeof(u) atIndex:0];
      [ce setAccelerationStructure:tlas atBufferIndex:1];
      [ce setBuffer:rtInstanceTable offset:0 atIndex:2];
      [ce setBuffer:meshTable offset:0 atIndex:3];
      [ce setBuffer:materialTable offset:0 atIndex:4];
      [ce setBuffer:floorTiles offset:0 atIndex:5];
      [ce setBuffer:rtGeomMeshes offset:0 atIndex:6];
      [ce setTexture:gPosId[cur] atIndex:0];
      [ce setTexture:gMotion atIndex:1];
      [ce setTexture:gPosId[prev] atIndex:2];
      [ce setTexture:diffHist[prev] atIndex:3];
      [ce setTexture:diffRaw atIndex:4];
      [ce dispatchThreadgroupsWithIndirectBuffer:tileIndirect indirectBufferOffset:32 threadsPerThreadgroup:tg];
      if (profile) { [ce endEncoding]; submitStage("4a. Floor"); ce = [cmd computeCommandEncoder]; bindRayResources(ce); }
    }

    // PASS 4b-1: trace each opaque pixel during motion, then amortize the still view over eight frames.
    const bool fullGi = stillFrames <= 1u;
    {
      [ce setComputePipelineState:traceGi];
      [ce setBytes:&u length:sizeof(u) atIndex:0];
      [ce setAccelerationStructure:tlas atBufferIndex:1];
      [ce setBuffer:rtInstanceTable offset:0 atIndex:2];
      [ce setBuffer:meshTable offset:0 atIndex:3];
      [ce setBuffer:materialTable offset:0 atIndex:4];
      [ce setBuffer:sharcResolved offset:0 atIndex:5];
      [ce setBuffer:sharcAccum offset:0 atIndex:6];
      [ce setBuffer:rtGeomMeshes offset:0 atIndex:7];
      [ce setBuffer:opaqueTiles offset:0 atIndex:8];
      if (rtptCoreConfig().gi) [ce setBuffer:tileIndirect offset:0 atIndex:9];
      [ce setTexture:gPosId[cur] atIndex:0];
      [ce setTexture:gNorm[cur] atIndex:1];
      [ce setTexture:diTex[cur] atIndex:2];
      [ce setTexture:envMips atIndex:3];
      [ce setTexture:(fullGi ? diffRaw : giQuarter) atIndex:4];
      [ce setTexture:(fullGi ? skyRaw : giSkyQ) atIndex:5];
      [ce setTexture:rawAcc atIndex:6];
      [ce setTexture:specRaw atIndex:7];
      [ce setTexture:gMotion atIndex:8];
      [ce setTexture:moments[prev] atIndex:9];
      [ce setTexture:hLen[prev] atIndex:10];
      [ce setTexture:rsCandPos atIndex:11];
      [ce setTexture:rsCandAux atIndex:12];
      [ce setTexture:rsCandL atIndex:13];
      if (fullGi) {
        [ce dispatchThreadgroupsWithIndirectBuffer:tileIndirect indirectBufferOffset:16 threadsPerThreadgroup:tg];
      } else if (rtptCoreConfig().gi) {
        [ce dispatchThreadgroupsWithIndirectBuffer:tileIndirect indirectBufferOffset:64 threadsPerThreadgroup:tg];
      } else {
        [ce dispatchThreads:MTLSizeMake((giQuarter.width + 1) / 2, giQuarter.height, 1) threadsPerThreadgroup:tg];
      }
      if (profile) { [ce endEncoding]; submitStage("4b1. GI"); ce = [cmd computeCommandEncoder]; bindRayResources(ce); }
    }

    if (!fullGi) {
      [ce setComputePipelineState:upsampleGi];
      [ce setBytes:&u length:sizeof(u) atIndex:0];
      [ce setBuffer:opaqueTiles offset:0 atIndex:1];
      [ce setTexture:gPosId[cur] atIndex:0];
      [ce setTexture:gNorm[cur] atIndex:1];
      [ce setTexture:giQuarter atIndex:2];
      [ce setTexture:diffRaw atIndex:3];
      [ce setTexture:specRaw atIndex:4];
      [ce setTexture:giSkyQ atIndex:5];
      [ce setTexture:skyRaw atIndex:6];
      [ce dispatchThreadgroupsWithIndirectBuffer:tileIndirect indirectBufferOffset:16 threadsPerThreadgroup:tg];
    }

    // PASS 4b-1r: ReSTIR GI temporal then spatial reuse (moving view only; replaces the raw 1-ray GI in diffRaw).
    if ((u.flags.w & 8192u) != 0u && fullGi) {
      const MTLSize full = MTLSizeMake(traceW, traceH, 1);
      [ce setComputePipelineState:restirTemporal];
      [ce setBytes:&u length:sizeof(u) atIndex:0];
      [ce setTexture:gPosId[cur] atIndex:0];
      [ce setTexture:gNorm[cur] atIndex:1];
      [ce setTexture:gMotion atIndex:2];
      [ce setTexture:gPosId[prev] atIndex:3];
      [ce setTexture:gNorm[prev] atIndex:4];
      [ce setTexture:rsCandPos atIndex:5];
      [ce setTexture:rsCandAux atIndex:6];
      [ce setTexture:rsCandL atIndex:7];
      [ce setTexture:rsPos[prev] atIndex:8];
      [ce setTexture:rsAux[prev] atIndex:9];
      [ce setTexture:rsL[prev] atIndex:10];
      [ce setTexture:rsPos[cur] atIndex:11];
      [ce setTexture:rsAux[cur] atIndex:12];
      [ce setTexture:rsL[cur] atIndex:13];
      [ce dispatchThreads:full threadsPerThreadgroup:tg];
      [ce setComputePipelineState:restirSpatial];
      [ce setBytes:&u length:sizeof(u) atIndex:0];
      [ce setAccelerationStructure:tlas atBufferIndex:1];
      [ce setBuffer:rtInstanceTable offset:0 atIndex:2];
      [ce setBuffer:meshTable offset:0 atIndex:3];
      [ce setBuffer:materialTable offset:0 atIndex:4];
      [ce setBuffer:rtGeomMeshes offset:0 atIndex:7];
      [ce setTexture:gPosId[cur] atIndex:0];
      [ce setTexture:gNorm[cur] atIndex:1];
      [ce setTexture:rsPos[cur] atIndex:2];
      [ce setTexture:rsAux[cur] atIndex:3];
      [ce setTexture:rsL[cur] atIndex:4];
      [ce setTexture:diffRaw atIndex:5];
      [ce setTexture:skyRaw atIndex:6];
      [ce dispatchThreads:full threadsPerThreadgroup:tg];
      if (profile) { [ce endEncoding]; submitStage("4b1r. ReSTIR"); ce = [cmd computeCommandEncoder]; bindRayResources(ce); }
    }

    // PASS 4b-2b: Indirect Tile-Compacted Mirror / Clearcoat / Polished-Metal RT Specular (with hitDist!)
    if (!options.clay) {
      [ce setComputePipelineState:traceSpec];
      [ce setBytes:&u length:sizeof(u) atIndex:0];
      [ce setAccelerationStructure:tlas atBufferIndex:1];
      [ce setBuffer:rtInstanceTable offset:0 atIndex:2];
      [ce setBuffer:meshTable offset:0 atIndex:3];
      [ce setBuffer:materialTable offset:0 atIndex:4];
      [ce setBuffer:sharcResolved offset:0 atIndex:5];
      [ce setBuffer:sharcAccum offset:0 atIndex:6];
      [ce setBuffer:specTiles offset:0 atIndex:7];
      [ce setBuffer:rtGeomMeshes offset:0 atIndex:8];
      [ce setTexture:gPosId[cur] atIndex:0];
      [ce setTexture:gNorm[cur] atIndex:1];
      [ce setTexture:gMat atIndex:2];
      [ce setTexture:envMips atIndex:3];
      [ce setTexture:specRaw atIndex:4];
      [ce dispatchThreadgroupsWithIndirectBuffer:tileIndirect indirectBufferOffset:48 threadsPerThreadgroup:tg];
    }
    if (profile) { [ce endEncoding]; submitStage("4b2. Up+Spec"); ce = [cmd computeCommandEncoder]; bindRayResources(ce); }

    // PASS 4c: Single-Intersector Zero-Spill Dual-Domain-SHaRC Volume & Thin Glass RT
    if (hasGlass && !options.clay) {
      [ce setComputePipelineState:traceGlass];
      [ce setBytes:&u length:sizeof(u) atIndex:0];
      [ce setAccelerationStructure:tlas atBufferIndex:1];
      [ce setBuffer:rtInstanceTable offset:0 atIndex:2];
      [ce setBuffer:meshTable offset:0 atIndex:3];
      [ce setBuffer:materialTable offset:0 atIndex:4];
      [ce setBuffer:sharcResolved offset:0 atIndex:5];
      [ce setBuffer:sharcAccum offset:0 atIndex:6];
      [ce setBuffer:glassTiles offset:0 atIndex:7];
      [ce setBuffer:rtGeomMeshes offset:0 atIndex:8];
      [ce setTexture:gPosId[cur] atIndex:0];
      [ce setTexture:gNorm[cur] atIndex:1];
      [ce setTexture:envMips atIndex:2];
      [ce setTexture:specRaw atIndex:3];
      if (rtptGlassConfig().pack) [ce setBuffer:tileIndirect offset:0 atIndex:9];
      const MTLSize glassTg = rtptGlassConfig().pack ? MTLSizeMake(8, rtptGlassConfig().group / 8, 1) : tg;
      [ce dispatchThreadgroupsWithIndirectBuffer:tileIndirect indirectBufferOffset:0 threadsPerThreadgroup:glassTg];
      if (profile) { [ce endEncoding]; submitStage("4c. Glass"); ce = [cmd computeCommandEncoder]; bindRayResources(ce); }
    }

    // PASS 5a: SVGF Temporal + Virtual-Depth Parallax Specular + SHaRC Disocclusion Bridge + Direct Shadow Variance
    [ce setComputePipelineState:svgfTemporal];
    [ce setBytes:&u length:sizeof(u) atIndex:0];
    [ce setBuffer:sharcResolved offset:0 atIndex:1];
    [ce setTexture:gPosId[cur] atIndex:0];
    [ce setTexture:gNorm[cur] atIndex:1];
    [ce setTexture:gMotion atIndex:2];
    [ce setTexture:gPosId[prev] atIndex:3];
    [ce setTexture:gNorm[prev] atIndex:4];
    [ce setTexture:diffRaw atIndex:5];
    [ce setTexture:specRaw atIndex:6];
    [ce setTexture:diffHist[prev] atIndex:7];
    [ce setTexture:specHist[prev] atIndex:8];
    [ce setTexture:moments[prev] atIndex:9];
    [ce setTexture:hLen[prev] atIndex:10];
    [ce setTexture:diffHist[cur] atIndex:11];
    [ce setTexture:specHist[cur] atIndex:12];
    [ce setTexture:moments[cur] atIndex:13];
    [ce setTexture:hLen[cur] atIndex:14];
    [ce setTexture:diTex[cur] atIndex:15];
    [ce setTexture:visPong atIndex:16];
    [ce setTexture:skyRaw atIndex:17];
    [ce setTexture:skyHist[prev] atIndex:18];
    [ce setTexture:skyHist[cur] atIndex:19];
    [ce setTexture:rawAcc atIndex:20];
    [ce dispatchThreads:traceGrid threadsPerThreadgroup:tg];
    if (profile) { [ce endEncoding]; submitStage("5a. Temporal"); ce = [cmd computeCommandEncoder]; }

    // PASS 5b: Unified Joint Edge-Stopping A-Trous: Indirect GI + Direct Shadow Vis + Hit-Distance Specular (steps 1,2,4,8)!
    // Skipped under MetalFX, which denoises the unfiltered frame itself.
    id<MTLTexture> diffuseForShading = diffRaw, specForShading = specRaw, visForShading = visPong;
    if (!mfxOn) {
    [ce setComputePipelineState:svgfAtrous];
    [ce setBytes:&u length:sizeof(u) atIndex:0];
    [ce setTexture:gPosId[cur] atIndex:0];
    [ce setTexture:gNorm[cur] atIndex:1];
    [ce setTexture:gMat atIndex:2];
    [ce setTexture:diffHist[cur] atIndex:3];
    [ce setTexture:specHist[cur] atIndex:4];
    [ce setTexture:moments[cur] atIndex:5];
    [ce setTexture:hLen[cur] atIndex:6];
    [ce setTexture:diffPing atIndex:7];
    [ce setTexture:specPing atIndex:8];
    [ce setTexture:visPong atIndex:9];
    [ce setTexture:visPing atIndex:10];
    [ce dispatchThreads:traceGrid threadsPerThreadgroup:tg];
    diffuseForShading = diffPing;
    specForShading = specPing;
    visForShading = visPing;

    // Moving frames run all four filter passes: with up to 2 GI rays per pixel this measured the least blotch for the
    // cost (Sponza slow pan 1.43 -> 0.89 for +2.8 ms at 1080p). BM_WR_ATROUS_MOVING sets the extra passes (0-3).
    static const int atrousMoving = [] {
      const char* e = std::getenv("BM_WR_ATROUS_MOVING");
      return e ? std::clamp(std::atoi(e), 0, 3) : 3;
    }();
    const int atrousExtra = (stillFrames <= 1u) ? atrousMoving : 3;
    const uint32_t steps[3] = {2u, 4u, 8u};
    id<MTLTexture> inT[3] = {diffPing, diffPong, diffPing};
    id<MTLTexture> outT[3] = {diffPong, diffPing, diffPong};
    id<MTLTexture> visInT[3] = {visPing, visPong, visPing};
    id<MTLTexture> visOutT[3] = {visPong, visPing, visPong};
    [ce setComputePipelineState:svgfAtrousDiff];
    [ce setTexture:gPosId[cur] atIndex:0];
    [ce setTexture:gNorm[cur] atIndex:1];
    [ce setTexture:moments[cur] atIndex:3];
    [ce setTexture:hLen[cur] atIndex:4];
    for (int p = 0; p < atrousExtra; p++) {
      WrUniformsGpu upass = u;
      upass.params.y = steps[p] | (static_cast<uint32_t>(p) << 16u);
      [ce setBytes:&upass length:sizeof(upass) atIndex:0];
      [ce setTexture:inT[p] atIndex:2];
      [ce setTexture:outT[p] atIndex:5];
      [ce setTexture:visInT[p] atIndex:6];
      [ce setTexture:visOutT[p] atIndex:7];
      [ce setTexture:specPing atIndex:8];
      [ce setTexture:specRaw atIndex:9];
      [ce dispatchThreads:traceGrid threadsPerThreadgroup:tg];
      diffuseForShading = outT[p];
      visForShading = visOutT[p];
      specForShading = specRaw;  // Written by the first extra pass.
    }
    if (profile) { [ce endEncoding]; submitStage("5b. Atrous"); ce = [cmd computeCommandEncoder]; }
    }

    // PASS 6a: Re-Modulate Trace Color (uses 4-pass Shadow A-Trous visPong & 2-pass Specular specRaw!)
    [ce setComputePipelineState:reModulate];
    [ce setBytes:&u length:sizeof(u) atIndex:0];
    [ce setBuffer:materialTable offset:0 atIndex:1];  // coat roughness and sheen per material
    [ce setTexture:gPosId[cur] atIndex:0];
    [ce setTexture:gNorm[cur] atIndex:1];
    [ce setTexture:gMat atIndex:2];
    [ce setTexture:diffuseForShading atIndex:3];
    [ce setTexture:specForShading atIndex:4];
    [ce setTexture:envMips atIndex:5];
    [ce setTexture:colorTrace atIndex:6];
    [ce setTexture:diTex[cur] atIndex:7];
    [ce setTexture:visForShading atIndex:8];
    [ce setTexture:diffHist[cur] atIndex:9];
    [ce setTexture:skyHist[cur] atIndex:10];
    [ce setTexture:rawAcc atIndex:11];
    [ce dispatchThreads:traceGrid threadsPerThreadgroup:tg];

    // PASS 6a+: Cinematic height fog at trace resolution, into its own texture so TAA resolves it.
    if (cineFogOn) {
      if (profile) { [ce endEncoding]; submitStage("6a. ReModulate"); ce = [cmd computeCommandEncoder]; }
      [ce setComputePipelineState:cineFog];
      [ce setBytes:&u length:sizeof(u) atIndex:0];
      [ce setBytes:&cine length:sizeof(cine) atIndex:1];
      [ce setTexture:gPosId[cur] atIndex:0];
      [ce setTexture:colorTrace atIndex:1];
      [ce setTexture:envMips atIndex:2];
      [ce setTexture:cineFogTex atIndex:3];
      [ce dispatchThreads:traceGrid threadsPerThreadgroup:tg];
      if (profile) { [ce endEncoding]; submitStage("6x. Cine fog"); ce = [cmd computeCommandEncoder]; }
    }

    if (mfxOn) {
      // MetalFX guides: decoded normal, diffuse and specular albedo, roughness.
      [ce setComputePipelineState:mfxGuides];
      [ce setBytes:&u length:sizeof(u) atIndex:0];
      [ce setTexture:gPosId[cur] atIndex:0];
      [ce setTexture:gNorm[cur] atIndex:1];
      [ce setTexture:gMat atIndex:2];
      [ce setTexture:mfxNormal atIndex:3];
      [ce setTexture:mfxDiffAlb atIndex:4];
      [ce setTexture:mfxSpecAlb atIndex:5];
      [ce setTexture:mfxRough atIndex:6];
      [ce dispatchThreads:traceGrid threadsPerThreadgroup:tg];
      [ce endEncoding];
      if (@available(macOS 26.0, *)) {
        id<MTLFXTemporalDenoisedScaler> sc = mfxScaler;
        sc.colorTexture = cineFogOn ? cineFogTex : colorTrace;
        sc.depthTexture = gDepth;
        sc.motionTexture = gMotion;
        sc.diffuseAlbedoTexture = mfxDiffAlb;
        sc.specularAlbedoTexture = mfxSpecAlb;
        sc.normalTexture = mfxNormal;
        sc.roughnessTexture = mfxRough;
        sc.outputTexture = mfxOut;
        // gMotion is the uv offset to the previous frame (prevUv = uv + motion), y down: pixels = uv * size.
        sc.motionVectorScaleX = static_cast<float>(traceW);
        sc.motionVectorScaleY = static_cast<float>(traceH);
        // Each pixel is sampled at its centre minus (jx, jy) (see wrReModulate's sky ray).
        const float sgn = std::getenv("BM_WR_MFX_JSIGN") ? -1.0f : 1.0f;
        sc.jitterOffsetX = sgn * jx;
        sc.jitterOffsetY = sgn * jy;
        sc.worldToViewMatrix = simdMat(view);
        sc.viewToClipMatrix = simdMat(proj);
        sc.shouldResetHistory = mfxReset || !hasHistory;
        mfxReset = false;
        [sc encodeToCommandBuffer:cmd];
      }
    } else {
    // PASS 6b: Direct-Hit Sub-Pixel Halton TAAU Resolve
    [ce setComputePipelineState:resolveTaau];
    [ce setBytes:&u length:sizeof(u) atIndex:0];
    [ce setTexture:(cineFogOn ? cineFogTex : colorTrace) atIndex:0];
    [ce setTexture:gMotion atIndex:1];
    [ce setTexture:taa[prev] atIndex:2];
    [ce setTexture:taa[cur] atIndex:3];
    [ce setTexture:gPosId[cur] atIndex:4];
    [ce setTexture:gNorm[cur] atIndex:5];
    [ce setTexture:gPosId[prev] atIndex:6];
    [ce setTexture:gNorm[prev] atIndex:7];
    [ce dispatchThreads:outGrid threadsPerThreadgroup:tg];
    [ce endEncoding];
    }
  }
  submitStage("6a. TAAU");

  // PASS 6b+: Cinematic sun shafts and bloom at display resolution, into post textures. TAA history (taa[cur]) is
  // never written, so the effects do not feed back into accumulation.
  id<MTLTexture> presentSrc = mfxOn ? mfxOut : taa[cur];
  if (cineShaftsOn || cineBloomOn) {
    int postIdx = 0;
    const MTLSize outGridC = MTLSizeMake(static_cast<NSUInteger>(width), static_cast<NSUInteger>(height), 1);
    auto grid = [](id<MTLTexture> t) { return MTLSizeMake(t.width, t.height, 1); };
    if (cineShaftsOn) {
      id<MTLComputeCommandEncoder> ce = [cmd computeCommandEncoder];
      [ce setComputePipelineState:cineShaftMask];
      [ce setBytes:&u length:sizeof(u) atIndex:0];
      [ce setTexture:gPosId[cur] atIndex:0];
      [ce setTexture:cineShaftMaskTex atIndex:1];
      [ce dispatchThreads:grid(cineShaftMaskTex) threadsPerThreadgroup:tg];
      [ce setComputePipelineState:cineShaftBlur];
      [ce setTexture:cineShaftMaskTex atIndex:0];
      [ce setTexture:cineShaftTex atIndex:1];
      [ce dispatchThreads:grid(cineShaftTex) threadsPerThreadgroup:tg];
      const uint32_t mode = 1u;
      [ce setComputePipelineState:cineComposite];
      [ce setBytes:&cine length:sizeof(cine) atIndex:1];
      [ce setBytes:&mode length:sizeof(mode) atIndex:2];
      [ce setTexture:presentSrc atIndex:0];
      [ce setTexture:cineShaftTex atIndex:1];
      [ce setTexture:cinePost[postIdx] atIndex:2];
      [ce dispatchThreads:outGridC threadsPerThreadgroup:tg];
      [ce endEncoding];
      presentSrc = cinePost[postIdx];
      postIdx ^= 1;
      submitStage("6y. Cine shafts");
    }
    if (cineBloomOn && cineBloomLevels > 0) {
      id<MTLComputeCommandEncoder> ce = [cmd computeCommandEncoder];
      [ce setComputePipelineState:cineBloomDown];
      for (int l = 0; l < cineBloomLevels; l++) {
        const uint32_t karis = (l == 0) ? 1u : 0u;
        [ce setBytes:&karis length:sizeof(karis) atIndex:0];
        [ce setTexture:(l == 0 ? presentSrc : cineBloomDownTex[l - 1]) atIndex:0];
        [ce setTexture:cineBloomDownTex[l] atIndex:1];
        [ce dispatchThreads:grid(cineBloomDownTex[l]) threadsPerThreadgroup:tg];
      }
      [ce setComputePipelineState:cineBloomUp];
      for (int l = cineBloomLevels - 2; l >= 0; l--) {
        id<MTLTexture> coarse = (l == cineBloomLevels - 2) ? cineBloomDownTex[l + 1] : cineBloomUpTex[l + 1];
        [ce setTexture:coarse atIndex:0];
        [ce setTexture:cineBloomDownTex[l] atIndex:1];
        [ce setTexture:cineBloomUpTex[l] atIndex:2];
        [ce dispatchThreads:grid(cineBloomUpTex[l]) threadsPerThreadgroup:tg];
      }
      const uint32_t mode = 2u;
      [ce setComputePipelineState:cineComposite];
      [ce setBytes:&u length:sizeof(u) atIndex:0];
      [ce setBytes:&cine length:sizeof(cine) atIndex:1];
      [ce setBytes:&mode length:sizeof(mode) atIndex:2];
      [ce setTexture:presentSrc atIndex:0];
      [ce setTexture:(cineBloomLevels > 1 ? cineBloomUpTex[0] : cineBloomDownTex[0]) atIndex:1];
      [ce setTexture:cinePost[postIdx] atIndex:2];
      [ce dispatchThreads:outGridC threadsPerThreadgroup:tg];
      [ce endEncoding];
      presentSrc = cinePost[postIdx];
      submitStage("6z. Cine bloom");
    }
  }

  // PASS 6c: ACES Filmic Tone Mapping & Present
  {
    MTLRenderPassDescriptor* rp = [MTLRenderPassDescriptor renderPassDescriptor];
    rp.colorAttachments[0].texture = target;
    rp.colorAttachments[0].loadAction = MTLLoadActionDontCare;
    rp.colorAttachments[0].storeAction = MTLStoreActionStore;
    id<MTLRenderCommandEncoder> re = [cmd renderCommandEncoderWithDescriptor:rp];
    [re setRenderPipelineState:present];
    [re setDepthStencilState:depthNone];
    [re setFragmentBytes:&u length:sizeof(u) atIndex:0];
    [re setFragmentBytes:&cine length:sizeof(cine) atIndex:1];
    [re setFragmentTexture:presentSrc atIndex:0];
    [re drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [re endEncoding];
  }

  // Completion/presentation callbacks own only this small record and shared log.
  const auto coreLog = rtptCoreLog;
  RtptCoreFrameRecord coreRecord;
  if (coreLog) {
    coreRecord.sequence = coreLog->nextSequence();
    coreRecord.mask = rtptOptimizationMask();
    coreRecord.frame = u.size.z; coreRecord.still = u.size.w;
    coreRecord.width = uint32_t(width); coreRecord.height = uint32_t(height);
    coreRecord.traceWidth = uint32_t(traceW); coreRecord.traceHeight = uint32_t(traceH);
    coreRecord.maxSamples = u.params.x;
    coreRecord.camera = rtptCoreHash(&u.viewProjUnjittered, sizeof(u.viewProjUnjittered));
    coreRecord.lighting = rtptCoreHash(&u.sun, sizeof(u.sun));
    coreRecord.lighting = rtptCoreHash(&u.sky, sizeof(u.sky), coreRecord.lighting);
    coreRecord.lighting = rtptCoreHash(&u.background, sizeof(u.background), coreRecord.lighting);
    coreRecord.lighting = rtptCoreHash(&u.studioLights, sizeof(u.studioLights), coreRecord.lighting);
    coreRecord.revision = hostInstances.size();
    coreRecord.split = profile; coreRecord.drawable = (drawable != nil);
    coreRecord.cpuMs = std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-started).count();
    coreRecord.waitMs = coreWaitMs;
    [cmd addCompletedHandler:^(id<MTLCommandBuffer> finished) {
      const double duration = (finished.GPUEndTime-finished.GPUStartTime)*1000.0;
      coreLog->complete(coreRecord, finished.status == MTLCommandBufferStatusCompleted, duration);
    }];
    if (drawable) [drawable addPresentedHandler:^(id<MTLDrawable> shown) {
      coreLog->present(coreRecord, shown.presentedTime);
    }];
  }
  if (drawable) [cmd presentDrawable:drawable];
  dispatch_semaphore_t sem = inFlight;
  std::atomic<double>* msOut = &gpuMs;
  [cmd addCompletedHandler:^(id<MTLCommandBuffer> done) {
    if (done.GPUEndTime > done.GPUStartTime) {
      msOut->store((done.GPUEndTime - done.GPUStartTime) * 1000.0, std::memory_order_relaxed);
    }
    dispatch_semaphore_signal(sem);
  }];
  [cmd commit];
  if (!drawable) {
    [cmd waitUntilCompleted];
    stats.gpuMs = (cmd.GPUEndTime > cmd.GPUStartTime) ? (cmd.GPUEndTime - cmd.GPUStartTime) * 1000.0 : gpuMs.load(std::memory_order_relaxed);
    drewOffscreen = true;
  } else {
    stats.gpuMs = gpuMs.load(std::memory_order_relaxed);
    drewOffscreen = false;
  }

  prevViewProj = vpUnjittered;
  prevJitter[0] = jx;
  prevJitter[1] = jy;
  hasHistory = true;
  frameIdx++;

  stats.cpuMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - started).count();
  stats.submitted = true;
  stats.pathSamples = stillFrames;
  stats.settling = (stillFrames < static_cast<uint32_t>(std::max(1, options.maxSamples)));
  return stats;
}

// ---- Public WorldRenderer API ----

WorldRenderer::WorldRenderer(std::unique_ptr<Impl> impl) : impl_(std::move(impl)) {}

WorldRenderer::~WorldRenderer() {
  if (impl_ && impl_->inFlight) {
    for (int i = 0; i < 3; i++) dispatch_semaphore_wait(impl_->inFlight, DISPATCH_TIME_FOREVER);
    for (int i = 0; i < 3; i++) dispatch_semaphore_signal(impl_->inFlight);
  }
}

std::unique_ptr<WorldRenderer> WorldRenderer::create(const WorldAsset& asset, std::string* error) {
  auto fail = [&](const std::string& msg) {
    if (error) *error = msg;
    return std::unique_ptr<WorldRenderer>();
  };
  Device* dev = sharedDevice();
  if (!dev) return fail("no Metal device or shaders failed to compile");
  @autoreleasepool {
    auto impl = std::make_unique<Impl>();
    impl->device = dev;
    impl->inFlight = dispatch_semaphore_create(3);
    std::string err;
    if (!impl->buildPipelines(err)) return fail(err);
    if (!impl->uploadScene(asset, err)) return fail(err);
    return std::unique_ptr<WorldRenderer>(new WorldRenderer(std::move(impl)));
  }
}

bool WorldRenderer::loadEnvironmentHdr(const std::filesystem::path& hdrPath) {
  int w = 0, h = 0;
  std::vector<uint16_t> rgba16;
  HdrSunInfo sun;
  if (!decodeRadianceHdr(hdrPath, w, h, rgba16, &sun)) return false;
  @autoreleasepool {
    id<MTLDevice> dev = impl_->device->device;
    MTLTextureDescriptor* d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA16Float
                                                                                 width:static_cast<NSUInteger>(w)
                                                                                height:static_cast<NSUInteger>(h)
                                                                             mipmapped:YES];
    d.usage = MTLTextureUsageShaderRead;
    d.storageMode = MTLStorageModePrivate;
    id<MTLTexture> tex = [dev newTextureWithDescriptor:d];
    if (!tex) return false;
    id<MTLBuffer> staging = [dev newBufferWithBytes:rgba16.data() length:rgba16.size() * sizeof(uint16_t) options:MTLResourceStorageModeShared];
    id<MTLCommandBuffer> cmd = [impl_->device->queue commandBuffer];
    id<MTLBlitCommandEncoder> blit = [cmd blitCommandEncoder];
    [blit copyFromBuffer:staging
               sourceOffset:0
          sourceBytesPerRow:static_cast<NSUInteger>(w) * 8u
        sourceBytesPerImage:static_cast<NSUInteger>(w) * static_cast<NSUInteger>(h) * 8u
                 sourceSize:MTLSizeMake(static_cast<NSUInteger>(w), static_cast<NSUInteger>(h), 1)
                  toTexture:tex
           destinationSlice:0
           destinationLevel:0
          destinationOrigin:MTLOriginMake(0, 0, 0)];
    [blit generateMipmapsForTexture:tex];  // source mips for the filtered importance sampled prefilter
    [blit endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    impl_->envTex = tex;
    impl_->hdrSun = sun;
    impl_->hasHdr = true;
    impl_->rebuildEnvMips(impl_->envSunDir);
    impl_->sharcInitPending = true;
    impl_->hasHistory = false;
    impl_->stillFrames = 0;
  }
  return true;
}

bool WorldRenderer::updateDynamicMesh(uint32_t meshIndex, const std::vector<WorldVertex>& vertices,
                                      const std::vector<uint32_t>& indices,
                                      const std::vector<float>* prevPositions, double* bvhBuildMs) {
  @autoreleasepool {
    return impl_->updateDynamicMesh(meshIndex, vertices, indices, prevPositions, bvhBuildMs);
  }
}

void WorldRenderer::resize(int width, int height) {
  constexpr int kMax = 16384;
  width = std::clamp(width, 1, kMax);
  height = std::clamp(height, 1, kMax);
  if (width == impl_->width && height == impl_->height) return;
  impl_->width = width;
  impl_->height = height;
  impl_->drewOffscreen = false;
  impl_->hasHistory = false;
  impl_->stillFrames = 0;
}

FrameStats WorldRenderer::draw(const Camera& camera, const WorldFrameOptions& options, void* drawable) {
  @autoreleasepool {
    return impl_->drawFrame(camera, options, (__bridge id<CAMetalDrawable>)drawable);
  }
}

Image WorldRenderer::readback() {
  Image out;
  Impl& impl = *impl_;
  if (!impl.drewOffscreen || !impl.finalTex || impl.width < 1 || impl.height < 1) return out;
  out.width = impl.width;
  out.height = impl.height;
  out.rgba.resize(static_cast<size_t>(impl.width) * static_cast<size_t>(impl.height) * 4u);
  [impl.finalTex getBytes:out.rgba.data()
              bytesPerRow:static_cast<NSUInteger>(impl.width) * 4u
               fromRegion:MTLRegionMake2D(0, 0, static_cast<NSUInteger>(impl.width), static_cast<NSUInteger>(impl.height))
              mipmapLevel:0];
#if defined(__aarch64__)
  uint8_t* p = out.rgba.data();
  const size_t n = out.rgba.size();
  size_t i = 0;
  for (; i + 64 <= n; i += 64) {
    uint8x16x4_t v = vld4q_u8(p + i);
    const uint8x16_t tmp = v.val[0];
    v.val[0] = v.val[2];
    v.val[2] = tmp;
    vst4q_u8(p + i, v);
  }
  for (; i < n; i += 4) std::swap(p[i], p[i + 2]);
#else
  for (size_t i = 0; i < out.rgba.size(); i += 4) std::swap(out.rgba[i], out.rgba[i + 2]);
#endif
  return out;
}

double WorldRenderer::lastGpuMs() const { return impl_->gpuMs.load(std::memory_order_relaxed); }
const bm::Box& WorldRenderer::bounds() const { return impl_->bounds; }
uint64_t WorldRenderer::triangleCount() const { return impl_->totalTriangles; }
uint32_t WorldRenderer::meshCount() const { return impl_->numMeshes; }
uint32_t WorldRenderer::textureCount() const { return impl_->numTextures; }
void WorldRenderer::resetHistory() {
  impl_->hasHistory = false;
  impl_->stillFrames = 0;
}

}  // namespace bmr
