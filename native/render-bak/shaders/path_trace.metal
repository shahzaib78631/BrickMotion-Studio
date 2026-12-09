// The path tracer (bmr::PathTracer): one thread a pixel, a few samples a dispatch, summed in the
// accumulation buffers. EyeSight's studio: a uniform white world of radiance rig.x, four distant
// disk lights (radius asin(sqrt(rig.y))) of radiance strength / (pi sin^2), plastic as a matt
// base under a GGX layer and a clear coat (as brick.metal shade()), metal as tinted GGX, glass a
// dielectric absorbing by distance, and the floor a shadow catcher. Next-event estimation of the
// disks from matt bounces, joined with the matt bounce's own hits by the power heuristic.
#include <metal_stdlib>
#include <metal_raytracing>

struct PtVertex {
  packed_float3 p;
  packed_float3 n;
  uint color;  // 0: the piece's colour; otherwise 0xFFRRGGBB sRGB
};
struct PtMesh {
  device const PtVertex* vertices;
  device const uint* indices;
};
struct PtInstance {
  float4 row[3];   // part space to world (less the scene's origin), rows of 3x4
  float4 ncol[3];  // normals: the cofactor columns, times the sign of the determinant
  uint structure;
  uint material;
  uint piece;
  uint pad;
};
struct PtMaterial {
  float4 base;     // linear rgb, alpha
  float4 surface;  // roughness, metalness, clearcoat, kind (0 plastic or metal, 1 glass, 2 placeholder)
};
struct PtUniforms {
  float4 eye;         // xyz; w tan(fovY / 2)
  float4 right;       // xyz; w aspect
  float4 up;
  float4 forward;
  float4 lights[4];   // toward each (unit), strength (irradiance square on)
  float4 rig;         // x world radiance, y sin^2 of the disks' radius, z cos of it, w 1 with the lights on
  float4 background;  // linear rgb
  float4 floorPlane;  // x the floor's y (down is +y), y 1 with the floor on, z the key's share in the floor's shadow
  float4 glass;       // x IOR, y absorption a wall (2 faces), z absorption an LDU, w the floor seen past a bounce
  uint4 size;         // width, height, samples in this dispatch, the first sample's index
  uint4 seed;         // low, high, 1 when there is a scene, the most bounces
};

constant float kPtPi = 3.14159265f;
constant float kPtEps = 0.02f;  // LDU: how far a new ray starts off the surface it leaves

inline uint ptHash(uint v) {
  uint s = v * 747796405u + 2891336453u;
  uint w = ((s >> ((s >> 28u) + 4u)) ^ s) * 277803737u;
  return (w >> 22u) ^ w;
}
struct PtRng {
  uint s;
  float next() {
    s = ptHash(s);
    return float(s >> 8) * (1.0f / 16777216.0f);
  }
};

inline float3 ptLinear(uint c) {
  float3 s = float3(float((c >> 16) & 255u), float((c >> 8) & 255u), float(c & 255u)) / 255.0f;
  return select(pow((s + 0.055f) / 1.055f, float3(2.4f)), s / 12.92f, s <= 0.04045f);
}
inline void ptBasis(float3 n, thread float3& t, thread float3& b) {
  float sign = n.z >= 0.0f ? 1.0f : -1.0f;
  float a = -1.0f / (sign + n.z), c = n.x * n.y * a;
  t = float3(1.0f + sign * n.x * n.x * a, sign * c, -sign * n.x);
  b = float3(c, sign + n.y * n.y * a, -n.y);
}
inline float3 ptAround(float3 axis, float cosT, float phi) {
  float3 t, b;
  ptBasis(axis, t, b);
  float sinT = sqrt(max(0.0f, 1.0f - cosT * cosT));
  return normalize(t * (sinT * cos(phi)) + b * (sinT * sin(phi)) + axis * cosT);
}
inline float3 ptCosine(float3 n, float u1, float u2) { return ptAround(n, sqrt(max(0.0f, 1.0f - u1)), 2.0f * kPtPi * u2); }
inline float ptSchlick(float f0, float c) { return f0 + (1.0f - f0) * pow(1.0f - saturate(c), 5.0f); }
inline float3 ptSchlick3(float3 f0, float c) { return f0 + (1.0f - f0) * pow(1.0f - saturate(c), 5.0f); }
inline float ptMean(float3 c) { return (c.x + c.y + c.z) / 3.0f; }
/// Unpolarised Fresnel reflectance of a dielectric; eta = n incident / n transmitted.
inline float ptFresnel(float cosi, float eta) {
  float sint2 = eta * eta * (1.0f - cosi * cosi);
  if (sint2 >= 1.0f) return 1.0f;
  float cost = sqrt(1.0f - sint2);
  float rs = (eta * cosi - cost) / (eta * cosi + cost), rp = (cosi - eta * cost) / (cosi + eta * cost);
  return 0.5f * (rs * rs + rp * rp);
}
inline float ptSmithG1(float c, float a2) { return 2.0f * c / (c + sqrt(a2 + (1.0f - a2) * c * c)); }
/// A GGX reflection, its half vector drawn by D(h) cos; `weight` is G2 (v.h) / ((n.v)(n.h)), 0 below the surface.
inline float3 ptGgx(float3 n, float3 v, float roughness, float u1, float u2, thread float& weight) {
  float a = max(roughness * roughness, 2e-3f), a2 = a * a;
  float3 h = ptAround(n, sqrt((1.0f - u1) / (1.0f + (a2 - 1.0f) * u1)), 2.0f * kPtPi * u2);
  float3 l = reflect(-v, h);
  float nl = dot(n, l), nv = max(dot(n, v), 1e-4f), nh = max(dot(n, h), 1e-4f), vh = max(dot(v, h), 0.0f);
  weight = nl > 0.0f ? ptSmithG1(nv, a2) * ptSmithG1(nl, a2) * vh / (nv * nh) : 0.0f;
  return l;
}

struct PtHit {
  bool hit;
  float t;
  float3 ns, ng;  // outward, unit
  uint material;
  uint color;
  uint inst;  // instance (piece) index, for the store test's keys
};

inline PtHit ptTrace(float3 origin, float3 dir, constant PtUniforms& u, metal::raytracing::instance_acceleration_structure scene,
                     device const PtInstance* instances, device const PtMesh* meshes) {
  PtHit out;
  out.hit = false;
  if ((u.seed.z & 0xffu) == 0u) return out;
  metal::raytracing::intersector<metal::raytracing::triangle_data, metal::raytracing::instancing> isect;
  isect.assume_geometry_type(metal::raytracing::geometry_type::triangle);
  isect.force_opacity(metal::raytracing::forced_opacity::opaque);
  metal::raytracing::ray r(origin, dir, 1e-3f, INFINITY);
  auto res = isect.intersect(r, scene, 0xFFu);
  if (res.type != metal::raytracing::intersection_type::triangle) return out;
  const device PtInstance& in = instances[res.instance_id];
  const device PtMesh& mesh = meshes[in.structure];
  const uint i0 = mesh.indices[res.primitive_id * 3], i1 = mesh.indices[res.primitive_id * 3 + 1], i2 = mesh.indices[res.primitive_id * 3 + 2];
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
  out.inst = res.instance_id;
  return out;
}

/// What reaches `origin` along `dir` past the pieces: 0 behind anything opaque or glass;
/// placeholders let some through.
inline float3 ptShadow(float3 origin, float3 dir, constant PtUniforms& u, metal::raytracing::instance_acceleration_structure scene,
                       device const PtInstance* instances, device const PtMesh* meshes, device const PtMaterial* materials) {
  // Glass stops a shadow ray, as in Cycles: light through glass comes only along refracted
  // paths (which next-event estimation never draws, so they are not counted twice), and
  // EyeSight's ground is shadowed by glass as by any piece.
  float3 through = float3(1.0f);
  for (int i = 0; i < 16; i++) {
    PtHit h = ptTrace(origin, dir, u, scene, instances, meshes);
    if (!h.hit) return through;
    PtMaterial m = materials[h.material];
    if (m.surface.w < 1.5f) return float3(0.0f);
    through *= 1.0f - m.base.a;
    if (ptMean(through) < 1e-4f) return float3(0.0f);
    origin = origin + dir * h.t + dir * kPtEps;
  }
  return float3(0.0f);
}

/// The disks seen along `dir`: their radiance and the density next-event estimation draws it with.
inline float3 ptDisks(float3 dir, constant PtUniforms& u, thread float& pdf) {
  float3 seen = float3(0.0f);
  pdf = 0.0f;
  if (u.rig.w < 0.5f) return seen;
  float total = u.lights[0].w + u.lights[1].w + u.lights[2].w + u.lights[3].w;
  float cone = 1.0f / (2.0f * kPtPi * (1.0f - u.rig.z));
  for (int i = 0; i < 4; i++) {
    if (dot(dir, u.lights[i].xyz) < u.rig.z) continue;
    seen += float3(u.lights[i].w / (kPtPi * u.rig.y));
    pdf += u.lights[i].w / total * cone;
  }
  return seen;
}
/// Draws a direction from one of the disks, chosen by strength.
inline float3 ptDrawDisk(constant PtUniforms& u, thread PtRng& rng) {
  float total = u.lights[0].w + u.lights[1].w + u.lights[2].w + u.lights[3].w;
  float pick = rng.next() * total;
  int i = 0;
  while (i < 3 && pick >= u.lights[i].w) pick -= u.lights[i].w, i++;
  float u1 = rng.next(), u2 = rng.next();
  return ptAround(u.lights[i].xyz, 1.0f - u1 * (1.0f - u.rig.z), 2.0f * kPtPi * u2);
}

// ---- Foundation test 3: an ideal light store (BM_PT_STORE). Mode (seed.z bits 12-13): 1 build, 2 read, 3 read with
// the sky traced. Keys: piece, world cell of floorPlane.w LDU, normal bin. Each slot: key, samples, indirect diffuse
// (sky + bounce) and its bounce-off-surfaces part, both as incoming radiance averaged over the cosine lobe (E / pi).
struct PtStoreSlot {
  atomic_uint key;
  atomic_float n, r, g, b, sr, sg, sb;
};
constant uint kPtStoreCap = 1u << 23;
// Cell size: `base` LDU near the camera, doubled while lodScale * distance (the production cell in LDU) exceeds it.
inline float ptStoreCell(float3 p, constant PtUniforms& u, thread uint& lod) {
  const float base = u.floorPlane.w;
  lod = 0u;
  if (u.up.w > 0.0f) lod = uint(clamp(floor(log2(max(u.up.w * length(p - u.eye.xyz) / base, 1.0f))), 0.0f, 7.0f));
  return base * float(1u << lod);
}
inline uint ptStoreKey(float3 p, float3 n, uint inst, constant PtUniforms& u, thread uint& tag) {
  uint lod;
  const float cell = ptStoreCell(p, u, lod);
  int3 c = int3(floor(p / cell));
  int3 nb = clamp(int3(round(n * 1.5f)) + int3(2), int3(0), int3(4));
  uint nCode = uint(nb.x * 25 + nb.y * 5 + nb.z);
  uint h1 = ptHash(as_type<uint>(c.x) * 73856093u ^ as_type<uint>(c.y) * 19349663u ^ as_type<uint>(c.z) * 83492791u ^
                   nCode * 2654435761u ^ inst * 0x9E3779B9u ^ lod * 1597334677u);
  uint h2 = ptHash(as_type<uint>(c.x) * 2971215073u ^ as_type<uint>(c.y) * 480752697u ^ as_type<uint>(c.z) * 1369778189u ^
                   (nCode + 7u) * 374761393u ^ (inst + 13u) * 0x85EBCA6Bu ^ (lod + 3u) * 668265263u);
  tag = h2 | 1u;
  return h1;
}
// cap 0: plain sum. capMode 1 (build): stop at cap samples. capMode 2 (update): past cap, a moving average over cap.
inline void ptStoreInsert(device PtStoreSlot* st, float3 p, float3 n, uint inst, constant PtUniforms& u, float3 x, float3 xs,
                          uint cap, uint capMode) {
  uint tag, h = ptStoreKey(p, n, inst, u, tag);
  for (uint k = 0u; k < 16u; k++) {
    uint slot = (h + k) & (kPtStoreCap - 1u);
    uint cur = atomic_load_explicit(&st[slot].key, memory_order_relaxed);
    while (cur == 0u) {  // weak exchange: retry its spurious failures
      uint zero = 0u;
      atomic_compare_exchange_weak_explicit(&st[slot].key, &zero, tag, memory_order_relaxed, memory_order_relaxed);
      cur = atomic_load_explicit(&st[slot].key, memory_order_relaxed);
    }
    if (cur == tag) {
      const float cnt = atomic_load_explicit(&st[slot].n, memory_order_relaxed);
      if (cap > 0u && cnt >= float(cap)) {
        if (capMode == 1u) return;
        // sum += x - sum / n (n stays): the mean moves by (x - mean) / cap.
        const float k = 1.0f / cnt;
        atomic_fetch_add_explicit(&st[slot].r, x.r - atomic_load_explicit(&st[slot].r, memory_order_relaxed) * k, memory_order_relaxed);
        atomic_fetch_add_explicit(&st[slot].g, x.g - atomic_load_explicit(&st[slot].g, memory_order_relaxed) * k, memory_order_relaxed);
        atomic_fetch_add_explicit(&st[slot].b, x.b - atomic_load_explicit(&st[slot].b, memory_order_relaxed) * k, memory_order_relaxed);
        atomic_fetch_add_explicit(&st[slot].sr, xs.r - atomic_load_explicit(&st[slot].sr, memory_order_relaxed) * k, memory_order_relaxed);
        atomic_fetch_add_explicit(&st[slot].sg, xs.g - atomic_load_explicit(&st[slot].sg, memory_order_relaxed) * k, memory_order_relaxed);
        atomic_fetch_add_explicit(&st[slot].sb, xs.b - atomic_load_explicit(&st[slot].sb, memory_order_relaxed) * k, memory_order_relaxed);
        return;
      }
      atomic_fetch_add_explicit(&st[slot].n, 1.0f, memory_order_relaxed);
      atomic_fetch_add_explicit(&st[slot].r, x.r, memory_order_relaxed);
      atomic_fetch_add_explicit(&st[slot].g, x.g, memory_order_relaxed);
      atomic_fetch_add_explicit(&st[slot].b, x.b, memory_order_relaxed);
      atomic_fetch_add_explicit(&st[slot].sr, xs.r, memory_order_relaxed);
      atomic_fetch_add_explicit(&st[slot].sg, xs.g, memory_order_relaxed);
      atomic_fetch_add_explicit(&st[slot].sb, xs.b, memory_order_relaxed);
      return;
    }
  }
}
inline bool ptStoreRead(device PtStoreSlot* st, float3 p, float3 n, uint inst, constant PtUniforms& u, thread float3& x, thread float3& xs) {
  uint tag, h = ptStoreKey(p, n, inst, u, tag);
  for (uint k = 0u; k < 16u; k++) {
    uint slot = (h + k) & (kPtStoreCap - 1u);
    uint cur = atomic_load_explicit(&st[slot].key, memory_order_relaxed);
    if (cur == 0u) return false;
    if (cur == tag) {
      float cnt = atomic_load_explicit(&st[slot].n, memory_order_relaxed);
      if (cnt < 0.5f) return false;
      x = float3(atomic_load_explicit(&st[slot].r, memory_order_relaxed), atomic_load_explicit(&st[slot].g, memory_order_relaxed),
                 atomic_load_explicit(&st[slot].b, memory_order_relaxed)) / cnt;
      xs = float3(atomic_load_explicit(&st[slot].sr, memory_order_relaxed), atomic_load_explicit(&st[slot].sg, memory_order_relaxed),
                  atomic_load_explicit(&st[slot].sb, memory_order_relaxed)) / cnt;
      return true;
    }
  }
  return false;
}

kernel void pathTrace(constant PtUniforms& u [[buffer(0)]], metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
                      device const PtInstance* instances [[buffer(2)]], device const PtMesh* meshes [[buffer(3)]],
                      device const PtMaterial* materials [[buffer(4)]], device float4* accum [[buffer(5)]], device float4* catcher [[buffer(6)]],
                      device float4* albedoSum [[buffer(7)]], device float4* normalSum [[buffer(8)]], device float4* skyCatcher [[buffer(9)]],
                      device PtStoreSlot* store [[buffer(10)]], device atomic_uint* storeHits [[buffer(11)]],
                      uint2 gid [[thread_position_in_grid]]) {
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;
  const uint pixel = gid.y * u.size.x + gid.x;
  const float3 up = float3(0.0f, -1.0f, 0.0f);
  float4 acc = accum[pixel], catch_ = catcher[pixel], sky = skyCatcher[pixel], alb = albedoSum[pixel], nor = normalSum[pixel];
  const uint stride = max(uint(u.forward.w), 1u);
  if (stride > 1u && (ptHash(pixel ^ (u.seed.x * 0x9E3779B9u)) % stride) != 0u) return;  // store update: a share of pixels
  for (uint k = 0; k < u.size.z; k++) {
    const uint sample = u.size.w + k;
    PtRng rng;
    rng.s = ptHash(ptHash(ptHash(u.seed.x ^ ptHash(u.seed.y)) ^ pixel) ^ (sample * 0x9E3779B9u + 0x7F4A7C15u));
    const float sx = (float(gid.x) + rng.next()) / float(u.size.x) * 2.0f - 1.0f;
    const float sy = 1.0f - (float(gid.y) + rng.next()) / float(u.size.y) * 2.0f;
    float3 origin = u.eye.xyz;
    float3 dir = normalize(u.forward.xyz + u.right.xyz * (sx * u.eye.w * u.right.w) + u.up.xyz * (sy * u.eye.w));
    float3 throughput = float3(1.0f), radiance = float3(0.0f), absorb = float3(0.0f);
    bool passedOnly = true, aov = false, floorSeen = false, bounced = false;
    float mattPdf = -1.0f;  // the last bounce's density when it was a matt one, for joining with the disks
    uint lobe0 = 0u;        // diagnostic split: the first vertex's lobe (1 matt, 2 base GGX, 3 coat, 4 glass)
    bool skyAt1 = false;    // diagnostic split: the path left to the world right after the first vertex
    uint lobe1 = 0u;        // diagnostic split: the second vertex's lobe
    bool skyAt2 = false;
    uint opaqueCount = 0u;  // diagnostic split 12
    bool firstMatt = false;  // diagnostic split 12: the first opaque vertex took the matt lobe
    float3 rad12 = float3(0.0f);
    float3 firstP = float3(1e9f);  // diagnostic split 14: the first vertex, when opaque
    bool opaqueSeen = false;  // diagnostic split 10/11: a plastic or metal vertex on the path    // diagnostic split: the path left to the world right after the second vertex
    const uint splitMode = (u.seed.z >> 8u) & 15u;
    // Store modes: 1 build (full path after the record), 2 read, 3 read with the sky traced, 4 update (one record a
    // path, its tail ends by reading the store at the next matt vertex: how a live store would be fed).
    const uint storeMode = (u.seed.z >> 12u) & 7u;
    const uint storeCap = u.seed.z >> 16u;
    bool storeTaken = false, storeNoLamp = false;  // storeNoLamp: a read vertex missed, its lamps counted by full NEE
    bool readTried = false;
    uint storeBounce = 0u, storeInst = 0u, readBounce = 0u;
    float3 storeP = float3(0.0f), storeN = float3(0.0f), storeT = float3(0.0f), storeRad0 = float3(0.0f), storeDisk = float3(0.0f);
    bool storeNextSurface = false;
    for (uint bounce = 0; bounce <= u.seed.w; bounce++) {
      PtHit h = ptTrace(origin, dir, u, scene, instances, meshes);
      if (any(absorb > 0.0f)) throughput *= exp(-absorb * (h.hit ? h.t : 1e4f));
      // The floor, where it is nearer than any piece.
      // After a bounce off plastic or metal it is not there (EyeSight's ground lights nothing and
      // shows in no reflection); seen through glass it is the background at glass.w.
      float tf = (u.floorPlane.y > 0.5f && dir.y > 1e-6f && !bounced) ? (u.floorPlane.x - origin.y) / dir.y : -1.0f;
      if (tf > 1e-3f && (!h.hit || tf < h.t)) {
        if (bounce == 0) {
          // The shadow catcher, as EyeSight's ground: how much of the lights' light the model
          // keeps from the floor (the key at floorPlane.z of its strength), and, apart, how much of
          // the white world it sees; the host makes the floor's colour of the two.
          floorSeen = true;
          float3 p = origin + dir * tf + up * kPtEps;
          float3 kept = float3(0.0f);
          float all = 0.0f;
          float3 d = ptCosine(up, rng.next(), rng.next());
          sky += float4(ptShadow(p, d, u, scene, instances, meshes, materials), 1.0f);
          if (u.rig.w > 0.5f) {
            for (int i = 0; i < 4; i++) {
              float3 l = ptAround(u.lights[i].xyz, 1.0f - rng.next() * (1.0f - u.rig.z), 2.0f * kPtPi * rng.next());
              float c = dot(l, up);
              if (c <= 0.0f) continue;
              float e = u.lights[i].w * (i == 0 ? u.floorPlane.z : 1.0f) / (kPtPi * u.rig.y) * c * 2.0f * kPtPi * (1.0f - u.rig.z);
              all += e;
              kept += e * ptShadow(p, l, u, scene, instances, meshes, materials);
            }
          }
          catch_ += float4(kept, all);
          if (!aov) alb.rgb += u.background.rgb, nor.xyz += up, aov = true;
        } else {
          radiance += throughput * u.background.rgb * u.glass.w;
        }
        break;
      }
      if (!h.hit) {
        if (bounce == 1u) skyAt1 = true;
        if (bounce == 2u) skyAt2 = true;
        if (passedOnly) {
          radiance += throughput * u.background.rgb;
        } else {
          float pdf;
          float3 disks = ptDisks(dir, u, pdf);
          float w = mattPdf > 0.0f ? mattPdf * mattPdf / (mattPdf * mattPdf + pdf * pdf) : 1.0f;
          // Splits 13/15 (foundation test 3): the light a store would hold, the lamps left out at the first vertex.
          const bool noLamp = ((splitMode == 13u || splitMode == 15u) && bounce == 1u && lobe0 == 1u) ||
                              (storeNoLamp && bounce == readBounce + 1u);
          if ((storeMode == 1u || storeMode == 4u) && storeTaken && bounce == storeBounce + 1u) storeDisk = throughput * disks * w;
          radiance += throughput * (float3(u.rig.x) + (noLamp ? float3(0.0f) : disks * w));
          if (opaqueCount == 1u && lobe0 == 4u && firstMatt) rad12 += throughput * (float3(u.rig.x) + disks * w);
        }
        if (!aov) alb.rgb += u.background.rgb, aov = true;
        break;
      }
      const float3 p = origin + dir * h.t;
      PtMaterial m = materials[h.material];
      float kind = m.surface.w;
      if (kind > 1.5f) {
        // A placeholder: an opaque matt box alpha of the time, otherwise passed straight through.
        if (rng.next() >= m.base.a) {
          origin = p + dir * kPtEps;
          continue;
        }
        kind = 0.0f;
      }
      if (kind > 0.5f) {
        // Glass: reflected or refracted by Fresnel, absorbing inside by 1 - its colour.
        const bool entering = dot(dir, h.ng) < 0.0f;
        float3 n = entering ? h.ns : -h.ns;
        if (dot(dir, n) >= 0.0f) n = entering ? h.ng : -h.ng;
        if (bounce == 0u) lobe0 = 4u;
        if (bounce == 1u) lobe1 = 4u;
        const float eta = entering ? 1.0f / u.glass.x : u.glass.x;
        const float cosi = -dot(dir, n);
        const float f = ptFresnel(cosi, eta);
        if (rng.next() < f) {
          dir = reflect(dir, n);
          origin = p + n * kPtEps;
          passedOnly = false;
        } else {
          dir = normalize(refract(dir, n, eta));
          origin = p - n * kPtEps;
          absorb = entering ? u.glass.z * (1.0f - m.base.rgb) : float3(0.0f);
        }
        mattPdf = -1.0f;
      } else {
        // Plastic or metal.
        opaqueCount++;
        opaqueSeen = true;
        if (storeTaken && bounce == storeBounce + 1u) storeNextSurface = true;
        if (bounce == 0u) firstP = p;
        const float3 base = h.color != 0u ? ptLinear(h.color) : m.base.rgb;
        const float roughness = m.surface.x, metalness = m.surface.y, clearcoat = m.surface.z;
        const float3 ng = dot(h.ng, dir) > 0.0f ? -h.ng : h.ng;
        float3 n = h.ns;
        if (dot(n, ng) < 0.0f) n = -n;
        if (dot(n, -dir) <= 0.0f) n = ng;
        if (!aov) alb.rgb += base, nor.xyz += n, aov = true;
        passedOnly = false, bounced = true;
        absorb = float3(0.0f);
        const float3 v = -dir;
        const float nv = max(dot(n, v), 1e-4f);
        const float coat = clearcoat * ptSchlick(0.04f, nv);
        const float3 fb = ptSchlick3(mix(float3(0.0337f), base, metalness), nv);
        const float3 matt = base * (1.0f - metalness) * (1.0f - fb);
        const float specShare = ptMean(fb) + ptMean(matt) > 0.0f ? clamp(ptMean(fb) / (ptMean(fb) + ptMean(matt)), 0.01f, 1.0f) : 1.0f;
        float w;
        if (rng.next() < coat) {
          float u1 = rng.next(), u2 = rng.next();
          dir = ptGgx(n, v, 0.03f, u1, u2, w);
          throughput *= w;
          if (bounce == 0u) lobe0 = 3u;
          if (bounce == 1u) lobe1 = 3u;
          mattPdf = -1.0f;
        } else if (rng.next() < specShare) {
          float u1 = rng.next(), u2 = rng.next();
          dir = ptGgx(n, v, roughness, u1, u2, w);
          throughput *= fb * (w / specShare);
          if (bounce == 0u) lobe0 = 2u;
          if (bounce == 1u) lobe1 = 2u;
          mattPdf = -1.0f;
        } else {
          throughput *= matt / (1.0f - specShare);
          const bool recordVertex = (storeMode == 1u || storeMode == 4u) && !storeTaken;
          const bool readVertex = !readTried && ((storeMode == 2u || storeMode == 3u) || (storeMode == 4u && storeTaken));
          if (bounce == 0u) lobe0 = 1u;
          if (bounce == 1u) lobe1 = 1u;
          if (opaqueCount == 1u) firstMatt = true;
          if (u.rig.w > 0.5f && !(splitMode >= 5u && splitMode <= 12u && bounce == 0u)) {
            // Next-event: a direction toward a disk, joined with the matt bounce by the power heuristic.
            float3 l = ptDrawDisk(u, rng);
            float c = dot(n, l);
            if (c > 0.0f) {
              float pdf;
              float3 disks = ptDisks(l, u, pdf);
              float b = c / kPtPi;
              float3 seen = ptShadow(p + ng * kPtEps, l, u, scene, instances, meshes, materials);
              const float mis = readVertex ? 1.0f / pdf : pdf / (pdf * pdf + b * b);
              const float3 nee = throughput * disks * seen * (c / kPtPi) * mis;
              if (!((splitMode == 13u || splitMode == 15u) && bounce == 0u)) radiance += nee;  // same random numbers
              if (opaqueCount == 1u && lobe0 == 4u) rad12 += nee;
            }
          }
          dir = ptCosine(n, rng.next(), rng.next());
          mattPdf = max(dot(n, dir), 0.0f) / kPtPi;
          if (recordVertex) {
            storeTaken = true, storeBounce = bounce, storeInst = h.inst, storeP = p, storeN = n, storeT = throughput,
            storeRad0 = radiance;
          }
          if (readVertex) {
            readTried = true;
            float3 x, xs;
            if (ptStoreRead(store, p, n, h.inst, u, x, xs)) {
              float3 e = x;
              if (storeMode == 3u) {  // sky traced: one cosine ray, the store only for light off surfaces
                float3 sky = (dot(dir, ng) > 0.0f) ? ptShadow(p + ng * kPtEps, dir, u, scene, instances, meshes, materials) : float3(0.0f);
                e = xs + sky * u.rig.x;
              }
              radiance += throughput * e;
              atomic_fetch_add_explicit(&storeHits[0], 1u, memory_order_relaxed);
              if ((u.seed.z & (1u << 15)) != 0u) radiance = float3(1.0f, 0.0f, 0.0f);  // debug: red where the store answered
              break;
            }
            storeNoLamp = true, readBounce = bounce;  // no record: trace on, the lamps already counted in full
            atomic_fetch_add_explicit(&storeHits[1], 1u, memory_order_relaxed);
            if ((u.seed.z & (1u << 15)) != 0u) { radiance = float3(0.0f, 1.0f, 0.0f); break; }  // debug: green where it had none
          }
        }
        if (dot(dir, ng) <= 0.0f || all(throughput == 0.0f)) break;
        origin = p + ng * kPtEps;
      }
      if (bounce >= 3) {
        float q = clamp(max(throughput.x, max(throughput.y, throughput.z)), 0.05f, 0.95f);
        if (rng.next() > q) break;
        throughput /= q;
      }
    }
    if (any(isnan(radiance)) || any(isinf(radiance))) radiance = float3(0.0f);
    if ((storeMode == 1u || storeMode == 4u) && storeTaken && any(storeT > 1e-6f)) {
      // A channel the vertex reflects none of carries nothing: 0 there (the record's other readers share its colour).
      float3 x = select(float3(0.0f), (radiance - storeRad0 - storeDisk) / max(storeT, float3(1e-6f)), storeT > 1e-6f);
      if (all(isfinite(x)))
        ptStoreInsert(store, storeP, storeN, storeInst, u, max(x, 0.0f), storeNextSurface ? max(x, 0.0f) : float3(0.0f), storeCap,
                      storeMode == 4u ? 2u : 1u);
    }
    {  // diagnostic split (BM_PT_SPLIT): 1 matt first, 2 glossy first, 3 matt then the world, 4 matt then a surface
      const uint split = (u.seed.z >> 8u) & 15u;
      const bool keep = split == 0u || (split == 1u && lobe0 == 1u) || (split == 2u && (lobe0 == 2u || lobe0 == 3u)) ||
                        (split == 3u && lobe0 == 1u && skyAt1) || (split == 4u && lobe0 == 1u && !skyAt1) ||
                        (split == 5u && lobe0 == 1u && !skyAt1) || (split == 6u && lobe0 == 1u && (lobe1 == 2u || lobe1 == 3u)) ||
                        (split == 7u && lobe0 == 1u && lobe1 == 1u) || (split == 8u && lobe0 == 1u && lobe1 == 1u && skyAt2) ||
                        (split == 9u && lobe0 == 1u && lobe1 == 1u && !skyAt2) ||
                        (split == 10u && lobe0 == 4u && !opaqueSeen) || (split == 11u && lobe0 == 4u && opaqueSeen) ||
                        (split == 12u && lobe0 == 4u && opaqueSeen) || (split == 13u && lobe0 == 1u) ||
                        (split == 15u && lobe0 == 1u && !skyAt1);
      if (!keep) radiance = float3(0.0f);
      if (split == 12u) radiance = rad12;
      if (split == 14u) radiance = firstP;
    }
    acc += float4(radiance, floorSeen ? 1.0f : 0.0f);
  }
  accum[pixel] = acc;
  catcher[pixel] = catch_;
  skyCatcher[pixel] = sky;
  albedoSum[pixel] = alb;
  normalSum[pixel] = nor;
}
