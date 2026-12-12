// Native tests only. Appended after production shaders by assemble_metal.py.
// These tests execute the production queue helper, closest-hit queries and hit reconstruction.
// They do NOT execute a complete bmview frame, temporal accumulation or denoising.
struct GlassAuditRay { float4 origin, direction; uint4 params; };
struct GlassAuditHit { float4 values, ns, ng; uint4 meta; };

kernel void rtptGlassAuditClassify(device const uint* kinds [[buffer(0)]],
                                 device uint* list [[buffer(1)]],
                                 device atomic_uint* args [[buffer(2)]],
                                 constant uint4& p [[buffer(3)]],
                                 uint2 gid [[thread_position_in_grid]],
                                 uint2 lid [[thread_position_in_threadgroup]],
                                 uint2 group [[threadgroup_position_in_grid]]) {
  bool inBounds = all(gid < p.xy);
  uint kind = inBounds ? kinds[gid.y * p.x + gid.x] : 0u;
  bool eligible = inBounds && rtptGlassEligible(kind, p.z != 0u);
#if BM_RTPT_GLASS_PACK
  rtptGlassAppend(eligible, gid, list, args);
#else
  threadgroup atomic_uint active;
  if (all(lid == uint2(0u))) atomic_store_explicit(&active, 0u, memory_order_relaxed);
  threadgroup_barrier(mem_flags::mem_threadgroup);
  if (eligible) atomic_fetch_or_explicit(&active, 1u, memory_order_relaxed);
  threadgroup_barrier(mem_flags::mem_threadgroup);
  if (all(lid == uint2(0u)) && atomic_load_explicit(&active, memory_order_relaxed)) {
    uint i = atomic_fetch_add_explicit(&args[0], 1u, memory_order_relaxed);
    list[i] = rtptGlassPackPixel(group.x, group.y);
  }
#endif
}
kernel void rtptGlassAuditConsume(device const uint* kinds [[buffer(0)]],
                                device const uint* list [[buffer(1)]],
                                device const uint* args [[buffer(2)]],
                                constant uint4& p [[buffer(3)]],
                                device atomic_uint* visits [[buffer(4)]],
                                device uint2* seeds [[buffer(5)]],
                                uint2 lid [[thread_position_in_threadgroup]],
                                uint2 group [[threadgroup_position_in_grid]]) {
#if BM_RTPT_GLASS_PACK
  uint i = group.x * BM_RTPT_GLASS_GROUP + lid.y * 8u + lid.x;
  if (i >= args[3]) return;
  uint packed = list[i];
  uint2 gid = uint2(rtptGlassPixelX(packed), rtptGlassPixelY(packed));
#else
  uint packed = list[group.x];
  uint2 gid = uint2(rtptGlassPixelX(packed), rtptGlassPixelY(packed)) * 8u + lid;
#endif
  if (any(gid >= p.xy)) return;
  uint j = gid.y * p.x + gid.x;
  if (!rtptGlassEligible(kinds[j], p.z != 0u)) return;
  atomic_fetch_add_explicit(&visits[j], 1u, memory_order_relaxed);
  seeds[j] = uint2(ptHash(ptHash(gid.x * 2971u + gid.y * 6553u) ^ ((p.w * 2u) * 0x9E3779B9u + 313u)),
                   ptHash(ptHash(gid.x * 2971u + gid.y * 6553u) ^ ((p.w * 2u + 7u) * 0x9E3779B9u + 313u)));
}
// Query Metal layouts rather than duplicating pointer-bearing structures on the host.
kernel void rtptGlassAuditSizes(device uint* sizes [[buffer(0)]], uint tid [[thread_position_in_grid]]) {
  if (tid) return;
  sizes[0]=sizeof(PtVertex); sizes[1]=sizeof(PtMesh); sizes[2]=sizeof(PtInstance); sizes[3]=sizeof(RtptUniforms);
  sizes[4]=sizeof(WrVertex); sizes[5]=sizeof(WrMeshGpu); sizes[6]=sizeof(WrInstanceGpu); sizes[7]=sizeof(WrUniforms);
  sizes[8]=sizeof(GlassAuditHit); sizes[9]=sizeof(GlassAuditRay);
}
kernel void rtptGlassAuditInit(device PtVertex* pv [[buffer(0)]],device PtMesh* pm [[buffer(1)]],
                              device PtInstance* pi [[buffer(2)]],device RtptUniforms* pu [[buffer(3)]],
                              device WrVertex* wv [[buffer(4)]],device WrMeshGpu* wm [[buffer(5)]],
                              device WrInstanceGpu* wi [[buffer(6)]],device WrUniforms* wu [[buffer(7)]],
                              device uint* geomMeshes [[buffer(8)]],device const uint* indices [[buffer(9)]],
                              device const packed_float3* positions [[buffer(10)]],uint tid [[thread_position_in_grid]]) {
  if (tid) return;
  for (uint i=0u;i<8u;++i) {
    const float3 p=float3(positions[i]);
    const float3 n=normalize(float3(float(i%3u)*0.08f,float(i%2u)*0.06f,1.0f));
    pv[i].p=packed_float3(p);pv[i].n=packed_float3(n);pv[i].color=0xFF123456u+i;
    wv[i].p=packed_float3(p);wv[i].n=packed_float3(n);wv[i].uv=packed_float2(float2(p.x,p.y)*0.25f+0.5f);
    wv[i].t=packed_float4(1,0,0,1);
  }
  for (uint i=0u;i<2u;++i) {
    pm[i].vertices=pv;pm[i].indices=indices+i*6u;
    wm[i].vertices=wv;wm[i].indices=indices+i*6u;wm[i].material=17u+i;wm[i].flags=0u;
    geomMeshes[i]=i;
  }
  for (uint i=0u;i<4u;++i) {
    const float mirror=(i==3u)?-1.0f:1.0f;
    pi[i].structure=0u;pi[i].material=37u+i;pi[i].pad=uint2(0u);
    pi[i].row[0]=float4(mirror,0,0,0.15f*float(i));pi[i].row[1]=float4(0,1,0,0);pi[i].row[2]=float4(0,0,1,-2.0f*float(i));
    pi[i].ncol[0]=float4(mirror,0,0,0);pi[i].ncol[1]=float4(0,1,0,0);pi[i].ncol[2]=float4(0,0,1,0);
    wi[i].model0=float4(mirror,0,0,0);wi[i].model1=float4(0,1,0,0);wi[i].model2=float4(0,0,1,0);wi[i].model3=float4(0.15f*float(i),0,-2.0f*float(i),1);
    wi[i].ncol0=pi[i].ncol[0];wi[i].ncol1=pi[i].ncol[1];wi[i].ncol2=pi[i].ncol[2];
    wi[i].meshIndex=0u;wi[i].material=0u;wi[i].flags=0u;wi[i].pad0=0u;
  }
  pu[0].flags=uint4(1u,0u,0u,0u);wu[0].flags=uint4(1u,0u,0u,0u);
}
kernel void rtptGlassAuditBrick(device const GlassAuditRay* rays [[buffer(0)]],
                               device GlassAuditHit* results [[buffer(1)]],
                               metal::raytracing::instance_acceleration_structure scene [[buffer(2)]],
                               constant RtptUniforms& u [[buffer(3)]],device const PtInstance* instances [[buffer(4)]],
                               device const PtMesh* meshes [[buffer(5)]],constant uint& count [[buffer(6)]],
                               uint tid [[thread_position_in_grid]]) {
  if(tid>=count)return;
  GlassAuditRay ray=rays[tid];GlassAuditHit out;out.values=out.ns=out.ng=float4(0.0f);out.meta=uint4(0u);
#if BM_RTPT_GLASS_DEFER
  RtptGlassCandidate raw=rtptGlassIntersect(ray.origin.xyz,ray.direction.xyz,u,scene,instances);
  PtHit h;h.hit=raw.hit;h.t=raw.t;h.material=raw.material;
#else
  PtHit h=rtptTrace(ray.origin.xyz,ray.direction.xyz,u,scene,instances,meshes);
#endif
  if(h.hit){out.meta.xy=uint2(1u,h.material);out.values.x=h.t;
    // Discarded hits need metadata only; exercise both used and discarded cases.
    if(ray.params.y==0u){
#if BM_RTPT_GLASS_DEFER
      h=rtptGlassFetch(ray.direction.xyz,raw,instances,meshes);
#endif
      out.meta.z=h.color;out.ns=float4(h.ns,0);out.ng=float4(h.ng,0);
    }
  }
  results[tid]=out;
}
kernel void rtptGlassAuditWorld(device const GlassAuditRay* rays [[buffer(0)]],
                               device GlassAuditHit* results [[buffer(1)]],
                               metal::raytracing::instance_acceleration_structure scene [[buffer(2)]],
                               constant WrUniforms& u [[buffer(3)]],device const WrInstanceGpu* instances [[buffer(4)]],
                               device const WrMeshGpu* meshes [[buffer(5)]],constant uint& count [[buffer(6)]],
                               device const uint* geomMeshes [[buffer(7)]],uint tid [[thread_position_in_grid]]) {
  if(tid>=count)return;
  GlassAuditRay ray=rays[tid];GlassAuditHit out;out.values=out.ns=out.ng=float4(0.0f);out.meta=uint4(0u);
#if BM_RTPT_GLASS_DEFER
  RtptGlassCandidate raw=wrGlassIntersect(ray.origin.xyz,ray.direction.xyz,ray.origin.w,u,scene,instances,geomMeshes,meshes,ray.params.x);
  WrHit h;h.hit=raw.hit;h.t=raw.t;h.material=raw.material;
#else
  WrHit h=wrTraceGi(ray.origin.xyz,ray.direction.xyz,ray.origin.w,u,scene,instances,geomMeshes,meshes,ray.params.x);
#endif
  if(h.hit){out.meta.xy=uint2(1u,h.material);out.values.x=h.t;
    if(ray.params.y==0u){
#if BM_RTPT_GLASS_DEFER
      h=wrFetchHit(ray.direction.xyz,raw.t,raw.instance,raw.geometry,raw.primitive,raw.bc,instances,geomMeshes,meshes);
#endif
      out.ns=float4(h.ns,0);out.ng=float4(h.ng,0);out.values.yz=h.uv;
    } else if(ray.params.y==1u){
#if BM_RTPT_GLASS_DEFER
      h.uv=wrGlassFetchUv(raw,instances,geomMeshes,meshes);
#endif
      out.values.yz=h.uv;
    }
  }
  results[tid]=out;
}
