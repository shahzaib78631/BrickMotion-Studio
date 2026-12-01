#import "metal/path_impl.h"

#include <chrono>
#include <cstdlib>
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
                                  const std::vector<uint8_t>* pieceMasks) {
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
  } else {
    const size_t tableBytes = traced.size() * sizeof(PtInstanceGpu);
    instanceTable = ensureBuf(instanceTableRing[ring], tableBytes, MTLResourceStorageModeShared);
    auto* tableDst = static_cast<PtInstanceGpu*>(instanceTable.contents);

    const size_t descBytes = traced.size() * sizeof(MTLAccelerationStructureInstanceDescriptor);
    instanceDescriptors = ensureBuf(instanceDescRing[ring], descBytes, MTLResourceStorageModeShared);
    auto* descDst = static_cast<MTLAccelerationStructureInstanceDescriptor*>(instanceDescriptors.contents);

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
      g.pad[0] = g.pad[1] = 0;

      MTLAccelerationStructureInstanceDescriptor d{};
      for (int c = 0; c < 4; c++) d.transformationMatrix.columns[c] = MTLPackedFloat3Make(m[c], m[4 + c], m[8 + c]);
      d.options = MTLAccelerationStructureInstanceOptionOpaque;
      if (pieceMasks && !pieceMasks->empty()) {
        d.mask = (traced[i].piece < pieceMasks->size()) ? (*pieceMasks)[traced[i].piece] : 0x02u;
      } else {
        d.mask = 0xFFu;
      }
      d.intersectionFunctionTableOffset = 0;
      d.accelerationStructureIndex = tracedStructure[i];
      descDst[i] = d;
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

    if (commands != nil) {
      id<MTLAccelerationStructureCommandEncoder> encoder = [commands accelerationStructureCommandEncoder];
      [encoder buildAccelerationStructure:instances descriptor:descriptor scratchBuffer:scratch scratchBufferOffset:0];
      [encoder endEncoding];
    } else {
      id<MTLCommandBuffer> syncCmd = [device->queue commandBuffer];
      id<MTLAccelerationStructureCommandEncoder> encoder = [syncCmd accelerationStructureCommandEncoder];
      [encoder buildAccelerationStructure:instances descriptor:descriptor scratchBuffer:scratch scratchBufferOffset:0];
      [encoder endEncoding];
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
