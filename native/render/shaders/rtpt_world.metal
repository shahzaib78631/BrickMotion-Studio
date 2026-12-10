// New-Era Universal Metal 3.1 Bindless Real-Time Path Tracing Pipeline (rtpt_world.metal).
// Supports native glTF 2.0 & Wavefront OBJ scenes: bindless PBR textures (PNG/JPG/TGA/BC1-BC7 DDS),
// tangent-space normal maps, metallic-roughness + clearcoat, true alpha-cutout foliage hardware RT,
// 16-bounce Beer-Lambert volume glass, HDRI / Nishita sky + sun, SHaRC multi-bounce GI,
// 32-byte Apple Silicon TBDR G-buffer, 2D-Morton SVGF, direct-hit Halton TAAU, and ACES filmic tone mapping.

constant uint kWrSharcCap = 262144u;
constant uint kWrSharcMask = 262143u;
constant uint kWrSharcTombstone = 2u;  // Live keys are odd, and zero is a never-used slot.
constant float kWrSharcScale = 1024.0f;
constant float kWrPi = 3.14159265f;

// Must match WorldVertex in world_renderer.h (48 bytes).
struct WrVertex {
  packed_float3 p;
  packed_float3 n;
  packed_float2 uv;
  packed_float4 t;
};

// Must match WrMeshGpu in world_rtpt.mm.
struct WrMeshGpu {
  const device WrVertex* vertices;
  const device uint* indices;
  uint material;
  uint flags;  // bit 0: alphaMask, bit 1: doubleSided, bit 2: glass
};

// Must match WrInstanceGpu in world_rtpt.mm.
struct WrInstanceGpu {
  float4 model0, model1, model2, model3;
  float4 ncol0, ncol1, ncol2;  // inverse-transpose 3x3 columns for world normals
  uint meshIndex;
  uint material;
  uint flags;  // bit 0: alphaMask, bit 1: doubleSided, bit 2: glass, bit 3: hasPrevPos
  uint pad0;
};

// Metal 3.1 Bindless Material Struct (exact 16-byte aligned layout matching WrMaterialGpuHost in world_rtpt.mm).
// Flags in attenuation.w (as uint bits):
//   bit 0: alphaMask    bit 1: alphaBlend   bit 2: doubleSided   bit 3: bc5Normal
//   bit 4: hasAlbedo    bit 5: hasNormal    bit 6: hasMr         bit 7: hasEmissive
//   bit 8: hasAlpha     bit 9: mrIsObjSpec  bit 10: isGlass      bit 11: thinGlass
//   bit 12: hasCoatTex (KHR_materials_clearcoat clearcoatTexture, R = coat factor)
struct WrMaterialGpu {
  texture2d<float> albedoTex;
  texture2d<float> normalTex;
  texture2d<float> mrTex;
  texture2d<float> emissiveTex;
  texture2d<float> alphaTex;
  texture2d<float> coatTex;  // clearcoat factor mask (R); white when absent
  float4 baseColor;    // linear rgb + alpha
  float4 emissive;     // linear HDR rgb, w: mean roughness (MR texture folded in) for texture-free shading
  float4 pbr;          // x: metallic, y: roughness, z: clearcoat, w: clearcoatRoughness
  float4 glass;        // x: transmission, y: ior, z: normalScale, w: alphaCutoff
  float4 attenuation;  // rgb: Beer-Lambert sigma_a per world unit, w: as_type<float>(flags)
  float4 meanAlbedo;   // rgb: precomputed linear mean albedo (zero-stall GI), w: mean metalness (MR texture folded in)
  float4 uvScale;      // xy: normalUvScale, zw: albedoUvScale (KHR_texture_transform)
  float4 sheen;        // rgb: KHR_materials_sheen sheenColor (0 = no sheen), w: sheenRoughness
};

// Must match WrUniformsGpu in world_rtpt.mm field for field.
struct WrUniforms {
  float4x4 viewProjJittered;
  float4x4 viewProjUnjittered;
  float4x4 prevViewProj;
  float4 eye;         // xyz: camera eye (+Y up), w: tan(fovY / 2)
  float4 right;       // xyz: camera right, w: aspect
  float4 up;          // xyz: camera up, w: orthoHalfHeight
  float4 forward;     // xyz: camera forward, w: near
  float4 sun;         // xyz: unit dir toward sun (+Y up), w: sunIntensity
  float4 sky;         // x: skyIntensity, y: sunCosRadius, z: exposure, w: sunSinSq
  float4 studioLights[4];  // xyz: dir, w: strength (when studioRig enabled)
  float4 background;  // rgb: studio background linear, w: floorY
  float4 sceneMin;    // xyz: world AABB min, w: sharcBaseCell
  float4 sceneMax;    // xyz: world AABB max, w: sharcDecay
  float4 jitter;      // xy: current Halton jitter, zw: prev jitter
  uint4 size;         // x: traceW, y: traceH, z: frameIdx, w: stillFrames
  uint4 flags;        // x: hasScene, y: hasHistory, z: hasAlphaMask, w: modeBits (b0:clay, b1:studioRig, b2:floor, b3:hasHdr)
  uint4 params;       // x: maxSamples, y: atrousStep | (passIdx << 16), z: instanceCount, w: unused
  uint4 outSize;      // x: displayW, y: displayH, z: taauActive, w: unused
  float4 grade;       // x: contrast, y: saturation, z: curve (0 neutral, 1 ACES, 2 standard), w: unused
  float4 sunColor;    // rgb: sun colour (unit luminance), w: 1 when the sun was extracted from the HDR
};

// The HDR's own sun colour when it has one, else the renderer's fixed warm daylight tint.
inline float3 wrSunTint(constant WrUniforms& u, float3 legacy) { return (u.sunColor.w > 0.5f) ? u.sunColor.rgb : legacy; }

struct WrSharcAccum {
  atomic_uint key;
  atomic_uint radR;
  atomic_uint radG;
  atomic_uint radB;
  atomic_uint count;
  uint pad0, pad1, pad2;
};

struct WrSharcResolved {
  float4 radSamples;
  uint4 keyAge;
};

// ---- Helpers ----

inline uint wrPackMeta(uint matId, uint kind, float metalness, float clearcoat) {
  uint mQ = uint(clamp(round(metalness * 15.0f), 0.0f, 15.0f));
  uint cQ = uint(clamp(round(clearcoat * 15.0f), 0.0f, 15.0f));
  return 0x20000000u | ((matId & 0x3FFFFu) << 11u) | (cQ << 7u) | (mQ << 3u) | (kind & 7u);
}
inline uint wrUnpackKind(float packed) { return as_type<uint>(packed) & 7u; }
inline float wrUnpackMetal(float packed) { return float((as_type<uint>(packed) >> 3u) & 0xFu) / 15.0f; }
inline float wrUnpackCoat(float packed) { return float((as_type<uint>(packed) >> 7u) & 0xFu) / 15.0f; }
inline uint wrUnpackMat(float packed) { return (as_type<uint>(packed) >> 11u) & 0x3FFFFu; }

inline float2 wrOctEncode(float3 n) {
  float invL1 = 1.0f / max(abs(n.x) + abs(n.y) + abs(n.z), 1e-8f);
  float2 p = n.xy * invL1;
  if (n.z < 0.0f) {
    float2 s = select(float2(-1.0f), float2(1.0f), p >= 0.0f);
    p = (1.0f - abs(p.yx)) * s;
  }
  return p;
}
inline float3 wrOctDecode(float2 e) {
  float3 n = float3(e.x, e.y, 1.0f - abs(e.x) - abs(e.y));
  if (n.z < 0.0f) {
    float2 s = select(float2(-1.0f), float2(1.0f), n.xy >= 0.0f);
    n.xy = (1.0f - abs(n.yx)) * s;
  }
  return normalize(n);
}

inline float wrLum(float3 c) { return dot(c, float3(0.2126f, 0.7152f, 0.0722f)); }

inline float2 wrR2(uint sampleIdx, uint2 pixel) {
  // Uncorrelated 2D Cranley-Patterson hash shift + low-discrepancy R2 Weyl sequence (zero moire / zero IGN striping!).
  uint h = ptHash(pixel.x * 1664525u ^ ptHash(pixel.y * 1013904223u));
  float2 shift = float2(float(h & 0xFFFFu), float(h >> 16u)) * (1.0f / 65536.0f);
  float n = float(sampleIdx + 1u);
  return fract(shift + float2(fract(n * 0.7548776662466927f), fract(n * 0.5698402909980532f)));
}

inline float wrRayOffset(float3 p, float travel = 0.0f) {
  // Cover float rounding in the world position and in origin + direction * distance.
  // The ray starts on the offset side of the surface, so use tMin = 0 to keep nearby blockers.
  float3 a = abs(p);
  float magnitude = max(travel, max(a.x, max(a.y, a.z)));
  return max(1e-7f, magnitude * 9.53674316e-7f);  // eight float epsilons
}

inline float3 wrSpawnRay(float3 p, float3 ng, float3 dir, float travel = 0.0f) {
  float eps = wrRayOffset(p, travel);
  return p + ng * (dot(ng, dir) >= 0.0f ? eps : -eps);
}

// ============================================================================
// GPU-Prefiltered 6-Mip IBL Pyramid (GGX Specular Mips 0..4 + Diffuse Irradiance Mip 5)
// Eliminates 95%+ of Monte Carlo sky/specular variance on Frame 1!
// ============================================================================

inline float3 wrEvalProceduralSky(float3 dir, float3 sunDir) {
  float y = clamp(dir.y, -1.0f, 1.0f);
  float3 horizon = float3(0.76f, 0.86f, 0.98f);
  float3 zenith = float3(0.18f, 0.44f, 0.88f);
  float3 ground = float3(0.24f, 0.23f, 0.22f);
  float t = pow(saturate(y), 0.50f);
  float3 skyCol = (y >= 0.0f) ? mix(horizon, zenith, t) : mix(horizon * 0.62f, ground, saturate(-y * 2.6f));
  float sunCos = max(dot(dir, sunDir), 0.0f);
  skyCol += float3(1.0f, 0.93f, 0.78f) * (pow(sunCos, 10.0f) * 0.28f + pow(sunCos, 160.0f) * 0.75f);
  return skyCol * 1.15f;
}

inline float2 wrDirToEquirect(float3 dir) {
  // atan2(0, 0) is undefined under fast math: an exactly vertical direction (every flat floor or table top's
  // normal) read NaN and sampled a dark texel (up-facing quad: 0.70 vs 1.147 diffuse IBL on lightroom_14b).
  float phi = (abs(dir.x) + abs(dir.z) > 1e-8f) ? atan2(dir.z, dir.x) : 0.0f;
  float theta = acos(clamp(dir.y, -1.0f, 1.0f));
  return float2(phi * (0.5f / kWrPi) + 0.5f, theta / kWrPi);
}

inline float3 wrEquirectToDir(float2 uv) {
  float phi = (uv.x - 0.5f) * (2.0f * kWrPi);
  float theta = uv.y * kWrPi;
  float st = sin(theta);
  return float3(st * cos(phi), cos(theta), st * sin(phi));
}

struct WrEnvPrefilterParams {
  float4 sunDirHasHdr;  // xyz: sunDir, w: hasHdr (1 or 0)
  uint4 mipInfo;        // x: outW, y: outH, z: mipLevel (0..5), w: BM_WR_ENV_FIS bits (1 filtered importance sampling, 2 no below-horizon fill)
};

kernel void wrPrefilterEnv(
    constant WrEnvPrefilterParams& p [[buffer(0)]],
    texture2d<float, access::sample> srcEnv [[texture(0)]],
    texture2d<float, access::write> dstMip [[texture(1)]],
    uint2 gid [[thread_position_in_grid]]) {
  if (gid.x >= p.mipInfo.x || gid.y >= p.mipInfo.y) return;
  constexpr sampler envSamp(coord::normalized, filter::linear, s_address::repeat, t_address::clamp_to_edge);
  float2 uv = (float2(gid) + 0.5f) / float2(p.mipInfo.xy);
  float3 N = normalize(wrEquirectToDir(uv));
  bool hasHdr = p.sunDirHasHdr.w > 0.5f;
  float3 sunDir = normalize(p.sunDirHasHdr.xyz);
  uint mip = p.mipInfo.z;

  if (mip == 0u) {
    float3 c = hasHdr ? min(srcEnv.sample(envSamp, uv, level(0.0f)).rgb, float3(16.0f))
                      : wrEvalProceduralSky(N, sunDir);
    if (hasHdr && (p.mipInfo.w & 1u) != 0u) c = min(srcEnv.sample(envSamp, uv, level(0.0f)).rgb, float3(60000.0f));
    dstMip.write(float4(max(c, float3(0.0f)), 1.0f), gid);
    return;
  }

  float3 T, B;
  ptBasis(N, T, B);
  if (hasHdr && (p.mipInfo.w & 1u) != 0u) {
    // Filtered importance sampling (Krivanek & Colbert 2008): each sample reads the source mip whose texel covers
    // the sample's share of solid angle, so 256 samples of a bright window integrate smoothly instead of aliasing.
    constexpr sampler fisSamp(coord::normalized, filter::linear, mip_filter::linear, s_address::repeat, t_address::clamp_to_edge);
    const float srcW = float(srcEnv.get_width()), srcH = float(srcEnv.get_height());
    const float maxLod = float(srcEnv.get_num_mip_levels() - 1u);
    const float texelK = (2.0f * kWrPi / srcW) * (kWrPi / srcH);
    const bool diffuseMip = mip >= 5u;
    // The diffuse mip is 16x8 texels, so it can afford many samples and a sharp source; coarse equirect mips
    // average rows by texel, not solid angle, and over-weight the poles.
    const uint kN = diffuseMip ? 4096u : 256u;
    const float lodBias = diffuseMip ? 0.0f : 0.5f;
    float3 acc = float3(0.0f);
    float wSum = 0.0f;
    const float fisRough[4] = {0.14f, 0.30f, 0.54f, 1.0f};
    const float rough = diffuseMip ? 1.0f : fisRough[min(mip - 1u, 3u)];
    const float a2 = rough * rough * rough * rough;
    for (uint i = 0u; i < kN; i++) {
      float u1 = (float(i) + 0.5f) / float(kN);
      float u2 = float(reverse_bits(i)) * 2.3283064365386963e-10f;  // Hammersley
      float phi = 2.0f * kWrPi * u2;
      float3 L;
      float pdf;
      if (diffuseMip) {
        float r = sqrt(u1);
        float ct = sqrt(max(1.0f - u1, 0.0f));
        L = normalize(T * (r * cos(phi)) + B * (r * sin(phi)) + N * ct);
        pdf = ct / kWrPi;
      } else {
        float ct = sqrt(saturate((1.0f - u1) / (1.0f + (a2 - 1.0f) * u1)));
        float st = sqrt(saturate(1.0f - ct * ct));
        float3 H = normalize(T * (st * cos(phi)) + B * (st * sin(phi)) + N * ct);
        L = reflect(-N, H);
        float d = ct * ct * (a2 - 1.0f) + 1.0f;
        pdf = a2 / (kWrPi * d * d) * 0.25f;  // D(h) nh / (4 vh) with V = N
      }
      float nl = dot(N, L);
      if (nl <= 0.0f) continue;
      float sinT = sqrt(saturate(1.0f - L.y * L.y));
      float omegaS = 1.0f / (float(kN) * max(pdf, 1e-6f));
      float omegaP = texelK * max(sinT, 1e-3f);
      float lodS = clamp(0.5f * log2(omegaS / omegaP) + lodBias, 0.0f, min(maxLod, 6.0f));
      float3 s = min(srcEnv.sample(fisSamp, wrDirToEquirect(L), level(lodS)).rgb, float3(60000.0f));
      if (diffuseMip && (p.mipInfo.w & 2u) == 0u && L.y < 0.05f) {
        float gBlend = saturate((0.05f - L.y) * 2.2f);
        s = mix(s, max(s, float3(0.56f, 0.54f, 0.51f)), gBlend * 0.72f);
      }
      float w = diffuseMip ? 1.0f : nl;
      acc += max(s, float3(0.0f)) * w;
      wSum += w;
    }
    dstMip.write(float4(acc / max(wSum, 1e-4f), 1.0f), gid);
    return;
  }
  float3 acc = float3(0.0f);
  float wSum = 0.0f;

  if (mip >= 5u) {
    // Mip 5: Exact cosine-hemisphere convolved diffuse sky irradiance E_IBL(N)!
    // Replaces dark below-horizon meadow bounce with clean warm stone street bounce so vertical facades shine!
    const uint kSamples = 128u;
    for (uint i = 0u; i < kSamples; i++) {
      float u1 = (float(i) + 0.5f) / float(kSamples);
      float u2 = fract(float(i) * 0.61803398875f);
      float r = sqrt(u1);
      float phi = 2.0f * kWrPi * u2;
      float3 L = normalize(T * (r * cos(phi)) + B * (r * sin(phi)) + N * sqrt(max(1.0f - u1, 0.0f)));
      float3 s = hasHdr ? min(srcEnv.sample(envSamp, wrDirToEquirect(L), level(0.0f)).rgb, float3(8.0f))
                        : wrEvalProceduralSky(L, sunDir);
      if (hasHdr && L.y < 0.05f) {
        float gBlend = saturate((0.05f - L.y) * 2.2f);
        s = mix(s, max(s, float3(0.56f, 0.54f, 0.51f)), gBlend * 0.72f);
      }
      acc += s;
      wSum += 1.0f;
    }
    dstMip.write(float4(acc / max(wSum, 1.0f), 1.0f), gid);
    return;
  }

  // Mips 1..4: GGX importance-sampled prefiltered specular environment!
  const float roughTable[4] = {0.14f, 0.30f, 0.54f, 0.80f};
  float rough = roughTable[min(mip - 1u, 3u)];
  float a = rough * rough;
  float a2 = a * a;
  const uint kSamples = 64u;
  for (uint i = 0u; i < kSamples; i++) {
    float u1 = (float(i) + 0.5f) / float(kSamples);
    float u2 = fract(float(i) * 0.61803398875f);
    float phi = 2.0f * kWrPi * u2;
    float cosTheta = sqrt(saturate((1.0f - u1) / (1.0f + (a2 - 1.0f) * u1)));
    float sinTheta = sqrt(saturate(1.0f - cosTheta * cosTheta));
    float3 H = normalize(T * (sinTheta * cos(phi)) + B * (sinTheta * sin(phi)) + N * cosTheta);
    float3 L = reflect(-N, H);
    float nl = max(dot(N, L), 0.0f);
    if (nl > 0.0f) {
      float3 s = hasHdr ? min(srcEnv.sample(envSamp, wrDirToEquirect(L), level(0.0f)).rgb, float3(10.0f))
                        : wrEvalProceduralSky(L, sunDir);
      acc += s * nl;
      wSum += nl;
    }
  }
  dstMip.write(float4(acc / max(wSum, 1e-4f), 1.0f), gid);
}

inline float3 wrSampleEnvMip(float3 dir, float lod, texture2d<float, access::sample> envMips) {
  constexpr sampler mipSamp(coord::normalized, filter::linear, mip_filter::linear, s_address::repeat, t_address::clamp_to_edge);
  return max(envMips.sample(mipSamp, wrDirToEquirect(dir), level(lod)).rgb, float3(0.0f));
}

// Zero-variance prefiltered diffuse sky irradiance E_IBL(N) for Control-Variate GI!
inline float3 wrSampleDiffuseIbl(float3 n, constant WrUniforms& u, texture2d<float, access::sample> envMips) {
  bool clay = (u.flags.w & 1u) != 0u;
  bool studioRig = (u.flags.w & 2u) != 0u;
  if (studioRig) return float3(u.sky.x);
  if (clay) {
    float y = clamp(n.y, -1.0f, 1.0f);
    return mix(float3(0.40f, 0.41f, 0.43f), float3(0.76f, 0.77f, 0.79f), saturate(y * 0.55f + 0.45f));
  }
  return wrSampleEnvMip(n, 5.0f, envMips) * u.sky.x;
}

inline bool wrTracedHdrDiffuse(constant WrUniforms& u) {
  // Physical diffuse HDR mode, excluding clay and the studio rig even when an HDR is loaded.
  return (u.flags.w & (2048u | 3u)) == 2048u;
}

// Closed-Form Energy-Conserving Spherical-Disk Studio Softbox Specular (zero softbox fireflies on Frame 1!).
inline float wrDiskSpecAnalytical(float3 reflDir, float lobeRough, constant WrUniforms& u) {
  float a = max(lobeRough * lobeRough, 0.002f);
  float a2 = a * a;
  float edge = u.sky.y;
  float spread = max(a * 1.45f + 0.014f, 0.014f);
  float denom = max(kWrPi * (u.sky.w + a2), 1e-5f);
  float seen = 0.0f;
  for (int i = 0; i < 4; i++) {
    float cosA = dot(reflDir, u.studioLights[i].xyz);
    float overlap = smoothstep(edge - spread, edge + spread, cosA);
    seen += (u.studioLights[i].w / denom) * overlap;
  }
  return seen;
}

// Zero-variance prefiltered GGX specular environment for smooth/satin reflections!
inline float3 wrSampleSpecIbl(float3 r, float roughness, constant WrUniforms& u, texture2d<float, access::sample> envMips) {
  bool studioRig = (u.flags.w & 2u) != 0u;
  if (studioRig) return float3(u.sky.x + wrDiskSpecAnalytical(r, max(roughness, 0.03f), u));
  float lod = clamp(roughness * 4.2f, 0.0f, 4.0f);
  if ((u.flags.w & 1024u) != 0u) {
    // BM_WR_ENV_FIS: mips 1..4 are GGX at roughness 0.14 / 0.30 / 0.54 / 1.0 (mip 0 = mirror); invert that table.
    float rr = saturate(roughness);
    lod = (rr < 0.14f) ? rr / 0.14f
        : (rr < 0.30f) ? 1.0f + (rr - 0.14f) / 0.16f
        : (rr < 0.54f) ? 2.0f + (rr - 0.30f) / 0.24f
                       : 3.0f + (rr - 0.54f) / 0.46f;
  }
  return wrSampleEnvMip(r, lod, envMips) * u.sky.x;
}

inline float3 wrLayeredSpecIbl(float3 r, float roughness, float coatRough, float coat, float3 fb,
                               constant WrUniforms& u, texture2d<float, access::sample> envMips) {
  float3 baseL = (1.0f - coat) * fb * wrSampleSpecIbl(r, roughness, u, envMips);
  return (coat > 1e-4f) ? (baseL + coat * wrSampleSpecIbl(r, coatRough, u, envMips)) : baseL;
}

// Physical daylight Nishita-inspired sky + prefiltered HDRI skybox (with mip level support!).
inline float3 wrSampleSky(float3 dir, constant WrUniforms& u, texture2d<float, access::sample> envMips, bool includeSunDisk, float lod = 0.0f,
                          bool cameraSeen = false) {
  bool clay = (u.flags.w & 1u) != 0u;
  bool studioRig = (u.flags.w & 2u) != 0u;
  if (clay && !studioRig) {
    float y = clamp(dir.y, -1.0f, 1.0f);
    float3 dome = mix(float3(0.54f, 0.55f, 0.57f), float3(0.94f, 0.95f, 0.97f), saturate(y * 0.65f + 0.35f));
    if (includeSunDisk && dot(dir, u.sun.xyz) >= u.sky.y) {
      float solidAngle = max(2.0f * kWrPi * (1.0f - u.sky.y), 1e-5f);
      dome += float3(1.0f, 0.99f, 0.97f) * min(4.2f / solidAngle, 12.0f);
    }
    return dome;
  }
  if (studioRig) {
    float3 col = float3(u.sky.x);
    if (includeSunDisk) {
      float invArea = 1.0f / max(kWrPi * u.sky.w, 1e-5f);
      for (int i = 0; i < 4; i++) {
        if (dot(dir, u.studioLights[i].xyz) >= u.sky.y) col += float3(u.studioLights[i].w * invArea);
      }
    }
    return col;
  }
  float3 skyCol = wrSampleEnvMip(dir, lod, envMips) * u.sky.x;
  if (includeSunDisk && lod < 0.5f && dot(dir, u.sun.xyz) >= u.sky.y) {
    float solidAngle = max(2.0f * kWrPi * (1.0f - u.sky.y), 1e-5f);
    // Seen directly by the camera, an extracted HDR sun shows at its true radiance (E / solid angle), as it did in the
    // map before extraction. Glass and bounce paths keep the 22 cap (no fireflies, no double count with the analytic sun).
    float discCap = (cameraSeen && u.sunColor.w > 0.5f) ? 60000.0f : 22.0f;
    skyCol += wrSunTint(u, float3(1.0f, 0.95f, 0.86f)) * min(u.sun.w / solidAngle, discCap);
  }
  return skyCol;
}

// Zero-Black-Crush Khronos PBR-Neutral Tone Mapping: lush shadow detail + vivid colors + clean sunlit highlights!
inline float3 wrPbrNeutral(float3 color) {
  const float startCompression = 0.80f;
  const float desaturation = 0.15f;
  float x = min(color.r, min(color.g, color.b));
  float offset = (x < 0.02f) ? (x * 0.25f) : 0.005f;
  color = max(color - offset, float3(0.0f));
  float peak = max(color.r, max(color.g, color.b));
  if (peak < startCompression) return saturate(color);
  const float d = 1.0f - startCompression;
  float newPeak = 1.0f - d * d / (peak + d - startCompression);
  color *= newPeak / max(peak, 1e-5f);
  float g = 1.0f - 1.0f / (desaturation * (peak - newPeak) + 1.0f);
  return saturate(mix(color, float3(newPeak), g));
}

// Jimenez SIGGRAPH 2016 Analytical Multi-Bounce Ambient Occlusion: recovers physical multi-bounce skylight in alleys & courtyards with ZERO noise!
inline float3 wrMultiBounceAo(float vis, float3 albedo) {
  float3 a = clamp(albedo, float3(0.10f), float3(0.92f));
  return vis / max(float3(1.0f) - (1.0f - vis) * a * 0.84f, float3(0.16f));
}

// Analytical Cook-Torrance GGX Microfacet Specular (100% noise-free sunlit glints!).
inline float wrGgxSpecTerm(float3 n, float3 v, float3 l, float roughness) {
  float nl = max(dot(n, l), 0.0f);
  float nv = max(dot(n, v), 1e-4f);
  if (nl <= 1e-5f) return 0.0f;
  float3 h = normalize(v + l);
  float nh = max(dot(n, h), 0.0f);
  float a = max(roughness * roughness, 0.008f);
  float a2 = a * a;
  float denom = nh * nh * (a2 - 1.0f) + 1.0f;
  float D = a2 / max(kWrPi * denom * denom, 1e-6f);
  float G = ptSmithG1(nv, a2) * ptSmithG1(nl, a2);
  return min((D * G) / max(4.0f * nv, 1e-4f), 28.0f);
}

// All three users share the same weight so a textured material fades between traced and filtered reflections.
inline float wrSpecTraceWeight(float effRough, float metalness, float clearcoat, bool tracedHdr, bool exportAll = false) {
  if (clearcoat > 0.35f) return 1.0f;
  // Export (converge mode) traces dielectric lobes up to roughness 0.5: the pre-filtered sky with specular
  // occlusion read 0.66-0.87 of Cycles on rough floors and walls, which see the room, not the sky.
  float wDiel = exportAll ? 1.0f - smoothstep(0.45f, 0.55f, effRough) : 1.0f - smoothstep(0.08f, 0.14f, effRough);
  // Reflections carry nearly all the light on metals. Trace intermediate roughness under HDR so
  // those pixels can see occluding geometry and lit surfaces in the direction of their GGX lobe.
  float roughMetal = tracedHdr ? smoothstep(0.50f, 0.60f, effRough) : smoothstep(0.26f, 0.34f, effRough);
  float wMetal = (1.0f - roughMetal) * smoothstep(0.55f, 0.70f, metalness);
  return max(wDiel, wMetal);
}

inline float wrCoatRoughness(device const WrMaterialGpu& m) { return clamp(m.pbr.w, 0.03f, 0.98f); }

// Clear coat over base, both pre-filtered: coat * L(coatRough) + (1 - coat) * Fb * L(rough).
inline float3 wrLayeredSpecIbl(float3 r, float roughness, float coatRough, float coat, float3 fb,
                               constant WrUniforms& u, texture2d<float, access::sample> envMips);

// Lagarde & de Rousiers 2014 specular occlusion from ambient visibility: ~ao for rough lobes, less for sharp ones.
inline float wrSpecOcclusion(float nv, float ao, float roughness) {
  return saturate(pow(nv + ao, exp2(-16.0f * roughness - 1.0f)) - 1.0f + ao);
}

// wrDfgLookup and its tables live in common.metal (shared with brick.metal).

// KHR_materials_sheen: directional albedo E(nv, r) of the Charlie sheen lobe (Neubelt visibility), integrated offline.
// Rows r = {0.05, 0.125, 0.25, ..., 1}; columns nv = {0.02, 0.125, 0.25, ..., 1}. Entries clamped to <= 1 (the raw
// integral exceeds 1 at grazing low roughness) so the layering below never takes more than the base gives.
constant float kWrSheenE[81] = {
  1.0000f,0.2294f,0.0037f,0.0f,0.0f,0.0f,0.0f,0.0f,0.0f,
  1.0000f,0.7300f,0.1925f,0.0431f,0.0073f,0.0008f,0.0f,0.0f,0.0f,
  1.0000f,0.7482f,0.3945f,0.2041f,0.0989f,0.0428f,0.0153f,0.0037f,0.0002f,
  1.0000f,0.6634f,0.4334f,0.2844f,0.1819f,0.1103f,0.0609f,0.0280f,0.0077f,
  0.8375f,0.5958f,0.4314f,0.3165f,0.2296f,0.1616f,0.1077f,0.0650f,0.0313f,
  0.7312f,0.5481f,0.4209f,0.3289f,0.2561f,0.1960f,0.1450f,0.1010f,0.0628f,
  0.6642f,0.5146f,0.4102f,0.3336f,0.2716f,0.2189f,0.1727f,0.1313f,0.0935f,
  0.6195f,0.4907f,0.4012f,0.3351f,0.2811f,0.2346f,0.1932f,0.1553f,0.1198f,
  0.5882f,0.4734f,0.3939f,0.3352f,0.2873f,0.2458f,0.2085f,0.1740f,0.1414f};

inline float wrSheenAxis(float x, float first) {  // table coordinate: index 0 at `first`, then 0.125 steps
  x = clamp(x, first, 1.0f);
  return (x < 0.125f) ? (x - first) / (0.125f - first) : 1.0f + (x - 0.125f) / 0.125f;
}

inline float wrSheenAlbedo(float nv, float r) {
  float fr = wrSheenAxis(r, 0.05f), fv = wrSheenAxis(nv, 0.02f);
  int r0 = min(int(fr), 7), v0 = min(int(fv), 7);
  float tr = fr - float(r0), tv = fv - float(v0);
  float a = mix(kWrSheenE[r0 * 9 + v0], kWrSheenE[r0 * 9 + v0 + 1], tv);
  float b = mix(kWrSheenE[(r0 + 1) * 9 + v0], kWrSheenE[(r0 + 1) * 9 + v0 + 1], tv);
  return saturate(mix(a, b, tr));
}

// Charlie D * Neubelt V * n.l for one light direction (radiance per unit light intensity, before sheenColor).
inline float wrSheenTerm(float3 n, float3 v, float3 l, float r) {
  float nl = dot(n, l), nv = dot(n, v);
  if (nl <= 0.0f || nv <= 0.0f) return 0.0f;
  float3 h = normalize(v + l);
  float nh = saturate(dot(n, h));
  float a = max(r * r, 1e-3f);
  float sin2 = max(1.0f - nh * nh, 1e-7f);
  float d = (2.0f + 1.0f / a) * pow(sin2, 0.5f / a) / (2.0f * kWrPi);
  float vis = 1.0f / (4.0f * (nl + nv - nl * nv));
  return d * vis * nl;
}

inline float wrMax3(float3 c) { return max(c.x, max(c.y, c.z)); }

inline void wrBrdfParams(float3 base, float roughness, float metalness, float clearcoat, float nv,
                         thread float& outCoat, thread float3& outFb,
                         thread float3& outDiffAlbedo, thread float3& outSpecAlbedo) {
  outCoat = clearcoat * ptSchlick(0.04f, nv);
  outFb = ptSchlick3(mix(float3(0.04f), base, metalness), nv);
  float3 spec = min(float3(outCoat) + (1.0f - outCoat) * outFb, float3(1.0f));
  outSpecAlbedo = spec;
  outDiffAlbedo = base * (1.0f - metalness) * (1.0f - spec);
}

inline float3 wrSampleGgxVndf(float3 n, float3 v, float roughness, float u1, float u2, thread float& weight) {
  float a = max(roughness * roughness, 2e-3f);
  float a2 = a * a;
  float3 t, b;
  ptBasis(n, t, b);
  float3 V = float3(dot(v, t), dot(v, b), max(dot(v, n), 1e-4f));
  float3 Vh = normalize(float3(a * V.x, a * V.y, V.z));
  float phi = 2.0f * kWrPi * u1;
  float z = (1.0f - u2) * (1.0f + Vh.z) - Vh.z;
  float sinTheta = sqrt(saturate(1.0f - z * z));
  float3 Nh = float3(sinTheta * cos(phi), sinTheta * sin(phi), z) + Vh;
  float3 H = normalize(float3(a * Nh.x, a * Nh.y, max(Nh.z, 0.0f)));
  float3 h = normalize(t * H.x + b * H.y + n * H.z);
  float3 l = reflect(-v, h);
  float nl = dot(n, l);
  weight = nl > 0.0f ? ptSmithG1(nl, a2) : 0.0f;
  return l;
}

inline float wrSampleAlpha(device const WrMaterialGpu& m, float2 uv, float lod) {
  constexpr sampler s(coord::normalized, filter::linear, mip_filter::linear, address::repeat);
  uint flags = as_type<uint>(m.attenuation.w);
  if ((flags & 256u) != 0u) return m.alphaTex.sample(s, uv, level(lod)).r;
  if ((flags & 16u) != 0u) return m.albedoTex.sample(s, uv * m.uvScale.zw, level(lod)).a * m.baseColor.a;
  return m.baseColor.a;
}

inline bool wrRasterAlphaPass(device const WrMaterialGpu& m, float2 uv) {
  uint flags = as_type<uint>(m.attenuation.w);
  if ((flags & 1u) == 0u) return true;
  constexpr sampler s(coord::normalized, filter::linear, mip_filter::linear, address::repeat);
  float a = m.baseColor.a;
  // Full-resolution alpha: mip averaging pushes thin cutouts (chains, leaf tips) below the cutoff, so they
  // vanish at distance. The per-frame jitter resolves the edge over frames instead.
  if ((flags & 256u) != 0u) a = m.alphaTex.sample(s, uv, level(0.0f)).r;
  else if ((flags & 16u) != 0u) a *= m.albedoTex.sample(s, uv * m.uvScale.zw, level(0.0f)).a;
  return a >= m.glass.w;
}

inline void wrEvalMaterial(device const WrMaterialGpu& m, float2 uv, float lod, bool clay,
                           thread float3& outBase, thread float& outRough, thread float& outMetal,
                           thread float& outCoat, thread float3& outEmissive) {
  constexpr sampler s(coord::normalized, filter::linear, mip_filter::linear, address::repeat);
  uint flags = as_type<uint>(m.attenuation.w);
  outEmissive = float3(0.0f);
  if (clay) {
    outBase = float3(0.62f, 0.61f, 0.60f);
    outRough = 0.76f;
    outMetal = 0.0f;
    outCoat = 0.0f;
    return;
  }
  outBase = m.baseColor.rgb;
  if ((flags & 16u) != 0u) outBase *= m.albedoTex.sample(s, uv * m.uvScale.zw, level(lod)).rgb;
  outMetal = m.pbr.x;
  outRough = m.pbr.y;
  outCoat = m.pbr.z;
  if ((flags & 4096u) != 0u) outCoat *= m.coatTex.sample(s, uv, level(lod)).r;
  if ((flags & 64u) != 0u) {
    float4 mr = m.mrTex.sample(s, uv, level(lod));
    if ((flags & 512u) != 0u) {
      // OBJ map_Ks / specular texture heuristic (Bistro & Sponza):
      float specLum = wrLum(mr.rgb);
      outRough = clamp(1.0f - specLum * 0.65f, 0.22f, 0.94f);
    } else {
      // glTF 2.0: G = roughness, B = metallic
      outRough = clamp(outRough * mr.g, 0.04f, 0.98f);
      outMetal = clamp(outMetal * mr.b, 0.0f, 1.0f);
    }
  }
  outEmissive = m.emissive.rgb;
  if ((flags & 128u) != 0u) {
    float3 eTex = m.emissiveTex.sample(s, uv, level(lod)).rgb;
    float3 eMul = (dot(outEmissive, outEmissive) > 1e-6f) ? outEmissive : float3(1.0f);
    outEmissive = eTex * eMul;
  }
}

// ============================================================================
// PASS 1: Rasterized 32-Byte/px Bindless PBR G-Buffer + Alpha-Cutout + Motion
// ============================================================================

struct WrGbufVertOut {
  float4 position [[position]];
  float3 world;
  float3 prevWorld;
  half3 normal;
  half4 tangent;
  float2 uv;
  uint matId [[flat]];
};

struct WrGbufFragOut {
  float4 posId  [[color(0)]];
  float4 norm   [[color(1)]];
  float4 mat    [[color(2)]];
  float2 motion [[color(3)]];
};

inline float2 wrComputeMotion(float4 curClip, float4 prevClip) {
  // Metal clips depth to [0,w]. A point outside the old depth range has no history.
  if (prevClip.w <= 0.0f || prevClip.z < 0.0f || prevClip.z > prevClip.w) return float2(2.0f);
  float2 curNdc = curClip.xy / max(curClip.w, 1e-6f);
  float2 prevNdc = prevClip.xy / max(prevClip.w, 1e-6f);
  float2 curUv = float2(curNdc.x * 0.5f + 0.5f, 0.5f - curNdc.y * 0.5f);
  float2 prevUv = float2(prevNdc.x * 0.5f + 0.5f, 0.5f - prevNdc.y * 0.5f);
  return prevUv - curUv;
}

// G-buffer history is stored on the previous frame's jittered trace grid.
inline float2 wrPrevTraceUv(uint2 pixel, float2 motion, constant WrUniforms& u) {
  float2 jitterDelta = (u.size.w > 1u) ? float2(0.0f) : u.jitter.zw - u.jitter.xy;
  return (float2(pixel) + 0.5f + jitterDelta) / float2(u.size.xy) + motion;
}

inline float wrSurfaceFootprint(float3 p, constant WrUniforms& u) {
  float halfHeight = u.up.w > 0.0f ? u.up.w : u.eye.w * max(dot(p - u.eye.xyz, u.forward.xyz), u.forward.w);
  float magnitude = max(abs(p.x), max(abs(p.y), abs(p.z)));
  return max(2.0f * halfHeight / float(u.size.y), magnitude * 1e-6f);
}

inline bool wrSameOpaqueSurface(float4 p, float3 n, float3 ng, float4 q, float4 qNorm, float footprint) {
  if (wrUnpackMat(p.w) != wrUnpackMat(q.w) || dot(n, wrOctDecode(qNorm.xy)) < 0.88f) return false;
  float3 qng = wrOctDecode(qNorm.zw);
  float3 delta = q.xyz - p.xyz;
  return dot(ng, qng) > 0.8f && max(abs(dot(delta, ng)), abs(dot(delta, qng))) < footprint;
}

// The caller first checks the surface kind. Glass can deform between frames.
inline bool wrSameHistorySurface(uint kind, float4 p, float3 n, float3 ng, float4 q, float4 qNorm,
                                 float footprint, float viewDist) {
  if (kind == 1u || kind == 4u) return wrSameOpaqueSurface(p, n, ng, q, qNorm, footprint);
  float dist = length(q.xyz - p.xyz);
  if (kind == 2u) {
    float minDot = (dist < 0.025f * viewDist) ? 0.72f : 0.86f;
    return wrUnpackMat(q.w) == wrUnpackMat(p.w) && dist <= 0.06f * viewDist && dot(n, wrOctDecode(qNorm.xy)) >= minDot;
  }
  return kind == 3u && dist <= 0.08f * viewDist;
}

vertex WrGbufVertOut wrGbufVertex(
    const device WrVertex* vertices [[buffer(0)]],
    uint vid [[vertex_id]],
    uint iid [[instance_id]],
    constant WrUniforms& u [[buffer(1)]],
    const device WrInstanceGpu* instances [[buffer(2)]],
    const device packed_float3* prevPositions [[buffer(3)]]) {
  WrInstanceGpu inst = instances[iid];
  WrVertex v = vertices[vid];
  float3 lp = float3(v.p);
  float4 wp4 = inst.model0 * lp.x + inst.model1 * lp.y + inst.model2 * lp.z + inst.model3;
  float3 wp = wp4.xyz;
  float3 prevLp = ((inst.flags & 8u) != 0u) ? float3(prevPositions[vid]) : lp;
  float4 prevWp4 = inst.model0 * prevLp.x + inst.model1 * prevLp.y + inst.model2 * prevLp.z + inst.model3;
  float3 wnRaw = inst.ncol0.xyz * v.n[0] + inst.ncol1.xyz * v.n[1] + inst.ncol2.xyz * v.n[2];
  float3 wn = dot(wnRaw, wnRaw) > 1e-12f ? normalize(wnRaw) : float3(0.0f, 1.0f, 0.0f);
  float3 wtRaw = inst.model0.xyz * v.t[0] + inst.model1.xyz * v.t[1] + inst.model2.xyz * v.t[2];
  float3 wt = dot(wtRaw, wtRaw) > 1e-12f ? normalize(wtRaw) : float3(1.0f, 0.0f, 0.0f);
  WrGbufVertOut out;
  out.world = wp;
  out.prevWorld = prevWp4.xyz;
  out.normal = half3(wn);
  out.tangent = half4(half3(wt), half(v.t[3]));
  out.uv = float2(v.uv);
  out.matId = inst.material;
  out.position = u.viewProjJittered * float4(wp, 1.0f);
  return out;
}

fragment WrGbufFragOut wrGbufOpaqueFragment(
    WrGbufVertOut in [[stage_in]],
    bool frontFacing [[front_facing]],
    constant WrUniforms& u [[buffer(1)]],
    const device WrMaterialGpu* materials [[buffer(2)]]) {
  device const WrMaterialGpu& m = materials[in.matId];
  uint mFlags = as_type<uint>(m.attenuation.w);
  float3 ngRaw = cross(dfdx(in.world), dfdy(in.world));

  if (!wrRasterAlphaPass(m, in.uv)) discard_fragment();

  float3 v = normalize(u.eye.xyz - in.world);
  float3 n = normalize(float3(in.normal));
  float3 ng = dot(ngRaw, ngRaw) > 1e-30f ? normalize(ngRaw) : n;
  if (dot(ng, v) < 0.0f) ng = -ng;
  if (!frontFacing && (mFlags & 4u) != 0u) n = -n;
  if (dot(n, ng) < 0.0f) n = -n;

  bool clay = (u.flags.w & 1u) != 0u;
  // Tangent-space normal mapping (supports RGB normal maps, BC5/DDNA 2-channel XY maps & KHR_texture_transform!).
  if (!clay && (mFlags & 32u) != 0u && (u.flags.w & 512u) == 0u) {  // bit 9: relief off
    constexpr sampler s(coord::normalized, filter::linear, mip_filter::linear, address::repeat, max_anisotropy(8));
    float3 tRaw = float3(in.tangent.xyz) - n * dot(float3(in.tangent.xyz), n);
    if (dot(tRaw, tRaw) > 1e-8f) {
      float3 t = normalize(tRaw);
      float3 b = cross(n, t) * float(in.tangent.w);
      float4 nsamp = m.normalTex.sample(s, in.uv * m.uvScale.xy);
      float2 xy = nsamp.xy * 2.0f - 1.0f;
      float z = ((mFlags & 8u) != 0u) ? sqrt(saturate(1.0f - dot(xy, xy))) : (nsamp.z * 2.0f - 1.0f);
      // Clearcoat car paint has a smooth lacquer outer coat over micro-flake base normal!
      float nScale = m.glass.z * (1.0f - saturate(m.pbr.z) * 0.85f);
      float3 tn = normalize(float3(xy * nScale, max(z, 0.05f)));
      float3 mapped = normalize(t * tn.x + b * tn.y + n * tn.z);
      if (dot(mapped, v) > 0.02f) n = mapped;
    }
  }
  if (dot(n, v) <= 0.0f) n = ng;

  // Evaluate textured PBR albedo, roughness, metalness, clearcoat, emissive with 8x anisotropic filtering!
  constexpr sampler s(coord::normalized, filter::linear, mip_filter::linear, address::repeat, max_anisotropy(8));
  float3 base = float3(0.62f, 0.61f, 0.60f);
  float rough = 0.76f, metal = 0.0f, coat = 0.0f;
  float3 em = float3(0.0f);
  if (!clay) {
    base = m.baseColor.rgb;
    if ((mFlags & 16u) != 0u) base *= m.albedoTex.sample(s, in.uv * m.uvScale.zw).rgb;
    metal = m.pbr.x;
    rough = m.pbr.y;
    coat = m.pbr.z;
    if ((mFlags & 4096u) != 0u) coat *= m.coatTex.sample(s, in.uv).r;
    if ((mFlags & 64u) != 0u) {
      float4 mr = m.mrTex.sample(s, in.uv);
      if ((mFlags & 512u) != 0u) {
        rough = clamp(1.0f - wrLum(mr.rgb) * 0.65f, 0.22f, 0.94f);
      } else {
        rough = clamp(rough * mr.g, 0.04f, 0.98f);
        metal = clamp(metal * mr.b, 0.0f, 1.0f);
      }
    }
    em = m.emissive.rgb;
    if ((mFlags & 128u) != 0u) {
      float3 eTex = m.emissiveTex.sample(s, in.uv).rgb;
      float3 eMul = (dot(em, em) > 1e-6f) ? em : float3(1.0f);
      em = eTex * eMul;
    }
  }

  float2 motion = float2(0.0f);
  if (u.size.w <= 1u || (u.flags.w & 16u) != 0u) {
    motion = wrComputeMotion(u.viewProjUnjittered * float4(in.world, 1.0f),
                             u.prevViewProj * float4(in.prevWorld, 1.0f));
  }

  WrGbufFragOut out;
  if (!clay && wrLum(em) > 0.08f) {
    // Emissive surface (lantern bulbs, neon cafe/pharmacy signs): exact full-res HDR glow in G-buffer!
    out.posId = float4(in.world, as_type<float>(wrPackMeta(in.matId, 4u, 0.0f, 0.0f)));
    out.norm = float4(wrOctEncode(n), wrOctEncode(ng));
    out.mat = float4(min(base * 0.18f + em, float3(24.0f)), 1.0f);
    out.motion = motion;
    return out;
  }
  out.posId = float4(in.world, as_type<float>(wrPackMeta(in.matId, 1u, metal, coat)));
  out.norm = float4(wrOctEncode(n), wrOctEncode(ng));
  out.mat = float4(sqrt(saturate(base)), saturate(rough));
  out.motion = motion;
  return out;
}

fragment WrGbufFragOut wrGbufGlassFragment(
    WrGbufVertOut in [[stage_in]],
    constant WrUniforms& u [[buffer(1)]],
    const device WrMaterialGpu* materials [[buffer(2)]]) {
  device const WrMaterialGpu& m = materials[in.matId];
  float3 v = normalize(u.eye.xyz - in.world);
  float3 n = normalize(float3(in.normal));
  float3 ngRaw = cross(dfdx(in.world), dfdy(in.world));
  if (!wrRasterAlphaPass(m, in.uv)) discard_fragment();
  float3 ng = dot(ngRaw, ngRaw) > 1e-30f ? normalize(ngRaw) : n;
  if (dot(ng, v) < 0.0f) ng = -ng;
  if (dot(n, ng) < 0.0f) n = -n;
  float2 motion = float2(0.0f);
  if (u.size.w <= 1u || (u.flags.w & 16u) != 0u) {
    motion = wrComputeMotion(u.viewProjUnjittered * float4(in.world, 1.0f),
                             u.prevViewProj * float4(in.prevWorld, 1.0f));
  }
  WrGbufFragOut out;
  out.posId = float4(in.world, as_type<float>(wrPackMeta(in.matId, 2u, 0.0f, 0.0f)));
  out.norm = float4(wrOctEncode(n), wrOctEncode(ng));
  out.mat = float4(sqrt(saturate(m.baseColor.rgb)), saturate(m.pbr.y));
  out.motion = motion;
  return out;
}

struct WrFloorVertOut {
  float4 position [[position]];
  float3 world;
};

vertex WrFloorVertOut wrGbufFloorVertex(uint id [[vertex_id]], constant WrUniforms& u [[buffer(1)]]) {
  const float2 corners[6] = {float2(-1, -1), float2(1, -1), float2(1, 1), float2(-1, -1), float2(1, 1), float2(-1, 1)};
  float3 c3 = (u.sceneMin.xyz + u.sceneMax.xyz) * 0.5f;
  float diag = max(length(u.sceneMax.xyz - u.sceneMin.xyz), 1e-3f);
  float2 c = corners[id] * (diag * 20.0f);
  float3 world = float3(c3.x + c.x, u.background.w, c3.z + c.y);
  WrFloorVertOut out;
  out.world = world;
  out.position = u.viewProjJittered * float4(world, 1.0f);
  return out;
}

fragment WrGbufFragOut wrGbufFloorFragment(WrFloorVertOut in [[stage_in]], constant WrUniforms& u [[buffer(1)]]) {
  if (u.eye.y <= u.background.w) discard_fragment();
  float3 bmin = u.sceneMin.xyz, bmax = u.sceneMax.xyz;
  float modelH = max(bmax.y - u.background.w, 1.0f);
  float modelDiag = max(length(bmax - bmin), 1.0f);
  float reach = max(modelH * 6.0f, modelDiag * 2.0f);
  float2 dBox = max(max(bmin.xz - in.world.xz, in.world.xz - bmax.xz), float2(0.0f));
  if (dot(dBox, dBox) > reach * reach) {
    WrGbufFragOut skyOut;
    skyOut.posId = float4(in.world, 0.0f);
    skyOut.norm = float4(0.0f);
    skyOut.mat = float4(0.0f);
    skyOut.motion = float2(0.0f);
    return skyOut;
  }
  float3 up = float3(0.0f, 1.0f, 0.0f);
  float2 motion = float2(0.0f);
  if (u.size.w <= 1u || (u.flags.w & 16u) != 0u) {
    motion = wrComputeMotion(u.viewProjUnjittered * float4(in.world, 1.0f),
                             u.prevViewProj * float4(in.world, 1.0f));
  }
  WrGbufFragOut out;
  out.posId = float4(in.world, as_type<float>(wrPackMeta(0x3FFFFu, 3u, 0.0f, 0.0f)));
  out.norm = float4(wrOctEncode(up), wrOctEncode(up));
  out.mat = float4(sqrt(saturate(u.background.rgb)), 1.0f);
  out.motion = motion;
  return out;
}

// Fast Hardware Ray Tracing with Split Opaque/Alpha Instance Masks!
// Instance masks set on TLAS: bit 0 (0x01) = Opaque, bit 1 (0x02) = Alpha-Mask Foliage, bit 2 (0x04) = Glass.

struct WrHit {
  bool hit;
  float t;
  float3 ns;
  float3 ng;
  float2 uv;
  uint material;
};

struct WrRayCandidate {
  bool hit;
  float t;
  uint instance, mesh, primitive, material;
  float2 bc;
};

inline WrHit wrFetchHit(float3 dir, WrRayCandidate hit, device const WrInstanceGpu* instances,
                       device const WrMeshGpu* meshes) {
  WrHit out;
  out.hit = hit.hit;
  if (!hit.hit) return out;
  const device WrInstanceGpu& inst = instances[hit.instance];
  const device WrMeshGpu& mesh = meshes[hit.mesh];
  const uint tri = hit.primitive * 3u;
  const device WrVertex& a = mesh.vertices[mesh.indices[tri]];
  const device WrVertex& b = mesh.vertices[mesh.indices[tri + 1u]];
  const device WrVertex& c = mesh.vertices[mesh.indices[tri + 2u]];
  const float2 bc = hit.bc;
  const float w0 = 1.0f - bc.x - bc.y;
  float3 n = float3(a.n) * w0 + float3(b.n) * bc.x + float3(c.n) * bc.y;
  float3 g = cross(float3(b.p) - float3(a.p), float3(c.p) - float3(a.p));
  float3 ns = inst.ncol0.xyz * n.x + inst.ncol1.xyz * n.y + inst.ncol2.xyz * n.z;
  float3 ng = inst.ncol0.xyz * g.x + inst.ncol1.xyz * g.y + inst.ncol2.xyz * g.z;
  out.t = hit.t;
  out.ng = dot(ng, ng) > 1e-30f ? normalize(ng) : -dir;
  out.ns = dot(ns, ns) > 1e-12f ? normalize(ns) : out.ng;
  out.uv = float2(a.uv) * w0 + float2(b.uv) * bc.x + float2(c.uv) * bc.y;
  out.material = hit.material;
  return out;
}

using WrAlphaQuery = metal::raytracing::intersection_query<metal::raytracing::triangle_data, metal::raytracing::instancing>;

inline bool wrCutoutPass(const device WrMeshGpu& mesh, uint primitive, float2 bc,
                         device const WrMaterialGpu* materials) {
  if ((mesh.flags & 1u) == 0u) return true;
  const device WrMaterialGpu& m = materials[mesh.material];
  const uint tri = primitive * 3u;
  const float2 uv = float2(mesh.vertices[mesh.indices[tri]].uv) * (1.0f - bc.x - bc.y) +
                    float2(mesh.vertices[mesh.indices[tri + 1u]].uv) * bc.x +
                    float2(mesh.vertices[mesh.indices[tri + 2u]].uv) * bc.y;
  return wrSampleAlpha(m, uv, 1.0f) >= m.glass.w;
}

// The BLAS marks cutout geometry non-opaque. Hardware handles the other triangles.
inline void wrTestCutoutCandidates(thread WrAlphaQuery& query, device const WrInstanceGpu* instances,
                                  device const uint* geomMeshes, device const WrMeshGpu* meshes,
                                  device const WrMaterialGpu* materials) {
  while (query.next()) {
    const device WrInstanceGpu& inst = instances[query.get_candidate_instance_id()];
    const device WrMeshGpu& mesh = meshes[geomMeshes[inst.meshIndex + query.get_candidate_geometry_id()]];
    if (wrCutoutPass(mesh, query.get_candidate_primitive_id(), query.get_candidate_triangle_barycentric_coord(), materials))
      query.commit_triangle_intersection();
  }
}

inline WrRayCandidate wrClosestHit(float3 origin, float3 dir, float tMin, constant WrUniforms& u,
                                   metal::raytracing::instance_acceleration_structure scene,
                                   device const WrInstanceGpu* instances, device const uint* geomMeshes,
                                   device const WrMeshGpu* meshes, device const WrMaterialGpu* materials, uint mask) {
  if (u.flags.x == 0u) return {};
  metal::raytracing::intersector<metal::raytracing::triangle_data, metal::raytracing::instancing> isect;
  isect.assume_geometry_type(metal::raytracing::geometry_type::triangle);
  isect.force_opacity(metal::raytracing::forced_opacity::opaque);
  metal::raytracing::ray ray(origin, dir, tMin, INFINITY);
  auto h = isect.intersect(ray, scene, mask);
  if (h.type != metal::raytracing::intersection_type::triangle) return {};
  const uint mesh = geomMeshes[instances[h.instance_id].meshIndex + h.geometry_id];
  if (wrCutoutPass(meshes[mesh], h.primitive_id, h.triangle_barycentric_coord, materials))
    return {true, h.distance, h.instance_id, mesh, h.primitive_id, meshes[mesh].material, h.triangle_barycentric_coord};

  // Only a revealed hole needs programmable traversal. Keep the original ray interval so
  // other triangles at the same distance and immediately beyond the hole remain candidates.
  metal::raytracing::intersection_params params;
  params.assume_geometry_type(metal::raytracing::geometry_type::triangle);
  WrAlphaQuery query(ray, scene, mask, params);
  wrTestCutoutCandidates(query, instances, geomMeshes, meshes, materials);
  if (query.get_committed_intersection_type() != metal::raytracing::intersection_type::triangle) return {};
  const uint instance = query.get_committed_instance_id();
  const uint nextMesh = geomMeshes[instances[instance].meshIndex + query.get_committed_geometry_id()];
  return {true, query.get_committed_distance(), instance, nextMesh, query.get_committed_primitive_id(),
          meshes[nextMesh].material, query.get_committed_triangle_barycentric_coord()};
}

inline WrHit wrTraceGiCutout(float3 origin, float3 dir, float tMin, constant WrUniforms& u,
                             metal::raytracing::instance_acceleration_structure scene,
                             device const WrInstanceGpu* instances, device const uint* geomMeshes,
                             device const WrMeshGpu* meshes, device const WrMaterialGpu* materials,
                             uint mask = 0x03u) {
  const WrRayCandidate hit = wrClosestHit(origin, dir, tMin, u, scene, instances, geomMeshes, meshes, materials, mask);
  return wrFetchHit(dir, hit, instances, meshes);
}

// Keep opaque any-hit visibility on the hardware fast path.
inline float wrShadow(float3 origin, float3 dir, float tMinInit, constant WrUniforms& u,
                      metal::raytracing::instance_acceleration_structure scene,
                      device const WrInstanceGpu* instances, device const uint* geomMeshes,
                      device const WrMeshGpu* meshes, device const WrMaterialGpu* materials) {
  if (u.flags.x == 0u || (u.flags.w & 256u) != 0u) return 1.0f;  // no scene, or shadows off
  RtptCoreVisibilityIntersector anyIsect;
  anyIsect.assume_geometry_type(metal::raytracing::geometry_type::triangle);
  anyIsect.force_opacity(metal::raytracing::forced_opacity::opaque);
  anyIsect.accept_any_intersection(true);
  metal::raytracing::ray rOpaque(origin, dir, tMinInit, INFINITY);
  auto resO = anyIsect.intersect(rOpaque, scene, 0x01u);
  if (resO.type == metal::raytracing::intersection_type::triangle) return 0.0f;

  if (u.flags.z == 0u) return 1.0f;

  metal::raytracing::intersection_params params;
  params.assume_geometry_type(metal::raytracing::geometry_type::triangle);
  params.accept_any_intersection(true);
  WrAlphaQuery query(rOpaque, scene, 0x02u, params);
  wrTestCutoutCandidates(query, instances, geomMeshes, meshes, materials);
  return query.get_committed_intersection_type() == metal::raytracing::intersection_type::triangle ? 0.0f : 1.0f;
}

// ============================================================================
// Surface irradiance cache (domain 0: exterior, domain 1: behind glass).
// ============================================================================

// Cache level by distance to the camera (GI-1.0 style): far cells are 2^lod times larger, so a cell covers a
// similar number of pixels at any depth and distant surfaces get enough samples per cell. Level 0 runs to
// 32 base cells from the eye. Each sample is inserted at its level and the next coarser one; a query falls
// back to the coarser level when its own cell is empty.
inline uint wrSharcLod(float3 p, constant WrUniforms& u) {
  float refDist = max(u.sceneMin.w * 32.0f, 1e-3f);
  return uint(clamp(int(floor(log2(max(length(p - u.eye.xyz) / refDist, 1.0f)))), 0, 4));
}

inline float wrSharcCellSize(float3 p, constant WrUniforms& u) {
  return u.sceneMin.w * float(1u << wrSharcLod(p, u));
}

inline void wrSharcHash(float3 p, float3 n, float3 ng, uint material, uint domain,
                       constant WrUniforms& u, thread uint& slot0, thread uint& tag, uint lod = 0u) {
  float cellSize = (domain == 1u) ? max(u.sceneMin.w * 0.5f, 0.008f) : u.sceneMin.w * float(1u << lod);
  float3 grid = (p - u.sceneMin.xyz) / max(cellSize, 1e-4f);
  int3 cell = int3(floor(grid));
  int3 nb = clamp(int3(round(n * 1.5f)) + int3(2), int3(0), int3(4));
  uint nCode = uint(nb.x * 25 + nb.y * 5 + nb.z);
  // Subdivide in the direction through the surface. Nearby parallel faces can share the voxel
  // and normal bin while having different visibility. Keep the resolution fixed as the camera moves.
  uint plane = as_type<uint>(int(round(dot(grid - (float3(cell) + 0.5f), ng) * 8.0f)));
  uint h1 = ptHash(as_type<uint>(cell.x) * 73856093u ^ as_type<uint>(cell.y) * 19349663u ^
                   as_type<uint>(cell.z) * 83492791u ^ (nCode * 2654435761u) ^ (plane * 1597334677u) ^
                   (material * 2246822519u) ^ (domain * 0x9E3779B9u) ^ ((lod + 1u) * 0x27D4EB2Fu));
  uint h2 = ptHash(as_type<uint>(cell.x) * 2971215073u ^ as_type<uint>(cell.y) * 480752697u ^
                   as_type<uint>(cell.z) * 1369778189u ^ ((nCode + 7u) * 374761393u) ^
                   ((plane + 13u) * 668265263u) ^ (material * 3266489917u) ^ (domain * 0x85EBCA6Bu) ^
                   ((lod + 5u) * 0x165667B1u));
  slot0 = h1 & kWrSharcMask;
  tag = h2 | 1u;
}

inline void wrSharcInsertLevel(float3 p, float3 n, float3 ng, uint material, float3 irrad,
                               constant WrUniforms& u, device WrSharcAccum* accum, uint domain, uint lod) {
  uint slot0, tag;
  wrSharcHash(p, n, ng, material, domain, u, slot0, tag, lod);
  float3 cl = clamp(irrad, float3(0.0f), float3(32.0f));
  // Stochastic rounding: round-to-nearest at 1/1024 turned every sample below 0.0005 into 0, so a dim interior
  // (Sponza gallery under an HDR sky, irradiance ~1e-3) cached ~10% of its light. A dither from the sample's own
  // bits keeps E[q] = x * scale exactly at any brightness; threads writing one cell differ in p, so they decorrelate.
  uint hd = ptHash(as_type<uint>(p.x) ^ ptHash(as_type<uint>(p.y) ^ ptHash(as_type<uint>(p.z) ^ as_type<uint>(cl.g) ^ u.size.z)));
  float3 dz = float3(float(hd & 1023u), float((hd >> 10) & 1023u), float((hd >> 20) & 1023u)) * (1.0f / 1024.0f)
            + (0.5f / 1024.0f);
  uint rQ = uint(cl.r * kWrSharcScale + dz.x);
  uint gQ = uint(cl.g * kWrSharcScale + dz.y);
  uint bQ = uint(cl.b * kWrSharcScale + dz.z);
  for (uint attempt = 0u; attempt < 3u; attempt++) {
    uint reusable = kWrSharcCap;
    uint expected = 0u;
    uint slot = kWrSharcCap;
    for (uint probe = 0u; probe < 8u; probe++) {
      uint candidate = (slot0 + probe) & kWrSharcMask;
      uint key = atomic_load_explicit(&accum[candidate].key, memory_order_relaxed);
      if (key == tag) {
        slot = candidate;
        break;
      }
      if (reusable == kWrSharcCap && (key == 0u || key == kWrSharcTombstone)) {
        reusable = candidate;
        expected = key;
      }
      if (key == 0u) break;
    }
    if (slot == kWrSharcCap) {
      if (reusable == kWrSharcCap) return;
      // Search past deleted slots before claiming one so an existing key stays a single entry.
      // A conflicting writer can change the first reusable slot. Rescan before trying another.
      if (!atomic_compare_exchange_weak_explicit(&accum[reusable].key, &expected, tag,
                                                 memory_order_relaxed, memory_order_relaxed) && expected != tag) continue;
      slot = reusable;
    }
    atomic_fetch_add_explicit(&accum[slot].radR, rQ, memory_order_relaxed);
    atomic_fetch_add_explicit(&accum[slot].radG, gQ, memory_order_relaxed);
    atomic_fetch_add_explicit(&accum[slot].radB, bQ, memory_order_relaxed);
    atomic_fetch_add_explicit(&accum[slot].count, 1u, memory_order_relaxed);
    return;
  }
}

inline void wrSharcInsert(float3 p, float3 n, float3 ng, uint material, float3 irrad,
                          constant WrUniforms& u, device WrSharcAccum* accum, uint domain = 0u) {
  if (domain != 0u) { wrSharcInsertLevel(p, n, ng, material, irrad, u, accum, domain, 0u); return; }
  uint lod = wrSharcLod(p, u);
  wrSharcInsertLevel(p, n, ng, material, irrad, u, accum, 0u, lod);
  wrSharcInsertLevel(p, n, ng, material, irrad, u, accum, 0u, lod + 1u);
}

inline float4 wrSharcQueryLevel(float3 p, float3 n, float3 ng, uint material,
                                constant WrUniforms& u, device const WrSharcResolved* resolved, uint domain, uint lod) {
  uint slot0, tag;
  wrSharcHash(p, n, ng, material, domain, u, slot0, tag, lod);
  for (uint probe = 0u; probe < 8u; probe++) {
    uint slot = (slot0 + probe) & kWrSharcMask;
    uint k = resolved[slot].keyAge.x;
    if (k == 0u) return float4(0.0f);
    if (k == tag) {
      float4 rs = resolved[slot].radSamples;
      return rs.w > 0.5f ? float4(rs.rgb, 1.0f) : float4(0.0f);
    }
  }
  return float4(0.0f);
}

inline float4 wrSharcQuery(float3 p, float3 n, float3 ng, uint material,
                           constant WrUniforms& u, device const WrSharcResolved* resolved, uint domain = 0u) {
  if (domain != 0u) return wrSharcQueryLevel(p, n, ng, material, u, resolved, domain, 0u);
  uint lod = wrSharcLod(p, u);
  float4 c = wrSharcQueryLevel(p, n, ng, material, u, resolved, 0u, lod);
  return c.w > 0.5f ? c : wrSharcQueryLevel(p, n, ng, material, u, resolved, 0u, lod + 1u);
}

kernel void wrSharcResolve(
    constant WrUniforms& u [[buffer(0)]],
    device WrSharcAccum* accum [[buffer(1)]],
    device WrSharcResolved* resolved [[buffer(2)]],
    uint gid [[thread_position_in_grid]]) {
  if (gid >= kWrSharcCap) return;
  uint key = atomic_load_explicit(&accum[gid].key, memory_order_relaxed);
  if ((key & 1u) == 0u) return;
  uint count = atomic_load_explicit(&accum[gid].count, memory_order_relaxed);
  WrSharcResolved cur = resolved[gid];
  float decay = u.sceneMax.w;
  if (count > 0u) {
    count = atomic_exchange_explicit(&accum[gid].count, 0u, memory_order_relaxed);
    uint rQ = atomic_exchange_explicit(&accum[gid].radR, 0u, memory_order_relaxed);
    uint gQ = atomic_exchange_explicit(&accum[gid].radG, 0u, memory_order_relaxed);
    uint bQ = atomic_exchange_explicit(&accum[gid].radB, 0u, memory_order_relaxed);
    float3 sampleRad = float3(float(rQ), float(gQ), float(bQ)) / (kWrSharcScale * max(float(count), 1.0f));
    if (cur.keyAge.x == key && cur.radSamples.w > 0.5f) {
      float oldW = cur.radSamples.w * decay;
      float maxW = u.size.w > 1u ? 64.0f : 24.0f;
      float newW = min(oldW + float(count), maxW);
      float alpha = clamp(float(count) / max(oldW + float(count), 1.0f), 1.0f / maxW, 1.0f);
      cur.radSamples = float4(mix(cur.radSamples.rgb, sampleRad, alpha), newW);
      cur.keyAge = uint4(key, 0u, 0u, 0u);
    } else {
      // Cap cold Frame-1 initial seed weight to 2.0 so multi-bounce SHaRC updates on Frames 2..6 propagate rapidly into deep arches (Sponza)!
      cur.radSamples = float4(sampleRad, min(float(count), (u.size.w <= 2u) ? 2.0f : 12.0f));
      cur.keyAge = uint4(key, 0u, 0u, 0u);
    }
    resolved[gid] = cur;
  } else if (cur.keyAge.x != 0u) {
    uint age = cur.keyAge.y + 1u;
    if (age > 48u) {
      resolved[gid].radSamples = float4(0.0f);
      resolved[gid].keyAge = uint4(kWrSharcTombstone, 0u, 0u, 0u);
      atomic_store_explicit(&accum[gid].key, kWrSharcTombstone, memory_order_relaxed);
    } else {
      cur.radSamples.w *= decay;
      cur.keyAge.y = age;
      resolved[gid] = cur;
    }
  }
}

// ============================================================================
// PASS 3: Adaptive Control-Variate Direct Sun / Studio Lighting + 8x8 Tile Compaction
// ============================================================================

inline float3 wrSecondaryDirect(float3 q, float3 qn, float3 qng, float eps, constant WrUniforms& u,
                                metal::raytracing::instance_acceleration_structure scene,
                                device const WrInstanceGpu* instances, device const uint* geomMeshes,
                                device const WrMeshGpu* meshes, device const WrMaterialGpu* materials, thread PtRng& rng) {
  bool studioRig = (u.flags.w & 2u) != 0u;
  bool clay = (u.flags.w & 1u) != 0u;
  if (!studioRig) {
    if (u.sun.w <= 0.0f) return float3(0.0f);
    float3 l = ptAround(u.sun.xyz, 1.0f - rng.next() * (1.0f - u.sky.y), 2.0f * kWrPi * rng.next());
    float nl = dot(qn, l);
    if (nl <= 0.0f || dot(qng, l) <= 0.0f) return float3(0.0f);
    float vis = wrShadow(q + qng * eps, l, 0.0f, u, scene, instances, geomMeshes, meshes, materials);
    float sunPow = clay ? min(u.sun.w, 4.2f) : u.sun.w;
    float3 sunCol = clay ? float3(1.0f, 0.99f, 0.97f) : wrSunTint(u, float3(1.0f, 0.96f, 0.89f));
    return sunCol * (vis * sunPow * nl / kWrPi);
  }
  float w[4], sumW = 0.0f;
  for (int i = 0; i < 4; i++) {
    w[i] = u.studioLights[i].w * rtptDiskLight(dot(qn, u.studioLights[i].xyz), u.sky.w);
    sumW += w[i];
  }
  if (sumW <= 1e-6f) return float3(0.0f);
  float pick = rng.next() * sumW;
  int idx = 0;
  while (idx < 3 && pick >= w[idx]) { pick -= w[idx]; idx++; }
  bool validL = false;
  float3 l = rtptSampleDiskAboveHorizon(u.studioLights[idx].xyz, qn, qng, u.sky.y, rng.next(), rng.next(), validL);
  if (!validL) return float3(0.0f);
  float vis = wrShadow(q + qng * eps, l, 0.0f, u, scene, instances, geomMeshes, meshes, materials);
  // Exact singularity-free analytical disk irradiance estimator: w[i] already integrates max(n.l,0) over disk_i!
  return float3(vis * sumW / kWrPi);
}

kernel void wrDirectPass(
    constant WrUniforms& u [[buffer(0)]],
    metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
    device const WrInstanceGpu* instances [[buffer(2)]],
    device const WrMeshGpu* meshes [[buffer(3)]],
    device const WrMaterialGpu* materials [[buffer(4)]],
    device atomic_uint* tileIndirect [[buffer(5)]],
    device uint* glassTiles [[buffer(6)]],
    device uint* opaqueTiles [[buffer(7)]],
    device uint* floorTiles [[buffer(8)]],
    device const uint* geomMeshes [[buffer(9)]],
    device uint* specTiles [[buffer(10)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> gMotion [[texture(2)]],
    texture2d<float, access::read> prevPosId [[texture(3)]],
    texture2d<float, access::read> prevNorm [[texture(4)]],
    texture2d<float, access::read> diffHistPrev [[texture(5)]],
    texture2d<float, access::write> diOut [[texture(6)]],
    texture2d<float, access::read> gMat [[texture(7)]],
    uint2 gid [[thread_position_in_grid]],
    uint2 lid [[thread_position_in_threadgroup]],
    uint2 tgid [[threadgroup_position_in_grid]]) {
  threadgroup atomic_uint tgMask;
  if (lid.x == 0u && lid.y == 0u) atomic_store_explicit(&tgMask, 0u, memory_order_relaxed);
  threadgroup_barrier(mem_flags::mem_threadgroup);

  bool inBounds = (gid.x < u.size.x && gid.y < u.size.y);
  float4 posId = inBounds ? gPosId.read(gid) : float4(0.0f);
  uint kind = inBounds ? wrUnpackKind(posId.w) : 0u;
  uint bit = (kind == 2u) ? 1u : (kind == 1u ? 2u : (kind == 3u ? 4u : 0u));
  bool clayMode = (u.flags.w & 1u) != 0u;
  if (kind == 1u && !clayMode) {
    float r = gMat.read(gid).a;
    float m = wrUnpackMetal(posId.w);
    float c = wrUnpackCoat(posId.w);
    if (wrSpecTraceWeight(r, m, c, wrTracedHdrDiffuse(u), u.outSize.w != 0u) > 0.0f) bit |= 8u;
  }
#if BM_RTPT_GLASS_PACK
  rtptGlassAppend(inBounds && rtptGlassEligible(kind, true), gid, glassTiles, tileIndirect);
#endif
  uint sgMask = simd_or(bit);
  if (simd_is_first() && sgMask != 0u) atomic_fetch_or_explicit(&tgMask, sgMask, memory_order_relaxed);
  threadgroup_barrier(mem_flags::mem_threadgroup);

  if (lid.x == 0u && lid.y == 0u) {
    uint m = atomic_load_explicit(&tgMask, memory_order_relaxed);
    if (m != 0u) {
      uint packedTile = (tgid.x & 0xFFFFu) | (tgid.y << 16u);
#if !BM_RTPT_GLASS_PACK
      if ((m & 1u) != 0u) glassTiles[atomic_fetch_add_explicit(&tileIndirect[0], 1u, memory_order_relaxed)] = packedTile;
#endif
      if ((m & 2u) != 0u) {
        uint idx = atomic_fetch_add_explicit(&tileIndirect[4], 1u, memory_order_relaxed);
        opaqueTiles[idx] = packedTile;
#if BM_RTPT_CORE_GI
        uint perGroup = rtptCoreGiTilesPerGroup(u.flags.y != 0u);
        if ((idx & (perGroup - 1u)) == 0u)
          atomic_fetch_add_explicit(&tileIndirect[16], 1u, memory_order_relaxed);
#endif
      }
      if ((m & 4u) != 0u) floorTiles[atomic_fetch_add_explicit(&tileIndirect[8], 1u, memory_order_relaxed)] = packedTile;
      if ((m & 8u) != 0u) specTiles[atomic_fetch_add_explicit(&tileIndirect[12], 1u, memory_order_relaxed)] = packedTile;
    }
  }

  if (!inBounds || kind != 1u) return;

  bool studioRig = (u.flags.w & 2u) != 0u;
  if (!studioRig && u.sun.w <= 0.0f) {
    diOut.write(float4(0.0f, 1.0f, 1.0f, 1.0f), gid);
    return;
  }

  float3 p = posId.xyz;
  float4 nPacked = gNorm.read(gid);
  float3 n = wrOctDecode(nPacked.xy);
  float3 ng = wrOctDecode(nPacked.zw);
  float eps = wrRayOffset(p);
  float alpha = 0.0f;
  float prevVisLen = 0.0f;
  bool hasValidAlpha = false;
  if (u.flags.y != 0u) {
    float2 prevUv = wrPrevTraceUv(gid, gMotion.read(gid).xy, u);
    if (all(prevUv >= 0.0f) && all(prevUv < 1.0f)) {
      uint2 prevPx = uint2(clamp(int2(prevUv * float2(u.size.xy)), int2(0), int2(u.size.xy) - 1));
      float4 pPosId = prevPosId.read(prevPx);
      if (wrUnpackKind(pPosId.w) == 1u &&
          wrSameOpaqueSurface(posId, n, ng, pPosId, prevNorm.read(prevPx), wrSurfaceFootprint(p, u))) {
        float4 pDi = diffHistPrev.read(prevPx);  // Bound to diTex[prev].
        alpha = saturate(pDi.a);
        prevVisLen = pDi.b;
        hasValidAlpha = true;
      }
    }
  }

  PtRng rng;
  rng.s = ptHash(ptHash(gid.x * 3571u + gid.y * 8191u) ^ (u.size.z * 0x9E3779B9u + 0x7F4A7C15u));
  float bn = rtptBlueNoise(gid, u.size.z);
  bool clay = (u.flags.w & 1u) != 0u;
  float3 rayOrigin = p + ng * eps;

  // Clean zero-spill early-return path for outdoor Sun/HDRI scenes (Bistro/Sponza): no studioRig registers live across wrShadow!
  if (!studioRig) {
    float nlSun = max(dot(n, u.sun.xyz), 0.0f);
    if (nlSun <= 1e-5f || dot(ng, u.sun.xyz) <= 0.0f) {
      diOut.write(float4(0.0f, 0.0f, 1.0f, 0.0f), gid);
      return;
    }
    uint numRays = (u.flags.y == 0u && u.flags.z == 0u) ? 2u : 1u;
    float visSum = 0.0f;
    for (uint s = 0u; s < numRays; s++) {
      float2 rD = wrR2(u.size.z * 2u + s, gid);
      float u1 = (numRays > 1u) ? ((float(s) + rD.x) * 0.5f) : rD.x;
      float u2 = (numRays > 1u) ? fract(rD.y + float(s) * 0.5f) : rD.y;
      float3 lDir = ptAround(u.sun.xyz, 1.0f - u1 * (1.0f - u.sky.y), 2.0f * kWrPi * u2);
      if (dot(ng, lDir) > 0.0f) {
        visSum += wrShadow(rayOrigin, lDir, 0.0f, u, scene, instances, geomMeshes, meshes, materials);
      }
    }
    float rawVis = visSum / float(numRays);
    float visLen = 1.0f, visEst = saturate(rawVis);
    if (hasValidAlpha) {
      bool still = (u.size.w > 1u);
      visLen = min(prevVisLen + 1.0f, still ? 24.0f : 8.0f);
      float wCur = still ? (1.0f / visLen) : max(1.0f / visLen, 0.24f);
      visEst = saturate(mix(alpha, rawVis, wCur));
    }
    float sunPow = clay ? min(u.sun.w, 4.2f) : u.sun.w;
    float3 sunColor = clay ? float3(1.0f, 0.99f, 0.97f) : wrSunTint(u, float3(1.0f, 0.96f, 0.89f));
    float3 sunUnocc = sunColor * (sunPow * nlSun / kWrPi);
    diOut.write(float4(wrLum(sunUnocc), saturate(rawVis), visLen, visEst), gid);
    return;
  }

  // White studio 4-softbox exact analytical + single-intersector blue-noise control variate!
  float diskE[4];
  float sumE = 0.0f;
  for (int i = 0; i < 4; i++) {
    diskE[i] = u.studioLights[i].w * rtptDiskLight(dot(n, u.studioLights[i].xyz), u.sky.w) / kWrPi;
    sumE += diskE[i];
  }
  if (sumE <= 1e-6f) {
    diOut.write(float4(0.0f, 0.0f, 1.0f, 0.0f), gid);
    return;
  }
  float coneScale = u.sky.w / max(2.0f * (1.0f - u.sky.y), 1e-6f);
  bool studioCold = !hasValidAlpha;
  uint numRays = studioCold ? 4u : ((alpha > 0.96f || alpha < 0.04f) ? 1u : 2u);
  float visNum = 0.0f, weightDen = 0.0f, warmVisSum = 0.0f;
  float invRays = 1.0f / float(numRays);

  for (uint s = 0u; s < numRays; s++) {
    float3 lDir = float3(0.0f);
    bool traceThis = false;
    float rayW = 1.0f, wRatio = 1.0f;
    if (studioCold) {
      if (diskE[s] > 1e-6f) {
        float2 rD = wrR2(u.size.z * 4u + s, gid);
        lDir = ptAround(u.studioLights[s].xyz, 1.0f - rD.x * (1.0f - u.sky.y), 2.0f * kWrPi * fract(rD.y + float(s) * 0.25f));
        float c = dot(n, lDir);
        if (c > 0.0f && dot(ng, lDir) > 0.0f) {
          traceThis = true;
          rayW = u.studioLights[s].w * c;
        } else {
          bool validL = false;
          lDir = rtptSampleDiskAboveHorizon(u.studioLights[s].xyz, n, ng, u.sky.y, rD.x, fract(rD.y + float(s) * 0.25f), validL);
          if (validL) {
            traceThis = true;
            rayW = diskE[s] * 0.5f;
          }
        }
      }
    } else {
      float pick = fract(bn + float(s) * invRays) * sumE;
      int dIdx = 0;
      while (dIdx < 3 && pick >= diskE[dIdx]) { pick -= diskE[dIdx]; dIdx++; }
      float2 rD = wrR2(u.size.z * 2u + s, gid);
      lDir = ptAround(u.studioLights[dIdx].xyz, 1.0f - rD.x * (1.0f - u.sky.y), 2.0f * kWrPi * rD.y);
      float c = max(dot(n, lDir), 0.0f);
      float cBar = rtptDiskLight(dot(n, u.studioLights[dIdx].xyz), u.sky.w) * coneScale;
      if (c > 0.0f && dot(ng, lDir) > 0.0f) {
        traceThis = true;
        wRatio = (cBar > 0.04f) ? (c / cBar) : 1.0f;
      } else {
        warmVisSum += alpha;
      }
    }
    if (traceThis) {
      float vis = wrShadow(rayOrigin, lDir, 0.0f, u, scene, instances, geomMeshes, meshes, materials);
      if (studioCold) {
        visNum += rayW * vis;
        weightDen += rayW;
      } else {
        warmVisSum += clamp(alpha + (vis - alpha) * wRatio, -0.35f, 1.35f);
      }
    }
  }
  float rawVis = studioCold ? (weightDen > 1e-6f ? saturate(visNum / weightDen) : 1.0f) : (warmVisSum * invRays);
  float visLen = 1.0f, visEst = saturate(rawVis);
  if (hasValidAlpha) {
    bool still = (u.size.w > 1u);
    visLen = min(prevVisLen + 1.0f, still ? 24.0f : 10.0f);
    float wCur = still ? (1.0f / visLen) : max(1.0f / visLen, 0.18f);
    visEst = saturate(mix(alpha, rawVis, wCur));
  }
  diOut.write(float4(sumE, saturate(rawVis), visLen, visEst), gid);
}

// ============================================================================
// PASS 4a/4b/4c: Bounce Shading + Floor + Opaque GI/Spec + 16-Bounce Volume Glass
// ============================================================================

// Zero-stall diffuse GI bounce shading: uses precomputed linear meanAlbedo (no divergent 32-way texture fetch!)
// + SHaRC multi-bounce radiance cache (with 1/4-pixel cold cache updates)!
inline float3 wrShadeBounceHit(
    WrHit h, float3 rayOrigin, float3 rayDir, constant WrUniforms& u,
    metal::raytracing::instance_acceleration_structure scene,
    device const WrInstanceGpu* instances, device const uint* geomMeshes, device const WrMeshGpu* meshes,
    device const WrMaterialGpu* materials, device const WrSharcResolved* sharcResolved,
    device WrSharcAccum* sharcAccum, texture2d<float, access::sample> envTex,
    thread PtRng& rng, bool updateColdCache, bool sampleTextures) {
  float3 q = rayOrigin + rayDir * h.t;
  device const WrMaterialGpu& m = materials[h.material];
  bool clay = (u.flags.w & 1u) != 0u;
  float3 qng = dot(h.ng, rayDir) > 0.0f ? -h.ng : h.ng;
  float3 qn = dot(h.ns, qng) < 0.0f ? -h.ns : h.ns;
  if (dot(qn, -rayDir) <= 0.0f) qn = qng;

  float3 base, emissive;
  float roughness, metalness, clearcoat;
  if (sampleTextures) {
    wrEvalMaterial(m, h.uv, 1.0f, clay, base, roughness, metalness, clearcoat, emissive);
  } else if (clay) {
    base = float3(0.62f, 0.61f, 0.60f);
    emissive = float3(0.0f);
    roughness = 0.76f;
    metalness = 0.0f;
    clearcoat = 0.0f;
  } else {
    base = m.meanAlbedo.rgb;
    emissive = m.emissive.rgb;
    roughness = m.emissive.w;
    metalness = m.meanAlbedo.w;
    clearcoat = m.pbr.z;
  }

  float nv = max(dot(qn, -rayDir), 1e-4f);
  float coat;
  float3 fb, diffAlbedo, specAlbedo;
  wrBrdfParams(base, roughness, metalness, clearcoat, nv, coat, fb, diffAlbedo, specAlbedo);

  float4 cached = wrSharcQuery(q, qn, qng, h.material, u, sharcResolved);
  float3 totalIrradQ;
  float eps = wrRayOffset(q, h.t);
  bool studioRig = (u.flags.w & 2u) != 0u;
  // Adaptive SHaRC warmup: 16% refresh on first 10 frames for fast deep-corridor convergence (Sponza), 5% steady-state!
  float refreshProb = (u.size.z < 10u) ? 0.16f : 0.05f;
  bool refresh = updateColdCache && (rng.next() < refreshProb);
  if (cached.w > 0.5f && !refresh) {
    totalIrradQ = cached.rgb;
  } else {
    // Refresh irradiance with a cosine-weighted ray. Hits use cached lighting where available.
    float3 directQ = wrSecondaryDirect(q, qn, qng, eps, u, scene, instances, geomMeshes, meshes, materials, rng);
    float3 indirectQ = float3(0.0f);
    float3 skyDir = ptCosine(qn, rng.next(), rng.next());
    if (dot(skyDir, qng) > 0.0f) {
      WrHit h2 = wrTraceGiCutout(q + qng * eps, skyDir, 0.0f, u, scene, instances, geomMeshes, meshes, materials);
      if (!h2.hit) {
        indirectQ = wrSampleSky(skyDir, u, envTex, false, wrTracedHdrDiffuse(u) ? 0.0f : 3.0f);
      } else {
        float3 q2 = q + qng * eps + skyDir * h2.t;
        float3 qng2 = dot(h2.ng, skyDir) > 0.0f ? -h2.ng : h2.ng;
        float3 qn2 = dot(h2.ns, qng2) < 0.0f ? -h2.ns : h2.ns;
        if (dot(qn2, -skyDir) <= 0.0f) qn2 = qng2;
        device const WrMaterialGpu& m2 = materials[h2.material];
        float3 em2 = clay ? float3(0.0f) : m2.emissive.rgb;
        float3 b2 = clay ? float3(0.62f, 0.61f, 0.60f) : m2.meanAlbedo.rgb;
        float met2 = clay ? 0.0f : m2.meanAlbedo.w;
        float coat2;
        float3 fb2, dAlb2, sAlb2;
        wrBrdfParams(b2, clay ? 0.76f : m2.emissive.w, met2, clay ? 0.0f : m2.pbr.z, max(dot(qn2, -skyDir), 1e-4f), coat2, fb2, dAlb2, sAlb2);
        float4 c2 = wrSharcQuery(q2, qn2, qng2, h2.material, u, sharcResolved);
        if (c2.w > 0.5f) {
          indirectQ = em2 + dAlb2 * c2.rgb;
        } else if (!studioRig) {
          // Cold cell: trace its light instead of guessing. The old guess (0.48 x unoccluded sky irradiance) assumed
          // q2 sees open sky; in a closed interior that is ~200x too bright (Sponza gallery under a uniform sky), and
          // the cache fed it back to itself for hundreds of frames (bounce 11x Cycles at frame 4, 1.3x at 256).
          // Sun shadow ray + one cosine ray: sky on a miss, the cache (or emission only) on a hit. Cold path only.
          float eps2 = wrRayOffset(q2, h2.t);
          float3 e2 = wrSecondaryDirect(q2, qn2, qng2, eps2, u, scene, instances, geomMeshes, meshes, materials, rng);
          float3 d3 = ptCosine(qn2, rng.next(), rng.next());
          if (dot(d3, qng2) > 0.0f) {
            WrHit h3 = wrTraceGiCutout(q2 + qng2 * eps2, d3, 0.0f, u, scene, instances, geomMeshes, meshes, materials);
            if (!h3.hit) {
              e2 += wrSampleSky(d3, u, envTex, false, wrTracedHdrDiffuse(u) ? 0.0f : 3.0f);
            } else {
              float3 q3 = q2 + qng2 * eps2 + d3 * h3.t;
              float3 qng3 = dot(h3.ng, d3) > 0.0f ? -h3.ng : h3.ng;
              float3 qn3 = dot(h3.ns, qng3) < 0.0f ? -h3.ns : h3.ns;
              if (dot(qn3, -d3) <= 0.0f) qn3 = qng3;
              device const WrMaterialGpu& m3 = materials[h3.material];
              float4 c3 = wrSharcQuery(q3, qn3, qng3, h3.material, u, sharcResolved);
              if (!clay) e2 += m3.emissive.rgb;
              if (c3.w > 0.5f) e2 += (clay ? float3(0.62f, 0.61f, 0.60f) : m3.meanAlbedo.rgb * (1.0f - m3.meanAlbedo.w)) * c3.rgb;
            }
          }
          if (updateColdCache) wrSharcInsert(q2, qn2, qng2, h2.material, e2, u, sharcAccum);
          indirectQ = em2 + dAlb2 * e2;
        } else {
          indirectQ = em2;
        }
      }
    }
    totalIrradQ = directQ + indirectQ;
    if (updateColdCache) wrSharcInsert(q, qn, qng, h.material, totalIrradQ, u, sharcAccum);
  }

  float3 outRad = diffAlbedo * totalIrradQ;
  float3 r = reflect(rayDir, qn);
  if (dot(r, qng) > 0.0f) {
    float a2 = max(roughness * roughness, 2e-3f);
    a2 *= a2;
    float g1 = ptSmithG1(max(dot(qn, r), 1e-4f), a2);
    // Rough bounce lobes use the hemisphere average. The directional IBL contributes only below
    // the blend's roughness endpoint, so skip its texture fetch for rough surfaces.
    float3 specIn = totalIrradQ;
    if (roughness < 0.5f) {
      float visProxy = saturate(wrLum(totalIrradQ) / max(u.sky.x + 1.0f, 1e-4f));
      float wSurround = smoothstep(0.15f, 0.5f, roughness);
      specIn = mix(wrSampleSpecIbl(r, roughness, u, envTex) * visProxy, totalIrradQ, wSurround);
    }
    outRad += specAlbedo * g1 * specIn;
  }
  // Sheen at the bounce: same layering as wrReModulate, lit by the cached irradiance (so red cloth bleeds red).
  float3 sc = clay ? float3(0.0f) : m.sheen.rgb;
  if (wrMax3(sc) > 1e-4f) {
    float eV = wrSheenAlbedo(nv, clamp(m.sheen.w, 0.05f, 1.0f));
    outRad = outRad * (1.0f - wrMax3(sc) * eV) + sc * (eV * totalIrradQ);
  }
  return emissive + outRad;
}

kernel void wrTraceFloor(
    constant WrUniforms& u [[buffer(0)]],
    metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
    device const WrInstanceGpu* instances [[buffer(2)]],
    device const WrMeshGpu* meshes [[buffer(3)]],
    device const WrMaterialGpu* materials [[buffer(4)]],
    device const uint* floorTiles [[buffer(5)]],
    device const uint* geomMeshes [[buffer(6)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gMotion [[texture(1)]],
    texture2d<float, access::read> prevPosId [[texture(2)]],
    texture2d<float, access::read> diffHistPrev [[texture(3)]],
    texture2d<float, access::write> diffOut [[texture(4)]],
    uint2 lid [[thread_position_in_threadgroup]],
    uint2 tgid [[threadgroup_position_in_grid]]) {
  uint packedTile = floorTiles[tgid.x];
  uint2 gid = uint2(packedTile & 0xFFFFu, packedTile >> 16u) * 8u + lid;
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;
  float4 posId = gPosId.read(gid);
  if (wrUnpackKind(posId.w) != 3u) return;

  float3 p = posId.xyz;
  float3 up = float3(0.0f, 1.0f, 0.0f);
  float eps = wrRayOffset(p);

  float3 bmin = u.sceneMin.xyz, bmax = u.sceneMax.xyz;
  bool studioRig = (u.flags.w & 2u) != 0u;
  float modelH = max(bmax.y - u.background.w, 1e-3f);
  float diag = max(length(bmax - bmin), 1e-3f);
  float reach = studioRig ? max(modelH * 3.4f, diag * 1.5f) : max(modelH * 5.0f, diag * 2.0f);
  float2 dBox = max(max(bmin.xz - p.xz, p.xz - bmax.xz), float2(0.0f));
  float dBoxLen = length(dBox);
  if (dBoxLen > reach) {
    diffOut.write(float4(1.0f, 1.0f, 0.0f, 1.0f), gid);
    return;
  }
  float edgeFade = smoothstep(reach * 0.65f, reach, dBoxLen);

  float2 prevFloor = float2(1.0f);
  bool hasReproj = false;
  if (u.flags.y != 0u) {
    float2 prevUv = wrPrevTraceUv(gid, gMotion.read(gid).xy, u);
    if (all(prevUv >= 0.0f) && all(prevUv < 1.0f)) {
      uint2 prevPx = uint2(clamp(int2(prevUv * float2(u.size.xy)), int2(0), int2(u.size.xy) - 1));
      float4 pPosId = prevPosId.read(prevPx);
      if (wrUnpackKind(pPosId.w) == 3u && length(pPosId.xyz - p) < 0.08f * max(length(p - u.eye.xyz), 1e-3f)) {
        prevFloor = saturate(diffHistPrev.read(prevPx).rg);
        hasReproj = true;
      }
    }
  }
  bool coldFrame = (u.flags.y == 0u) || !hasReproj;
  bool nearModel = (max(dBox.x, dBox.y) < diag * 0.15f);
  if (!nearModel && !coldFrame && (((gid.x ^ gid.y ^ u.size.z) & 1u) != 0u)) {
    diffOut.write(float4(mix(prevFloor.r, 1.0f, edgeFade), mix(prevFloor.g, 1.0f, edgeFade), 1.0f, 0.5f), gid);
    return;
  }

  float3 origin = p + up * eps;
  float bn = rtptBlueNoise(gid, u.size.z);

  // Single-Intersector Floor Shadow Catcher: EXACTLY ONE wrShadow call site across sky + studio + sun rays (zero register spill, 2x faster floor!).
  // O(1) conservative AABB cull skips BVH traversal completely when a ray misses the model bounds!
  uint skySamples = coldFrame ? 4u : 1u;
  float diskE[4] = {0.0f, 0.0f, 0.0f, 0.0f};
  float sumE = 0.0f;
  uint lightSamples = 0u;
  if (studioRig) {
    float coneScale = u.sky.w / max(2.0f * (1.0f - u.sky.y), 1e-6f);
    for (int i = 0; i < 4; i++) {
      float w = u.studioLights[i].w * (i == 0 ? 0.807f : 1.0f);
      diskE[i] = w * rtptDiskLight(dot(u.studioLights[i].xyz, up), u.sky.w) * coneScale;
      sumE += diskE[i];
    }
    if (sumE > 1e-6f) lightSamples = coldFrame ? 4u : 1u;
  } else {
    lightSamples = coldFrame ? 2u : 1u;
  }

  float skySum = 0.0f;
  float lightNum = 0.0f, lightDen = 0.0f;
  float warmLightsVis = 1.0f;
  uint totalRays = skySamples + lightSamples;

  for (uint r = 0u; r < totalRays; r++) {
    bool isSky = (r < skySamples);
    uint s = isSky ? r : (r - skySamples);
    float3 rDir = float3(0.0f, 1.0f, 0.0f);
    bool activeRay = true;
    float rayW = 1.0f;
    float wRatio = 1.0f;

    if (isSky) {
      float2 rSky = wrR2(u.size.z * 4u + s, gid);
      float uRad = (float(s) + rSky.x) / float(skySamples);
      float uPhi = fract(rSky.y + float(s) / float(skySamples));
      rDir = ptCosine(up, uRad, uPhi);
    } else if (studioRig) {
      if (coldFrame) {
        if (diskE[s] <= 1e-6f) {
          activeRay = false;
        } else {
          float2 rD = wrR2(u.size.z * 4u + s + 16u, gid);
          rDir = ptAround(u.studioLights[s].xyz, 1.0f - rD.x * (1.0f - u.sky.y), 2.0f * kWrPi * fract(rD.y + float(s) * 0.25f));
          float c = dot(rDir, up);
          if (c > 0.0f) rayW = u.studioLights[s].w * (s == 0u ? 0.807f : 1.0f) * c;
          else activeRay = false;
        }
      } else {
        float pick = bn * sumE;
        int dIdx = 0;
        while (dIdx < 3 && pick >= diskE[dIdx]) { pick -= diskE[dIdx]; dIdx++; }
        float2 rD = wrR2(u.size.z * 2u + 16u, gid);
        rDir = ptAround(u.studioLights[dIdx].xyz, 1.0f - rD.x * (1.0f - u.sky.y), 2.0f * kWrPi * rD.y);
        float c = max(dot(rDir, up), 0.0f);
        float wExact = u.studioLights[dIdx].w * (dIdx == 0 ? 0.807f : 1.0f) * c;
        wRatio = wExact / max(diskE[dIdx], 1e-6f);
        if (c <= 0.0f) {
          warmLightsVis = clamp(prevFloor.r + (0.0f - prevFloor.r) * wRatio, -0.35f, 1.35f);
          activeRay = false;
        }
      }
    } else {
      float2 rSun = wrR2(u.size.z * 2u + 16u + s, gid);
      float u1 = (lightSamples > 1u) ? ((float(s) + rSun.x) * 0.5f) : rSun.x;
      float u2 = (lightSamples > 1u) ? fract(rSun.y + float(s) * 0.5f) : rSun.y;
      rDir = ptAround(u.sun.xyz, 1.0f - u1 * (1.0f - u.sky.y), 2.0f * kWrPi * u2);
      if (dot(rDir, up) <= 0.0f) {
        lightNum += 1.0f;
        activeRay = false;
      }
    }

    if (activeRay) {
      // Floor shadow catcher uses fast opaque BVH when studioRig is on, full alpha-mask shadow on outdoor foliage!
      float vis = rtptRayHitsBox(origin, rDir, bmin, bmax)
                      ? wrShadow(origin, rDir, 0.0f, u, scene, instances, geomMeshes, meshes, materials)
                      : 1.0f;
      if (isSky) {
        skySum += vis;
      } else if (studioRig) {
        if (coldFrame) {
          lightNum += rayW * vis;
          lightDen += rayW;
        } else {
          warmLightsVis = clamp(prevFloor.r + (vis - prevFloor.r) * wRatio, -0.35f, 1.35f);
        }
      } else {
        lightNum += vis;
      }
    }
  }

  float skyVis = skySum / float(skySamples);
  float lightsVis = 1.0f;
  if (studioRig) {
    if (sumE > 1e-6f) lightsVis = coldFrame ? (lightDen > 1e-6f ? saturate(lightNum / lightDen) : 1.0f) : warmLightsVis;
  } else {
    lightsVis = mix(1.0f, lightNum / max(float(lightSamples), 1.0f), 0.45f);
  }
  lightsVis = mix(lightsVis, 1.0f, edgeFade);
  skyVis = mix(skyVis, 1.0f, edgeFade);
  diffOut.write(float4(lightsVis, skyVis, 1.0f, 1.0f), gid);
}

// The checkerboard and the 2x2 subpixel offset together visit every primary pixel in eight frames.
inline uint wrGiCheckerPhase(uint frame) {
  return (frame ^ (frame >> 2u)) & 1u;
}

// Distribute four hemisphere strata across each 2x2 block. Each pixel visits all
// four in four frames. Scrambling per block keeps the pattern off silhouettes.
// flip != 0 picks the opposite quarter (a second ray in the same frame lands in a different quarter of the hemisphere).
inline float2 wrMovingGiSample(uint2 pixel, uint frame, uint flip = 0u) {
  uint2 block = pixel >> 1u;
  uint scramble = ptHash(block.x ^ ptHash(block.y) ^ ptHash(frame >> 2u));
  uint lane = (pixel.x & 1u) | ((pixel.y & 1u) << 1u);
  uint stratum = ((lane ^ scramble ^ frame) & 3u) ^ flip;
  return (float2(stratum & 1u, stratum >> 1u) + wrR2(frame + flip * 7919u, pixel)) * 0.5f;
}

// Adaptive moving rays: up to kWrAdaptiveGiRays on unsettled pixels (history shorter than kWrAdaptiveGiSettledLen
// or relative variance above kWrAdaptiveGiRelVar), half that at moderate variance, else one.
// Mode bits for ReSTIR GI on the moving view: 8192 run it, 16384 last frame's temporal reservoirs are valid.
constant uint kWrModeRestir = 8192u;
constant uint kWrModeRestirPrev = 16384u;
constant float kWrRestirMaxM = 20.0f;        // temporal history cap, in candidates
constant uint kWrRestirSpatialTaps = 5u;
constant float kWrRestirRadius = 24.0f;       // pixels
constant float kWrRestirMaxLum = 16.0f;       // firefly clamp on one pixel's estimate

#ifndef BM_WR_ADAPTIVE_RAYS
#define BM_WR_ADAPTIVE_RAYS 2u
#endif
#ifndef BM_WR_ADAPTIVE_RELVAR
#define BM_WR_ADAPTIVE_RELVAR 0.5f
#endif
constant uint kWrAdaptiveGiRays = BM_WR_ADAPTIVE_RAYS;
constant float kWrAdaptiveGiSettledLen = 6.0f;
constant float kWrAdaptiveGiRelVar = BM_WR_ADAPTIVE_RELVAR;

// PASS 4b-1: diffuse GI. Moving frames write trace-resolution lighting directly.
// Once still, the rotating checkerboard amortizes the same estimator over time.
kernel void wrTraceGi(
    constant WrUniforms& u [[buffer(0)]],
    metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
    device const WrInstanceGpu* instances [[buffer(2)]],
    device const WrMeshGpu* meshes [[buffer(3)]],
    device const WrMaterialGpu* materials [[buffer(4)]],
    device const WrSharcResolved* sharcResolved [[buffer(5)]],
    device WrSharcAccum* sharcAccum [[buffer(6)]],
    device const uint* geomMeshes [[buffer(7)]],
    device const uint* giOpaqueTiles [[buffer(8)]],
#if BM_RTPT_CORE_GI
    device const uint* giDispatch [[buffer(9)]],
#endif
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> diIn [[texture(2)]],
    texture2d<float, access::sample> envMips [[texture(3)]],
    texture2d<float, access::write> diffuseOut [[texture(4)]],
    texture2d<float, access::write> skyOut [[texture(5)]],
    texture2d<float, access::read_write> rawAcc [[texture(6)]],  // converge mode: per-pixel sum of raw GI, a = count
    texture2d<float, access::write> specOut [[texture(7)]],
    texture2d<float, access::read> gMotion [[texture(8)]],
    texture2d<float, access::read> momentsPrev [[texture(9)]],  // last frame's diffuse moments (adaptive rays)
    texture2d<float, access::read> hLenPrev [[texture(10)]],
    texture2d<float, access::write> rsCandPos [[texture(11)]],  // ReSTIR GI candidate: xyz hit point (or dir), w kind
    texture2d<float, access::write> rsCandAux [[texture(12)]],  // xy oct normal at the hit, z W, w M
    texture2d<float, access::write> rsCandL [[texture(13)]],    // rgb radiance leaving the hit toward the pixel
    uint2 tid [[thread_position_in_grid]],
    uint2 lid [[thread_position_in_threadgroup]],
    uint2 tgid [[threadgroup_position_in_grid]]) {
  const bool fullGi = u.size.w <= 1u;
  uint2 gid, dst;
  if (fullGi) {
    uint tile = giOpaqueTiles[tgid.x];
    gid = uint2(tile & 0xFFFFu, tile >> 16u) * 8u + lid;
    if (any(gid >= u.size.xy)) return;
    dst = gid;
  } else {
    uint phase = wrGiCheckerPhase(u.size.z);
#if BM_RTPT_CORE_GI
    uint lane = lid.y * 8u + lid.x;
    uint tileIndex = rtptCoreGiTileIndex(tgid.x, lane, true);
    if (tileIndex >= giDispatch[4]) return;
    RtptCoreGiLane work = rtptCoreGiLane(tgid.x, lane, giOpaqueTiles[tileIndex], true, phase);
    dst = uint2(work.qx, work.qy);
#else
    dst = uint2(tid.x * 2u + ((tid.y ^ phase) & 1u), tid.y);
#endif
    if (any(dst >= ((u.size.xy + 1u) >> 1u))) return;
    uint2 phaseOff = uint2(u.size.z & 1u, (u.size.z >> 1u) & 1u);
    gid = min(dst * 2u + phaseOff, u.size.xy - 1u);
  }
  float4 posId = gPosId.read(gid);
  if (wrUnpackKind(posId.w) != 1u) {
    // In full resolution the floor pass owns these pixels in diffuseOut.
    if (!fullGi) {
      diffuseOut.write(float4(0.0f, 0.0f, 0.0f, -1.0f), dst);
      skyOut.write(float4(0.0f), dst);
    }
    return;
  }
  if (fullGi) specOut.write(float4(0.0f, 0.0f, 0.0f, -1.0f), gid);

  float3 p = posId.xyz;
  float4 nPacked = gNorm.read(gid);
  float3 n = wrOctDecode(nPacked.xy);
  float3 ng = wrOctDecode(nPacked.zw);
  float metalness = wrUnpackMetal(posId.w);
  float eps = wrRayOffset(p);

  PtRng rng;
  rng.s = ptHash(ptHash(gid.x * 1973u + gid.y * 9277u) ^ (u.size.z * 26699u + 911u));
  uint cacheUpdateMask = (u.size.z < 10u) ? 1u : 3u;
  // Keep the cache insertion rate per screen area as the sampling density changes.
  if (fullGi) cacheUpdateMask = (u.flags.y == 0u) ? 3u : (cacheUpdateMask << 3u) | 7u;
  bool doCacheUpdate = (ptHash(rng.s ^ 0x9E3779B9u) & cacheUpdateMask) == 0u;

  float3 bounceRgb = float3(0.0f);
  float3 visibleSky = float3(0.0f);
  float skyVis = 0.0f;
  const bool tracedHdr = wrTracedHdrDiffuse(u);
  const bool showBounce = (u.flags.w & 64u) == 0u;
  // Physical HDR also uses this incoming light as a reflection fallback for broad metallic lobes.
  const bool sampleSurroundings = tracedHdr || metalness < 0.98f;
  // Variance-driven ray count (EA GIBS): while moving, a pixel whose history is short or whose light is still noisy
  // traces extra rays; a settled pixel traces one. Read from last frame's history at the reprojected position.
  uint nRays = 1u;
  if (fullGi && kWrAdaptiveGiRays > 1u) {
    nRays = kWrAdaptiveGiRays;
    if (u.flags.y != 0u) {
      float2 prevUv = wrPrevTraceUv(gid, gMotion.read(gid).xy, u);
      if (all(prevUv >= 0.0f) && all(prevUv < 1.0f)) {
        uint2 pp = min(uint2(prevUv * float2(u.size.xy)), u.size.xy - 1u);
        float hl = hLenPrev.read(pp).x;
        float2 m = momentsPrev.read(pp).xy;
        float relVar = max(m.y - m.x * m.x, 0.0f) / max(m.x * m.x, 1e-6f);
        if (hl >= kWrAdaptiveGiSettledLen && relVar < kWrAdaptiveGiRelVar) nRays = 1u;
        else if (hl >= kWrAdaptiveGiSettledLen && relVar < 4.0f * kWrAdaptiveGiRelVar) nRays = max(kWrAdaptiveGiRays / 2u, 1u);
      }
    }
  }
  const bool restir = fullGi && tracedHdr && (u.flags.w & kWrModeRestir) != 0u;
  // A candidate that leaves below the surface still counts (M = 1) with zero contribution: dropping it would skew
  // every reservoir toward the rays that found light.
  float4 cPos = float4(0.0f, 0.0f, 0.0f, -1.0f), cAux = float4(0.0f, 0.0f, 0.0f, 1.0f), cL = float4(0.0f);
  for (uint r = 0u; r < nRays; r++) {
    float2 rGi = fullGi ? wrMovingGiSample(gid, u.size.z) : wrR2(u.size.z * 4u, dst);
    if (r > 0u) rGi = fullGi ? wrMovingGiSample(gid, u.size.z, 3u) : fract(rGi + float2(rng.next(), rng.next()));
    float3 giDir = ptCosine(n, rGi.x, rGi.y);
    if (dot(giDir, ng) <= 0.0f) continue;
    WrHit gh = wrTraceGiCutout(p + ng * eps, giDir, 0.0f, u, scene, instances, geomMeshes, meshes, materials);
    float3 Ls = float3(0.0f);
    if (!gh.hit) {
      skyVis += 1.0f;
      if (tracedHdr) { Ls = wrSampleSky(giDir, u, envMips, false); visibleSky += Ls; }
    } else if (sampleSurroundings && (!tracedHdr || showBounce)) {
      Ls = min(wrShadeBounceHit(gh, p + ng * eps, giDir, u, scene, instances, geomMeshes, meshes,
                                materials, sharcResolved, sharcAccum, envMips, rng, doCacheUpdate && r == 0u, false), float3(8.0f));
      bounceRgb += Ls;
    }
    if (restir && r == 0u) {
      // One candidate: W = 1 / cosine pdf (solid angle), M = 1.
      float cosT = max(dot(n, giDir), 1e-4f);
      if (!gh.hit) {
        cPos = float4(giDir, 1.0f);
      } else {
        float3 hng = dot(gh.ng, giDir) > 0.0f ? -gh.ng : gh.ng;
        cPos = float4(p + ng * eps + giDir * gh.t, 0.0f);
        cAux.xy = wrOctEncode(hng);
      }
      cAux.z = kPtPi / cosT;
      cAux.w = 1.0f;
      cL = float4(Ls, 0.0f);
    }
  }
  if (restir) {
    rsCandPos.write(cPos, gid);
    rsCandAux.write(cAux, gid);
    rsCandL.write(cL, gid);
  }
  {
    float inv = 1.0f / float(nRays);
    skyVis *= inv; visibleSky *= inv; bounceRgb *= inv;
  }
  if (doCacheUpdate && sampleSurroundings) {
    float4 di = diIn.read(gid);
    float dirScalar = di.r * saturate(di.a);
    bool studioRig = (u.flags.w & 2u) != 0u;
    bool clay = (u.flags.w & 1u) != 0u;
    float3 dirIrrad = studioRig ? float3(dirScalar)
                                : ((clay ? float3(1.0f, 0.99f, 0.97f) : wrSunTint(u, float3(1.0f, 0.96f, 0.89f))) * dirScalar);
    float3 iblIrrad = tracedHdr ? visibleSky : wrSampleDiffuseIbl(n, u, envMips) * skyVis;
    wrSharcInsert(p, n, ng, wrUnpackMat(posId.w), dirIrrad + iblIrrad + bounceRgb, u, sharcAccum);
  }
  float3 diffuse = tracedHdr && u.params.w != 4u ? visibleSky + bounceRgb : bounceRgb;
  diffuseOut.write(float4(min(diffuse, float3(65504.0f)), skyVis), dst);
  // Converge mode (export): every traced pixel also adds its own unfiltered sample to a per-pixel running sum.
  // Shading fades the filtered GI into this mean, so a long still render ends on unfiltered light. Samples are
  // weighted by frame number: the first frames run while the cache is still filling, so a closed room starts
  // dark, and equal weights would keep that warm-up in the mean for hundreds of frames.
  if (u.outSize.w != 0u && u.size.w > 1u) {
    float w = float(u.size.w);
    rawAcc.write(rawAcc.read(gid) + float4(diffuse * w, w), gid);
  }
  skyOut.write(float4(tracedHdr && u.params.w != 4u ? min(visibleSky, float3(65504.0f)) : float3(0.0f), 0.0f), dst);
}

// PASS 4b-2a: Zero-RT Tight Crevice-Preserving Bilateral Upsample + Specular Sentinel Init (~0.35 ms!).
kernel void wrUpsampleGi(
    constant WrUniforms& u [[buffer(0)]],
    device const uint* opaqueTiles [[buffer(1)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> giQuarterIn [[texture(2)]],
    texture2d<float, access::write> diffOut [[texture(3)]],
    texture2d<float, access::write> specOut [[texture(4)]],
    texture2d<float, access::read> giSkyQIn [[texture(5)]],
    texture2d<float, access::write> skyOut [[texture(6)]],
    uint2 lid [[thread_position_in_threadgroup]],
    uint2 tgid [[threadgroup_position_in_grid]]) {
  uint packedTile = opaqueTiles[tgid.x];
  uint2 gid = uint2(packedTile & 0xFFFFu, packedTile >> 16u) * 8u + lid;
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;

  float4 posId = gPosId.read(gid);
  if (wrUnpackKind(posId.w) != 1u) return;

  float3 p = posId.xyz;
  uint matId = wrUnpackMat(posId.w);
  float4 nPacked = gNorm.read(gid);
  float3 n = wrOctDecode(nPacked.xy);
  float3 ng = wrOctDecode(nPacked.zw);
  float footprint = max(wrSurfaceFootprint(p, u), 1e-5f);

  float3 bounceRgb = float3(0.0f);
  float skyVis = wrTracedHdrDiffuse(u) ? 0.0f : 0.35f;
  float3 skyRgb = float3(0.0f);
  {
    int2 qSize = int2((u.size.xy + 1u) >> 1u);
    int2 qCenter = int2(gid >> 1u);
    uint2 phaseOff = uint2(u.size.z & 1u, (u.size.z >> 1u) & 1u);
    bool checker = (u.flags.y != 0u);
    float3 bSum = float3(0.0f), kSum = float3(0.0f), bestSky = float3(0.0f);
    float sSum = 0.0f;
    float wSum = 0.0f;
    float4 bestTap = float4(0.0f, 0.0f, 0.0f, 0.35f);
    float bestScore = -1.0f;
    float sigmaPlane = 1.5f * footprint;
    for (int dy = -1; dy <= 1; dy++) {
      for (int dx = -1; dx <= 1; dx++) {
        int2 qpx = qCenter + int2(dx, dy);
        if (qpx.x < 0 || qpx.y < 0 || qpx.x >= qSize.x || qpx.y >= qSize.y) continue;
        if (checker && (((uint(qpx.x) ^ uint(qpx.y) ^ wrGiCheckerPhase(u.size.z)) & 1u) != 0u)) continue;
        uint2 srcGid = min(uint2(qpx) * 2u + phaseOff, u.size.xy - 1u);
        float4 sPos = gPosId.read(srcGid);
        if (wrUnpackKind(sPos.w) != 1u) continue;
        float4 giTap = giQuarterIn.read(uint2(qpx));
        if (giTap.a < -0.5f) continue;
        float4 snPacked = gNorm.read(srcGid);
        float3 sn = wrOctDecode(snPacked.xy);
        float3 sng = wrOctDecode(snPacked.zw);
        float geoDot = dot(ng, sng);
        float3 delta = sPos.xyz - p;
        float pDist = max(abs(dot(delta, ng)), abs(dot(delta, sng)));
        if (geoDot <= 0.65f || pDist >= 3.0f * sigmaPlane) continue;
        float dxp = float(int(srcGid.x) - int(gid.x));
        float dyp = float(int(srcGid.y) - int(gid.y));
        float nd = max(dot(n, sn), 0.0f);
        float ws = exp(-0.18f * (dxp * dxp + dyp * dyp));
        float wn = pow(nd, 28.0f) * pow(geoDot, 8.0f);
        float wz = exp(-pDist / sigmaPlane);
        float wm = (wrUnpackMat(sPos.w) == matId) ? 1.0f : 0.2f;
        float w = ws * wn * wz * wm;
        float3 skyTap = giSkyQIn.read(uint2(qpx)).rgb;
        bSum += giTap.rgb * w;
        kSum += skyTap * w;
        sSum += giTap.a * w;
        wSum += w;
        float score = nd * geoDot * wz * wm * ws;
        if (score > bestScore && nd > 0.35f) { bestScore = score; bestTap = giTap; bestSky = skyTap; }
      }
    }
    if (wSum > 1e-4f) {
      bounceRgb = bSum / wSum;
      skyRgb = kSum / wSum;
      skyVis = saturate(sSum / wSum);
    } else if (bestScore > 0.0f) {
      bounceRgb = bestTap.rgb;
      skyRgb = bestSky;
      skyVis = saturate(bestTap.a);
    }
  }
  diffOut.write(float4(bounceRgb, skyVis), gid);
  skyOut.write(float4(skyRgb, 0.0f), gid);
  specOut.write(float4(0.0f, 0.0f, 0.0f, -1.0f), gid);
}

// PASS 4b-2b: Indirect Tile-Compacted Mirror / Clearcoat / Polished-Metal RT Specular (with real hitDist!).
kernel void wrTraceSpec(
    constant WrUniforms& u [[buffer(0)]],
    metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
    device const WrInstanceGpu* instances [[buffer(2)]],
    device const WrMeshGpu* meshes [[buffer(3)]],
    device const WrMaterialGpu* materials [[buffer(4)]],
    device const WrSharcResolved* sharcResolved [[buffer(5)]],
    device WrSharcAccum* sharcAccum [[buffer(6)]],
    device const uint* specTiles [[buffer(7)]],
    device const uint* geomMeshes [[buffer(8)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> gMat [[texture(2)]],
    texture2d<float, access::sample> envMips [[texture(3)]],
    texture2d<float, access::write> specOut [[texture(4)]],
    uint2 lid [[thread_position_in_threadgroup]],
    uint2 tgid [[threadgroup_position_in_grid]]) {
  uint packedTile = specTiles[tgid.x];
  uint2 gid = uint2(packedTile & 0xFFFFu, packedTile >> 16u) * 8u + lid;
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;

  float4 posId = gPosId.read(gid);
  if (wrUnpackKind(posId.w) != 1u) return;

  float roughness = gMat.read(gid).a;
  float metalness = wrUnpackMetal(posId.w);
  float clearcoat = wrUnpackCoat(posId.w);
  const bool tracedHdr = wrTracedHdrDiffuse(u);
  if (!(wrSpecTraceWeight(roughness, metalness, clearcoat, tracedHdr, u.outSize.w != 0u) > 0.0f)) return;
  // Clear coat (> 0.35): specFilt holds the coat lobe (dielectric layer at clearcoatRoughness); the base lobe under it
  // is shaded from the pre-filtered IBL in wrReModulate. Otherwise specFilt holds the base lobe.
  const bool coatLobe = (clearcoat > 0.35f);
  float effRough = coatLobe ? wrCoatRoughness(materials[wrUnpackMat(posId.w)]) : roughness;

  float3 p = posId.xyz;
  float4 nPacked = gNorm.read(gid);
  float3 n = wrOctDecode(nPacked.xy);
  float3 ng = wrOctDecode(nPacked.zw);
  float3 v = normalize(u.eye.xyz - p);
  float eps = wrRayOffset(p);
  float diag = max(length(u.sceneMax.xyz - u.sceneMin.xyz), 1e-3f);

  PtRng rng;
  rng.s = ptHash(ptHash(gid.x * 1973u + gid.y * 9277u) ^ (u.size.z * 26699u + 911u));
  float2 rSpec = wrR2(u.size.z * 3u + 1u, gid);
  bool coldSpec = (u.flags.y == 0u) && (effRough > 0.08f || metalness > 0.25f);
  uint nS = coldSpec ? 2u : 1u;
  float3 demodSpec = float3(0.0f);
  float hitDist = diag * 2.0f;
  for (uint s = 0u; s < nS; s++) {
    float2 rs = (s == 0u) ? rSpec : fract(rSpec + float2(0.5f, 0.5f));
    float gW = 0.0f;
    float3 reflDir = wrSampleGgxVndf(n, v, effRough, rs.x, rs.y, gW);
    if (gW > 0.0f && dot(reflDir, ng) > 0.0f) {
      WrHit rh = wrTraceGiCutout(p + ng * eps, reflDir, 0.0f, u, scene, instances, geomMeshes, meshes, materials, 0x07u);
      if (!rh.hit) {
        if (tracedHdr) {
          // GGX already samples the lobe. Read radiance in the direction that passed the visibility test.
          demodSpec += gW * wrSampleSky(reflDir, u, envMips, false);
        } else {
          float3 evalR = normalize(mix(reflect(-v, n), reflDir, saturate(effRough * 2.5f)));
          demodSpec += gW * wrSampleSpecIbl(evalR, effRough, u, envMips);
        }
      } else {
        hitDist = min(hitDist, clamp(rh.t, diag * 1e-3f, diag * 2.0f));
        device const WrMaterialGpu& hm0 = materials[rh.material];
        uint hmFlags0 = as_type<uint>(hm0.attenuation.w);
        if ((hmFlags0 & 1024u) != 0u) {
          // Dielectric hit in glossy reflection (glass/water/ice reflected in studio tabletop):
          // trace crisp Fresnel reflection + multi-bounce refraction instead of opaque shading!
          float3 rOrg = p + ng * eps;
          float3 rDir = reflDir;
          float3 rThr = float3(1.0f);
          float3 rRad = float3(0.0f);
          float3 rAbs = float3(0.0f);
          float rIorCur = 1.0f;
          bool rStudio = (u.flags.w & 2u) != 0u;
          WrHit curH = rh;
          bool haveHit = true;
          for (uint step = 0u; step < 12u; step++) {
            if (!haveHit) {
              curH = wrTraceGiCutout(rOrg, rDir, 0.0f, u, scene, instances, geomMeshes, meshes, materials, 0x07u);
              if (curH.hit && any(rAbs > 0.0f)) rThr *= exp(-rAbs * curH.t);
            }
            haveHit = false;
            if (!curH.hit) {
              rRad += rThr * (rStudio ? float3(u.sky.x + wrDiskSpecAnalytical(rDir, max(effRough, 0.04f), u))
                                      : wrSampleSpecIbl(rDir, effRough * 0.5f, u, envMips));
              break;
            }
            float3 hp = rOrg + rDir * curH.t;
            device const WrMaterialGpu& m = materials[curH.material];
            uint mf = as_type<uint>(m.attenuation.w);
            if ((mf & 1024u) != 0u) {
              bool thinG = (mf & 2048u) != 0u;
              bool entering = dot(rDir, curH.ng) < 0.0f;
              float3 gn = entering ? curH.ns : -curH.ns;
              if (dot(rDir, gn) >= 0.0f) gn = entering ? curH.ng : -curH.ng;
              float mIor = max(m.glass.y, 1.0f);
              float n2 = thinG ? mIor : (entering ? mIor : 1.0f);
              float eta = thinG ? (1.0f / mIor) : (rIorCur / max(n2, 1.0f));
              float f = ptFresnel(saturate(-dot(rDir, gn)), eta);
              if (step == 0u && f < 0.999f) {
                float3 specR = reflect(rDir, gn);
                rRad += rThr * f * (rStudio ? float3(u.sky.x + wrDiskSpecAnalytical(specR, max(effRough, 0.04f), u))
                                            : wrSampleSpecIbl(specR, effRough * 0.5f, u, envMips));
                rThr *= (1.0f - f) * mix(float3(1.0f), max(m.baseColor.rgb, float3(0.25f)), 1.0f - m.glass.x);
                if (!thinG) {
                  float3 td = refract(rDir, gn, eta);
                  rDir = dot(td, td) > 1e-6f ? normalize(td) : specR;
                  rIorCur = entering ? mIor : 1.0f;
                  rAbs = entering ? m.attenuation.rgb : float3(0.0f);
                }
              } else if (f >= 0.999f || rng.next() < f) {
                rDir = reflect(rDir, gn);
              } else {
                if (!thinG) {
                  float3 td = refract(rDir, gn, eta);
                  if (dot(td, td) > 1e-6f) {
                    rDir = normalize(td);
                    rIorCur = entering ? mIor : 1.0f;
                    rAbs = entering ? m.attenuation.rgb : float3(0.0f);
                  } else {
                    rDir = reflect(rDir, gn);
                  }
                }
              }
              rOrg = wrSpawnRay(hp, curH.ng, rDir, curH.t);
              if (step == 11u) {
                rRad += rThr * (rStudio ? u.background.rgb * 0.85f : wrSampleSky(rDir, u, envMips, false, 2.0f) * 0.85f);
              }
            } else {
              float3 qng = dot(curH.ng, rDir) > 0.0f ? -curH.ng : curH.ng;
              float3 qn = dot(curH.ns, qng) < 0.0f ? -curH.ns : curH.ns;
              if (dot(qn, -rDir) <= 0.0f) qn = qng;
              float4 c = wrSharcQuery(hp, qn, qng, curH.material, u, sharcResolved);
              float3 irrad = (c.w > 0.5f) ? c.rgb : wrSampleDiffuseIbl(qn, u, envMips);
              float3 base = m.meanAlbedo.rgb;
              rRad += rThr * (m.emissive.rgb + base * (1.0f - m.meanAlbedo.w) * irrad);
              break;
            }
          }
          demodSpec += gW * rRad;
        } else {
          bool sharpTex = (effRough < 0.16f);
          demodSpec += gW * wrShadeBounceHit(rh, p + ng * eps, reflDir, u, scene, instances, geomMeshes, meshes, materials, sharcResolved, sharcAccum, envMips, rng, false, sharpTex);
        }
      }
    }
  }
  demodSpec /= float(nS);
  specOut.write(float4(min(demodSpec, float3(12.0f)), hitDist), gid);
}

// PASS 4c: Single-Intersector Zero-Spill Dual-Domain-SHaRC Volume & Architectural Glass RT!
// - EXACTLY ONE closest-hit intersector loop (zero nested wrShadeBounceHit/wrTrace -> max Apple GPU occupancy!).
// - AABB sky/floor cull skips open bounce-0 reflections with 0 BVH rays; occluded reflections reuse the same loop!
// - Disjoint Dual-Domain SHaRC (domain=1u) keeps watch dials, car interiors & windows behind glass 100% isolated
//   from sunlit exterior domain=0 cells while delivering 5x-10x faster interactive glass!
kernel void wrTraceGlass(
    constant WrUniforms& u [[buffer(0)]],
    metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
    device const WrInstanceGpu* instances [[buffer(2)]],
    device const WrMeshGpu* meshes [[buffer(3)]],
    device const WrMaterialGpu* materials [[buffer(4)]],
    device const WrSharcResolved* sharcResolved [[buffer(5)]],
    device WrSharcAccum* sharcAccum [[buffer(6)]],
    device const uint* glassTiles [[buffer(7)]],
    device const uint* geomMeshes [[buffer(8)]],
#if BM_RTPT_GLASS_PACK
    device const uint* glassArgs [[buffer(9)]],
#endif
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::sample> envTex [[texture(2)]],
    texture2d<float, access::write> specOut [[texture(3)]],
    uint2 lid [[thread_position_in_threadgroup]],
    uint2 tgid [[threadgroup_position_in_grid]]) {
#if BM_RTPT_GLASS_PACK
  const uint item = tgid.x * BM_RTPT_GLASS_GROUP + lid.y * 8u + lid.x;
  if (item >= glassArgs[3]) return;
  const uint packedPixel = glassTiles[item];
  uint2 gid = uint2(rtptGlassPixelX(packedPixel), rtptGlassPixelY(packedPixel));
#else
  uint packedTile = glassTiles[tgid.x];
  uint2 gid = uint2(packedTile & 0xFFFFu, packedTile >> 16u) * 8u + lid;
#endif
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;
  float4 gPos = gPosId.read(gid);
  if (wrUnpackKind(gPos.w) != 2u) return;

  float2 sub = float2(0.5f) - u.jitter.xy;
  float sx = (float(gid.x) + sub.x) / float(u.size.x) * 2.0f - 1.0f;
  float sy = 1.0f - (float(gid.y) + sub.y) / float(u.size.y) * 2.0f;
  float3 baseOrigin = u.eye.xyz;
  float3 baseDir = normalize(u.forward.xyz + u.right.xyz * (sx * u.eye.w * u.right.w) + u.up.xyz * (sy * u.eye.w));

  uint matId0 = wrUnpackMat(gPos.w);
  device const WrMaterialGpu& gm0 = materials[matId0];
  uint gmFlags0 = as_type<uint>(gm0.attenuation.w);
  bool startThinGlass = (gmFlags0 & 2048u) != 0u;
  float4 np0 = gNorm.read(gid);
  float3 gN0 = wrOctDecode(np0.xy);
  float3 gNg0 = wrOctDecode(np0.zw);
  bool studioRig = (u.flags.w & 2u) != 0u;
  bool floorOn = (u.flags.w & 4u) != 0u;
  bool clay = (u.flags.w & 1u) != 0u;

  uint glassSamples = (u.flags.y == 0u) ? 2u : 1u;
  uint maxSteps = startThinGlass ? 8u : ((u.size.w > 1u) ? 33u : 24u);
  float fireflyMax = (u.size.w <= 2u) ? 10.0f : 18.0f;
  float3 glassAccum = float3(0.0f);

  for (uint gs = 0u; gs < glassSamples; gs++) {
    PtRng rng;
    rng.s = ptHash(ptHash(gid.x * 2971u + gid.y * 6553u) ^ ((u.size.z * 2u + gs) * 0x9E3779B9u + 313u));

    float3 origin = baseOrigin, dir = baseDir;
    float3 throughput = float3(1.0f), radiance = float3(0.0f), absorb = float3(0.0f);
    // 4-slot nested dielectric medium stack: tracks true n1 -> n2 IOR & Beer-Lambert sigma_a
    // across glass (1.52) -> water (1.333) -> air bubble (1.0) / ice (1.31) boundaries!
    float iorStack[4] = {1.0f, 1.0f, 1.0f, 1.0f};
    float3 absorbStack[4] = {float3(0.0f), float3(0.0f), float3(0.0f), float3(0.0f)};
    uint matStack[4] = {0xFFFFFFFFu, 0xFFFFFFFFu, 0xFFFFFFFFu, 0xFFFFFFFFu};
    int stackTop = 0;

    bool passedOnly = true;
    bool bounced = false;
    bool passedGlassAfterBounce = false;
    bool isReflRay = false;
    uint rayBounce = 1u;

    bool hasPendingRefl = false;
    float3 pendOrigin = float3(0.0f), pendDir = float3(0.0f);
    float pendWeight = 0.0f;

    bool sharcWritePending = false;
    uint sharcWriteDomain = 0u, sharcWriteMaterial = 0u;
    float3 sharcWritePos = float3(0.0f), sharcWriteNorm = float3(0.0f);
    float3 sharcWriteGeomNorm = float3(0.0f), sharcWriteDirect = float3(0.0f);
    float3 sharcWriteDiffW = float3(0.0f), sharcWriteSpecW = float3(0.0f), sharcWriteReflDir = float3(0.0f);
    float sharcWriteRough = 0.25f;

    // Bounce 0: Reuse rasterized front glass hit directly (0 primary RT rays!).
    {
      float3 hp = gPos.xyz;
      float3 gn = gN0, gng = gNg0;
      if (dot(dir, gn) >= 0.0f) gn = gng;
      if (dot(dir, gn) >= 0.0f) gn = -dir;
      float ior = max(gm0.glass.y, 1.0f);
      float eta = 1.0f / ior;
      float f = ptFresnel(saturate(-dot(dir, gn)), eta);
      float3 sigmaA = gm0.attenuation.rgb;

      if (f < 0.999f) {
        float3 rDir = reflect(dir, gn);
        float3 rOrigin = wrSpawnRay(hp, gng, rDir);
        if (!rtptRayHitsBox(rOrigin, rDir, u.sceneMin.xyz, u.sceneMax.xyz)) {
          float rtf = (floorOn && rDir.y < -1e-6f) ? (u.background.w - rOrigin.y) / rDir.y : -1.0f;
          float3 reflCol = (rtf > 1e-3f && studioRig)
                               ? (u.background.rgb * 0.58f)
                               : (studioRig ? float3(u.sky.x + wrDiskSpecAnalytical(rDir, 0.02f, u))
                                            : wrSampleSky(rDir, u, envTex, true, 0.0f));
          radiance += f * reflCol;
        } else if (f > 0.003f) {
          hasPendingRefl = true;
          pendOrigin = rOrigin;
          pendDir = rDir;
          pendWeight = f;
        }
        float3 tint = mix(float3(1.0f), max(gm0.baseColor.rgb, float3(0.25f)), 1.0f - gm0.glass.x);
        throughput = float3(1.0f - f) * tint;
        if (!startThinGlass) {
          float3 td = refract(dir, gn, eta);
          if (dot(td, td) > 1e-6f) {
            dir = normalize(td);
            stackTop = 1;
            iorStack[1] = ior;
            absorbStack[1] = sigmaA;
            matStack[1] = matId0;
            absorb = sigmaA;
          }
        }
        origin = wrSpawnRay(hp, gng, dir);
      } else {
        dir = reflect(dir, gn);
        origin = wrSpawnRay(hp, gng, dir);
        passedOnly = false;
        isReflRay = true;
      }
    }

    for (uint step = 0u; step < maxSteps; step++) {
      uint traceMask = startThinGlass ? (isReflRay ? 0x03u : 0x07u) : 0x07u;
#if BM_RTPT_GLASS_DEFER
      const WrRayCandidate rawHit = wrClosestHit(origin, dir, 0.0f, u, scene, instances, geomMeshes, meshes, materials, traceMask);
      WrHit h; h.hit = rawHit.hit; h.t = rawHit.t; h.material = rawHit.material;
#else
      WrHit h = wrTraceGiCutout(origin, dir, 0.0f, u, scene, instances, geomMeshes, meshes, materials, traceMask);
#endif
      if (h.hit && any(absorb > 0.0f)) throughput *= exp(-absorb * h.t);

      bool rayDone = false;
      float3 bounceResult = float3(0.0f);

      float tf = (!bounced && floorOn && dir.y < -1e-6f) ? (u.background.w - origin.y) / dir.y : -1.0f;
      if (tf > 1e-3f && (!h.hit || tf < h.t)) {
        radiance += throughput * (studioRig ? (u.background.rgb * 0.58f) : (wrSampleSky(dir, u, envTex, false, 0.0f) * 0.72f));
        rayDone = true;
      } else if (!h.hit) {
        if (sharcWritePending) {
          bounceResult = throughput * wrSampleSky(dir, u, envTex, passedGlassAfterBounce, passedGlassAfterBounce ? 0.0f : 3.0f);
        } else if (passedOnly && studioRig) {
          radiance += throughput * u.background.rgb;
        } else if (studioRig) {
          radiance += throughput * float3(u.sky.x + wrDiskSpecAnalytical(dir, 0.02f, u));
        } else {
          radiance += throughput * wrSampleSky(dir, u, envTex, true, 0.0f);
        }
        rayDone = true;
      } else {
        float3 hp = origin + dir * h.t;
        device const WrMaterialGpu& m = materials[h.material];
        uint mFlags = as_type<uint>(m.attenuation.w);
#if BM_RTPT_GLASS_DEFER
        h = wrFetchHit(dir, rawHit, instances, meshes);
#endif
        if ((mFlags & 1024u) != 0u) {
          bool thinGlass = (mFlags & 2048u) != 0u;
          bool entering = dot(dir, h.ng) < 0.0f;
          float3 gn = entering ? h.ns : -h.ns;
          if (dot(dir, gn) >= 0.0f) gn = entering ? h.ng : -h.ng;
          float mIor = max(m.glass.y, 1.0f);
          float n1 = thinGlass ? 1.0f : iorStack[stackTop];
          float n2 = 1.0f;
          int exitFound = -1;
          if (thinGlass) {
            n2 = mIor;
          } else if (entering) {
            n2 = mIor;
          } else {
            for (int si = stackTop; si >= 1; si--) {
              if (matStack[si] == h.material) {
                exitFound = si;
                break;
              }
            }
            if (exitFound == stackTop && stackTop > 0) {
              n2 = iorStack[stackTop - 1];
            } else if (exitFound > 0) {
              n2 = iorStack[stackTop];
            } else if (stackTop > 0) {
              // Backface of an unclosed dielectric sheet while inside a volume: stay in current medium.
              n2 = n1;
            } else {
              n2 = 1.0f;
            }
          }
          float eta = thinGlass ? (1.0f / mIor) : (n1 / max(n2, 1.0f));
          float f = ptFresnel(saturate(-dot(dir, gn)), eta);
          bool didTransmit = false;

          if (bounced) {
            passedGlassAfterBounce = true;
            if (f >= 0.999f && !thinGlass) {
              dir = reflect(dir, gn);
            } else {
              throughput *= (1.0f - f);
              if (!thinGlass) {
                float3 td = refract(dir, gn, eta);
                if (dot(td, td) > 1e-6f) {
                  dir = normalize(td);
                  didTransmit = true;
                } else {
                  dir = reflect(dir, gn);
                }
              }
            }
          } else if (f >= 0.999f || rng.next() < f) {
            dir = reflect(dir, gn);
            passedOnly = false;
          } else {
            if (!thinGlass) {
              float3 td = refract(dir, gn, eta);
              if (dot(td, td) > 1e-6f) {
                dir = normalize(td);
                didTransmit = true;
              } else {
                dir = reflect(dir, gn);
                passedOnly = false;
              }
            }
          }
          origin = wrSpawnRay(hp, h.ng, dir, h.t);
          if (didTransmit && !thinGlass) {
            if (entering) {
              if (stackTop < 3) {
                stackTop++;
                iorStack[stackTop] = mIor;
                absorbStack[stackTop] = m.attenuation.rgb;
                matStack[stackTop] = h.material;
              } else {
                iorStack[3] = mIor;
                absorbStack[3] = m.attenuation.rgb;
                matStack[3] = h.material;
              }
            } else if (exitFound > 0) {
              for (int si = exitFound; si < stackTop; si++) {
                iorStack[si] = iorStack[si + 1];
                absorbStack[si] = absorbStack[si + 1];
                matStack[si] = matStack[si + 1];
              }
              stackTop = max(stackTop - 1, 0);
            } else if (stackTop > 0) {
              stackTop--;
            }
            absorb = absorbStack[stackTop];
          }
          rayBounce++;
        } else {
          // Opaque surface hit (textured watch dial, car interior, room behind window, or reflected building)!
          float3 qng = dot(h.ng, dir) > 0.0f ? -h.ng : h.ng;
          float3 qn = dot(h.ns, qng) < 0.0f ? -h.ns : h.ns;
          if (dot(qn, -dir) <= 0.0f) qn = qng;
          float3 base, emissive;
          float roughness, metalness, clearcoat;
          if (!bounced && !startThinGlass) {
            wrEvalMaterial(m, h.uv, 1.0f, clay, base, roughness, metalness, clearcoat, emissive);
          } else if (!bounced) {
            wrEvalMaterial(m, h.uv, 1.5f, clay, base, roughness, metalness, clearcoat, emissive);
          } else {
            base = clay ? float3(0.62f, 0.61f, 0.60f) : m.meanAlbedo.rgb;
            emissive = clay ? float3(0.0f) : m.emissive.rgb;
            roughness = clay ? 0.76f : m.emissive.w;
            metalness = clay ? 0.0f : m.meanAlbedo.w;
            clearcoat = clay ? 0.0f : m.pbr.z;
          }
          float nv = max(dot(qn, -dir), 1e-4f);
          float coat;
          float3 fb, diffAlbedo, specAlbedo;
          wrBrdfParams(base, roughness, metalness, clearcoat, nv, coat, fb, diffAlbedo, specAlbedo);
          const float coatRough = wrCoatRoughness(m);

          uint domain = isReflRay ? 0u : 1u;
          if (bounced) {
            float4 c2 = wrSharcQuery(hp, qn, qng, h.material, u, sharcResolved, domain);
            float3 irrad2 = (c2.w > 0.5f)
                                ? c2.rgb
                                : (wrSecondaryDirect(hp, qn, qng, wrRayOffset(hp, h.t), u, scene, instances, geomMeshes, meshes, materials, rng) +
                                   wrSampleDiffuseIbl(qn, u, envTex) * 0.15f);
            bounceResult = throughput * (emissive + diffAlbedo * irrad2);
            rayDone = true;
          } else {
            float4 cached = wrSharcQuery(hp, qn, qng, h.material, u, sharcResolved, domain);
            bool refresh = (rng.next() < (domain == 1u ? 0.12f : 0.06f));
            if (metalness >= 0.98f) {
              float3 r = reflect(dir, qn);
              radiance += throughput * (emissive + wrLayeredSpecIbl(r, roughness, coatRough, coat, fb, u, envTex));
              rayDone = true;
            } else if (cached.w > 0.5f && !refresh) {
              float3 diffIrrad = cached.rgb;
              float3 r = reflect(dir, qn);
              float visProxy = saturate(wrLum(diffIrrad) / max(u.sky.x + 1.0f, 1e-4f));
              float3 specRad = (dot(r, qng) > 0.0f) ? (wrLayeredSpecIbl(r, roughness, coatRough, coat, fb, u, envTex) * visProxy) : float3(0.0f);
              radiance += throughput * (emissive + diffAlbedo * diffIrrad + specRad);
              rayDone = true;
            } else {
              float3 directH = wrSecondaryDirect(hp, qn, qng, wrRayOffset(hp, h.t), u, scene, instances, geomMeshes, meshes, materials, rng);
              radiance += throughput * (emissive + diffAlbedo * directH);
              float bnG = rtptBlueNoise(gid, u.size.z + gs);
              float3 giDir = ptCosine(qn, fract(rng.next() + bnG), fract(rng.next() + bnG * 0.618034f));
              if (dot(giDir, qng) > 0.0f && (step + 2u < maxSteps)) {
                sharcWritePending = true;
                sharcWriteDomain = domain;
                sharcWriteMaterial = h.material;
                sharcWritePos = hp;
                sharcWriteNorm = qn;
                sharcWriteGeomNorm = qng;
                sharcWriteDirect = directH;
                sharcWriteDiffW = throughput * diffAlbedo;
                sharcWriteSpecW = throughput * specAlbedo;
                sharcWriteReflDir = reflect(dir, qn);
                sharcWriteRough = roughness;
                origin = wrSpawnRay(hp, qng, giDir, h.t);
                dir = giDir;
                throughput = float3(1.0f);
                absorb = float3(0.0f);
                bounced = true;
                passedGlassAfterBounce = false;
                rayBounce = 0u;
              } else {
                wrSharcInsert(hp, qn, qng, h.material, directH, u, sharcAccum, domain);
                rayDone = true;
              }
            }
          }
        }
      }

      if (!rayDone) {
        float maxT = max(throughput.r, max(throughput.g, throughput.b));
        if (maxT < 0.008f) {
          rayDone = true;
        } else if (rayBounce >= 16u && maxT < 0.85f) {
          float q = clamp(maxT, 0.25f, 0.98f);
          if (rng.next() > q) rayDone = true;
          else throughput /= q;
        } else if (step + 1u == maxSteps && !bounced) {
          // Energy-conserving ambient sky fallback when deeply trapped inside dense bubble stacks:
          // prevents pitch-black speckles without introducing bias on rays that exit cleanly.
          radiance += throughput * (studioRig ? (u.background.rgb * 0.82f)
                                              : (wrSampleSky(dir, u, envTex, false, 2.0f) * 0.82f));
          rayDone = true;
        }
      }

      if (rayDone) {
        if (sharcWritePending) {
          float3 diffIrrad = sharcWriteDirect + bounceResult;
          wrSharcInsert(sharcWritePos, sharcWriteNorm, sharcWriteGeomNorm, sharcWriteMaterial,
                        diffIrrad, u, sharcAccum, sharcWriteDomain);
          float visProxy = saturate(wrLum(diffIrrad) / max(u.sky.x + 1.0f, 1e-4f));
          float3 specRad = wrSampleSpecIbl(sharcWriteReflDir, sharcWriteRough, u, envTex) * visProxy;
          radiance += sharcWriteDiffW * bounceResult + sharcWriteSpecW * specRad;
          sharcWritePending = false;
        }
        if (hasPendingRefl) {
          origin = pendOrigin;
          dir = pendDir;
          throughput = float3(pendWeight);
          absorb = float3(0.0f);
          stackTop = 0;
          iorStack[0] = 1.0f;
          absorbStack[0] = float3(0.0f);
          matStack[0] = 0xFFFFFFFFu;
          passedOnly = false;
          bounced = false;
          passedGlassAfterBounce = false;
          isReflRay = true;
          rayBounce = 1u;
          hasPendingRefl = false;
        } else {
          break;
        }
      }
    }
    glassAccum += (!any(isnan(radiance)) && !any(isinf(radiance))) ? min(radiance, float3(fireflyMax)) : float3(0.0f);
  }

  float3 outGlass = glassAccum / float(glassSamples);
  specOut.write(float4(outGlass, 1.0f), gid);
}

// ============================================================================
// PASS 5: 2D-Morton L2-Coherent SVGF Temporal + Zero-gPosId Floor A-Trous
// ============================================================================

inline float wrDiffuseFilterLuma(float4 diffuse, bool tracedHdr) {
  float luma = wrLum(diffuse.rgb);
  // Keep the SVGF moments representable in half precision while accumulating linear radiance.
  return tracedHdr ? log2(1.0f + luma) : luma + diffuse.a;
}

inline float wrDiffuseFilterSigma(float luma, float variance, float historyLength, bool tracedHdr) {
  float coldBoost = (historyLength < 6.0f) ? 2.0f : 1.0f;
  if (!tracedHdr) return max(3.6f * sqrt(variance + 2e-3f) * coldBoost, 0.14f);
  // Traced HDR: no luminance edge-stop. One-sample bounce light has a long bright tail, so any weight that
  // drops neighbours by brightness difference drops that tail and darkens the mean, more as the variance
  // estimate shrinks over frames (Sponza gallery bounce slid 0.95 -> 0.81 of Cycles from frame 128 to 512 with
  // the cache off, 0.92 flat without it). The normal and plane tests still keep the filter on one surface.
  (void)luma;
  return INFINITY;
}

// ---- ReSTIR GI (Ouyang et al. 2021) on the moving view ----
// A reservoir keeps one bounce sample (a hit point with its normal and outgoing radiance, or a sky direction), its
// unbiased contribution weight W and candidate count M. Target function: luminance(L) * cos at the receiving pixel.
struct WrRsSample {
  float4 pos;  // xyz point (or direction when w == 1), w: 0 hit, 1 sky, -1 none
  float2 nOct;
  float3 L;
};

inline float wrRsTarget(WrRsSample y, float3 p, float3 n, thread float3& dir, thread float& dist) {
  if (y.pos.w < -0.5f) { dir = n; dist = 0.0f; return 0.0f; }
  if (y.pos.w > 0.5f) { dir = y.pos.xyz; dist = INFINITY; }
  else { float3 d = y.pos.xyz - p; dist = length(d); dir = d / max(dist, 1e-6f); }
  return wrLum(y.L) * max(dot(n, dir), 0.0f);
}

// Solid-angle Jacobian for moving a hit sample from the pixel that found it (pa) to pixel pb.
inline float wrRsJacobian(WrRsSample y, float3 pa, float3 pb) {
  if (y.pos.w > 0.5f) return 1.0f;
  float3 ny = wrOctDecode(y.nOct);
  float3 da = pa - y.pos.xyz, db = pb - y.pos.xyz;
  float la2 = max(dot(da, da), 1e-8f), lb2 = max(dot(db, db), 1e-8f);
  float ca = abs(dot(ny, da)) * rsqrt(la2), cb = abs(dot(ny, db)) * rsqrt(lb2);
  if (ca < 1e-4f) return 0.0f;
  return (cb * la2) / (ca * lb2);
}

inline WrRsSample wrRsLoad(texture2d<float, access::read> tPos, texture2d<float, access::read> tAux,
                           texture2d<float, access::read> tL, uint2 at, thread float& W, thread float& M) {
  WrRsSample y;
  y.pos = tPos.read(at);
  float4 aux = tAux.read(at);
  y.nOct = aux.xy;
  y.L = tL.read(at).rgb;
  W = aux.z;
  M = aux.w;
  if (!(W >= 0.0f) || !isfinite(W)) { W = 0.0f; M = 0.0f; y.pos.w = -1.0f; }
  return y;
}

kernel void wrRestirTemporal(
    constant WrUniforms& u [[buffer(0)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> gMotion [[texture(2)]],
    texture2d<float, access::read> prevPosId [[texture(3)]],
    texture2d<float, access::read> prevNorm [[texture(4)]],
    texture2d<float, access::read> cPos [[texture(5)]],
    texture2d<float, access::read> cAux [[texture(6)]],
    texture2d<float, access::read> cL [[texture(7)]],
    texture2d<float, access::read> pPos [[texture(8)]],
    texture2d<float, access::read> pAux [[texture(9)]],
    texture2d<float, access::read> pL [[texture(10)]],
    texture2d<float, access::write> oPos [[texture(11)]],
    texture2d<float, access::write> oAux [[texture(12)]],
    texture2d<float, access::write> oL [[texture(13)]],
    uint2 gid [[thread_position_in_grid]]) {
  if (any(gid >= u.size.xy)) return;
  float4 posId = gPosId.read(gid);
  if (wrUnpackKind(posId.w) != 1u) { oPos.write(float4(0.0f, 0.0f, 0.0f, -1.0f), gid); oAux.write(float4(0.0f), gid); return; }
  float3 p = posId.xyz;
  float4 nPacked = gNorm.read(gid);
  float3 n = wrOctDecode(nPacked.xy), ng = wrOctDecode(nPacked.zw);
  PtRng rng;
  rng.s = ptHash(ptHash(gid.x * 3109u + gid.y * 6151u) ^ (u.size.z * 7841u + 53u));

  float Wc, Mc;
  WrRsSample y = wrRsLoad(cPos, cAux, cL, gid, Wc, Mc);
  float3 dir; float dist;
  float pY = wrRsTarget(y, p, n, dir, dist);
  float wSum = pY * Wc * Mc;
  float M = Mc;

  if ((u.flags.w & kWrModeRestirPrev) != 0u && u.flags.y != 0u) {
    float2 prevUv = wrPrevTraceUv(gid, gMotion.read(gid).xy, u);
    if (all(prevUv >= 0.0f) && all(prevUv < 1.0f)) {
      uint2 pp = min(uint2(prevUv * float2(u.size.xy)), u.size.xy - 1u);
      float footprint = max(wrSurfaceFootprint(p, u), 1e-5f);
      if (wrSameOpaqueSurface(posId, n, ng, prevPosId.read(pp), prevNorm.read(pp), 4.0f * footprint)) {
        float Wp, Mp;
        WrRsSample yp = wrRsLoad(pPos, pAux, pL, pp, Wp, Mp);
        Mp = min(Mp, kWrRestirMaxM * max(Mc, 1.0f));
        float3 dp; float lp;
        float pP = wrRsTarget(yp, p, n, dp, lp);
        float wP = pP * Wp * Mp;
        wSum += wP;
        M += Mp;
        if (wSum > 0.0f && rng.next() * wSum < wP) { y = yp; pY = pP; }
      }
    }
  }
  float W = (pY > 0.0f && M > 0.0f) ? wSum / (M * pY) : 0.0f;
  oPos.write(y.pos, gid);
  oAux.write(float4(y.nOct, W, M), gid);
  oL.write(float4(y.L, 0.0f), gid);
}

// Spatial reuse from nearby pixels on the same surface, then one visibility ray for a borrowed sample. Writes the
// pixel's diffuse estimate (sky + bounce, the same quantity the trace wrote) into diffRaw / skyRaw for the denoiser.
kernel void wrRestirSpatial(
    constant WrUniforms& u [[buffer(0)]],
    metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
    device const WrInstanceGpu* instances [[buffer(2)]],
    device const WrMeshGpu* meshes [[buffer(3)]],
    device const WrMaterialGpu* materials [[buffer(4)]],
    device const uint* geomMeshes [[buffer(7)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> tPos [[texture(2)]],
    texture2d<float, access::read> tAux [[texture(3)]],
    texture2d<float, access::read> tL [[texture(4)]],
    texture2d<float, access::read_write> diffRaw [[texture(5)]],
    texture2d<float, access::write> skyRaw [[texture(6)]],
    uint2 gid [[thread_position_in_grid]]) {
  if (any(gid >= u.size.xy)) return;
  float4 posId = gPosId.read(gid);
  if (wrUnpackKind(posId.w) != 1u) return;
  float3 p = posId.xyz;
  float4 nPacked = gNorm.read(gid);
  float3 n = wrOctDecode(nPacked.xy), ng = wrOctDecode(nPacked.zw);
  float viewDist = max(length(p - u.eye.xyz), 1e-3f);
  PtRng rng;
  rng.s = ptHash(ptHash(gid.x * 9157u + gid.y * 2741u) ^ (u.size.z * 4271u + 977u));

  float W0, M0;
  WrRsSample y = wrRsLoad(tPos, tAux, tL, gid, W0, M0);
  float3 dir; float dist;
  float pY = wrRsTarget(y, p, n, dir, dist);
  float wSum = pY * W0 * M0;
  float M = M0;
  bool borrowed = false;

  for (uint k = 0u; k < kWrRestirSpatialTaps; k++) {
    float ang = rng.next() * 6.2831853f;
    float rad = kWrRestirRadius * sqrt(max(rng.next(), 0.05f));
    int2 q = int2(gid) + int2(round(float2(cos(ang), sin(ang)) * rad));
    if (q.x < 0 || q.y < 0 || q.x >= int(u.size.x) || q.y >= int(u.size.y)) continue;
    float4 qPos = gPosId.read(uint2(q));
    if (wrUnpackKind(qPos.w) != 1u) continue;
    float4 qN = gNorm.read(uint2(q));
    float3 qn = wrOctDecode(qN.xy);
    if (dot(qn, n) < 0.9f) continue;
    if (abs(dot(qPos.xyz - p, ng)) > 0.03f * viewDist) continue;
    float Wq, Mq;
    WrRsSample yq = wrRsLoad(tPos, tAux, tL, uint2(q), Wq, Mq);
    if (Mq <= 0.0f) continue;
    // A neighbour whose sample carries no light still adds its candidates to M (as zero contribution).
    float j = (Wq > 0.0f) ? wrRsJacobian(yq, qPos.xyz, p) : 0.0f;
    if (j > 10.0f) continue;
    float3 dq; float lq;
    float pQ = wrRsTarget(yq, p, n, dq, lq);
    if (dot(dq, ng) <= 0.0f) pQ = 0.0f;
    float wQ = pQ * Wq * Mq * j;
    wSum += wQ;
    M += Mq;
    if (wSum > 0.0f && rng.next() * wSum < wQ) { y = yq; pY = pQ; dir = dq; dist = lq; borrowed = true; }
  }
  float W = (pY > 0.0f && M > 0.0f) ? wSum / (M * pY) : 0.0f;

  if (borrowed && W > 0.0f) {
    float eps = wrRayOffset(p);
    WrHit h = wrTraceGiCutout(p + ng * eps, dir, 0.0f, u, scene, instances, geomMeshes, meshes, materials);
    bool visible = (y.pos.w > 0.5f) ? !h.hit : (!h.hit || h.t >= dist * 0.97f - eps);
    if (!visible) W = 0.0f;
  }
  float3 est = y.L * max(dot(n, dir), 0.0f) * W * (1.0f / kPtPi);
  float lum = wrLum(est);
  if (lum > kWrRestirMaxLum) est *= kWrRestirMaxLum / lum;
  float4 raw = diffRaw.read(gid);
  diffRaw.write(float4(est, raw.a), gid);
  skyRaw.write(float4(y.pos.w > 0.5f ? est : float3(0.0f), 0.0f), gid);
}

kernel void wrSvgfTemporal(
    constant WrUniforms& u [[buffer(0)]],
    device const WrSharcResolved* sharcResolved [[buffer(1)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> gMotion [[texture(2)]],
    texture2d<float, access::read> prevPosId [[texture(3)]],
    texture2d<float, access::read> prevNorm [[texture(4)]],
    texture2d<float, access::read> diffRaw [[texture(5)]],
    texture2d<float, access::read> specRaw [[texture(6)]],
    texture2d<float, access::read> diffHistPrev [[texture(7)]],
    texture2d<float, access::read> specHistPrev [[texture(8)]],
    texture2d<float, access::read> momentsPrev [[texture(9)]],
    texture2d<float, access::read> hLenPrev [[texture(10)]],
    texture2d<float, access::write> diffHistOut [[texture(11)]],
    texture2d<float, access::write> specHistOut [[texture(12)]],
    texture2d<float, access::write> momentsOut [[texture(13)]],
    texture2d<float, access::write> hLenOut [[texture(14)]],
    texture2d<float, access::read> diIn [[texture(15)]],
    texture2d<float, access::write> visOut [[texture(16)]],
    texture2d<float, access::read> skyRaw [[texture(17)]],      // visible-sky part of diffRaw (traced HDR)
    texture2d<float, access::read> skyHistPrev [[texture(18)]],
    texture2d<float, access::write> skyHistOut [[texture(19)]],
    texture2d<float, access::write> rawAccOut [[texture(20)]],
    uint2 gid [[thread_position_in_grid]]) {
  // The raw GI sum restarts whenever the camera or scene moves.
  if (u.outSize.w != 0u && u.size.w <= 1u && gid.x < u.size.x && gid.y < u.size.y) rawAccOut.write(float4(0.0f), gid);
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;
  float4 posId = gPosId.read(gid);
  uint kind = wrUnpackKind(posId.w);
  if (kind == 0u || kind == 4u) {
    skyHistOut.write(float4(0.0f), gid);
    diffHistOut.write(float4(0.0f, 0.0f, 0.0f, -2.0f), gid);
    visOut.write(float4(1.0f, 0.0f, 0.0f, 0.0f), gid);
    return;
  }

  float3 p = posId.xyz;
  float4 nPacked = gNorm.read(gid);
  float3 n = wrOctDecode(nPacked.xy);
  float3 ng = wrOctDecode(nPacked.zw);
  float viewDist = max(length(p - u.eye.xyz), 1e-3f);
  float footprint = wrSurfaceFootprint(p, u);
  float4 dCur = (kind == 1u || kind == 3u) ? diffRaw.read(gid) : float4(0.0f, 0.0f, 0.0f, -2.0f);
  float4 sCur = (kind == 1u || kind == 2u) ? specRaw.read(gid) : float4(0.0f);
  bool still = (u.size.w > 1u);

  // Direct shadow visibility + variance for 4-pass joint edge-stopping Shadow A-Trous!
  float4 diCur = (kind == 1u) ? diIn.read(gid) : float4(0.0f, 1.0f, 1.0f, 1.0f);
  if (kind == 1u) {
    float visEst = saturate(diCur.a);
    float rawVis = saturate(diCur.g);
    float visLen = max(diCur.b, 1.0f);
    float delta = abs(rawVis - visEst);
    float penumbra = 4.0f * visEst * (1.0f - visEst);
    float visVar;
    if (u.flags.y == 0u) {
      // Cold Frame 1: measure true 3x3 geometric-edge-stopped shadow penumbra variance so deep recessed
      // white cavities smooth seamlessly at 1 SPP while razor-sharp creases stay crisp (0.00 ms on warm frames!).
      float vM1 = visEst, vM2 = visEst * visEst, vCnt = 1.0f;
      for (int dy = -1; dy <= 1; dy++) {
        for (int dx = -1; dx <= 1; dx++) {
          if (dx == 0 && dy == 0) continue;
          int2 qpx = int2(gid) + int2(dx, dy);
          if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
          float4 qPos = gPosId.read(uint2(qpx));
          if (wrUnpackKind(qPos.w) != 1u) continue;
          if (!wrSameOpaqueSurface(posId, n, ng, qPos, gNorm.read(uint2(qpx)), footprint)) continue;
          float qv = saturate(diIn.read(uint2(qpx)).a);
          vM1 += qv; vM2 += qv * qv; vCnt += 1.0f;
        }
      }
      float vMean = vM1 / vCnt;
      float localVar = max(vM2 / vCnt - vMean * vMean, 0.0f);
      visVar = max(localVar * 2.8f, 0.06f + 0.14f * penumbra);
    } else {
      float coldBase = 0.12f + 0.16f * penumbra;
      visVar = delta * delta + (visLen < 3.0f ? coldBase : (0.04f * penumbra / sqrt(visLen)));
    }
    visOut.write(float4(visEst, visVar, 0.0f, 0.0f), gid);
  } else {
    visOut.write(float4(1.0f, 0.0f, 0.0f, 0.0f), gid);
  }

  if (still && kind == 2u) {
    // Compute 3x3 local luminance moments for early still frames so glass A-Trous has accurate
    // per-pixel variance guidance (and fades cleanly to 0 spatial blur once frames converge!).
    float sLum0 = wrLum(sCur.rgb);
    float m1 = sLum0, m2 = sLum0 * sLum0, cnt = 1.0f;
    if (u.size.w < 16u) {
      for (int dy = -1; dy <= 1; dy++) {
        for (int dx = -1; dx <= 1; dx++) {
          if (dx == 0 && dy == 0) continue;
          int2 qpx = int2(gid) + int2(dx, dy);
          if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
          if (wrUnpackKind(gPosId.read(uint2(qpx)).w) != 2u) continue;
          float ql = wrLum(specRaw.read(uint2(qpx)).rgb);
          m1 += ql; m2 += ql * ql; cnt += 1.0f;
        }
      }
    }
    diffHistOut.write(float4(0.0f, 0.0f, 0.0f, -2.0f), gid);
    specHistOut.write(sCur, gid);
    momentsOut.write(float4(0.0f, 0.0f, m1 / cnt, m2 / cnt), gid);
    hLenOut.write(float4(float(u.size.w), float(u.size.w), 0.0f, 0.0f), gid);
    return;
  }

  bool validHistory = false;
  float4 dPrev = float4(0.0f), sPrev = float4(0.0f), mPrev = float4(0.0f);
  float3 kPrev = float3(0.0f);
  float3 kCur = (kind == 1u) ? skyRaw.read(gid).rgb : float3(0.0f);
  float2 prevHLen = float2(0.0f);

  if (u.flags.y != 0u) {
    float2 prevUv = wrPrevTraceUv(gid, gMotion.read(gid).xy, u);
    if (all(prevUv >= 0.0f) && all(prevUv < 1.0f)) {
      float2 prevF = prevUv * float2(u.size.xy) - 0.5f;
      int2 base = int2(floor(prevF));
      float2 f = fract(prevF);
      float wSum = 0.0f;
      for (int k = 0; k < 4; k++) {
        int2 tap = clamp(base + int2(k & 1, k >> 1), int2(0), int2(u.size.xy) - 1);
        float4 tPosId = prevPosId.read(uint2(tap));
        if (wrUnpackKind(tPosId.w) != kind) continue;
        if (!wrSameHistorySurface(kind, posId, n, ng, tPosId, prevNorm.read(uint2(tap)), footprint, viewDist)) continue;
        float bw = ((k & 1) ? f.x : (1.0f - f.x)) * ((k >> 1) ? f.y : (1.0f - f.y));
        dPrev += diffHistPrev.read(uint2(tap)) * bw;
        kPrev += skyHistPrev.read(uint2(tap)).rgb * bw;
        sPrev += specHistPrev.read(uint2(tap)) * bw;
        mPrev += momentsPrev.read(uint2(tap)) * bw;
        prevHLen += hLenPrev.read(uint2(tap)).xy * bw;
        wSum += bw;
      }
      if (wSum > 0.05f) {
        float invW = 1.0f / wSum;
        dPrev *= invW; sPrev *= invW; mPrev *= invW; kPrev *= invW;
        // During motion only the surviving fraction of the footprint carries history.
        if (still) prevHLen *= invW;
        validHistory = true;
      }
    }

    // Virtual-Depth Parallax Specular Reprojection during camera orbiting/flight!
    if (!still && kind == 1u && sCur.a >= 0.0f) {
      float hitD = clamp(sCur.a, 1e-3f, viewDist * 2.0f);
      float3 rayDir = (p - u.eye.xyz) / viewDist;
      float3 pVirt = u.eye.xyz + rayDir * (viewDist + hitD);
      float4 prevVirtClip = u.prevViewProj * float4(pVirt, 1.0f);
      if (prevVirtClip.w > 1e-4f) {
        float2 vNdc = prevVirtClip.xy / prevVirtClip.w;
        float2 vUv = float2(vNdc.x * 0.5f + 0.5f, 0.5f - vNdc.y * 0.5f) + u.jitter.zw / float2(u.size.xy);
        if (all(vUv >= 0.0f) && all(vUv < 1.0f)) {
          uint2 vPx = uint2(clamp(int2(vUv * float2(u.size.xy)), int2(0), int2(u.size.xy) - 1));
          float4 vPos = prevPosId.read(vPx);
          if (wrUnpackKind(vPos.w) == 1u &&
              wrSameOpaqueSurface(posId, n, ng, vPos, prevNorm.read(vPx), footprint)) {
            float4 sv = specHistPrev.read(vPx);
            if (sv.a >= 0.0f) {
              sPrev = sv;
              if (!validHistory) prevHLen.y = min(hLenPrev.read(vPx).y, 8.0f);
            }
          }
        }
      }
    }
  }

  // Seed indirect GI from the primary surface cache on newly visible pixels.
  const bool tracedHdr = wrTracedHdrDiffuse(u);
  if (!tracedHdr && !validHistory && u.flags.y != 0u && kind == 1u && wrUnpackMetal(posId.w) < 0.98f) {
    float4 sharc = wrSharcQuery(p, n, ng, wrUnpackMat(posId.w), u, sharcResolved);
    if (sharc.w > 0.5f) {
      float dirEst = diCur.r * saturate(diCur.a);
      float3 sharcInd = max(sharc.rgb - float3(dirEst), float3(0.0f));
      float skyEst = saturate(min(sharcInd.r, min(sharcInd.g, sharcInd.b)) / max(u.sky.x, 1e-3f));
      float3 bEst = max(sharcInd - float3(u.sky.x * skyEst), float3(0.0f));
      dCur = float4(mix(dCur.rgb, bEst, 0.50f), mix(dCur.a, skyEst, 0.50f));
    }
  }

  // Newly visible pixels in traced-HDR mode start from a 3x3 same-surface average of this frame's samples instead of
  // their own one or two rays (the cache seed above is off in this mode).
  if (tracedHdr && !validHistory && !still && kind == 1u && dCur.a >= 0.0f) {
    float4 nSum = dCur; float3 kSum = kCur; float nW = 1.0f;
    for (int dy = -1; dy <= 1; dy++) {
      for (int dx = -1; dx <= 1; dx++) {
        if (dx == 0 && dy == 0) continue;
        int2 qpx = int2(gid) + int2(dx, dy);
        if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
        float4 qPos = gPosId.read(uint2(qpx));
        if (wrUnpackKind(qPos.w) != 1u || !wrSameOpaqueSurface(posId, n, ng, qPos, gNorm.read(uint2(qpx)), 2.0f * footprint)) continue;
        float4 qd = diffRaw.read(uint2(qpx));
        if (qd.a < 0.0f) continue;
        nSum += qd; kSum += skyRaw.read(uint2(qpx)).rgb; nW += 1.0f;
      }
    }
    dCur = nSum / nW; kCur = kSum / nW;
  }

  // 3x3 Pure-Gaussian Cold Frame 1 Floor Pre-Filter (eliminates 1-SPP floor crosshatch without locking binary dots!).
  float2 floorMean = dCur.rg;
  if (kind == 3u && dCur.a >= 0.75f && !validHistory) {
    float2 gSum = dCur.rg * 0.25f;
    float gW = 0.25f;
    for (int dy = -1; dy <= 1; dy++) {
      for (int dx = -1; dx <= 1; dx++) {
        if (dx == 0 && dy == 0) continue;
        int2 qpx = int2(gid) + int2(dx, dy);
        if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
        if (wrUnpackKind(gPosId.read(uint2(qpx)).w) != 3u) continue;
        float4 qd = diffRaw.read(uint2(qpx));
        if (qd.a < 0.75f) continue;
        float kw = (dx == 0 || dy == 0) ? 0.125f : 0.0625f;
        gSum += qd.rg * kw; gW += kw;
      }
    }
    floorMean = gSum / max(gW, 1e-5f);
  }

  float dLum = (kind == 3u) ? (0.5f * (dCur.r + dCur.g)) : wrDiffuseFilterLuma(dCur, tracedHdr);
  float sLum = wrLum(sCur.rgb);
  float2 curDM = float2(dLum, dLum * dLum);
  float2 curSM = float2(sLum, sLum * sLum);

  float4 dOut = (kind == 3u && !validHistory) ? float4(floorMean, dCur.b, -1.0f) : dCur;
  float3 kOut = kCur;
  float4 sOut = sCur;
  float4 mOut = float4(curDM, curSM);
  float2 hLen = float2(1.0f, 1.0f);

  if (validHistory) {
    if (still) {
      if (kind == 3u && dCur.a < 0.75f) {
        dOut = float4(dPrev.rg, max(dPrev.b, dCur.b), -1.0f);
        hLen = prevHLen; mOut = mPrev;
      } else {
        hLen.x = min(prevHLen.x + 1.0f, 32.0f);
        hLen.y = min(prevHLen.y + 1.0f, 24.0f);
        float aD = 1.0f / hLen.x, aS = 1.0f / hLen.y;
        dOut = (kind == 3u) ? float4(mix(dPrev.rg, dCur.rg, aD), max(dPrev.b, dCur.b), -1.0f)
                            : float4(mix(dPrev.rgb, dCur.rgb, aD), mix(dPrev.a, dCur.a, aD));
        kOut = mix(kPrev, kCur, aD);
        sOut = (sCur.a < -0.5f)
                   ? float4(0.0f, 0.0f, 0.0f, -1.0f)
                   : float4((sPrev.a >= 0.0f ? mix(sPrev.rgb, sCur.rgb, aS) : sCur.rgb),
                            (sPrev.a >= 0.0f ? mix(sPrev.a, sCur.a, aS) : sCur.a));
        mOut.xy = mix(mPrev.xy, curDM, aD);
        mOut.zw = mix(mPrev.zw, curSM, aS);
      }
    } else {
      if (kind == 3u && dCur.a < 0.75f) {
        dOut = float4(dPrev.rg, max(dPrev.b * 0.9f, dCur.b), -1.0f);
        hLen = prevHLen; mOut = mPrev;
      } else {
        hLen.x = min(prevHLen.x + 1.0f, 20.0f);
        float aD = max(1.0f / hLen.x, 0.10f);
        dOut = (kind == 3u) ? float4(mix(dPrev.rg, dCur.rg, aD), max(dPrev.b * 0.9f, dCur.b), -1.0f)
                            : float4(mix(dPrev.rgb, dCur.rgb, aD), mix(dPrev.a, dCur.a, aD));
        kOut = mix(kPrev, kCur, aD);
        mOut.xy = mix(mPrev.xy, curDM, aD);
      }
      if (kind == 1u || kind == 2u) {
        if (sCur.a < -0.5f) {
          sOut = float4(0.0f, 0.0f, 0.0f, -1.0f);
        } else {
          // 3x3 (glass) or 5-tap (opaque spec) variance clamp suppresses single-sample fireflies
          // and eliminates reflection/refraction trails during camera or fluid motion!
          float3 sm1 = sCur.rgb, sm2 = sCur.rgb * sCur.rgb;
          float scnt = 1.0f;
          if (kind == 2u) {
            for (int dy = -1; dy <= 1; dy++) {
              for (int dx = -1; dx <= 1; dx++) {
                if (dx == 0 && dy == 0) continue;
                int2 nb = clamp(int2(gid) + int2(dx, dy), int2(0), int2(u.size.xy) - 1);
                if (wrUnpackKind(gPosId.read(uint2(nb)).w) != 2u) continue;
                float4 ns = specRaw.read(uint2(nb));
                if (ns.a < 0.0f) continue;
                sm1 += ns.rgb; sm2 += ns.rgb * ns.rgb; scnt += 1.0f;
              }
            }
          } else {
            const int2 sOff[4] = {int2(1, 0), int2(-1, 0), int2(0, 1), int2(0, -1)};
            for (int i = 0; i < 4; i++) {
              int2 nb = clamp(int2(gid) + sOff[i], int2(0), int2(u.size.xy) - 1);
              if (wrUnpackKind(gPosId.read(uint2(nb)).w) != kind) continue;
              float4 ns = specRaw.read(uint2(nb));
              if (ns.a < 0.0f) continue;
              sm1 += ns.rgb; sm2 += ns.rgb * ns.rgb; scnt += 1.0f;
            }
          }
          float3 smean = sm1 / scnt, ssd = sqrt(max(sm2 / scnt - smean * smean, float3(0.0f)));
          if (kind == 2u && scnt >= 4.0f) {
            // Suppress isolated 1-SPP firefly spikes before temporal blending.
            sCur.rgb = min(sCur.rgb, smean + ssd * 3.0f + float3(0.35f));
          }
          if (sPrev.a >= 0.0f) {
            float kClamp = (kind == 2u) ? 2.6f : 2.0f;
            sPrev.rgb = clamp(sPrev.rgb, max(smean - ssd * kClamp, float3(0.0f)), smean + ssd * kClamp);
          }
          hLen.y = min(prevHLen.y + 1.0f, 16.0f);
          float aS = max(1.0f / hLen.y, (kind == 2u) ? 0.14f : 0.14f);
          sOut = float4((sPrev.a >= 0.0f ? mix(sPrev.rgb, sCur.rgb, aS) : sCur.rgb),
                        (sPrev.a >= 0.0f ? mix(sPrev.a, sCur.a, aS) : sCur.a));
          float sLumClamped = wrLum(sCur.rgb);
          mOut.zw = mix(mPrev.zw, float2(sLumClamped, sLumClamped * sLumClamped), aS);
        }
      }
    }
  } else {
    mOut = float4(dLum, dLum * dLum + 0.12f, sLum, sLum * sLum + 0.12f);
  }

  if (kind == 3u) dOut.a = -1.0f;
  else if (kind != 1u) dOut = float4(0.0f, 0.0f, 0.0f, -2.0f);

  diffHistOut.write(dOut, gid);
  skyHistOut.write(float4(kind == 1u ? kOut : float3(0.0f), 0.0f), gid);
  specHistOut.write(sOut, gid);
  momentsOut.write(mOut, gid);
  hLenOut.write(float4(hLen, 0.0f, 0.0f), gid);
}

kernel void wrSvgfAtrous(
    constant WrUniforms& u [[buffer(0)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> gMat [[texture(2)]],
    texture2d<float, access::read> diffIn [[texture(3)]],
    texture2d<float, access::read> specIn [[texture(4)]],
    texture2d<float, access::read> momentsIn [[texture(5)]],
    texture2d<float, access::read> hLenIn [[texture(6)]],
    texture2d<float, access::write> diffOut [[texture(7)]],
    texture2d<float, access::write> specOut [[texture(8)]],
    texture2d<float, access::read> visIn [[texture(9)]],
    texture2d<float, access::write> visOut [[texture(10)]],
    uint2 gid [[thread_position_in_grid]]) {
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;
  float4 posId = gPosId.read(gid);
  uint kind = wrUnpackKind(posId.w);
  if (kind == 0u || kind == 4u) {
    diffOut.write(float4(0.0f, 0.0f, 0.0f, -2.0f), gid);
    visOut.write(float4(1.0f, 0.0f, 0.0f, 0.0f), gid);
    return;
  }
  if (kind == 2u) {
    float4 sCenter = specIn.read(gid);
    diffOut.write(float4(0.0f, 0.0f, 0.0f, -2.0f), gid);
    visOut.write(float4(1.0f, 0.0f, 0.0f, 0.0f), gid);
    if (u.size.w >= 16u) {
      specOut.write(sCenter, gid);
      return;
    }
    // Variance-guided 3x3 edge-preserving 1-SPP glass/refraction denoiser (pass 1, step=1):
    // cleans stochastic Fresnel & dense bubble noise on Frame 1 and during motion, then fades to 0
    // blur as still frames converge so fine bubbles and ice needles stay razor-sharp!
    float3 p = posId.xyz;
    float3 n = wrOctDecode(gNorm.read(gid).xy);
    float viewDist = max(length(p - u.eye.xyz), 1e-3f);
    float4 mom = momentsIn.read(gid);
    float gVar = max(mom.w - mom.z * mom.z, 0.0f);
    float2 hLenG = max(hLenIn.read(gid).xy, float2(1.0f));
    float cold = saturate(1.0f - float(u.size.w > 1u ? u.size.w - 1u : 0u) / 14.0f);
    float histScale = (hLenG.y < 5.0f) ? 1.55f : 1.0f;
    float sLumC = wrLum(sCenter.rgb);
    float sigmaCol = max(1.85f * sqrt(gVar + 0.015f) * cold * histScale, mix(0.05f, 0.34f, cold));
    float sigmaDist = max(0.045f * viewDist, 1e-3f);
    float centerW = mix(0.55f, 0.25f, cold);
    float3 sum = sCenter.rgb * centerW;
    float wSum = centerW;
    for (int dy = -1; dy <= 1; dy++) {
      for (int dx = -1; dx <= 1; dx++) {
        if (dx == 0 && dy == 0) continue;
        int2 qpx = int2(gid) + int2(dx, dy);
        if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
        float4 qp = gPosId.read(uint2(qpx));
        if (wrUnpackKind(qp.w) != 2u) continue;
        float dist = length(qp.xyz - p);
        if (dist > sigmaDist * 2.5f) continue;
        float3 qn = wrOctDecode(gNorm.read(uint2(qpx)).xy);
        float nd = max(dot(n, qn), 0.0f);
        if (nd < 0.76f) continue;
        float3 sq = specIn.read(uint2(qpx)).rgb;
        float kw = (dx == 0 || dy == 0) ? 0.125f : 0.0625f;
        float w = kw * exp(-dist / sigmaDist) * pow(nd, 14.0f) * exp(-abs(sLumC - wrLum(sq)) / sigmaCol);
        sum += sq * w; wSum += w;
      }
    }
    specOut.write(float4(sum / max(wSum, 1e-5f), 1.0f), gid);
    return;
  }

  float4 dCenter = diffIn.read(gid);
  float2 hLen = max(hLenIn.read(gid).xy, float2(1.0f));
  float stillF = float(max(u.size.w, 1u));
  float filterScaleD = (u.size.w > 1u) ? saturate(14.0f / stillF) : 1.0f;

  if (kind == 3u) {
    visOut.write(float4(1.0f, 0.0f, 0.0f, 0.0f), gid);
    float4 mom = momentsIn.read(gid);
    float diffVar = max(mom.y - mom.x * mom.x, 0.0f);
    float conf = saturate((hLen.x - 1.5f) / 4.5f);
    float flrCold = mix(0.32f, 0.025f, conf);
    float sigmaLights = max(4.5f * sqrt(diffVar + 1e-4f) * filterScaleD, flrCold);
    float contactTight = mix(1.0f, mix(0.34f, 1.0f, saturate((dCenter.g - 0.18f) / 0.65f)), conf);
    float sigmaSky = max(3.4f * sqrt(diffVar + 1e-4f) * filterScaleD * contactTight, flrCold * contactTight);
    float lSum = dCenter.r * 0.25f, lW = 0.25f;
    float sSum = dCenter.g * 0.25f, sW = 0.25f;
    for (int dy = -1; dy <= 1; dy++) {
      for (int dx = -1; dx <= 1; dx++) {
        if (dx == 0 && dy == 0) continue;
        int2 qpx = int2(gid) + int2(dx, dy);
        if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
        float4 dq = diffIn.read(uint2(qpx));
        if (dq.a > -0.5f || dq.a < -1.5f) continue;
        float kw = (dx == 0 || dy == 0) ? 0.125f : 0.0625f;
        float wl = kw * exp(-abs(dCenter.r - dq.r) / sigmaLights);
        float ws = kw * exp(-abs(dCenter.g - dq.g) / sigmaSky);
        lSum += dq.r * wl; lW += wl;
        sSum += dq.g * ws; sW += ws;
      }
    }
    diffOut.write(float4(lSum / max(lW, 1e-6f), sSum / max(sW, 1e-6f), dCenter.b, -1.0f), gid);
    return;
  }

  float4 sCenter = specIn.read(gid);
  float2 vCenter = visIn.read(gid).rg;
  float3 p = posId.xyz;
  float4 np = gNorm.read(gid);
  float3 n = wrOctDecode(np.xy), ng = wrOctDecode(np.zw);
  float roughness = gMat.read(gid).a;
  float viewDist = max(length(p - u.eye.xyz), 1e-3f);
  float diag = max(length(u.sceneMax.xyz - u.sceneMin.xyz), 1e-3f);
  float4 mom = momentsIn.read(gid);
  float diffVar = max(mom.y - mom.x * mom.x, 0.0f);
  float specVar = max(mom.w - mom.z * mom.z, 0.0f);
  const bool tracedHdr = wrTracedHdrDiffuse(u);
  float dLumC = wrDiffuseFilterLuma(dCenter, tracedHdr);
  float sLumC = wrLum(sCenter.rgb);
  float sigmaPlane = wrSurfaceFootprint(p, u) * 0.6f;
  float sigmaWorld = max(0.08f * viewDist, diag * 0.01f);
  float sigmaDiff = wrDiffuseFilterSigma(dLumC, diffVar, hLen.x, tracedHdr);
  float visCold = (hLen.x < 3.0f) ? 1.8f : 1.0f;
  float sigmaVis = max(3.0f * sqrt(vCenter.g + 0.012f) * visCold, 0.14f);
  float hitScale = saturate((sCenter.a - diag * 0.01f) / max(diag * 0.06f, 1e-2f));
  float specCold = (hLen.y < 6.0f || u.size.w <= 1u) ? 1.8f : 1.0f;
  float sigmaSpec = max((0.65f + 2.4f * roughness + 0.55f * hitScale) * sqrt(specVar + 4e-3f) * specCold, 0.09f);
  bool filterSpec = (sCenter.a >= 0.0f) && (u.size.w < 16u || specVar > 0.004f || roughness > 0.08f);

  float4 dSum = dCenter * 0.25f;
  float dW = 0.25f;
  float vSum = vCenter.r * 0.25f, vvSum = vCenter.g * 0.25f * 0.25f, vW = 0.25f;
  float3 sSum = sCenter.rgb * 0.25f;
  float sW = 0.25f;
  for (int dy = -1; dy <= 1; dy++) {
    for (int dx = -1; dx <= 1; dx++) {
      if (dx == 0 && dy == 0) continue;
      int2 qpx = int2(gid) + int2(dx, dy);
      if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
      float4 qp = gPosId.read(uint2(qpx));
      if (wrUnpackKind(qp.w) != 1u) continue;
      float3 dPos = qp.xyz - p;
      float wz = exp(-abs(dot(dPos, ng)) / sigmaPlane - length(dPos) / sigmaWorld);
      float4 qNorm = gNorm.read(uint2(qpx));
      if (dot(wrOctDecode(qNorm.zw), ng) < 0.8f) continue;
      float3 qn = wrOctDecode(qNorm.xy);
      float nd = max(dot(n, qn), 0.0f);
      float kw = (dx == 0 || dy == 0) ? 0.125f : 0.0625f;
      float wn44 = pow(nd, 44.0f);

      float4 dq = diffIn.read(uint2(qpx));
      float wd = kw * wz * wn44 * exp(-abs(dLumC - wrDiffuseFilterLuma(dq, tracedHdr)) / sigmaDiff);
      dSum += dq * wd; dW += wd;

      float2 vq = visIn.read(uint2(qpx)).rg;
      float wv = kw * wz * wn44 * exp(-abs(vCenter.r - vq.r) / sigmaVis);
      vSum += vq.r * wv; vvSum += vq.g * wv * wv; vW += wv;

      if (filterSpec && wrUnpackMat(qp.w) == wrUnpackMat(posId.w)) {
        float4 sq = specIn.read(uint2(qpx));
        if (sq.a >= 0.0f) {
          float ws = kw * wz * pow(nd, mix(140.0f, 64.0f, hitScale)) * exp(-abs(sLumC - wrLum(sq.rgb)) / sigmaSpec);
          sSum += sq.rgb * ws; sW += ws;
        }
      }
    }
  }
  diffOut.write(dSum / max(dW, 1e-6f), gid);
  float vVarNext = max(vvSum / max(vW * vW, 1e-6f), (hLen.x < 2.0f) ? vCenter.g * 0.55f : 0.0f);
  visOut.write(float4(vSum / max(vW, 1e-6f), vVarNext, 0.0f, 0.0f), gid);
  specOut.write(sCenter.a < -0.5f ? sCenter : float4(filterSpec ? (sSum / max(sW, 1e-6f)) : sCenter.rgb, sCenter.a), gid);
}

kernel void wrSvgfAtrousDiff(
    constant WrUniforms& u [[buffer(0)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> diffIn [[texture(2)]],
    texture2d<float, access::read> momentsIn [[texture(3)]],
    texture2d<float, access::read> hLenIn [[texture(4)]],
    texture2d<float, access::write> diffOut [[texture(5)]],
    texture2d<float, access::read> visIn [[texture(6)]],
    texture2d<float, access::write> visOut [[texture(7)]],
    texture2d<float, access::read> specIn [[texture(8)]],
    texture2d<float, access::write> specOut [[texture(9)]],
    uint2 gid [[thread_position_in_grid]]) {
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;
  int step = int(max(u.params.y & 0xFFFFu, 1u));
  uint passIdx = u.params.y >> 16u;
  bool doSpecPass = (passIdx == 0u);

  float4 dCenter = diffIn.read(gid);
  if (dCenter.a < -1.5f) {
    diffOut.write(float4(0.0f, 0.0f, 0.0f, -2.0f), gid);
    visOut.write(float4(1.0f, 0.0f, 0.0f, 0.0f), gid);
    if (doSpecPass) {
      float4 sCenter = specIn.read(gid);
      float4 gp = gPosId.read(gid);
      if (wrUnpackKind(gp.w) == 2u && u.size.w < 8u) {
        // Pass 2 (step=2) variance-guided cross A-Trous on 1-SPP / moving glass:
        // removes residual 2px speckle in water puddles & bubbles while preserving crisp rims.
        float3 p = gp.xyz;
        float3 n = wrOctDecode(gNorm.read(gid).xy);
        float viewDist = max(length(p - u.eye.xyz), 1e-3f);
        float4 momG = momentsIn.read(gid);
        float gVar = max(momG.w - momG.z * momG.z, 0.0f);
        float cold = saturate(1.0f - float(u.size.w > 1u ? u.size.w - 1u : 0u) / 7.0f);
        float sLumC = wrLum(sCenter.rgb);
        float sigmaCol = max(1.65f * sqrt(gVar + 0.012f) * cold, mix(0.06f, 0.28f, cold));
        float sigmaDist = max(0.06f * viewDist, 1e-3f);
        float3 sum = sCenter.rgb * 0.40f;
        float wSum = 0.40f;
        const int2 gOffs[4] = {int2(2, 0), int2(-2, 0), int2(0, 2), int2(0, -2)};
        for (int i = 0; i < 4; i++) {
          int2 qpx = int2(gid) + gOffs[i];
          if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
          float4 qp = gPosId.read(uint2(qpx));
          if (wrUnpackKind(qp.w) != 2u) continue;
          float dist = length(qp.xyz - p);
          if (dist > sigmaDist * 2.5f) continue;
          float3 qn = wrOctDecode(gNorm.read(uint2(qpx)).xy);
          float nd = max(dot(n, qn), 0.0f);
          if (nd < 0.80f) continue;
          float3 sq = specIn.read(uint2(qpx)).rgb;
          float w = 0.15f * exp(-dist / sigmaDist) * pow(nd, 16.0f) * exp(-abs(sLumC - wrLum(sq)) / sigmaCol);
          sum += sq * w; wSum += w;
        }
        specOut.write(float4(sum / max(wSum, 1e-5f), 1.0f), gid);
      } else {
        specOut.write(sCenter, gid);
      }
    }
    return;
  }
  bool isFloor = (dCenter.a < -0.5f);
  float2 hLen = max(hLenIn.read(gid).xy, float2(1.0f));
  float stillF = float(max(u.size.w, 1u));
  float filterScaleD = (u.size.w > 1u) ? saturate(14.0f / stillF) : 1.0f;

  float4 mom = momentsIn.read(gid);
  float diffVar = max(mom.y - mom.x * mom.x, 0.0f);
  const int2 crossOffs[4] = {int2(1, 0), int2(-1, 0), int2(0, 1), int2(0, -1)};
  const int2 diagOffs[4] = {int2(1, 1), int2(-1, 1), int2(1, -1), int2(-1, -1)};

  if (isFloor) {
    visOut.write(float4(1.0f, 0.0f, 0.0f, 0.0f), gid);
    if (doSpecPass) specOut.write(specIn.read(gid), gid);
    if (dCenter.b < 0.01f && dCenter.r > 0.998f && dCenter.g > 0.998f) { diffOut.write(dCenter, gid); return; }
    float conf = saturate((hLen.x - 1.5f) / 4.5f);
    float flrCold = mix(0.32f, 0.025f, conf);
    float sigmaLights = max(4.5f * sqrt(diffVar + 1e-4f) * filterScaleD, flrCold);
    float contactTight = mix(1.0f, mix(0.34f, 1.0f, saturate((dCenter.g - 0.18f) / 0.65f)), conf);
    float sigmaSky = max(3.4f * sqrt(diffVar + 1e-4f) * filterScaleD * contactTight, flrCold * contactTight);
    if (step <= 2) {
      float lSum = dCenter.r * 0.25f, lW = 0.25f, sSum = dCenter.g * 0.25f, sW = 0.25f;
      for (int dy = -1; dy <= 1; dy++) {
        for (int dx = -1; dx <= 1; dx++) {
          if (dx == 0 && dy == 0) continue;
          int2 qpx = int2(gid) + int2(dx, dy) * step;
          if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
          float4 dq = diffIn.read(uint2(qpx));
          if (dq.a > -0.5f || dq.a < -1.5f) continue;
          float kw = (dx == 0 || dy == 0) ? 0.125f : 0.0625f;
          float wl = kw * exp(-abs(dCenter.r - dq.r) / sigmaLights);
          float ws = kw * exp(-abs(dCenter.g - dq.g) / sigmaSky);
          lSum += dq.r * wl; lW += wl; sSum += dq.g * ws; sW += ws;
        }
      }
      diffOut.write(float4(lSum / max(lW, 1e-6f), sSum / max(sW, 1e-6f), dCenter.b, -1.0f), gid);
    } else {
      float lSum = dCenter.r * 0.36f, lW = 0.36f, sSum = dCenter.g * 0.36f, sW = 0.36f;
      for (int i = 0; i < 4; i++) {
        int2 o = ((passIdx & 1u) == 0u) ? crossOffs[i] : diagOffs[i];
        int2 qpx = int2(gid) + o * step;
        if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
        float4 dq = diffIn.read(uint2(qpx));
        if (dq.a > -0.5f || dq.a < -1.5f) continue;
        float wl = 0.16f * exp(-abs(dCenter.r - dq.r) / sigmaLights);
        float ws = 0.16f * exp(-abs(dCenter.g - dq.g) / sigmaSky);
        lSum += dq.r * wl; lW += wl; sSum += dq.g * ws; sW += ws;
      }
      diffOut.write(float4(lSum / max(lW, 1e-6f), sSum / max(sW, 1e-6f), dCenter.b, -1.0f), gid);
    }
    return;
  }

  // Jointly filter Indirect GI + Direct Shadow Visibility + Pass-2 Glossy Specular with world-distance edge stopping!
  float4 posId = gPosId.read(gid);
  float3 p = posId.xyz;
  float4 np = gNorm.read(gid);
  float3 n = wrOctDecode(np.xy), ng = wrOctDecode(np.zw);
  float viewDist = max(length(p - u.eye.xyz), 1e-3f);
  float diag = max(length(u.sceneMax.xyz - u.sceneMin.xyz), 1e-3f);
  const bool tracedHdr = wrTracedHdrDiffuse(u);
  float dLumC = wrDiffuseFilterLuma(dCenter, tracedHdr);
  // Widen the filter along the surface, while keeping the plane threshold fixed at each step.
  float sigmaPlane = wrSurfaceFootprint(p, u) * 0.6f;
  float sigmaWorld = max(0.08f * viewDist * float(step), diag * 0.01f);
  float sigmaDiff = wrDiffuseFilterSigma(dLumC, diffVar, hLen.x, tracedHdr);

  float2 vCenter = visIn.read(gid).rg;
  bool filterVis = (vCenter.g > 0.008f) || (hLen.x < 3.0f) || (vCenter.r > 0.015f && vCenter.r < 0.985f);
  float visCold = (hLen.x < 3.0f) ? 1.8f : 1.0f;
  float sigmaVis = max(3.0f * sqrt(vCenter.g + 0.010f) * visCold, 0.12f);

  if (passIdx == 0u) {
    float4 sCenter = specIn.read(gid);
    float specVar = max(mom.w - mom.z * mom.z, 0.0f);
    float sLumC = wrLum(sCenter.rgb);
    float hitScale = saturate((sCenter.a - diag * 0.01f) / max(diag * 0.06f, 1e-2f));
    bool filterSpec = (sCenter.a >= 0.0f) && ((u.size.w < 10u && hitScale > 0.15f) || specVar > 0.012f || u.size.w <= 1u);
    float sigmaSpec = max((0.75f + 0.65f * hitScale) * sqrt(specVar + 4e-3f) * (hLen.y < 6.0f ? 1.6f : 1.0f), 0.08f);

    float4 dSum = dCenter * 0.25f; float dW = 0.25f;
    float vSum = vCenter.r * 0.25f, vvSum = vCenter.g * 0.25f * 0.25f, vW = 0.25f;
    float3 sSum = sCenter.rgb * 0.36f; float sW = 0.36f;
    for (int dy = -1; dy <= 1; dy++) {
      for (int dx = -1; dx <= 1; dx++) {
        if (dx == 0 && dy == 0) continue;
        // Moving: 5-tap cross (no diagonals). Same blotch on the Sponza pans, about 0.1-0.3 ms cheaper at 1080p.
        if (u.size.w <= 1u && dx != 0 && dy != 0) continue;
        int2 qpx = int2(gid) + int2(dx, dy) * step;
        if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
        float4 qp = gPosId.read(uint2(qpx));
        if (wrUnpackKind(qp.w) != 1u) continue;
        float3 dPos = qp.xyz - p;
        float wz = exp(-abs(dot(dPos, ng)) / sigmaPlane - length(dPos) / sigmaWorld);
        float4 qNorm = gNorm.read(uint2(qpx));
        if (dot(wrOctDecode(qNorm.zw), ng) < 0.8f) continue;
        float3 qn = wrOctDecode(qNorm.xy);
        float nd = max(dot(n, qn), 0.0f);
        float wn44 = pow(nd, 44.0f);
        float kw = (dx == 0 || dy == 0) ? 0.125f : 0.0625f;

        float4 dq = diffIn.read(uint2(qpx));
        float wd = kw * wz * wn44 * exp(-abs(dLumC - wrDiffuseFilterLuma(dq, tracedHdr)) / sigmaDiff);
        dSum += dq * wd; dW += wd;

        if (filterVis) {
          float2 vq = visIn.read(uint2(qpx)).rg;
          float wv = kw * wz * wn44 * exp(-abs(vCenter.r - vq.r) / sigmaVis);
          vSum += vq.r * wv; vvSum += vq.g * wv * wv; vW += wv;
        }

        if (filterSpec && (dx == 0 || dy == 0) && wrUnpackMat(qp.w) == wrUnpackMat(posId.w)) {
          float4 sq = specIn.read(uint2(qpx));
          if (sq.a >= 0.0f) {
            float ws = 0.16f * wz * pow(nd, mix(150.0f, 72.0f, hitScale)) * exp(-abs(sLumC - wrLum(sq.rgb)) / sigmaSpec);
            sSum += sq.rgb * ws; sW += ws;
          }
        }
      }
    }
    diffOut.write(dSum / max(dW, 1e-6f), gid);
    float vVarNext = max(vvSum / max(vW * vW, 1e-6f), (hLen.x < 2.0f) ? vCenter.g * 0.55f : 0.0f);
    visOut.write(filterVis ? float4(vSum / max(vW, 1e-6f), vVarNext, 0.0f, 0.0f)
                           : float4(vCenter, 0.0f, 0.0f), gid);
    specOut.write(sCenter.a < -0.5f ? sCenter : float4(filterSpec ? (sSum / max(sW, 1e-6f)) : sCenter.rgb, sCenter.a), gid);
    return;
  }

  float4 dSum = dCenter * 0.30f; float dW = 0.30f;
  float vSum = vCenter.r * 0.30f, vvSum = vCenter.g * 0.30f * 0.30f, vW = 0.30f;
  for (int i = 0; i < 4; i++) {
    int2 o = ((passIdx & 1u) == 1u) ? crossOffs[i] : diagOffs[i];
    int2 qpx = int2(gid) + o * step;
    if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
    float4 qp = gPosId.read(uint2(qpx));
    if (wrUnpackKind(qp.w) != 1u) continue;
    float3 dPos = qp.xyz - p;
    float wz = exp(-abs(dot(dPos, ng)) / sigmaPlane - length(dPos) / sigmaWorld);
    float4 qNorm = gNorm.read(uint2(qpx));
    if (dot(wrOctDecode(qNorm.zw), ng) < 0.8f) continue;
    float3 qn = wrOctDecode(qNorm.xy);
    float wn44 = pow(max(dot(n, qn), 0.0f), 44.0f);
    float4 dq = diffIn.read(uint2(qpx));
    float wd = 0.175f * wz * wn44 * exp(-abs(dLumC - wrDiffuseFilterLuma(dq, tracedHdr)) / sigmaDiff);
    dSum += dq * wd; dW += wd;
    if (filterVis) {
      float2 vq = visIn.read(uint2(qpx)).rg;
      float wv = 0.175f * wz * wn44 * exp(-abs(vCenter.r - vq.r) / sigmaVis);
      vSum += vq.r * wv; vvSum += vq.g * wv * wv; vW += wv;
    }
  }
  diffOut.write(dSum / max(dW, 1e-6f), gid);
  float vVarNext = max(vvSum / max(vW * vW, 1e-6f), (hLen.x < 2.0f) ? vCenter.g * 0.55f : 0.0f);
  visOut.write(filterVis ? float4(vSum / max(vW, 1e-6f), vVarNext, 0.0f, 0.0f)
                         : float4(vCenter, 0.0f, 0.0f), gid);
}

// ============================================================================
// PASS 6: Zero-Variance Control-Variate Re-Modulation + Halton TAAU + PBR-Neutral Present
// ============================================================================

inline float3 wrReModulate(uint2 at, constant WrUniforms& u,
                           texture2d<float, access::read> gPosId,
                           texture2d<float, access::read> gNorm,
                           texture2d<float, access::read> gMat,
                           texture2d<float, access::read> diffFilt,
                           texture2d<float, access::read> specFilt,
                           texture2d<float, access::sample> envMips,
                           texture2d<float, access::read> diIn,
                           texture2d<float, access::read> visFilt,
                           device const WrMaterialGpu* materials,
                           texture2d<float, access::read> diffHist,
                           texture2d<float, access::read> skyHist,
                           texture2d<float, access::read> rawAcc) {
  float4 posId = gPosId.read(at);
  uint kind = wrUnpackKind(posId.w);
  bool clay = (u.flags.w & 1u) != 0u;
  bool studioRig = (u.flags.w & 2u) != 0u;

  if (kind == 0u) {
    if (studioRig) return u.background.rgb;
    if (clay) return float3(0.015f, 0.016f, 0.018f);
    float2 sub = float2(0.5f) - u.jitter.xy;
    float sx = (float(at.x) + sub.x) / float(u.size.x) * 2.0f - 1.0f;
    float sy = 1.0f - (float(at.y) + sub.y) / float(u.size.y) * 2.0f;
    float3 dir = normalize(u.forward.xyz + u.right.xyz * (sx * u.eye.w * u.right.w) + u.up.xyz * (sy * u.eye.w));
    return wrSampleSky(dir, u, envMips, true, 0.0f, true);
  }
  if (kind == 3u) {
    float4 df = diffFilt.read(at);
    float skyPow = studioRig ? 0.587f : 0.65f;
    float shadow = saturate(df.r) * pow(saturate(df.g), skyPow);
    if (studioRig) return u.background.rgb * shadow;
    float2 sub = float2(0.5f) - u.jitter.xy;
    float sx = (float(at.x) + sub.x) / float(u.size.x) * 2.0f - 1.0f;
    float sy = 1.0f - (float(at.y) + sub.y) / float(u.size.y) * 2.0f;
    float3 dir = normalize(u.forward.xyz + u.right.xyz * (sx * u.eye.w * u.right.w) + u.up.xyz * (sy * u.eye.w));
    return wrSampleSky(dir, u, envMips, false, 0.0f) * shadow;
  }
  if (kind == 4u) return max(gMat.read(at).rgb, float3(0.0f));
  if (kind == 2u) return max(specFilt.read(at).rgb, float3(0.0f));

  float3 p = posId.xyz;
  float4 np = gNorm.read(at);
  float3 n = wrOctDecode(np.xy);
  float4 mv = gMat.read(at);
  float3 base = mv.rgb * mv.rgb;
  float rough = mv.a;
  float metal = wrUnpackMetal(posId.w);
  float coatP = wrUnpackCoat(posId.w);
  float3 v = normalize(u.eye.xyz - p);
  float nv = max(dot(n, v), 1e-4f);
  float coat;
  float3 fb, diffAlbedo, specAlbedo;
  wrBrdfParams(base, rough, metal, coatP, nv, coat, fb, diffAlbedo, specAlbedo);

  // 1. Denoised diffuse transport and ray-traced sky visibility.
  float4 ind = diffFilt.read(at);
  const bool tracedHdr = wrTracedHdrDiffuse(u);
  const bool showBounce = (u.flags.w & 64u) == 0u;
  float3 indirectRgb = max(ind.rgb, float3(0.0f));
  if (u.outSize.w != 0u && u.size.w > 1u) {
    // Progressive denoising: weight the pixel's own raw mean by its sample count, so the result converges to it.
    float4 raw = rawAcc.read(at);
    // With weights t the sum of weights over n samples taken up to frame T is about n * T / 2.
    float samples = 2.0f * raw.a / float(u.size.w);
    // Half weight at 32 own samples (about 256 frames): before that the filtered estimate has far less noise,
    // after it the per-pixel mean takes over and removes what the filter moved across edges.
    if (raw.a > 0.0f) indirectRgb = mix(indirectRgb, max(raw.rgb / raw.a, float3(0.0f)), samples / (samples + 32.0f));
  }
  float3 bounceRgb = (!tracedHdr && showBounce) ? indirectRgb : float3(0.0f);
  float skyVis = saturate(ind.a);
  const bool noReflections = (u.flags.w & 128u) != 0u;

  // 2. Crisp full-res direct lighting modulated by 4-pass variance-guided edge-stopped Shadow A-Trous!
  float4 di = diIn.read(at);
  float visEst = saturate(visFilt.read(at).r);

  float3 F0 = mix(float3(0.04f), base, metal);
  // Clear coat is its own dielectric lobe at the material's clearcoatRoughness over an unchanged base lobe.
  const float coatRough = (coatP > 1e-3f) ? wrCoatRoughness(materials[wrUnpackMat(posId.w)]) : 0.05f;
  // Sebastien Lagarde roughness-aware IBL Fresnel: prevents white grazing rim glow on rough foliage, hedges, and stone!
  float f5 = pow(saturate(1.0f - nv), 5.0f);
  float coatIbl = coatP * (0.04f + (max(1.0f - 0.08f, 0.04f) - 0.04f) * f5);
  float3 fbIbl = F0 + (max(float3(1.0f - rough), F0) - F0) * f5;
  if ((u.flags.w & 4096u) != 0u) {
    // BM_WR_ENV_FIS bit 8: split-sum DFG (tabulated, wrDfgLookup) with multiple-scattering energy compensation
    // (Fdez-Aguera 2019). Schlick alone made rough dielectric IBL specular ~3x Cycles on a white quad.
    // Tabulated exact albedo: Schlick for metals, the dielectric Fresnel for the rest, then multiple-scattering
    // energy compensation (Fdez-Aguera 2019) with the lobe's own F=1 albedo.
    float3 dfg = wrDfgLookup(rough, nv);
    float eSs = max(dfg.x + dfg.y, 1e-3f);
    float3 fSs = mix(float3(dfg.z), F0 * dfg.x + dfg.y, metal);
    fbIbl = fSs * (1.0f + F0 * (1.0f / eSs - 1.0f));
  }
  float3 baseIblAlbedo = (1.0f - coatIbl) * fbIbl;
  float3 specIblAlbedo = min(float3(coatIbl) + baseIblAlbedo, float3(1.0f));
  float3 diffIblAlbedo = base * (1.0f - metal) * (1.0f - specIblAlbedo);

  float3 directDiff = float3(0.0f);
  float3 directSpecBase = float3(0.0f);
  float3 directSpecCoat = float3(0.0f);

  if (!studioRig) {
    float nlSun = max(dot(n, u.sun.xyz), 0.0f);
    float sunPow = clay ? min(u.sun.w, 4.4f) : u.sun.w;
    float3 sunColor = clay ? float3(1.0f, 0.99f, 0.97f) : wrSunTint(u, float3(1.0f, 0.97f, 0.91f));
    directDiff = sunColor * (sunPow * nlSun * visEst / kWrPi);
    if (!clay && nlSun > 1e-4f && visEst > 1e-3f) {
      directSpecBase = sunColor * (sunPow * visEst * wrGgxSpecTerm(n, v, u.sun.xyz, rough) * 0.42f);
      if (coatP > 1e-3f) directSpecCoat = sunColor * (sunPow * visEst * wrGgxSpecTerm(n, v, u.sun.xyz, coatRough) * 0.42f);
    }
  } else {
    // White studio exact analytical 4-softbox sumE * 4-pass Shadow A-Trous visibility!
    directDiff = float3(max(di.r, 0.0f) * visEst);
    if (!clay && visEst > 1e-3f) {
      float sumBase = 0.0f, sumCoat = 0.0f;
      for (int i = 0; i < 4; i++) {
        sumBase += u.studioLights[i].w * wrGgxSpecTerm(n, v, u.studioLights[i].xyz, max(rough, 0.14f)) * 0.12f;
        if (coatP > 1e-3f) sumCoat += u.studioLights[i].w * wrGgxSpecTerm(n, v, u.studioLights[i].xyz, max(coatRough, 0.14f)) * 0.12f;
      }
      directSpecBase = float3(sumBase * visEst);
      directSpecCoat = float3(sumCoat * visEst);
    }
  }

  // 3. Physical HDR integrates visible sky and surface bounce together. The other looks use scalar sky transfer.
  const bool plainDiffuse = (u.flags.w & 2048u) != 0u;
  float3 skyTransfer = (studioRig || clay || plainDiffuse) ? float3(skyVis)
                                           : wrMultiBounceAo(mix(skyVis, pow(skyVis, 0.72f), 0.55f), base);
  float3 iblDiff = tracedHdr ? indirectRgb : wrSampleDiffuseIbl(n, u, envMips) * skyTransfer;
  if (u.params.w == 1u) return wrSampleDiffuseIbl(n, u, envMips);  // BM_WR_DEBUG_VIEW=1: diffuse IBL radiance
  if (u.params.w == 2u) return float3(skyVis);                    // BM_WR_DEBUG_VIEW=2: sky visibility
  if (u.params.w == 3u) return n * 0.5f + 0.5f;                   // BM_WR_DEBUG_VIEW=3: shading normal
  if (u.params.w == 4u) return showBounce ? indirectRgb : float3(0.0f);  // BM_WR_DEBUG_VIEW=4: traced diffuse bounce
  float3 diffuseOut = diffIblAlbedo * (directDiff + iblDiff + bounceRgb * ((studioRig || clay || plainDiffuse) ? 1.0f : 1.35f));

  // 4. Specular: coat lobe + base lobe. Each is the pre-filtered IBL (with Lagarde specular occlusion) unless the
  //    denoised RT reflection in specFilt holds it: the coat lobe on coated pixels, else the base lobe, blended by
  //    wrSpecTraceWeight so there is no hard switch between the two estimators.
  float3 specOutCol = float3(0.0f);
  if (!clay) {
    float4 sp = specFilt.read(at);
    float3 baseInd = float3(0.0f), coatInd = float3(0.0f);
    if (!noReflections) {
      float3 rDir = reflect(-v, n);
      float specAo = saturate(skyVis * 1.15f + wrLum(bounceRgb) * 0.30f);
      float3 specSkyTransfer = float3(1.0f);
      float3 bounceOnly = bounceRgb;
      if (tracedHdr) {
        float3 totalHistory = max(diffHist.read(at).rgb, float3(0.0f));
        float3 skyHistory = max(skyHist.read(at).rgb, float3(0.0f));
        float3 skyShare = saturate(skyHistory / max(totalHistory, float3(1e-6f)));
        float3 visibleSky = indirectRgb * skyShare;
        bounceOnly = indirectRgb - visibleSky;
        // An opening can reveal dim sky while hiding the bright part in the prefiltered reflection.
        // Bound the visibility of that lookup by the radiance that actually reached this surface.
        float3 unoccludedSky = wrSampleDiffuseIbl(n, u, envMips);
        specSkyTransfer = saturate(visibleSky / max(unoccludedSky, float3(1e-6f)));
        if (u.params.w == 9u) return 1.0f - skyShare;
        if (u.params.w == 10u) return saturate(1.0f - unoccludedSky * skyVis / max(indirectRgb, float3(1e-6f)));
      }
      // With BM_WR_ENV_FIS the lookup uses the lobe's dominant direction (Lagarde & de Rousiers 2014): a rough
      // lobe leans from the mirror direction toward the normal, so a rough sphere's far side is not lit from behind.
      const bool fisEnv = (u.flags.w & 1024u) != 0u;
      float aB = rough * rough, aC = coatRough * coatRough;
      float3 rBase = fisEnv ? normalize(mix(n, rDir, (1.0f - aB) * (sqrt(1.0f - aB) + aB))) : rDir;
      float3 rCoat = fisEnv ? normalize(mix(n, rDir, (1.0f - aC) * (sqrt(1.0f - aC) + aC))) : rDir;
      // Use the conditional mean of the traced surface bounce over directions hidden from sky.
      float3 surroundL = bounceOnly / max(1.0f - skyVis, 0.05f);
      baseInd = wrSampleSpecIbl(rBase, rough, u, envMips) * min(specSkyTransfer, float3(wrSpecOcclusion(nv, specAo, rough)))
                + surroundL * (1.0f - wrSpecOcclusion(nv, skyVis, rough));
      if (coatP > 1e-3f) {
        coatInd = wrSampleSpecIbl(rCoat, coatRough, u, envMips) * min(specSkyTransfer, float3(wrSpecOcclusion(nv, specAo, coatRough)))
                  + surroundL * (1.0f - wrSpecOcclusion(nv, skyVis, coatRough));
      }
      float wTrace = wrSpecTraceWeight(rough, metal, coatP, tracedHdr, u.outSize.w != 0u);
      if (sp.a >= 0.0f && wTrace > 0.0f) {
        float3 traced = max(sp.rgb, float3(0.0f));
        if (coatP > 0.35f) coatInd = traced;
        else baseInd = mix(baseInd, traced, wTrace);
      }
    }
    if ((u.flags.w & 4096u) != 0u && !studioRig) {
      // Physical sun specular: Fresnel at the sun's half vector, not the hemisphere-averaged IBL albedo, and no
      // 0.42 damping (rough dielectric cube under spruit_sunrise: 3.5x too dim against Cycles).
      float vh = saturate(dot(v, normalize(v + u.sun.xyz)));
      float coatSun = coatP * ptSchlick(0.04f, vh);
      float3 baseSun = (1.0f - coatSun) * ptSchlick3(F0, vh);
      specOutCol = coatSun * directSpecCoat * (1.0f / 0.42f) + coatIbl * coatInd +
                   baseSun * directSpecBase * (1.0f / 0.42f) + baseIblAlbedo * baseInd;
    } else {
      specOutCol = coatIbl * (directSpecCoat + coatInd) + baseIblAlbedo * (directSpecBase + baseInd);
    }
  }
  // BM_WR_DEBUG_VIEW 5..8 split the shaded pixel for reference comparisons (Cycles DiffDir/DiffInd/Gloss passes):
  // 5 diffuse lighting without colour (sun + visible sky + bounce), 6 specular radiance, 7 diffuse albedo, 8 sun only.
  if (u.params.w == 5u) return directDiff + iblDiff + bounceRgb * ((studioRig || clay || plainDiffuse) ? 1.0f : 1.35f);
  if (u.params.w == 6u) return specOutCol;
  // 11 specular albedo (Fresnel-weighted reflectance), 12 incoming light of the base lobe (Cycles GlossyColor / light).
  if (u.params.w == 11u) return coatIbl + baseIblAlbedo;
  if (u.params.w == 12u) return specOutCol / max(coatIbl + baseIblAlbedo, float3(1e-4f));
  if (u.params.w == 7u) return diffIblAlbedo;
  if (u.params.w == 8u) return directDiff;
  // 5. KHR_materials_sheen: a Charlie lobe over the base (energy-conserving layering: base * (1 - max(sc) * E)).
  //    Lit by the sun/studio lights directly and by the same diffuse irradiance the base sees.
  if (!clay) {
    device const WrMaterialGpu& mSheen = materials[wrUnpackMat(posId.w)];
    float3 sc = mSheen.sheen.rgb;
    if (wrMax3(sc) > 1e-4f) {
      float sr = clamp(mSheen.sheen.w, 0.05f, 1.0f);
      float eV = wrSheenAlbedo(nv, sr);
      float3 sheenDirect = float3(0.0f);
      if (!studioRig) {
        float sunPow = u.sun.w;
        sheenDirect = wrSunTint(u, float3(1.0f, 0.97f, 0.91f)) * (sunPow * visEst * wrSheenTerm(n, v, u.sun.xyz, sr));
      } else if (visEst > 1e-3f) {
        float sum = 0.0f;
        for (int i = 0; i < 4; i++) sum += u.studioLights[i].w * wrSheenTerm(n, v, u.studioLights[i].xyz, max(sr, 0.14f)) * 0.12f;
        sheenDirect = float3(sum * visEst);
      }
      float3 sheenInd = eV * (iblDiff + bounceRgb * (studioRig ? 1.0f : 1.35f));
      float scale = 1.0f - wrMax3(sc) * eV;
      return (diffuseOut + specOutCol) * scale + sc * (sheenDirect + sheenInd);
    }
  }
  return diffuseOut + specOutCol;
}

kernel void wrReModulateTrace(
    constant WrUniforms& u [[buffer(0)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> gMat [[texture(2)]],
    texture2d<float, access::read> diffFilt [[texture(3)]],
    texture2d<float, access::read> specFilt [[texture(4)]],
    texture2d<float, access::sample> envMips [[texture(5)]],
    texture2d<float, access::write> colorOut [[texture(6)]],
    texture2d<float, access::read> diIn [[texture(7)]],
    texture2d<float, access::read> visFilt [[texture(8)]],
    texture2d<float, access::read> diffHist [[texture(9)]],
    texture2d<float, access::read> skyHist [[texture(10)]],
    texture2d<float, access::read> rawAcc [[texture(11)]],
    device const WrMaterialGpu* materials [[buffer(1)]],
    uint2 gid [[thread_position_in_grid]]) {
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;
  uint kind = wrUnpackKind(gPosId.read(gid).w);
  float3 rgb = wrReModulate(gid, u, gPosId, gNorm, gMat, diffFilt, specFilt, envMips, diIn, visFilt, materials, diffHist, skyHist, rawAcc);
  colorOut.write(float4(max(rgb, float3(0.0f)), float(kind)), gid);
}

// MetalFX denoiser guides (live view, BM_WR_MFX=1): world-space normal, diffuse and specular albedo, roughness.
// Background and emitter pixels get albedo 1, so the denoiser passes their colour through.
kernel void wrMfxGuides(
    constant WrUniforms& u [[buffer(0)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> gMat [[texture(2)]],
    texture2d<float, access::write> normalOut [[texture(3)]],
    texture2d<float, access::write> diffAlbOut [[texture(4)]],
    texture2d<float, access::write> specAlbOut [[texture(5)]],
    texture2d<float, access::write> roughOut [[texture(6)]],
    uint2 gid [[thread_position_in_grid]]) {
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;
  float4 posId = gPosId.read(gid);
  uint kind = wrUnpackKind(posId.w);
  if (kind != 1u) {
    normalOut.write(float4(0.0f, 0.0f, 1.0f, 0.0f), gid);
    diffAlbOut.write(float4(1.0f), gid);
    specAlbOut.write(float4(0.0f), gid);
    roughOut.write(float4(1.0f), gid);
    return;
  }
  float3 n = wrOctDecode(gNorm.read(gid).xy);
  float4 mv = gMat.read(gid);
  float3 base = mv.rgb * mv.rgb;
  float rough = mv.a;
  float3 v = normalize(u.eye.xyz - posId.xyz);
  float nv = max(dot(n, v), 1e-4f);
  float coat;
  float3 fb, diffAlbedo, specAlbedo;
  wrBrdfParams(base, rough, wrUnpackMetal(posId.w), wrUnpackCoat(posId.w), nv, coat, fb, diffAlbedo, specAlbedo);
  normalOut.write(float4(n, 0.0f), gid);
  diffAlbOut.write(float4(max(diffAlbedo, float3(0.02f)), 1.0f), gid);
  specAlbOut.write(float4(specAlbedo, 1.0f), gid);
  roughOut.write(float4(rough), gid);
}

// The display history is on an unjittered grid. Check each bilinear color tap
// against the surface stored on the previous frame's jittered trace grid.
inline float4 wrGatherDisplayHistory(float2 prevUv, uint2 center, constant WrUniforms& u,
                                     texture2d<float, access::read> taaPrev,
                                     texture2d<float, access::read> gPosId, texture2d<float, access::read> gNorm,
                                     texture2d<float, access::read> prevPosId, texture2d<float, access::read> prevNorm) {
  if (!all(prevUv >= 0.0f) || !all(prevUv < 1.0f)) return float4(0.0f);
  float4 p = gPosId.read(center);
  uint kind = wrUnpackKind(p.w);
  if (kind == 0u) return float4(0.0f);  // Sky has no G-buffer motion vector.
  float4 norm = gNorm.read(center);
  float3 n = wrOctDecode(norm.xy), ng = wrOctDecode(norm.zw);
  float footprint = wrSurfaceFootprint(p.xyz, u);
  float viewDist = max(length(p.xyz - u.eye.xyz), 1e-3f);
  float2 pos = prevUv * float2(u.outSize.xy) - 0.5f;
  int2 base = int2(floor(pos));
  float2 f = fract(pos);
  float2 traceScale = float2(u.size.xy) / float2(u.outSize.xy);
  float3 sum = float3(0.0f);
  float weight = 0.0f;
  for (int k = 0; k < 4; ++k) {
    int2 offset = int2(k & 1, k >> 1);
    int2 tap = base + offset;
    if (any(tap < 0) || any(tap >= int2(u.outSize.xy))) continue;
    float w = (offset.x ? f.x : 1.0f - f.x) * (offset.y ? f.y : 1.0f - f.y);
    if (w <= 0.0f) continue;
    int2 traceTap = int2(floor((float2(tap) + 0.5f) * traceScale + u.jitter.zw));
    if (any(traceTap < 0) || any(traceTap >= int2(u.size.xy))) continue;
    uint2 q = uint2(traceTap);
    float4 oldPos = prevPosId.read(q);
    if (wrUnpackKind(oldPos.w) != kind ||
        !wrSameHistorySurface(kind, p, n, ng, oldPos, prevNorm.read(q), footprint, viewDist)) continue;
    sum += taaPrev.read(uint2(tap)).rgb * w;
    weight += w;
  }
  return float4(sum / max(weight, 1e-6f), weight);
}

kernel void wrResolveTaau(
    constant WrUniforms& u [[buffer(0)]],
    texture2d<float, access::sample> colorTrace [[texture(0)]],
    texture2d<float, access::read> gMotion [[texture(1)]],
    texture2d<float, access::read> taaPrev [[texture(2)]],
    texture2d<float, access::write> taaOut [[texture(3)]],
    texture2d<float, access::read> gPosId [[texture(4)]],
    texture2d<float, access::read> gNorm [[texture(5)]],
    texture2d<float, access::read> prevPosId [[texture(6)]],
    texture2d<float, access::read> prevNorm [[texture(7)]],
    uint2 gid [[thread_position_in_grid]]) {
  if (gid.x >= u.outSize.x || gid.y >= u.outSize.y) return;

  // Debug View: Per-Pixel Screen-Space Motion Vectors (angle -> vivid hue, pixel speed -> brightness).
  if ((u.flags.w & 32u) != 0u) {
    float2 outUv = (float2(gid) + 0.5f) / float2(u.outSize.xy);
    int2 tPx = clamp(int2(outUv * float2(u.size.xy)), int2(0), int2(u.size.xy) - 1);
    float2 mv = gMotion.read(uint2(tPx)).xy * float2(u.outSize.xy);  // pixels/frame (prev - cur)
    float speed = length(mv);
    float3 col = float3(0.0f);
    if (speed > 0.05f) {
      float ang = atan2(-mv.y, -mv.x);  // motion direction: +X red, +Y down green, -X cyan, -Y up purple
      float h = fract(ang / (2.0f * kWrPi) + 1.0f);
      float3 rgb = saturate(abs(fract(h + float3(0.0f, 2.0f / 3.0f, 1.0f / 3.0f)) * 6.0f - 3.0f) - 1.0f);
      float mag = saturate(speed / 8.0f);
      col = rgb * (0.15f + 2.2f * mag);
    }
    taaOut.write(float4(col, 1.0f), gid);
    return;
  }

  float2 outSizeF = float2(u.outSize.xy);
  float2 traceSizeF = float2(u.size.xy);
  int2 traceSizeI = int2(u.size.xy);
  bool native1to1 = (u.outSize.z == 0u);
  bool still = (u.size.w > 1u);

  if (native1to1) {
    float4 tap = colorTrace.read(gid);
    float3 cur = tap.rgb;
    if (u.flags.y == 0u) { taaOut.write(float4(cur, 1.0f), gid); return; }
    if (still) {
      float3 prev = taaPrev.read(gid).rgb;
      uint n = min(u.size.w, max(u.params.x, 64u));
      uint kind = uint(round(tap.a));
      float alpha = (kind == 2u) ? (1.0f / float(n)) : (n <= 12u ? (2.0f / float(n + 1u)) : (1.0f / float(n - 5u)));
      // Converge mode: alpha 2 / (n + 1) weights frame t by t, so the frames before the cache has filled fade out.
      if (u.outSize.w != 0u) alpha = 2.0f / float(n + 1u);
      taaOut.write(float4(mix(prev, cur, alpha), 1.0f), gid);
      return;
    }
    float2 outUv = (float2(gid) + 0.5f) / outSizeF;
    float2 prevUv = outUv + gMotion.read(gid).xy;
    float4 history = wrGatherDisplayHistory(prevUv, gid, u, taaPrev, gPosId, gNorm, prevPosId, prevNorm);
    float3 out = cur;
    if (history.a > 0.0f) {
      float3 m1 = float3(0.0f), m2 = float3(0.0f);
      for (int dy = -1; dy <= 1; dy++) {
        for (int dx = -1; dx <= 1; dx++) {
          int2 q = clamp(int2(gid) + int2(dx, dy), int2(0), traceSizeI - 1);
          float3 y = rtptRgbToYCoCg(colorTrace.read(uint2(q)).rgb);
          m1 += y; m2 += y * y;
        }
      }
      float3 mean = m1 * (1.0f / 9.0f), sd = sqrt(max(m2 * (1.0f / 9.0f) - mean * mean, float3(0.0f)));
      float3 prevY = clamp(rtptRgbToYCoCg(history.rgb), mean - sd * 1.25f, mean + sd * 1.25f);
      out = max(mix(cur, rtptYCoCgToRgb(prevY), 0.80f * history.a), float3(0.0f));
    }
    taaOut.write(float4(out, 1.0f), gid);
    return;
  }

  // Zero-blur Direct-Hit Sub-Pixel Halton TAAU!
  float2 scaleOut = outSizeF / traceSizeF;
  float2 outUv = (float2(gid) + 0.5f) / outSizeF;
  float2 tPosJit = outUv * traceSizeF + u.jitter.xy;
  int2 tNear = clamp(int2(floor(tPosJit)), int2(0), traceSizeI - 1);
  float4 nearTap = colorTrace.read(uint2(tNear));
  float2 dOut = (tPosJit - (float2(tNear) + 0.5f)) * scaleOut;
  float dOut2 = dot(dOut, dOut);

  if (still && u.flags.y != 0u) {
    float4 prevState = taaPrev.read(gid);
    float prevW = prevState.a;
    if (dOut2 < 0.52f) {
      bool isGlass = (uint(round(nearTap.a)) == 2u);
      float sampleW = exp(-3.4f * dOut2);
      if (prevW < 0.08f) { taaOut.write(float4(max(nearTap.rgb, float3(0.0f)), sampleW), gid); return; }
      if (!isGlass && u.size.w <= 12u) prevW *= 0.88f;
      prevW = min(prevW, max(float(u.params.x), 64.0f));
      float newW = prevW + sampleW;
      taaOut.write(float4(max(mix(prevState.rgb, nearTap.rgb, sampleW / newW), float3(0.0f)), newW), gid);
      return;
    }
    if (prevW >= 0.08f) { taaOut.write(prevState, gid); return; }
    float3 cMin = nearTap.rgb, cMax = nearTap.rgb;
    for (int dy = -1; dy <= 1; dy++)
      for (int dx = -1; dx <= 1; dx++) {
        float3 c = colorTrace.read(uint2(clamp(tNear + int2(dx, dy), int2(0), traceSizeI - 1))).rgb;
        cMin = min(cMin, c); cMax = max(cMax, c);
      }
    float3 cr = clamp(rtptSampleCatmullRom5(colorTrace, tPosJit / traceSizeF, traceSizeF), cMin, cMax);
    taaOut.write(float4(max(mix(prevState.rgb, cr, 0.35f), float3(0.0f)), prevW), gid);
    return;
  }

  // Fast 5-tap cross neighborhood clamp (halves Retina TAAU texture bandwidth during live camera flight!).
  float3 cMin = nearTap.rgb, cMax = nearTap.rgb;
  float3 y0 = rtptRgbToYCoCg(nearTap.rgb);
  float3 m1 = y0, m2 = y0 * y0;
  bool studioBg = ((u.flags.w & 2u) != 0u);
  bool allStudioSky = studioBg && (uint(round(nearTap.a)) == 0u);
  const int2 cOffs[4] = {int2(1, 0), int2(-1, 0), int2(0, 1), int2(0, -1)};
  for (int i = 0; i < 4; i++) {
    int2 tidx = clamp(tNear + cOffs[i], int2(0), traceSizeI - 1);
    float4 tTap = colorTrace.read(uint2(tidx));
    if (uint(round(tTap.a)) != 0u) allStudioSky = false;
    float3 c = tTap.rgb;
    cMin = min(cMin, c); cMax = max(cMax, c);
    float3 y = rtptRgbToYCoCg(c);
    m1 += y; m2 += y * y;
  }
  if (allStudioSky) {
    taaOut.write(float4(u.background.rgb, 1.0f), gid);
    return;
  }
  float3 curCR = clamp(rtptSampleCatmullRom5(colorTrace, tPosJit / traceSizeF, traceSizeF), cMin, cMax);
  float onCenter = (dOut2 < 0.45f) ? exp(-3.5f * dOut2) : 0.0f;
  float3 cur = mix(curCR, nearTap.rgb, onCenter * 0.70f);
  if (u.flags.y == 0u) { taaOut.write(float4(max(cur, float3(0.0f)), 0.02f), gid); return; }
  float3 out = cur;
  float2 prevUv = outUv + gMotion.read(uint2(tNear)).xy;
  float4 history = wrGatherDisplayHistory(prevUv, uint2(tNear), u, taaPrev, gPosId, gNorm, prevPosId, prevNorm);
  if (history.a > 0.0f) {
    float3 mean = m1 * 0.20f, sd = sqrt(max(m2 * 0.20f - mean * mean, float3(0.0f)));
    float3 prevY = clamp(rtptRgbToYCoCg(history.rgb), mean - sd * 1.25f, mean + sd * 1.25f);
    out = max(mix(cur, rtptYCoCgToRgb(prevY), mix(0.91f, 0.76f, onCenter) * history.a), float3(0.0f));
  }
  taaOut.write(float4(out, mix(0.02f, 0.5f, history.a)), gid);
}

// Narkowicz 2015 fit of the ACES RRT+ODT.
inline float3 wrAcesFitted(float3 x) {
  x *= 0.6f;
  return saturate((x * (2.51f * x + 0.03f)) / (x * (2.43f * x + 0.59f) + 0.14f));
}

// curve: 0 = the look's own curve (PBR-Neutral, or clip for the studio rig), 1 = ACES, 2 = clip.
inline float3 wrToneMap(float3 hdr, float expScale, bool studioRig, uint curve = 0u) {
  float3 scaled = max(hdr, float3(0.0f)) * expScale;
  if (curve == 1u) return wrAcesFitted(scaled);
  if (curve == 2u) return saturate(scaled);
  return studioRig ? saturate(scaled) : wrPbrNeutral(scaled);
}

// Contrast about display mid-grey and saturation about luma, in gamma-2.2 display space.
inline float3 wrGrade(float3 lin, float contrast, float saturation) {
  if (abs(contrast - 1.0f) < 1e-4f && abs(saturation - 1.0f) < 1e-4f) return lin;
  float3 d = pow(saturate(lin), float3(1.0f / 2.2f));
  d = (d - 0.5f) * contrast + 0.5f;
  float l = dot(d, float3(0.2126f, 0.7152f, 0.0722f));
  d = mix(float3(l), d, saturation);
  return pow(saturate(d), float3(2.2f));
}

// Must match WrCineGpu in world_rtpt.mm field for field.
struct WrCine {
  float4 fog;        // x: extinction at the base height (1/world unit), y: height falloff (1/world unit),
                     // z: base height (world y), w: Henyey-Greenstein g
  float4 fogAlbedo;  // rgb: scattering albedo, w: distance the sky is fogged over (world units)
  float4 sunE;       // rgb: sun irradiance (tinted) that the fog scatters, w: unused
  float4 shafts;     // x: strength, y: facing fade (0..1), zw: unused
  float4 bloom;      // x: strength, y: mip levels, zw: unused
  float4 lift;       // rgb: lift, w: 1 when the grade is on
  float4 gamma;      // rgb: gamma
  float4 gain;       // rgb: gain
};

// Lift / gamma / gain in display (gamma 2.2) space, after the tone curve.
inline float3 wrLiftGammaGain(float3 lin, constant WrCine& c) {
  float3 d = pow(saturate(lin), float3(1.0f / 2.2f));
  d = c.gain.rgb * (d + c.lift.rgb * (1.0f - d));
  d = pow(max(d, float3(0.0f)), 1.0f / max(c.gamma.rgb, float3(0.05f)));
  return pow(saturate(d), float3(2.2f));
}

fragment float4 wrPresentFragment(
    ScreenOut in [[stage_in]],
    constant WrUniforms& u [[buffer(0)]],
    constant WrCine& cine [[buffer(1)]],
    texture2d<float> resolved [[texture(0)]]) {
  uint2 at = uint2(in.position.xy);
  if (at.x >= u.outSize.x || at.y >= u.outSize.y) return float4(0.0f, 0.0f, 0.0f, 1.0f);
  bool clay = (u.flags.w & 1u) != 0u;
  float expScale = clay ? min(u.sky.z, 1.05f) : u.sky.z;
  bool studioRig = (u.flags.w & 2u) != 0u;
  uint curve = uint(round(u.grade.z));
  float3 out = wrToneMap(resolved.read(at).rgb, expScale, studioRig, curve);

  // Instant-1SPP Sub-Pixel Morphological Edge AA (FXAA-Lite):
  // Active ONLY on Frame 1-2 (orbiting, live flight, 1-SPP shots), drops to 0.0 once Halton TAA settles >= 3 spp!
  if (u.size.w <= 2u && u.outSize.x > 4u && u.outSize.y > 4u) {
    int2 sizeI = int2(u.outSize.xy);
    int2 p = int2(at);
    float3 cN = wrToneMap(resolved.read(uint2(clamp(p + int2(0, -1), int2(0), sizeI - 1))).rgb, expScale, studioRig, curve);
    float3 cS = wrToneMap(resolved.read(uint2(clamp(p + int2(0,  1), int2(0), sizeI - 1))).rgb, expScale, studioRig, curve);
    float3 cW = wrToneMap(resolved.read(uint2(clamp(p + int2(-1, 0), int2(0), sizeI - 1))).rgb, expScale, studioRig, curve);
    float3 cE = wrToneMap(resolved.read(uint2(clamp(p + int2( 1, 0), int2(0), sizeI - 1))).rgb, expScale, studioRig, curve);
    float lC = rtptPerceptualLuma(out);
    float lN = rtptPerceptualLuma(cN), lS = rtptPerceptualLuma(cS);
    float lW = rtptPerceptualLuma(cW), lE = rtptPerceptualLuma(cE);
    float lMax = max(lC, max(max(lN, lS), max(lW, lE)));
    float lMin = min(lC, min(min(lN, lS), min(lW, lE)));
    float lRange = lMax - lMin;
    if (lRange > max(0.055f, lMax * 0.11f)) {
      float lNW = rtptPerceptualLuma(wrToneMap(resolved.read(uint2(clamp(p + int2(-1, -1), int2(0), sizeI - 1))).rgb, expScale, studioRig, curve));
      float lNE = rtptPerceptualLuma(wrToneMap(resolved.read(uint2(clamp(p + int2( 1, -1), int2(0), sizeI - 1))).rgb, expScale, studioRig, curve));
      float lSW = rtptPerceptualLuma(wrToneMap(resolved.read(uint2(clamp(p + int2(-1,  1), int2(0), sizeI - 1))).rgb, expScale, studioRig, curve));
      float lSE = rtptPerceptualLuma(wrToneMap(resolved.read(uint2(clamp(p + int2( 1,  1), int2(0), sizeI - 1))).rgb, expScale, studioRig, curve));
      float2 dir;
      dir.x = -((lNW + lNE) - (lSW + lSE));
      dir.y =  ((lNW + lSW) - (lNE + lSE));
      float dirReduce = max((lNW + lNE + lSW + lSE) * 0.03125f, 1.0f / 128.0f);
      float rcpDirMin = 1.0f / (min(abs(dir.x), abs(dir.y)) + dirReduce);
      dir = clamp(dir * rcpDirMin, float2(-2.0f), float2(2.0f));
      constexpr sampler linS(coord::normalized, filter::linear, address::clamp_to_edge);
      float2 invSz = 1.0f / float2(u.outSize.xy);
      float2 uv = (float2(at) + 0.5f) * invSz;
      float3 rgbA = 0.5f * (wrToneMap(resolved.sample(linS, uv + dir * (invSz * (1.0f / 3.0f - 0.5f))).rgb, expScale, studioRig, curve) +
                            wrToneMap(resolved.sample(linS, uv + dir * (invSz * (2.0f / 3.0f - 0.5f))).rgb, expScale, studioRig, curve));
      float3 rgbB = 0.5f * rgbA + 0.25f * (wrToneMap(resolved.sample(linS, uv - dir * (invSz * 0.5f)).rgb, expScale, studioRig, curve) +
                                           wrToneMap(resolved.sample(linS, uv + dir * (invSz * 0.5f)).rgb, expScale, studioRig, curve));
      float lB = rtptPerceptualLuma(rgbB);
      float lMin9 = min(lMin, min(min(lNW, lNE), min(lSW, lSE)));
      float lMax9 = max(lMax, max(max(lNW, lNE), max(lSW, lSE)));
      float3 aa = (lB < lMin9 || lB > lMax9) ? rgbA : rgbB;
      float aaBlend = (u.size.w <= 1u) ? 0.85f : 0.40f;
      out = mix(out, aa, aaBlend);
    }
  }
  float3 graded = wrGrade(out, u.grade.x, u.grade.y);
  if (cine.lift.w > 0.5f) graded = wrLiftGammaGain(graded, cine);
  return float4(graded, 1.0f);
}

// ============================================================================================
// Cinematic layer (opt-in art direction). Every pass below is dispatched only when its option is
// on; with all of them off the frame takes exactly the plain path above.
// ============================================================================================

inline float wrHgPhase(float cosT, float g) {
  float g2 = g * g;
  float d = max(1.0f + g2 - 2.0f * g * cosT, 1e-4f);
  return (1.0f - g2) / (4.0f * kWrPi * d * sqrt(d));
}

// Primary-ray direction through a trace/display uv (0..1, y down), unjittered.
inline float3 wrCineViewDir(float2 uv, constant WrUniforms& u) {
  float sx = uv.x * 2.0f - 1.0f;
  float sy = 1.0f - uv.y * 2.0f;
  return normalize(u.forward.xyz + u.right.xyz * (sx * u.eye.w * u.right.w) + u.up.xyz * (sy * u.eye.w));
}

// Analytic exponential height fog, single scattering: L = L0 * T + albedo * (sun * HG + ambient) * (1 - T).
// Runs at trace resolution between re-modulation and TAA, so the resolve accumulates and anti-aliases it.
kernel void wrCineFog(
    constant WrUniforms& u [[buffer(0)]],
    constant WrCine& c [[buffer(1)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> colorIn [[texture(1)]],
    texture2d<float, access::sample> envMips [[texture(2)]],
    texture2d<float, access::write> colorOut [[texture(3)]],
    uint2 gid [[thread_position_in_grid]]) {
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;
  float4 src = colorIn.read(gid);
  float4 posId = gPosId.read(gid);
  uint kind = wrUnpackKind(posId.w);
  float3 eye = u.eye.xyz;
  float3 dir;
  float dist;
  if (kind == 0u) {
    float2 uv = (float2(gid) + float2(0.5f) - u.jitter.xy) / float2(u.size.xy);
    dir = wrCineViewDir(uv, u);
    dist = c.fogAlbedo.w;
  } else {
    float3 d = posId.xyz - eye;
    dist = length(d);
    dir = d / max(dist, 1e-6f);
  }
  // Optical depth of sigma(y) = sigma0 * exp(-b (y - h0)) along eye + dir * t, t in [0, dist].
  float sigmaEye = c.fog.x * exp(clamp(-c.fog.y * (eye.y - c.fog.z), -60.0f, 30.0f));
  float k = clamp(c.fog.y * dir.y * dist, -30.0f, 60.0f);
  float shape = (abs(k) > 1e-4f) ? (1.0f - exp(-k)) / k : (1.0f - 0.5f * k);
  float od = clamp(sigmaEye * dist * shape, 0.0f, 60.0f);
  float T = exp(-od);
  float3 ambient = 0.5f * (wrSampleDiffuseIbl(float3(0.0f, 1.0f, 0.0f), u, envMips) +
                           wrSampleDiffuseIbl(float3(0.0f, -1.0f, 0.0f), u, envMips));
  float3 sunIn = c.sunE.rgb * wrHgPhase(dot(dir, u.sun.xyz), c.fog.w);
  float3 inScatter = c.fogAlbedo.rgb * (sunIn + ambient) * (1.0f - T);
  colorOut.write(float4(src.rgb * T + inScatter, src.a), gid);
}

// Where the sun projects on screen (uv, y down); w = 0 when it is behind the camera.
inline float3 wrCineSunUv(constant WrUniforms& u) {
  float4 cs = u.viewProjUnjittered * float4(u.sun.xyz, 0.0f);
  if (cs.w <= 1e-5f) return float3(0.0f);
  float2 ndc = cs.xy / cs.w;
  return float3(ndc.x * 0.5f + 0.5f, 0.5f - ndc.y * 0.5f, 1.0f);
}

// Shaft source: 1 where the sky is visible, 0 where geometry blocks it (half-resolution).
kernel void wrCineShaftMask(
    constant WrUniforms& u [[buffer(0)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::write> maskOut [[texture(1)]],
    uint2 gid [[thread_position_in_grid]]) {
  uint2 sz = uint2(maskOut.get_width(), maskOut.get_height());
  if (gid.x >= sz.x || gid.y >= sz.y) return;
  float2 uv = (float2(gid) + 0.5f) / float2(sz);
  int2 tPx = clamp(int2(uv * float2(u.size.xy)), int2(0), int2(u.size.xy) - 1);
  float m = (wrUnpackKind(gPosId.read(uint2(tPx)).w) == 0u) ? 1.0f : 0.0f;
  maskOut.write(float4(m, 0.0f, 0.0f, 0.0f), gid);
}

// Visibility toward the sun: decaying average of the sky mask along the screen line to the projected sun
// (GPU Gems 3, ch. 13). Occluders between a pixel and the sun darken it, which carves the shafts.
kernel void wrCineShaftBlur(
    constant WrUniforms& u [[buffer(0)]],
    texture2d<float, access::sample> maskIn [[texture(0)]],
    texture2d<float, access::write> shaftOut [[texture(1)]],
    uint2 gid [[thread_position_in_grid]]) {
  uint2 sz = uint2(shaftOut.get_width(), shaftOut.get_height());
  if (gid.x >= sz.x || gid.y >= sz.y) return;
  float3 sun = wrCineSunUv(u);
  if (sun.z < 0.5f) { shaftOut.write(float4(0.0f), gid); return; }
  constexpr sampler s(coord::normalized, filter::linear, address::clamp_to_zero);
  constexpr int kN = 64;
  float2 uv = (float2(gid) + 0.5f) / float2(sz);
  float2 delta = (sun.xy - uv) * (1.0f / float(kN));
  // Interleaved start offset breaks up banding; the blur hides the pattern.
  float j = fract(52.9829189f * fract(0.06711056f * float(gid.x) + 0.00583715f * float(gid.y)));
  float2 p = uv + delta * j;
  float acc = 0.0f, w = 1.0f, wSum = 0.0f;
  for (int i = 0; i < kN; i++) {
    acc += maskIn.sample(s, p, level(0.0f)).r * w;
    wSum += w;
    w *= 0.97f;
    p += delta;
  }
  shaftOut.write(float4(acc / wSum, 0.0f, 0.0f, 0.0f), gid);
}

// 13-tap dual-box downsample (Jimenez 2014). The first level uses Karis-weighted groups so the
// sun disc does not flood the chain with single-pixel fireflies.
kernel void wrCineBloomDown(
    texture2d<float, access::sample> src [[texture(0)]],
    texture2d<float, access::write> dst [[texture(1)]],
    constant uint& karis [[buffer(0)]],
    uint2 gid [[thread_position_in_grid]]) {
  uint2 sz = uint2(dst.get_width(), dst.get_height());
  if (gid.x >= sz.x || gid.y >= sz.y) return;
  constexpr sampler s(coord::normalized, filter::linear, address::clamp_to_edge);
  float2 uv = (float2(gid) + 0.5f) / float2(sz);
  float2 t = 1.0f / float2(src.get_width(), src.get_height());
  float3 a = src.sample(s, uv + t * float2(-2, -2), level(0.0f)).rgb;
  float3 b = src.sample(s, uv + t * float2(0, -2), level(0.0f)).rgb;
  float3 cc = src.sample(s, uv + t * float2(2, -2), level(0.0f)).rgb;
  float3 d = src.sample(s, uv + t * float2(-2, 0), level(0.0f)).rgb;
  float3 e = src.sample(s, uv, level(0.0f)).rgb;
  float3 f = src.sample(s, uv + t * float2(2, 0), level(0.0f)).rgb;
  float3 g = src.sample(s, uv + t * float2(-2, 2), level(0.0f)).rgb;
  float3 h = src.sample(s, uv + t * float2(0, 2), level(0.0f)).rgb;
  float3 i = src.sample(s, uv + t * float2(2, 2), level(0.0f)).rgb;
  float3 j = src.sample(s, uv + t * float2(-1, -1), level(0.0f)).rgb;
  float3 k = src.sample(s, uv + t * float2(1, -1), level(0.0f)).rgb;
  float3 l = src.sample(s, uv + t * float2(-1, 1), level(0.0f)).rgb;
  float3 m = src.sample(s, uv + t * float2(1, 1), level(0.0f)).rgb;
  float3 g0 = (j + k + l + m) * 0.25f;
  float3 g1 = (a + b + d + e) * 0.25f;
  float3 g2 = (b + cc + e + f) * 0.25f;
  float3 g3 = (d + e + g + h) * 0.25f;
  float3 g4 = (e + f + h + i) * 0.25f;
  float3 out;
  if (karis != 0u) {
    // The solar disc is thousands of times the sky: cap each group so one tiny bright source cannot wash
    // the whole frame (a calm, camera-like glare rather than a white-out).
    constexpr float kCap = 24.0f;
    g0 *= min(1.0f, kCap / max(rtptLum(g0), 1e-6f)); g1 *= min(1.0f, kCap / max(rtptLum(g1), 1e-6f));
    g2 *= min(1.0f, kCap / max(rtptLum(g2), 1e-6f)); g3 *= min(1.0f, kCap / max(rtptLum(g3), 1e-6f));
    g4 *= min(1.0f, kCap / max(rtptLum(g4), 1e-6f));
    float w0 = 1.0f / (1.0f + rtptLum(g0)), w1 = 1.0f / (1.0f + rtptLum(g1));
    float w2 = 1.0f / (1.0f + rtptLum(g2)), w3 = 1.0f / (1.0f + rtptLum(g3));
    float w4 = 1.0f / (1.0f + rtptLum(g4));
    out = (g0 * w0 * 0.5f + (g1 * w1 + g2 * w2 + g3 * w3 + g4 * w4) * 0.125f) /
          max(w0 * 0.5f + (w1 + w2 + w3 + w4) * 0.125f, 1e-6f);
  } else {
    out = g0 * 0.5f + (g1 + g2 + g3 + g4) * 0.125f;
  }
  dst.write(float4(max(out, float3(0.0f)), 1.0f), gid);
}

// 3x3 tent upsample of the coarser level, added to this level's downsample.
kernel void wrCineBloomUp(
    texture2d<float, access::sample> coarse [[texture(0)]],
    texture2d<float, access::read> fine [[texture(1)]],
    texture2d<float, access::write> dst [[texture(2)]],
    uint2 gid [[thread_position_in_grid]]) {
  uint2 sz = uint2(dst.get_width(), dst.get_height());
  if (gid.x >= sz.x || gid.y >= sz.y) return;
  constexpr sampler s(coord::normalized, filter::linear, address::clamp_to_edge);
  float2 uv = (float2(gid) + 0.5f) / float2(sz);
  float2 t = 1.0f / float2(coarse.get_width(), coarse.get_height());
  float3 sum = coarse.sample(s, uv, level(0.0f)).rgb * 4.0f;
  sum += (coarse.sample(s, uv + float2(t.x, 0), level(0.0f)).rgb + coarse.sample(s, uv - float2(t.x, 0), level(0.0f)).rgb +
          coarse.sample(s, uv + float2(0, t.y), level(0.0f)).rgb + coarse.sample(s, uv - float2(0, t.y), level(0.0f)).rgb) * 2.0f;
  sum += coarse.sample(s, uv + t, level(0.0f)).rgb + coarse.sample(s, uv - t, level(0.0f)).rgb +
         coarse.sample(s, uv + float2(t.x, -t.y), level(0.0f)).rgb + coarse.sample(s, uv + float2(-t.x, t.y), level(0.0f)).rgb;
  dst.write(float4(fine.read(gid).rgb + sum * (1.0f / 16.0f), 1.0f), gid);
}

// Display-resolution composite into a post texture (never into the TAA history).
// mode 1: add sun shafts; mode 2: mix in bloom.
kernel void wrCineComposite(
    constant WrUniforms& u [[buffer(0)]],
    constant WrCine& c [[buffer(1)]],
    constant uint& mode [[buffer(2)]],
    texture2d<float, access::read> base [[texture(0)]],
    texture2d<float, access::sample> extra [[texture(1)]],
    texture2d<float, access::write> outTex [[texture(2)]],
    uint2 gid [[thread_position_in_grid]]) {
  if (gid.x >= u.outSize.x || gid.y >= u.outSize.y) return;
  constexpr sampler s(coord::normalized, filter::linear, address::clamp_to_edge);
  float2 uv = (float2(gid) + 0.5f) / float2(u.outSize.xy);
  float4 b = base.read(gid);
  float3 rgb = b.rgb;
  if (mode == 1u) {
    float shaft = extra.sample(s, uv, level(0.0f)).r;
    // Shaft radiance: the sun's in-scattered light along the unoccluded screen-space rays.
    // Sun light scattered toward the eye (Henyey-Greenstein lobe, the fog's g) through an assumed thin optical
    // depth of 0.012 per unit strength, times how much of the screen-space line to the sun is unblocked.
    float3 dir = wrCineViewDir(uv, u);
    float phase = wrHgPhase(dot(dir, u.sun.xyz), c.fog.w);
    rgb += c.sunE.rgb * (phase * shaft * c.shafts.x * c.shafts.y * 0.012f);
  } else {
    float3 bloom = extra.sample(s, uv, level(0.0f)).rgb / max(c.bloom.y, 1.0f);
    rgb = mix(rgb, bloom, c.bloom.x);
  }
  outTex.write(float4(max(rgb, float3(0.0f)), b.a), gid);
}
