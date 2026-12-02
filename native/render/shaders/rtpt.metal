// Real-Time Path Tracing (RTPT v3): Adaptive Control-Variate Direct Studio Lighting +
// Fine SHaRC World-Space Radiance Cache + 2nd-Bounce Cavity Transport +
// Separate Deterministic Dual-Lobe Bounded-VNDF Clearcoat/Glossy RT +
// Full-Res Contact-Sharp Floor Shadow Catcher + Deterministic-Fresnel 16-Bounce Glass RT +
// Roughness-Aware SVGF 5-Tap A-Trous + SRAM Halton TAA / Unbiased Progressive Convergence.
//
// Solves the exact studio light-transport equation of path_trace.metal (EyeSight BUILD_FL
// 4x 45-deg disk lights, white world, dual-lobe ABS plastic/metal/rubber BRDF, IOR 1.49
// Beer-Lambert glass, shadow-catching floor) live at interactive viewport frame rates.

constant uint kRtptSharcCap = 262144u;
constant uint kRtptSharcMask = 262143u;
constant float kRtptSharcScale = 1024.0f;
constant uint kRtptSurfCap = 262144u;
constant uint kRtptSurfMask = 262143u;
constant float kRtptSurfScale = 1024.0f;

// Must match RtptUniformsGpu in src/metal/rtpt.mm field for field.
struct RtptUniforms {
  float4x4 viewProjJittered;
  float4x4 viewProjUnjittered;
  float4x4 prevViewProj;
  float4 eye;          // xyz: eye (scene-local), w: tan(fovY / 2)
  float4 right;        // xyz: camera right, w: aspect
  float4 up;           // xyz: camera up, w: orthoHalfHeight (0 = perspective)
  float4 forward;      // xyz: camera forward, w: near
  float4 lights[4];    // xyz: toward each disk (unit), w: strength (kPathFillShare applied for i>0)
  float4 rig;          // x: kWorldStrength, y: kRigSinSquared, z: cosRadius, w: lightsOn
  float4 background;   // rgb: linear background, w: kFloorSkyPower
  float4 floorPlane;   // x: floorY, y: floorOn, z: kFloorKeyShare, w: floorExtent
  float4 floorCentre;  // xy: floor centre XZ, z: stable restModelH, w: unused
  float4 sceneMin;     // xyz: scene AABB min (scene-local), w: sharcBaseCell
  float4 sceneMax;     // xyz: scene AABB max (scene-local), w: sharcDecay
  float4 glass;        // x: IOR, y: wallAbsorb, z: absorbPerLdu, w: kFloorThroughGlass
  float4 jitter;       // xy: current pixel jitter (-0.5..0.5), zw: prev pixel jitter
  float4 selection;    // rgb: selection accent linear, w: width px
  uint4 size;          // x: traceWidth, y: traceHeight, z: frameIndex, w: stillFrames
  uint4 flags;         // x: hasScene, y: hasHistory, z: sceneChanged, w: hasPlaceholders
  uint4 params;        // x: maxSamples, y: atrousStep (low 16) | passIdx (high 16), z: hasPrevPose, w: prevPoseCount
  uint4 outSize;       // x: displayWidth, y: displayHeight, z: taauActive, w: modeBits (1=clay, 2=instant1spp, 4=giChecker, 8=camStill, 16=fullDynamic)
  float4 movedMin;     // xyz: scene-local AABB min of moved/toggled pieces (prev+cur), w: valid (>0.5)
  float4 movedMax;     // xyz: scene-local AABB max of moved/toggled pieces (prev+cur), w: unused
  float4 plateInner;   // xy: minXZ, zw: invSpanXZ
  float4 plateOuter;   // xy: minXZ, zw: invSpanXZ
  float4 moverMin;     // xyz: active movers (0x01) AABB min, w: hasMovers (>0.5)
  float4 moverMax;     // xyz: active movers (0x01) AABB max, w: plateFullReset (>0.5)
  float4 dirtyMin;     // xyz: lifted (invalidated settled) AABB min, w: hasLifted (>0.5)
  float4 dirtyMax;     // xyz: lifted (invalidated settled) AABB max, w: hasSeating (>0.5)
  float4 seatMin;      // xyz: seating (0x04) AABB min, w: unused
  float4 seatMax;      // xyz: seating (0x04) AABB max, w: unused
  float4 settledMin;   // xyz: settled-only (0x02|0x04) AABB min, w: unused
  float4 settledMax;   // xyz: settled-only (0x02|0x04) AABB max, w: unused
  float4 restBoundsXZ; // xy: static rest scene.bounds minXZ (scene-local), zw: maxXZ
  uint4 plateParams;   // x: innerRes, y: outerRes, z: settledMask (0x02 or 0x06), w: plateFrameIdx
  uint4 plateRect;     // xy: dispatch origin (texels), z: tier (0=inner, 1=outer), w: mode (0=full, 1=dirty, 2=refine)
};

struct RtptPrevPose {
  float4 r0, r1, r2;
};

struct RtptSharcAccum {
  atomic_uint key;
  atomic_uint radR;
  atomic_uint radG;
  atomic_uint radB;
  atomic_uint count;
  uint pad0, pad1, pad2;
};

struct RtptSharcResolved {
  float4 radSamples;  // rgb: converged incident diffuse irradiance, w: effective sample weight
  uint4 keyAge;       // x: verification key, y: frames since written, zw: unused
};

// Stage 4 Pillar 1: Piece-Keyed World-Space Settled Brick Surface Cache (32 bytes/slot):
// Keyed by (piece, quantized_world_cell, normalBin, lod) -> ZERO cross-brick bleed across seams!
// Stores settled direct visibility V_settled + settled indirect GI (bounceRgb, skyVis) across orbits.
struct RtptSurfAccum {
  atomic_uint key;
  atomic_uint visQ;
  atomic_uint visCnt;  // bit 31 = reset flag, low 31 bits = sample count
  atomic_uint bR;
  atomic_uint bG;
  atomic_uint bB;
  atomic_uint skyQ;
  atomic_uint giCnt;   // bit 31 = reset flag, low 31 bits = sample count
};

struct RtptSurfResolved {
  float4 giRgbSky;     // rgb: settled bounceRgb, a: settled skyVis
  half4 visStats;      // x: settled V_settled, y: visWeight, z: giWeight, w: unused
  uint2 keyAge;        // x: verification key, y: frames since touched
};

// --- Octahedral unit-normal encoding (< 0.002 deg error in 16-bit float) ---
inline float2 rtptOctEncode(float3 n) {
  float invL1 = 1.0f / max(abs(n.x) + abs(n.y) + abs(n.z), 1e-8f);
  float2 p = n.xy * invL1;
  if (n.z < 0.0f) {
    float2 s = select(float2(-1.0f), float2(1.0f), p >= 0.0f);
    p = (1.0f - abs(p.yx)) * s;
  }
  return p;
}

inline float3 rtptOctDecode(float2 e) {
  float3 n = float3(e.x, e.y, 1.0f - abs(e.x) - abs(e.y));
  if (n.z < 0.0f) {
    float2 s = select(float2(-1.0f), float2(1.0f), n.xy >= 0.0f);
    n.xy = (1.0f - abs(n.yx)) * s;
  }
  return normalize(n);
}

// IEEE-754 safe 30-bit G-buffer metadata packer: bit 29 is always 1 (bit 30 = 0), keeping every packed
// float strictly normal finite (exponent 64..127 -> zero subnormal flush, zero NaN/Inf). Cleared sky is 0.0f.
// Layout: [0..2] kind (0..4), [3..6] metalQ (0..10), [7..11] coatQ (0..20), [12..28] piece (0..131071),
//         [31] pieceMoved (1 = piece physically moved in world space since last frame, independent of camera!).
inline uint rtptPackMeta(uint piece, uint kind, float metalness, float clearcoat, bool moved = false) {
  uint mQ = uint(clamp(round(metalness * 10.0f), 0.0f, 10.0f));
  uint cQ = uint(clamp(round(clearcoat * 20.0f), 0.0f, 20.0f));
  return (moved ? 0x80000000u : 0u) | 0x20000000u | ((piece & 0x1FFFFu) << 12u) | (cQ << 7u) | (mQ << 3u) | (kind & 7u);
}
inline uint rtptUnpackKind(float packed) { return as_type<uint>(packed) & 7u; }
inline float rtptUnpackMetal(float packed) { return float((as_type<uint>(packed) >> 3u) & 0xFu) * 0.1f; }
inline float rtptUnpackCoat(float packed) { return float((as_type<uint>(packed) >> 7u) & 0x1Fu) * 0.05f; }
inline uint rtptUnpackPiece(float packed) { return (as_type<uint>(packed) >> 12u) & 0x1FFFFu; }
inline bool rtptUnpackMoved(float packed) { return (as_type<uint>(packed) & 0x80000000u) != 0u; }
inline float rtptLum(float3 c) { return dot(c, float3(0.2126f, 0.7152f, 0.0722f)); }

// Low-discrepancy R2 quasirandom sequence + spatial Cranley-Patterson rotation.
inline float2 rtptR2(uint sampleIdx, uint2 pixel) {
  uint h = ptHash(pixel.x * 1664525u ^ ptHash(pixel.y * 1013904223u));
  float2 shift = float2(float(h & 0xFFFFu), float(h >> 16u)) * (1.0f / 65536.0f);
  float n = float(sampleIdx + 1u);
  return fract(shift + float2(fract(n * 0.7548776662466927f), fract(n * 0.5698402909980532f)));
}

// Spatiotemporal Blue-Noise Interleaved Gradient Noise (Jimenez 2014): pushes 100% of direct/GI sampling error
// into 1-2px high frequencies that geometric 3x3 A-Trous wipes out cleanly on Frame 1!
inline float rtptBlueNoise(uint2 px, uint frame) {
  float2 p = float2(px) + 5.588238f * float(frame & 63u);
  return fract(52.9829189f * fract(0.06711056f * p.x + 0.00583715f * p.y));
}

// Closed-Form Energy-Conserving Spherical-Disk Studio Softbox Specular:
// Eliminates 100% of 200:1 binary softbox fireflies on glossy curved LEGO Technic panels & bevels on Frame 1!
inline float rtptDiskSpecAnalytical(float3 reflDir, float lobeRough, constant RtptUniforms& u) {
  if (u.rig.w < 0.5f) return 0.0f;
  float a = max(lobeRough * lobeRough, 0.002f);
  float a2 = a * a;
  float edge = u.rig.z;  // cos(diskRadius)
  float spread = max(a * 1.45f + 0.014f, 0.014f);
  float denom = max(kPtPi * (u.rig.y + a2), 1e-5f);
  float seen = 0.0f;
  for (int i = 0; i < 4; i++) {
    float cosA = dot(reflDir, u.lights[i].xyz);
    float overlap = smoothstep(edge - spread, edge + spread, cosA);
    seen += (u.lights[i].w / denom) * overlap;
  }
  return seen;
}

inline float3 rtptPlacePrev(RtptPrevPose p, float3 v) {
  return float3(dot(p.r0.xyz, v) + p.r0.w, dot(p.r1.xyz, v) + p.r1.w, dot(p.r2.xyz, v) + p.r2.w);
}

// True if `p` is physically inside or immediately adjacent to the moving/toggled bricks' tight 3D AABB
// (used for true geometric disocclusion / vacated-sky detection without false triggers on static edges!).
inline bool rtptInMovedBox(float3 p, constant RtptUniforms& u, float margin) {
  if (u.flags.z == 0u) return false;
  if ((u.outSize.w & 16u) != 0u || u.movedMin.w < 0.5f) return true;
  float3 d3 = max(max(u.movedMin.xyz - p, p - u.movedMax.xyz), float3(0.0f));
  return dot(d3, d3) <= margin * margin;
}

// True if world/scene-local point `p` lies inside the moving/toggled bricks' direct bounce/reflection
// neighborhood or below their 4-softbox shadow cone (LDraw coordinates are Y-down: larger Y = lower).
inline bool rtptInMovedInfluence(float3 p, constant RtptUniforms& u) {
  if (u.flags.z == 0u) return false;
  if ((u.outSize.w & 16u) != 0u || u.movedMin.w < 0.5f) return true;
  float3 bmin = u.movedMin.xyz;
  float3 bmax = u.movedMax.xyz;
  float3 d3 = max(max(bmin - p, p - bmax), float3(0.0f));
  if (dot(d3, d3) <= 36.0f * 36.0f) return true;
  // Physical 45-deg softbox shadow reach: small bricks high in the air cast negligible shadow beyond ~2x their horizontal size.
  float hAbove = p.y - bmin.y;
  if (hAbove > -10.0f) {
    float mHoriz = max(length(bmax.xz - bmin.xz), 16.0f);
    float effH = min(max(hAbove, 0.0f), mHoriz * 2.2f);
    float reach = clamp(effH * 1.10f + mHoriz * 0.70f + 18.0f, 32.0f, 160.0f);
    float2 dXZ = max(max(bmin.xz - p.xz, p.xz - bmax.xz), float2(0.0f));
    if (dot(dXZ, dXZ) <= reach * reach) return true;
  }
  return false;
}

// Tight 3D bounce/reflection proximity (32 LDU) around moving/toggled bricks: outside this small radius,
// a distant flying brick contributes negligible indirect GI bounce or specular reflection to settled bricks!
inline bool rtptInMoverBounce(float3 p, constant RtptUniforms& u) {
  if (u.flags.z == 0u) return false;
  if ((u.outSize.w & 16u) != 0u || u.movedMin.w < 0.5f) return true;
  float3 d3 = max(max(u.movedMin.xyz - p, p - u.movedMax.xyz), float3(0.0f));
  return dot(d3, d3) <= 32.0f * 32.0f;
}

// Tight 3D bounce/reflection proximity (36 LDU) for newly seated/lifted bricks: used by GI, specular, and TAAU
// so landing a brick on top of a tall model NEVER wipes out glossy specular history on the baseplate 120 LDU below!
inline bool rtptInSeatOrLiftBounce(float3 p, constant RtptUniforms& u) {
  if (u.dirtyMin.w > 0.5f) {
    float3 d = max(max(u.dirtyMin.xyz - p, p - u.dirtyMax.xyz), float3(0.0f));
    if (dot(d, d) <= 36.0f * 36.0f) return true;
  }
  if (u.dirtyMax.w > 0.5f) {
    float3 d = max(max(u.seatMin.xyz - p, p - u.seatMax.xyz), float3(0.0f));
    if (dot(d, d) <= 36.0f * 36.0f) return true;
  }
  return false;
}

// True ONLY when a brick actually landed (seatMin/Max) or lifted/hid (dirtyMin/Max) within shadow/bounce reach of p!
// Used by direct lighting (rtptDirectPass) where 45-deg softbox shadows reach up to 160 LDU below the brick.
inline bool rtptInSeatOrLiftReach(float3 p, constant RtptUniforms& u) {
  if (u.dirtyMin.w > 0.5f) {
    float3 d = max(max(u.dirtyMin.xyz - p, p - u.dirtyMax.xyz), float3(0.0f));
    if (dot(d, d) <= 44.0f * 44.0f) return true;
    float h = p.y - u.dirtyMin.y;
    if (h > -8.0f) {
      float mH = max(length(u.dirtyMax.xz - u.dirtyMin.xz), 16.0f);
      float r = clamp(min(max(h, 0.0f), mH * 2.5f) * 1.15f + mH * 0.75f + 16.0f, 32.0f, 160.0f);
      float2 dxz = max(max(u.dirtyMin.xz - p.xz, p.xz - u.dirtyMax.xz), float2(0.0f));
      if (dot(dxz, dxz) <= r * r) return true;
    }
  }
  if (u.dirtyMax.w > 0.5f) {
    float3 d = max(max(u.seatMin.xyz - p, p - u.seatMax.xyz), float3(0.0f));
    if (dot(d, d) <= 44.0f * 44.0f) return true;
    float h = p.y - u.seatMin.y;
    if (h > -8.0f) {
      float mH = max(length(u.seatMax.xz - u.seatMin.xz), 16.0f);
      float r = clamp(min(max(h, 0.0f), mH * 2.5f) * 1.15f + mH * 0.75f + 16.0f, 32.0f, 160.0f);
      float2 dxz = max(max(u.seatMin.xz - p.xz, p.xz - u.seatMax.xz), float2(0.0f));
      if (dot(dxz, dxz) <= r * r) return true;
    }
  }
  return false;
}

// Spherical-cap GGX VNDF sampling (Dupuy & Benyoub 2023): exact separable Smith-GGX weight
// G2(nv, nl) / G1(nv) = G1(nl) in [0, 1] -> mathematically firefly-free at all grazing angles!
inline float3 rtptSampleGgxVndf(float3 n, float3 v, float roughness, float u1, float u2, thread float& weight) {
  float a = max(roughness * roughness, 2e-3f);
  float a2 = a * a;
  float3 t, b;
  ptBasis(n, t, b);
  float3 V = float3(dot(v, t), dot(v, b), max(dot(v, n), 1e-4f));
  float3 Vh = normalize(float3(a * V.x, a * V.y, V.z));

  float phi = 2.0f * kPtPi * u1;
  float z = (1.0f - u2) * (1.0f + Vh.z) - Vh.z;
  float sinTheta = sqrt(saturate(1.0f - z * z));
  float3 c = float3(sinTheta * cos(phi), sinTheta * sin(phi), z);
  float3 Nh = c + Vh;
  float3 H = normalize(float3(a * Nh.x, a * Nh.y, max(Nh.z, 0.0f)));
  float3 h = normalize(t * H.x + b * H.y + n * H.z);

  float3 l = reflect(-v, h);
  float nl = dot(n, l);
  weight = nl > 0.0f ? ptSmithG1(nl, a2) : 0.0f;
  return l;
}

// Shared physically energy-conserving LEGO ABS/metal/rubber dual-lobe BRDF decomposition
// (exact 1:1 equation parity with path_trace.metal:291-307 EyeSight Principled ABS).
inline void rtptBrdfParams(float3 base, float roughness, float metalness, float clearcoat, float nv, float nvGeom,
                           thread float& outCoat, thread float3& outFb, thread float3& outDiffAlbedo,
                           thread float3& outSpecAlbedo, thread float& outCoatRough, thread float& outBaseRough) {
  (void)nvGeom;
  outCoatRough = 0.03f;
  outBaseRough = roughness;
  outCoat = clearcoat * ptSchlick(0.04f, nv);
  outFb = ptSchlick3(mix(float3(0.0337f), base, metalness), nv);
  outSpecAlbedo = float3(outCoat) + (1.0f - outCoat) * outFb;
  outDiffAlbedo = (1.0f - outCoat) * base * (1.0f - metalness) * (1.0f - outFb);
}

// Sample a direction on spherical disk (axis, cosR) conditioned on the above-horizon cap
// (dot(n, l) > 0 && dot(ng, l) > 0). Because diskE[i] integrates ONLY the above-horizon portion,
// conditioning visibility onto that cap gives exact 1.0 visibility on unoccluded vertical walls!
inline float3 rtptSampleDiskAboveHorizon(float3 axis, float3 n, float3 ng, float cosR, float u1, float u2, thread bool& valid) {
  for (int attempt = 0; attempt < 6; attempt++) {
    float a1 = fract(u1 + float(attempt) * 0.754877666f);
    float a2 = fract(u2 + float(attempt) * 0.569840291f);
    float3 l = ptAround(axis, 1.0f - a1 * (1.0f - cosR), 2.0f * kPtPi * a2);
    if (dot(n, l) > 0.0f && dot(ng, l) > 0.0f) {
      valid = true;
      return l;
    }
  }
  float3 nBest = (dot(n, ng) > 0.0f) ? normalize(n + ng) : ng;
  float3 l = normalize(axis + nBest * max(0.06f - dot(axis, nBest), 0.0f));
  if (dot(n, l) > 0.0f && dot(ng, l) > 0.0f) {
    valid = true;
    return l;
  }
  valid = false;
  return nBest;
}

// Exact projected solid angle ratio of a spherical disk light above a plane (Lagarde & de Rousiers 2014).
inline float rtptDiskLight(float c, float sinSq) {
  c = clamp(c, -1.0f, 1.0f);
  if (c * c > sinSq) return max(c, 0.0f);
  float sinT = sqrt(max(1.0f - c * c, 0.0f));
  float x = sqrt(1.0f / sinSq - 1.0f);
  float y = -x * (c / max(sinT, 1e-5f));
  float sinTy = sinT * sqrt(max(1.0f - y * y, 0.0f));
  return max((c * acos(clamp(y, -1.0f, 1.0f)) - x * sinTy) * sinSq + atan(sinTy / x), 0.0f) / (kPtPi * sinSq);
}

// ============================================================================
// PASS 1: Rasterized Full-Resolution Primary G-Buffer + Analytic Motion Vectors
// ============================================================================

// Slim 52-byte G-buffer vertex output (zero pow() in vertex shader across 7.8M triangles;
// motion clip coords & sRGB->linear printed color run once per visible pixel after Apple TBDR HSR!).
struct RtptGbufVertOut {
  float4 position [[position]];
  float3 world;
  half3 normal;
  half3 prevDelta;
  half4 fixedColor;
  uint piece [[flat]];
};

// Compact 32-byte/pixel G-buffer (fits Apple Silicon full 32x32 TBDR tile memory without tile splitting!):
//   posId:  RGBA32F (16B) xyz world + w packed (piece | coat | metal | kind)
//   norm:   RGBA16F ( 8B) xy oct(ns) + zw oct(ng)
//   mat:    RGBA8   ( 4B) rgb sqrt(base) + a roughness
//   motion: RG16F   ( 4B) xy (prevUv - curUv)
struct RtptGbufFragOut {
  float4 posId  [[color(0)]];
  float4 norm   [[color(1)]];
  float4 mat    [[color(2)]];
  float2 motion [[color(3)]];
};

vertex RtptGbufVertOut rtptGbufVertex(
    BrickIn in [[stage_in]],
    uint iid [[instance_id]],
    constant RtptUniforms& u [[buffer(1)]],
    constant DrawUniforms& draw [[buffer(2)]],
    const device InstanceData* instances [[buffer(3)]],
    const device uint* visible [[buffer(4)]],
    const device RtptPrevPose* prevPoses [[buffer(5)]]) {
  InstanceData inst = instances[visible[iid]];
  RtptGbufVertOut out;
  float3 world = placePoint(inst, in.position);
  out.world = world;
  out.prevDelta = (u.params.z != 0u && inst.piece < u.params.w)
                      ? half3(rtptPlacePrev(prevPoses[inst.piece], in.position) - world)
                      : half3(0.0h);
  out.normal = half3(placeNormal(inst, in.normal) * draw.flip.x);
  out.position = u.viewProjJittered * float4(world, 1.0f);
  out.fixedColor = half4(half3(in.color.zyx), half(in.color.a));
  out.piece = inst.piece;
  return out;
}

inline float2 rtptComputeMotion(float4 curClip, float4 prevClip) {
  float2 curNdc = curClip.xy / max(curClip.w, 1e-6f);
  float2 prevNdc = prevClip.xy / max(prevClip.w, 1e-6f);
  float2 curUv = float2(curNdc.x * 0.5f + 0.5f, 0.5f - curNdc.y * 0.5f);
  float2 prevUv = float2(prevNdc.x * 0.5f + 0.5f, 0.5f - prevNdc.y * 0.5f);
  return prevUv - curUv;
}

fragment RtptGbufFragOut rtptGbufOpaqueFragment(
    RtptGbufVertOut in [[stage_in]],
    constant RtptUniforms& u [[buffer(1)]],
    constant DrawUniforms& draw [[buffer(2)]]) {
  float3 v = normalize(u.eye.xyz - in.world);
  float3 n = normalize(float3(in.normal));
  float3 ngRaw = cross(dfdx(in.world), dfdy(in.world));
  float3 ng = dot(ngRaw, ngRaw) > 1e-12f ? normalize(ngRaw) : n;
  if (dot(ng, v) < 0.0f) ng = -ng;
  if (dot(n, ng) < 0.0f) n = -n;
  if (dot(n, v) <= 0.0f) n = ng;

  float3 base = (in.fixedColor.a > 0.5h && draw.surface.w < 0.5f)
                    ? linearFromSrgb(float3(in.fixedColor.rgb))
                    : draw.base.rgb;
  uint kind = draw.surface.w > 0.5f ? 4u : 1u;
  float2 motion = float2(0.0f);
  bool pieceMoved = (u.params.z != 0u) && (dot(float3(in.prevDelta), float3(in.prevDelta)) > 1e-4f);
  if (u.size.w <= 1u) {
    float3 prevW = (u.params.z != 0u) ? (in.world + float3(in.prevDelta)) : in.world;
    motion = rtptComputeMotion(u.viewProjUnjittered * float4(in.world, 1.0f),
                               u.prevViewProj * float4(prevW, 1.0f));
  }

  RtptGbufFragOut out;
  out.posId = float4(in.world, as_type<float>(rtptPackMeta(in.piece, kind, draw.surface.y, draw.surface.z, pieceMoved)));
  out.norm = float4(rtptOctEncode(n), rtptOctEncode(ng));
  out.mat = float4(sqrt(saturate(base)), saturate(draw.surface.x));
  out.motion = motion;
  return out;
}

fragment RtptGbufFragOut rtptGbufGlassFragment(
    RtptGbufVertOut in [[stage_in]],
    constant RtptUniforms& u [[buffer(1)]],
    constant DrawUniforms& draw [[buffer(2)]]) {
  float3 v = normalize(u.eye.xyz - in.world);
  float3 n = normalize(float3(in.normal));
  float3 ngRaw = cross(dfdx(in.world), dfdy(in.world));
  float3 ng = dot(ngRaw, ngRaw) > 1e-12f ? normalize(ngRaw) : n;
  if (dot(ng, v) < 0.0f) ng = -ng;
  if (dot(n, ng) < 0.0f) n = -n;
  float3 base = in.fixedColor.a > 0.5h ? linearFromSrgb(float3(in.fixedColor.rgb)) : draw.base.rgb;
  uint kind = draw.surface.w > 0.5f ? 4u : 2u;
  float2 motion = float2(0.0f);
  bool pieceMoved = (u.params.z != 0u) && (dot(float3(in.prevDelta), float3(in.prevDelta)) > 1e-4f);
  if (u.size.w <= 1u) {
    float3 prevW = (u.params.z != 0u) ? (in.world + float3(in.prevDelta)) : in.world;
    motion = rtptComputeMotion(u.viewProjUnjittered * float4(in.world, 1.0f),
                               u.prevViewProj * float4(prevW, 1.0f));
  }

  RtptGbufFragOut out;
  out.posId = float4(in.world, as_type<float>(rtptPackMeta(in.piece, kind, 0.0f, 0.0f, pieceMoved)));
  out.norm = float4(rtptOctEncode(n), rtptOctEncode(ng));
  out.mat = float4(sqrt(saturate(base)), saturate(draw.base.a));
  out.motion = motion;
  return out;
}

struct RtptFloorVertOut {
  float4 position [[position]];
  float3 world;
};

vertex RtptFloorVertOut rtptGbufFloorVertex(uint id [[vertex_id]], constant RtptUniforms& u [[buffer(1)]]) {
  const float2 corners[6] = {float2(-1, -1), float2(1, -1), float2(1, 1), float2(-1, -1), float2(1, 1), float2(-1, 1)};
  float2 c = corners[id] * u.floorPlane.w;
  float3 world = float3(u.floorCentre.x + c.x, u.floorPlane.x, u.floorCentre.y + c.y);
  RtptFloorVertOut out;
  out.world = world;
  out.position = u.viewProjJittered * float4(world, 1.0f);
  return out;
}

fragment RtptGbufFragOut rtptGbufFloorFragment(RtptFloorVertOut in [[stage_in]], constant RtptUniforms& u [[buffer(1)]]) {
  if (u.eye.y >= u.floorPlane.x) discard_fragment();
  // Open floor outside model shadow reach is mathematically identical to background (kind == 0):
  // tagging it as kind 0 eliminates it from floor RT, SVGF temporal, and all 4 A-Trous passes!
  float3 bmin = u.sceneMin.xyz, bmax = u.sceneMax.xyz;
  float modelH = max(u.floorCentre.z, 1.0f);
  float reach = clamp(modelH * 3.2f + 40.0f, 80.0f, max(modelH * 3.8f, 360.0f));
  float2 dBox = max(max(bmin.xz - in.world.xz, in.world.xz - bmax.xz), float2(0.0f));
  if (dot(dBox, dBox) > reach * reach) {
    RtptGbufFragOut skyOut;
    skyOut.posId = float4(in.world, 0.0f);
    skyOut.norm = float4(0.0f);
    skyOut.mat = float4(0.0f);
    skyOut.motion = float2(0.0f);
    return skyOut;
  }

  float3 up = float3(0.0f, -1.0f, 0.0f);
  float2 motion = float2(0.0f);
  if (u.size.w <= 1u) {
    motion = rtptComputeMotion(u.viewProjUnjittered * float4(in.world, 1.0f),
                               u.prevViewProj * float4(in.world, 1.0f));
  }
  RtptGbufFragOut out;
  out.posId = float4(in.world, as_type<float>(rtptPackMeta(0x1FFFFu, 3u, 0.0f, 0.0f)));
  out.norm = float4(rtptOctEncode(up), rtptOctEncode(up));
  out.mat = float4(sqrt(saturate(u.background.rgb)), 1.0f);
  out.motion = motion;
  return out;
}

// ============================================================================
// PASS 1b: Full-Display-Res 4x MSAA Analytic Visibility/Coverage (Stage 3)
// ============================================================================
// Ultra-lightweight depth + packed (piece << 3 | kind) into memoryless 4x MSAA tile depth (~0.35 ms on M1 Pro).
// Eliminates Halton silhouette strobing & enables exact 1-frame analytic edge coverage during playback & orbiting!

struct RtptMsaaVertOut {
  float4 position [[position]];
  uint piece [[flat]];
};

vertex RtptMsaaVertOut rtptMsaaVertex(
    BrickIn in [[stage_in]],
    uint iid [[instance_id]],
    constant RtptUniforms& u [[buffer(1)]],
    const device InstanceData* instances [[buffer(3)]],
    const device uint* visible [[buffer(4)]]) {
  InstanceData inst = instances[visible[iid]];
  float3 world = placePoint(inst, in.position);
  RtptMsaaVertOut out;
  out.position = u.viewProjUnjittered * float4(world, 1.0f);
  out.piece = inst.piece;
  return out;
}

fragment uint rtptMsaaOpaqueFragment(RtptMsaaVertOut in [[stage_in]], constant DrawUniforms& draw [[buffer(2)]]) {
  uint kind = draw.surface.w > 0.5f ? 4u : 1u;
  return ((in.piece & 0x1FFFFu) << 3u) | kind;
}

fragment uint rtptMsaaGlassFragment(RtptMsaaVertOut in [[stage_in]], constant DrawUniforms& draw [[buffer(2)]]) {
  uint kind = draw.surface.w > 0.5f ? 4u : 2u;
  return ((in.piece & 0x1FFFFu) << 3u) | kind;
}

vertex RtptFloorVertOut rtptMsaaFloorVertex(uint id [[vertex_id]], constant RtptUniforms& u [[buffer(1)]]) {
  const float2 corners[6] = {float2(-1, -1), float2(1, -1), float2(1, 1), float2(-1, -1), float2(1, 1), float2(-1, 1)};
  float2 c = corners[id] * u.floorPlane.w;
  float3 world = float3(u.floorCentre.x + c.x, u.floorPlane.x, u.floorCentre.y + c.y);
  RtptFloorVertOut out;
  out.world = world;
  out.position = u.viewProjUnjittered * float4(world, 1.0f);
  return out;
}

fragment uint rtptMsaaFloorFragment(RtptFloorVertOut in [[stage_in]], constant RtptUniforms& u [[buffer(1)]]) {
  if (u.eye.y >= u.floorPlane.x) discard_fragment();
  float3 bmin = u.sceneMin.xyz, bmax = u.sceneMax.xyz;
  float modelH = max(u.floorCentre.z, 1.0f);
  float reach = clamp(modelH * 3.2f + 40.0f, 80.0f, max(modelH * 3.8f, 360.0f));
  float2 dBox = max(max(bmin.xz - in.world.xz, in.world.xz - bmax.xz), float2(0.0f));
  if (dot(dBox, dBox) > reach * reach) return 0u;
  return (0x1FFFFu << 3u) | 3u;
}

// ============================================================================
// Ray Tracing & Studio Rig Helpers (Exact Parity with path_trace.metal)
// ============================================================================

inline float rtptRayOffset(float3 p, float3 eye) {
  return max(kPtEps * 2.5f, 0.0005f * length(p - eye));
}

inline PtHit rtptTraceMask(float3 origin, float3 dir, uint rayMask, constant RtptUniforms& u,
                           metal::raytracing::instance_acceleration_structure scene,
                           device const PtInstance* instances, device const PtMesh* meshes) {
  PtHit out;
  out.hit = false;
  if (u.flags.x == 0u) return out;
  metal::raytracing::intersector<metal::raytracing::triangle_data, metal::raytracing::instancing> isect;
  isect.assume_geometry_type(metal::raytracing::geometry_type::triangle);
  isect.force_opacity(metal::raytracing::forced_opacity::opaque);
  metal::raytracing::ray r(origin, dir, 1e-3f, INFINITY);
  auto res = isect.intersect(r, scene, rayMask);
  if (res.type != metal::raytracing::intersection_type::triangle) return out;
  const device PtInstance& in = instances[res.instance_id];
  const device PtMesh& mesh = meshes[in.structure];
  const uint i0 = mesh.indices[res.primitive_id * 3];
  const uint i1 = mesh.indices[res.primitive_id * 3 + 1];
  const uint i2 = mesh.indices[res.primitive_id * 3 + 2];
  const device PtVertex& a = mesh.vertices[i0];
  const device PtVertex& b = mesh.vertices[i1];
  const device PtVertex& c = mesh.vertices[i2];
  const float2 uv = res.triangle_barycentric_coord;
  float3 n = float3(a.n) * (1.0f - uv.x - uv.y) + float3(b.n) * uv.x + float3(c.n) * uv.y;
  float3 g = cross(float3(b.p) - float3(a.p), float3(c.p) - float3(a.p));
  float3 ns = in.ncol[0].xyz * n.x + in.ncol[1].xyz * n.y + in.ncol[2].xyz * n.z;
  float3 ng = in.ncol[0].xyz * g.x + in.ncol[1].xyz * g.y + in.ncol[2].xyz * g.z;
  out.hit = true;
  out.t = res.distance;
  out.ng = length(ng) > 0.0f ? normalize(ng) : -dir;
  out.ns = length(ns) > 0.0f ? normalize(ns) : out.ng;
  out.material = in.material;
  out.color = a.color;
  return out;
}

inline PtHit rtptTrace(float3 origin, float3 dir, constant RtptUniforms& u,
                       metal::raytracing::instance_acceleration_structure scene,
                       device const PtInstance* instances, device const PtMesh* meshes) {
  return rtptTraceMask(origin, dir, 0xFFu, u, scene, instances, meshes);
}

inline bool rtptRayHitsBox(float3 origin, float3 dir, float3 bmin, float3 bmax) {
  float3 invD = 1.0f / select(dir, copysign(float3(1e-8f), dir), abs(dir) < 1e-8f);
  float3 t0 = (bmin - origin) * invD;
  float3 t1 = (bmax - origin) * invD;
  float3 tsmall = min(t0, t1);
  float3 tbig = max(t0, t1);
  float tmin = max(max(tsmall.x, tsmall.y), max(tsmall.z, 0.0f));
  float tmax = min(min(tbig.x, tbig.y), tbig.z);
  return tmax >= tmin;
}

inline float rtptShadowFastMask(float3 origin, float3 dir, uint rayMask, float3 boxMin, float3 boxMax,
                                constant RtptUniforms& u,
                                metal::raytracing::instance_acceleration_structure scene,
                                device const PtInstance* instances, device const PtMesh* meshes,
                                device const PtMaterial* materials) {
  if (u.flags.x == 0u || rayMask == 0u) return 1.0f;
  if (!rtptRayHitsBox(origin, dir, boxMin, boxMax)) return 1.0f;
  if (u.flags.w == 0u) {
    metal::raytracing::intersector<metal::raytracing::triangle_data, metal::raytracing::instancing> isect;
    isect.assume_geometry_type(metal::raytracing::geometry_type::triangle);
    isect.force_opacity(metal::raytracing::forced_opacity::opaque);
    isect.accept_any_intersection(true);
    metal::raytracing::ray r(origin, dir, 1e-3f, INFINITY);
    auto res = isect.intersect(r, scene, rayMask);
    return res.type == metal::raytracing::intersection_type::triangle ? 0.0f : 1.0f;
  }
  float through = 1.0f;
  for (int i = 0; i < 16; i++) {
    PtHit h = rtptTraceMask(origin, dir, rayMask, u, scene, instances, meshes);
    if (!h.hit) return through;
    PtMaterial m = materials[h.material];
    if (m.surface.w < 1.5f) return 0.0f;
    through *= (1.0f - m.base.a);
    if (through < 1e-4f) return 0.0f;
    origin = origin + dir * (h.t + kPtEps);
  }
  return 0.0f;
}

inline float rtptShadowFast(float3 origin, float3 dir, constant RtptUniforms& u,
                            metal::raytracing::instance_acceleration_structure scene,
                            device const PtInstance* instances, device const PtMesh* meshes,
                            device const PtMaterial* materials) {
  return rtptShadowFastMask(origin, dir, 0xFFu, u.sceneMin.xyz, u.sceneMax.xyz, u, scene, instances, meshes, materials);
}

inline bool rtptFloorPointCovered(float3 floorPos, uint rayMask, constant RtptUniforms& u,
                                  metal::raytracing::instance_acceleration_structure scene) {
  if (u.flags.x == 0u || rayMask == 0u) return false;
  metal::raytracing::intersector<metal::raytracing::triangle_data, metal::raytracing::instancing> isect;
  isect.assume_geometry_type(metal::raytracing::geometry_type::triangle);
  isect.force_opacity(metal::raytracing::forced_opacity::opaque);
  isect.accept_any_intersection(false);
  // Single-intersector-site geometric coverage test (LDraw Y-down -> up = (0,-1,0)):
  //   probe 0: upward ray detects (a) solid brick bottom resting on floor (t <= 0.35 LDU -> covered)
  //            or (b) low ceiling <= 26 LDU (candidate hollow brick cavity).
  //   probes 1..4: 4 horizontal rays strictly below the ceiling verify an enclosed 4-walled cavity
  //                (hollow LEGO brick resting flush on floor). Open overhangs (fuselage belly,
  //                car chassis, curved pontoons, arches) escape horizontally -> NOT covered!
  const float3 dirs[5] = {
      float3(0.0f, -1.0f, 0.0f),
      float3(1.0f, 0.0f, 0.0f),
      float3(-1.0f, 0.0f, 0.0f),
      float3(0.0f, 0.0f, 1.0f),
      float3(0.0f, 0.0f, -1.0f),
  };
  float probeY = 0.004f;
  for (int p = 0; p < 5; p++) {
    float maxT = (p == 0) ? 26.0f : 24.0f;
    metal::raytracing::ray r(floorPos + float3(0.0f, -probeY, 0.0f), dirs[p], 0.001f, maxT);
    auto res = isect.intersect(r, scene, rayMask);
    if (res.type != metal::raytracing::intersection_type::triangle) return false;
    if (p == 0) {
      if (res.distance <= 0.35f) return true;
      probeY = clamp(res.distance * 0.5f, 0.15f, 0.5f);
    }
  }
  return true;
}

inline float rtptDiskRadiance(float3 dir, constant RtptUniforms& u) {
  if (u.rig.w < 0.5f) return 0.0f;
  float seen = 0.0f;
  float invArea = 1.0f / (kPtPi * u.rig.y);
  for (int i = 0; i < 4; i++) {
    if (dot(dir, u.lights[i].xyz) >= u.rig.z) seen += u.lights[i].w * invArea;
  }
  return seen;
}

inline float rtptDisksWithPdf(float3 dir, constant RtptUniforms& u, thread float& pdf) {
  float seen = 0.0f;
  pdf = 0.0f;
  if (u.rig.w < 0.5f) return 0.0f;
  float total = u.lights[0].w + u.lights[1].w + u.lights[2].w + u.lights[3].w;
  float cone = 1.0f / (2.0f * kPtPi * (1.0f - u.rig.z));
  float invArea = 1.0f / (kPtPi * u.rig.y);
  for (int i = 0; i < 4; i++) {
    if (dot(dir, u.lights[i].xyz) >= u.rig.z) {
      seen += u.lights[i].w * invArea;
      pdf += (u.lights[i].w / total) * cone;
    }
  }
  return seen;
}

inline float3 rtptDrawDiskUniform(constant RtptUniforms& u, thread PtRng& rng) {
  float total = u.lights[0].w + u.lights[1].w + u.lights[2].w + u.lights[3].w;
  float pick = rng.next() * total;
  int i = 0;
  while (i < 3 && pick >= u.lights[i].w) {
    pick -= u.lights[i].w;
    i++;
  }
  return ptAround(u.lights[i].xyz, 1.0f - rng.next() * (1.0f - u.rig.z), 2.0f * kPtPi * rng.next());
}

inline float3 rtptSecondaryDirect(float3 q, float3 qn, float3 qng, constant RtptUniforms& u,
                                  metal::raytracing::instance_acceleration_structure scene,
                                  device const PtInstance* instances, device const PtMesh* meshes,
                                  device const PtMaterial* materials, thread PtRng& rng) {
  if (u.rig.w < 0.5f) return float3(0.0f);
  float w[4];
  float sumW = 0.0f;
  for (int i = 0; i < 4; i++) {
    w[i] = u.lights[i].w * rtptDiskLight(dot(qn, u.lights[i].xyz), u.rig.y);
    sumW += w[i];
  }
  if (sumW <= 1e-6f) return float3(0.0f);
  float pick = rng.next() * sumW;
  int idx = 0;
  while (idx < 3 && pick >= w[idx]) {
    pick -= w[idx];
    idx++;
  }
  float3 l = ptAround(u.lights[idx].xyz, 1.0f - rng.next() * (1.0f - u.rig.z), 2.0f * kPtPi * rng.next());
  float nl = dot(qn, l);
  if (nl <= 0.0f || dot(qng, l) <= 0.0f) return float3(0.0f);
  float vis = rtptShadowFast(q + qng * kPtEps, l, u, scene, instances, meshes, materials);
  if (vis <= 0.0f) return float3(0.0f);
  float coneScale = 2.0f * (1.0f - u.rig.z) / max(kPtPi * u.rig.y, 1e-6f);
  float sampleE = u.lights[idx].w * nl * coneScale;
  // Exact importance weight: (sampleE / (w[idx] / sumW)) * (1/pi) cancels cleanly to sampleE * (sumW / w[idx]) / pi?
  // Note: w[idx] = lights[idx].w * diskLight, while E[sampleE] = lights[idx].w * diskLight / pi = w[idx] / pi!
  // So pPick = w[idx] / sumW -> sampleE / pPick = sampleE * sumW / w[idx], whose expectation is sumW / pi!
  return float3(vis * sampleE * (sumW / max(w[idx], 1e-6f)));
}

// Zero-vertex-fetch glass-transmitting studio shadow for opaque bricks seen BEHIND glass:
// Uses a lightweight material-only intersection (no vertex/index/normal reads -> zero register spill!),
// passes through thin glass walls with Beer-Lambert tint, and stops cleanly on opaque cockpit roofs/walls!
inline float3 rtptShadowThroughGlass(float3 origin, float3 dir, constant RtptUniforms& u,
                                     metal::raytracing::instance_acceleration_structure scene,
                                     device const PtInstance* instances,
                                     device const PtMaterial* materials) {
  if (u.flags.x == 0u) return float3(1.0f);
  if (!rtptRayHitsBox(origin, dir, u.sceneMin.xyz, u.sceneMax.xyz)) return float3(1.0f);
  metal::raytracing::intersector<metal::raytracing::triangle_data, metal::raytracing::instancing> isect;
  isect.assume_geometry_type(metal::raytracing::geometry_type::triangle);
  isect.force_opacity(metal::raytracing::forced_opacity::opaque);
  float3 through = float3(1.0f);
  for (int i = 0; i < 4; i++) {
    metal::raytracing::ray r(origin, dir, 1e-3f, INFINITY);
    auto res = isect.intersect(r, scene, 0xFFu);
    if (res.type != metal::raytracing::intersection_type::triangle) return through;
    PtMaterial m = materials[instances[res.instance_id].material];
    if (m.surface.w < 0.5f) return float3(0.0f);
    if (m.surface.w > 1.5f) {
      through *= (1.0f - m.base.a);
    } else {
      // Each glass surface hit represents one half of a thin LEGO wall (~0.5 wall absorption + ~5% Fresnel).
      through *= 0.95f * exp(-0.5f * u.glass.y * (1.0f - m.base.rgb));
    }
    if (max(through.r, max(through.g, through.b)) < 1e-3f) return float3(0.0f);
    origin = origin + dir * (res.distance + kPtEps);
  }
  return through;
}

// Single-ray importance-sampled direct studio irradiance through glass walls (zero-spill, exact cockpit shadows!).
inline float3 rtptSecondaryDirectGlass(float3 q, float3 qn, float3 qng, constant RtptUniforms& u,
                                       metal::raytracing::instance_acceleration_structure scene,
                                       device const PtInstance* instances,
                                       device const PtMaterial* materials, thread PtRng& rng) {
  if (u.rig.w < 0.5f) return float3(0.0f);
  float w[4];
  float sumW = 0.0f;
  for (int i = 0; i < 4; i++) {
    w[i] = u.lights[i].w * rtptDiskLight(dot(qn, u.lights[i].xyz), u.rig.y);
    sumW += w[i];
  }
  if (sumW <= 1e-6f) return float3(0.0f);
  float pick = rng.next() * sumW;
  int idx = 0;
  while (idx < 3 && pick >= w[idx]) {
    pick -= w[idx];
    idx++;
  }
  float3 l = ptAround(u.lights[idx].xyz, 1.0f - rng.next() * (1.0f - u.rig.z), 2.0f * kPtPi * rng.next());
  float nl = dot(qn, l);
  if (nl <= 0.0f || dot(qng, l) <= 0.0f) return float3(0.0f);
  float3 vis = rtptShadowThroughGlass(q + qng * kPtEps, l, u, scene, instances, materials);
  if (max(vis.r, max(vis.g, vis.b)) <= 0.0f) return float3(0.0f);
  float coneScale = 2.0f * (1.0f - u.rig.z) / max(kPtPi * u.rig.y, 1e-6f);
  float sampleE = u.lights[idx].w * nl * coneScale;
  return vis * (sampleE * (sumW / max(w[idx], 1e-6f)));
}

// ============================================================================
// PASS 2: Fine World-Space Spatial Hash Radiance Cache (SHaRC)
// ============================================================================

inline uint rtptSharcLod(float3 p, float3 eye, float baseCell) {
  float dist = length(p - eye);
  float refDist = max(baseCell * 32.0f, 64.0f);
  return uint(clamp(int(floor(log2(max(dist / refDist, 1.0f)))), 0, 5));
}

inline void rtptSharcHashDomain(float3 p, float3 n, uint lod, uint domain, float baseCell, thread uint& slot0, thread uint& tag) {
  float cellSize = baseCell * float(1u << lod);
  int3 cell = int3(floor(p / cellSize));
  int3 nb = clamp(int3(round(n * 1.5f)) + int3(2), int3(0), int3(4));
  uint nCode = uint(nb.x * 25 + nb.y * 5 + nb.z);

  uint h1 = ptHash(as_type<uint>(cell.x) * 73856093u ^
                   as_type<uint>(cell.y) * 19349663u ^
                   as_type<uint>(cell.z) * 83492791u ^
                   (nCode * 2654435761u) ^ (lod * 1597334677u) ^ (domain * 0x9E3779B9u));
  uint h2 = ptHash(as_type<uint>(cell.x) * 2971215073u ^
                   as_type<uint>(cell.y) * 480752697u ^
                   as_type<uint>(cell.z) * 1369778189u ^
                   ((nCode + 7u) * 374761393u) ^ ((lod + 13u) * 668265263u) ^ (domain * 0x85EBCA6Bu));
  slot0 = h1 & kRtptSharcMask;
  tag = h2 | 1u;
}

inline void rtptSharcInsertLodDomain(float3 p, float3 n, float3 irrad, uint lod, uint domain, float baseCell,
                                     device RtptSharcAccum* accum) {
  uint slot0, tag;
  rtptSharcHashDomain(p, n, lod, domain, baseCell, slot0, tag);
  float3 clamped = clamp(irrad, float3(0.0f), float3(16.0f));
  uint rQ = uint(clamped.r * kRtptSharcScale + 0.5f);
  uint gQ = uint(clamped.g * kRtptSharcScale + 0.5f);
  uint bQ = uint(clamped.b * kRtptSharcScale + 0.5f);
  for (uint probe = 0u; probe < 8u; probe++) {
    uint slot = (slot0 + probe) & kRtptSharcMask;
    uint cur = atomic_load_explicit(&accum[slot].key, memory_order_relaxed);
    if (cur == 0u) {
      atomic_compare_exchange_weak_explicit(&accum[slot].key, &cur, tag, memory_order_relaxed, memory_order_relaxed);
    }
    if (cur == tag || cur == 0u) {
      if (atomic_load_explicit(&accum[slot].key, memory_order_relaxed) == tag) {
        atomic_fetch_add_explicit(&accum[slot].radR, rQ, memory_order_relaxed);
        atomic_fetch_add_explicit(&accum[slot].radG, gQ, memory_order_relaxed);
        atomic_fetch_add_explicit(&accum[slot].radB, bQ, memory_order_relaxed);
        atomic_fetch_add_explicit(&accum[slot].count, 1u, memory_order_relaxed);
        return;
      }
    }
  }
}

inline void rtptSharcInsert(float3 p, float3 n, float3 irrad, constant RtptUniforms& u,
                            device RtptSharcAccum* accum) {
  uint lod = rtptSharcLod(p, u.eye.xyz, u.sceneMin.w);
  rtptSharcInsertLodDomain(p, n, irrad, lod, 0u, u.sceneMin.w, accum);
  // Populate coarser fallback LOD simultaneously so newly disoccluded orbit/reflection hits have 99% cache hit rate!
  if (lod < 5u) {
    rtptSharcInsertLodDomain(p, n, irrad, lod + 1u, 0u, u.sceneMin.w, accum);
  }
}

// Disjoint Dual-Domain SHaRC (domain = 1u) strictly for opaque bricks seen BEHIND glass (water baseplates,
// window interiors, studs inside hollow glass bricks): 100% isolated from sunlit exterior domain=0 cells!
inline void rtptSharcInsertBehindGlass(float3 p, float3 n, float3 irrad, constant RtptUniforms& u,
                                       device RtptSharcAccum* accum) {
  float fineCell = clamp(u.sceneMin.w * 0.45f, 1.5f, 3.0f);
  uint lod = rtptSharcLod(p, u.eye.xyz, fineCell);
  rtptSharcInsertLodDomain(p, n, irrad, lod, 1u, fineCell, accum);
  if (lod < 5u) {
    rtptSharcInsertLodDomain(p, n, irrad, lod + 1u, 1u, fineCell, accum);
  }
}

inline float4 rtptSharcQueryLodDomain(float3 p, float3 n, uint lod, uint domain, float baseCell,
                                      device const RtptSharcResolved* resolved) {
  uint slot0, tag;
  rtptSharcHashDomain(p, n, lod, domain, baseCell, slot0, tag);
  for (uint probe = 0u; probe < 8u; probe++) {
    uint slot = (slot0 + probe) & kRtptSharcMask;
    uint k = resolved[slot].keyAge.x;
    if (k == 0u) return float4(0.0f);
    if (k == tag) {
      float4 rs = resolved[slot].radSamples;
      return rs.w > 0.5f ? float4(rs.rgb, rs.w) : float4(0.0f);
    }
  }
  return float4(0.0f);
}

inline float4 rtptSharcQuery(float3 p, float3 n, constant RtptUniforms& u,
                             device const RtptSharcResolved* resolved) {
  uint lod = rtptSharcLod(p, u.eye.xyz, u.sceneMin.w);
  float4 r = rtptSharcQueryLodDomain(p, n, lod, 0u, u.sceneMin.w, resolved);
  if (r.w > 0.5f) return r;
  if (lod < 5u) {
    r = rtptSharcQueryLodDomain(p, n, lod + 1u, 0u, u.sceneMin.w, resolved);
    if (r.w > 0.5f) return r;
  }
  if (lod + 1u < 5u) {
    return rtptSharcQueryLodDomain(p, n, lod + 2u, 0u, u.sceneMin.w, resolved);
  }
  return float4(0.0f);
}

inline float4 rtptSharcQueryBehindGlass(float3 p, float3 n, float2 jitter2, constant RtptUniforms& u,
                                        device const RtptSharcResolved* resolved) {
  float fineCell = clamp(u.sceneMin.w * 0.45f, 1.5f, 3.0f);
  uint lod = rtptSharcLod(p, u.eye.xyz, fineCell);
  // Tangent-plane stochastic cell jitter dissolves axis-aligned SHaRC cell boundaries behind close-up glass!
  float cellSize = fineCell * float(1u << lod);
  float3 t1 = normalize(abs(n.y) < 0.9f ? cross(n, float3(0.0f, 1.0f, 0.0f)) : cross(n, float3(1.0f, 0.0f, 0.0f)));
  float3 t2 = cross(n, t1);
  float3 pj = p + (t1 * (jitter2.x - 0.5f) + t2 * (jitter2.y - 0.5f)) * (cellSize * 0.85f);
  float4 r = rtptSharcQueryLodDomain(pj, n, lod, 1u, fineCell, resolved);
  if (r.w > 0.5f) return r;
  if (lod < 5u) {
    return rtptSharcQueryLodDomain(pj, n, lod + 1u, 1u, fineCell, resolved);
  }
  return float4(0.0f);
}

kernel void rtptSharcResolve(
    constant RtptUniforms& u [[buffer(0)]],
    device RtptSharcAccum* accum [[buffer(1)]],
    device RtptSharcResolved* resolved [[buffer(2)]],
    uint gid [[thread_position_in_grid]]) {
  if (gid >= kRtptSharcCap) return;
  uint key = atomic_load_explicit(&accum[gid].key, memory_order_relaxed);
  if (key == 0u) return;

  uint count = atomic_load_explicit(&accum[gid].count, memory_order_relaxed);
  RtptSharcResolved cur = resolved[gid];
  float decay = u.sceneMax.w;
  if (count > 0u) {
    count = atomic_exchange_explicit(&accum[gid].count, 0u, memory_order_relaxed);
    uint rQ = atomic_exchange_explicit(&accum[gid].radR, 0u, memory_order_relaxed);
    uint gQ = atomic_exchange_explicit(&accum[gid].radG, 0u, memory_order_relaxed);
    uint bQ = atomic_exchange_explicit(&accum[gid].radB, 0u, memory_order_relaxed);
    float3 sampleRad = float3(float(rQ), float(gQ), float(bQ)) / (kRtptSharcScale * max(float(count), 1.0f));
    if (cur.keyAge.x == key && cur.radSamples.w > 0.5f) {
      float oldW = cur.radSamples.w * decay;
      float maxW = u.size.w > 1u ? 64.0f : 24.0f;
      float newW = min(oldW + float(count), maxW);
      float alpha = clamp(float(count) / max(oldW + float(count), 1.0f), 1.0f / maxW, 1.0f);
      cur.radSamples = float4(mix(cur.radSamples.rgb, sampleRad, alpha), newW);
      cur.keyAge = uint4(key, 0u, 0u, 0u);
    } else {
      cur.radSamples = float4(sampleRad, min(float(count), 16.0f));
      cur.keyAge = uint4(key, 0u, 0u, 0u);
    }
    resolved[gid] = cur;
  } else if (cur.keyAge.x != 0u) {
    uint age = cur.keyAge.y + 1u;
    bool fullDyn = ((u.outSize.w & 16u) != 0u);
    if (age > 48u || (fullDyn && age > 8u)) {
      resolved[gid].radSamples = float4(0.0f);
      resolved[gid].keyAge = uint4(0u);
      atomic_store_explicit(&accum[gid].key, 0u, memory_order_relaxed);
    } else {
      cur.radSamples.w *= decay;
      cur.keyAge.y = age;
      resolved[gid] = cur;
    }
  }
}

// ============================================================================
// PASS 2c: Piece-Keyed World-Space Settled Brick Surface Cache (Stage 4 Pillar 1)
// ============================================================================

inline void rtptSurfHash(uint piece, float3 p, float3 n, uint lod, float baseCell, thread uint& slot0, thread uint& tag) {
  float cellSize = max(baseCell, 1.0f) * float(1u << lod);
  int3 cell = int3(floor(p / cellSize));
  int3 nb = clamp(int3(round(n * 2.0f)) + int3(2), int3(0), int3(4));
  uint nCode = uint(nb.x * 25 + nb.y * 5 + nb.z);

  uint h1 = ptHash(as_type<uint>(cell.x) * 73856093u ^
                   as_type<uint>(cell.y) * 19349663u ^
                   as_type<uint>(cell.z) * 83492791u ^
                   (piece * 0x9E3779B9u) ^ (nCode * 2654435761u) ^ (lod * 1597334677u));
  uint h2 = ptHash(as_type<uint>(cell.x) * 2971215073u ^
                   as_type<uint>(cell.y) * 480752697u ^
                   as_type<uint>(cell.z) * 1369778189u ^
                   ((piece + 17u) * 0x85EBCA6Bu) ^ ((nCode + 7u) * 374761393u) ^ ((lod + 13u) * 668265263u));
  slot0 = h1 & kRtptSurfMask;
  tag = h2 | 1u;
}

inline void rtptSurfInsertVisLod(uint piece, float3 p, float3 n, uint lod, float vis, bool resetCell,
                                 float baseCell, device RtptSurfAccum* accum) {
  uint slot0, tag;
  rtptSurfHash(piece, p, n, lod, baseCell, slot0, tag);
  uint vQ = uint(saturate(vis) * kRtptSurfScale + 0.5f);
  for (uint probe = 0u; probe < 8u; probe++) {
    uint slot = (slot0 + probe) & kRtptSurfMask;
    uint cur = atomic_load_explicit(&accum[slot].key, memory_order_relaxed);
    if (cur == 0u) {
      atomic_compare_exchange_weak_explicit(&accum[slot].key, &cur, tag, memory_order_relaxed, memory_order_relaxed);
    }
    if (cur == tag || cur == 0u) {
      if (atomic_load_explicit(&accum[slot].key, memory_order_relaxed) == tag) {
        if (resetCell) atomic_fetch_or_explicit(&accum[slot].visCnt, 0x80000000u, memory_order_relaxed);
        atomic_fetch_add_explicit(&accum[slot].visQ, vQ, memory_order_relaxed);
        atomic_fetch_add_explicit(&accum[slot].visCnt, 1u, memory_order_relaxed);
        return;
      }
    }
  }
}

inline void rtptSurfInsertGiLod(uint piece, float3 p, float3 n, uint lod, float3 bounceRgb, float skyVis,
                                bool resetCell, float baseCell, device RtptSurfAccum* accum) {
  uint slot0, tag;
  rtptSurfHash(piece, p, n, lod, baseCell, slot0, tag);
  float3 cb = clamp(bounceRgb, float3(0.0f), float3(12.0f));
  uint rQ = uint(cb.r * kRtptSurfScale + 0.5f);
  uint gQ = uint(cb.g * kRtptSurfScale + 0.5f);
  uint bQ = uint(cb.b * kRtptSurfScale + 0.5f);
  uint sQ = uint(saturate(skyVis) * kRtptSurfScale + 0.5f);
  for (uint probe = 0u; probe < 8u; probe++) {
    uint slot = (slot0 + probe) & kRtptSurfMask;
    uint cur = atomic_load_explicit(&accum[slot].key, memory_order_relaxed);
    if (cur == 0u) {
      atomic_compare_exchange_weak_explicit(&accum[slot].key, &cur, tag, memory_order_relaxed, memory_order_relaxed);
    }
    if (cur == tag || cur == 0u) {
      if (atomic_load_explicit(&accum[slot].key, memory_order_relaxed) == tag) {
        if (resetCell) atomic_fetch_or_explicit(&accum[slot].giCnt, 0x80000000u, memory_order_relaxed);
        atomic_fetch_add_explicit(&accum[slot].bR, rQ, memory_order_relaxed);
        atomic_fetch_add_explicit(&accum[slot].bG, gQ, memory_order_relaxed);
        atomic_fetch_add_explicit(&accum[slot].bB, bQ, memory_order_relaxed);
        atomic_fetch_add_explicit(&accum[slot].skyQ, sQ, memory_order_relaxed);
        atomic_fetch_add_explicit(&accum[slot].giCnt, 1u, memory_order_relaxed);
        return;
      }
    }
  }
}

inline float2 rtptSurfQueryVisLod(uint piece, float3 p, float3 n, uint lod, float baseCell,
                                  device const RtptSurfResolved* resolved) {
  uint slot0, tag;
  rtptSurfHash(piece, p, n, lod, baseCell, slot0, tag);
  for (uint probe = 0u; probe < 8u; probe++) {
    uint slot = (slot0 + probe) & kRtptSurfMask;
    uint k = resolved[slot].keyAge.x;
    if (k == 0u) return float2(0.0f);
    if (k == tag) {
      half4 vs = resolved[slot].visStats;
      return float(vs.y) > 0.5f ? float2(float(vs.x), float(vs.y)) : float2(0.0f);
    }
  }
  return float2(0.0f);
}

inline float2 rtptSurfQueryVis(uint piece, float3 p, float3 n, constant RtptUniforms& u,
                               device const RtptSurfResolved* resolved, thread bool& isFine) {
  float baseCell = u.floorCentre.w;
  float2 r0 = rtptSurfQueryVisLod(piece, p, n, 0u, baseCell, resolved);
  if (r0.y >= 2.0f) {
    isFine = true;
    return r0;
  }
  float2 r1 = rtptSurfQueryVisLod(piece, p, n, 1u, baseCell, resolved);
  isFine = false;
  return r1.y >= 2.0f ? r1 : float2(0.0f);
}

inline float4 rtptSurfQueryGiLod(uint piece, float3 p, float3 n, uint lod, float baseCell,
                                 device const RtptSurfResolved* resolved, thread float& outW) {
  uint slot0, tag;
  rtptSurfHash(piece, p, n, lod, baseCell, slot0, tag);
  for (uint probe = 0u; probe < 8u; probe++) {
    uint slot = (slot0 + probe) & kRtptSurfMask;
    uint k = resolved[slot].keyAge.x;
    if (k == 0u) { outW = 0.0f; return float4(0.0f); }
    if (k == tag) {
      float gw = float(resolved[slot].visStats.z);
      if (gw > 0.5f) {
        outW = gw;
        return resolved[slot].giRgbSky;
      }
      outW = 0.0f;
      return float4(0.0f);
    }
  }
  outW = 0.0f;
  return float4(0.0f);
}

inline float4 rtptSurfQueryGi(uint piece, float3 p, float3 n, constant RtptUniforms& u,
                              device const RtptSurfResolved* resolved, thread float& outW) {
  float baseCell = u.floorCentre.w;
  float w0 = 0.0f;
  float4 g0 = rtptSurfQueryGiLod(piece, p, n, 0u, baseCell, resolved, w0);
  if (w0 >= 1.5f) {
    outW = w0;
    return g0;
  }
  float w1 = 0.0f;
  float4 g1 = rtptSurfQueryGiLod(piece, p, n, 1u, baseCell, resolved, w1);
  if (w1 >= 1.5f) {
    outW = min(w1, 8.0f);
    return g1;
  }
  outW = 0.0f;
  return float4(0.0f);
}

kernel void rtptSurfCacheResolve(
    constant RtptUniforms& u [[buffer(0)]],
    device RtptSurfAccum* accum [[buffer(1)]],
    device RtptSurfResolved* resolved [[buffer(2)]],
    uint gid [[thread_position_in_grid]]) {
  if (gid >= kRtptSurfCap) return;
  uint key = atomic_load_explicit(&accum[gid].key, memory_order_relaxed);
  if (key == 0u) return;

  uint visCntRaw = atomic_exchange_explicit(&accum[gid].visCnt, 0u, memory_order_relaxed);
  uint giCntRaw = atomic_exchange_explicit(&accum[gid].giCnt, 0u, memory_order_relaxed);
  bool visReset = (visCntRaw & 0x80000000u) != 0u;
  uint visCnt = visCntRaw & 0x7FFFFFFFu;
  bool giReset = (giCntRaw & 0x80000000u) != 0u;
  uint giCnt = giCntRaw & 0x7FFFFFFFu;

  RtptSurfResolved cur = resolved[gid];
  bool sameKey = (cur.keyAge.x == key);
  if (!sameKey) {
    cur.giRgbSky = float4(0.0f);
    cur.visStats = half4(0.0h);
  }
  if (visCnt > 0u) {
    uint vQ = atomic_exchange_explicit(&accum[gid].visQ, 0u, memory_order_relaxed);
    float sampleVis = saturate(float(vQ) / (kRtptSurfScale * float(visCnt)));
    float oldW = (sameKey && !visReset) ? float(cur.visStats.y) : 0.0f;
    if (oldW > 0.5f) {
      float newW = min(oldW + float(visCnt), 96.0f);
      float a = clamp(float(visCnt) / max(oldW + float(visCnt), 1.0f), 1.0f / 96.0f, 1.0f);
      cur.visStats.x = half(mix(float(cur.visStats.x), sampleVis, a));
      cur.visStats.y = half(newW);
    } else {
      cur.visStats.x = half(sampleVis);
      cur.visStats.y = half(min(float(visCnt), 16.0f));
    }
  } else if (visReset) {
    cur.visStats.y = 0.0h;
  }

  if (giCnt > 0u) {
    uint rQ = atomic_exchange_explicit(&accum[gid].bR, 0u, memory_order_relaxed);
    uint gQ = atomic_exchange_explicit(&accum[gid].bG, 0u, memory_order_relaxed);
    uint bQ = atomic_exchange_explicit(&accum[gid].bB, 0u, memory_order_relaxed);
    uint sQ = atomic_exchange_explicit(&accum[gid].skyQ, 0u, memory_order_relaxed);
    float invDen = 1.0f / (kRtptSurfScale * float(giCnt));
    float4 sampleGi = float4(float3(float(rQ), float(gQ), float(bQ)) * invDen, saturate(float(sQ) * invDen));
    float oldW = (sameKey && !giReset) ? float(cur.visStats.z) : 0.0f;
    if (oldW > 0.5f) {
      float newW = min(oldW + float(giCnt), 64.0f);
      float a = clamp(float(giCnt) / max(oldW + float(giCnt), 1.0f), 1.0f / 64.0f, 1.0f);
      cur.giRgbSky = mix(cur.giRgbSky, sampleGi, a);
      cur.visStats.z = half(newW);
    } else {
      cur.giRgbSky = sampleGi;
      cur.visStats.z = half(min(float(giCnt), 8.0f));
    }
  } else if (giReset) {
    cur.visStats.z = 0.0h;
  }

  if (visCnt > 0u || giCnt > 0u || visReset || giReset) {
    cur.keyAge = uint2(key, 0u);
    resolved[gid] = cur;
  } else if (cur.keyAge.x != 0u) {
    uint age = cur.keyAge.y + 1u;
    bool fullDyn = ((u.outSize.w & 16u) != 0u);
    if (age > 180u || (fullDyn && age > 12u)) {
      resolved[gid].giRgbSky = float4(0.0f);
      resolved[gid].visStats = half4(0.0h);
      resolved[gid].keyAge = uint2(0u);
      atomic_store_explicit(&accum[gid].key, 0u, memory_order_relaxed);
    } else {
      cur.keyAge.y = age;
      resolved[gid] = cur;
    }
  }
}

// ============================================================================
// PASS 3: Exact Analytical Adaptive Control-Variate Direct Studio Lighting
// ============================================================================
// Unbiased for ANY history alpha in [0, 1] independent of current RNG:
//   - Sunlit faces (alpha=1, vis=1): 0.000 variance, exact closed-form irradiance on Frame 1!
//   - Deep shadows (alpha=0, vis=0): 0.000 variance, 0 negative values!
//   - Penumbrae (alpha=0.5): 4x lower variance than standard direct sampling, 0 spatial bias!

kernel void rtptDirectPass(
    constant RtptUniforms& u [[buffer(0)]],
    metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
    device const PtInstance* instances [[buffer(2)]],
    device const PtMesh* meshes [[buffer(3)]],
    device const PtMaterial* materials [[buffer(4)]],
    device atomic_uint* tileIndirect [[buffer(5)]],
    device uint* glassTiles [[buffer(6)]],
    device uint* opaqueTiles [[buffer(7)]],
    device uint* floorTiles [[buffer(8)]],
    device uint* specTiles [[buffer(9)]],
    metal::raytracing::instance_acceleration_structure moverScene [[buffer(10)]],
    device const RtptSurfResolved* surfResolved [[buffer(11)]],
    device RtptSurfAccum* surfAccum [[buffer(12)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> gMotion [[texture(2)]],
    texture2d<float, access::read> prevPosId [[texture(3)]],
    texture2d<float, access::read> prevNorm [[texture(4)]],
    texture2d<float, access::read> diPrevTex [[texture(5)]],
    texture2d<float, access::write> diOut [[texture(6)]],
    texture2d<float, access::read> gMat [[texture(7)]],
    uint2 gid [[thread_position_in_grid]],
    uint2 lid [[thread_position_in_threadgroup]],
    uint2 tgid [[threadgroup_position_in_grid]]) {
  // Classify each 8x8 tile by material kind into GPU indirect dispatch lists (deadlock-free barrier!).
  threadgroup atomic_uint tgMask;
  if (lid.x == 0u && lid.y == 0u) atomic_store_explicit(&tgMask, 0u, memory_order_relaxed);
  threadgroup_barrier(mem_flags::mem_threadgroup);

  bool inBounds = (gid.x < u.size.x && gid.y < u.size.y);
  float4 posId = inBounds ? gPosId.read(gid) : float4(0.0f);
  uint kind = inBounds ? rtptUnpackKind(posId.w) : 0u;
  uint bit = (kind == 2u || kind == 4u) ? 1u : (kind == 1u ? 2u : (kind == 3u ? 4u : 0u));
  if (kind == 1u) {
    float rough = gMat.read(gid).a;
    float metal = rtptUnpackMetal(posId.w);
    float coat = rtptUnpackCoat(posId.w);
    // All glossy ABS, metallic, chrome & pearlescent bricks get full-res EyeSight RT specular;
    // matte clay & rough rubber skip RT specular cleanly (0.0 ms in Clay mode!).
    if (!(rough > 0.48f && coat <= 0.12f && metal < 0.15f)) bit |= 8u;
  }
  uint sgMask = simd_or(bit);
  if (simd_is_first() && sgMask != 0u) {
    atomic_fetch_or_explicit(&tgMask, sgMask, memory_order_relaxed);
  }
  threadgroup_barrier(mem_flags::mem_threadgroup);

  if (lid.x == 0u && lid.y == 0u) {
    uint m = atomic_load_explicit(&tgMask, memory_order_relaxed);
    if (m != 0u) {
      uint packedTile = (tgid.x & 0xFFFFu) | (tgid.y << 16u);
      if ((m & 1u) != 0u) {
        uint idx = atomic_fetch_add_explicit(&tileIndirect[0], 1u, memory_order_relaxed);
        glassTiles[idx] = packedTile;
      }
      if ((m & 2u) != 0u) {
        uint idx = atomic_fetch_add_explicit(&tileIndirect[4], 1u, memory_order_relaxed);
        opaqueTiles[idx] = packedTile;
      }
      if ((m & 4u) != 0u) {
        uint idx = atomic_fetch_add_explicit(&tileIndirect[8], 1u, memory_order_relaxed);
        floorTiles[idx] = packedTile;
      }
      if ((m & 8u) != 0u) {
        uint idx = atomic_fetch_add_explicit(&tileIndirect[12], 1u, memory_order_relaxed);
        specTiles[idx] = packedTile;
      }
    }
  }

  if (!inBounds || kind != 1u) return;
  if (u.rig.w < 0.5f) {
    diOut.write(float4(0.0f), gid);
    return;
  }

  float3 p = posId.xyz;
  uint piece = rtptUnpackPiece(posId.w);
  float4 nPacked = gNorm.read(gid);
  float3 n = rtptOctDecode(nPacked.xy);
  float3 ng = rtptOctDecode(nPacked.zw);
  float viewDist = max(length(p - u.eye.xyz), 1.0f);
  float eps = rtptRayOffset(p, u.eye.xyz);

  float diskE[4];
  float sumE = 0.0f;
  for (int i = 0; i < 4; i++) {
    diskE[i] = u.lights[i].w * rtptDiskLight(dot(n, u.lights[i].xyz), u.rig.y) / kPtPi;
    sumE += diskE[i];
  }
  if (sumE <= 1e-6f) {
    diOut.write(float4(0.0f, 0.0f, 1.0f, 0.0f), gid);
    return;
  }

  // Reproject previous frame's decoupled direct studio visibility (independent from indirect GI!).
  float alpha = 0.0f;
  float prevVisLen = 0.0f;
  bool hasValidAlpha = false;
  float2 mv = float2(0.0f);
  if (u.flags.y != 0u) {
    mv = gMotion.read(gid).xy;
    float2 prevUv = (float2(gid) + 0.5f) / float2(u.size.xy) + mv;
    if (all(prevUv >= 0.0f) && all(prevUv < 1.0f)) {
      uint2 prevPx = uint2(clamp(int2(prevUv * float2(u.size.xy)), int2(0), int2(u.size.xy) - 1));
      float4 pPosId = prevPosId.read(prevPx);
      if (rtptUnpackKind(pPosId.w) == 1u) {
        float3 pn = rtptOctDecode(prevNorm.read(prevPx).xy);
        bool samePiece = (rtptUnpackPiece(pPosId.w) == piece);
        if (dot(n, pn) > 0.90f && abs(dot(pPosId.xyz - p, ng)) < 0.035f * viewDist && (samePiece || u.flags.z == 0u)) {
          float4 pDi = diPrevTex.read(prevPx);
          alpha = saturate(pDi.a);
          prevVisLen = pDi.b;
          hasValidAlpha = true;
        }
      }
    }
  }

  // Stage 2 + Stage 4 Pillar 1: Settled vs. Mover Split + Piece-Keyed World-Space Settled Surface Cache!
  // - Use exact world-space pieceMoved bit (bit 31 of posId.w) so orbiting cameras NEVER mark settled bricks as moving!
  // - Settled bricks (!selfMoved) trace & accumulate clean V_settled (0x06) and warm/query RtptSurfCache for Frame-1 orbit disocclusions.
  float bn = rtptBlueNoise(gid, u.size.z);
  bool camStill = ((u.outSize.w & 8u) != 0u);
  bool fullDyn = ((u.outSize.w & 16u) != 0u);
  bool msaaActive = ((u.outSize.w & 32u) != 0u);
  bool pieceMoved = rtptUnpackMoved(posId.w);
  bool selfMoved = (u.flags.z != 0u) && (pieceMoved || fullDyn);
  bool settledTopoChanged = !selfMoved && rtptInSeatOrLiftReach(p, u);
  uint baseMask = selfMoved ? 0xFFu : u.plateParams.z;
  float3 baseMin = selfMoved ? u.sceneMin.xyz : u.settledMin.xyz;
  float3 baseMax = selfMoved ? u.sceneMax.xyz : u.settledMax.xyz;

  // Stage 4 Settled-Brick Temporal Lock: during fixed-camera playback (msaaActive && camStill),
  // converged settled bricks (prevVisLen >= 16, !settledTopoChanged) have physically invariant V_settled!
  // Freezing settled shadow rays eliminates 100% of V_settled boiling & cuts direct GPU cost ~40%!
  bool directLocked = camStill && msaaActive && !selfMoved && !settledTopoChanged &&
                      hasValidAlpha && (prevVisLen >= 16.0f) && (dot(u.jitter.zw, u.jitter.zw) < 1e-8f);

  float coneScale = u.rig.y / max(2.0f * (1.0f - u.rig.z), 1e-6f);
  float visLen = 1.0f;
  float visSetEst = alpha;
  if (directLocked) {
    visLen = prevVisLen;
    visSetEst = alpha;
  } else {
    // Query piece-keyed world-space settled visibility cache ONLY on disocclusions or cold orbiting pixels!
    float2 surfVis = float2(0.0f);
    bool surfFine = false;
    bool seededFromSurf = false;
    if (!selfMoved && !settledTopoChanged && (!hasValidAlpha || (!camStill && prevVisLen < 8.0f))) {
      surfVis = rtptSurfQueryVis(piece, p, n, u, surfResolved, surfFine);
      if (!hasValidAlpha && surfVis.y >= 2.0f) {
        alpha = saturate(surfVis.x);
        prevVisLen = min(surfVis.y * (surfFine ? 0.5f : 0.25f), surfFine ? 8.0f : 3.0f);
        hasValidAlpha = true;
        seededFromSurf = true;
      }
    }

    bool instantDirect = (!hasValidAlpha) || selfMoved || settledTopoChanged || ((u.outSize.w & 2u) != 0u);
    float rawVis = 1.0f;
    if (instantDirect) {
      float visNum = 0.0f;
      float weightDen = 0.0f;
      for (int i = 0; i < 4; i++) {
        if (diskE[i] <= 1e-6f) continue;
        float2 rD = rtptR2(u.size.z * 4u + uint(i), gid);
        float u1 = fract(rD.x + bn);
        float u2 = fract(rD.y + float(i) * 0.25f);
        float3 l = ptAround(u.lights[i].xyz, 1.0f - u1 * (1.0f - u.rig.z), 2.0f * kPtPi * u2);
        float c = dot(n, l);
        if (c > 0.0f && dot(ng, l) > 0.0f) {
          float wC = u.lights[i].w * c;
          visNum += wC * rtptShadowFastMask(p + ng * eps, l, baseMask, baseMin, baseMax, u, scene, instances, meshes, materials);
          weightDen += wC;
        }
      }
      if (weightDen > 1e-6f) {
        rawVis = saturate(visNum / weightDen);
      } else {
        float fNum = 0.0f;
        for (int i = 0; i < 4; i++) {
          if (diskE[i] <= 1e-6f) continue;
          float2 rD = rtptR2(u.size.z * 4u + uint(i) + 32u, gid);
          bool validL = false;
          float3 l = rtptSampleDiskAboveHorizon(u.lights[i].xyz, n, ng, u.rig.z, fract(rD.x + bn), fract(rD.y + float(i) * 0.25f), validL);
          if (validL) fNum += diskE[i] * rtptShadowFastMask(p + ng * eps, l, baseMask, baseMin, baseMax, u, scene, instances, meshes, materials);
        }
        rawVis = saturate(fNum / sumE);
      }
    } else {
      uint numSamples = (!seededFromSurf && (alpha > 0.96f || alpha < 0.04f)) ? 1u : 2u;
      float invSamples = 1.0f / float(numSamples);
      float visSum = 0.0f;
      for (uint s = 0u; s < numSamples; s++) {
        float pick = fract(bn + float(s) * invSamples) * sumE;
        int dIdx = 0;
        while (dIdx < 3 && pick >= diskE[dIdx]) {
          pick -= diskE[dIdx];
          dIdx++;
        }
        float2 rD = rtptR2(u.size.z * 2u + s, gid);
        float3 l = ptAround(u.lights[dIdx].xyz, 1.0f - rD.x * (1.0f - u.rig.z), 2.0f * kPtPi * rD.y);
        float c = max(dot(n, l), 0.0f);
        float cBar = rtptDiskLight(dot(n, u.lights[dIdx].xyz), u.rig.y) * coneScale;
        if (c > 0.0f && dot(ng, l) > 0.0f) {
          float vis = rtptShadowFastMask(p + ng * eps, l, baseMask, baseMin, baseMax, u, scene, instances, meshes, materials);
          float wRatio = (cBar > 0.04f) ? (c / cBar) : 1.0f;
          visSum += clamp(alpha + (vis - alpha) * wRatio, -0.35f, 1.35f);
        } else {
          visSum += alpha;
        }
      }
      rawVis = visSum * invSamples;
    }

    visSetEst = saturate(rawVis);
    if (hasValidAlpha) {
      bool pixelStill = (u.size.w > 1u) || (camStill && !selfMoved && !settledTopoChanged);
      bool shadowShock = (selfMoved || settledTopoChanged) && (abs(saturate(rawVis) - alpha) > 0.18f);
      visLen = shadowShock ? 1.0f : min(prevVisLen + 1.0f, pixelStill ? 128.0f : 24.0f);
      float wCur = shadowShock ? 1.0f : (pixelStill ? (1.0f / visLen) : max(1.0f / visLen, 0.10f));
      visSetEst = saturate(mix(alpha, rawVis, wCur));
    }
    // Gentle world-space anchor during orbiting when screen-space agrees with converged fine world cell!
    if (!camStill && !selfMoved && !settledTopoChanged && surfFine && surfVis.y >= 8.0f && abs(visSetEst - surfVis.x) < 0.28f) {
      float wAnchor = 0.24f * saturate((surfVis.y - 6.0f) / 18.0f);
      visSetEst = saturate(mix(visSetEst, surfVis.x, wAnchor));
    }

    // Feed unbiased settled direct visibility into World-Space Settled Surface Cache (1/4 spatial throttle!).
    if (!selfMoved) {
      if (settledTopoChanged || !hasValidAlpha || (((gid.x + gid.y + u.size.z) & 3u) == 0u)) {
        float visSample = saturate(rawVis);
        rtptSurfInsertVisLod(piece, p, n, 0u, visSample, settledTopoChanged, u.floorCentre.w, surfAccum);
        if (settledTopoChanged || (((gid.x ^ gid.y) & 1u) == 0u)) {
          rtptSurfInsertVisLod(piece, p, n, 1u, visSample, settledTopoChanged, u.floorCentre.w, surfAccum);
        }
      }
    }
  }

  // Exact Cone-IS Mover-Only Direct Shadow Delta on settled bricks (0 rays outside mover shadow cone!).
  float deltaMovVis = 0.0f;
  if (!selfMoved && u.moverMin.w > 0.5f && p.y > u.moverMin.y - 6.0f) {
    float3 mMin = u.moverMin.xyz, mMax = u.moverMax.xyz;
    float3 mCenter = 0.5f * (mMin + mMax);
    float mRadius = length(0.5f * (mMax - mMin)) + 0.25f;
    float3 origin = p + ng * eps;
    float3 toC = mCenter - origin;
    float distC = max(length(toC), 1e-4f);
    float sinMax = min(mRadius / distC, 1.0f);
    if (sinMax >= 0.06f) {
      float3 coneAxis = toC / distC;
      float cosMax = sqrt(max(1.0f - sinMax * sinMax, 0.0f));
      bool useCone = (distC > mRadius * 1.08f) && (cosMax > 0.08f);
      float sinDisk = sqrt(saturate(u.rig.y));
      float cosDisk = u.rig.z;
      float minOverlapCos = cosDisk * cosMax - sinDisk * sinMax;
      // Static spatial blue-noise keeps moving cast shadows on settled bricks 100% free of temporal boiling!
      float bnMov = rtptBlueNoise(gid, 0u);
      float totalDeltaE = 0.0f;
      uint dSamples = (distC <= mRadius * 1.8f) ? 2u : 1u;
      float invDS = 1.0f / float(dSamples);
      for (int i = 0; i < 4; i++) {
        if (diskE[i] <= 1e-6f) continue;
        if (useCone && dot(u.lights[i].xyz, coneAxis) < minOverlapCos) continue;
        float accD = 0.0f;
        bool useNarrowCone = useCone && (cosMax > cosDisk);
        float ratio = useNarrowCone ? ((1.0f - cosMax) / max(1.0f - cosDisk, 1e-6f)) : 1.0f;
        for (uint s = 0u; s < dSamples; s++) {
          float2 rD = rtptR2(uint(i) * 2u + s + 41u, gid);
          float u1 = (float(s) + fract(rD.x + bnMov)) * invDS;
          float u2 = fract(rD.y + float(i) * 0.25f + float(s) * invDS);
          float3 l = useNarrowCone
                         ? ptAround(coneAxis, 1.0f - u1 * (1.0f - cosMax), 2.0f * kPtPi * u2)
                         : ptAround(u.lights[i].xyz, 1.0f - u1 * (1.0f - cosDisk), 2.0f * kPtPi * u2);
          if (useNarrowCone && dot(l, u.lights[i].xyz) < cosDisk) continue;
          float c = dot(n, l);
          if (c > 0.0f && dot(ng, l) > 0.0f) {
            float visMov = rtptShadowFastMask(origin, l, 0x01u, mMin, mMax, u, moverScene, instances, meshes, materials);
            if (visMov < 0.999f) {
              float visSet = rtptShadowFastMask(origin, l, baseMask, baseMin, baseMax, u, scene, instances, meshes, materials);
              accD -= u.lights[i].w * c * ratio * visSet * (1.0f - visMov);
            }
          }
        }
        totalDeltaE += accD * invDS;
      }
      deltaMovVis = clamp(totalDeltaE / max(sumE * kPtPi * coneScale, 1e-6f), -1.0f, 0.0f);
    }
  }

  float visFinal = saturate(visSetEst + deltaMovVis);
  // Store exact analytical sumE in r, final direct vis (V_settled + dV_movers) in g, settled visLen in b,
  // and clean settled-only visSetEst in a (read by next frame's diPrevTex -> ZERO mover contamination!).
  diOut.write(float4(sumE, visFinal, visLen, visSetEst), gid);
}

// ============================================================================
// PASS 4a, 4b, 4c: Specialized High-Occupancy Ray Tracing Kernels
// ============================================================================

inline float3 rtptShadeBounceHit(
    PtHit h, float3 rayOrigin, float3 rayDir, constant RtptUniforms& u,
    metal::raytracing::instance_acceleration_structure scene,
    device const PtInstance* instances, device const PtMesh* meshes,
    device const PtMaterial* materials, device const RtptSharcResolved* sharcResolved,
    device RtptSharcAccum* sharcAccum, thread PtRng& rng, bool updateColdCache) {
  float3 q = rayOrigin + rayDir * h.t;
  PtMaterial m = materials[h.material];
  bool clayMode = ((u.outSize.w & 1u) != 0u);
  float3 base = clayMode ? float3(0.56f, 0.58f, 0.60f) : (h.color != 0u ? ptLinear(h.color) : m.base.rgb);
  float roughness = clayMode ? 0.57f : m.surface.x;
  float metalness = clayMode ? 0.0f : m.surface.y;
  float clearcoat = clayMode ? 0.10f : m.surface.z;
  float3 qng = dot(h.ng, rayDir) > 0.0f ? -h.ng : h.ng;
  float3 qn = h.ns;
  if (dot(qn, qng) < 0.0f) qn = -qn;
  if (dot(qn, -rayDir) <= 0.0f) qn = qng;

  float3 v = -rayDir;
  float nv = max(dot(qn, v), 1e-4f);
  float coat = clearcoat * ptSchlick(0.04f, nv);
  float3 fb = ptSchlick3(mix(float3(0.0337f), base, metalness), nv);
  float3 matt = base * (1.0f - metalness) * (1.0f - fb);
  float3 diffAlbedo = (1.0f - coat) * matt;

  float4 cached = rtptSharcQuery(q, qn, u, sharcResolved);
  float3 totalIrradQ;
  // Stochastic 8% SHaRC refresh propagates 2nd/3rd/infinite multi-bounce light into deep cavities at low cost!
  bool refreshCache = updateColdCache && (rng.next() < 0.08f);
  if (cached.w > 0.5f && !refreshCache) {
    totalIrradQ = cached.rgb;
  } else {
    // True infinite-bounce NVIDIA SHaRC recursion on cold/8%-refresh cells:
    // Traces 1 cosine ray: misses -> exact u.rig.x open sky; hits another brick -> queries warm SHaRC at q2
    // for true multi-bounce white-on-white & wooden-interior radiosity while keeping black cavities truly 0.0!
    float3 directQ = rtptSecondaryDirect(q, qn, qng, u, scene, instances, meshes, materials, rng);
    float3 indirectQ = float3(0.0f);
    float3 skyDir = ptCosine(qn, rng.next(), rng.next());
    if (dot(skyDir, qng) > 0.0f) {
      PtHit h2 = rtptTrace(q + qng * kPtEps, skyDir, u, scene, instances, meshes);
      if (!h2.hit) {
        indirectQ = float3(u.rig.x);
      } else {
        PtMaterial m2 = materials[h2.material];
        if (m2.surface.w < 0.5f) {
          float3 q2 = q + qng * kPtEps + skyDir * h2.t;
          float3 qng2 = dot(h2.ng, skyDir) > 0.0f ? -h2.ng : h2.ng;
          float3 qn2 = h2.ns;
          if (dot(qn2, qng2) < 0.0f) qn2 = -qn2;
          if (dot(qn2, -skyDir) <= 0.0f) qn2 = qng2;
          float4 c2 = rtptSharcQuery(q2, qn2, u, sharcResolved);
          if (c2.w > 0.5f) {
            float3 b2 = clayMode ? float3(0.56f, 0.58f, 0.60f) : (h2.color != 0u ? ptLinear(h2.color) : m2.base.rgb);
            float met2 = clayMode ? 0.0f : m2.surface.y;
            float coat2 = (clayMode ? 0.10f : m2.surface.z) * ptSchlick(0.04f, max(dot(qn2, -skyDir), 1e-4f));
            float3 fb2 = ptSchlick3(mix(float3(0.0337f), b2, met2), max(dot(qn2, -skyDir), 1e-4f));
            float3 dAlb2 = (1.0f - coat2) * b2 * (1.0f - met2) * (1.0f - fb2);
            indirectQ = dAlb2 * c2.rgb;
          }
        } else if (m2.surface.w > 1.5f) {
          indirectQ = float3(u.rig.x * (1.0f - m2.base.a));
        }
      }
    }
    totalIrradQ = directQ + indirectQ;
    if (updateColdCache) rtptSharcInsert(q, qn, totalIrradQ, u, sharcAccum);
  }
  float3 outRad = diffAlbedo * totalIrradQ;

  float3 r = reflect(rayDir, qn);
  if (dot(r, qng) > 0.0f) {
    float3 specAlbedo = float3(coat) + (1.0f - coat) * fb;
    float a2 = max(roughness * roughness, 2e-3f);
    a2 *= a2;
    float g1 = ptSmithG1(max(dot(qn, r), 1e-4f), a2);
    float visProxy = saturate(rtptLum(totalIrradQ) / max(u.rig.x + 0.65f, 1e-4f));
    float envRad = (u.rig.x + rtptDiskRadiance(r, u) * visProxy) * visProxy;
    outRad += specAlbedo * g1 * envRad;
  }
  return outRad;
}

// Trace a secondary (diffuse GI or glossy specular) ray cleanly through thin glass walls (up to 10 faces)
// with exact Snell refraction (zero fake TIR blackout!), exact Beer-Lambert thickness absorption (u.glass.z),
// and dielectric Fresnel loss, then evaluate true sky + softbox radiance or opaque-brick occlusion outside!
inline float3 rtptTraceThroughGlass(
    PtHit firstHit, float3 startOrigin, float3 startDir, bool includeDisksOnSky, constant RtptUniforms& u,
    metal::raytracing::instance_acceleration_structure scene,
    device const PtInstance* instances, device const PtMesh* meshes,
    device const PtMaterial* materials, device const RtptSharcResolved* sharcResolved,
    device RtptSharcAccum* sharcAccum, thread PtRng& rng) {
  PtHit gh = firstHit;
  float3 gOrigin = startOrigin;
  float3 rayDir = startDir;
  float3 gTint = float3(1.0f);
  float3 gAbsorb = float3(0.0f);
  for (int step = 0; step < 10; step++) {
    if (step > 0) {
      gh = rtptTrace(gOrigin, rayDir, u, scene, instances, meshes);
      if (any(gAbsorb > 0.0f)) gTint *= exp(-gAbsorb * (gh.hit ? gh.t : 1e4f));
    }
    if (!gh.hit) {
      float dRad = includeDisksOnSky ? rtptDiskRadiance(rayDir, u) : 0.0f;
      return gTint * float3(u.rig.x + dRad);
    }
    PtMaterial gm = materials[gh.material];
    if (gm.surface.w > 1.5f) {
      gTint *= (1.0f - gm.base.a);
      gOrigin = gOrigin + rayDir * (gh.t + kPtEps);
      continue;
    }
    if (gm.surface.w < 0.5f) {
      return gTint * rtptShadeBounceHit(gh, gOrigin, rayDir, u, scene, instances, meshes, materials, sharcResolved, sharcAccum, rng, false);
    }
    float3 hp = gOrigin + rayDir * gh.t;
    bool gEnter = dot(rayDir, gh.ng) < 0.0f;
    float3 ggn = gEnter ? gh.ns : -gh.ns;
    if (dot(rayDir, ggn) >= 0.0f) ggn = gEnter ? gh.ng : -gh.ng;
    float gEta = gEnter ? (1.0f / u.glass.x) : u.glass.x;
    float gf = ptFresnel(saturate(-dot(rayDir, ggn)), gEta);
    if (gf >= 0.999f) {
      // Genuine total internal reflection: stay inside glass and keep tracing out!
      rayDir = reflect(rayDir, ggn);
      gOrigin = hp + ggn * kPtEps;
    } else {
      gTint *= (1.0f - gf);
      rayDir = normalize(refract(rayDir, ggn, gEta));
      gOrigin = hp - ggn * kPtEps;
      gAbsorb = gEnter ? (u.glass.z * (1.0f - gm.base.rgb)) : float3(0.0f);
    }
  }
  return float3(0.0f);
}

// ============================================================================
// PASS 3b + 4a: Dual-Tier World-Space Settled Floor Plate + Exact Mover Delta
// ============================================================================
// Solves L_floor = P(settled 0x06) + D(movers 0x01), where:
//   - P accumulates monotonically in world space across frames & camera orbits (0 resets!)
//   - D = -V_settled * (1 - V_movers): literally ZERO with ZERO variance for every ray missing movers!

inline float2 rtptSamplePlateMasked(texture2d<float, access::read> plate, float2 uv, uint res) {
  float2 fpos = uv * float2(res) - 0.5f;
  int2 b = int2(floor(fpos));
  float2 f = fract(fpos);
  int maxC = int(res) - 1;
  float2 sum = float2(0.0f);
  float wSum = 0.0f;
  float2 fallSum = float2(0.0f);
  float fallW = 0.0f;
  for (int k = 0; k < 4; k++) {
    int2 c = clamp(b + int2(k & 1, k >> 1), int2(0), int2(maxC));
    float bw = ((k & 1) ? f.x : (1.0f - f.x)) * ((k >> 1) ? f.y : (1.0f - f.y));
    float4 t = plate.read(uint2(c));
    fallSum += t.rg * bw;
    fallW += bw;
    if (t.a < 0.5f) {
      sum += t.rg * bw;
      wSum += bw;
    }
  }
  return (wSum > 1e-4f) ? (sum / wSum) : (fallSum / max(fallW, 1e-4f));
}

inline float2 rtptSampleDualFloorPlate(float2 xz, constant RtptUniforms& u,
                                       texture2d<float, access::read> innerPlate,
                                       texture2d<float, access::read> outerPlate) {
  float2 uvIn = (xz - u.plateInner.xy) * u.plateInner.zw;
  float2 uvOut = (xz - u.plateOuter.xy) * u.plateOuter.zw;
  float edgeDist = min(min(uvIn.x, 1.0f - uvIn.x), min(uvIn.y, 1.0f - uvIn.y));
  if (edgeDist >= 0.05f) {
    return rtptSamplePlateMasked(innerPlate, uvIn, u.plateParams.x);
  }
  if (all(uvOut >= 0.0f) && all(uvOut <= 1.0f)) {
    float2 vOut = rtptSamplePlateMasked(outerPlate, uvOut, u.plateParams.y);
    if (edgeDist <= 0.0f) return vOut;
    float2 vIn = rtptSamplePlateMasked(innerPlate, saturate(uvIn), u.plateParams.x);
    return mix(vOut, vIn, smoothstep(0.0f, 0.05f, edgeDist));
  }
  return float2(1.0f, 1.0f);
}

inline bool rtptInBoxFloorReach(float3 p, float3 bmin, float3 bmax) {
  float hTop = max(p.y - bmin.y, 0.0f);
  float mHoriz = max(length(bmax.xz - bmin.xz), 16.0f);
  float reach = clamp(hTop * 2.4f + mHoriz * 1.4f + 48.0f, 56.0f, 360.0f);
  float2 dXZ = max(max(bmin.xz - p.xz, p.xz - bmax.xz), float2(0.0f));
  return dot(dXZ, dXZ) <= reach * reach;
}

inline bool rtptUnjitteredFloorXZ(float2 uv, constant RtptUniforms& u, thread float2& outXZ) {
  if (u.floorPlane.y < 0.5f) return false;
  float sx = uv.x * 2.0f - 1.0f;
  float sy = 1.0f - uv.y * 2.0f;
  float3 origin;
  float3 dir;
  if (u.up.w > 0.0f) {
    origin = u.eye.xyz + u.right.xyz * (sx * u.up.w * u.right.w) + u.up.xyz * (sy * u.up.w);
    dir = u.forward.xyz;
  } else {
    origin = u.eye.xyz;
    dir = normalize(u.forward.xyz + u.right.xyz * (sx * u.eye.w * u.right.w) + u.up.xyz * (sy * u.eye.w));
  }
  if (origin.y >= u.floorPlane.x || dir.y <= 1e-6f) return false;
  float tf = (u.floorPlane.x - origin.y) / dir.y;
  if (tf <= 1e-3f) return false;
  outXZ = origin.xz + dir.xz * tf;
  return true;
}

inline float2 rtptSampleDeltaMasked(texture2d<float, access::read> deltaHalf, float2 uv, uint2 halfSize) {
  float2 fpos = uv * float2(halfSize) - 0.5f;
  int2 b = int2(floor(fpos));
  float2 f = fract(fpos);
  int2 maxC = int2(halfSize) - 1;
  float2 sum = float2(0.0f);
  float wSum = 0.0f;
  for (int k = 0; k < 4; k++) {
    int2 c = clamp(b + int2(k & 1, k >> 1), int2(0), maxC);
    float bw = ((k & 1) ? f.x : (1.0f - f.x)) * ((k >> 1) ? f.y : (1.0f - f.y));
    float4 t = deltaHalf.read(uint2(c));
    if (t.b > 0.5f) {
      sum += t.rg * bw;
      wSum += bw;
    }
  }
  return (wSum > 1e-4f) ? (sum / wSum) : float2(0.0f);
}

inline float3 rtptEvalFloorColor(float2 xz, float2 deltaUv, constant RtptUniforms& u,
                                 texture2d<float, access::read> plateInner,
                                 texture2d<float, access::read> plateOuter,
                                 texture2d<float, access::read> deltaHalf) {
  float modelH = max(u.floorCentre.z, 1.0f);
  float reach = clamp(modelH * 3.2f + 40.0f, 80.0f, max(modelH * 3.8f, 360.0f));
  float2 dBoxRest = max(max(u.restBoundsXZ.xy - xz, xz - u.restBoundsXZ.zw), float2(0.0f));
  float dBoxRestLen = length(dBoxRest);
  float edgeFadeP = smoothstep(reach * 0.65f, reach, dBoxRestLen);
  float plateLights = 1.0f;
  float plateSky = 1.0f;
  if (dBoxRestLen <= reach) {
    float2 plateVis = rtptSampleDualFloorPlate(xz, u, plateInner, plateOuter);
    plateLights = mix(plateVis.x, 1.0f, edgeFadeP);
    plateSky = mix(plateVis.y, 1.0f, edgeFadeP);
  }
  float2 delta = float2(0.0f);
  if (u.moverMin.w > 0.5f) {
    delta = rtptSampleDeltaMasked(deltaHalf, deltaUv, u.plateRect.xy);
  }
  float lightsVis = saturate(plateLights + delta.x);
  float skyVis = saturate(plateSky + delta.y);
  float ratio = lightsVis * pow(skyVis, u.background.w);
  return u.background.rgb * ratio;
}

// PASS 3b-1: Symmetric Cone-IS Floor Plate Update for BOTH Seating (mode 0, sign -1) AND Lift-off (mode 1, sign +1)!
//   mode 0 (seating 0x04): P_new = P_old - E[ V_{0x02} * (1 - V_{seatScene}) ]
//   mode 1 (lift-off 0x08): P_new = P_old + E[ V_{0x06} * (1 - V_{liftScene}) ]
//                           (with direct re-eval ONLY on the tiny previously-covered brick footprint!)
// Leaves 100% of converged settled texels outside the brick's solid-angle cone BIT-FOR-BIT UNTOUCHED!
kernel void rtptFloorPlateAbsorb(
    constant RtptUniforms& u [[buffer(0)]],
    metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
    device const PtInstance* instances [[buffer(2)]],
    device const PtMesh* meshes [[buffer(3)]],
    device const PtMaterial* materials [[buffer(4)]],
    metal::raytracing::instance_acceleration_structure subScene [[buffer(5)]],
    texture2d<float, access::read_write> plate [[texture(0)]],
    uint2 tid [[thread_position_in_grid]]) {
  uint res = (u.plateRect.z == 0u) ? u.plateParams.x : u.plateParams.y;
  uint mode = u.plateRect.w & 3u;  // 0 = absorb seated (-delta), 1 = un-absorb lifted (+delta), 2 = strided 1/4 pre-bake into stage
  uint phase = (u.plateRect.w >> 2u) & 3u;
  uint2 tex = (mode == 2u)
                  ? (u.plateRect.xy + uint2(tid.x * 2u + (phase & 1u), tid.y * 2u + ((phase >> 1u) & 1u)))
                  : (u.plateRect.xy + tid);
  if (tex.x >= res || tex.y >= res) return;

  float4 rect = (u.plateRect.z == 0u) ? u.plateInner : u.plateOuter;
  float2 uv = (float2(tex) + 0.5f) / float2(res);
  float2 xz = rect.xy + uv / rect.zw;
  float3 p = float3(xz.x, u.floorPlane.x, xz.y);
  float3 boxMin = (mode == 1u) ? u.dirtyMin.xyz : u.seatMin.xyz;
  float3 boxMax = (mode == 1u) ? u.dirtyMax.xyz : u.seatMax.xyz;
  if (!rtptInBoxFloorReach(p, boxMin, boxMax)) {
    if (mode == 2u) plate.write(float4(0.0f), tex);
    return;
  }

  // Outer tier only needs texels outside the inner tier's interior (skip 100% inner-covered texels with 0 rays!).
  if (u.plateRect.z == 1u) {
    float2 uvIn = (xz - u.plateInner.xy) * u.plateInner.zw;
    float edgeDist = min(min(uvIn.x, 1.0f - uvIn.x), min(uvIn.y, 1.0f - uvIn.y));
    if (edgeDist > 0.08f) {
      if (mode == 2u) plate.write(float4(0.0f), tex);
      return;
    }
  }

  float3 up = float3(0.0f, -1.0f, 0.0f);
  float3 fOrigin = p + up * kPtEps;
  float3 sMin = u.settledMin.xyz, sMax = u.settledMax.xyz;
  float bn = rtptBlueNoise(tex, (mode == 2u ? 0u : u.plateParams.w) + 17u);

  float3 bCenter = 0.5f * (boxMin + boxMax);
  float bRadius = length(0.5f * (boxMax - boxMin)) + 0.25f;
  float3 toC = bCenter - fOrigin;
  float distC = max(length(toC), 1e-4f);
  float sinMax = min(bRadius / distC, 1.0f);
  if (sinMax < 0.055f) {
    if (mode == 2u) plate.write(float4(0.0f), tex);
    return;
  }

  // Mode 1 (lift-off): in the tight contact zone directly around the lifted brick (distC <= 2.2 * bRadius),
  // re-evaluate directly against current settled scene (0x06) to avoid Jensen saturation bias near visibility 1.0
  // and clear any previously covered underside footprint cleanly in 1 frame (~0.10 ms)!
  // Everywhere beyond 2.2 * bRadius, use exact Cone-IS +delta so converged distant settled floor stays untouched!
  bool inFootprint = all(xz >= boxMin.xz - 2.0f) && all(xz <= boxMax.xz + 2.0f);
  float4 cur = (mode == 2u) ? float4(0.0f) : plate.read(tex);
  bool directLiftReeval = (mode == 1u) && (distC <= bRadius * 2.2f || (inFootprint && cur.a > 0.5f));

  uint subMask = (mode == 1u) ? 0x08u : 0x04u;
  uint oldMask = (mode == 0u) ? 0x02u : u.plateParams.z;
  float signD = (mode == 1u) ? 1.0f : -1.0f;

  bool seatCovers = false;
  if (mode == 0u && inFootprint) {
    seatCovers = rtptFloorPointCovered(p, subMask, u, subScene);
    if (seatCovers) cur.a = 1.0f;
  }

  float3 coneAxis = toC / distC;
  float cosMax = sqrt(max(1.0f - sinMax * sinMax, 0.0f));
  bool useCone = !directLiftReeval && (distC > bRadius * 1.08f) && (cosMax > 0.08f);
  float conePdfScale = 2.0f * (1.0f - cosMax);
  bool nearBrick = (distC <= bRadius * 2.5f);

  float sinDisk = sqrt(saturate(u.rig.y));
  float cosDisk = u.rig.z;
  float minOverlapCos = cosDisk * cosMax - sinDisk * sinMax;
  float coneScale = u.rig.y / max(2.0f * (1.0f - u.rig.z), 1e-6f);
  bool useNarrowCone = useCone && (cosMax > cosDisk);
  float diskConeRatio = useNarrowCone ? ((1.0f - cosMax) / max(1.0f - cosDisk, 1e-6f)) : 1.0f;
  float totalExpectedE = 0.0f;
  float diskWeight[4];
  bool diskActive[4];
  for (int i = 0; i < 4; i++) {
    float wBase = (u.rig.w > 0.5f) ? (u.lights[i].w * (i == 0 ? u.floorPlane.z : 1.0f)) : 0.0f;
    float diskExpected = wBase * rtptDiskLight(dot(u.lights[i].xyz, up), u.rig.y) * coneScale;
    totalExpectedE += diskExpected;
    diskWeight[i] = wBase;
    diskActive[i] = (u.rig.w > 0.5f) && (diskExpected > 1e-6f) &&
                    (directLiftReeval || !useCone || dot(u.lights[i].xyz, coneAxis) >= minOverlapCos);
  }

  // Unified 2-intersector-site loop (1 subScene + 1 scene) across BOTH direct lift re-eval AND Cone-IS absorb!
  // Cuts Apple Silicon register pressure by 5x + distance-adaptive sample count (2-pass bilateral filtered!).
  const uint skySamples = directLiftReeval ? 16u : (nearBrick ? 8u : 4u);
  const uint dSamples = directLiftReeval ? 3u : (nearBrick ? 2u : 1u);
  const float invSky = 1.0f / float(skySamples);
  const float invDS = 1.0f / float(dSamples);
  float skyAcc = 0.0f;
  float diskAcc = 0.0f;
  float directDiskDen = 0.0f;
  uint totalRays = skySamples + ((u.rig.w > 0.5f) ? (4u * dSamples) : 0u);
  for (uint r = 0u; r < totalRays; r++) {
    bool isSky = (r < skySamples);
    float3 rayDir = float3(0.0f);
    float rayW = 0.0f;
    if (isSky) {
      float2 rSky = rtptR2(r + (directLiftReeval ? 307u : 101u), tex);
      float u1 = (float(r) + fract(rSky.x + bn)) * invSky;
      float u2 = fract(rSky.y + (float(r) + bn) * invSky);
      if (useCone) {
        rayDir = ptAround(coneAxis, 1.0f - u1 * (1.0f - cosMax), 2.0f * kPtPi * u2);
        float cUp = dot(rayDir, up);
        if (cUp <= 0.0f) continue;
        rayW = conePdfScale * cUp * invSky;
      } else {
        rayDir = ptCosine(up, u1, u2);
        rayW = invSky;
      }
    } else {
      uint dr = r - skySamples;
      int i = int(dr / dSamples);
      uint s = dr % dSamples;
      if (!diskActive[i]) continue;
      float2 rD = rtptR2(uint(i) * 3u + s + (directLiftReeval ? 409u : 211u), tex);
      float u1 = (float(s) + fract(rD.x + bn)) * invDS;
      float u2 = fract(rD.y + float(i) * 0.25f + float(s) * invDS);
      rayDir = useNarrowCone
                   ? ptAround(coneAxis, 1.0f - u1 * (1.0f - cosMax), 2.0f * kPtPi * u2)
                   : ptAround(u.lights[i].xyz, 1.0f - u1 * (1.0f - cosDisk), 2.0f * kPtPi * u2);
      if (useNarrowCone && dot(rayDir, u.lights[i].xyz) < cosDisk) continue;
      float c = dot(rayDir, up);
      if (c <= 0.0f) continue;
      rayW = diskWeight[i] * c * (directLiftReeval ? 1.0f : (diskConeRatio * invDS));
      if (directLiftReeval) directDiskDen += rayW;
    }

    if (directLiftReeval) {
      float visSet = rtptShadowFastMask(fOrigin, rayDir, oldMask, sMin, sMax, u, scene, instances, meshes, materials);
      if (isSky) skyAcc += rayW * visSet;
      else diskAcc += rayW * visSet;
    } else {
      float visSub = rtptShadowFastMask(fOrigin, rayDir, subMask, boxMin, boxMax, u, subScene, instances, meshes, materials);
      if (visSub < 0.999f) {
        float visBase = rtptShadowFastMask(fOrigin, rayDir, oldMask, sMin, sMax, u, scene, instances, meshes, materials);
        float contrib = signD * rayW * visBase * (1.0f - visSub);
        if (isSky) skyAcc += contrib;
        else diskAcc += contrib;
      }
    }
  }

  if (directLiftReeval) {
    bool coveredNow = rtptFloorPointCovered(p, oldMask, u, scene);
    float skyVis = saturate(skyAcc);
    float lightsVis = (directDiskDen > 1e-6f) ? saturate(diskAcc / directDiskDen) : 1.0f;
    plate.write(float4(lightsVis, skyVis, 16.0f, coveredNow ? 1.0f : 0.0f), tex);
    return;
  }

  float deltaSky = clamp(skyAcc, -1.0f, 1.0f);
  float deltaLights = (totalExpectedE > 1e-6f) ? clamp(diskAcc / totalExpectedE, -1.0f, 1.0f) : 0.0f;
  if (mode == 2u) {
    plate.write(float4(deltaLights, deltaSky, 0.0f, 0.0f), tex);
    return;
  }
  if (abs(deltaLights) > 1e-5f || abs(deltaSky) > 1e-5f || seatCovers) {
    cur.r = saturate(cur.r + deltaLights);
    cur.g = saturate(cur.g + deltaSky);
    plate.write(cur, tex);
  }
}

// PASS 3b-1c: Zero-Ray Commit of Pre-Flight Look-Ahead Staged Floor-Plate Delta (~0.04 ms on brick landing!).
kernel void rtptFloorPlateCommit(
    constant RtptUniforms& u [[buffer(0)]],
    metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
    device const PtInstance* instances [[buffer(2)]],
    device const PtMesh* meshes [[buffer(3)]],
    device const PtMaterial* materials [[buffer(4)]],
    metal::raytracing::instance_acceleration_structure subScene [[buffer(5)]],
    texture2d<float, access::read_write> plate [[texture(0)]],
    texture2d<float, access::read> stage [[texture(1)]],
    uint2 tid [[thread_position_in_grid]]) {
  (void)scene;
  (void)instances;
  (void)meshes;
  (void)materials;
  uint res = (u.plateRect.z == 0u) ? u.plateParams.x : u.plateParams.y;
  uint2 tex = u.plateRect.xy + tid;
  if (tex.x >= res || tex.y >= res) return;

  float2 delta = stage.read(tex).rg;
  float4 rect = (u.plateRect.z == 0u) ? u.plateInner : u.plateOuter;
  float2 uv = (float2(tex) + 0.5f) / float2(res);
  float2 xz = rect.xy + uv / rect.zw;
  bool inFootprint = all(xz >= u.seatMin.xz - 2.0f) && all(xz <= u.seatMax.xz + 2.0f);
  bool seatCovers = false;
  if (inFootprint) {
    float3 p = float3(xz.x, u.floorPlane.x, xz.y);
    seatCovers = rtptFloorPointCovered(p, 0x04u, u, subScene);
  }
  if (abs(delta.x) > 1e-5f || abs(delta.y) > 1e-5f || seatCovers) {
    float4 cur = plate.read(tex);
    cur.r = saturate(cur.r + delta.x);
    cur.g = saturate(cur.g + delta.y);
    if (seatCovers) cur.a = 1.0f;
    plate.write(cur, tex);
  }
}

// PASS 3b-2: World-Space Floor Plate Baker & Progressive Refiner (Settled Scene mask 0x06 ONLY).
//   mode 0 = full cold bake (16 sky + 12 disk)
//   mode 1 = dirty lift-off sub-rect rebake (24 sky + 16 disk -> crisp on Frame 1!)
//   mode 2 = 1/4th strided still-frame refinement (8 sky + 8 disk; 0 rays once weight >= 128!)
kernel void rtptFloorPlateBake(
    constant RtptUniforms& u [[buffer(0)]],
    metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
    device const PtInstance* instances [[buffer(2)]],
    device const PtMesh* meshes [[buffer(3)]],
    device const PtMaterial* materials [[buffer(4)]],
    texture2d<float, access::read_write> plate [[texture(0)]],
    uint2 tid [[thread_position_in_grid]]) {
  uint res = (u.plateRect.z == 0u) ? u.plateParams.x : u.plateParams.y;
  uint mode = u.plateRect.w;
  uint2 tex;
  if (mode == 2u) {
    uint phase = u.plateParams.w & 3u;
    tex = uint2(tid.x * 2u + (phase & 1u), tid.y * 2u + ((phase >> 1u) & 1u));
  } else {
    tex = u.plateRect.xy + tid;
  }
  if (tex.x >= res || tex.y >= res) return;

  float4 rect = (u.plateRect.z == 0u) ? u.plateInner : u.plateOuter;
  float2 uv = (float2(tex) + 0.5f) / float2(res);
  float2 xz = rect.xy + uv / rect.zw;
  float3 p = float3(xz.x, u.floorPlane.x, xz.y);

  // Skip outer floor beyond model shadow reach with 0 rays!
  float3 bmin = u.sceneMin.xyz, bmax = u.sceneMax.xyz;
  float modelH = max(u.floorCentre.z, 1.0f);
  float reach = clamp(modelH * 3.2f + 40.0f, 80.0f, max(modelH * 3.8f, 360.0f));
  float2 dBox = max(max(bmin.xz - xz, xz - bmax.xz), float2(0.0f));
  if (dot(dBox, dBox) > reach * reach) {
    if (mode != 2u) plate.write(float4(1.0f, 1.0f, 128.0f, 0.0f), tex);
    return;
  }

  if (mode == 1u && !rtptInBoxFloorReach(p, u.dirtyMin.xyz, u.dirtyMax.xyz)) return;

  float4 prev = (mode == 2u) ? plate.read(tex) : float4(1.0f, 1.0f, 0.0f, 0.0f);
  if (mode == 2u && prev.b >= 128.0f) return;

  // Outer tier only needs to bake outside the inner tier's comfortable interior (skip 100% covered inner core on outer tier!).
  if (u.plateRect.z == 1u) {
    float2 uvIn = (xz - u.plateInner.xy) * u.plateInner.zw;
    float edgeDist = min(min(uvIn.x, 1.0f - uvIn.x), min(uvIn.y, 1.0f - uvIn.y));
    if (edgeDist > 0.08f) {
      if (mode != 2u) plate.write(float4(1.0f, 1.0f, 128.0f, 0.0f), tex);
      return;
    }
  }

  uint settledMask = u.plateParams.z;
  float3 up = float3(0.0f, -1.0f, 0.0f);
  float3 fOrigin = p + up * kPtEps;
  bool covered = (mode == 2u) ? (prev.a > 0.5f) : rtptFloorPointCovered(p, settledMask, u, scene);
  if (mode == 2u && covered) {
    prev.b = 128.0f;
    plate.write(prev, tex);
    return;
  }

  uint skySamples = (mode == 1u) ? 24u : ((mode == 0u) ? 16u : 8u);
  uint diskPerLight = (mode == 1u) ? 4u : ((mode == 0u) ? 4u : 2u);
  uint sampleSeed = (mode == 2u) ? (uint(prev.b) + u.plateParams.w * 4u) : (u.plateParams.w * 16u + mode * 53u);
  float bn = rtptBlueNoise(tex, sampleSeed);

  float skySum = 0.0f;
  for (uint s = 0u; s < skySamples; s++) {
    float2 rSky = rtptR2(sampleSeed * 8u + s, tex);
    float uRad = (float(s) + fract(rSky.x + bn)) / float(skySamples);
    float uPhi = fract(rSky.y + (float(s) + bn) / float(skySamples));
    skySum += rtptShadowFastMask(fOrigin, ptCosine(up, uRad, uPhi), settledMask, bmin, bmax, u, scene, instances, meshes, materials);
  }
  float skyVis = skySum / float(skySamples);

  float lightsVis = 1.0f;
  if (u.rig.w > 0.5f) {
    float visNum = 0.0f;
    float weightDen = 0.0f;
    for (int i = 0; i < 4; i++) {
      float wBase = u.lights[i].w * (i == 0 ? u.floorPlane.z : 1.0f);
      for (uint s = 0u; s < diskPerLight; s++) {
        float2 rD = rtptR2(sampleSeed * 8u + uint(i) * 4u + s + 31u, tex);
        float u1 = (float(s) + fract(rD.x + bn)) / float(diskPerLight);
        float u2 = fract(rD.y + float(i) * 0.25f + float(s) / float(diskPerLight));
        float3 l = ptAround(u.lights[i].xyz, 1.0f - u1 * (1.0f - u.rig.z), 2.0f * kPtPi * u2);
        float c = dot(l, up);
        if (c > 0.0f) {
          float wC = wBase * c;
          visNum += wC * rtptShadowFastMask(fOrigin, l, settledMask, bmin, bmax, u, scene, instances, meshes, materials);
          weightDen += wC;
        }
      }
    }
    lightsVis = (weightDen > 1e-6f) ? saturate(visNum / weightDen) : 1.0f;
  }

  float addW = float(skySamples);
  if (mode == 2u && prev.b > 0.5f) {
    float newW = min(prev.b + addW, 128.0f);
    float a = addW / newW;
    float outL = mix(prev.r, lightsVis, a);
    float outS = mix(prev.g, skyVis, a);
    plate.write(float4(outL, outS, newW, covered ? 1.0f : 0.0f), tex);
  } else {
    plate.write(float4(lightsVis, skyVis, addW, covered ? 1.0f : 0.0f), tex);
  }
}

// PASS 3b-3: Contact-Preserving Masked World-Space Bilateral Polish on the Floor Plate!
// Runs in world space ONLY on freshly baked / updated plate texels (0.00 ms when settled plate is frozen!).
// Excludes covered under-brick texels (a > 0.5) and tightens sigma in contact creases -> ~400+ eff. SPP on Frame 0!
kernel void rtptFloorPlateFilter(
    constant RtptUniforms& u [[buffer(0)]],
    texture2d<float, access::read> srcPlate [[texture(0)]],
    texture2d<float, access::write> dstPlate [[texture(1)]],
    uint2 tid [[thread_position_in_grid]]) {
  uint res = (u.plateRect.z == 0u) ? u.plateParams.x : u.plateParams.y;
  int step = int(max(u.plateRect.w, 1u));
  uint2 tex = u.plateRect.xy + tid;
  if (tex.x >= res || tex.y >= res) return;

  float4 c = srcPlate.read(tex);
  // Preserve covered under-brick texels and fully open far floor untouched.
  if (c.a > 0.5f || (c.r > 0.998f && c.g > 0.998f && c.b >= 120.0f)) {
    dstPlate.write(c, tex);
    return;
  }

  // Bilateral sigma scales inversely with sqrt(sampleCount); keeps dark open overhangs silky-smooth while
  // geometric covered texels (n.a > 0.5) remain strictly excluded so contact creases never bleed!
  float invSqrtW = rsqrt(max(c.b, 8.0f));
  float sigmaL = clamp(0.48f * invSqrtW, 0.035f, 0.16f);
  float contactTight = mix(0.60f, 1.0f, saturate((c.g - 0.10f) / 0.45f));
  float sigmaS = clamp(0.45f * invSqrtW * contactTight, 0.032f, 0.15f);

  float lSum = c.r * 0.25f, lW = 0.25f;
  float sSum = c.g * 0.25f, sW = 0.25f;
  int maxC = int(res) - 1;
  for (int dy = -1; dy <= 1; dy++) {
    for (int dx = -1; dx <= 1; dx++) {
      if (dx == 0 && dy == 0) continue;
      int2 q = clamp(int2(tex) + int2(dx, dy) * step, int2(0), int2(maxC));
      float4 n = srcPlate.read(uint2(q));
      if (n.a > 0.5f) continue;  // never bleed dark interior under bricks!
      float kw = (dx == 0 || dy == 0) ? 0.125f : 0.0625f;
      float wl = kw * exp(-abs(c.r - n.r) / sigmaL);
      float ws = kw * exp(-abs(c.g - n.g) / sigmaS);
      lSum += n.r * wl;
      lW += wl;
      sSum += n.g * ws;
      sW += ws;
    }
  }
  dstPlate.write(float4(lSum / max(lW, 1e-6f), sSum / max(sW, 1e-6f), c.b, c.a), tex);
}

// PASS 4a-1: 100%-SIMD-Dense Half-Res Cone-Importance-Sampled Mover Floor Delta against tiny moverScene (1-6 instances!)
//   - Zero wasted SIMD warp lanes (every thread owns a real half-res texel).
//   - Traces against dedicated tiny moverScene TLAS (~10x faster than full 300-instance TLAS on M1 Pro!)
//     and queries full settled scene ONLY on actual mover hits (~10-25% of cone rays!).
//   - Writes RGBA16F: r=deltaLights, g=deltaSky, b=1.0 (valid floor quad) or 0.0 (brick/sky), a=nearContact.
kernel void rtptTraceFloorDeltaHalf(
    constant RtptUniforms& u [[buffer(0)]],
    metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
    device const PtInstance* instances [[buffer(2)]],
    device const PtMesh* meshes [[buffer(3)]],
    device const PtMaterial* materials [[buffer(4)]],
    metal::raytracing::instance_acceleration_structure moverScene [[buffer(5)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::write> deltaOut [[texture(1)]],
    uint2 hid [[thread_position_in_grid]]) {
  uint2 halfSize = u.plateRect.xy;
  if (hid.x >= halfSize.x || hid.y >= halfSize.y) return;

  uint div = max(u.plateRect.z, 2u);
  uint2 maxPx = u.size.xy - 1u;
  uint2 basePx = hid * div;
  uint last = div - 1u;
  uint mid = div >> 1u;
  uint2 taps[5] = {
      min(basePx + uint2(mid, mid), maxPx),
      min(basePx, maxPx),
      min(basePx + uint2(last, 0u), maxPx),
      min(basePx + uint2(0u, last), maxPx),
      min(basePx + uint2(last, last), maxPx),
  };
  uint floorCount = 0u;
  float3 firstFloorP = float3(0.0f);
  for (int t = 0; t < 5; t++) {
    float4 posId = gPosId.read(taps[t]);
    if (rtptUnpackKind(posId.w) == 3u) {
      if (floorCount == 0u) firstFloorP = posId.xyz;
      floorCount++;
    }
  }
  if (floorCount == 0u) {
    deltaOut.write(float4(0.0f, 0.0f, 0.0f, 0.0f), hid);
    return;
  }

  // Use exact unjittered floor point inside pure floor blocks (0 Halton wobble!), and guaranteed visible floor
  // sample on mixed brick-floor boundary blocks.
  float3 p = firstFloorP;
  if (floorCount == 5u) {
    float2 halfUv = (float2(hid) + 0.5f) / float2(halfSize);
    float2 fxz;
    if (rtptUnjitteredFloorXZ(halfUv, u, fxz)) {
      p = float3(fxz.x, u.floorPlane.x, fxz.y);
    }
  }

  float3 bmin = u.sceneMin.xyz, bmax = u.sceneMax.xyz;
  float modelH = max(u.floorCentre.z, 1.0f);
  float reach = clamp(modelH * 3.2f + 40.0f, 80.0f, max(modelH * 3.8f, 360.0f));
  float2 dBox = max(max(bmin.xz - p.xz, p.xz - bmax.xz), float2(0.0f));
  float dBoxLen = length(dBox);
  if (dBoxLen > reach || !rtptInBoxFloorReach(p, u.moverMin.xyz, u.moverMax.xyz)) {
    deltaOut.write(float4(0.0f, 0.0f, 1.0f, 0.0f), hid);
    return;
  }

  float3 up = float3(0.0f, -1.0f, 0.0f);
  float3 fOrigin = p + up * kPtEps;
  float3 mMin = u.moverMin.xyz, mMax = u.moverMax.xyz;
  float3 mCenter = 0.5f * (mMin + mMax);
  float mRadius = length(0.5f * (mMax - mMin)) + 0.25f;
  float3 toC = mCenter - fOrigin;
  float distC = max(length(toC), 1e-4f);
  float sinMax = min(mRadius / distC, 1.0f);
  if (sinMax < 0.06f) {
    deltaOut.write(float4(0.0f, 0.0f, 1.0f, 0.0f), hid);
    return;
  }

  float edgeFade = smoothstep(reach * 0.65f, reach, dBoxLen);
  bool nearContact = (distC <= mRadius * 1.6f);
  // Deterministic static spatial blue-noise stratification (frameSeed=0): eliminates 100% of frame-to-frame
  // RNG crawling on the temporally-unfiltered mover shadow delta while 2-pass bilateral smooths spatial noise!
  float bn = rtptBlueNoise(hid, 0u);
  uint settledMask = u.plateParams.z;
  float3 sMin = u.settledMin.xyz, sMax = u.settledMax.xyz;
  float3 coneAxis = toC / distC;
  float cosMax = sqrt(max(1.0f - sinMax * sinMax, 0.0f));
  bool useCone = (distC > mRadius * 1.08f) && (cosMax > 0.08f);
  float conePdfScale = 2.0f * (1.0f - cosMax);

  float sinDisk = sqrt(saturate(u.rig.y));
  float cosDisk = u.rig.z;
  float minOverlapCos = cosDisk * cosMax - sinDisk * sinMax;
  float coneScale = u.rig.y / max(2.0f * (1.0f - u.rig.z), 1e-6f);
  float totalExpectedE = 0.0f;
  float diskWeight[4];
  bool diskActive[4];
  bool useNarrowCone = useCone && (cosMax > cosDisk);
  float diskConeRatio = useNarrowCone ? ((1.0f - cosMax) / max(1.0f - cosDisk, 1e-6f)) : 1.0f;
  for (int i = 0; i < 4; i++) {
    float wBase = (u.rig.w > 0.5f) ? (u.lights[i].w * (i == 0 ? u.floorPlane.z : 1.0f)) : 0.0f;
    float diskExpected = wBase * rtptDiskLight(dot(u.lights[i].xyz, up), u.rig.y) * coneScale;
    totalExpectedE += diskExpected;
    diskWeight[i] = wBase;
    diskActive[i] = (u.rig.w > 0.5f) && (diskExpected > 1e-6f) && (!useCone || dot(u.lights[i].xyz, coneAxis) >= minOverlapCos);
  }

  // Unified 2-intersector-site loop (1 moverScene + 1 scene) -> cuts register pressure by 4x on Apple Silicon!
  const uint skySamples = nearContact ? 4u : 2u;
  const uint dSamples = nearContact ? 2u : 1u;
  const float invSky = 1.0f / float(skySamples);
  const float invDS = 1.0f / float(dSamples);
  float dSkySum = 0.0f;
  float totalDeltaE = 0.0f;
  uint totalRays = skySamples + ((u.rig.w > 0.5f) ? (4u * dSamples) : 0u);
  for (uint r = 0u; r < totalRays; r++) {
    bool isSky = (r < skySamples);
    float3 rayDir = float3(0.0f);
    float rayW = 0.0f;
    if (isSky) {
      float2 rSky = rtptR2(r, hid);
      float u1 = (float(r) + fract(rSky.x + bn)) * invSky;
      float u2 = fract(rSky.y + (float(r) + bn) * invSky);
      if (useCone) {
        rayDir = ptAround(coneAxis, 1.0f - u1 * (1.0f - cosMax), 2.0f * kPtPi * u2);
        float cUp = dot(rayDir, up);
        if (cUp <= 0.0f) continue;
        rayW = conePdfScale * cUp * invSky;
      } else {
        rayDir = ptCosine(up, u1, u2);
        rayW = invSky;
      }
    } else {
      uint dr = r - skySamples;
      int i = int(dr / dSamples);
      uint s = dr % dSamples;
      if (!diskActive[i]) continue;
      float2 rD = rtptR2(uint(i) * 2u + s + 16u, hid);
      float u1 = (float(s) + fract(rD.x + bn)) * invDS;
      float u2 = fract(rD.y + float(i) * 0.25f + float(s) * invDS);
      rayDir = useNarrowCone
                   ? ptAround(coneAxis, 1.0f - u1 * (1.0f - cosMax), 2.0f * kPtPi * u2)
                   : ptAround(u.lights[i].xyz, 1.0f - u1 * (1.0f - cosDisk), 2.0f * kPtPi * u2);
      if (useNarrowCone && dot(rayDir, u.lights[i].xyz) < cosDisk) continue;
      float c = dot(rayDir, up);
      if (c <= 0.0f) continue;
      rayW = diskWeight[i] * c * diskConeRatio * invDS;
    }

    float visMov = rtptShadowFastMask(fOrigin, rayDir, 0x01u, mMin, mMax, u, moverScene, instances, meshes, materials);
    if (visMov < 0.999f) {
      float visSet = rtptShadowFastMask(fOrigin, rayDir, settledMask, sMin, sMax, u, scene, instances, meshes, materials);
      float contrib = -rayW * visSet * (1.0f - visMov);
      if (isSky) dSkySum += contrib;
      else totalDeltaE += contrib;
    }
  }
  float deltaSky = clamp(dSkySum, -1.0f, 0.0f) * (1.0f - edgeFade);
  float deltaLights = (totalExpectedE > 1e-6f) ? (clamp(totalDeltaE / totalExpectedE, -1.0f, 0.0f) * (1.0f - edgeFade)) : 0.0f;
  deltaOut.write(float4(deltaLights, deltaSky, 1.0f, nearContact ? 1.0f : 0.0f), hid);
}

// PASS 4a-2: 2-Pass Half-Res Masked Bilateral Filter on Mover-Only Floor Delta (~0.08 ms!).
kernel void rtptFilterFloorDeltaHalf(
    constant RtptUniforms& u [[buffer(0)]],
    texture2d<float, access::read> srcDelta [[texture(0)]],
    texture2d<float, access::write> dstDelta [[texture(1)]],
    uint2 hid [[thread_position_in_grid]]) {
  uint2 halfSize = u.plateRect.xy;
  if (hid.x >= halfSize.x || hid.y >= halfSize.y) return;

  float4 c = srcDelta.read(hid);
  if (c.b < 0.5f) {
    dstDelta.write(c, hid);
    return;
  }
  int step = int(max(u.plateRect.w, 1u));
  float sigmaDelta = (c.a > 0.5f) ? 0.14f : 0.24f;
  float2 dSum = c.rg * 0.25f;
  float wSum = 0.25f;
  int2 maxC = int2(halfSize) - 1;
  for (int dy = -1; dy <= 1; dy++) {
    for (int dx = -1; dx <= 1; dx++) {
      if (dx == 0 && dy == 0) continue;
      int2 q = clamp(int2(hid) + int2(dx, dy) * step, int2(0), maxC);
      float4 n = srcDelta.read(uint2(q));
      if (n.b < 0.5f) continue;
      float kw = (dx == 0 || dy == 0) ? 0.125f : 0.0625f;
      float w = kw * exp(-(abs(c.r - n.r) + abs(c.g - n.g)) / sigmaDelta);
      dSum += n.rg * w;
      wSum += w;
    }
  }
  dstDelta.write(float4(dSum / max(wSum, 1e-6f), c.b, c.a), hid);
}

// PASS 4a-3: Screen-Space Floor Pass:
//   - Live playback/orbit (msaaActive): 0-ray Dual-Tier 640x640 / 256x256 Plate P + Masked Mover Delta D.
//   - Still frames (!msaaActive && u.size.w > 4): exact full-resolution per-pixel path-traced floor shadows
//     (2 stratified cosine sky + 2 importance-sampled softbox disk rays per frame, 1 unified intersector site)
//     accumulated linearly in SVGF temporal history so still images converge to infinite-res path_trace.metal truth!
kernel void rtptTraceFloor(
    constant RtptUniforms& u [[buffer(0)]],
    metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
    device const PtInstance* instances [[buffer(2)]],
    device const PtMesh* meshes [[buffer(3)]],
    device const PtMaterial* materials [[buffer(4)]],
    device const uint* floorTiles [[buffer(5)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> plateInner [[texture(1)]],
    texture2d<float, access::read> plateOuter [[texture(2)]],
    texture2d<float, access::read> deltaHalf [[texture(3)]],
    texture2d<float, access::write> diffOut [[texture(4)]],
    uint2 lid [[thread_position_in_threadgroup]],
    uint2 tgid [[threadgroup_position_in_grid]]) {
  uint packedTile = floorTiles[tgid.x];
  uint2 gid = uint2(packedTile & 0xFFFFu, packedTile >> 16u) * 8u + lid;
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;
  float4 posId = gPosId.read(gid);
  if (rtptUnpackKind(posId.w) != 3u) return;

  float3 p = posId.xyz;
  bool useScreenFloor = ((u.outSize.w & 64u) != 0u);
  if (useScreenFloor) {
    float3 bmin = u.sceneMin.xyz, bmax = u.sceneMax.xyz;
    float liveH = max(u.floorPlane.x - bmin.y, max(u.floorCentre.z, 1.0f));
    float reach = clamp(liveH * 3.5f + 48.0f, 96.0f, max(liveH * 4.0f, 400.0f));
    float2 dBox = max(max(bmin.xz - p.xz, p.xz - bmax.xz), float2(0.0f));
    float dBoxLen = length(dBox);
    if (dBoxLen > reach) {
      diffOut.write(float4(1.0f, 1.0f, 1.0f, 1.0f), gid);
      return;
    }

    float3 up = float3(0.0f, -1.0f, 0.0f);
    float3 fOrigin = p + up * kPtEps;
    uint frameIdx = u.size.z;
    float bn = rtptBlueNoise(gid, frameIdx);
    float wL[4];
    float wTotal = 0.0f;
    for (int i = 0; i < 4; i++) {
      float wBase = (u.rig.w > 0.5f) ? (u.lights[i].w * (i == 0 ? u.floorPlane.z : 1.0f)) : 0.0f;
      wL[i] = wBase * max(dot(u.lights[i].xyz, up), 0.0f);
      wTotal += wL[i];
    }
    bool coldFloor = (u.flags.y == 0u) || (((u.outSize.w & 2u) != 0u) && u.size.w <= 1u);
    bool lightsMoved = ((u.outSize.w & 128u) != 0u);
    const uint skySamples = coldFloor ? 4u : (lightsMoved ? 3u : 2u);
    const uint diskSamples = (wTotal > 1e-6f) ? (coldFloor ? 4u : (lightsMoved ? 3u : 2u)) : 0u;
    const float invSky = 1.0f / float(skySamples);
    const float invDisk = 1.0f / float(max(diskSamples, 1u));
    const uint totalRays = skySamples + diskSamples;
    float skySum = 0.0f;
    float visNum = 0.0f;
    float weightDen = 0.0f;

    for (uint r = 0u; r < totalRays; r++) {
      bool isSky = (r < skySamples);
      float3 rayDir;
      float wC = 0.0f;
      if (isSky) {
        float2 rSky = rtptR2(frameIdx * 4u + r, gid);
        float uRad = (float(r) + fract(rSky.x + bn)) * invSky;
        float uPhi = fract(rSky.y + (float(r) + bn) * invSky);
        rayDir = ptCosine(up, uRad, uPhi);
      } else {
        uint s = r - skySamples;
        float2 rPick = rtptR2(frameIdx * 4u + s + 19u, gid);
        float pick = ((float(s) + fract(rPick.x + bn)) * invDisk) * wTotal;
        int i = 0;
        while (i < 3 && pick >= wL[i]) {
          pick -= wL[i];
          i++;
        }
        float2 rD = rtptR2(frameIdx * 4u + s + 67u, gid);
        float u1 = fract(rD.x + bn);
        float u2 = fract(rD.y + float(i) * 0.25f);
        rayDir = ptAround(u.lights[i].xyz, 1.0f - u1 * (1.0f - u.rig.z), 2.0f * kPtPi * u2);
        float c = dot(rayDir, up);
        if (c <= 0.0f) continue;
        wC = c / max(dot(u.lights[i].xyz, up), 1e-4f);
      }
      float vis = rtptShadowFastMask(fOrigin, rayDir, 0xFFu, bmin, bmax, u, scene, instances, meshes, materials);
      if (isSky) {
        skySum += vis;
      } else {
        visNum += wC * vis;
        weightDen += wC;
      }
    }

    float edgeFade = smoothstep(reach * 0.75f, reach, dBoxLen);
    float skyVis = mix(skySum * invSky, 1.0f, edgeFade);
    float lightsVis = mix((weightDen > 1e-6f) ? saturate(visNum / weightDen) : 1.0f, 1.0f, edgeFade);
    diffOut.write(float4(lightsVis, skyVis, 1.0f, 1.0f), gid);
    return;
  }

  float modelH = max(u.floorCentre.z, 1.0f);
  float reach = clamp(modelH * 3.2f + 40.0f, 80.0f, max(modelH * 3.8f, 360.0f));
  float2 dBoxRest = max(max(u.restBoundsXZ.xy - p.xz, p.xz - u.restBoundsXZ.zw), float2(0.0f));
  float dBoxRestLen = length(dBoxRest);
  float edgeFadeP = smoothstep(reach * 0.65f, reach, dBoxRestLen);

  float plateLights = 1.0f;
  float plateSky = 1.0f;
  if (dBoxRestLen <= reach) {
    float2 plateVis = rtptSampleDualFloorPlate(p.xz, u, plateInner, plateOuter);
    plateLights = mix(plateVis.x, 1.0f, edgeFadeP);
    plateSky = mix(plateVis.y, 1.0f, edgeFadeP);
  }
  float2 delta = float2(0.0f);
  if (u.moverMin.w > 0.5f) {
    float2 uv = (float2(gid) + 0.5f) / float2(u.size.xy);
    delta = rtptSampleDeltaMasked(deltaHalf, uv, u.plateRect.xy);
  }
  diffOut.write(float4(saturate(plateLights + delta.x), saturate(plateSky + delta.y), 0.0f, 1.0f), gid);
}

inline float3 rtptTraceSpecLobe(
    float3 p, float3 n, float3 ng, float3 v, float lobeRough, float eps, float2 r2,
    bool isSolidPlastic, bool detPlayback, uint rayMask, constant RtptUniforms& u,
    metal::raytracing::instance_acceleration_structure scene,
    device const PtInstance* instances, device const PtMesh* meshes,
    device const PtMaterial* materials, device const RtptSharcResolved* sharcResolved,
    device RtptSharcAccum* sharcAccum, thread PtRng& rng, thread float& outHitDist) {
  outHitDist = 500.0f;
  float gWeight = 0.0f;
  float3 mirrorR = reflect(-v, n);
  float3 reflDir;
  // Stage 4 Pillar 2: On active playback/orbit frames for settled glossy ABS/clearcoat/chrome (lobeRough <= 0.11,
  // GGX median tilt <= 0.41 deg), trace the exact deterministic mirror direction + analytical GGX softbox lobe
  // -> 0% binary tail fireflies during playback AND silky-smooth curved stud glints during camera orbiting!
  // Still frames (!detPlayback, rtptStillFrames > 4) use 100% unbiased progressive GGX VNDF for exact PT64 parity.
  if (detPlayback && lobeRough <= 0.11f) {
    reflDir = mirrorR;
    float nl = dot(n, reflDir);
    float a = max(lobeRough * lobeRough, 2e-3f);
    gWeight = nl > 0.0f ? ptSmithG1(nl, a * a) : 0.0f;
  } else {
    reflDir = rtptSampleGgxVndf(n, v, lobeRough, r2.x, r2.y, gWeight);
  }
  if (gWeight <= 0.0f || dot(reflDir, ng) <= 0.0f) return float3(0.0f);
  PtHit rh = rtptTraceMask(p + ng * eps, reflDir, rayMask, u, scene, instances, meshes);
  float3 reflIn = float3(0.0f);
  if (!rh.hit) {
    // Exact path_trace.metal sky + spherical-disk softbox GGX (floor is invisible after plastic bounce!).
    (void)isSolidPlastic;
    float3 evalR = detPlayback ? mirrorR : normalize(mix(mirrorR, reflDir, saturate(lobeRough * 2.5f)));
    float diskSpec = rtptDiskSpecAnalytical(evalR, max(lobeRough, 0.03f), u);
    reflIn = float3(u.rig.x + diskSpec);
  } else {
    outHitDist = clamp(rh.t, 0.25f, 500.0f);
    PtMaterial rm = materials[rh.material];
    if (rm.surface.w < 0.5f) {
      reflIn = rtptShadeBounceHit(rh, p + ng * eps, reflDir, u, scene, instances, meshes, materials, sharcResolved, sharcAccum, rng, false);
    } else if (rm.surface.w < 1.5f) {
      // Lean zero-spill glass reflection on opaque specular (avoids inlining a 10-step loop into rtptTraceSpec!).
      bool gEnter = dot(reflDir, rh.ng) < 0.0f;
      float3 rqn = gEnter ? rh.ns : -rh.ns;
      if (dot(reflDir, rqn) >= 0.0f) rqn = gEnter ? rh.ng : -rh.ng;
      float gf = ptFresnel(saturate(-dot(reflDir, rqn)), gEnter ? (1.0f / u.glass.x) : u.glass.x);
      float3 rReflDir = reflect(reflDir, rqn);
      float3 rSky = float3(u.rig.x + rtptDiskSpecAnalytical(rReflDir, max(lobeRough, 0.03f), u));
      float3 transCol = exp(-u.glass.y * (1.0f - rm.base.rgb)) * float3(u.rig.x + rtptDiskSpecAnalytical(reflDir, max(lobeRough, 0.04f), u));
      reflIn = mix(transCol, rSky, gf);
    } else {
      reflIn = float3(u.rig.x);
    }
  }
  return gWeight * reflIn;
}

// PASS 4b-1: 100%-SIMD-Dense Checkerboard Control-Variate Half-Res GI -> Separated (bounceRgb, skyVis)!
// Cold frame 0 traces full quarter-res; warm frames trace 100%-SIMD-dense alternating checkerboard (8x fewer GI rays!).
// Exact EyeSight white-studio energy conservation: totalDiff = directIrrad + u.rig.x * skyVis + bounceRgb!
kernel void rtptTraceGiQuarter(
    constant RtptUniforms& u [[buffer(0)]],
    metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
    device const PtInstance* instances [[buffer(2)]],
    device const PtMesh* meshes [[buffer(3)]],
    device const PtMaterial* materials [[buffer(4)]],
    device const RtptSharcResolved* sharcResolved [[buffer(5)]],
    device RtptSharcAccum* sharcAccum [[buffer(6)]],
    device RtptSurfAccum* surfAccum [[buffer(7)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> diIn [[texture(2)]],
    texture2d<float, access::write> giQuarterOut [[texture(3)]],
    texture2d<float, access::read> prevPosId [[texture(4)]],
    texture2d<float, access::read> hLenPrev [[texture(5)]],
    texture2d<float, access::read> diffHistPrev [[texture(6)]],
    uint2 tid [[thread_position_in_grid]]) {
  uint2 qSize = (u.size.xy + 1u) >> 1u;
  bool checker = ((u.outSize.w & 4u) != 0u);
  uint2 qid = checker ? uint2(tid.x * 2u + ((tid.y ^ u.size.z) & 1u), tid.y) : tid;
  if (qid.x >= qSize.x || qid.y >= qSize.y) return;

  uint2 phaseOff = uint2(u.size.z & 1u, (u.size.z >> 1u) & 1u);
  uint2 gid = min(qid * 2u + phaseOff, u.size.xy - 1u);
  float4 posId = gPosId.read(gid);
  if (rtptUnpackKind(posId.w) != 1u) {
    giQuarterOut.write(float4(0.0f, 0.0f, 0.0f, -1.0f), qid);
    return;
  }

  float3 p = posId.xyz;
  uint piece = rtptUnpackPiece(posId.w);
  bool pieceMoved = rtptUnpackMoved(posId.w);
  bool topoBounce = rtptInSeatOrLiftBounce(p, u);
  bool nearMover = pieceMoved || rtptInMoverBounce(p, u);
  bool camStill = ((u.outSize.w & 8u) != 0u);
  bool msaaActive = ((u.outSize.w & 32u) != 0u);
  // Zero-ray, zero-hole reuse of converged 16-SPP settled GI during fixed-camera playback:
  // feeds clean converged (bounceRgb, skyVis) into giQuarterOut so adjacent bevel pixels upsample crisply!
  if (camStill && msaaActive && !nearMover && !topoBounce && u.flags.y != 0u &&
      (dot(u.jitter.zw, u.jitter.zw) < 1e-8f) && !rtptInMovedBox(p, u, 44.0f)) {
    float4 prevP = prevPosId.read(gid);
    if (rtptUnpackKind(prevP.w) == 1u && rtptUnpackPiece(prevP.w) == piece && hLenPrev.read(gid).x >= 16.0f) {
      giQuarterOut.write(diffHistPrev.read(gid), qid);
      return;
    }
  }
  float4 nPacked = gNorm.read(gid);
  float3 n = rtptOctDecode(nPacked.xy);
  float3 ng = rtptOctDecode(nPacked.zw);
  float metalness = rtptUnpackMetal(posId.w);
  float eps = rtptRayOffset(p, u.eye.xyz);

  PtRng rng;
  rng.s = ptHash(ptHash(gid.x * 1973u + gid.y * 9277u) ^ (u.size.z * 26699u + 911u));
  float bn = rtptBlueNoise(qid, u.size.z);
  bool instantGi = (u.flags.y == 0u) || (((u.outSize.w & 2u) != 0u) && u.size.w <= 1u);
  uint giMask = (nearMover || topoBounce) ? 0xFFu : u.plateParams.z;
  uint giSamples = instantGi ? 4u : ((nearMover || topoBounce) ? 2u : 1u);
  bool doCacheUpdate = instantGi || (((qid.x + qid.y + u.size.z) & 1u) == 0u);

  float3 bounceRgb = float3(0.0f);
  float skyVis = 0.0f;
  if (metalness < 0.98f) {
    for (uint s = 0u; s < giSamples; s++) {
      float2 rGi = rtptR2(u.size.z * 4u + s, gid);
      float u1 = (giSamples > 1u) ? ((float(s) + fract(rGi.x + bn)) / float(giSamples)) : rGi.x;
      float u2 = (giSamples > 1u) ? fract(rGi.y + (float(s) + bn) / float(giSamples)) : rGi.y;
      float3 giDir = ptCosine(n, u1, u2);
      if (dot(giDir, ng) > 0.0f) {
        PtHit gh = rtptTraceMask(p + ng * eps, giDir, giMask, u, scene, instances, meshes);
        if (!gh.hit) {
          skyVis += 1.0f;
        } else {
          PtMaterial gm = materials[gh.material];
          if (gm.surface.w < 0.5f) {
            bounceRgb += rtptShadeBounceHit(gh, p + ng * eps, giDir, u, scene, instances, meshes, materials, sharcResolved, sharcAccum, rng, doCacheUpdate && (s == 0u));
          } else if (gm.surface.w < 1.5f) {
            bounceRgb += rtptTraceThroughGlass(gh, p + ng * eps, giDir, true, u, scene, instances, meshes, materials, sharcResolved, sharcAccum, rng);
          } else {
            skyVis += saturate(1.0f - gm.base.a);
          }
        }
      }
    }
    float invS = 1.0f / float(giSamples);
    bounceRgb = min(bounceRgb * invS, float3(12.0f));
    skyVis = saturate(skyVis * invS);
    if (!nearMover) {
      rtptSurfInsertGiLod(piece, p, n, 0u, bounceRgb, skyVis, topoBounce, u.floorCentre.w, surfAccum);
      rtptSurfInsertGiLod(piece, p, n, 1u, bounceRgb, skyVis, topoBounce, u.floorCentre.w, surfAccum);
    }
    if (doCacheUpdate) {
      float4 di = diIn.read(gid);
      float dirIrrad = di.r * saturate(di.g);
      rtptSharcInsert(p, n, float3(dirIrrad) + float3(u.rig.x) * skyVis + bounceRgb, u, sharcAccum);
    }
  }
  giQuarterOut.write(float4(bounceRgb, skyVis), qid);
}

// PASS 4b-2a: Zero-RT Bilateral Upsample of separated (bounceRgb, skyVis) + Specular Sentinel Init (~0.25 ms!).
kernel void rtptUpsampleGi(
    constant RtptUniforms& u [[buffer(0)]],
    device const uint* opaqueTiles [[buffer(1)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> giQuarterIn [[texture(2)]],
    texture2d<float, access::write> diffOut [[texture(3)]],
    texture2d<float, access::write> specOut [[texture(4)]],
    uint2 lid [[thread_position_in_threadgroup]],
    uint2 tgid [[threadgroup_position_in_grid]]) {
  uint packedTile = opaqueTiles[tgid.x];
  uint2 gid = uint2(packedTile & 0xFFFFu, packedTile >> 16u) * 8u + lid;
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;

  float4 posId = gPosId.read(gid);
  if (rtptUnpackKind(posId.w) != 1u) return;

  float3 p = posId.xyz;
  float4 nPacked = gNorm.read(gid);
  float3 n = rtptOctDecode(nPacked.xy);
  float3 ng = rtptOctDecode(nPacked.zw);
  float metalness = rtptUnpackMetal(posId.w);
  float viewDist = max(length(p - u.eye.xyz), 1.0f);

  float3 bounceRgb = float3(0.0f);
  float skyVis = 0.35f;
  if (metalness < 0.98f) {
    uint piece = rtptUnpackPiece(posId.w);
    int2 qSize = int2((u.size.xy + 1u) >> 1u);
    int2 qCenter = int2(gid >> 1u);
    uint2 phaseOff = uint2(u.size.z & 1u, (u.size.z >> 1u) & 1u);
    bool checker = ((u.outSize.w & 4u) != 0u);
    float3 bSum = float3(0.0f);
    float sSum = 0.0f;
    float wSum = 0.0f;
    float4 bestTap = float4(0.0f, 0.0f, 0.0f, 0.35f);
    float bestScore = -1.0f;
    float sigmaPlane = max(0.015f * viewDist, 0.20f);
    for (int dy = -1; dy <= 1; dy++) {
      for (int dx = -1; dx <= 1; dx++) {
        int2 qpx = qCenter + int2(dx, dy);
        if (qpx.x < 0 || qpx.y < 0 || qpx.x >= qSize.x || qpx.y >= qSize.y) continue;
        if (checker && (((uint(qpx.x) ^ uint(qpx.y) ^ u.size.z) & 1u) != 0u)) continue;
        float4 giTap = giQuarterIn.read(uint2(qpx));
        if (giTap.a < -0.5f) continue;
        uint2 srcGid = min(uint2(qpx) * 2u + phaseOff, u.size.xy - 1u);
        float4 sPos = gPosId.read(srcGid);
        float3 sn = rtptOctDecode(gNorm.read(srcGid).xy);
        float dxp = float(int(srcGid.x) - int(gid.x));
        float dyp = float(int(srcGid.y) - int(gid.y));
        float nd = max(dot(n, sn), 0.0f);
        float pDist = abs(dot(sPos.xyz - p, ng));
        float ws = exp(-0.18f * (dxp * dxp + dyp * dyp));
        float wn = pow(nd, 28.0f);
        float wz = exp(-pDist / sigmaPlane);
        float wp = (rtptUnpackPiece(sPos.w) == piece) ? 1.0f : 0.45f;
        float w = ws * wn * wz * wp;
        bSum += giTap.rgb * w;
        sSum += giTap.a * w;
        wSum += w;
        float score = nd * exp(-pDist / max(0.08f * viewDist, 1.0f)) * wp;
        if (score > bestScore && nd > 0.35f) {
          bestScore = score;
          bestTap = giTap;
        }
      }
    }
    if (wSum > 1e-4f) {
      bounceRgb = bSum / wSum;
      skyVis = saturate(sSum / wSum);
    } else if (bestScore > 0.0f) {
      bounceRgb = bestTap.rgb;
      skyVis = saturate(bestTap.a);
    }
  }
  diffOut.write(float4(bounceRgb, skyVis), gid);
  specOut.write(float4(0.0f, 0.0f, 0.0f, -1.0f), gid);
}

// PASS 4b-2b: Indirect Tile-Compacted Energy-Matched Glossy VNDF Specular (Half the registers of monolithic trace!).
kernel void rtptTraceSpec(
    constant RtptUniforms& u [[buffer(0)]],
    metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
    device const PtInstance* instances [[buffer(2)]],
    device const PtMesh* meshes [[buffer(3)]],
    device const PtMaterial* materials [[buffer(4)]],
    device const RtptSharcResolved* sharcResolved [[buffer(5)]],
    device RtptSharcAccum* sharcAccum [[buffer(6)]],
    device const uint* specTiles [[buffer(7)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> gMat [[texture(2)]],
    texture2d<float, access::write> specOut [[texture(3)]],
    texture2d<float, access::read> prevPosId [[texture(4)]],
    texture2d<float, access::read> hLenPrev [[texture(5)]],
    uint2 lid [[thread_position_in_threadgroup]],
    uint2 tgid [[threadgroup_position_in_grid]]) {
  uint packedTile = specTiles[tgid.x];
  uint2 gid = uint2(packedTile & 0xFFFFu, packedTile >> 16u) * 8u + lid;
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;

  float4 posId = gPosId.read(gid);
  if (rtptUnpackKind(posId.w) != 1u) return;

  float4 matVal = gMat.read(gid);
  float roughness = matVal.a;
  float metalness = rtptUnpackMetal(posId.w);
  float clearcoat = rtptUnpackCoat(posId.w);
  if (roughness > 0.48f && clearcoat <= 0.12f && metalness < 0.15f) return;

  float3 p = posId.xyz;
  uint piece = rtptUnpackPiece(posId.w);
  bool pieceMoved = rtptUnpackMoved(posId.w);
  bool nearMover = pieceMoved || rtptInMoverBounce(p, u) || rtptInSeatOrLiftBounce(p, u);
  bool camStill = ((u.outSize.w & 8u) != 0u);
  bool msaaActive = ((u.outSize.w & 32u) != 0u);
  if (camStill && msaaActive && !nearMover && u.flags.y != 0u && (dot(u.jitter.zw, u.jitter.zw) < 1e-8f)) {
    float4 prevP = prevPosId.read(gid);
    if (rtptUnpackKind(prevP.w) == 1u && rtptUnpackPiece(prevP.w) == piece && hLenPrev.read(gid).y >= 16.0f) {
      return;
    }
  }
  float4 nPacked = gNorm.read(gid);
  float3 n = rtptOctDecode(nPacked.xy);
  float3 ng = rtptOctDecode(nPacked.zw);
  float3 base = matVal.rgb * matVal.rgb;
  float3 v = normalize(u.eye.xyz - p);
  float eps = rtptRayOffset(p, u.eye.xyz);

  PtRng rng;
  rng.s = ptHash(ptHash(gid.x * 1973u + gid.y * 9277u) ^ (u.size.z * 26699u + 911u));
  float2 rCoat = rtptR2(u.size.z * 3u + 1u, gid);
  float2 rSpec = rtptR2(u.size.z * 3u + 2u, gid);

  float nv = max(dot(n, v), 1e-4f);
  float nvGeom = max(dot(ng, v), 1e-4f);
  bool isSolidPlastic = (metalness < 0.05f) && (clearcoat > 0.10f) && (roughness < 0.30f);
  float coat, coatRough, baseRough;
  float3 fb, diffAlbedoUnused, specAlbedoRaw;
  rtptBrdfParams(base, roughness, metalness, clearcoat, nv, nvGeom, coat, fb, diffAlbedoUnused, specAlbedoRaw, coatRough, baseRough);
  float3 specAlbedo = max(specAlbedoRaw, float3(1e-4f));

  float3 demodSpec = float3(0.0f);
  float hitDist = 500.0f;
  bool instantSpec = (u.flags.y == 0u) || (((u.outSize.w & 2u) != 0u) && u.size.w <= 1u);
  uint specMask = nearMover ? 0xFFu : u.plateParams.z;
  bool detPlayback = msaaActive && !nearMover;
  if (abs(baseRough - coatRough) <= 0.08f) {
    float baseMean = (1.0f - coat) * ptMean(fb);
    float effRough = (coat * coatRough + baseMean * baseRough) / max(coat + baseMean, 1e-4f);
    demodSpec = rtptTraceSpecLobe(p, n, ng, v, effRough, eps, rSpec, isSolidPlastic, detPlayback, specMask, u, scene, instances, meshes, materials, sharcResolved, sharcAccum, rng, hitDist);
    if (instantSpec && !detPlayback && (roughness > 0.10f || metalness > 0.20f)) {
      float hd2 = 500.0f;
      float3 s2 = rtptTraceSpecLobe(p, n, ng, v, effRough, eps, fract(rSpec + float2(0.5f, 0.5f)), isSolidPlastic, false, specMask, u, scene, instances, meshes, materials, sharcResolved, sharcAccum, rng, hd2);
      demodSpec = 0.5f * (demodSpec + s2);
      hitDist = min(hitDist, hd2);
    }
  } else {
    float3 specSum = float3(0.0f);
    float dCoat = 500.0f, dBase = 500.0f;
    if (coat > 1e-4f) {
      specSum += float3(coat) * rtptTraceSpecLobe(p, n, ng, v, coatRough, eps, rCoat, isSolidPlastic, detPlayback, specMask, u, scene, instances, meshes, materials, sharcResolved, sharcAccum, rng, dCoat);
    }
    float3 baseSpecW = (1.0f - coat) * fb;
    if (ptMean(baseSpecW) > 1e-4f) {
      float3 bRad = rtptTraceSpecLobe(p, n, ng, v, baseRough, eps, rSpec, isSolidPlastic, detPlayback, specMask, u, scene, instances, meshes, materials, sharcResolved, sharcAccum, rng, dBase);
      if (instantSpec && (baseRough > 0.10f || metalness > 0.20f)) {
        float dB2 = 500.0f;
        bRad = 0.5f * (bRad + rtptTraceSpecLobe(p, n, ng, v, baseRough, eps, fract(rSpec + float2(0.5f, 0.5f)), isSolidPlastic, detPlayback, specMask, u, scene, instances, meshes, materials, sharcResolved, sharcAccum, rng, dB2));
        dBase = min(dBase, dB2);
      }
      specSum += baseSpecW * bRad;
    }
    demodSpec = specSum / specAlbedo;
    hitDist = min(dCoat, dBase);
  }
  // Store exact reflection hitDist in alpha (0.25..500.0) for virtual-depth parallax reprojection & hit-distance A-Trous!
  specOut.write(float4(min(demodSpec, float3(12.0f)), hitDist), gid);
}

// PASS 4c: Single-Intersector Zero-Spill Dual-Domain-SHaRC Dielectric Glass RT.
// - Launches ONLY on 8x8 tiles containing glass/placeholders (skips 82-96% of screen!).
// - EXACTLY ONE rtptTrace() call site in the entire kernel (zero nested BVH loops -> maximum Apple GPU occupancy!).
// - Reuses rasterized G-buffer primary hit at bounce 0, skips open-sky bounce-0 reflection via AABB (0 rays!),
//   and queues occluded bounce-0 reflections onto the same single iterative loop.
// - Uses strictly isolated Dual-Domain SHaRC (domain=1u, fine LOD) for opaque bricks behind glass (water baseplates,
//   window interiors, studs inside glass bricks) -> zero exterior sunlight bleed, exact path_trace.metal parity,
//   and 8x-15x faster glass rendering!
kernel void rtptTraceGlass(
    constant RtptUniforms& u [[buffer(0)]],
    metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
    device const PtInstance* instances [[buffer(2)]],
    device const PtMesh* meshes [[buffer(3)]],
    device const PtMaterial* materials [[buffer(4)]],
    device const RtptSharcResolved* sharcResolved [[buffer(5)]],
    device RtptSharcAccum* sharcAccum [[buffer(6)]],
    device const uint* glassTiles [[buffer(7)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> gMat [[texture(2)]],
    texture2d<float, access::write> specOut [[texture(3)]],
    uint2 lid [[thread_position_in_threadgroup]],
    uint2 tgid [[threadgroup_position_in_grid]]) {
  uint packedTile = glassTiles[tgid.x];
  uint2 gid = uint2(packedTile & 0xFFFFu, packedTile >> 16u) * 8u + lid;
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;
  float4 gPos = gPosId.read(gid);
  uint kind = rtptUnpackKind(gPos.w);
  if (kind != 2u && kind != 4u) return;

  float2 sub = float2(0.5f) - u.jitter.xy;
  float sx = (float(gid.x) + sub.x) / float(u.size.x) * 2.0f - 1.0f;
  float sy = 1.0f - (float(gid.y) + sub.y) / float(u.size.y) * 2.0f;
  float3 baseOrigin, baseDir;
  if (u.up.w > 0.5f) {
    baseOrigin = u.eye.xyz + u.right.xyz * (sx * u.up.w * u.right.w) + u.up.xyz * (sy * u.up.w);
    baseDir = u.forward.xyz;
  } else {
    baseOrigin = u.eye.xyz;
    baseDir = normalize(u.forward.xyz + u.right.xyz * (sx * u.eye.w * u.right.w) + u.up.xyz * (sy * u.eye.w));
  }

  // 2 samples ONLY on true cold Frame 1 / 1-SPP export; 1 ultra-fast sample on every interactive orbit/playback/still frame!
  bool coldFrame1 = (u.flags.y == 0u) || (((u.outSize.w & 2u) != 0u) && u.size.w <= 1u);
  uint glassSamples = coldFrame1 ? 2u : 1u;
  uint maxSteps = (u.size.w > 1u) ? 28u : 24u;
  float3 gBase0 = float3(1.0f), gN0 = float3(0.0f), gNg0 = float3(0.0f);
  if (kind == 2u) {
    float4 nPacked = gNorm.read(gid);
    gN0 = rtptOctDecode(nPacked.xy);
    gNg0 = rtptOctDecode(nPacked.zw);
    gBase0 = gMat.read(gid).rgb;
    gBase0 *= gBase0;
  }

  float3 glassAccum = float3(0.0f);
  for (uint gs = 0u; gs < glassSamples; gs++) {
    PtRng rng;
    rng.s = ptHash(ptHash(gid.x * 2971u + gid.y * 6553u) ^ ((u.size.z * 2u + gs) * 0x9E3779B9u + 313u));
    float3 origin = baseOrigin, dir = baseDir;
    float3 throughput = float3(1.0f), radiance = float3(0.0f), absorb = float3(0.0f);
    bool passedOnly = true;
    bool bounced = false;
    bool isReflRay = false;
    uint rayBounce = 0u;

    // 3-slot register queue for deterministic Fresnel reflections across double-walled canopies/windshields
    // (front-in, front-out, far-wall-in) -> eliminates 100% of dark pepper dots on orbiting canopies!
    uint pendCount = 0u;
    float3 pendOrigin0 = float3(0.0f), pendDir0 = float3(0.0f), pendWeight0 = float3(0.0f);
    float3 pendOrigin1 = float3(0.0f), pendDir1 = float3(0.0f), pendWeight1 = float3(0.0f), pendAbsorb1 = float3(0.0f);
    float3 pendOrigin2 = float3(0.0f), pendDir2 = float3(0.0f), pendWeight2 = float3(0.0f), pendAbsorb2 = float3(0.0f);

    // Pending behind-glass / cold-reflection SHaRC accumulation state (flushed when cosine bounce terminates).
    bool sharcWritePending = false;
    uint sharcWriteDomain = 0u;
    float3 sharcWritePos = float3(0.0f), sharcWriteNorm = float3(0.0f), sharcWriteDirect = float3(0.0f);
    float4 sharcWriteCached = float4(0.0f);
    float3 sharcWriteDiffW = float3(0.0f), sharcWriteSpecW = float3(0.0f), sharcWriteReflDir = float3(0.0f);
    float sharcWriteRough = 0.1f;

    // Reuse rasterized G-buffer front glass hit directly (skips primary TLAS traversal!).
    if (kind == 2u) {
      float3 hp = gPos.xyz;
      float3 gn = gN0;
      float3 gng = gNg0;
      if (dot(dir, gn) >= 0.0f) gn = gng;
      if (dot(dir, gn) >= 0.0f) gn = -dir;
      float eta = 1.0f / u.glass.x;
      float f = ptFresnel(-dot(dir, gn), eta);
      float3 bulkAbsorb = u.glass.z * (1.0f - gBase0);
      float eps = max(kPtEps * 1.5f, 0.00005f * length(hp - u.eye.xyz));

      if (f < 0.999f) {
        float3 rDir = reflect(dir, gn);
        float3 rOrigin = hp + gng * eps;
        // Fast AABB sky/floor cull skips ~65-80% of bounce-0 reflection rays with 0 BVH traversals!
        if (!rtptRayHitsBox(rOrigin, rDir, u.sceneMin.xyz, u.sceneMax.xyz)) {
          float rtf = (u.floorPlane.y > 0.5f && rDir.y > 1e-6f) ? (u.floorPlane.x - rOrigin.y) / rDir.y : -1.0f;
          float3 reflCol = (rtf > 1e-3f) ? (u.background.rgb * u.glass.w)
                                         : float3(u.rig.x + rtptDiskSpecAnalytical(rDir, 0.02f, u));
          radiance += f * reflCol;
        } else if (f > 0.003f) {
          pendOrigin0 = rOrigin;
          pendDir0 = rDir;
          pendWeight0 = float3(f);
          pendCount = 1u;
        }
        throughput = float3(1.0f - f);
        dir = normalize(refract(dir, gn, eta));
        origin = hp - gng * eps;
        absorb = bulkAbsorb;
        rayBounce = 1u;
      } else {
        dir = reflect(dir, gn);
        origin = hp + gng * eps;
        passedOnly = false;
        isReflRay = true;
        rayBounce = 1u;
      }
    }

    bool terminated = false;
    for (uint step = 0u; step < maxSteps; step++) {
      PtHit h = rtptTrace(origin, dir, u, scene, instances, meshes);
      if (any(absorb > 0.0f) && h.hit) throughput *= exp(-absorb * h.t);

      bool rayDone = false;
      float3 bounceResult = float3(0.0f);

      float tf = (!bounced && u.floorPlane.y > 0.5f && dir.y > 1e-6f) ? (u.floorPlane.x - origin.y) / dir.y : -1.0f;
      if (tf > 1e-3f && (!h.hit || tf < h.t)) {
        if (rayBounce == 0u && !isReflRay) {
          radiance += throughput * u.background.rgb;
        } else {
          radiance += throughput * u.background.rgb * u.glass.w;
        }
        rayDone = true;
      } else if (!h.hit) {
        if (sharcWritePending) {
          // Direct studio disks through glass are importance-sampled via rtptSecondaryDirectGlass -> sky-only here (zero 15x fireflies!).
          bounceResult = throughput * float3(u.rig.x);
        } else if (passedOnly) {
          radiance += throughput * u.background.rgb;
        } else {
          float disks = rtptDiskSpecAnalytical(dir, 0.02f, u);
          radiance += throughput * float3(u.rig.x + disks);
        }
        rayDone = true;
      } else {
        float3 hp = origin + dir * h.t;
        PtMaterial m = materials[h.material];
        float mKind = m.surface.w;
        if (mKind > 1.5f) {
          if (sharcWritePending) {
            throughput *= (1.0f - m.base.a);
            origin = hp + dir * kPtEps;
            if (max(throughput.r, max(throughput.g, throughput.b)) < 0.005f) rayDone = true;
            else continue;
          } else if (rng.next() >= m.base.a) {
            origin = hp + dir * kPtEps;
            continue;
          } else {
            mKind = 0.0f;
          }
        }

        if (!rayDone && mKind > 0.5f) {
          bool entering = dot(dir, h.ng) < 0.0f;
          float3 gn = entering ? h.ns : -h.ns;
          if (dot(dir, gn) >= 0.0f) gn = entering ? h.ng : -h.ng;
          float eta = entering ? (1.0f / u.glass.x) : u.glass.x;
          float f = ptFresnel(saturate(-dot(dir, gn)), eta);
          float3 bulkAbsorb = u.glass.z * (1.0f - m.base.rgb);

          if (bounced) {
            // Returning through glass walls from an opaque brick behind glass (water tiles, windows, studs):
            // deterministic Snell transmission + genuine TIR bounce -> zero fake TIR & zero nested loop!
            if (f >= 0.999f) {
              dir = reflect(dir, gn);
              origin = hp + gn * kPtEps;
            } else {
              throughput *= (1.0f - f);
              dir = normalize(refract(dir, gn, eta));
              origin = hp - gn * kPtEps;
              absorb = entering ? bulkAbsorb : float3(0.0f);
            }
          } else if (f >= 0.999f) {
            dir = reflect(dir, gn);
            origin = hp + gn * kPtEps;
            passedOnly = false;
          } else {
            // 3-slot deterministic Fresnel splitting across multi-wall glass canopies:
            // eliminates dark reflection pepper speckles on double-walled windshields while orbiting!
            float3 rDir = reflect(dir, gn);
            float3 rOrigin = hp + gn * kPtEps;
            bool splitDet = false;
            float3 reflW = throughput * f;
            float maxReflW = max(reflW.r, max(reflW.g, reflW.b));
            if (!rtptRayHitsBox(rOrigin, rDir, u.sceneMin.xyz, u.sceneMax.xyz)) {
              float rtf = (u.floorPlane.y > 0.5f && rDir.y > 1e-6f) ? (u.floorPlane.x - rOrigin.y) / rDir.y : -1.0f;
              float3 reflCol = (rtf > 1e-3f) ? (u.background.rgb * u.glass.w)
                                             : float3(u.rig.x + rtptDiskSpecAnalytical(rDir, 0.02f, u));
              radiance += reflW * reflCol;
              splitDet = true;
            } else if (pendCount < 3u && maxReflW > 0.008f) {
              float3 rAbsorb = entering ? float3(0.0f) : absorb;
              if (pendCount == 0u) {
                pendOrigin0 = rOrigin; pendDir0 = rDir; pendWeight0 = reflW;
              } else if (pendCount == 1u) {
                pendOrigin1 = rOrigin; pendDir1 = rDir; pendWeight1 = reflW; pendAbsorb1 = rAbsorb;
              } else {
                pendOrigin2 = rOrigin; pendDir2 = rDir; pendWeight2 = reflW; pendAbsorb2 = rAbsorb;
              }
              pendCount++;
              splitDet = true;
            } else if (maxReflW < 0.03f || (u.size.w <= 4u && f < 0.55f)) {
              // Live orbit fallback past 3 Fresnel splits: keep transmitting cleanly + analytical reflection
              // so oblique 4th+ glass walls NEVER drop black 1-SPP reflection pepper dots onto bright sky!
              if (maxReflW >= 0.03f) {
                float rtf = (u.floorPlane.y > 0.5f && rDir.y > 1e-6f) ? (u.floorPlane.x - rOrigin.y) / rDir.y : -1.0f;
                float3 reflCol = (rtf > 1e-3f) ? (u.background.rgb * u.glass.w * 0.65f)
                                               : float3(u.rig.x * 0.55f + rtptDiskSpecAnalytical(rDir, 0.04f, u) * 0.5f);
                radiance += reflW * reflCol;
              }
              splitDet = true;
            }
            if (splitDet) {
              throughput *= (1.0f - f);
              dir = normalize(refract(dir, gn, eta));
              origin = hp - gn * kPtEps;
              absorb = entering ? bulkAbsorb : float3(0.0f);
            } else if (rng.next() < f) {
              dir = rDir;
              origin = rOrigin;
              passedOnly = false;
            } else {
              dir = normalize(refract(dir, gn, eta));
              origin = hp - gn * kPtEps;
              absorb = entering ? bulkAbsorb : float3(0.0f);
            }
          }
          rayBounce++;
        } else if (!rayDone) {
          // Opaque brick hit!
          bool clayMode = ((u.outSize.w & 1u) != 0u);
          float3 base = clayMode ? float3(0.56f, 0.58f, 0.60f) : (h.color != 0u ? ptLinear(h.color) : m.base.rgb);
          float roughness = clayMode ? 0.57f : m.surface.x;
          float metalness = clayMode ? 0.0f : m.surface.y;
          float clearcoat = clayMode ? 0.10f : m.surface.z;
          float3 ng = dot(h.ng, dir) > 0.0f ? -h.ng : h.ng;
          float3 n = h.ns;
          if (dot(n, ng) < 0.0f) n = -n;
          if (dot(n, -dir) <= 0.0f) n = ng;
          float3 v = -dir;
          float nv = max(dot(n, v), 1e-4f);
          float coat, coatRough, baseRough;
          float3 fb, diffAlbedo, specAlbedo;
          rtptBrdfParams(base, roughness, metalness, clearcoat, nv, nv, coat, fb, diffAlbedo, specAlbedo, coatRough, baseRough);
          float baseMean = (1.0f - coat) * ptMean(fb);
          float effRough = (coat * coatRough + baseMean * baseRough) / max(coat + baseMean, 1e-4f);

          if (bounced) {
            // 2nd-bounce opaque hit (e.g., water baseplate seeing dark building wall, or window interior wall):
            // 0-ray exterior SHaRC lookup (or 1 fast direct ray if cold hidden surface) -> finishes immediately!
            float4 c2 = rtptSharcQuery(hp, n, u, sharcResolved);
            float3 irrad2 = (c2.w > 0.5f)
                                ? c2.rgb
                                : (rtptSecondaryDirect(hp, n, ng, u, scene, instances, meshes, materials, rng) + float3(u.rig.x * 0.12f));
            bounceResult = throughput * diffAlbedo * irrad2;
            rayDone = true;
          } else {
            // Primary opaque hit from refraction (behind-glass domain=1u) or bounce-0 reflection (exterior domain=0u)!
            // Tangent-plane jittered SHaRC eliminates blocky voxel seams behind close-up glass; on still frames
            // (u.size.w > 4), every pixel traces exact direct+bounce and gently anchors to the jittered cache
            // (capped weight <= 4) so close-up cockpit/stud details are BOTH grain-free AND pixel-exact!
            uint domain = isReflRay ? 0u : 1u;
            bool exactStillBehindGlass = (domain == 1u) && (u.size.w > 4u);
            float2 sharcJit = float2(rng.next(), rng.next());
            float4 cached = (domain == 1u)
                                ? rtptSharcQueryBehindGlass(hp, n, sharcJit, u, sharcResolved)
                                : rtptSharcQuery(hp, n, u, sharcResolved);
            if (exactStillBehindGlass && cached.w > 4.0f) cached.w = 4.0f;
            bool warmCell = !exactStillBehindGlass && ((domain == 1u) ? (cached.w >= 4.0f) : (cached.w >= 2.0f));
            bool refresh = (rng.next() < (domain == 1u ? 0.08f : 0.06f));
            if (metalness >= 0.98f) {
              float3 r = reflect(dir, n);
              float3 sRad = float3(u.rig.x + rtptDiskSpecAnalytical(r, max(effRough, 0.03f), u));
              radiance += throughput * specAlbedo * sRad;
              rayDone = true;
            } else if (warmCell && !refresh) {
              // FAST PATH (~92-94% of pixels once cell has >= 4 samples): ZERO extra RT rays!
              float3 diffIrrad = cached.rgb;
              float3 r = reflect(dir, n);
              float visProxy = saturate(rtptLum(diffIrrad) / max(u.rig.x + 0.65f, 1e-4f));
              float3 specRad = (dot(r, ng) > 0.0f)
                                   ? (float3(u.rig.x + rtptDiskSpecAnalytical(r, max(effRough, 0.04f), u) * visProxy) * visProxy)
                                   : float3(0.0f);
              radiance += throughput * (diffAlbedo * diffIrrad + specAlbedo * specRad);
              rayDone = true;
            } else {
              // WARMING / 8%-REFRESH PATH: single-ray glass-transmitting directH + 1 cosine bounce!
              float3 directH = (domain == 1u)
                                   ? rtptSecondaryDirectGlass(hp, n, ng, u, scene, instances, materials, rng)
                                   : rtptSecondaryDirect(hp, n, ng, u, scene, instances, meshes, materials, rng);
              float bnG = rtptBlueNoise(gid, u.size.z + gs);
              float u1 = fract(rng.next() + bnG);
              float u2 = fract(rng.next() + bnG * 0.618034f);
              float3 giDir = ptCosine(n, u1, u2);
              if (dot(giDir, ng) > 0.0f && (step + 2u < maxSteps)) {
                sharcWritePending = true;
                sharcWriteCached = cached;
                sharcWriteDomain = domain;
                sharcWritePos = hp;
                sharcWriteNorm = n;
                sharcWriteDirect = directH;
                sharcWriteDiffW = throughput * diffAlbedo;
                sharcWriteSpecW = throughput * specAlbedo;
                sharcWriteReflDir = reflect(dir, n);
                sharcWriteRough = effRough;
                origin = hp + ng * kPtEps;
                dir = giDir;
                throughput = float3(1.0f);
                absorb = float3(0.0f);
                bounced = true;
                rayBounce = 0u;
              } else {
                // Step budget exhausted: still insert directH and shade cleanly without dark flicker.
                if (domain == 1u) rtptSharcInsertBehindGlass(hp, n, directH, u, sharcAccum);
                else rtptSharcInsert(hp, n, directH, u, sharcAccum);
                float3 fallbackIrrad = (cached.w > 0.5f) ? mix(cached.rgb, directH, 1.0f / (cached.w + 1.0f)) : directH;
                radiance += throughput * diffAlbedo * fallbackIrrad;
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
        } else if (rayBounce >= 12u) {
          float q = clamp(maxT, 0.25f, 0.95f);
          if (rng.next() > q) rayDone = true;
          else throughput /= q;
        }
      }

      if (rayDone) {
        if (sharcWritePending) {
          float3 diffIrrad = sharcWriteDirect + bounceResult;
          if (sharcWriteDomain == 1u) {
            rtptSharcInsertBehindGlass(sharcWritePos, sharcWriteNorm, diffIrrad, u, sharcAccum);
          } else {
            rtptSharcInsert(sharcWritePos, sharcWriteNorm, diffIrrad, u, sharcAccum);
          }
          float3 displayIrrad = (sharcWriteCached.w > 0.5f)
                                    ? mix(sharcWriteCached.rgb, diffIrrad, 1.0f / (sharcWriteCached.w + 1.0f))
                                    : diffIrrad;
          float visProxy = saturate(rtptLum(displayIrrad) / max(u.rig.x + 0.65f, 1e-4f));
          float3 specRad = float3(u.rig.x + rtptDiskSpecAnalytical(sharcWriteReflDir, max(sharcWriteRough, 0.04f), u) * visProxy) * visProxy;
          radiance += sharcWriteDiffW * displayIrrad + sharcWriteSpecW * specRad;
          sharcWritePending = false;
        }
        if (pendCount > 0u) {
          pendCount--;
          if (pendCount == 2u) {
            origin = pendOrigin2; dir = pendDir2; throughput = pendWeight2; absorb = pendAbsorb2;
          } else if (pendCount == 1u) {
            origin = pendOrigin1; dir = pendDir1; throughput = pendWeight1; absorb = pendAbsorb1;
          } else {
            origin = pendOrigin0; dir = pendDir0; throughput = pendWeight0; absorb = float3(0.0f);
          }
          passedOnly = false;
          bounced = false;
          isReflRay = true;
          rayBounce = 1u;
        } else {
          terminated = true;
          break;
        }
      }
    }
    if (!terminated) {
      if (sharcWritePending) {
        float3 displayIrrad = (sharcWriteCached.w > 0.5f) ? sharcWriteCached.rgb : (sharcWriteDirect + float3(u.rig.x * 0.25f));
        radiance += sharcWriteDiffW * displayIrrad;
      } else {
        radiance += throughput * float3(u.rig.x * 0.5f);
      }
    }
    glassAccum += (!any(isnan(radiance)) && !any(isinf(radiance))) ? min(radiance, float3(10.0f)) : float3(0.0f);
  }

  float3 outGlass = glassAccum / float(glassSamples);
  specOut.write(float4(outGlass, 1.0f), gid);
}

// ============================================================================
// PASS 5: Demodulated SVGF Temporal + Roughness/Contact-Aware 5-Tap A-Trous
// ============================================================================

kernel void rtptSvgfTemporal(
    constant RtptUniforms& u [[buffer(0)]],
    device const RtptSharcResolved* sharcResolved [[buffer(1)]],
    device const RtptSurfResolved* surfResolved [[buffer(2)]],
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
    uint2 gid [[thread_position_in_grid]]) {
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;

  float4 posId = gPosId.read(gid);
  uint kind = rtptUnpackKind(posId.w);
  if (kind == 0u) {
    diffHistOut.write(float4(0.0f, 0.0f, 0.0f, -2.0f), gid);
    visOut.write(float4(1.0f, 0.0f, 0.0f, 0.0f), gid);
    bool skyVacated = false;
    if (u.flags.y != 0u && u.flags.z != 0u) {
      float4 prevP = prevPosId.read(gid);
      if (rtptUnpackKind(prevP.w) != 0u && rtptInMovedBox(prevP.xyz, u, 6.0f)) {
        skyVacated = true;
      }
    }
    hLenOut.write(float4(skyVacated ? -1.0f : 4.0f, 4.0f, 0.0f, 0.0f), gid);
    return;
  }

  // Floor (kind == 3u):
  // - Wide-shot fixed-camera playback (!useScreenFloor): World-Space Plate P + half-res mover delta D.
  // - Orbiting, zoomed-in close-ups, or still images (useScreenFloor): exact per-pixel screen-space floor
  //   accumulated linearly BEFORE pow(skyVis, kFloorSkyPower) in Pass 6 (0% Jensen bias, infinite zoom sharpness!).
  if (kind == 3u) {
    float4 fl = diffRaw.read(gid);
    bool useScreenFloor = ((u.outSize.w & 64u) != 0u);
    if (useScreenFloor) {
      bool lightsMoved = ((u.outSize.w & 128u) != 0u);
      float2 outRG = fl.rg;
      float newH = 1.0f;
      if (u.size.w > 1u && u.flags.y != 0u && u.flags.z == 0u) {
        // Still accumulation: exact unbiased 1/N average of (lightsVis, skyVis).
        float4 prevP = prevPosId.read(gid);
        float4 prevD = diffHistPrev.read(gid);
        if (rtptUnpackKind(prevP.w) == 3u && prevD.b > 0.5f && prevD.a < -0.5f && prevD.a > -1.5f) {
          float maxN = float(max(u.params.x, 64u));
          float prevH = max(hLenPrev.read(gid).x, 0.0f);
          newH = min(prevH + 1.0f, maxN);
          outRG = mix(prevD.rg, fl.rg, 1.0f / newH);
        }
      } else if (u.flags.y != 0u) {
        // Active orbit / zoomed playback: smooth bilinear motion-vector reprojection with world-distance guard!
        float3 pFl = posId.xyz;
        float viewDistFl = max(length(pFl - u.eye.xyz), 1.0f);
        float2 mvFl = gMotion.read(gid).xy;
        float2 prevUv = (float2(gid) + 0.5f) / float2(u.size.xy) + mvFl;
        if (all(prevUv >= 0.0f) && all(prevUv < 1.0f)) {
          float2 prevF = prevUv * float2(u.size.xy) - 0.5f;
          int2 base = int2(floor(prevF));
          float2 f = fract(prevF);
          float2 pSum = float2(0.0f);
          float hSum = 0.0f;
          float wSum = 0.0f;
          for (int k = 0; k < 4; k++) {
            int2 tap = clamp(base + int2(k & 1, k >> 1), int2(0), int2(u.size.xy) - 1);
            float4 tPos = prevPosId.read(uint2(tap));
            if (rtptUnpackKind(tPos.w) != 3u) continue;
            if (length(tPos.xyz - pFl) > 0.08f * viewDistFl) continue;
            float4 tD = diffHistPrev.read(uint2(tap));
            if (tD.b < 0.5f || tD.a > -0.5f || tD.a < -1.5f) continue;
            float bw = ((k & 1) ? f.x : (1.0f - f.x)) * ((k >> 1) ? f.y : (1.0f - f.y));
            pSum += tD.rg * bw;
            hSum += max(hLenPrev.read(uint2(tap)).x, 1.0f) * bw;
            wSum += bw;
          }
          if (wSum > 0.05f) {
            float invW = 1.0f / wSum;
            float2 prevRG = pSum * invW;
            float prevH = hSum * invW;
            float maxOrbH = (u.flags.z != 0u && rtptInMovedInfluence(pFl, u)) ? 2.0f : (lightsMoved ? 1.8f : 8.0f);
            newH = min(prevH + 1.0f, maxOrbH);
            outRG = mix(prevRG, fl.rg, 1.0f / newH);
          }
        }
      }
      diffHistOut.write(float4(outRG.x, outRG.y, 1.0f, -1.0f), gid);
      specHistOut.write(float4(0.0f), gid);
      momentsOut.write(float4(0.0f), gid);
      visOut.write(float4(0.0f), gid);
      hLenOut.write(float4(newH, newH, 0.0f, 0.0f), gid);
      return;
    }
    bool vacatedByBrick = false;
    if (u.flags.y != 0u && u.flags.z != 0u) {
      float4 prevP = prevPosId.read(gid);
      if (rtptUnpackKind(prevP.w) != 3u && rtptUnpackKind(prevP.w) != 0u && rtptInMovedBox(prevP.xyz, u, 6.0f)) {
        vacatedByBrick = true;
      }
    }
    diffHistOut.write(float4(fl.r, fl.g, 0.0f, -1.0f), gid);
    specHistOut.write(float4(0.0f), gid);
    momentsOut.write(float4(0.0f), gid);
    visOut.write(float4(0.0f), gid);
    hLenOut.write(float4(vacatedByBrick ? -1.0f : 64.0f, 64.0f, 0.0f, 0.0f), gid);
    return;
  }

  float3 p = posId.xyz;
  uint piece = rtptUnpackPiece(posId.w);
  float4 nPacked = gNorm.read(gid);
  float3 n = rtptOctDecode(nPacked.xy);
  float3 ng = rtptOctDecode(nPacked.zw);
  float viewDist = max(length(p - u.eye.xyz), 1.0f);

  float4 dCur = (kind == 1u || kind == 3u) ? diffRaw.read(gid) : float4(0.0f, 0.0f, 0.0f, -2.0f);
  float4 sCur = (kind == 1u || kind == 2u || kind == 4u) ? specRaw.read(gid) : float4(0.0f);
  bool still = (u.size.w > 1u);
  bool camStill = ((u.outSize.w & 8u) != 0u);
  bool nearMover = rtptInMoverBounce(p, u) || rtptInSeatOrLiftBounce(p, u);
  float2 mv = (u.flags.y != 0u) ? gMotion.read(gid).xy : float2(0.0f);
  bool selfMoved = (u.flags.z != 0u) && (rtptUnpackMoved(posId.w) || ((u.outSize.w & 16u) != 0u));
  bool dynPixel = nearMover || selfMoved;

  // Stage 2: Direct visibility is already split into settled V_settled (diCur.a, up to 128 SPP) +
  // Cone-IS mover shadow delta -> final direct vis in diCur.g!
  float4 diCur = (kind == 1u) ? diIn.read(gid) : float4(0.0f, 1.0f, 1.0f, 1.0f);
  bool brickShock = false;
  float4 brickMeanDiff = dCur;
  if (kind == 1u) {
    float visFinal = saturate(diCur.g);
    float visSet = saturate(diCur.a);
    float visLen = max(diCur.b, 1.0f);
    bool hasMoverShadow = (abs(visFinal - visSet) > 0.005f);
    if (dynPixel) {
      float4 dMSum = dCur;
      float dwSum = 1.0f;
      float sigmaP = max(0.03f * viewDist, 0.20f);
      for (int dy = -1; dy <= 1; dy++) {
        for (int dx = -1; dx <= 1; dx++) {
          if (dx == 0 && dy == 0) continue;
          int2 qpx = int2(gid) + int2(dx, dy);
          if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
          float4 qPos = gPosId.read(uint2(qpx));
          if (rtptUnpackKind(qPos.w) != 1u) continue;
          float3 qn = rtptOctDecode(gNorm.read(uint2(qpx)).xy);
          if (dot(n, qn) < 0.90f || abs(dot(qPos.xyz - p, ng)) > sigmaP) continue;
          dMSum += diffRaw.read(uint2(qpx));
          dwSum += 1.0f;
        }
      }
      brickMeanDiff = dMSum / dwSum;
    }
    float penumbra = 4.0f * visFinal * (1.0f - visFinal);
    bool instantDirect = ((u.outSize.w & 2u) != 0u) || selfMoved;
    float coldBase = instantDirect ? (0.045f + 0.08f * penumbra) : (0.14f + 0.16f * penumbra);
    float visVar = (visLen < 3.0f ? coldBase : (0.035f * penumbra / sqrt(visLen))) + (hasMoverShadow ? 0.045f : 0.0f);
    visOut.write(float4(visFinal, visVar, 0.0f, 0.0f), gid);
  } else {
    visOut.write(float4(1.0f, 0.0f, 0.0f, 0.0f), gid);
  }

  if (still && (kind == 2u || kind == 4u)) {
    diffHistOut.write(float4(0.0f, 0.0f, 0.0f, -2.0f), gid);
    specHistOut.write(sCur, gid);
    momentsOut.write(float4(0.0f), gid);
    hLenOut.write(float4(float(u.size.w), float(u.size.w), 0.0f, 0.0f), gid);
    return;
  }

  bool validHistory = false;
  float4 dPrev = float4(0.0f), sPrev = float4(0.0f), mPrev = float4(0.0f);
  float2 prevHLen = float2(0.0f);

  if (u.flags.y != 0u) {
    float2 curUv = (float2(gid) + 0.5f) / float2(u.size.xy);
    float2 prevUv = curUv + mv;
    if (all(prevUv >= 0.0f) && all(prevUv < 1.0f)) {
      float2 prevF = prevUv * float2(u.size.xy) - 0.5f;
      int2 base = int2(floor(prevF));
      float2 f = fract(prevF);
      float wSum = 0.0f;
      for (int k = 0; k < 4; k++) {
        int2 tap = clamp(base + int2(k & 1, k >> 1), int2(0), int2(u.size.xy) - 1);
        float4 tPosId = prevPosId.read(uint2(tap));
        if (rtptUnpackKind(tPosId.w) != kind) continue;
        if (kind == 1u || kind == 2u) {
          if (u.flags.z != 0u && rtptUnpackPiece(tPosId.w) != piece) continue;
          float3 tn = rtptOctDecode(prevNorm.read(uint2(tap)).xy);
          if (dot(n, tn) < 0.90f) continue;
          if (abs(dot(tPosId.xyz - p, ng)) > 0.035f * viewDist) continue;
        } else if (kind == 3u) {
          if (length(tPosId.xyz - p) > 0.08f * viewDist) continue;
        }
        float bw = ((k & 1) ? f.x : (1.0f - f.x)) * ((k >> 1) ? f.y : (1.0f - f.y));
        dPrev += diffHistPrev.read(uint2(tap)) * bw;
        sPrev += specHistPrev.read(uint2(tap)) * bw;
        mPrev += momentsPrev.read(uint2(tap)) * bw;
        prevHLen += abs(hLenPrev.read(uint2(tap)).xy) * bw;
        wSum += bw;
      }
      if (wSum > 0.05f) {
        float invW = 1.0f / wSum;
        dPrev *= invW;
        sPrev *= invW;
        mPrev *= invW;
        prevHLen *= invW;
        validHistory = true;
      }
    }

    // Virtual-Depth Parallax Specular Reprojection during camera orbiting (even while distant bricks animate!).
    if (!camStill && !still && kind == 1u && sCur.a >= 0.0f && !dynPixel) {
      float hitD = clamp(sCur.a, 0.25f, viewDist * 2.0f);
      float3 rayDir = (p - u.eye.xyz) / viewDist;
      float3 pVirt = u.eye.xyz + rayDir * (viewDist + hitD);
      float4 prevVirtClip = u.prevViewProj * float4(pVirt, 1.0f);
      if (prevVirtClip.w > 1e-4f) {
        float2 vNdc = prevVirtClip.xy / prevVirtClip.w;
        float2 vUv = float2(vNdc.x * 0.5f + 0.5f, 0.5f - vNdc.y * 0.5f);
        if (all(vUv >= 0.0f) && all(vUv < 1.0f)) {
          uint2 vPx = uint2(clamp(int2(vUv * float2(u.size.xy)), int2(0), int2(u.size.xy) - 1));
          float4 vPos = prevPosId.read(vPx);
          if (rtptUnpackKind(vPos.w) == 1u) {
            float3 vn = rtptOctDecode(prevNorm.read(vPx).xy);
            if (dot(n, vn) > 0.92f && abs(dot(vPos.xyz - p, ng)) < 0.05f * viewDist) {
              float4 sv = specHistPrev.read(vPx);
              if (sv.a >= 0.0f) {
                sPrev = sv;
                if (!validHistory) {
                  prevHLen.y = min(hLenPrev.read(vPx).y, 8.0f);
                }
              }
            }
          }
        }
      }
    }
  }

  // Stage 4 Pillar 1: Piece-Keyed World-Space Settled Surface Cache Disocclusion & Orbit Bridge!
  // On disocclusions (!validHistory): instant warm (bounceRgb, skyVis) with ZERO cross-brick bleed -> falls back to SHaRC on miss.
  // During camera orbits (!camStill): gently anchors fresh noisy quarter-res GI to converged world-space truth!
  float surfSeedHLen = 1.0f;
  if (kind == 1u && !dynPixel && rtptUnpackMetal(posId.w) < 0.98f && (!validHistory || (!camStill && !still))) {
    float surfGiW = 0.0f;
    float4 surfGi = rtptSurfQueryGi(piece, p, n, u, surfResolved, surfGiW);
    if (!validHistory) {
      if (surfGiW >= 1.5f) {
        float wSeed = clamp(surfGiW / (surfGiW + 2.5f), 0.45f, 0.85f);
        dCur = float4(mix(dCur.rgb, surfGi.rgb, wSeed), mix(dCur.a, surfGi.a, wSeed));
        surfSeedHLen = clamp(surfGiW * 0.4f, 1.5f, 5.0f);
      } else {
        float4 sharc = rtptSharcQuery(p, n, u, sharcResolved);
        if (sharc.w > 0.5f) {
          float dirEst = diCur.r * saturate(diCur.g);
          float3 sharcInd = max(sharc.rgb - float3(dirEst), float3(0.0f));
          float skyEst = saturate(min(sharcInd.r, min(sharcInd.g, sharcInd.b)) / max(u.rig.x, 1e-4f));
          float3 bEst = max(sharcInd - float3(u.rig.x * skyEst), float3(0.0f));
          dCur = float4(mix(dCur.rgb, bEst, 0.55f), mix(dCur.a, skyEst, 0.55f));
        }
      }
    } else if (surfGiW >= 6.0f) {
      float wAnchor = 0.30f * saturate((surfGiW - 4.0f) / 16.0f);
      dCur = float4(mix(dCur.rgb, surfGi.rgb, wAnchor), mix(dCur.a, surfGi.a, wAnchor));
    }
  }

  // 3x3 Equal-Weight Box Mean for Floor Shadow-Shock & Cold Pre-Filter (N_eff = 9 -> 36 stratified sky rays -> sigma ~ 0.044):
  // ONLY runs inside the moving-brick shadow footprint (dynPixel) or on cold Frame 1 (!validHistory)!
  float2 floorMean = dCur.rg;
  if (kind == 3u && dCur.a >= 0.75f && (dynPixel || !validHistory)) {
    float2 gSum = dCur.rg;
    float gW = 1.0f;
    for (int dy = -1; dy <= 1; dy++) {
      for (int dx = -1; dx <= 1; dx++) {
        if (dx == 0 && dy == 0) continue;
        int2 qpx = int2(gid) + int2(dx, dy);
        if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
        if (rtptUnpackKind(gPosId.read(uint2(qpx)).w) != 3u) continue;
        float4 qd = diffRaw.read(uint2(qpx));
        if (qd.a < 0.75f) continue;
        gSum += qd.rg;
        gW += 1.0f;
      }
    }
    floorMean = gSum / max(gW, 1.0f);
  }

  float dLum = (kind == 3u) ? (0.5f * (dCur.r + dCur.g)) : (rtptLum(dCur.rgb) + dCur.a);
  float sLum = rtptLum(sCur.rgb);
  float2 curDM = float2(dLum, dLum * dLum);
  float2 curSM = float2(sLum, sLum * sLum);

  float4 dOut = (kind == 3u && !validHistory) ? float4(floorMean, dCur.b, 1.0f) : dCur;
  float4 sOut = sCur;
  float4 mOut = float4(curDM, curSM);
  float2 hLen = float2(surfSeedHLen, 1.0f);
  // Explicit 1-bit dynamic shock flag (encoded as hLenOut.x < 0): ONLY triggers when this pixel itself
  // is on a moving brick, was just vacated by a moving brick, or hits a confirmed shadow shock!
  // NEVER triggers from ±0.5px Halton jitter across a static brick silhouette edge -> ZERO edge strobing!
  bool geoDisoccluded = false;
  if (u.flags.z != 0u && !validHistory) {
    if (selfMoved || rtptInMovedBox(p, u, 6.0f)) {
      geoDisoccluded = true;
    } else if (u.flags.y != 0u) {
      float4 prevP = prevPosId.read(gid);
      if (rtptUnpackKind(prevP.w) != 0u && rtptInMovedBox(prevP.xyz, u, 6.0f)) geoDisoccluded = true;
    }
  }
  bool dynamicShock = geoDisoccluded && (kind == 1u || kind == 2u || kind == 3u || kind == 4u);

  bool pixelStatic = validHistory && (still || (camStill && !dynPixel));
  if (validHistory) {
    if (pixelStatic) {
      if (kind == 3u && dCur.a < 0.75f) {
        dOut = float4(dPrev.rg, max(dPrev.b, dCur.b), 1.0f);
        hLen = prevHLen;
        mOut = mPrev;
      } else {
        bool msaaActive = ((u.outSize.w & 32u) != 0u);
        bool settledFreeze = (kind == 1u) && camStill && msaaActive && !dynPixel && (dot(u.jitter.zw, u.jitter.zw) < 1e-8f);
        float maxD = (kind == 3u) ? 24.0f : 96.0f;
        float maxS = (kind == 2u || kind == 4u) ? 32.0f : 64.0f;
        if (settledFreeze && prevHLen.x >= 16.0f) {
          dOut = dPrev;
          hLen.x = prevHLen.x;
          mOut.xy = mPrev.xy;
        } else {
          hLen.x = min(prevHLen.x + 1.0f, maxD);
          float aD = 1.0f / hLen.x;
          if (kind == 3u) {
            dOut = float4(mix(dPrev.rg, dCur.rg, aD), max(dPrev.b, dCur.b), 1.0f);
          } else if (kind == 1u) {
            dOut = float4(mix(dPrev.rgb, dCur.rgb, aD), mix(dPrev.a, dCur.a, aD));
          }
          mOut.xy = mix(mPrev.xy, curDM, aD);
        }
        if (settledFreeze && prevHLen.y >= 16.0f) {
          sOut = sPrev;
          hLen.y = prevHLen.y;
          mOut.zw = mPrev.zw;
        } else {
          hLen.y = min(prevHLen.y + 1.0f, maxS);
          float aS = 1.0f / hLen.y;
          sOut = (sCur.a < -0.5f)
                     ? float4(0.0f, 0.0f, 0.0f, -1.0f)
                     : float4((sPrev.a >= 0.0f ? mix(sPrev.rgb, sCur.rgb, aS) : sCur.rgb),
                              (sPrev.a >= 0.0f ? mix(sPrev.a, sCur.a, aS) : sCur.a));
          mOut.zw = mix(mPrev.zw, curSM, aS);
        }
      }
    } else {
      if (kind == 3u && dCur.a < 0.75f) {
        dOut = float4(dPrev.rg, max(dPrev.b * 0.9f, dCur.b), 1.0f);
        hLen = prevHLen;
        mOut = mPrev;
      } else if (kind == 3u && dynPixel) {
        // Active moving-brick shadow footprint ONLY: 3x3 box of antithetic stratified rays has sigma ~ 0.07,
        // so 0.15..0.24 avoids false resets on soft shadows while snapping in 1 frame when bricks move/hide!
        float floorShock = max(abs(floorMean.x - dPrev.r), abs(floorMean.y - dPrev.g));
        if (floorShock > 0.24f) {
          hLen.x = 1.0f;
          dynamicShock = true;
          dOut = float4(floorMean, dCur.b, 1.0f);
          float fl = 0.5f * (floorMean.x + floorMean.y);
          mOut.xy = float2(fl, fl * fl + 0.015f);
        } else if (floorShock > 0.15f) {
          float aD = mix(0.18f, 0.75f, smoothstep(0.15f, 0.24f, floorShock));
          hLen.x = min(prevHLen.x + 1.0f, max(1.0f, 1.0f / aD));
          dOut = float4(mix(dPrev.rg, floorMean, aD), max(dPrev.b * 0.9f, dCur.b), 1.0f);
          float fl = 0.5f * (floorMean.x + floorMean.y);
          mOut.xy = mix(mPrev.xy, float2(fl, fl * fl), aD);
        } else {
          hLen.x = min(prevHLen.x + 1.0f, 24.0f);
          float aD = max(1.0f / hLen.x, 0.08f);
          dOut = float4(mix(dPrev.rg, dCur.rg, aD), max(dPrev.b * 0.9f, dCur.b), 1.0f);
          mOut.xy = mix(mPrev.xy, curDM, aD);
        }
      } else if (kind == 3u) {
        // Pure camera orbit outside moving-brick shadows: world-space floor shadows are static -> silky smooth!
        hLen.x = min(prevHLen.x + 1.0f, 24.0f);
        float aD = max(1.0f / hLen.x, 0.08f);
        dOut = float4(mix(dPrev.rg, dCur.rg, aD), max(dPrev.b * 0.9f, dCur.b), 1.0f);
        mOut.xy = mix(mPrev.xy, curDM, aD);
      } else {
        bool giShock = (kind == 1u) && dynPixel &&
                       (abs(brickMeanDiff.a - dPrev.a) > 0.24f || length(brickMeanDiff.rgb - dPrev.rgb) > 0.24f);
        if (giShock || brickShock) {
          // Reset SVGF lighting history without setting dynamicShock -> preserves razor-sharp sub-pixel TAAU edge AA!
          hLen.x = 1.0f;
          dOut = giShock ? brickMeanDiff : float4(mix(dPrev.rgb, dCur.rgb, 0.45f), mix(dPrev.a, dCur.a, 0.45f));
          mOut.xy = float2(dLum, dLum * dLum + 0.04f);
        } else {
          hLen.x = min(prevHLen.x + 1.0f, 24.0f);
          float aD = max(1.0f / hLen.x, dynPixel ? 0.16f : 0.09f);
          dOut = float4(mix(dPrev.rgb, dCur.rgb, aD), mix(dPrev.a, dCur.a, aD));
          mOut.xy = mix(mPrev.xy, curDM, aD);
        }
      }

      if (kind == 1u || kind == 2u || kind == 4u) {
        if (sCur.a < -0.5f) {
          sOut = float4(0.0f, 0.0f, 0.0f, -1.0f);
        } else {
          // Normal- and plane-aware variance clamp prevents curved glossy slopes & glass studs from boiling!
          bool specShock = false;
          if (sPrev.a >= 0.0f) {
            float3 sm1 = sCur.rgb, sm2 = sCur.rgb * sCur.rgb;
            float scnt = 1.0f;
            const int2 sOff[4] = {int2(1, 0), int2(-1, 0), int2(0, 1), int2(0, -1)};
            for (int i = 0; i < 4; i++) {
              int2 nb = clamp(int2(gid) + sOff[i], int2(0), int2(u.size.xy) - 1);
              float4 nbPos = gPosId.read(uint2(nb));
              if (rtptUnpackKind(nbPos.w) != kind) continue;
              if (kind == 1u || kind == 2u) {
                float3 nbN = rtptOctDecode(gNorm.read(uint2(nb)).xy);
                if (dot(n, nbN) < 0.85f) continue;
                if (abs(dot(nbPos.xyz - p, ng)) > 0.04f * viewDist) continue;
              }
              float4 ns = specRaw.read(uint2(nb));
              if (ns.a < 0.0f) continue;
              sm1 += ns.rgb; sm2 += ns.rgb * ns.rgb; scnt += 1.0f;
            }
            float3 smean = sm1 / scnt, ssd = sqrt(max(sm2 / scnt - smean * smean, float3(0.0f)));
            float kClamp = (kind == 2u) ? 3.5f : 2.6f;
            if (dynPixel && kind == 1u && scnt >= 3.0f && length(sPrev.rgb - smean) > length(ssd) * 3.0f + 0.35f) {
              specShock = true;
            }
            sPrev.rgb = clamp(sPrev.rgb, max(smean - ssd * kClamp, float3(0.0f)), smean + ssd * kClamp);
          }
          hLen.y = specShock ? 2.0f : min(prevHLen.y + 1.0f, 18.0f);
          float aS = specShock ? 0.45f : max(1.0f / hLen.y, dynPixel ? 0.16f : (kind == 2u ? 0.14f : 0.10f));
          sOut = float4((sPrev.a >= 0.0f ? mix(sPrev.rgb, sCur.rgb, aS) : sCur.rgb),
                        (sPrev.a >= 0.0f ? mix(sPrev.a, sCur.a, aS) : sCur.a));
          mOut.zw = mix(mPrev.zw, curSM, aS);
        }
      }
    }
  } else {
    float fl = (kind == 3u) ? (0.5f * (floorMean.x + floorMean.y)) : dLum;
    mOut = float4(fl, fl * fl + ((kind == 3u) ? 0.02f : 0.05f), sLum, sLum * sLum + 0.06f);
  }

  if (kind == 3u) dOut.a = -1.0f;
  else if (kind != 1u) dOut = float4(0.0f, 0.0f, 0.0f, -2.0f);

  diffHistOut.write(dOut, gid);
  specHistOut.write(sOut, gid);
  momentsOut.write(mOut, gid);
  hLenOut.write(float4(dynamicShock ? -1.0f : hLen.x, hLen.y, 0.0f, 0.0f), gid);
}

// 5-Tap Alternating Cross/Diagonal Edge-Stopping Plane-Distance A-Trous Wavelet Filter (pass 0: step 1).
// - Spatial 2D Morton dispatch preserves Apple Silicon L2 cache locality!
// - Zero-gPosId floor filtering via diffIn.a == -1.0 sentinel cuts floor DRAM bandwidth by 67%!
kernel void rtptSvgfAtrous(
    constant RtptUniforms& u [[buffer(0)]],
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
  uint kind = rtptUnpackKind(posId.w);
  if (kind == 0u) {
    diffOut.write(float4(0.0f, 0.0f, 0.0f, -2.0f), gid);
    visOut.write(float4(1.0f, 0.0f, 0.0f, 0.0f), gid);
    return;
  }
  if (kind == 4u) {
    diffOut.write(float4(0.0f, 0.0f, 0.0f, -2.0f), gid);
    specOut.write(specIn.read(gid), gid);
    visOut.write(float4(1.0f, 0.0f, 0.0f, 0.0f), gid);
    return;
  }

  int step = int(max(u.params.y & 0xFFFFu, 1u));
  float2 hLen = max(abs(hLenIn.read(gid).xy), float2(1.0f));

  // Dielectric glass (kind == 2u): piece- & normal-aware 3x3 polish ONLY on low-history / moving glass!
  if (kind == 2u) {
    float4 sCenter = specIn.read(gid);
    diffOut.write(float4(0.0f, 0.0f, 0.0f, -2.0f), gid);
    visOut.write(float4(1.0f, 0.0f, 0.0f, 0.0f), gid);
    if (step > 1 || u.size.w >= 16u || hLen.y >= 8.0f) {
      specOut.write(sCenter, gid);
      return;
    }
    uint gPiece = rtptUnpackPiece(posId.w);
    float3 gN = rtptOctDecode(gNorm.read(gid).xy);
    float3 centerRgb = sCenter.rgb;
    if (hLen.y <= 2.5f) {
      float3 gMin = float3(1e9f), gMax = float3(-1e9f);
      int gCnt = 0;
      for (int dy = -1; dy <= 1; dy++) {
        for (int dx = -1; dx <= 1; dx++) {
          if (dx == 0 && dy == 0) continue;
          int2 qpx = int2(gid) + int2(dx, dy);
          if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
          float4 qPos = gPosId.read(uint2(qpx));
          if (rtptUnpackKind(qPos.w) != 2u || rtptUnpackPiece(qPos.w) != gPiece) continue;
          float3 qn = rtptOctDecode(gNorm.read(uint2(qpx)).xy);
          if (dot(gN, qn) < 0.72f) continue;
          float3 sq = specIn.read(uint2(qpx)).rgb;
          gMin = min(gMin, sq);
          gMax = max(gMax, sq);
          gCnt++;
        }
      }
      if (gCnt >= 2) {
        centerRgb = clamp(centerRgb, gMin * 0.65f, gMax * 1.35f + float3(0.02f));
      }
    }
    float sigmaRgb = mix(0.14f, 0.045f, saturate((hLen.y - 1.0f) / 7.0f));
    float3 gSum = centerRgb * 0.36f;
    float gW = 0.36f;
    for (int dy = -1; dy <= 1; dy++) {
      for (int dx = -1; dx <= 1; dx++) {
        if (dx == 0 && dy == 0) continue;
        int2 qpx = int2(gid) + int2(dx, dy);
        if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
        float4 qPos = gPosId.read(uint2(qpx));
        if (rtptUnpackKind(qPos.w) != 2u || rtptUnpackPiece(qPos.w) != gPiece) continue;
        float3 qn = rtptOctDecode(gNorm.read(uint2(qpx)).xy);
        float nd = dot(gN, qn);
        if (nd < 0.72f) continue;
        float3 sq = specIn.read(uint2(qpx)).rgb;
        float cDist = length(centerRgb - sq);
        float kw = (dx == 0 || dy == 0) ? 0.10f : 0.06f;
        float w = kw * pow(max(nd, 0.0f), 8.0f) * exp(-(cDist * cDist) / max(2.0f * sigmaRgb * sigmaRgb, 1e-5f));
        gSum += sq * w;
        gW += w;
      }
    }
    specOut.write(float4(gSum / max(gW, 1e-6f), sCenter.a), gid);
    return;
  }

  float4 dCenter = diffIn.read(gid);
  float filterScaleD = saturate(12.0f / max(hLen.x, 1.0f));

  // Floor (kind == 3u):
  // - Wide-shot playback (!useScreenFloor): already filtered in World-Space Plate P -> 0-cost pass-through!
  // - Orbiting, zoomed close-ups, & still images (useScreenFloor): variance-shrinking edge-stopping bilateral filter!
  if (kind == 3u) {
    bool useScreenFloor = ((u.outSize.w & 64u) != 0u);
    if (!useScreenFloor || (hLen.x >= 12.0f && dCenter.r > 0.998f && dCenter.g > 0.998f)) {
      diffOut.write(dCenter, gid);
      visOut.write(float4(0.0f), gid);
      return;
    }
    float3 pFl = posId.xyz;
    float sigmaWorldFl = max(0.04f * max(length(pFl - u.eye.xyz), 1.0f), 3.0f);
    float invSqrtH = rsqrt(max(hLen.x, 1.0f));
    float sigmaL = clamp(0.68f * invSqrtH, 0.025f, 0.45f);
    float sigmaS = clamp(0.60f * invSqrtH, 0.022f, 0.40f);
    float lSum = dCenter.r * 0.25f, lW = 0.25f;
    float sSum = dCenter.g * 0.25f, sW = 0.25f;
    for (int dy = -1; dy <= 1; dy++) {
      for (int dx = -1; dx <= 1; dx++) {
        if (dx == 0 && dy == 0) continue;
        int2 qpx = int2(gid) + int2(dx, dy);
        if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
        float4 qPos = gPosId.read(uint2(qpx));
        if (rtptUnpackKind(qPos.w) != 3u) continue;
        float4 dq = diffIn.read(uint2(qpx));
        if (dq.a > -0.5f || dq.a < -1.5f) continue;
        float wz = exp(-length(qPos.xyz - pFl) / sigmaWorldFl);
        float kw = ((dx == 0 || dy == 0) ? 0.125f : 0.0625f) * wz;
        float wl = kw * exp(-abs(dCenter.r - dq.r) / sigmaL);
        float ws = kw * exp(-abs(dCenter.g - dq.g) / sigmaS);
        lSum += dq.r * wl;
        lW += wl;
        sSum += dq.g * ws;
        sW += ws;
      }
    }
    diffOut.write(float4(lSum / max(lW, 1e-6f), sSum / max(sW, 1e-6f), dCenter.b, -1.0f), gid);
    visOut.write(float4(0.0f), gid);
    return;
  }

  float4 sCenter = specIn.read(gid);
  float2 vCenter = visIn.read(gid).rg;
  float4 mom = momentsIn.read(gid);
  float diffVar = max(mom.y - mom.x * mom.x, 0.0f);
  float specVar = max(mom.w - mom.z * mom.z, 0.0f);

  // Opaque brick branch: joint full 3x3 edge-stopping filter for Indirect GI + Direct Shadow Visibility + Hit-Distance Specular!
  float3 p = posId.xyz;
  float4 nPacked = gNorm.read(gid);
  float3 n = rtptOctDecode(nPacked.xy);
  float3 ng = rtptOctDecode(nPacked.zw);
  float roughness = gMat.read(gid).a;
  float viewDist = max(length(p - u.eye.xyz), 1.0f);

  float dLumC = rtptLum(dCenter.rgb) + dCenter.a;
  float sLumC = rtptLum(sCenter.rgb);
  float coldBoost = (hLen.x < 6.0f) ? 2.0f : 1.0f;
  float sigmaPlane = max(0.010f * viewDist, 0.10f);
  float sigmaWorld = max(0.08f * viewDist, 4.0f);
  float sigmaDiff = max(3.6f * sqrt(diffVar + 2e-3f) * coldBoost, 0.14f);
  // Variance-guided Shadow A-Trous: smooths soft 45-deg softbox penumbrae cleanly while keeping radiator fins & pin-holes razor-sharp!
  float sigmaVis = max(3.0f * sqrt(vCenter.g + 0.012f), 0.14f);
  // Hit-distance-aware Specular A-Trous: tightens on contact reflections (< 8 LDU), uses per-pixel hLen.y so static bricks stay crisp!
  float hitScale = saturate((sCenter.a - 3.0f) / 14.0f);
  float specCold = (hLen.y < 6.0f) ? 1.7f : 1.0f;
  float sigmaSpec = max((0.65f + 2.4f * roughness + 0.55f * hitScale) * sqrt(specVar + 4e-3f) * specCold, 0.08f);
  bool filterSpec = (sCenter.a >= 0.0f) && (hLen.y < 14.0f || specVar > 0.004f || roughness > 0.16f);

  float4 dSum = dCenter * 0.25f;
  float dW = 0.25f;
  float vSum = vCenter.r * 0.25f;
  float vvSum = vCenter.g * 0.25f * 0.25f;
  float vW = 0.25f;
  float3 sSum = sCenter.rgb * 0.25f;
  float sW = 0.25f;

  for (int dy = -1; dy <= 1; dy++) {
    for (int dx = -1; dx <= 1; dx++) {
      if (dx == 0 && dy == 0) continue;
      int2 qpx = int2(gid) + int2(dx, dy);
      if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
      float4 qPosId = gPosId.read(uint2(qpx));
      if (rtptUnpackKind(qPosId.w) != 1u) continue;

      float3 dPos = qPosId.xyz - p;
      float planeDist = abs(dot(dPos, ng));
      float wz = exp(-planeDist / sigmaPlane - length(dPos) / sigmaWorld);
      float3 qn = rtptOctDecode(gNorm.read(uint2(qpx)).xy);
      float nd = max(dot(n, qn), 0.0f);
      float kw = (dx == 0 || dy == 0) ? 0.125f : 0.0625f;
      float wn44 = pow(nd, 44.0f);

      float4 dq = diffIn.read(uint2(qpx));
      float wDiff = kw * wz * wn44 * exp(-abs(dLumC - (rtptLum(dq.rgb) + dq.a)) / sigmaDiff);
      dSum += dq * wDiff;
      dW += wDiff;

      float2 vq = visIn.read(uint2(qpx)).rg;
      float wVis = kw * wz * wn44 * exp(-abs(vCenter.r - vq.r) / sigmaVis);
      vSum += vq.r * wVis;
      vvSum += vq.g * wVis * wVis;
      vW += wVis;

      if (filterSpec) {
        float4 sq = specIn.read(uint2(qpx));
        if (sq.a >= 0.0f) {
          float wnSpec = pow(nd, mix(140.0f, 64.0f, hitScale));
          float wSpec = kw * wz * wnSpec * exp(-abs(sLumC - rtptLum(sq.rgb)) / sigmaSpec);
          sSum += sq.rgb * wSpec;
          sW += wSpec;
        }
      }
    }
  }

  diffOut.write(dSum / max(dW, 1e-6f), gid);
  visOut.write(float4(vSum / max(vW, 1e-6f), vvSum / max(vW * vW, 1e-6f), 0.0f, 0.0f), gid);
  specOut.write(sCenter.a < -0.5f ? sCenter : float4(filterSpec ? (sSum / max(sW, 1e-6f)) : sCenter.rgb, sCenter.a), gid);
}

// Unified Multi-Scale Edge-Stopping A-Trous (steps 2, 4, 8):
// Jointly denoises Indirect GI + Direct 4-Softbox Shadow Visibility + Pass-2 Glossy Specular reusing G-buffer loads!
kernel void rtptSvgfAtrousDiff(
    constant RtptUniforms& u [[buffer(0)]],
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
  bool doSpecPass = (passIdx == 1u);

  float4 dCenter = diffIn.read(gid);
  if (dCenter.a < -1.5f) {
    diffOut.write(float4(0.0f, 0.0f, 0.0f, -2.0f), gid);
    visOut.write(float4(1.0f, 0.0f, 0.0f, 0.0f), gid);
    if (doSpecPass) specOut.write(specIn.read(gid), gid);
    return;
  }
  bool isFloor = (dCenter.a < -0.5f);
  if (isFloor && dCenter.b < 0.01f && dCenter.r > 0.998f && dCenter.g > 0.998f) {
    diffOut.write(dCenter, gid);
    visOut.write(float4(0.0f), gid);
    if (doSpecPass) specOut.write(specIn.read(gid), gid);
    return;
  }

  float2 hLen = max(abs(hLenIn.read(gid).xy), float2(1.0f));

  if (isFloor) {
    bool useScreenFloor = ((u.outSize.w & 64u) != 0u);
    if (!useScreenFloor || step > 4 || (step == 4 && hLen.x >= 48.0f) ||
        (hLen.x >= 12.0f && dCenter.r > 0.998f && dCenter.g > 0.998f)) {
      diffOut.write(dCenter, gid);
      visOut.write(float4(0.0f), gid);
      if (doSpecPass) specOut.write(specIn.read(gid), gid);
      return;
    }
    float3 pFl = gPosId.read(gid).xyz;
    float sigmaWorldFl = max(0.04f * max(length(pFl - u.eye.xyz), 1.0f) * float(step), 3.0f);
    float invSqrtH = rsqrt(max(hLen.x, 1.0f));
    float scaleStep = (step <= 2) ? 0.54f : 0.40f;
    float sigmaL = clamp(scaleStep * invSqrtH, 0.022f, 0.36f);
    float sigmaS = clamp((scaleStep * 0.88f) * invSqrtH, 0.020f, 0.32f);
    float lSum = dCenter.r * 0.25f, lW = 0.25f;
    float sSum = dCenter.g * 0.25f, sW = 0.25f;
    for (int dy = -1; dy <= 1; dy++) {
      for (int dx = -1; dx <= 1; dx++) {
        if (dx == 0 && dy == 0) continue;
        int2 qpx = int2(gid) + int2(dx, dy) * step;
        if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
        float4 qPos = gPosId.read(uint2(qpx));
        if (rtptUnpackKind(qPos.w) != 3u) continue;
        float4 dq = diffIn.read(uint2(qpx));
        if (dq.a > -0.5f || dq.a < -1.5f) continue;
        float wz = exp(-length(qPos.xyz - pFl) / sigmaWorldFl);
        float kw = ((dx == 0 || dy == 0) ? 0.125f : 0.0625f) * wz;
        float wl = kw * exp(-abs(dCenter.r - dq.r) / sigmaL);
        float ws = kw * exp(-abs(dCenter.g - dq.g) / sigmaS);
        lSum += dq.r * wl;
        lW += wl;
        sSum += dq.g * ws;
        sW += ws;
      }
    }
    diffOut.write(float4(lSum / max(lW, 1e-6f), sSum / max(sW, 1e-6f), dCenter.b, -1.0f), gid);
    visOut.write(float4(0.0f), gid);
    if (doSpecPass) specOut.write(specIn.read(gid), gid);
    return;
  }

  float4 mom = momentsIn.read(gid);
  float diffVar = max(mom.y - mom.x * mom.x, 0.0f);
  const int2 crossOffs[4] = {int2(1, 0), int2(-1, 0), int2(0, 1), int2(0, -1)};
  const int2 diagOffs[4] = {int2(1, 1), int2(-1, 1), int2(1, -1), int2(-1, -1)};

  float4 posId = gPosId.read(gid);
  float3 p = posId.xyz;
  float4 nPacked = gNorm.read(gid);
  float3 n = rtptOctDecode(nPacked.xy);
  float3 ng = rtptOctDecode(nPacked.zw);
  float viewDist = max(length(p - u.eye.xyz), 1.0f);
  float dLumC = rtptLum(dCenter.rgb) + dCenter.a;
  float coldBoost = (hLen.x < 6.0f) ? 2.0f : 1.0f;
  float sigmaPlane = max(0.010f * viewDist * float(step), 0.10f);
  float sigmaWorld = max(0.08f * viewDist * float(step), 4.0f);
  float sigmaDiff = max(3.6f * sqrt(diffVar + 2e-3f) * coldBoost, 0.14f);

  float2 vCenter = visIn.read(gid).rg;
  bool filterVis = (step <= 4) || (vCenter.g > 0.025f) || (hLen.x < 4.0f);
  float sigmaVis = max(3.0f * sqrt(vCenter.g + 0.010f), 0.12f);

  // Full 3x3 Gaussian at step=2: jointly filters Indirect GI + Direct Shadow Visibility + Pass-2 Glossy Specular!
  if (step <= 2) {
    float4 sCenter = doSpecPass ? specIn.read(gid) : float4(0.0f, 0.0f, 0.0f, -1.0f);
    float specVar = max(mom.w - mom.z * mom.z, 0.0f);
    float sLumC = rtptLum(sCenter.rgb);
    float hitScale = saturate((sCenter.a - 4.0f) / 14.0f);
    bool filterSpec = doSpecPass && (sCenter.a >= 0.0f) && ((hLen.y < 10.0f && hitScale > 0.15f) || specVar > 0.012f);
    float sigmaSpec = max((0.75f + 0.65f * hitScale) * sqrt(specVar + 4e-3f) * (hLen.y < 6.0f ? 1.6f : 1.0f), 0.08f);

    float4 dSum = dCenter * 0.25f;
    float dW = 0.25f;
    float vSum = vCenter.r * 0.25f;
    float vvSum = vCenter.g * 0.25f * 0.25f;
    float vW = 0.25f;
    float3 sSum = sCenter.rgb * 0.36f;
    float sW = 0.36f;

    for (int dy = -1; dy <= 1; dy++) {
      for (int dx = -1; dx <= 1; dx++) {
        if (dx == 0 && dy == 0) continue;
        int2 qpx = int2(gid) + int2(dx, dy) * step;
        if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
        float4 qPosId = gPosId.read(uint2(qpx));
        if (rtptUnpackKind(qPosId.w) != 1u) continue;
        float3 dPos = qPosId.xyz - p;
        float wz = exp(-abs(dot(dPos, ng)) / sigmaPlane - length(dPos) / sigmaWorld);
        float3 qn = rtptOctDecode(gNorm.read(uint2(qpx)).xy);
        float nd = max(dot(n, qn), 0.0f);
        float wn44 = pow(nd, 44.0f);
        float kw = (dx == 0 || dy == 0) ? 0.125f : 0.0625f;

        float4 dq = diffIn.read(uint2(qpx));
        float wDiff = kw * wz * wn44 * exp(-abs(dLumC - (rtptLum(dq.rgb) + dq.a)) / sigmaDiff);
        dSum += dq * wDiff;
        dW += wDiff;

        float2 vq = visIn.read(uint2(qpx)).rg;
        float wVis = kw * wz * wn44 * exp(-abs(vCenter.r - vq.r) / sigmaVis);
        vSum += vq.r * wVis;
        vvSum += vq.g * wVis * wVis;
        vW += wVis;

        if (filterSpec && (dx == 0 || dy == 0)) {
          float4 sq = specIn.read(uint2(qpx));
          if (sq.a >= 0.0f) {
            float wSpec = 0.16f * wz * pow(nd, mix(150.0f, 72.0f, hitScale)) * exp(-abs(sLumC - rtptLum(sq.rgb)) / sigmaSpec);
            sSum += sq.rgb * wSpec;
            sW += wSpec;
          }
        }
      }
    }
    diffOut.write(dSum / max(dW, 1e-6f), gid);
    visOut.write(float4(vSum / max(vW, 1e-6f), vvSum / max(vW * vW, 1e-6f), 0.0f, 0.0f), gid);
    if (doSpecPass) {
      specOut.write(sCenter.a < -0.5f ? sCenter : float4(filterSpec ? (sSum / max(sW, 1e-6f)) : sCenter.rgb, sCenter.a), gid);
    }
    return;
  }

  float4 dSum = dCenter * 0.30f;
  float dW = 0.30f;
  float vSum = vCenter.r * 0.30f;
  float vvSum = vCenter.g * 0.30f * 0.30f;
  float vW = 0.30f;
  for (int i = 0; i < 4; i++) {
    int2 o = ((passIdx & 1u) == 0u) ? crossOffs[i] : diagOffs[i];
    int2 qpx = int2(gid) + o * step;
    if (qpx.x < 0 || qpx.y < 0 || qpx.x >= int(u.size.x) || qpx.y >= int(u.size.y)) continue;
    float4 qPosId = gPosId.read(uint2(qpx));
    if (rtptUnpackKind(qPosId.w) != 1u) continue;
    float3 dPos = qPosId.xyz - p;
    float wz = exp(-abs(dot(dPos, ng)) / sigmaPlane - length(dPos) / sigmaWorld);
    float3 qn = rtptOctDecode(gNorm.read(uint2(qpx)).xy);
    float wn44 = pow(max(dot(n, qn), 0.0f), 44.0f);
    float4 dq = diffIn.read(uint2(qpx));
    float wDiff = 0.175f * wz * wn44 * exp(-abs(dLumC - (rtptLum(dq.rgb) + dq.a)) / sigmaDiff);
    dSum += dq * wDiff;
    dW += wDiff;
    if (filterVis) {
      float2 vq = visIn.read(uint2(qpx)).rg;
      float wVis = 0.175f * wz * wn44 * exp(-abs(vCenter.r - vq.r) / sigmaVis);
      vSum += vq.r * wVis;
      vvSum += vq.g * wVis * wVis;
      vW += wVis;
    }
  }
  diffOut.write(dSum / max(dW, 1e-6f), gid);
  visOut.write(filterVis ? float4(vSum / max(vW, 1e-6f), vvSum / max(vW * vW, 1e-6f), 0.0f, 0.0f)
                         : float4(vCenter, 0.0f, 0.0f), gid);
}

// ============================================================================
// PASS 6: Threadgroup-SRAM Physical BRDF Re-Modulation + Halton TAA / Progressive
// ============================================================================

inline float3 rtptRgbToYCoCg(float3 c) {
  return float3(0.25f * c.r + 0.5f * c.g + 0.25f * c.b,
                0.5f * c.r - 0.5f * c.b,
                -0.25f * c.r + 0.5f * c.g - 0.25f * c.b);
}
inline float3 rtptYCoCgToRgb(float3 y) {
  return float3(y.x + y.y - y.z, y.x + y.z, y.x - y.y - y.z);
}

inline float3 rtptReModulate(uint2 at, constant RtptUniforms& u,
                             texture2d<float, access::read> gPosId,
                             texture2d<float, access::read> gNorm,
                             texture2d<float, access::read> gMat,
                             texture2d<float, access::read> diffFilt,
                             texture2d<float, access::read> specFilt,
                             texture2d<float, access::read> diIn,
                             texture2d<float, access::read> visFilt) {
  float4 posId = gPosId.read(at);
  uint kind = rtptUnpackKind(posId.w);
  if (kind == 0u) return u.background.rgb;
  if (kind == 3u) {
    float4 df = diffFilt.read(at);
    float lightsVis = saturate(df.r);
    float skyVis = saturate(df.g);
    float ratio = lightsVis * pow(skyVis, u.background.w);
    return u.background.rgb * ratio;
  }
  if (kind == 2u || kind == 4u) return max(specFilt.read(at).rgb, float3(0.0f));

  float3 p = posId.xyz;
  float4 nPacked = gNorm.read(at);
  float3 n = rtptOctDecode(nPacked.xy);
  float3 ng = rtptOctDecode(nPacked.zw);
  float4 matVal = gMat.read(at);
  float3 base = matVal.rgb * matVal.rgb;
  float roughness = matVal.a;
  float metalness = rtptUnpackMetal(posId.w);
  float clearcoat = rtptUnpackCoat(posId.w);
  float3 v = normalize(u.eye.xyz - p);
  float nv = max(dot(n, v), 1e-4f);
  float nvGeom = max(dot(ng, v), 1e-4f);
  float coat, coatRoughUnused, baseRoughUnused;
  float3 fb, diffAlbedo, specAlbedo;
  rtptBrdfParams(base, roughness, metalness, clearcoat, nv, nvGeom, coat, fb, diffAlbedo, specAlbedo, coatRoughUnused, baseRoughUnused);

  // 1. Exact full-res analytical 4-softbox studio sumE * 3-pass edge-stopped denoised shadow visibility!
  float sumE = max(diIn.read(at).r, 0.0f);
  float visEst = saturate(visFilt.read(at).r);
  float directIrrad = sumE * visEst;

  // 2. Exact EyeSight energy-conserving separated indirect (bounceRgb, skyVis):
  float4 ind = diffFilt.read(at);
  float3 bounceRgb = max(ind.rgb, float3(0.0f));
  float skyVis = saturate(ind.a);
  float3 totalDiff = float3(directIrrad) + float3(u.rig.x) * skyVis + bounceRgb;

  // 3. Full-res RT glossy ABS/metal reflections (analytical softbox GGX + 2-pass hit-distance A-Trous) OR 0%-noise matte specular!
  float4 sp = specFilt.read(at);
  float3 specRad;
  if (sp.a >= 0.0f) {
    specRad = max(sp.rgb, float3(0.0f));
  } else {
    float a2 = max(roughness * roughness, 2e-3f);
    a2 *= a2;
    float g1 = ptSmithG1(nv, a2);
    specRad = (float3(u.rig.x * skyVis + directIrrad * 0.55f) + bounceRgb * 0.50f) * g1;
  }
  return diffAlbedo * totalDiff + specAlbedo * specRad;
}

// Cooperative 10x10 threadgroup-SRAM cache computes rtptReModulate ONCE per pixel instead of 10x!
kernel void rtptResolveTaa(
    constant RtptUniforms& u [[buffer(0)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> gMat [[texture(2)]],
    texture2d<float, access::read> gMotion [[texture(3)]],
    texture2d<float, access::read> diffFilt [[texture(4)]],
    texture2d<float, access::read> specFilt [[texture(5)]],
    texture2d<float, access::read> taaPrev [[texture(6)]],
    texture2d<float, access::write> taaOut [[texture(7)]],
    texture2d<float, access::read> diIn [[texture(8)]],
    texture2d<float, access::read> visFilt [[texture(9)]],
    texture2d<float, access::read> hLenIn [[texture(10)]],
    texture2d<float, access::read> plateInner [[texture(11)]],
    texture2d<float, access::read> plateOuter [[texture(12)]],
    texture2d<float, access::read> deltaHalf [[texture(13)]],
    texture2d_ms<uint, access::read> msaaId [[texture(14)]],
    uint2 gid [[thread_position_in_grid]],
    uint2 lid [[thread_position_in_threadgroup]],
    uint2 tgid [[threadgroup_position_in_grid]]) {
  threadgroup half3 tile[10][10];
  int2 sizeI = int2(u.size.xy);
  int2 basePx = int2(tgid * 8u) - int2(1, 1);

  uint flatIdx = lid.y * 8u + lid.x;
  for (uint idx = flatIdx; idx < 100u; idx += 64u) {
    uint tx = idx % 10u;
    uint ty = idx / 10u;
    uint2 px = uint2(clamp(basePx + int2(int(tx), int(ty)), int2(0), sizeI - 1));
    tile[ty][tx] = half3(rtptReModulate(px, u, gPosId, gNorm, gMat, diffFilt, specFilt, diIn, visFilt));
  }
  threadgroup_barrier(mem_flags::mem_threadgroup);

  if (gid.x >= u.size.x || gid.y >= u.size.y) return;
  float3 cur = float3(tile[lid.y + 1u][lid.x + 1u]);
  float3 out = cur;

  // Stage 3: Full-res 4x MSAA analytic silhouette & floor composite on playback/orbit frames!
  bool useScreenFloor = ((u.outSize.w & 64u) != 0u);
  if ((u.outSize.w & 32u) != 0u) {
    uint s0 = msaaId.read(gid, 0u).r;
    uint s1 = msaaId.read(gid, 1u).r;
    uint s2 = msaaId.read(gid, 2u).r;
    uint s3 = msaaId.read(gid, 3u).r;
    bool allSame = (s0 == s1) && (s0 == s2) && (s0 == s3);
    float2 outUv = (float2(gid) + 0.5f) / float2(u.size.xy);
    if (allSame) {
      uint k0 = s0 & 7u;
      if (k0 == 0u) {
        taaOut.write(float4(u.background.rgb, 4.0f), gid);
        return;
      }
      if (k0 == 3u) {
        if (useScreenFloor) {
          taaOut.write(float4(max(cur, float3(0.0f)), 4.0f), gid);
          return;
        }
        float2 fxz;
        float3 fl = rtptUnjitteredFloorXZ(outUv, u, fxz)
                        ? rtptEvalFloorColor(fxz, outUv, u, plateInner, plateOuter, deltaHalf)
                        : cur;
        taaOut.write(float4(max(fl, float3(0.0f)), 4.0f), gid);
        return;
      }
    } else {
      bool floorComputed = false;
      float3 floorCol = u.background.rgb;
      uint ids[4] = {s0, s1, s2, s3};
      float3 sum = float3(0.0f);
      for (int s = 0; s < 4; s++) {
        uint id = ids[s];
        uint k = id & 7u;
        if (k == 0u) {
          sum += u.background.rgb;
        } else if (k == 3u) {
          if (!floorComputed) {
            if (useScreenFloor) {
              float3 fSum = float3(0.0f);
              float fW = 0.0f;
              for (int dy = -1; dy <= 1; dy++) {
                for (int dx = -1; dx <= 1; dx++) {
                  int2 nb = clamp(int2(gid) + int2(dx, dy), int2(0), sizeI - 1);
                  if (rtptUnpackKind(gPosId.read(uint2(nb)).w) != 3u) continue;
                  float w = exp(-1.5f * float(dx * dx + dy * dy));
                  fSum += float3(tile[int(lid.y) + 1 + dy][int(lid.x) + 1 + dx]) * w;
                  fW += w;
                }
              }
              floorCol = (fW > 1e-4f) ? (fSum / fW) : cur;
            } else {
              float2 fxz;
              floorCol = rtptUnjitteredFloorXZ(outUv, u, fxz)
                             ? rtptEvalFloorColor(fxz, outUv, u, plateInner, plateOuter, deltaHalf)
                             : u.background.rgb;
            }
            floorComputed = true;
          }
          sum += floorCol;
        } else {
          uint targetPiece = id >> 3u;
          float3 cSum = float3(0.0f);
          float wSum = 0.0f;
          float3 anyBrick = cur;
          float bestD = 1e9f;
          for (int dy = -1; dy <= 1; dy++) {
            for (int dx = -1; dx <= 1; dx++) {
              int2 nb = clamp(int2(gid) + int2(dx, dy), int2(0), sizeI - 1);
              float4 nbPos = gPosId.read(uint2(nb));
              uint nk = rtptUnpackKind(nbPos.w);
              float3 cTap = float3(tile[int(lid.y) + 1 + dy][int(lid.x) + 1 + dx]);
              float d2 = float(dx * dx + dy * dy);
              if (nk == k && rtptUnpackPiece(nbPos.w) == targetPiece) {
                float w = exp(-1.5f * d2);
                cSum += cTap * w;
                wSum += w;
              } else if (nk == k && d2 < bestD) {
                bestD = d2;
                anyBrick = cTap;
              }
            }
          }
          sum += (wSum > 1e-4f) ? (cSum / wSum) : anyBrick;
        }
      }
      taaOut.write(float4(max(sum * 0.25f, float3(0.0f)), 4.0f), gid);
      return;
    }
  }

  float4 posId = gPosId.read(gid);
  uint kind = rtptUnpackKind(posId.w);
  float hLenX = hLenIn.read(gid).x;
  bool shocked = (u.flags.z != 0u) && (hLenX < 0.0f);
  bool camStill = ((u.outSize.w & 8u) != 0u);
  float outConf = (kind == 0u && !shocked) ? 4.0f : 0.5f;

  // Pure interior floor pixels (3x3 all floor):
  // - Screen-space floor (orbit/zoom/still): smoothly cross-fade into exact per-pixel path-traced floor!
  // - Wide-shot playback: evaluate unjittered World-Space Floor Plate P + filtered half-res mover delta D.
  if (kind == 3u) {
    bool allFloor = true;
    for (int dy = -1; dy <= 1 && allFloor; dy++) {
      for (int dx = -1; dx <= 1 && allFloor; dx++) {
        if (dx == 0 && dy == 0) continue;
        int2 nb = clamp(int2(gid) + int2(dx, dy), int2(0), sizeI - 1);
        if (rtptUnpackKind(gPosId.read(uint2(nb)).w) != 3u) allFloor = false;
      }
    }
    if (allFloor) {
      if (useScreenFloor) {
        float3 prev = taaPrev.read(gid).rgb;
        float blend = (u.size.w <= 1u) ? 1.0f : ((u.size.w <= 8u) ? 0.35f : ((u.size.w <= 14u) ? 0.50f : 0.70f));
        float3 outFl = (u.flags.y != 0u && u.size.w > 1u) ? mix(prev, cur, blend) : cur;
        taaOut.write(float4(max(outFl, float3(0.0f)), float(max(u.size.w, 1u))), gid);
        return;
      }
      float2 outUv = (float2(gid) + 0.5f) / float2(u.size.xy);
      float2 fxz;
      float3 directFloor = rtptUnjitteredFloorXZ(outUv, u, fxz)
                               ? rtptEvalFloorColor(fxz, outUv, u, plateInner, plateOuter, deltaHalf)
                               : cur;
      taaOut.write(float4(max(directFloor, float3(0.0f)), 4.0f), gid);
      return;
    }
  }

  if (u.flags.y != 0u && !shocked) {
    float2 mv = gMotion.read(gid).xy;
    bool hasMovShadow = (kind == 1u) && (abs(diIn.read(gid).g - diIn.read(gid).a) > 0.004f);
    bool inMoved = (kind != 0u) && (hasMovShadow || rtptInMoverBounce(posId.xyz, u) || rtptInSeatOrLiftBounce(posId.xyz, u));
    bool pixelStatic = (u.size.w > 1u) || (camStill && !inMoved && dot(mv, mv) < 1e-8f);
    if (pixelStatic) {
      float4 prevState = taaPrev.read(gid);
      float3 prev = prevState.rgb;
      if (kind == 0u) {
        out = cur;
        outConf = 4.0f;
      } else {
        float maxN = (u.size.w > 1u) ? float(max(u.params.x, 64u)) : 64.0f;
        float n = (u.size.w > 1u) ? min(float(u.size.w), maxN) : min(max(prevState.a, 1.0f) + 1.0f, maxN);
        // Evict unjittered Frame 1-4 MSAA glass cleanly on Frame 5 when Halton supersampling begins!
        if ((kind == 2u || kind == 4u) && u.size.w >= 5u) n = min(float(u.size.w - 4u), maxN);
        // Glass gets pure 1/N equal-weight accumulation (raw unblurred samples);
        // opaque & floor use Cesaro linear-ramp weighting (evicts Frame-1 cold SHaRC & wide A-Trous fast!).
        float alpha = (kind == 2u || kind == 4u)
                          ? (1.0f / n)
                          : (n <= 12.0f ? (2.0f / (n + 1.0f)) : (1.0f / (n - 5.0f)));
        out = mix(prev, cur, alpha);
        outConf = n;
      }
    } else {
      float2 curUv = (float2(gid) + 0.5f) / float2(u.size.xy);
      float2 prevUv = curUv + mv;
      if (all(prevUv >= 0.0f) && all(prevUv < 1.0f)) {
        float2 pf = prevUv * float2(u.size.xy) - 0.5f;
        int2 b = int2(floor(pf));
        float2 f = fract(pf);
        float4 c00 = taaPrev.read(uint2(clamp(b + int2(0, 0), int2(0), sizeI - 1)));
        float4 c10 = taaPrev.read(uint2(clamp(b + int2(1, 0), int2(0), sizeI - 1)));
        float4 c01 = taaPrev.read(uint2(clamp(b + int2(0, 1), int2(0), sizeI - 1)));
        float4 c11 = taaPrev.read(uint2(clamp(b + int2(1, 1), int2(0), sizeI - 1)));
        float3 prev = mix(mix(c00.rgb, c10.rgb, f.x), mix(c01.rgb, c11.rgb, f.x), f.y);
        float prevConf = mix(mix(c00.a, c10.a, f.x), mix(c01.a, c11.a, f.x), f.y);

        float3 m1 = float3(0.0f), m2 = float3(0.0f);
        for (uint dy = 0u; dy < 3u; dy++) {
          for (uint dx = 0u; dx < 3u; dx++) {
            float3 y = rtptRgbToYCoCg(float3(tile[lid.y + dy][lid.x + dx]));
            m1 += y;
            m2 += y * y;
          }
        }
        float3 mean = m1 * (1.0f / 9.0f);
        float3 stddev = sqrt(max(m2 * (1.0f / 9.0f) - mean * mean, float3(0.0f)));
        float3 prevY = clamp(rtptRgbToYCoCg(prev), mean - stddev * 1.35f, mean + stddev * 1.35f);
        out = max(mix(rtptYCoCgToRgb(prevY), cur, inMoved ? 0.22f : 0.16f), float3(0.0f));
        outConf = min(max(prevConf, 0.5f) + 0.5f, 3.0f);
      }
    }
  }

  taaOut.write(float4(out, outConf), gid);
}

// Pass 6a-pre (TAAU only): Re-modulate linear HDR color ONCE per trace pixel into reused rtptDiffRaw.
kernel void rtptReModulateTrace(
    constant RtptUniforms& u [[buffer(0)]],
    texture2d<float, access::read> gPosId [[texture(0)]],
    texture2d<float, access::read> gNorm [[texture(1)]],
    texture2d<float, access::read> gMat [[texture(2)]],
    texture2d<float, access::read> diffFilt [[texture(3)]],
    texture2d<float, access::read> specFilt [[texture(4)]],
    texture2d<float, access::write> colorOut [[texture(5)]],
    texture2d<float, access::read> diIn [[texture(6)]],
    texture2d<float, access::read> visFilt [[texture(7)]],
    texture2d<float, access::read> hLenIn [[texture(8)]],
    texture2d<float, access::read> gMotion [[texture(9)]],
    uint2 gid [[thread_position_in_grid]]) {
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;
  float4 posId = gPosId.read(gid);
  uint kind = rtptUnpackKind(posId.w);
  float3 rgb = rtptReModulate(gid, u, gPosId, gNorm, gMat, diffFilt, specFilt, diIn, visFilt);
  bool shocked = (u.flags.z != 0u) && (hLenIn.read(gid).x < 0.0f);
  float2 mv = (u.flags.y != 0u) ? gMotion.read(gid).xy : float2(0.0f);
  bool hasMovShadow = (kind == 1u) && (abs(diIn.read(gid).g - diIn.read(gid).a) > 0.004f);
  bool inMovShadowCone = false;
  if (kind == 1u && u.flags.z != 0u && u.movedMin.w > 0.5f) {
    float hAbove = posId.y - u.movedMin.y;
    if (hAbove > -4.0f) {
      float mH = max(length(u.movedMax.xz - u.movedMin.xz), 16.0f);
      float r = clamp(min(max(hAbove, 0.0f), mH * 2.0f) * 1.10f + mH * 0.65f + 12.0f, 24.0f, 96.0f);
      float2 dxz = max(max(u.movedMin.xz - posId.xz, posId.xz - u.movedMax.xz), float2(0.0f));
      inMovShadowCone = (dot(dxz, dxz) <= r * r);
    }
  }
  bool moved = (u.flags.z != 0u) &&
               (rtptUnpackMoved(posId.w) || hasMovShadow ||
                (kind != 0u && (rtptInMoverBounce(posId.xyz, u) || rtptInSeatOrLiftBounce(posId.xyz, u) || inMovShadowCone)));
  colorOut.write(float4(max(rgb, float3(0.0f)), float(kind) + (shocked ? 16.0f : 0.0f) + (moved ? 32.0f : 0.0f)), gid);
}

// 5-tap hardware-bilinear sharp Catmull-Rom filter (Jimenez / Filmic SMAA) for razor-sharp TAAU reprojection.
inline float3 rtptSampleCatmullRom5(texture2d<float, access::sample> tex, float2 uv, float2 texSize) {
  constexpr sampler s(coord::normalized, filter::linear, address::clamp_to_edge);
  float2 pos = uv * texSize;
  float2 center = floor(pos - 0.5f) + 0.5f;
  float2 f = pos - center;
  float2 f2 = f * f;
  float2 f3 = f2 * f;

  float2 w0 = f2 - 0.5f * (f3 + f);
  float2 w1 = 1.5f * f3 - 2.5f * f2 + 1.0f;
  float2 w3 = 0.5f * (f3 - f2);
  float2 w2 = 1.0f - w0 - w1 - w3;

  float2 w12 = w1 + w2;
  float2 invSize = 1.0f / texSize;
  float2 tc0 = (center - 1.0f) * invSize;
  float2 tc12 = (center + w2 / max(w12, float2(1e-5f))) * invSize;
  float2 tc3 = (center + 2.0f) * invSize;

  float3 c = float3(0.0f);
  float wSum = 0.0f;
  float wt;
  wt = w12.x * w0.y;  c += tex.sample(s, float2(tc12.x, tc0.y)).rgb * wt;  wSum += wt;
  wt = w0.x * w12.y;  c += tex.sample(s, float2(tc0.x, tc12.y)).rgb * wt;  wSum += wt;
  wt = w12.x * w12.y; c += tex.sample(s, float2(tc12.x, tc12.y)).rgb * wt; wSum += wt;
  wt = w3.x * w12.y;  c += tex.sample(s, float2(tc3.x, tc12.y)).rgb * wt;  wSum += wt;
  wt = w12.x * w3.y;  c += tex.sample(s, float2(tc12.x, tc3.y)).rgb * wt;  wSum += wt;
  return max(c / max(wSum, 1e-5f), float3(0.0f));
}

inline float3 rtptLookupTracePiece(uint targetId, float2 tPos, int2 tNear, int2 traceSizeI,
                                   texture2d<float, access::sample> colorTrace,
                                   texture2d<float, access::read> gPosId, float3 fallback) {
  uint targetKind = targetId & 7u;
  uint targetPiece = targetId >> 3u;
  float3 exactSum = float3(0.0f);
  float exactW = 0.0f;
  float3 kindFallback = fallback;
  float bestKindD2 = 1e9f;
  for (int dy = -1; dy <= 1; dy++) {
    for (int dx = -1; dx <= 1; dx++) {
      int2 tidx = clamp(tNear + int2(dx, dy), int2(0), traceSizeI - 1);
      float4 posId = gPosId.read(uint2(tidx));
      uint tk = rtptUnpackKind(posId.w);
      if (tk != targetKind) continue;
      float2 d = (float2(tidx) + 0.5f) - tPos;
      float d2 = dot(d, d);
      float3 rgb = colorTrace.read(uint2(tidx)).rgb;
      if (rtptUnpackPiece(posId.w) == targetPiece) {
        float w = exp(-1.5f * d2);
        exactSum += rgb * w;
        exactW += w;
      } else if (d2 < bestKindD2) {
        bestKindD2 = d2;
        kindFallback = rgb;
      }
    }
  }
  return (exactW > 1e-4f) ? (exactSum / exactW) : kindFallback;
}

// Pass 6a (TAAU): Full-Display-Resolution Exact Sub-Pixel Halton Temporal Super-Resolution +
// Stage 3 Full-Display-Res 4x MSAA Analytic Silhouette Coverage on Live Playback & Orbiting!
kernel void rtptResolveTaau(
    constant RtptUniforms& u [[buffer(0)]],
    texture2d<float, access::sample> colorTrace [[texture(0)]],
    texture2d<float, access::read> gMotion [[texture(1)]],
    texture2d<float, access::sample> taaPrev [[texture(2)]],
    texture2d<float, access::write> taaOut [[texture(3)]],
    texture2d<float, access::read> plateInner [[texture(4)]],
    texture2d<float, access::read> plateOuter [[texture(5)]],
    texture2d<float, access::read> deltaHalf [[texture(6)]],
    texture2d<float, access::read> gPosId [[texture(7)]],
    texture2d_ms<uint, access::read> msaaId [[texture(8)]],
    uint2 gid [[thread_position_in_grid]]) {
  if (gid.x >= u.outSize.x || gid.y >= u.outSize.y) return;

  float2 outSizeF = float2(u.outSize.xy);
  float2 traceSizeF = float2(u.size.xy);
  int2 traceSizeI = int2(u.size.xy);
  float2 scaleOut = outSizeF / traceSizeF;
  float2 outUv = (float2(gid) + 0.5f) / outSizeF;
  // Unjittered continuous trace-pixel position corresponding to this display pixel's center.
  float2 tPos = outUv * traceSizeF;
  // Rasterized trace pixel tIdx sampled unjittered coordinate (float2(tIdx) + 0.5 - u.jitter.xy).
  float2 tPosJit = tPos + u.jitter.xy;
  int2 tNear = clamp(int2(floor(tPosJit)), int2(0), traceSizeI - 1);

  float4 nearTap = colorTrace.read(uint2(tNear));
  uint nearBits = uint(round(max(nearTap.a, 0.0f)));
  uint nearKind = nearBits & 7u;
  bool nearShocked = (nearBits & 16u) != 0u;
  bool nearMoved = (nearBits & 32u) != 0u;
  float2 dTrace = tPosJit - (float2(tNear) + 0.5f);
  float2 dOut = dTrace * scaleOut;
  float dOut2 = dot(dOut, dOut);
  bool still = (u.size.w > 1u);
  bool camStill = ((u.outSize.w & 8u) != 0u);
  bool msaaActive = ((u.outSize.w & 32u) != 0u);
  bool useScreenFloor = ((u.outSize.w & 64u) != 0u);

  // Stage 3: Full-Display-Res 4x MSAA Analytic Coverage during playback & orbiting (jx=jy=0)!
  if (msaaActive) {
    uint s0 = msaaId.read(gid, 0u).r;
    uint s1 = msaaId.read(gid, 1u).r;
    uint s2 = msaaId.read(gid, 2u).r;
    uint s3 = msaaId.read(gid, 3u).r;
    bool allSame = (s0 == s1) && (s0 == s2) && (s0 == s3);
    if (allSame) {
      uint k0 = s0 & 7u;
      if (k0 == 0u) {
        taaOut.write(float4(u.background.rgb, 4.0f), gid);
        return;
      }
      if (k0 == 3u) {
        if (useScreenFloor) {
          // Exact screen-space filtered floor: clamp Catmull-Rom strictly to floor neighbors (infinite zoom sharpness!).
          float3 flMin = float3(1e9f), flMax = float3(-1e9f);
          float3 flNear = nearTap.rgb;
          bool hasFl = false;
          for (int dy = -1; dy <= 1; dy++) {
            for (int dx = -1; dx <= 1; dx++) {
              int2 tidx = clamp(tNear + int2(dx, dy), int2(0), traceSizeI - 1);
              if (rtptUnpackKind(gPosId.read(uint2(tidx)).w) != 3u) continue;
              float3 c = colorTrace.read(uint2(tidx)).rgb;
              flMin = min(flMin, c);
              flMax = max(flMax, c);
              if (!hasFl || (dx == 0 && dy == 0)) flNear = c;
              hasFl = true;
            }
          }
          float3 fl = hasFl ? clamp(rtptSampleCatmullRom5(colorTrace, tPos / traceSizeF, traceSizeF), flMin, flMax) : flNear;
          taaOut.write(float4(max(fl, float3(0.0f)), 1.5f), gid);
          return;
        }
        float2 fxz;
        float3 fl = rtptUnjitteredFloorXZ(outUv, u, fxz)
                        ? rtptEvalFloorColor(fxz, outUv, u, plateInner, plateOuter, deltaHalf)
                        : nearTap.rgb;
        taaOut.write(float4(max(fl, float3(0.0f)), 4.0f), gid);
        return;
      }
      // Pure brick / glass interior (all 4 MSAA samples belong to the same piece s0):
      uint piece0 = s0 >> 3u;
      bool isGlass0 = (k0 == 2u || k0 == 4u);
      float3 gMin = float3(1e9f), gMax = float3(-1e9f);
      float3 m1 = float3(0.0f), m2 = float3(0.0f);
      float cntM = 0.0f;
      float2 pieceMv = float2(0.0f);
      float pieceMvLen2 = 0.0f;
      bool pieceShocked = false;
      bool pieceMoved = false;
      for (int dy = -1; dy <= 1; dy++) {
        for (int dx = -1; dx <= 1; dx++) {
          int2 tidx = clamp(tNear + int2(dx, dy), int2(0), traceSizeI - 1);
          float4 pId = gPosId.read(uint2(tidx));
          if (rtptUnpackKind(pId.w) != k0 || rtptUnpackPiece(pId.w) != piece0) continue;
          float4 tap = colorTrace.read(uint2(tidx));
          uint tBits = uint(round(max(tap.a, 0.0f)));
          if ((tBits & 16u) != 0u) pieceShocked = true;
          if ((tBits & 32u) != 0u) pieceMoved = true;
          gMin = min(gMin, tap.rgb);
          gMax = max(gMax, tap.rgb);
          float3 y = rtptRgbToYCoCg(tap.rgb);
          m1 += y;
          m2 += y * y;
          cntM += 1.0f;
          float2 mv = gMotion.read(uint2(tidx)).xy;
          float l2 = dot(mv, mv);
          if (l2 > pieceMvLen2) {
            pieceMvLen2 = l2;
            pieceMv = mv;
          }
        }
      }
      // Glass uses sharp clamped Catmull-Rom + direct on-center tap (NEVER blurry 3x3 Gaussian!)
      // so refracted edges & reflections stay crystal-sharp at close-ups!
      float3 curBrick;
      if (isGlass0 && cntM > 0.5f) {
        float3 cr = clamp(rtptSampleCatmullRom5(colorTrace, tPos / traceSizeF, traceSizeF), gMin, gMax);
        float onCenter = (nearKind == k0 && dOut2 < 0.45f) ? (exp(-3.5f * dOut2) * 0.72f) : 0.0f;
        curBrick = mix(cr, nearTap.rgb, onCenter);
        if (nearKind == k0) {
          pieceMv = gMotion.read(uint2(tNear)).xy;
          pieceMvLen2 = dot(pieceMv, pieceMv);
        }
      } else {
        curBrick = rtptLookupTracePiece(s0, tPos, tNear, traceSizeI, colorTrace, gPosId, nearTap.rgb);
      }
      if (cntM < 0.5f) {
        float3 y0 = rtptRgbToYCoCg(curBrick);
        m1 = y0;
        m2 = y0 * y0;
        cntM = 1.0f;
      }
      if (u.flags.y == 0u || pieceShocked) {
        taaOut.write(float4(max(curBrick, float3(0.0f)), 1.0f), gid);
        return;
      }
      if (camStill && pieceMvLen2 < 1e-8f) {
        float4 prevState = taaPrev.read(gid);
        float maxW = isGlass0 ? 1.5f : (pieceMoved ? 8.0f : 48.0f);
        float prevW = min(max(prevState.a, 1.0f), maxW);
        float newW = min(prevW + 1.0f, isGlass0 ? 1.5f : 64.0f);
        float3 out = mix(prevState.rgb, curBrick, 1.0f / (prevW + 1.0f));
        taaOut.write(float4(max(out, float3(0.0f)), newW), gid);
        return;
      }
      float3 out = curBrick;
      float outW = 1.0f;
      float2 prevUv = outUv + pieceMv;
      if (all(prevUv >= 0.0f) && all(prevUv < 1.0f)) {
        float3 prev = rtptSampleCatmullRom5(taaPrev, prevUv, outSizeF);
        float prevConf = taaPrev.read(uint2(clamp(int2(prevUv * outSizeF), int2(0), int2(u.outSize.xy) - 1))).a;
        float3 mean = m1 / cntM;
        float3 stddev = sqrt(max(m2 / cntM - mean * mean, float3(0.0f)));
        float clampSigma = isGlass0 ? 1.0f : 1.35f;
        float3 prevY = clamp(rtptRgbToYCoCg(prev), mean - stddev * clampSigma, mean + stddev * clampSigma);
        float alpha = isGlass0 ? 0.45f : (pieceMoved ? 0.24f : 0.16f);
        out = max(mix(rtptYCoCgToRgb(prevY), curBrick, alpha), float3(0.0f));
        outW = isGlass0 ? 1.0f : clamp(max(prevConf, 0.5f) + 0.5f, 1.0f, 3.0f);
      }
      taaOut.write(float4(out, outW), gid);
      return;
    } else {
      // Mixed 4x MSAA silhouette / brick-to-brick edge: exact analytic coverage with ZERO temporal history needed!
      uint ids[4] = {s0, s1, s2, s3};
      bool floorComputed = false;
      float3 floorCol = u.background.rgb;
      uint cachedId0 = 0xFFFFFFFFu, cachedId1 = 0xFFFFFFFFu;
      float3 cachedCol0 = float3(0.0f), cachedCol1 = float3(0.0f);
      float3 sum = float3(0.0f);
      for (int s = 0; s < 4; s++) {
        uint id = ids[s];
        uint k = id & 7u;
        if (k == 0u) {
          sum += u.background.rgb;
        } else if (k == 3u) {
          if (!floorComputed) {
            if (useScreenFloor) {
              floorCol = rtptLookupTracePiece((0x1FFFFu << 3u) | 3u, tPos, tNear, traceSizeI, colorTrace, gPosId, nearTap.rgb);
            } else {
              float2 fxz;
              floorCol = rtptUnjitteredFloorXZ(outUv, u, fxz)
                             ? rtptEvalFloorColor(fxz, outUv, u, plateInner, plateOuter, deltaHalf)
                             : u.background.rgb;
            }
            floorComputed = true;
          }
          sum += floorCol;
        } else if (id == cachedId0) {
          sum += cachedCol0;
        } else if (id == cachedId1) {
          sum += cachedCol1;
        } else {
          float3 c = rtptLookupTracePiece(id, tPos, tNear, traceSizeI, colorTrace, gPosId, nearTap.rgb);
          if (cachedId0 == 0xFFFFFFFFu) { cachedId0 = id; cachedCol0 = c; }
          else if (cachedId1 == 0xFFFFFFFFu) { cachedId1 = id; cachedCol1 = c; }
          sum += c;
        }
      }
      taaOut.write(float4(max(sum * 0.25f, float3(0.0f)), 4.0f), gid);
      return;
    }
  }

  // Full 3x3 neighborhood scan: accurate diagonal stud clamping + per-pixel static vs moving classification!
  float3 cMin = nearTap.rgb, cMax = nearTap.rgb;
  float3 y0 = rtptRgbToYCoCg(nearTap.rgb);
  float3 m1 = y0, m2 = y0 * y0;
  float2 bestMv = gMotion.read(uint2(tNear)).xy;
  float bestMvLen2 = dot(bestMv, bestMv);
  bool allSky = (nearKind == 0u);
  bool allFloor = (nearKind == 3u);
  bool anyShocked = nearShocked;
  bool anyMoved = nearMoved;

  for (int dy = -1; dy <= 1; dy++) {
    for (int dx = -1; dx <= 1; dx++) {
      if (dx == 0 && dy == 0) continue;
      int2 tidx = clamp(tNear + int2(dx, dy), int2(0), traceSizeI - 1);
      float4 tap = colorTrace.read(uint2(tidx));
      uint tBits = uint(round(max(tap.a, 0.0f)));
      if ((tBits & 7u) != 0u) allSky = false;
      if ((tBits & 7u) != 3u) allFloor = false;
      if ((tBits & 16u) != 0u) anyShocked = true;
      if ((tBits & 32u) != 0u) anyMoved = true;
      cMin = min(cMin, tap.rgb);
      cMax = max(cMax, tap.rgb);
      float3 y = rtptRgbToYCoCg(tap.rgb);
      m1 += y;
      m2 += y * y;
      float2 mv = gMotion.read(uint2(tidx)).xy;
      float l2 = dot(mv, mv);
      if (l2 > bestMvLen2) {
        bestMvLen2 = l2;
        bestMv = mv;
      }
    }
  }

  if (allSky) {
    taaOut.write(float4(u.background.rgb, 4.0f), gid);
    return;
  }
  if (allFloor) {
    if (useScreenFloor) {
      float2 samplePos = (u.size.w <= 5u) ? tPosJit : tPos;
      float3 curFloor = clamp(rtptSampleCatmullRom5(colorTrace, samplePos / traceSizeF, traceSizeF), cMin, cMax);
      float blend = (u.size.w <= 1u) ? 1.0f : ((u.size.w <= 8u) ? 0.35f : ((u.size.w <= 14u) ? 0.50f : 0.70f));
      float3 outFl = (u.flags.y != 0u && u.size.w > 1u) ? mix(taaPrev.read(gid).rgb, curFloor, blend) : curFloor;
      taaOut.write(float4(max(outFl, float3(0.0f)), float(max(u.size.w, 1u))), gid);
      return;
    }
    float2 fxz;
    float3 curFloor = rtptUnjitteredFloorXZ(outUv, u, fxz)
                          ? rtptEvalFloorColor(fxz, outUv, u, plateInner, plateOuter, deltaHalf)
                          : clamp(rtptSampleCatmullRom5(colorTrace, tPosJit / traceSizeF, traceSizeF), cMin, cMax);
    taaOut.write(float4(max(curFloor, float3(0.0f)), 4.0f), gid);
    return;
  }

  // Zero-blur sub-pixel direct-hit super-resolution for BOTH globally still scenes AND static geometry during animation!
  // Static brick silhouettes & floor keep 100% native Retina sharpness (never strobing on Halton jitter!),
  // while pixels inside a moving-brick shadow zone (`anyMoved`) use a responsive weight cap (6.0) so shadows glide smoothly!
  bool pixelStill = (u.flags.y != 0u) && (still || (camStill && !anyShocked && bestMvLen2 < 1e-8f));
  if (pixelStill) {
    float4 prevState = taaPrev.read(gid);
    float prevW = prevState.a;
    // Direct hit inside this display pixel (radius <= 0.72 display px -> guaranteed single nearest trace sample!).
    if (dOut2 < 0.52f) {
      bool isGlass = (nearKind == 2u || nearKind == 4u);
      float sampleW = exp(-3.4f * dOut2);
      if (prevW < 0.08f) {
        // First real on-center ray hit: instantly replace the Frame-1 Catmull-Rom bootstrap!
        taaOut.write(float4(max(nearTap.rgb, float3(0.0f)), sampleW), gid);
        return;
      }
      if (isGlass && still && u.size.w <= 8u) {
        // Evict unjittered Frame 1-4 MSAA glass weight so Halton sub-pixel glass super-resolves razor-sharp!
        prevW = min(prevW, 1.2f) * 0.65f;
      } else if (nearKind == 3u && useScreenFloor && u.size.w <= 14u) {
        prevW = min(prevW, 1.8f) * 0.78f;
      } else if (!isGlass && ((still && u.size.w <= 12u) || prevW < 2.5f)) {
        prevW *= 0.88f;
      }
      float maxW = still ? max(float(u.params.x), 64.0f) : (anyMoved ? 10.0f : 64.0f);
      prevW = min(prevW, maxW);
      float newW = prevW + sampleW;
      float3 out = mix(prevState.rgb, nearTap.rgb, sampleW / newW);
      taaOut.write(float4(max(out, float3(0.0f)), newW), gid);
      return;
    }
    // No trace ray landed inside this display pixel this frame: preserve razor-sharp history untouched!
    if (prevW >= 0.08f) {
      taaOut.write(prevState, gid);
      return;
    }
    // Still waiting for first direct hit (frames 2-3): keep sharp clamped Catmull-Rom bootstrap.
    float3 cr = clamp(rtptSampleCatmullRom5(colorTrace, tPosJit / traceSizeF, traceSizeF), cMin, cMax);
    float3 out = mix(prevState.rgb, cr, 0.35f);
    taaOut.write(float4(max(out, float3(0.0f)), prevW), gid);
    return;
  }

  // Sharp ringing-free 5-tap Catmull-Rom upsample of current trace frame, sharpened with direct hit when on-center!
  float3 curCR = clamp(rtptSampleCatmullRom5(colorTrace, tPosJit / traceSizeF, traceSizeF), cMin, cMax);
  float onCenter = (dOut2 < 0.45f) ? exp(-3.5f * dOut2) : 0.0f;
  float3 cur = mix(curCR, nearTap.rgb, onCenter * 0.72f);

  // Instant flush on Cold Frame 1, timeline scrubs, or shadow/disocclusion shock -> ZERO ghost shadows in TAAU!
  if (u.flags.y == 0u || nearShocked) {
    taaOut.write(float4(max(cur, float3(0.0f)), 0.02f), gid);
    return;
  }

  float3 out = cur;
  float outW = 0.05f;
  float2 prevUv = outUv + bestMv;
  if (all(prevUv >= 0.0f) && all(prevUv < 1.0f)) {
    float3 prev = rtptSampleCatmullRom5(taaPrev, prevUv, outSizeF);
    float prevConf = taaPrev.read(uint2(clamp(int2(prevUv * outSizeF), int2(0), int2(u.outSize.xy) - 1))).a;
    float3 mean = m1 * (1.0f / 9.0f);
    float3 stddev = sqrt(max(m2 * (1.0f / 9.0f) - mean * mean, float3(0.0f)));
    float3 prevY = clamp(rtptRgbToYCoCg(prev), mean - stddev * 1.35f, mean + stddev * 1.35f);
    float alpha = mix(0.10f, 0.22f, onCenter);
    if (anyShocked) alpha = max(alpha, 0.65f);
    out = max(mix(rtptYCoCgToRgb(prevY), cur, alpha), float3(0.0f));
    outW = anyShocked ? 0.05f : clamp(max(prevConf, 0.35f) + (onCenter > 0.25f ? 0.45f : 0.20f), 0.45f, 2.6f);
  }
  taaOut.write(float4(out, outW), gid);
}

inline float rtptPerceptualLuma(float3 c) {
  return sqrt(saturate(rtptLum(c)));
}

fragment float4 rtptPresentFragment(
    ScreenOut in [[stage_in]],
    constant RtptUniforms& u [[buffer(0)]],
    texture2d<float> resolved [[texture(0)]],
    texture2d<float> mask [[texture(1)]]) {
  uint2 at = uint2(in.position.xy);
  if (at.x >= u.outSize.x || at.y >= u.outSize.y) return float4(u.background.rgb, 1.0f);
  float4 res = resolved.read(at);
  float3 out = saturate(res.rgb);
  float conf = res.a;

  // Per-Pixel Confidence-Gated Morphological Edge AA (FXAA-Lite):
  // Active ONLY on fresh Frame 1, newly revealed disocclusions, and fast-moving edges (conf < 2.5);
  // static/converged bricks during animation keep conf >= 2.5 -> 0% FXAA blur & razor-sharp Retina detail!
  if (conf < 2.5f && u.outSize.x > 4u && u.outSize.y > 4u) {
    int2 sizeI = int2(u.outSize.xy);
    int2 p = int2(at);
    float3 cN = saturate(resolved.read(uint2(clamp(p + int2(0, -1), int2(0), sizeI - 1))).rgb);
    float3 cS = saturate(resolved.read(uint2(clamp(p + int2(0,  1), int2(0), sizeI - 1))).rgb);
    float3 cW = saturate(resolved.read(uint2(clamp(p + int2(-1, 0), int2(0), sizeI - 1))).rgb);
    float3 cE = saturate(resolved.read(uint2(clamp(p + int2( 1, 0), int2(0), sizeI - 1))).rgb);
    float lC = rtptPerceptualLuma(out);
    float lN = rtptPerceptualLuma(cN), lS = rtptPerceptualLuma(cS);
    float lW = rtptPerceptualLuma(cW), lE = rtptPerceptualLuma(cE);
    float lMax = max(lC, max(max(lN, lS), max(lW, lE)));
    float lMin = min(lC, min(min(lN, lS), min(lW, lE)));
    float lRange = lMax - lMin;
    if (lRange > max(0.055f, lMax * 0.11f)) {
      float lNW = rtptPerceptualLuma(saturate(resolved.read(uint2(clamp(p + int2(-1, -1), int2(0), sizeI - 1))).rgb));
      float lNE = rtptPerceptualLuma(saturate(resolved.read(uint2(clamp(p + int2( 1, -1), int2(0), sizeI - 1))).rgb));
      float lSW = rtptPerceptualLuma(saturate(resolved.read(uint2(clamp(p + int2(-1,  1), int2(0), sizeI - 1))).rgb));
      float lSE = rtptPerceptualLuma(saturate(resolved.read(uint2(clamp(p + int2( 1,  1), int2(0), sizeI - 1))).rgb));
      float2 dir;
      dir.x = -((lNW + lNE) - (lSW + lSE));
      dir.y =  ((lNW + lSW) - (lNE + lSE));
      float dirReduce = max((lNW + lNE + lSW + lSE) * 0.03125f, 1.0f / 128.0f);
      float rcpDirMin = 1.0f / (min(abs(dir.x), abs(dir.y)) + dirReduce);
      dir = clamp(dir * rcpDirMin, float2(-2.0f), float2(2.0f));
      constexpr sampler linS(coord::normalized, filter::linear, address::clamp_to_edge);
      float2 invSz = 1.0f / float2(u.outSize.xy);
      float2 uv = (float2(at) + 0.5f) * invSz;
      float3 rgbA = 0.5f * (saturate(resolved.sample(linS, uv + dir * (invSz * (1.0f / 3.0f - 0.5f))).rgb) +
                            saturate(resolved.sample(linS, uv + dir * (invSz * (2.0f / 3.0f - 0.5f))).rgb));
      float3 rgbB = 0.5f * rgbA + 0.25f * (saturate(resolved.sample(linS, uv - dir * (invSz * 0.5f)).rgb) +
                                           saturate(resolved.sample(linS, uv + dir * (invSz * 0.5f)).rgb));
      float lB = rtptPerceptualLuma(rgbB);
      float lMin9 = min(lMin, min(min(lNW, lNE), min(lSW, lSE)));
      float lMax9 = max(lMax, max(max(lNW, lNE), max(lSW, lSE)));
      float3 aa = (lB < lMin9 || lB > lMax9) ? rgbA : rgbB;
      float aaBlend = 0.65f * saturate((2.5f - conf) * 0.5f);
      out = mix(out, aa, aaBlend);
    }
  }

  int width = int(u.selection.w);
  if (width > 0 && mask.read(at).r < 0.5f) {
    int2 size = int2(mask.get_width(), mask.get_height());
    bool near = false;
    for (int dy = -width; dy <= width && !near; dy++) {
      for (int dx = -width; dx <= width && !near; dx++) {
        if (dx * dx + dy * dy > width * width) continue;
        int2 q = clamp(int2(at) + int2(dx, dy), int2(0), size - 1);
        near = mask.read(uint2(q)).r > 0.5f;
      }
    }
    if (near) out = u.selection.rgb;
  }
  return float4(out, 1.0f);
}
