// Apple-only validation of production glass scheduling and hit reconstruction.
// NO full-image quality or frame-rate claim is made by this executable.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <simd/simd.h>
#include <algorithm>
#include <cmath>
#include <cstring>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>
#include "../shaders/path_rtpt_glass_work.metal"
static void need(bool b,const char* msg){if(!b)throw std::runtime_error(msg);}
static id<MTLBuffer> buffer(id<MTLDevice>d,const void*p,NSUInteger size){
  auto b=p?[d newBufferWithBytes:p length:size options:MTLResourceStorageModeShared]:[d newBufferWithLength:size options:MTLResourceStorageModeShared];
  need(b!=nil,"buffer allocation failed");if(!p)std::memset(b.contents,0,size);return b;
}
static void finish(id<MTLCommandBuffer>c){[c commit];[c waitUntilCompleted];if(c.status!=MTLCommandBufferStatusCompleted)throw std::runtime_error(c.error.localizedDescription.UTF8String?:"GPU command failed");}
static id<MTLComputePipelineState> pipeline(id<MTLDevice>d,id<MTLLibrary>lib,NSString*name){
  // rtptTraceGlass reads function constant 31 (kRtptGlassNoDiag): give it the default (diagnostics kept).
  MTLFunctionConstantValues*cv=[MTLFunctionConstantValues new];bool noDiag=false;[cv setConstantValue:&noDiag type:MTLDataTypeBool atIndex:31];
  NSError*fe=nil;auto f=[name isEqualToString:@"rtptTraceGlass"]?[lib newFunctionWithName:name constantValues:cv error:&fe]:[lib newFunctionWithName:name];
  need(f!=nil,"function missing");NSError*e=nil;
  auto p=[d newComputePipelineStateWithFunction:f error:&e];if(!p)throw std::runtime_error(e.localizedDescription.UTF8String?:"pipeline failed");return p;
}
static id<MTLAccelerationStructure> build(id<MTLDevice>d,id<MTLCommandQueue>q,MTLAccelerationStructureDescriptor*desc){
  auto sizes=[d accelerationStructureSizesWithDescriptor:desc];auto a=[d newAccelerationStructureWithSize:sizes.accelerationStructureSize];
  auto scratch=[d newBufferWithLength:std::max<NSUInteger>(sizes.buildScratchBufferSize,256) options:MTLResourceStorageModePrivate];need(a&&scratch,"acceleration structure allocation");
  auto c=[q commandBuffer];auto e=[c accelerationStructureCommandEncoder];[e buildAccelerationStructure:a descriptor:desc scratchBuffer:scratch scratchBufferOffset:0];[e endEncoding];finish(c);return a;
}
struct alignas(16) AuditRay {simd_float4 origin,direction;simd_uint4 params;};
struct alignas(16) AuditHit {simd_float4 values,ns,ng;simd_uint4 meta;};
static_assert(sizeof(AuditRay)==48&&sizeof(AuditHit)==64);
static uint32_t hash32(uint32_t v){uint32_t s=v*747796405u+2891336453u,w=((s>>((s>>28u)+4u))^s)*277803737u;return (w>>22u)^w;}
int main(int argc,char**argv){@autoreleasepool{try{
  need(argc==3,"usage: rtpt_glass_native ASSEMBLED_DIRECTORY REPORT.json");
  auto d=MTLCreateSystemDefaultDevice();need(d&&d.supportsRaytracing,"ray tracing not available");auto q=[d newCommandQueue];need(q!=nil,"queue");
  const float positions[]={-1,-1,0, 1,-1,0, 1,1,0, -1,1,0, -1.4f,-1,-1.5f, 1.4f,-1,-1.5f, 1.4f,1,-1.5f, -1.4f,1,-1.5f};
  const uint32_t indices[]={0,1,2,0,2,3,4,5,6,4,6,7};
  auto pos=buffer(d,positions,sizeof(positions)),idx=buffer(d,indices,sizeof(indices));
  auto tri=[&](NSUInteger offset,NSUInteger count){auto g=[MTLAccelerationStructureTriangleGeometryDescriptor descriptor];
    g.vertexBuffer=pos;g.vertexStride=12;g.vertexFormat=MTLAttributeFormatFloat3;g.indexBuffer=idx;g.indexBufferOffset=offset;
    g.indexType=MTLIndexTypeUInt32;g.triangleCount=count;g.opaque=YES;return g;};
  auto bd=[MTLPrimitiveAccelerationStructureDescriptor descriptor];bd.geometryDescriptors=@[tri(0,4)];auto brickBlas=build(d,q,bd);
  bd=[MTLPrimitiveAccelerationStructureDescriptor descriptor];bd.geometryDescriptors=@[tri(0,2),tri(6*sizeof(uint32_t),2)];auto worldBlas=build(d,q,bd);
  MTLAccelerationStructureInstanceDescriptor inst[4]{};
  for(uint32_t i=0;i<4;++i){inst[i].transformationMatrix.columns[0].x=i==3?-1:1;inst[i].transformationMatrix.columns[1].y=1;inst[i].transformationMatrix.columns[2].z=1;
    inst[i].transformationMatrix.columns[3].x=.15f*float(i);inst[i].transformationMatrix.columns[3].z=-2*float(i);inst[i].mask=1u<<(i%3);inst[i].options=MTLAccelerationStructureInstanceOptionOpaque;}
  auto ib=buffer(d,inst,sizeof(inst));auto top=[&](id<MTLAccelerationStructure>blas){auto td=[MTLInstanceAccelerationStructureDescriptor descriptor];td.instancedAccelerationStructures=@[blas];td.instanceDescriptorBuffer=ib;td.instanceDescriptorStride=sizeof(inst[0]);td.instanceCount=4;return build(d,q,td);};
  auto brickTlas=top(brickBlas),worldTlas=top(worldBlas);
  const uint32_t count=32768;std::mt19937 rng(97731);std::uniform_real_distribution<float> uni(-1,1);std::vector<AuditRay> rays(count);
  for(uint32_t i=0;i<count;++i){rays[i].origin=simd_make_float4(2*uni(rng),2*uni(rng),3,.001f);rays[i].direction=simd_make_float4(.25f*uni(rng),.25f*uni(rng),-1,0);
    rays[i].params=simd_make_uint4(i%4?1u<<(i%3):0xFFu,i%3,0,0);if(i%13==0)rays[i].direction.x=rays[i].direction.y=0;if(i%19==0)rays[i].direction.z=1;}
  auto rayBuf=buffer(d,rays.data(),rays.size()*sizeof(AuditRay)),hitBuf=buffer(d,nullptr,rays.size()*sizeof(AuditHit));
  std::vector<AuditHit> brickReference,worldReference;uint64_t compared=0,scheduleCases=0,eligiblePixels=0;
  NSMutableArray* details=[NSMutableArray array];
  const int modes[][3]={{0,0,32},{1,0,32},{1,0,64},{0,1,32},{1,1,32},{1,1,64}};
  for(const auto& mode:modes){@autoreleasepool{
    std::string name="glass_p"+std::to_string(mode[0])+"_d"+std::to_string(mode[1])+"_t"+std::to_string(mode[2])+"_rq"+(d.supportsRaytracingFromRender?"1":"0");
    NSString*path=[NSString stringWithUTF8String:(std::string(argv[1])+"/"+name+".metallib").c_str()];NSError*error=nil;
    auto lib=[d newLibraryWithFile:path error:&error];if(!lib)throw std::runtime_error(error.localizedDescription.UTF8String?:"library load");
    auto sizePipe=pipeline(d,lib,@"rtptGlassAuditSizes"),initPipe=pipeline(d,lib,@"rtptGlassAuditInit");
    // Construct actual production kernels as well, even though this test invokes helper audits.
    auto brickGlass=pipeline(d,lib,@"rtptTraceGlass"),worldGlass=pipeline(d,lib,@"wrTraceGlass");
    need(brickGlass.maxTotalThreadsPerThreadgroup>=NSUInteger(mode[0]?mode[2]:64),"brick dispatch not supported");
    need(worldGlass.maxTotalThreadsPerThreadgroup>=NSUInteger(mode[0]?mode[2]:64),"world dispatch not supported");
    auto sizes=buffer(d,nullptr,16*sizeof(uint32_t));auto c=[q commandBuffer];auto e=[c computeCommandEncoder];[e setComputePipelineState:sizePipe];[e setBuffer:sizes offset:0 atIndex:0];[e dispatchThreads:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(1,1,1)];[e endEncoding];finish(c);
    const auto* sz=static_cast<const uint32_t*>(sizes.contents);need(sz[8]==sizeof(AuditHit)&&sz[9]==sizeof(AuditRay),"host/shader audit layout");
    auto pv=buffer(d,nullptr,sz[0]*8),pm=buffer(d,nullptr,sz[1]*2),pi=buffer(d,nullptr,sz[2]*4),pu=buffer(d,nullptr,sz[3]);
    auto wv=buffer(d,nullptr,sz[4]*8),wm=buffer(d,nullptr,sz[5]*2),wi=buffer(d,nullptr,sz[6]*4),wu=buffer(d,nullptr,sz[7]);auto gm=buffer(d,nullptr,8);
    c=[q commandBuffer];e=[c computeCommandEncoder];[e setComputePipelineState:initPipe];
    NSArray* bindings=@[pv,pm,pi,pu,wv,wm,wi,wu,gm,idx,pos];for(NSUInteger i=0;i<bindings.count;++i)[e setBuffer:bindings[i] offset:0 atIndex:i];
    [e dispatchThreads:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(1,1,1)];[e endEncoding];finish(c);
    for(bool world:{false,true}){
      auto p=pipeline(d,lib,world?@"rtptGlassAuditWorld":@"rtptGlassAuditBrick");c=[q commandBuffer];e=[c computeCommandEncoder];[e setComputePipelineState:p];
      [e setBuffer:rayBuf offset:0 atIndex:0];[e setBuffer:hitBuf offset:0 atIndex:1];[e setAccelerationStructure:(world?worldTlas:brickTlas) atBufferIndex:2];
      [e setBuffer:(world?wu:pu) offset:0 atIndex:3];[e setBuffer:(world?wi:pi) offset:0 atIndex:4];[e setBuffer:(world?wm:pm) offset:0 atIndex:5];[e setBytes:&count length:sizeof(count) atIndex:6];[e setBuffer:gm offset:0 atIndex:7];
      [e useResource:(world?worldBlas:brickBlas) usage:MTLResourceUsageRead];[e useResource:(world?wv:pv) usage:MTLResourceUsageRead];[e useResource:idx usage:MTLResourceUsageRead];
      [e dispatchThreads:MTLSizeMake(count,1,1) threadsPerThreadgroup:MTLSizeMake(64,1,1)];[e endEncoding];finish(c);
      const auto* results=static_cast<const AuditHit*>(hitBuf.contents);auto& ref=world?worldReference:brickReference;
      if(ref.empty()){ref.assign(results,results+count);size_t hits=0;for(const auto& h:ref)hits+=h.meta.x;need(hits>100&&hits<count,"vacuous rays");}
      else for(uint32_t i=0;i<count;++i){++compared;need(std::memcmp(&results[i],&ref[i],sizeof(AuditHit))==0,"production hit attributes differ (strict bit check)");}
    }
    auto classify=pipeline(d,lib,@"rtptGlassAuditClassify"),consume=pipeline(d,lib,@"rtptGlassAuditConsume");
    for(auto shape:{std::pair<uint32_t,uint32_t>{1,1},{7,9},{31,17},{63,65},{257,133}})for(bool world:{false,true})for(uint32_t pattern=0;pattern<5;++pattern){
      uint32_t w=shape.first,h=shape.second,n=w*h;simd_uint4 par=simd_make_uint4(w,h,world?1:0,9919);std::vector<uint32_t> kinds(n);
      for(uint32_t i=0;i<n;++i){uint32_t x=i%w,y=i/w;kinds[i]=pattern==0?0:pattern==1?2:pattern==2?((x%8==0&&y%8==0)?2:1):pattern==3?((i%3==0)?4:1):rng()%8;}
      uint32_t args[4]={0,1,1,0};std::vector<uint32_t> sentinel(std::max<uint32_t>(n,1)+64,0xBAADF00Du);
      auto kb=buffer(d,kinds.data(),n*4),list=buffer(d,sentinel.data(),sentinel.size()*4),ab=buffer(d,args,sizeof(args)),visits=buffer(d,nullptr,n*4),seeds=buffer(d,nullptr,n*8);
      c=[q commandBuffer];e=[c computeCommandEncoder];[e setComputePipelineState:classify];[e setBuffer:kb offset:0 atIndex:0];[e setBuffer:list offset:0 atIndex:1];[e setBuffer:ab offset:0 atIndex:2];[e setBytes:&par length:sizeof(par) atIndex:3];
      [e dispatchThreadgroups:MTLSizeMake((w+7)/8,(h+7)/8,1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];[e endEncoding];
      e=[c computeCommandEncoder];[e setComputePipelineState:consume];[e setBuffer:kb offset:0 atIndex:0];[e setBuffer:list offset:0 atIndex:1];[e setBuffer:ab offset:0 atIndex:2];[e setBytes:&par length:sizeof(par) atIndex:3];[e setBuffer:visits offset:0 atIndex:4];[e setBuffer:seeds offset:0 atIndex:5];
      [e dispatchThreadgroupsWithIndirectBuffer:ab indirectBufferOffset:0 threadsPerThreadgroup:MTLSizeMake(8,mode[0]?mode[2]/8:8,1)];[e endEncoding];finish(c);
      const auto* v=static_cast<const uint32_t*>(visits.contents);const auto* ss=static_cast<const uint32_t*>(seeds.contents);uint32_t eligible=0;
      for(uint32_t i=0;i<n;++i){bool active=rtptGlassEligible(kinds[i],world);need(v[i]==uint32_t(active),"lost, duplicate, or ineligible pixel");if(!active)continue;++eligible;++eligiblePixels;
        uint32_t x=i%w,y=i/w;for(uint32_t sample:{0u,7u}){uint32_t expected=hash32(hash32(x*2971u+y*6553u)^((9919u*2u+sample)*0x9E3779B9u+313u));need(ss[i*2+(sample?1:0)]==expected,"seed mismatch");}}
      const auto* a=static_cast<const uint32_t*>(ab.contents);if(mode[0]){need(a[3]==eligible&&a[0]==rtptGlassGroups(eligible,mode[2]),"indirect count mismatch");}
      const auto* l=static_cast<const uint32_t*>(list.contents);for(uint32_t i=n;i<sentinel.size();++i)need(l[i]==0xBAADF00Du,"queue guard overwrite");++scheduleCases;
    }
    [details addObject:@{@"variant":[NSString stringWithUTF8String:name.c_str()],@"brick_execution_width":@(brickGlass.threadExecutionWidth),@"world_execution_width":@(worldGlass.threadExecutionWidth)}];
  }}
  NSDictionary* report=@{@"metal_executed":@YES,@"device":d.name,@"variants":details,@"ray_inputs_per_path":@(count),@"compared_hit_records":@(compared),@"gpu_queue_cases":@(scheduleCases),@"eligible_pixel_checks":@(eligiblePixels),@"mismatches":@0,@"hit_comparison":@"bit exact",@"bmview_rendered":@NO,@"full_image_quality_verified":@NO,@"gpu_speed_measured":@NO};
  NSError* err=nil;auto data=[NSJSONSerialization dataWithJSONObject:report options:NSJSONWritingPrettyPrinted error:&err];need(data!=nil,"report JSON");std::ofstream out(argv[2]);need(bool(out),"report file");out.write(static_cast<const char*>(data.bytes),std::streamsize(data.length));out<<'\n';
  std::cout<<"PASS native glass helper tests on "<<d.name.UTF8String<<". Full-image parity and speed are NOT certified.\n";
}catch(const std::exception&e){std::cerr<<"GLASS NATIVE FAILURE: "<<e.what()<<'\n';return 1;}}}
