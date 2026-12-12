// Private to bmrender's Metal half: what the path tracer reads from its scene.
#pragma once
#import <Metal/Metal.h>
#include <simd/simd.h>
#include <string>
#include <unordered_map>
#include <vector>
#include "bmr/path_scene.h"
#include "metal/device.h"

namespace bmr {

/// One part's mesh on the GPU and its acceleration structure.
struct PartStructure {
  id<MTLAccelerationStructure> structure = nil;
  id<MTLBuffer> vertices = nil;  ///< bmr::Vertex
  id<MTLBuffer> indices = nil;   ///< uint32, three a triangle
  uint32_t triangles = 0;
};

/// The layouts path_trace.metal reads (PtInstance, PtMaterial, PtMesh).
struct PtInstanceGpu {
  simd_float4 row[3];
  simd_float4 ncol[3];
  uint32_t structure, material, piece, pad;
};
static_assert(sizeof(PtInstanceGpu) == 112);
struct PtMaterialGpu {
  simd_float4 base, surface;
};
struct PtMeshGpu {
  uint64_t vertices, indices;
};

/// Previous-frame pose of a piece that just lifted off or hid, for O(1) Cone-IS un-absorb from the Floor Plate.
struct LiftedPrevInstance {
  std::string part;
  float model[12];
};

struct PathScene::Impl {
  Device* device = nullptr;
  std::vector<PartStructure> structures;                   ///< built ones, in the order first needed
  std::unordered_map<std::string, uint32_t> structureOf;   ///< part name: index, or UINT32_MAX when it has no triangles
  id<MTLAccelerationStructure> instances = nil;            ///< nil when nothing is to be traced
  id<MTLBuffer> instanceDescriptors = nil;
  /// Dedicated tiny TLAS containing only active movers (mask 0x01) for O(1) mover shadow delta tracing.
  id<MTLAccelerationStructure> moverInstances = nil;
  uint32_t moverCount = 0;
  /// Dedicated tiny TLAS containing only newly seated bricks (mask 0x04) for fast plate absorption.
  id<MTLAccelerationStructure> seatInstances = nil;
  uint32_t seatCount = 0;
  /// Dedicated tiny TLAS containing only newly lifted/hidden bricks at their previous pose (mask 0x08).
  id<MTLAccelerationStructure> liftInstances = nil;
  uint32_t liftCount = 0;
  /// Dedicated tiny TLAS containing upcoming landing brick(s) at their future rest pose (mask 0x04) for pre-flight plate amortization.
  id<MTLAccelerationStructure> prebakeInstances = nil;
  uint32_t prebakeCount = 0;
  /// In step with the instance structure's instances: what each one is.
  std::vector<PathInstance> traced;
  std::vector<uint32_t> tracedStructure;  ///< index into `structures`
  PathSceneStats stats;
  // For the tracer, from the last prepare.
  bm::Vec3 origin;
  float floorY = 0;
  id<MTLBuffer> instanceTable = nil;  ///< PtInstanceGpu, in step with `traced`
  id<MTLBuffer> materialTable = nil;  ///< PtMaterialGpu, one a Scene group
  id<MTLBuffer> meshTable = nil;      ///< PtMeshGpu, one a structure

  static constexpr int kRingSlots = 3;
  id<MTLAccelerationStructure> tlasRing[kRingSlots] = {nil, nil, nil};
  NSUInteger tlasCap[kRingSlots] = {0, 0, 0};
  id<MTLBuffer> tlasScratchRing[kRingSlots] = {nil, nil, nil};
  id<MTLBuffer> instanceDescRing[kRingSlots] = {nil, nil, nil};
  id<MTLAccelerationStructure> moverTlasRing[kRingSlots] = {nil, nil, nil};
  NSUInteger moverTlasCap[kRingSlots] = {0, 0, 0};
  id<MTLBuffer> moverScratchRing[kRingSlots] = {nil, nil, nil};
  id<MTLBuffer> moverDescRing[kRingSlots] = {nil, nil, nil};
  id<MTLAccelerationStructure> seatTlasRing[kRingSlots] = {nil, nil, nil};
  NSUInteger seatTlasCap[kRingSlots] = {0, 0, 0};
  id<MTLBuffer> seatScratchRing[kRingSlots] = {nil, nil, nil};
  id<MTLBuffer> seatDescRing[kRingSlots] = {nil, nil, nil};
  id<MTLAccelerationStructure> liftTlasRing[kRingSlots] = {nil, nil, nil};
  NSUInteger liftTlasCap[kRingSlots] = {0, 0, 0};
  id<MTLBuffer> liftScratchRing[kRingSlots] = {nil, nil, nil};
  id<MTLBuffer> liftDescRing[kRingSlots] = {nil, nil, nil};
  id<MTLAccelerationStructure> prebakeTlasRing[kRingSlots] = {nil, nil, nil};
  NSUInteger prebakeTlasCap[kRingSlots] = {0, 0, 0};
  id<MTLBuffer> prebakeScratchRing[kRingSlots] = {nil, nil, nil};
  id<MTLBuffer> prebakeDescRing[kRingSlots] = {nil, nil, nil};
  id<MTLBuffer> instanceTableRing[kRingSlots] = {nil, nil, nil};
  id<MTLBuffer> materialTableRing[kRingSlots] = {nil, nil, nil};
  id<MTLBuffer> meshTableRing[kRingSlots] = {nil, nil, nil};
  size_t meshTableCount[kRingSlots] = {0, 0, 0};

  /// Builds the structures of these parts, compacted, and waits.
  void buildParts(const std::vector<std::string>& parts, MeshLibrary& meshes);
  /// Rebuilds instance tables and TLAS into `commands` (or synchronously when `commands == nil`)
  /// using ring slot `slot` (0..kRingSlots-1), reusing grown GPU allocations across frames.
  /// When `pieceMasks` is non-null, each instance gets mask `(*pieceMasks)[piece]` (default 0x02 settled).
  void prepareInto(const Scene& scene, MeshLibrary& meshes, id<MTLCommandBuffer> commands, int slot, bool fastBuild,
                   const std::vector<uint8_t>* pieceMasks = nullptr,
                   const std::vector<LiftedPrevInstance>* liftedPrev = nullptr,
                   const std::vector<LiftedPrevInstance>* prebakeSeat = nullptr);
};

}  // namespace bmr
