// Appended ONLY by the native validation tool, never embedded in bmview.
struct CoreAuditRay { float4 origin, direction; uint4 params; };
struct CoreAuditResult { uint hit, instance; float distance; uint blocked; };
kernel void rtptCoreTestRays(device const CoreAuditRay* rays [[buffer(0)]],
                            device CoreAuditResult* output [[buffer(1)]],
                            metal::raytracing::instance_acceleration_structure scene [[buffer(2)]],
                            constant uint& count [[buffer(3)]], uint gid [[thread_position_in_grid]]) {
  if(gid>=count)return;
  CoreAuditRay a=rays[gid];
  metal::raytracing::ray ray(a.origin.xyz,a.direction.xyz,a.origin.w,a.direction.w);
  RtptCoreVisibilityIntersector closest;
  closest.assume_geometry_type(metal::raytracing::geometry_type::triangle);
  closest.force_opacity(metal::raytracing::forced_opacity::opaque);
  closest.accept_any_intersection(false);
  auto h=closest.intersect(ray,scene,a.params.x);
  CoreAuditResult r;
  r.hit=h.type==metal::raytracing::intersection_type::triangle;
  r.instance=r.hit?h.instance_id:0u;
  r.distance=r.hit?h.distance:0.0f;
  RtptCoreVisibilityIntersector any;
  any.assume_geometry_type(metal::raytracing::geometry_type::triangle);
  any.force_opacity(metal::raytracing::forced_opacity::opaque);
  any.accept_any_intersection(true);
  r.blocked=any.intersect(ray,scene,a.params.x).type==metal::raytracing::intersection_type::triangle;
  output[gid]=r;
}
inline uint coreAuditValue(uint2 q,uint2 g,uint f) {
  return ((q.x*1973u+q.y*9277u)^(g.x*17u+g.y*37u+f*26699u))|1u;
}
kernel void rtptCoreTestClassify(device const uint* kinds [[buffer(0)]],
                                device uint* tiles [[buffer(1)]],
                                device atomic_uint* args [[buffer(2)]],
                                constant uint4& p [[buffer(3)]],uint tid [[thread_position_in_grid]]) {
  uint tx=(p.x+7u)/8u, ty=(p.y+7u)/8u;
  if(tid>=tx*ty)return;
  uint2 t=uint2(tid%tx,tid/tx);bool active=false;
  for(uint y=0;y<8u;++y)for(uint x=0;x<8u;++x){uint2 q=t*8u+uint2(x,y);
    if(q.x<p.x&&q.y<p.y)active=active||(kinds[q.y*p.x+q.x]==1u);
  }
  if(!active)return;
  uint i=atomic_fetch_add_explicit(&args[4],1u,memory_order_relaxed);
  tiles[i]=t.x|(t.y<<16u);
  uint per=rtptCoreGiTilesPerGroup(p.w!=0u);
  if((i&(per-1u))==0u)atomic_fetch_add_explicit(&args[16],1u,memory_order_relaxed);
}
kernel void rtptCoreTestPacked(device const uint* kinds [[buffer(0)]],
                              device const uint* tiles [[buffer(1)]],
                              device const uint* args [[buffer(2)]],
                              constant uint4& p [[buffer(3)]],
                              device uint* output [[buffer(4)]],
                              uint2 lid [[thread_position_in_threadgroup]],
                              uint2 group [[threadgroup_position_in_grid]]) {
  uint lane=lid.y*8u+lid.x,i=rtptCoreGiTileIndex(group.x,lane,p.w!=0u);
  if(i>=args[4])return;
  RtptCoreGiLane work=rtptCoreGiLane(group.x,lane,tiles[i],p.w!=0u,p.z);
  uint2 q=uint2(work.qx,work.qy),qs=(p.xy+1u)/2u;
  if(any(q>=qs))return;
  uint2 g=min(q*2u+uint2(p.z&1u,(p.z>>1u)&1u),p.xy-1u);
  if(kinds[g.y*p.x+g.x]!=1u)return;
  output[q.y*qs.x+q.x]=coreAuditValue(q,g,p.z);
}
