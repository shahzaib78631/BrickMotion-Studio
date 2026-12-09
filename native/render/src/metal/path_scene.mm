#import "metal/path_impl.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <map>
#include <unordered_map>
#include <cstring>
#include "bmr/tolerances.h"

namespace bmr {

namespace {
MTLPrimitiveAccelerationStructureDescriptor* partDescriptor(const PartStructure& part) {
  auto geometry = [MTLAccelerationStructureTriangleGeometryDescriptor descriptor];
  geometry.vertexBuffer = part.vertices;
  geometry.vertexStride = sizeof(Vertex);
  geometry.vertexFormat = MTLAttributeFormatFloat3;
  geometry.indexBuffer = part.indices;
  geometry.indexType = MTLIndexTypeUInt32;
  geometry.triangleCount = part.triangles;
  geometry.opaque = YES;
  auto descriptor = [MTLPrimitiveAccelerationStructureDescriptor descriptor];
  descriptor.geometryDescriptors = @[geometry];
  return descriptor;
}

// ---------------------------------------------------------------------------------------------------------------------
// CCGE eligibility audit (BM_RTPT_CCGE_AUDIT=1, diagnostic only, changes nothing). "Certified Convex Glass Exit" needs a
// glass instance whose traced mesh is a sealed, convex, flat-shaded polyhedron with no other geometry in its interior;
// then the exit of a ray started inside it is the nearest plane crossing and the TLAS query can be skipped. This counts
// how many of the scene's glass instances qualify, per part, before any shader work.
struct CcgePartAudit {
  bool closed = false, convex = false, flat = false;
  uint32_t triangles = 0, planes = 0;
  uint32_t edges = 0, openEdges = 0, tJunctionEdges = 0, nonManifoldEdges = 0;  // welded directed edges
  uint32_t smoothTris = 0, planesViolated = 0;  // triangles whose vertex normals leave the face normal; faces something pokes through
  float worstOut = 0;                           // LDU: the furthest any vertex lies outside any face plane
  std::vector<simd_float4> plane;  // part space, outward: n.x <= w
  float lo[3] = {0, 0, 0}, hi[3] = {0, 0, 0};
};

CcgePartAudit ccgeAuditMesh(const RenderMesh& mesh) {
  CcgePartAudit a;
  a.triangles = static_cast<uint32_t>(mesh.indices.size() / 3);
  // Weld by quantised position (vertices are split per normal / colour).
  std::unordered_map<uint64_t, uint32_t> weld;
  std::vector<simd_float3> pos;
  std::vector<uint32_t> wid(mesh.vertices.size());
  auto q = [](float v) { return static_cast<int64_t>(std::llround(v * 1000.0)) & 0x1FFFFF; };
  for (size_t i = 0; i < mesh.vertices.size(); i++) {
    const Vertex& v = mesh.vertices[i];
    const uint64_t key = (uint64_t(q(v.px)) << 42) | (uint64_t(q(v.py)) << 21) | uint64_t(q(v.pz));
    auto it = weld.find(key);
    if (it == weld.end()) {
      it = weld.emplace(key, static_cast<uint32_t>(pos.size())).first;
      pos.push_back(simd_make_float3(v.px, v.py, v.pz));
    }
    wid[i] = it->second;
  }
  for (int k = 0; k < 3; k++) { a.lo[k] = 1e30f; a.hi[k] = -1e30f; }
  for (const simd_float3& p : pos)
    for (int k = 0; k < 3; k++) { a.lo[k] = std::min(a.lo[k], p[k]); a.hi[k] = std::max(a.hi[k], p[k]); }
  // Closed: each directed welded edge once, and its reverse once.
  std::unordered_map<uint64_t, int> directed;
  bool degenerateOnly = true;
  a.flat = true;
  std::vector<simd_float4> planes;
  for (size_t t = 0; t + 2 < mesh.indices.size(); t += 3) {
    const uint32_t w[3] = {wid[mesh.indices[t]], wid[mesh.indices[t + 1]], wid[mesh.indices[t + 2]]};
    if (w[0] == w[1] || w[1] == w[2] || w[0] == w[2]) continue;
    for (int e = 0; e < 3; e++) directed[(uint64_t(w[e]) << 32) | w[(e + 1) % 3]]++;
    simd_float3 g = simd_cross(pos[w[1]] - pos[w[0]], pos[w[2]] - pos[w[0]]);
    const float len = simd_length(g);
    if (len < 1e-6f) continue;
    degenerateOnly = false;
    g /= len;
    for (int e = 0; e < 3; e++) {
      const Vertex& v = mesh.vertices[mesh.indices[t + e]];
      if (simd_dot(simd_make_float3(v.nx, v.ny, v.nz), g) < 0.9999f) a.flat = false;
    }
    for (int e = 0; e < 3; e++) {
      const Vertex& v = mesh.vertices[mesh.indices[t + e]];
      if (simd_dot(simd_make_float3(v.nx, v.ny, v.nz), g) < 0.9999f) { a.smoothTris++; break; }
    }
    const float d = simd_dot(g, pos[w[0]]);
    bool dup = false;
    for (const simd_float4& p : planes)
      if (simd_dot(p.xyz, g) > 0.99999f && std::fabs(p.w - d) < 1e-3f) { dup = true; break; }
    if (!dup) planes.push_back(simd_make_float4(g, d));
  }
  a.closed = !degenerateOnly;
  a.edges = static_cast<uint32_t>(directed.size());
  for (const auto& [key, n] : directed) {
    const uint64_t rev = (key << 32) | (key >> 32);
    auto it = directed.find(rev);
    if (n > 1 || (it != directed.end() && it->second > 1)) { a.nonManifoldEdges++; a.closed = false; continue; }
    if (it != directed.end()) continue;
    a.openEdges++;
    a.closed = false;
    // T-junction: another welded vertex lies inside this edge, so the surface is sealed geometrically but its
    // triangulation does not pair edges (a crack-free LDraw join), versus a real hole.
    const simd_float3 p0 = pos[key >> 32], p1 = pos[key & 0xFFFFFFFFu];
    const simd_float3 d = p1 - p0;
    const float len2 = simd_dot(d, d);
    for (const simd_float3& v : pos) {
      const float s = simd_dot(v - p0, d) / len2;
      if (s <= 1e-4f || s >= 1 - 1e-4f) continue;
      if (simd_length(p0 + d * s - v) < 1e-3f) { a.tJunctionEdges++; break; }
    }
  }
  a.convex = !degenerateOnly;
  for (const simd_float4& p : planes) {
    float out = 0;
    for (const simd_float3& v : pos) out = std::max(out, simd_dot(p.xyz, v) - p.w);
    if (out > 0.01f) { a.convex = false; a.planesViolated++; }
    a.worstOut = std::max(a.worstOut, out);
  }
  a.planes = static_cast<uint32_t>(planes.size());
  a.plane = std::move(planes);
  return a;
}

// World AABB of the part's box under a 3x4 row transform.
void ccgeWorldBox(const float* m, const float* lo, const float* hi, float* outLo, float* outHi) {
  for (int r = 0; r < 3; r++) {
    float a = m[4 * r + 3], b = m[4 * r + 3];
    for (int c = 0; c < 3; c++) {
      const float x = m[4 * r + c] * lo[c], y = m[4 * r + c] * hi[c];
      a += std::min(x, y);
      b += std::max(x, y);
    }
    outLo[r] = a;
    outHi[r] = b;
  }
}

// Does a world triangle reach the open interior of a convex polytope (world planes)? Clip it by every plane, keeping
// the part strictly inside by `inset`; anything left with area means a foreign surface inside the glass.
bool ccgeTriangleInside(const simd_float3 tri[3], const std::vector<simd_float4>& planes, float inset) {
  std::vector<simd_float3> poly(tri, tri + 3), next;
  for (const simd_float4& p : planes) {
    next.clear();
    for (size_t i = 0; i < poly.size(); i++) {
      const simd_float3 a = poly[i], b = poly[(i + 1) % poly.size()];
      const float da = simd_dot(p.xyz, a) - (p.w - inset), db = simd_dot(p.xyz, b) - (p.w - inset);
      if (da < 0) next.push_back(a);
      if ((da < 0) != (db < 0)) next.push_back(a + (b - a) * (da / (da - db)));
    }
    poly.swap(next);
    if (poly.size() < 3) return false;
  }
  simd_float3 area = 0;
  for (size_t i = 1; i + 1 < poly.size(); i++) area += simd_cross(poly[i] - poly[0], poly[i + 1] - poly[0]);
  return simd_length(area) > 1e-4f;
}

void ccgeAudit(const Scene& scene, const PathInstances& all, const std::vector<PathInstance>& traced, MeshLibrary& meshes) {
  {
    // Positive control: a 20x8x20 box, 4 split vertices per face (as real meshes), must pass; a box with a stud
    // shaped bump (one vertex pushed out) must fail convexity.
    RenderMesh box;
    const float lo[3] = {-10, -8, -10}, hi[3] = {10, 0, 10};
    for (int a = 0; a < 3; a++)
      for (int side = 0; side < 2; side++) {
        const int u = (a + 1) % 3, v = (a + 2) % 3;
        const uint32_t base = static_cast<uint32_t>(box.vertices.size());
        for (int i = 0; i < 4; i++) {
          float p[3];
          p[a] = side ? hi[a] : lo[a];
          p[u] = (i == 1 || i == 2) ? hi[u] : lo[u];
          p[v] = (i == 2 || i == 3) ? hi[v] : lo[v];
          float nrm[3] = {0, 0, 0};
          nrm[a] = side ? 1.0f : -1.0f;
          box.vertices.push_back({p[0], p[1], p[2], nrm[0], nrm[1], nrm[2], 0});
        }
        const uint32_t tri[6] = {0, 1, 2, 0, 2, 3}, triRev[6] = {0, 2, 1, 0, 3, 2};
        for (int k = 0; k < 6; k++) box.indices.push_back(base + (side ? tri[k] : triRev[k]));
      }
    const CcgePartAudit ok = ccgeAuditMesh(box);
    RenderMesh bump = box;
    bump.vertices[0].px += 3.0f;  // one -x corner dented inward: its face tilts, the old corner pokes out of it
    const CcgePartAudit bad = ccgeAuditMesh(bump);
    std::fprintf(stderr, "[ccge-audit] self-test box closed %d convex %d flat %d planes %u | bent box convex %d\n", ok.closed, ok.convex,
                 ok.flat, ok.planes, bad.convex);
  }
  std::unordered_map<uint32_t, CcgePartAudit> parts;  // mesh index
  auto partOf = [&](uint32_t mesh) -> const CcgePartAudit& {
    auto it = parts.find(mesh);
    if (it != parts.end()) return it->second;
    const auto rm = pathMesh(meshes, all.parts[mesh]);
    CcgePartAudit a;
    if (rm) a = ccgeAuditMesh(*rm);
    return parts.emplace(mesh, std::move(a)).first->second;
  };
  const size_t n = traced.size();
  std::vector<std::array<float, 6>> box(n);
  for (size_t i = 0; i < n; i++) {
    const CcgePartAudit& a = partOf(traced[i].mesh);
    ccgeWorldBox(traced[i].model, a.lo, a.hi, box[i].data(), box[i].data() + 3);
  }
  // Every gate judged on its own for every glass instance (a failure at one gate does not hide the others).
  // Clearance is tested against the part's own box in part space (the smallest convex volume a certificate could ever
  // claim without the mesh being convex): which foreign instances put a triangle inside it, inset 0.01 LDU.
  struct Row { std::string name; uint32_t inst = 0, clearBox = 0, clearExact = 0; CcgePartAudit a; };
  std::map<uint32_t, Row> rows;
  uint32_t glass = 0, failConvex = 0, failClosed = 0, failFlat = 0, failClearBox = 0, failClearExact = 0, onlyClearance = 0;
  uint32_t combo[16] = {0};
  const bool perInstance = std::getenv("BM_RTPT_CCGE_AUDIT_INST") != nullptr;
  for (size_t i = 0; i < n; i++) {
    const Group& g = scene.groups[traced[i].material];
    if (!g.material.transparent() || g.placeholder) continue;
    glass++;
    const CcgePartAudit& a = partOf(traced[i].mesh);
    Row& row = rows[traced[i].mesh];
    if (row.inst == 0) { row.name = all.parts[traced[i].mesh]; row.a = a; }
    row.inst++;
    std::vector<size_t> touching;
    for (size_t j = 0; j < n; j++) {
      if (j == i) continue;
      bool apart = false;
      for (int k = 0; k < 3; k++) if (box[i][3 + k] < box[j][k] || box[j][3 + k] < box[i][k]) apart = true;
      if (!apart) touching.push_back(j);
    }
    const float* m = traced[i].model;
    std::vector<simd_float4> wp;  // the part box's six planes, world space
    for (int ax = 0; ax < 3; ax++)
      for (int side = 0; side < 2; side++) {
        simd_float3 nl = 0, on = 0;
        nl[ax] = side ? 1.0f : -1.0f;
        on[ax] = side ? a.hi[ax] : a.lo[ax];
        const simd_float3 ow = simd_make_float3(m[0] * on.x + m[1] * on.y + m[2] * on.z + m[3], m[4] * on.x + m[5] * on.y + m[6] * on.z + m[7],
                                                m[8] * on.x + m[9] * on.y + m[10] * on.z + m[11]);
        const simd_float3 nw = simd_normalize(simd_make_float3(m[0] * nl.x + m[1] * nl.y + m[2] * nl.z, m[4] * nl.x + m[5] * nl.y + m[6] * nl.z,
                                                               m[8] * nl.x + m[9] * nl.y + m[10] * nl.z));
        wp.push_back(simd_make_float4(nw, simd_dot(nw, ow)));
      }
    uint32_t intruders = 0;
    std::string intruderNames;
    for (size_t j : touching) {
      const auto rm = pathMesh(meshes, all.parts[traced[j].mesh]);
      if (!rm) continue;
      const float* mj = traced[j].model;
      auto tw = [&](const Vertex& v) {
        return simd_make_float3(mj[0] * v.px + mj[1] * v.py + mj[2] * v.pz + mj[3], mj[4] * v.px + mj[5] * v.py + mj[6] * v.pz + mj[7],
                                mj[8] * v.px + mj[9] * v.py + mj[10] * v.pz + mj[11]);
      };
      bool inside = false;
      for (size_t t = 0; t + 2 < rm->indices.size() && !inside; t += 3) {
        const simd_float3 tri[3] = {tw(rm->vertices[rm->indices[t]]), tw(rm->vertices[rm->indices[t + 1]]), tw(rm->vertices[rm->indices[t + 2]])};
        inside = ccgeTriangleInside(tri, wp, 0.01f);
      }
      if (inside) {
        intruders++;
        if (intruderNames.size() < 60) intruderNames += all.parts[traced[j].mesh] + " ";
      }
    }
    const bool clearBox = touching.empty(), clearExact = intruders == 0;
    if (clearBox) row.clearBox++;
    if (clearExact) row.clearExact++;
    failConvex += !a.convex;
    failClosed += !a.closed;
    failFlat += !a.flat;
    failClearBox += !clearBox;
    failClearExact += !clearExact;
    if (a.convex && a.closed && a.flat && !clearExact) onlyClearance++;
    combo[(!a.convex ? 1 : 0) | (!a.closed ? 2 : 0) | (!a.flat ? 4 : 0) | (!clearExact ? 8 : 0)]++;
    if (perInstance)
      std::fprintf(stderr, "[ccge-audit] inst %4zu %-12s box-touching %3zu intruding %3u  %s\n", i, all.parts[traced[i].mesh].c_str(),
                   touching.size(), intruders, intruderNames.c_str());
  }
  std::fprintf(stderr, "[ccge-audit] traced instances %zu, glass instances %u\n", n, glass);
  std::fprintf(stderr, "[ccge-audit] fails (each gate alone): non-convex %u, open %u, smooth-shaded %u, clearance(box touch) %u, clearance(exact, part box) %u; fail only clearance %u\n",
               failConvex, failClosed, failFlat, failClearBox, failClearExact, onlyClearance);
  std::fprintf(stderr, "[ccge-audit] failure combinations (C=non-convex O=open S=smooth X=intruded):");
  for (int c = 0; c < 16; c++)
    if (combo[c]) std::fprintf(stderr, " %s%s%s%s=%u", c & 1 ? "C" : "", c & 2 ? "O" : "", c & 4 ? "S" : "", c & 8 ? "X" : "", c ? combo[c] : 0);
  std::fprintf(stderr, "\n");
  std::vector<Row> sorted;
  for (auto& [k, r] : rows) sorted.push_back(r);
  std::sort(sorted.begin(), sorted.end(), [](const Row& a, const Row& b) { return a.inst > b.inst; });
  std::fprintf(stderr, "[ccge-audit]   part          inst   tris | faces  out-faces worst-out(LDU) | edges   open  T-junct  non-manif | smooth-tris | box-clear exact-clear\n");
  for (const Row& r : sorted)
    std::fprintf(stderr, "[ccge-audit]   %-12s %5u %6u | %5u %9u %13.2f | %5u %6u %8u %10u | %11u | %9u %11u\n", r.name.c_str(), r.inst, r.a.triangles,
                 r.a.planes, r.a.planesViolated, r.a.worstOut, r.a.edges, r.a.openEdges, r.a.tJunctionEdges, r.a.nonManifoldEdges,
                 r.a.smoothTris, r.clearBox, r.clearExact);
}
}  // namespace

std::unique_ptr<PathScene> PathScene::create(std::string* error) {
  auto fail = [&](const char* why) {
    if (error) *error = why;
    return std::unique_ptr<PathScene>();
  };
  Device* device = sharedDevice();
  if (!device) return fail("no Metal device, or its shaders do not compile");
  const char* force = std::getenv("BM_FORCE_NO_RT");
  if (!device->device.supportsRaytracing || (force && std::strcmp(force, "1") == 0)) return fail("this Mac cannot ray-trace from compute");
  auto impl = std::make_unique<Impl>();
  impl->device = device;
  return std::unique_ptr<PathScene>(new PathScene(std::move(impl)));
}

PathScene::PathScene(std::unique_ptr<Impl> impl) : impl_(std::move(impl)) {}
PathScene::~PathScene() = default;
PathSceneStats PathScene::stats() const { return impl_->stats; }

void PathScene::Impl::buildParts(const std::vector<std::string>& parts, MeshLibrary& meshes) {
  std::vector<uint32_t> fresh;
  for (const std::string& name : parts) {
    if (structureOf.count(name)) continue;
    const auto mesh = pathMesh(meshes, name);
    if (!mesh || mesh->indices.size() < 3) {
      structureOf[name] = UINT32_MAX;
      continue;
    }
    PartStructure part;
    part.vertices = [device->device newBufferWithBytes:mesh->vertices.data() length:mesh->vertices.size() * sizeof(Vertex) options:MTLResourceStorageModeShared];
    part.indices = [device->device newBufferWithBytes:mesh->indices.data() length:mesh->indices.size() * sizeof(uint32_t) options:MTLResourceStorageModeShared];
    part.triangles = static_cast<uint32_t>(mesh->indices.size() / 3);
    structureOf[name] = static_cast<uint32_t>(structures.size());
    fresh.push_back(static_cast<uint32_t>(structures.size()));
    structures.push_back(part);
  }
  if (fresh.empty()) return;
  // Built, then compacted: a part's structure is kept for the whole run.
  std::vector<MTLPrimitiveAccelerationStructureDescriptor*> descriptors;
  id<MTLBuffer> sizes = [device->device newBufferWithLength:fresh.size() * sizeof(uint32_t) options:MTLResourceStorageModeShared];
  id<MTLCommandBuffer> commands = [device->queue commandBuffer];
  id<MTLAccelerationStructureCommandEncoder> encoder = [commands accelerationStructureCommandEncoder];
  std::vector<id<MTLBuffer>> scratch;
  for (size_t i = 0; i < fresh.size(); i++) {
    PartStructure& part = structures[fresh[i]];
    auto descriptor = partDescriptor(part);
    descriptors.push_back(descriptor);
    const MTLAccelerationStructureSizes need = [device->device accelerationStructureSizesWithDescriptor:descriptor];
    part.structure = [device->device newAccelerationStructureWithSize:need.accelerationStructureSize];
    scratch.push_back([device->device newBufferWithLength:std::max<NSUInteger>(need.buildScratchBufferSize, 16) options:MTLResourceStorageModePrivate]);
    [encoder buildAccelerationStructure:part.structure descriptor:descriptor scratchBuffer:scratch.back() scratchBufferOffset:0];
    [encoder writeCompactedAccelerationStructureSize:part.structure toBuffer:sizes offset:i * sizeof(uint32_t)];
  }
  [encoder endEncoding];
  [commands commit];
  [commands waitUntilCompleted];
  commands = [device->queue commandBuffer];
  encoder = [commands accelerationStructureCommandEncoder];
  const uint32_t* compacted = static_cast<const uint32_t*>(sizes.contents);
  for (size_t i = 0; i < fresh.size(); i++) {
    PartStructure& part = structures[fresh[i]];
    id<MTLAccelerationStructure> small = [device->device newAccelerationStructureWithSize:compacted[i]];
    [encoder copyAndCompactAccelerationStructure:part.structure toAccelerationStructure:small];
    part.structure = small;
  }
  [encoder endEncoding];
  [commands commit];
  [commands waitUntilCompleted];
  stats.partStructuresBuilt += static_cast<uint32_t>(fresh.size());
}

void PathScene::Impl::prepareInto(const Scene& scene, MeshLibrary& meshes, id<MTLCommandBuffer> commands, int slot, bool fastBuild,
                                  const std::vector<uint8_t>* pieceMasks,
                                  const std::vector<LiftedPrevInstance>* liftedPrev,
                                  const std::vector<LiftedPrevInstance>* prebakeSeat) {
  const int ring = ((slot % kRingSlots) + kRingSlots) % kRingSlots;
  const PathInstances all = pathInstances(scene);
  buildParts(all.parts, meshes);
  const auto start = std::chrono::steady_clock::now();
  traced.clear();
  tracedStructure.clear();
  traced.reserve(all.instances.size());
  tracedStructure.reserve(all.instances.size());
  for (const PathInstance& in : all.instances) {
    const uint32_t structure = structureOf.at(all.parts[in.mesh]);
    if (structure == UINT32_MAX) continue;
    traced.push_back(in);
    tracedStructure.push_back(structure);
  }
  stats.instances = static_cast<uint32_t>(traced.size());
  {
    static bool ccgeAudited = false;
    const char* audit = std::getenv("BM_RTPT_CCGE_AUDIT");
    if (!ccgeAudited && audit && audit[0] == '1') {
      ccgeAudited = true;
      ccgeAudit(scene, all, traced, meshes);
    }
  }
  if (std::getenv("BM_STORE_CENSUS")) {
    // Foundation test 3: how many light-store records the whole model needs (every surface, seen or not): the
    // distinct (piece, cell, normal bin) keys of points spaced at a quarter cell over every triangle.
    static bool counted = false;
    if (!counted) {
      counted = true;
      double area = 0;
      for (const float cell : {0.5f, 1.0f, 2.0f, 4.0f}) {
        std::vector<uint64_t> keys;
        size_t distinct = 0;
        const float step = cell * 0.5f;
        for (size_t i = 0; i < traced.size(); i++) {
          keys.clear();
          const auto rm = pathMesh(meshes, all.parts[traced[i].mesh]);
          if (!rm) continue;
          const float* m = traced[i].model;
          auto xf = [&](float x, float y, float z, float w, float* o) {
            for (int r = 0; r < 3; r++) o[r] = m[r * 4] * x + m[r * 4 + 1] * y + m[r * 4 + 2] * z + m[r * 4 + 3] * w;
          };
          for (size_t t = 0; t + 2 < rm->indices.size(); t += 3) {
            float a[3], b[3], c[3];
            const auto& va = rm->vertices[rm->indices[t]];
            const auto& vb = rm->vertices[rm->indices[t + 1]];
            const auto& vc = rm->vertices[rm->indices[t + 2]];
            xf(va.px, va.py, va.pz, 1, a), xf(vb.px, vb.py, vb.pz, 1, b), xf(vc.px, vc.py, vc.pz, 1, c);
            float e1[3] = {b[0] - a[0], b[1] - a[1], b[2] - a[2]}, e2[3] = {c[0] - a[0], c[1] - a[1], c[2] - a[2]};
            float nx = e1[1] * e2[2] - e1[2] * e2[1], ny = e1[2] * e2[0] - e1[0] * e2[2], nz = e1[0] * e2[1] - e1[1] * e2[0];
            const float len = std::sqrt(nx * nx + ny * ny + nz * nz);
            if (len <= 0) continue;
            if (cell == 0.5f) area += 0.5 * len;
            nx /= len, ny /= len, nz /= len;
            const int nb = std::clamp(int(std::lround(nx * 1.5f)) + 2, 0, 4) * 25 + std::clamp(int(std::lround(ny * 1.5f)) + 2, 0, 4) * 5 +
                           std::clamp(int(std::lround(nz * 1.5f)) + 2, 0, 4);
            const float l1 = std::sqrt(e1[0] * e1[0] + e1[1] * e1[1] + e1[2] * e1[2]), l2 = std::sqrt(e2[0] * e2[0] + e2[1] * e2[1] + e2[2] * e2[2]);
            const int n1 = std::max(1, int(std::ceil(l1 / step))), n2 = std::max(1, int(std::ceil(l2 / step)));
            for (int ii = 0; ii <= n1; ii++)
              for (int jj = 0; jj <= n2; jj++) {
                const float s1 = float(ii) / n1, s2 = float(jj) / n2;
                if (s1 + s2 > 1.0f) continue;
                const float px = a[0] + e1[0] * s1 + e2[0] * s2, py = a[1] + e1[1] * s1 + e2[1] * s2, pz = a[2] + e1[2] * s1 + e2[2] * s2;
                const uint64_t cx = uint64_t(int64_t(std::floor(px / cell)) & 0xFFFF), cy = uint64_t(int64_t(std::floor(py / cell)) & 0xFFFF),
                               cz = uint64_t(int64_t(std::floor(pz / cell)) & 0xFFFF);
                keys.push_back((uint64_t(nb) << 48) ^ (cx << 32) ^ (cy << 16) ^ cz);
              }
          }
          std::sort(keys.begin(), keys.end());
          distinct += size_t(std::unique(keys.begin(), keys.end()) - keys.begin());
        }
        std::fprintf(stderr, "[store-census] %zu instances, surface %.0f LDU^2; cell %.1f LDU: %zu records (%.0f MB at 16 B, %.0f MB at 32 B)\n",
                     traced.size(), area, cell, distinct, distinct * 16.0 / 1048576.0, distinct * 32.0 / 1048576.0);
      }
    }
  }
  origin = scene.origin;
  floorY = static_cast<float>((scene.bounds.empty() ? 0.0 : scene.bounds.max.y - scene.origin.y) + kFloorLift);

  id<MTLDevice> dev = device->device;
  auto ensureBuf = [&](id<MTLBuffer> __strong& buf, size_t needBytes, MTLResourceOptions opts) -> id<MTLBuffer> {
    if (needBytes == 0) return nil;
    if (!buf || buf.length < needBytes) {
      const size_t grown = std::max<size_t>(needBytes + needBytes / 4, 256);
      buf = [dev newBufferWithLength:grown options:opts];
    }
    return buf;
  };

  if (scene.groups.empty()) {
    materialTable = nil;
  } else {
    const size_t matBytes = scene.groups.size() * sizeof(PtMaterialGpu);
    materialTable = ensureBuf(materialTableRing[ring], matBytes, MTLResourceStorageModeShared);
    auto* dst = static_cast<PtMaterialGpu*>(materialTable.contents);
    for (size_t gi = 0; gi < scene.groups.size(); gi++) {
      const Group& g = scene.groups[gi];
      const Material& m = g.material;
      const float kind = g.placeholder ? 2.0f : m.transparent() ? 1.0f : 0.0f;
      dst[gi] = {simd_make_float4(m.base[0], m.base[1], m.base[2], m.alpha),
                 simd_make_float4(m.roughness, m.metalness, m.clearcoat, kind)};
    }
  }

  if (structures.empty()) {
    meshTable = nil;
  } else {
    if (!meshTableRing[ring] || meshTableCount[ring] != structures.size()) {
      const size_t meshBytes = structures.size() * sizeof(PtMeshGpu);
      meshTableRing[ring] = ensureBuf(meshTableRing[ring], meshBytes, MTLResourceStorageModeShared);
      auto* dst = static_cast<PtMeshGpu*>(meshTableRing[ring].contents);
      for (size_t i = 0; i < structures.size(); i++) {
        dst[i] = {structures[i].vertices.gpuAddress, structures[i].indices.gpuAddress};
      }
      meshTableCount[ring] = structures.size();
    }
    meshTable = meshTableRing[ring];
  }

  if (traced.empty()) {
    instanceTable = nil;
    instanceDescriptors = nil;
    instances = nil;
    moverInstances = nil;
    moverCount = 0;
    seatInstances = nil;
    seatCount = 0;
    liftInstances = nil;
    liftCount = 0;
    prebakeInstances = nil;
    prebakeCount = 0;
  } else {
    const size_t tableBytes = traced.size() * sizeof(PtInstanceGpu);
    instanceTable = ensureBuf(instanceTableRing[ring], tableBytes, MTLResourceStorageModeShared);
    auto* tableDst = static_cast<PtInstanceGpu*>(instanceTable.contents);

    const size_t descBytes = traced.size() * sizeof(MTLAccelerationStructureInstanceDescriptor);
    instanceDescriptors = ensureBuf(instanceDescRing[ring], descBytes, MTLResourceStorageModeShared);
    auto* descDst = static_cast<MTLAccelerationStructureInstanceDescriptor*>(instanceDescriptors.contents);

    std::vector<MTLAccelerationStructureInstanceDescriptor> moverDescs;
    std::vector<MTLAccelerationStructureInstanceDescriptor> seatDescs;
    const bool useMasks = pieceMasks && !pieceMasks->empty();
    for (size_t i = 0; i < traced.size(); i++) {
      const float* m = traced[i].model;
      const simd_float3 c0 = simd_make_float3(m[0], m[4], m[8]);
      const simd_float3 c1 = simd_make_float3(m[1], m[5], m[9]);
      const simd_float3 c2 = simd_make_float3(m[2], m[6], m[10]);
      const float sign = simd_dot(c0, simd_cross(c1, c2)) < 0 ? -1.0f : 1.0f;
      PtInstanceGpu& g = tableDst[i];
      for (int r = 0; r < 3; r++) g.row[r] = simd_make_float4(m[4 * r], m[4 * r + 1], m[4 * r + 2], m[4 * r + 3]);
      g.ncol[0] = simd_make_float4(simd_cross(c1, c2) * sign, 0);
      g.ncol[1] = simd_make_float4(simd_cross(c2, c0) * sign, 0);
      g.ncol[2] = simd_make_float4(simd_cross(c0, c1) * sign, 0);
      g.structure = tracedStructure[i];
      g.material = traced[i].material;
      g.piece = traced[i].piece;
      g.pad = 0;

      MTLAccelerationStructureInstanceDescriptor d{};
      for (int c = 0; c < 4; c++) d.transformationMatrix.columns[c] = MTLPackedFloat3Make(m[c], m[4 + c], m[8 + c]);
      d.options = MTLAccelerationStructureInstanceOptionOpaque;
      if (useMasks) {
        d.mask = (traced[i].piece < pieceMasks->size()) ? (*pieceMasks)[traced[i].piece] : 0x02u;
      } else {
        d.mask = 0xFFu;
      }
      d.intersectionFunctionTableOffset = 0;
      d.accelerationStructureIndex = tracedStructure[i];
      descDst[i] = d;
      if (useMasks) {
        if (d.mask == 0x01u) moverDescs.push_back(d);
        else if (d.mask == 0x04u) seatDescs.push_back(d);
      }
    }

    NSMutableArray<id<MTLAccelerationStructure>>* partsArr = [NSMutableArray arrayWithCapacity:structures.size()];
    for (const PartStructure& p : structures) [partsArr addObject:p.structure];
    auto descriptor = [MTLInstanceAccelerationStructureDescriptor descriptor];
    descriptor.instancedAccelerationStructures = partsArr;
    descriptor.instanceCount = traced.size();
    descriptor.instanceDescriptorBuffer = instanceDescriptors;
    descriptor.instanceDescriptorType = MTLAccelerationStructureInstanceDescriptorTypeDefault;
    descriptor.usage = fastBuild ? MTLAccelerationStructureUsagePreferFastBuild : MTLAccelerationStructureUsageNone;
    const MTLAccelerationStructureSizes need = [dev accelerationStructureSizesWithDescriptor:descriptor];
    if (!tlasRing[ring] || tlasCap[ring] < need.accelerationStructureSize) {
      const NSUInteger grown = std::max<NSUInteger>(need.accelerationStructureSize + need.accelerationStructureSize / 4, 256);
      tlasRing[ring] = [dev newAccelerationStructureWithSize:grown];
      tlasCap[ring] = grown;
    }
    instances = tlasRing[ring];
    id<MTLBuffer> scratch = ensureBuf(tlasScratchRing[ring], std::max<size_t>(need.buildScratchBufferSize, 16), MTLResourceStorageModePrivate);

    auto prepSubTlas = [&](const std::vector<MTLAccelerationStructureInstanceDescriptor>& subDescs,
                           id<MTLAccelerationStructure> __strong& slotAs, NSUInteger& slotCap,
                           id<MTLBuffer> __strong& slotScratch, id<MTLBuffer> __strong& slotDescBuf,
                           id<MTLAccelerationStructure> __strong& outAs, uint32_t& outCount,
                           MTLInstanceAccelerationStructureDescriptor* __strong& outDesc,
                           id<MTLBuffer> __strong& outScratch) {
      outCount = static_cast<uint32_t>(subDescs.size());
      if (subDescs.empty()) {
        outAs = nil;
        outDesc = nil;
        outScratch = nil;
        return;
      }
      const size_t bytes = subDescs.size() * sizeof(MTLAccelerationStructureInstanceDescriptor);
      id<MTLBuffer> db = ensureBuf(slotDescBuf, bytes, MTLResourceStorageModeShared);
      std::memcpy(db.contents, subDescs.data(), bytes);
      auto sd = [MTLInstanceAccelerationStructureDescriptor descriptor];
      sd.instancedAccelerationStructures = partsArr;
      sd.instanceCount = subDescs.size();
      sd.instanceDescriptorBuffer = db;
      sd.instanceDescriptorType = MTLAccelerationStructureInstanceDescriptorTypeDefault;
      sd.usage = MTLAccelerationStructureUsagePreferFastBuild;
      const MTLAccelerationStructureSizes sn = [dev accelerationStructureSizesWithDescriptor:sd];
      if (!slotAs || slotCap < sn.accelerationStructureSize) {
        const NSUInteger grown = std::max<NSUInteger>(sn.accelerationStructureSize + sn.accelerationStructureSize / 4, 256);
        slotAs = [dev newAccelerationStructureWithSize:grown];
        slotCap = grown;
      }
      outAs = slotAs;
      outDesc = sd;
      outScratch = ensureBuf(slotScratch, std::max<size_t>(sn.buildScratchBufferSize, 16), MTLResourceStorageModePrivate);
    };

    MTLInstanceAccelerationStructureDescriptor* moverDesc = nil;
    id<MTLBuffer> moverScratch = nil;
    prepSubTlas(moverDescs, moverTlasRing[ring], moverTlasCap[ring], moverScratchRing[ring], moverDescRing[ring],
                moverInstances, moverCount, moverDesc, moverScratch);

    MTLInstanceAccelerationStructureDescriptor* seatDesc = nil;
    id<MTLBuffer> seatScratch = nil;
    prepSubTlas(seatDescs, seatTlasRing[ring], seatTlasCap[ring], seatScratchRing[ring], seatDescRing[ring],
                seatInstances, seatCount, seatDesc, seatScratch);

    std::vector<MTLAccelerationStructureInstanceDescriptor> liftDescs;
    if (liftedPrev && !liftedPrev->empty()) {
      liftDescs.reserve(liftedPrev->size());
      for (const LiftedPrevInstance& lp : *liftedPrev) {
        auto it = structureOf.find(lp.part);
        if (it == structureOf.end() || it->second == UINT32_MAX) continue;
        MTLAccelerationStructureInstanceDescriptor ld{};
        for (int c = 0; c < 4; c++) {
          ld.transformationMatrix.columns[c] = MTLPackedFloat3Make(lp.model[c], lp.model[4 + c], lp.model[8 + c]);
        }
        ld.options = MTLAccelerationStructureInstanceOptionOpaque;
        ld.mask = 0x08u;
        ld.intersectionFunctionTableOffset = 0;
        ld.accelerationStructureIndex = it->second;
        liftDescs.push_back(ld);
      }
    }
    MTLInstanceAccelerationStructureDescriptor* liftDesc = nil;
    id<MTLBuffer> liftScratch = nil;
    prepSubTlas(liftDescs, liftTlasRing[ring], liftTlasCap[ring], liftScratchRing[ring], liftDescRing[ring],
                liftInstances, liftCount, liftDesc, liftScratch);

    std::vector<MTLAccelerationStructureInstanceDescriptor> prebakeDescs;
    if (prebakeSeat && !prebakeSeat->empty()) {
      prebakeDescs.reserve(prebakeSeat->size());
      for (const LiftedPrevInstance& pb : *prebakeSeat) {
        auto it = structureOf.find(pb.part);
        if (it == structureOf.end() || it->second == UINT32_MAX) continue;
        MTLAccelerationStructureInstanceDescriptor pd{};
        for (int c = 0; c < 4; c++) {
          pd.transformationMatrix.columns[c] = MTLPackedFloat3Make(pb.model[c], pb.model[4 + c], pb.model[8 + c]);
        }
        pd.options = MTLAccelerationStructureInstanceOptionOpaque;
        pd.mask = 0x04u;
        pd.intersectionFunctionTableOffset = 0;
        pd.accelerationStructureIndex = it->second;
        prebakeDescs.push_back(pd);
      }
    }
    MTLInstanceAccelerationStructureDescriptor* prebakeDesc = nil;
    id<MTLBuffer> prebakeScratch = nil;
    prepSubTlas(prebakeDescs, prebakeTlasRing[ring], prebakeTlasCap[ring], prebakeScratchRing[ring], prebakeDescRing[ring],
                prebakeInstances, prebakeCount, prebakeDesc, prebakeScratch);

    auto encodeBuilds = [&](id<MTLCommandBuffer> cb) {
      id<MTLAccelerationStructureCommandEncoder> encoder = [cb accelerationStructureCommandEncoder];
      [encoder buildAccelerationStructure:instances descriptor:descriptor scratchBuffer:scratch scratchBufferOffset:0];
      if (moverInstances && moverDesc) {
        [encoder buildAccelerationStructure:moverInstances descriptor:moverDesc scratchBuffer:moverScratch scratchBufferOffset:0];
      }
      if (seatInstances && seatDesc) {
        [encoder buildAccelerationStructure:seatInstances descriptor:seatDesc scratchBuffer:seatScratch scratchBufferOffset:0];
      }
      if (liftInstances && liftDesc) {
        [encoder buildAccelerationStructure:liftInstances descriptor:liftDesc scratchBuffer:liftScratch scratchBufferOffset:0];
      }
      if (prebakeInstances && prebakeDesc) {
        [encoder buildAccelerationStructure:prebakeInstances descriptor:prebakeDesc scratchBuffer:prebakeScratch scratchBufferOffset:0];
      }
      [encoder endEncoding];
    };

    if (commands != nil) {
      encodeBuilds(commands);
    } else {
      id<MTLCommandBuffer> syncCmd = [device->queue commandBuffer];
      encodeBuilds(syncCmd);
      [syncCmd commit];
      [syncCmd waitUntilCompleted];
    }
  }
  stats.instanceBuildMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
}

void PathScene::prepare(const Scene& scene, MeshLibrary& meshes) {
  impl_->prepareInto(scene, meshes, nil, 0, false);
}

}  // namespace bmr
