// V14 TALLY gate L0 (research only; nothing in the app calls it). For each pixel, light at the
// first opaque surface is split the way a stored-light device would hold it:
//   Ω      the open directions of the cosine-weighted hemisphere, 16 rings even in sin^2 x 16
//          sectors = 256 cells of pi/256 each, 3 rays a cell, open by majority ("open" = the ray hits no
//          piece; glass closes a direction, as ptShadow does; the floor is not there, as in the
//          oracle after a bounce);
//   disks  16 bits a disk light (2 rings x 8 sectors), 3 rays a bit; every bit's rays are seeded by the
//          pixel alone, as a device compiles them once per texel;
//   I      indirect: (1/pi) ∫ over closed directions of what the oracle sees there (pieces, and
//          light through glass), from cosine paths that start on a piece;
// and evaluated five ways (V0..V4, see TlOut). The oracle's own walk (pathTrace's, copied in
// tlWalk) is used for everything else: glass and placeholders seen first, the floor, and the
// light leaving a closed direction. Compiled after path_trace.metal (name order), so it uses its
// pt* helpers and PtUniforms; pathTrace itself is untouched.

constant uint kTlCells = 256u;
constant uint kTlRaysPerCell = 3u;  // odd: a cell's bit is a strict majority (no ties)
constant uint kTlDiskBits = 16u;
constant uint kTlRaysPerBit = 3u;

struct TlParams {
  uint4 work;  // x indirect paths, y GGX samples a lobe, z the primary sample of this dispatch, w the first row
  uint4 seed;  // x, y: this run's seed
};

// Per pixel, float4 slots (rgb, w as noted):
enum TlSlot : uint {
  kTlV0 = 0,      // factored, every term from its own rays (the closure check against pathTrace); w the floor's share
  kTlV1 = 1,      // Ω and disks as bits; lobes as exact per-cell weights; neighbour reflections exact in closed cells
  kTlV2 = 2,      // V1 with 4-bit cell and disk weights: the device's integer math
  kTlV3 = 3,      // V2, neighbour reflections from the mean radiance of the closed cells (no SSR, no ray)
  kTlV4 = 4,      // V3 with the clear coat's neighbour reflection exact (G samples of a 0.03 lobe, about one
                  // mirror ray): the most an SSR or one coat ray could add
  kTlCatch = 5,   // the floor's catcher (as pathTrace's)
  kTlSky = 6,     // the floor's sky catcher
  kTlDomeDiff = 7, kTlDiskDiff = 8, kTlIndDiff = 9, kTlSpecOpen = 10, kTlSpecNbr = 11, kTlOther = 12,  // V0's ledger
  kTlOpen = 13,   // x V0 open share (Ω), y V1 popcount/256, z opaque-first samples, w mean disk-bit share
  kTlSlots = 14
};

/// pathTrace's per-sample walk from (origin, dir), as its loop does it; `bounced` and `passedOnly`
/// set its state for a walk that starts after a bounce off a piece. Adds the floor's catchers
/// when it sees the floor first. Returns the radiance.
constant float kTlDisksCounted = -2.0f;

inline float3 tlWalk(float3 origin, float3 dir, bool bounced, bool passedOnly, float mattPdf0, thread PtRng& rng, constant PtUniforms& u,
                     metal::raytracing::instance_acceleration_structure scene, device const PtInstance* instances, device const PtMesh* meshes,
                     device const PtMaterial* materials, thread float4& catch_, thread float4& sky, thread bool& floorSeen) {
  const float3 up = float3(0.0f, -1.0f, 0.0f);
  float3 throughput = float3(1.0f), radiance = float3(0.0f), absorb = float3(0.0f);
  // -1 as pathTrace starts; kTlDisksCounted for an indirect path from the first hit, whose disk
  // light is all in the direct term (every disk ray there passes placeholders as ptShadow does),
  // so until its first bounce it adds no disk light, placeholders passed or not.
  float mattPdf = mattPdf0;
  const uint first = bounced ? 1u : 0u;
  for (uint bounce = first; bounce <= u.seed.w; bounce++) {
    PtHit h = ptTrace(origin, dir, u, scene, instances, meshes);
    if (any(absorb > 0.0f)) throughput *= exp(-absorb * (h.hit ? h.t : 1e4f));
    float tf = (u.floorPlane.y > 0.5f && dir.y > 1e-6f && !bounced) ? (u.floorPlane.x - origin.y) / dir.y : -1.0f;
    if (tf > 1e-3f && (!h.hit || tf < h.t)) {
      if (bounce == 0) {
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
      } else {
        radiance += throughput * u.background.rgb * u.glass.w;
      }
      break;
    }
    if (!h.hit) {
      if (passedOnly) {
        radiance += throughput * u.background.rgb;
      } else {
        float pdf;
        float3 disks = ptDisks(dir, u, pdf);
        float w = mattPdf < -1.5f ? 0.0f : mattPdf > 0.0f ? mattPdf * mattPdf / (mattPdf * mattPdf + pdf * pdf) : 1.0f;
        radiance += throughput * (float3(u.rig.x) + disks * w);
      }
      break;
    }
    const float3 p = origin + dir * h.t;
    PtMaterial m = materials[h.material];
    float kind = m.surface.w;
    if (kind > 1.5f) {
      if (rng.next() >= m.base.a) {
        origin = p + dir * kPtEps;
        continue;
      }
      kind = 0.0f;
    }
    if (kind > 0.5f) {
      const bool entering = dot(dir, h.ng) < 0.0f;
      float3 n = entering ? h.ns : -h.ns;
      if (dot(dir, n) >= 0.0f) n = entering ? h.ng : -h.ng;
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
      const float3 base = h.color != 0u ? ptLinear(h.color) : m.base.rgb;
      const float roughness = m.surface.x, metalness = m.surface.y, clearcoat = m.surface.z;
      const float3 ng = dot(h.ng, dir) > 0.0f ? -h.ng : h.ng;
      float3 n = h.ns;
      if (dot(n, ng) < 0.0f) n = -n;
      if (dot(n, -dir) <= 0.0f) n = ng;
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
        mattPdf = -1.0f;
      } else if (rng.next() < specShare) {
        float u1 = rng.next(), u2 = rng.next();
        dir = ptGgx(n, v, roughness, u1, u2, w);
        throughput *= fb * (w / specShare);
        mattPdf = -1.0f;
      } else {
        throughput *= matt / (1.0f - specShare);
        if (u.rig.w > 0.5f) {
          float3 l = ptDrawDisk(u, rng);
          float c = dot(n, l);
          if (c > 0.0f) {
            float pdf;
            float3 disks = ptDisks(l, u, pdf);
            float b = c / kPtPi;
            float3 seen = ptShadow(p + ng * kPtEps, l, u, scene, instances, meshes, materials);
            radiance += throughput * disks * seen * (c / kPtPi) * (pdf / (pdf * pdf + b * b));
          }
        }
        dir = ptCosine(n, rng.next(), rng.next());
        mattPdf = max(dot(n, dir), 0.0f) / kPtPi;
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
  return radiance;
}

/// GGX D(h) G2 / (4 n.v): the oracle's lobe as an integrand over solid angle (Fresnel apart).
inline float tlLobe(float3 n, float3 v, float3 l, float roughness) {
  float a = max(roughness * roughness, 2e-3f), a2 = a * a;
  float nl = dot(n, l), nv = max(dot(n, v), 1e-4f);
  if (nl <= 0.0f) return 0.0f;
  float3 h = normalize(v + l);
  float nh = max(dot(n, h), 0.0f);
  float dd = nh * nh * (a2 - 1.0f) + 1.0f;
  float D = a2 / (kPtPi * dd * dd);
  return D * ptSmithG1(nv, a2) * ptSmithG1(nl, a2) / (4.0f * nv);
}

/// The cell of a direction about n (frame t, b): ring by sin^2, sector by angle. 256 when below.
inline uint tlCell(float3 l, float3 n, float3 t, float3 b) {
  float c = dot(l, n);
  if (c <= 0.0f) return kTlCells;
  uint ring = min(uint((1.0f - c * c) * 16.0f), 15u);
  float phi = atan2(dot(l, b), dot(l, t));
  if (phi < 0.0f) phi += 2.0f * kPtPi;
  uint sector = min(uint(phi / (2.0f * kPtPi) * 16.0f), 15u);
  return ring * 16u + sector;
}

/// Weights quantized to 4 bits of their largest, as the device's bit-planes hold them.
inline float tlQuant(float w, float largest) { return largest > 0.0f ? round(clamp(w / largest, 0.0f, 1.0f) * 15.0f) * (largest / 15.0f) : 0.0f; }

kernel void tallyOracle(constant PtUniforms& u [[buffer(0)]], metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
                        device const PtInstance* instances [[buffer(2)]], device const PtMesh* meshes [[buffer(3)]],
                        device const PtMaterial* materials [[buffer(4)]], device float4* out [[buffer(5)]], constant TlParams& tp [[buffer(6)]],
                        uint2 gid0 [[thread_position_in_grid]]) {
  const uint2 gid = uint2(gid0.x, gid0.y + tp.work.w);
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;
  const uint pixel = gid.y * u.size.x + gid.x;
  device float4* o = out + size_t(pixel) * kTlSlots;
  const uint sample = tp.work.z;
  PtRng rng;
  rng.s = ptHash(ptHash(ptHash(tp.seed.x ^ ptHash(tp.seed.y ^ 0x7A11u)) ^ pixel) ^ (sample * 0x9E3779B9u + 0x2545F491u));
  const float sx = (float(gid.x) + rng.next()) / float(u.size.x) * 2.0f - 1.0f;
  const float sy = 1.0f - (float(gid.y) + rng.next()) / float(u.size.y) * 2.0f;
  const float3 eye = u.eye.xyz;
  const float3 dir = normalize(u.forward.xyz + u.right.xyz * (sx * u.eye.w * u.right.w) + u.up.xyz * (sy * u.eye.w));
  float4 catch_ = o[kTlCatch], sky = o[kTlSky];
  bool floorSeen = false;

  // What is seen first. Only an opaque piece nearer than the floor is factored.
  PtHit h = ptTrace(eye, dir, u, scene, instances, meshes);
  float tf = (u.floorPlane.y > 0.5f && dir.y > 1e-6f) ? (u.floorPlane.x - eye.y) / dir.y : -1.0f;
  const bool floorFirst = tf > 1e-3f && (!h.hit || tf < h.t);
  const bool opaque = h.hit && !floorFirst && materials[h.material].surface.w < 0.5f;
  if (!opaque) {
    // Floor, background, glass or a placeholder: the oracle's own walk, the same in every variant.
    // 16 walks a primary: the floor's catchers are ratios, so more walks only lower their noise.
    float3 r = 0.0f;
    float fs = 0.0f;
    for (uint k = 0; k < 16u; k++) {
      floorSeen = false;
      r += tlWalk(eye, dir, false, true, -1.0f, rng, u, scene, instances, meshes, materials, catch_, sky, floorSeen) / 16.0f;
      fs += floorSeen ? 1.0f / 16.0f : 0.0f;
    }
    for (uint k = kTlV0; k <= kTlV4; k++) o[k] += float4(r, fs);
    o[kTlOther] += float4(r, 0.0f);
    o[kTlCatch] = catch_, o[kTlSky] = sky;
    return;
  }

  const float3 p = eye + dir * h.t;
  PtMaterial m = materials[h.material];
  const float3 base = h.color != 0u ? ptLinear(h.color) : m.base.rgb;
  const float roughness = m.surface.x, metalness = m.surface.y, clearcoat = m.surface.z;
  const float3 ng = dot(h.ng, dir) > 0.0f ? -h.ng : h.ng;
  float3 n = h.ns;
  if (dot(n, ng) < 0.0f) n = -n;
  if (dot(n, -dir) <= 0.0f) n = ng;
  const float3 v = -dir;
  const float nv = max(dot(n, v), 1e-4f);
  const float coat = clearcoat * ptSchlick(0.04f, nv);
  const float3 fb = ptSchlick3(mix(float3(0.0337f), base, metalness), nv);
  const float3 matt = base * (1.0f - metalness) * (1.0f - fb);
  const float3 kDiff = (1.0f - coat) * matt;       // what multiplies (1/pi)∫ L cos
  const float3 kBase = (1.0f - coat) * fb;         // what multiplies the base lobe
  const float kCoat = coat;                        // and the clear coat's (roughness 0.03)
  const float3 origin = p + ng * kPtEps;
  float3 t, b;
  ptBasis(n, t, b);

  // The bits are compiled once per texel on a device: their rays are seeded by the pixel alone, so
  // every primary sample sees the same bits (no dithering across samples).
  PtRng brng;
  brng.s = ptHash(ptHash(tp.seed.x ^ 0xB175u) ^ pixel);
  // Ω: 3 cosine rays a cell, open by majority. Open = no piece hit (glass closes it).
  uint bits[8] = {0, 0, 0, 0, 0, 0, 0, 0};
  float open0 = 0.0f;
  for (uint c = 0; c < kTlCells; c++) {
    uint ring = c / 16u, sector = c % 16u, k = 0;
    for (uint r = 0; r < kTlRaysPerCell; r++) {
      float s2 = (float(ring) + brng.next()) / 16.0f;
      float ph = (float(sector) + brng.next()) / 16.0f * 2.0f * kPtPi;
      float sT = sqrt(s2), cT = sqrt(max(0.0f, 1.0f - s2));
      float3 l = normalize(t * (sT * cos(ph)) + b * (sT * sin(ph)) + n * cT);
      if (dot(l, ng) <= 0.0f) continue;  // the oracle's matt bounce stops here: closed, dark
      PtHit q = ptTrace(origin, l, u, scene, instances, meshes);
      if (!q.hit) k++;
    }
    open0 += float(k);
    if (k * 2u >= kTlRaysPerCell) bits[c / 32u] |= 1u << (c % 32u);
  }
  open0 /= float(kTlCells * kTlRaysPerCell);
  uint pop = 0;
  for (uint i = 0; i < 8; i++) pop += popcount(bits[i]);
  const float open1 = float(pop) / float(kTlCells);

  // Disks: 16 bits each (2 rings x 8 sectors over the disk's cap in (cos, angle)), 3 rays a bit.
  float3 diskDiff0 = 0.0f, diskDiff1 = 0.0f, diskDiff2 = 0.0f;
  float3 diskSpec1 = 0.0f, diskSpec2 = 0.0f;
  float diskOpen = 0.0f, diskBitsUsed = 0.0f;
  uint diskOn[4] = {0u, 0u, 0u, 0u};
  if (u.rig.w > 0.5f) {
    const float cap = 2.0f * kPtPi * (1.0f - u.rig.z);
    for (int i = 0; i < 4; i++) {
      if (u.lights[i].w <= 0.0f) continue;
      const float L = u.lights[i].w / (kPtPi * u.rig.y);
      float wd[16];
      uint on = 0;
      float maxD = 0.0f;
      for (uint k = 0; k < kTlDiskBits; k++) {
        float sumD = 0.0f, sumV = 0.0f;
        uint vis = 0;
        for (uint r = 0; r < kTlRaysPerBit; r++) {
          // 2 rings x 8 sectors: a neighbour's straight edge cuts a wide disk by angle (gate L1).
          float cu = (float(k / 8u) + brng.next()) / 2.0f;
          float au = (float(k % 8u) + brng.next()) / 8.0f;
          float3 l = ptAround(u.lights[i].xyz, 1.0f - cu * (1.0f - u.rig.z), 2.0f * kPtPi * au);
          float c = dot(n, l);
          float cd = max(c, 0.0f);
          float vv = (c > 0.0f) ? ptMean(ptShadow(origin, l, u, scene, instances, meshes, materials)) : 0.0f;
          sumD += cd;
          sumV += vv;
          vis += vv > 0.5f ? 1u : 0u;
          // V0: every ray its own.
          diskDiff0 += kDiff * (L * cap / float(kTlDiskBits * kTlRaysPerBit) / kPtPi) * vv * cd;
        }
        wd[k] = sumD / float(kTlRaysPerBit);
        maxD = max(maxD, wd[k]);
        if (vis * 2u >= kTlRaysPerBit) on |= 1u << k;
        diskOpen += sumV / float(kTlRaysPerBit);
        diskBitsUsed += 1.0f;
      }
      diskOn[i] = on;
      // Diffuse per bit: exact cosine weights for V1, 4-bit for V2 (one scale a disk).
      for (uint k = 0; k < kTlDiskBits; k++) {
        if (((on >> k) & 1u) == 0u) continue;
        const float a = L * cap / float(kTlDiskBits);
        diskDiff1 += kDiff * (a / kPtPi) * wd[k];
        diskDiff2 += kDiff * (a / kPtPi) * tlQuant(wd[k], maxD);
      }
    }
  }
  diskOpen = diskBitsUsed > 0.0f ? diskOpen / diskBitsUsed : 0.0f;

  // Indirect: cosine paths; those that hit a piece walk on as the oracle does.
  const uint M = max(tp.work.x, 1u);
  float3 ind = 0.0f;
  for (uint j = 0; j < M; j++) {
    float3 l = ptCosine(n, rng.next(), rng.next());
    if (dot(l, ng) <= 0.0f) continue;
    PtHit q = ptTrace(origin, l, u, scene, instances, meshes);
    if (!q.hit) continue;
    bool fs = false;
    float4 dc = 0.0f, ds = 0.0f;
    ind += tlWalk(origin, l, true, false, kTlDisksCounted, rng, u, scene, instances, meshes, materials, dc, ds, fs);
  }
  ind /= float(M);
  // The mean radiance of the closed directions, cosine-weighted (V3's stand-in for neighbours), over
  // the closed share the device knows: the bits' (open1), not the rays'.
  const float3 meanClosed = ind / max(1.0f - open1, 1.0f / float(kTlCells));

  // The two lobes: G samples each, binned into the cells (the per-cell lobe weight a lookup table
  // would hold), each also traced: open -> the world and disks (V0); closed -> the neighbour (exact).
  const uint G = min(max(tp.work.y, 1u), 32u);
  float hist[2][256];
  for (uint c = 0; c < kTlCells; c++) hist[0][c] = 0.0f, hist[1][c] = 0.0f;
  float3 specOpen0 = 0.0f, nbr[2] = {float3(0.0f), float3(0.0f)};
  // Each sample's cell and what it sees when it hits a piece (0 when it escapes): the neighbour term
  // of a bit variant counts only samples whose cell is closed, so open and closed partition the lobe.
  ushort sCell[64];
  float3 sRad[64];
  // The lobes' weight in each disk bit (what a per-bit table would hold): [lobe][disk * 16 + bit].
  float dh[2][64];
  for (uint k = 0; k < 64u; k++) dh[0][k] = 0.0f, dh[1][k] = 0.0f;
  for (uint lobe = 0; lobe < 2; lobe++) {
    const float rough = lobe == 0 ? 0.03f : roughness;
    for (uint g = 0; g < G; g++) {
      const uint si = lobe * 32u + min(g, 31u);
      sCell[si] = ushort(kTlCells), sRad[si] = float3(0.0f);
      float w;
      float u1 = rng.next(), u2 = rng.next();
      float3 l = ptGgx(n, v, rough, u1, u2, w);
      if (w <= 0.0f || dot(l, ng) <= 0.0f) continue;
      uint c = tlCell(l, n, t, b);
      sCell[si] = ushort(c);
      if (c < kTlCells) hist[lobe][c] += w / float(G);
      // Disk highlights only through open dome cells: a closed cell is a neighbour (one partition).
      const bool cellOpen = c < kTlCells && ((bits[c / 32u] >> (c % 32u)) & 1u) != 0u;
      if (u.rig.w > 0.5f && cellOpen) {
        for (uint i = 0; i < 4u; i++) {
          float cd = dot(l, u.lights[i].xyz);
          if (cd < u.rig.z || u.lights[i].w <= 0.0f) continue;
          float3 dt, db;
          ptBasis(u.lights[i].xyz, dt, db);
          uint row = min(uint((1.0f - cd) / (1.0f - u.rig.z) * 2.0f), 1u);
          float ph = atan2(dot(l, db), dot(l, dt));
          if (ph < 0.0f) ph += 2.0f * kPtPi;
          uint sec = min(uint(ph / (2.0f * kPtPi) * 8.0f), 7u);
          dh[lobe][i * 16u + row * 8u + sec] += w / float(G);
        }
      }
      PtHit q = ptTrace(origin, l, u, scene, instances, meshes);
      if (!q.hit) {
        float pdf;
        float3 disks = ptDisks(l, u, pdf);
        specOpen0 += (lobe == 0 ? float3(kCoat) : kBase) * w * (float3(u.rig.x) + disks) / float(G);
      } else {
        bool fs = false;
        float4 dc = 0.0f, ds = 0.0f;
        sRad[si] = w * tlWalk(origin, l, true, false, -1.0f, rng, u, scene, instances, meshes, materials, dc, ds, fs) / float(G);
        nbr[lobe] += sRad[si];
      }
    }
  }
  const float3 nbrExact = kCoat * nbr[0] + kBase * nbr[1];
  // Disk highlights: the bits' lobe weights times the disk's radiance; exact (V1) and 4-bit (V2).
  for (uint i = 0; i < 4u; i++) {
    if (u.rig.w < 0.5f || u.lights[i].w <= 0.0f) continue;
    const float L = u.lights[i].w / (kPtPi * u.rig.y);
    float maxS = 0.0f;
    for (uint k = 0; k < 16u; k++) maxS = max(maxS, ptMean(kCoat * dh[0][i * 16u + k] + kBase * dh[1][i * 16u + k]));
    for (uint k = 0; k < 16u; k++) {
      if (((diskOn[i] >> k) & 1u) == 0u) continue;
      const float3 sw = kCoat * dh[0][i * 16u + k] + kBase * dh[1][i * 16u + k];
      const float g = ptMean(sw);
      diskSpec1 += L * sw;
      diskSpec2 += g > 0.0f ? L * sw * (tlQuant(g, maxS) / g) : float3(0.0f);
    }
  }

  // Cell sums: the lobes over open and closed cells, exact (V1) and 4-bit (V2).
  float maxW[2] = {0.0f, 0.0f};
  for (uint c = 0; c < kTlCells; c++) maxW[0] = max(maxW[0], hist[0][c]), maxW[1] = max(maxW[1], hist[1][c]);
  float openW1[2] = {0, 0}, openW2[2] = {0, 0}, closedW2[2] = {0, 0};
  for (uint c = 0; c < kTlCells; c++) {
    const bool isOpen = ((bits[c / 32u] >> (c % 32u)) & 1u) != 0u;
    for (uint lobe = 0; lobe < 2; lobe++) {
      const float q = tlQuant(hist[lobe][c], maxW[lobe]);
      if (isOpen) openW1[lobe] += hist[lobe][c], openW2[lobe] += q;
      else closedW2[lobe] += q;
    }
  }

  // The neighbour term as a bit device would partition it: closed cells only, exact radiance (V1, V2;
  // and the clear coat's for V4). Samples that hit in an open cell add nothing here (they count as world).
  float3 nbrGated[2] = {float3(0.0f), float3(0.0f)};
  for (uint lobe = 0; lobe < 2u; lobe++)
    for (uint g = 0; g < G; g++) {
      const uint si = lobe * 32u + g, c = sCell[si];
      if (c < kTlCells && ((bits[c / 32u] >> (c % 32u)) & 1u) == 0u) nbrGated[lobe] += sRad[si];
    }
  const float3 nbrBits = kCoat * nbrGated[0] + kBase * nbrGated[1];

  // The variants.
  const float3 world = float3(u.rig.x);
  const float3 domeDiff0 = kDiff * world * open0;
  const float3 indDiff = kDiff * ind;
  const float3 v0 = domeDiff0 + diskDiff0 + indDiff + specOpen0 + nbrExact;
  const float3 specOpen1 = world * (kCoat * openW1[0] + kBase * openW1[1]) + diskSpec1;
  const float3 specOpen2 = world * (kCoat * openW2[0] + kBase * openW2[1]) + diskSpec2;
  const float3 v1 = kDiff * world * open1 + diskDiff1 + indDiff + specOpen1 + nbrBits;
  const float3 v2 = kDiff * world * open1 + diskDiff2 + indDiff + specOpen2 + nbrBits;
  const float3 nbrMean = meanClosed * (kCoat * closedW2[0] + kBase * closedW2[1]);
  const float3 v3 = v2 - nbrBits + nbrMean;
  const float3 v4 = v3 - meanClosed * kCoat * closedW2[0] + kCoat * nbrGated[0];
  o[kTlV0] += float4(v0, 0.0f);
  o[kTlV1] += float4(v1, 0.0f);
  o[kTlV2] += float4(v2, 0.0f);
  o[kTlV3] += float4(v3, 0.0f);
  o[kTlV4] += float4(v4, 0.0f);
  o[kTlDomeDiff] += float4(domeDiff0, 0.0f);
  o[kTlDiskDiff] += float4(diskDiff0, 0.0f);
  o[kTlIndDiff] += float4(indDiff, 0.0f);
  o[kTlSpecOpen] += float4(specOpen0, 0.0f);
  o[kTlSpecNbr] += float4(nbrExact, 0.0f);
  o[kTlOpen] += float4(open0, open1, 1.0f, diskOpen);
}

// ---- Gate L1: how many bits. Finest grids: dome 32 rings x 32 sectors = 1024 cells; each disk
// 8 rings x 16 sectors = 128 cells; TlParams::seed.z rays in each (odd; 3 when 0). Coarser grids are
// blocks of those cells. Dome N in {256, 1024} with six disk layouts (rings x sectors: 2x8, 1x16,
// 4x8, 2x16, 8x8, 4x16); V1's sum (exact lobe weights, indirect as V0), so only the stored light
// differs between grids. Three neighbour terms each: exact radiance in the closed cells (an SSR's
// best), the mean radiance of the closed cells from the stored indirect (ray-free), and the same
// per azimuth quadrant (ray-free, four stored colours instead of one).
//
// The bits are a texel's: compiled at the pixel centre's hit (its point and frame) when that is an
// opaque piece, so every primary of the pixel shares them, as every pixel a texel covers would.
// Coverage: TlParams::seed.w >> 16 levels a cell (1: a bit, open when at least half its rays are;
// 3: two bits, the open share rounded to thirds). seed.w & 0xffff seeds the bits' rays.
// Slots: grid (d * 6 + k) * 3 + m; then V0, the floor's two catchers, the opaque-first share.
constant uint kTlDomes = 2u, kTlLayouts = 6u, kTlModes = 3u;
constant uint kTlGrids = kTlDomes * kTlLayouts * kTlModes;
constant uint kTlAngSlots = kTlGrids + 4u;
constant uint kTlAngV0 = kTlGrids, kTlAngCatch = kTlGrids + 1u, kTlAngSky = kTlGrids + 2u, kTlAngOpaque = kTlGrids + 3u;

/// The fine dome cell (32 x 32) of a direction about n; 1024 when below.
inline uint tlFineCell(float3 l, float3 n, float3 t, float3 b) {
  float c = dot(l, n);
  if (c <= 0.0f) return 1024u;
  uint ring = min(uint((1.0f - c * c) * 32.0f), 31u);
  float phi = atan2(dot(l, b), dot(l, t));
  if (phi < 0.0f) phi += 2.0f * kPtPi;
  return ring * 32u + min(uint(phi / (2.0f * kPtPi) * 32.0f), 31u);
}

/// A cell's stored coverage from `open` of `total` rays: one bit (half or more open is open) or
/// `levels` + 1 steps.
inline float tlCover(uint open, uint total, uint levels) {
  if (levels == 0u) return float(open) / float(total);  // the raw open share, unquantised
  if (levels == 1u) return open * 2u >= total ? 1.0f : 0.0f;
  return rint(float(open) / float(total) * float(levels)) / float(levels);
}
/// The coverage of the dome block holding fine cell `fine` at level d (0: 16 x 16, 1: 32 x 32).
inline float tlDomeCov(thread const uchar* cnt, uint fine, uint d, uint rays, uint levels) {
  const uint shift = 1u - d, side = 1u << shift;
  const uint r0 = (fine / 32u) >> shift << shift, s0 = (fine % 32u) >> shift << shift;
  uint open = 0;
  for (uint r = r0; r < r0 + side; r++)
    for (uint s = s0; s < s0 + side; s++) open += cnt[r * 32u + s];
  return tlCover(open, side * side * rays, levels);
}
/// Disk layout k as a block of fine cells (rings merged, sectors merged) of the 8 x 16 grid.
inline uint2 tlDiskBlock(uint k) {
  const uint2 b[6] = {uint2(4u, 2u), uint2(8u, 1u), uint2(2u, 2u), uint2(4u, 1u), uint2(1u, 2u), uint2(2u, 1u)};
  return b[min(k, 5u)];
}
inline float tlDiskCov(thread const uchar* cnt, uint fine, uint k, uint rays, uint levels) {
  const uint2 blk = tlDiskBlock(k);
  const uint r0 = (fine / 16u) / blk.x * blk.x, s0 = (fine % 16u) / blk.y * blk.y;
  uint open = 0;
  for (uint r = r0; r < r0 + blk.x; r++)
    for (uint s = s0; s < s0 + blk.y; s++) open += cnt[r * 16u + s];
  return tlCover(open, blk.x * blk.y * rays, levels);
}
/// The facing normal of a hit seen along `dir`, as pathTrace takes it.
inline void tlFrame(PtHit h, float3 dir, thread float3& ng, thread float3& n) {
  ng = dot(h.ng, dir) > 0.0f ? -h.ng : h.ng;
  n = h.ns;
  if (dot(n, ng) < 0.0f) n = -n;
  if (dot(n, -dir) <= 0.0f) n = ng;
}

kernel void tallyAngular(constant PtUniforms& u [[buffer(0)]], metal::raytracing::instance_acceleration_structure scene [[buffer(1)]],
                         device const PtInstance* instances [[buffer(2)]], device const PtMesh* meshes [[buffer(3)]],
                         device const PtMaterial* materials [[buffer(4)]], device float4* out [[buffer(5)]], constant TlParams& tp [[buffer(6)]],
                         uint2 gid0 [[thread_position_in_grid]]) {
  const uint2 gid = uint2(gid0.x, gid0.y + tp.work.w);
  if (gid.x >= u.size.x || gid.y >= u.size.y) return;
  const uint pixel = gid.y * u.size.x + gid.x;
  device float4* o = out + size_t(pixel) * kTlAngSlots;
  PtRng rng;
  rng.s = ptHash(ptHash(ptHash(tp.seed.x ^ ptHash(tp.seed.y ^ 0xA9u)) ^ pixel) ^ (tp.work.z * 0x9E3779B9u + 0x5851F42Du));
  const bool centre = (tp.seed.w >> 31) != 0u;  // diagnostic: every primary through the pixel centre
  const float jx = rng.next(), jy = rng.next();
  const float sx = (float(gid.x) + (centre ? 0.5f : jx)) / float(u.size.x) * 2.0f - 1.0f;
  const float sy = 1.0f - (float(gid.y) + (centre ? 0.5f : jy)) / float(u.size.y) * 2.0f;
  const float3 eye = u.eye.xyz;
  const float3 dir = normalize(u.forward.xyz + u.right.xyz * (sx * u.eye.w * u.right.w) + u.up.xyz * (sy * u.eye.w));
  float4 catch_ = o[kTlAngCatch], sky = o[kTlAngSky];
  const uint rays = tp.seed.z > 0u ? min(tp.seed.z, 255u) : 3u;
  const uint levels = max((tp.seed.w >> 16) & 0xffu, 1u);
  bool floorSeen = false;

  PtHit h = ptTrace(eye, dir, u, scene, instances, meshes);
  float tf = (u.floorPlane.y > 0.5f && dir.y > 1e-6f) ? (u.floorPlane.x - eye.y) / dir.y : -1.0f;
  const bool floorFirst = tf > 1e-3f && (!h.hit || tf < h.t);
  const bool opaque = h.hit && !floorFirst && materials[h.material].surface.w < 0.5f;
  if (!opaque) {
    float3 r = 0.0f;
    float fs = 0.0f;
    for (uint k = 0; k < 16u; k++) {
      floorSeen = false;
      r += tlWalk(eye, dir, false, true, -1.0f, rng, u, scene, instances, meshes, materials, catch_, sky, floorSeen) / 16.0f;
      fs += floorSeen ? 1.0f / 16.0f : 0.0f;
    }
    for (uint k = 0; k <= kTlAngV0; k++) o[k] += float4(r, fs);
    o[kTlAngCatch] = catch_, o[kTlAngSky] = sky;
    return;
  }

  const float3 p = eye + dir * h.t;
  PtMaterial m = materials[h.material];
  const float3 base = h.color != 0u ? ptLinear(h.color) : m.base.rgb;
  const float roughness = m.surface.x, metalness = m.surface.y, clearcoat = m.surface.z;
  float3 ng, n;
  tlFrame(h, dir, ng, n);
  const float3 v = -dir;
  const float nv = max(dot(n, v), 1e-4f);
  const float coat = clearcoat * ptSchlick(0.04f, nv);
  const float3 fb = ptSchlick3(mix(float3(0.0337f), base, metalness), nv);
  const float3 matt = base * (1.0f - metalness) * (1.0f - fb);
  const float3 kDiff = (1.0f - coat) * matt, kBase = (1.0f - coat) * fb;
  const float kCoat = coat;
  const float3 origin = p + ng * kPtEps;
  float3 t, b;
  ptBasis(n, t, b);
  const float3 world = float3(u.rig.x);

  // The texel: the pixel centre's hit when that is an opaque piece, else this primary's own.
  float3 bOrigin = origin, bn = n, bng = ng;
  {
    const float3 dc = normalize(u.forward.xyz + u.right.xyz * (((float(gid.x) + 0.5f) / float(u.size.x) * 2.0f - 1.0f) * u.eye.w * u.right.w) +
                                u.up.xyz * ((1.0f - (float(gid.y) + 0.5f) / float(u.size.y) * 2.0f) * u.eye.w));
    PtHit hc = ptTrace(eye, dc, u, scene, instances, meshes);
    float tc = (u.floorPlane.y > 0.5f && dc.y > 1e-6f) ? (u.floorPlane.x - eye.y) / dc.y : -1.0f;
    if (hc.hit && !(tc > 1e-3f && tc < hc.t) && materials[hc.material].surface.w < 0.5f) {
      tlFrame(hc, dc, bng, bn);
      bOrigin = eye + dc * hc.t + bng * kPtEps;
    }
  }
  float3 bt, bb;
  ptBasis(bn, bt, bb);

  // Bits compiled once per texel: their rays seeded by the pixel (and the bit seed) alone.
  PtRng brng;
  brng.s = ptHash(ptHash(tp.seed.x ^ 0xB175u ^ ((tp.seed.w & 0xffffu) * 0x9E3779B9u)) ^ pixel);
  uchar vis[1024];
  float v0Open = 0.0f;  // V0: one stratified ray a fine cell from this primary's own point
  for (uint c = 0; c < 1024u; c++) {
    uint k = 0;
    for (uint r = 0; r < rays; r++) {
      float s2 = (float(c / 32u) + brng.next()) / 32.0f;
      float ph = (float(c % 32u) + brng.next()) / 32.0f * 2.0f * kPtPi;
      float sT = sqrt(s2), cT = sqrt(max(0.0f, 1.0f - s2));
      float3 l = normalize(bt * (sT * cos(ph)) + bb * (sT * sin(ph)) + bn * cT);
      if (dot(l, bng) <= 0.0f) continue;
      if (!ptTrace(bOrigin, l, u, scene, instances, meshes).hit) k++;
    }
    vis[c] = uchar(k);
    float s2 = (float(c / 32u) + rng.next()) / 32.0f;
    float ph = (float(c % 32u) + rng.next()) / 32.0f * 2.0f * kPtPi;
    float sT = sqrt(s2), cT = sqrt(max(0.0f, 1.0f - s2));
    float3 l = normalize(t * (sT * cos(ph)) + b * (sT * sin(ph)) + n * cT);
    if (dot(l, ng) > 0.0f && !ptTrace(origin, l, u, scene, instances, meshes).hit) v0Open += 1.0f / 1024.0f;
  }
  // Per grid: the dome's open share (diffuse), and its closed share per azimuth quadrant.
  float domeDiff[2], closedQ[2][4];
  for (uint d = 0; d < kTlDomes; d++) {
    const uint side = 1u << (1u - d), per = 32u / side;
    float open = 0.0f, openQ[4] = {0.0f, 0.0f, 0.0f, 0.0f};
    for (uint blk = 0; blk < per * per; blk++) {
      const uint fine = (blk / per) * side * 32u + (blk % per) * side;
      const float cv = tlDomeCov(vis, fine, d, rays, levels);
      open += cv;
      openQ[(fine % 32u) / 8u] += cv;
    }
    domeDiff[d] = open / float(per * per);
    for (uint q = 0; q < 4u; q++) closedQ[d][q] = 1.0f - openQ[q] / float(per * per / 4u);
  }

  // Disks: 8 x 16 fine cells each. Bits from the texel; V0 from this primary, one ray a cell.
  uchar dvis[4][128];
  float3 diskDiff[6] = {float3(0.0f), float3(0.0f), float3(0.0f), float3(0.0f), float3(0.0f), float3(0.0f)};
  float3 diskDiff0 = 0.0f;
  float3 diskDt[4], diskDb[4];
  if (u.rig.w > 0.5f) {
    const float cap = 2.0f * kPtPi * (1.0f - u.rig.z);
    for (uint i = 0; i < 4u; i++) {
      ptBasis(u.lights[i].xyz, diskDt[i], diskDb[i]);
      for (uint k = 0; k < 128u; k++) dvis[i][k] = 0;
      if (u.lights[i].w <= 0.0f) continue;
      const float L = u.lights[i].w / (kPtPi * u.rig.y);
      half cs[128];
      for (uint k = 0; k < 128u; k++) {
        uint open = 0;
        float csum = 0.0f;
        for (uint r = 0; r < rays; r++) {
          float cu = (float(k / 16u) + brng.next()) / 8.0f, au = (float(k % 16u) + brng.next()) / 16.0f;
          float3 l = ptAround(u.lights[i].xyz, 1.0f - cu * (1.0f - u.rig.z), 2.0f * kPtPi * au);
          csum += max(dot(n, l), 0.0f);  // the lobe table: this primary's normal
          if (dot(bn, l) > 0.0f && ptMean(ptShadow(bOrigin, l, u, scene, instances, meshes, materials)) > 0.5f) open++;
        }
        dvis[i][k] = uchar(open);
        cs[k] = half(csum / float(rays));
        float cu = (float(k / 16u) + rng.next()) / 8.0f, au = (float(k % 16u) + rng.next()) / 16.0f;
        float3 l = ptAround(u.lights[i].xyz, 1.0f - cu * (1.0f - u.rig.z), 2.0f * kPtPi * au);
        float c = dot(n, l);
        if (c > 0.0f) diskDiff0 += kDiff * (L * cap / 128.0f / kPtPi) * c * ptMean(ptShadow(origin, l, u, scene, instances, meshes, materials));
      }
      for (uint kk = 0; kk < kTlLayouts; kk++) {
        const uint2 blk = tlDiskBlock(kk);
        const uint K = 128u / (blk.x * blk.y);
        for (uint r0 = 0; r0 < 8u; r0 += blk.x)
          for (uint s0 = 0; s0 < 16u; s0 += blk.y) {
            const float cv = tlDiskCov(dvis[i], r0 * 16u + s0, kk, rays, levels);
            if (cv <= 0.0f) continue;
            float mc = 0.0f;
            for (uint r = r0; r < r0 + blk.x; r++)
              for (uint s = s0; s < s0 + blk.y; s++) mc += float(cs[r * 16u + s]);
            mc /= float(blk.x * blk.y);
            diskDiff[kk] += cv * kDiff * (L * cap / float(K) / kPtPi) * mc;
          }
      }
    }
  }

  // Indirect, as V0; also kept per azimuth quadrant of the texel's frame.
  const uint M = max(tp.work.x, 1u);
  float3 ind = 0.0f, indQ[4] = {float3(0.0f), float3(0.0f), float3(0.0f), float3(0.0f)};
  for (uint j = 0; j < M; j++) {
    float3 l = ptCosine(n, rng.next(), rng.next());
    if (dot(l, ng) <= 0.0f) continue;
    if (!ptTrace(origin, l, u, scene, instances, meshes).hit) continue;
    bool fs = false;
    float4 dc = 0.0f, ds = 0.0f;
    const float3 r = tlWalk(origin, l, true, false, kTlDisksCounted, rng, u, scene, instances, meshes, materials, dc, ds, fs);
    ind += r;
    float ph = atan2(dot(l, bb), dot(l, bt));
    if (ph < 0.0f) ph += 2.0f * kPtPi;
    indQ[min(uint(ph / (2.0f * kPtPi) * 4.0f), 3u)] += r;
  }
  ind /= float(M);
  for (uint q = 0; q < 4u; q++) indQ[q] /= float(M);
  const float3 indDiff = kDiff * ind;

  // The lobes: G samples each, kept (cell in the texel's frame, disk cells, weight) for the grids;
  // V0's highlights from this primary's own rays.
  const uint G = min(max(tp.work.y, 1u), 32u);
  ushort sCell[64];
  uchar sDisk[64][4];
  float sW[64];
  float3 sRad[64];  // what the sample sees when it hits a piece, times its weight; 0 when it escapes
  float3 spec0 = 0.0f, nbr = 0.0f;
  for (uint lobe = 0; lobe < 2u; lobe++) {
    const float rough = lobe == 0u ? 0.03f : roughness;
    for (uint g = 0; g < G; g++) {
      const uint s = lobe * 32u + g;
      sW[s] = 0.0f, sCell[s] = 1024, sRad[s] = float3(0.0f);
      for (uint i = 0; i < 4u; i++) sDisk[s][i] = 255;
      float w;
      float u1 = rng.next(), u2 = rng.next();
      float3 l = ptGgx(n, v, rough, u1, u2, w);
      if (w <= 0.0f || dot(l, ng) <= 0.0f) continue;
      sW[s] = w / float(G);
      sCell[s] = ushort(tlFineCell(l, bn, bt, bb));
      if (u.rig.w > 0.5f) {
        for (uint i = 0; i < 4u; i++) {
          float cd = dot(l, u.lights[i].xyz);
          if (cd < u.rig.z || u.lights[i].w <= 0.0f) continue;
          uint row = min(uint((1.0f - cd) / (1.0f - u.rig.z) * 8.0f), 7u);
          float ph = atan2(dot(l, diskDb[i]), dot(l, diskDt[i]));
          if (ph < 0.0f) ph += 2.0f * kPtPi;
          sDisk[s][i] = uchar(row * 16u + min(uint(ph / (2.0f * kPtPi) * 16.0f), 15u));
        }
      }
      const float3 kl = lobe == 0u ? float3(kCoat) : kBase;
      if (!ptTrace(origin, l, u, scene, instances, meshes).hit) {
        float pdf;
        spec0 += kl * sW[s] * (world + ptDisks(l, u, pdf));
      } else {
        bool fs = false;
        float4 dc = 0.0f, ds = 0.0f;
        sRad[s] = kl * sW[s] * tlWalk(origin, l, true, false, -1.0f, rng, u, scene, instances, meshes, materials, dc, ds, fs);
        nbr += sRad[s];
      }
    }
  }

  // The grids. A lobe sample counts as world (and the disks by their coverage) for its cell's open
  // share, and as a neighbour for the rest: one partition. A sample below the texel's dome (sCell
  // 1024) is closed.
  for (uint d = 0; d < kTlDomes; d++) {
    const float3 meanClosed = ind / max(1.0f - domeDiff[d], 1.0f / 1024.0f);
    float3 meanQ[4];
    for (uint q = 0; q < 4u; q++)
      meanQ[q] = closedQ[d][q] > 1.0f / 256.0f ? indQ[q] / (0.25f * closedQ[d][q]) : meanClosed;
    for (uint kk = 0; kk < kTlLayouts; kk++) {
      float3 spec = 0.0f, nbrExact = 0.0f, nbrMean = 0.0f, nbrQuad = 0.0f;
      for (uint lobe = 0; lobe < 2u; lobe++) {
        const float3 kl = lobe == 0u ? float3(kCoat) : kBase;
        for (uint g = 0; g < G; g++) {
          const uint s = lobe * 32u + g;
          if (sW[s] <= 0.0f) continue;
          const float cv = sCell[s] < 1024u ? tlDomeCov(vis, sCell[s], d, rays, levels) : 0.0f;
          float3 seen = world;
          for (uint i = 0; i < 4u; i++)
            if (sDisk[s][i] != 255) seen += tlDiskCov(dvis[i], sDisk[s][i], kk, rays, levels) * float3(u.lights[i].w / (kPtPi * u.rig.y));
          spec += cv * kl * sW[s] * seen;
          const float cl = 1.0f - cv;
          if (cl > 0.0f) {
            // Exact neighbours: a blocked sample estimates the mean radiance of the block's closed
            // directions (divided by the block's measured closed share), so the closed share is paid
            // the same way as by the mean and quad modes. Using sRad as is would weight it cl x closed
            // share and would peek at this ray's true visibility, which the bits do not store.
            const float closed = sCell[s] < 1024u ? 1.0f - tlDomeCov(vis, sCell[s], d, rays, 0u) : 1.0f;
            nbrExact += cl * sRad[s] / max(closed, 1.0f / 64.0f);
            nbrMean += cl * kl * sW[s] * meanClosed;
            const uint q = sCell[s] < 1024u ? (sCell[s] % 32u) / 8u : 0u;
            nbrQuad += cl * kl * sW[s] * meanQ[q];
          }
        }
      }
      const float3 common = kDiff * world * domeDiff[d] + diskDiff[kk] + indDiff + spec;
      const uint gi = (d * kTlLayouts + kk) * kTlModes;
      o[gi + 0u] += float4(common + nbrExact, 0.0f);
      o[gi + 1u] += float4(common + nbrMean, 0.0f);
      o[gi + 2u] += float4(common + nbrQuad, 0.0f);
    }
  }
  o[kTlAngV0] += float4(kDiff * world * v0Open + diskDiff0 + indDiff + spec0 + nbr, 0.0f);
  o[kTlAngOpaque] += float4(1.0f, 0.0f, 0.0f, 0.0f);
}
