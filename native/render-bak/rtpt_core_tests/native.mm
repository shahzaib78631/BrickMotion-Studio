// Apple-only. Full library/pipeline compile + native visibility payload + GPU indirect schedule.
// Does not render bmview, compare its images, or assert a frame-rate improvement.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <simd/simd.h>
#include "../shaders/path_rtpt_work.metal"
#include <algorithm>
#include <cmath>
#include <cstring>
#include <fstream>
#include <iostream>
#include <limits>
#include <random>
#include <sstream>
#include <stdexcept>
#include <vector>
#include <utility>
static void require(bool v,const char* s){if(!v)throw std::runtime_error(s);}
static std::string read(const std::string&p){std::ifstream f(p);require(bool(f),"source missing");std::ostringstream o;o<<f.rdbuf();return o.str();}
static id<MTLBuffer> buf(id<MTLDevice>d,const void*p,size_t n){auto b=p?[d newBufferWithBytes:p length:n options:MTLResourceStorageModeShared]:[d newBufferWithLength:n options:MTLResourceStorageModeShared];require(b!=nil,"buffer allocation");if(!p)std::memset(b.contents,0,n);return b;}
static void finish(id<MTLCommandBuffer>c){[c commit];[c waitUntilCompleted];if(c.status!=MTLCommandBufferStatusCompleted)throw std::runtime_error(c.error.localizedDescription.UTF8String?:"command failed");}
static id<MTLComputePipelineState> pipe(id<MTLDevice>d,id<MTLLibrary>l,NSString*name,bool tuned){
  auto f=[l newFunctionWithName:name];require(f!=nil,"missing function");NSError*e=nil;id<MTLComputePipelineState> p=nil;
  if(tuned){auto desc=[MTLComputePipelineDescriptor new];desc.computeFunction=f;desc.label=name;
    desc.maxTotalThreadsPerThreadgroup=([name isEqualToString:@"rtptSharcResolve"]||[name isEqualToString:@"rtptSurfCacheResolve"]||[name isEqualToString:@"wrSharcResolve"])?256:64;
    p=[d newComputePipelineStateWithDescriptor:desc options:MTLPipelineOptionNone reflection:nil error:&e];
  }else p=[d newComputePipelineStateWithFunction:f error:&e];
  if(!p)throw std::runtime_error(e.localizedDescription.UTF8String?:"pipeline failed");return p;
}
struct alignas(16) Ray { simd_float4 origin,direction; simd_uint4 params; };
struct Result { uint32_t hit,instance;float distance;uint32_t blocked; };
static_assert(sizeof(Ray)==48&&sizeof(Result)==16);
int main(int argc,char**argv){@autoreleasepool{try{
  require(argc==3,"usage: rtpt_core_native ASSEMBLED_DIRECTORY REPORT.json");
  id<MTLDevice> d=MTLCreateSystemDefaultDevice();require(d&&d.supportsRaytracing,"Metal ray tracing device unavailable");
  auto queue=[d newCommandQueue];require(queue!=nil,"queue");NSError* error=nil;
  // Two triangles, shared by four independently masked/transformed instances.
  const float v[]={-1,-1,0, 1,-1,0, 1,1,0, -1,-1,0, 1,1,0, -1,1,0};
  auto vb=buf(d,v,sizeof(v));auto geom=[MTLAccelerationStructureTriangleGeometryDescriptor descriptor];
  geom.vertexBuffer=vb;geom.vertexStride=12;geom.vertexFormat=MTLAttributeFormatFloat3;geom.triangleCount=2;geom.opaque=YES;
  auto bd=[MTLPrimitiveAccelerationStructureDescriptor descriptor];bd.geometryDescriptors=@[geom];
  auto bs=[d accelerationStructureSizesWithDescriptor:bd];auto blas=[d newAccelerationStructureWithSize:bs.accelerationStructureSize];
  auto scratch=[d newBufferWithLength:std::max<NSUInteger>(bs.buildScratchBufferSize,256) options:MTLResourceStorageModePrivate];require(blas&&scratch,"BLAS allocation");
  auto c=[queue commandBuffer];auto ae=[c accelerationStructureCommandEncoder];[ae buildAccelerationStructure:blas descriptor:bd scratchBuffer:scratch scratchBufferOffset:0];[ae endEncoding];finish(c);
  MTLAccelerationStructureInstanceDescriptor inst[4]{};
  for(unsigned i=0;i<4;++i){inst[i].transformationMatrix.columns[0].x=1;inst[i].transformationMatrix.columns[1].y=1;inst[i].transformationMatrix.columns[2].z=1;
    inst[i].transformationMatrix.columns[3].x=.15f*float(i);inst[i].transformationMatrix.columns[3].z=-float(i)*2;
    inst[i].mask=1u<<(i%3);inst[i].accelerationStructureIndex=0;inst[i].options=MTLAccelerationStructureInstanceOptionOpaque;}
  auto ib=buf(d,inst,sizeof(inst));auto td=[MTLInstanceAccelerationStructureDescriptor descriptor];td.instancedAccelerationStructures=@[blas];td.instanceDescriptorBuffer=ib;td.instanceDescriptorStride=sizeof(inst[0]);td.instanceCount=4;
  auto ts=[d accelerationStructureSizesWithDescriptor:td];auto tlas=[d newAccelerationStructureWithSize:ts.accelerationStructureSize];
  auto scratch2=[d newBufferWithLength:std::max<NSUInteger>(ts.buildScratchBufferSize,256) options:MTLResourceStorageModePrivate];require(tlas&&scratch2,"TLAS allocation");
  c=[queue commandBuffer];ae=[c accelerationStructureCommandEncoder];[ae buildAccelerationStructure:tlas descriptor:td scratchBuffer:scratch2 scratchBufferOffset:0];[ae endEncoding];finish(c);
  std::mt19937 rng(7331);std::uniform_real_distribution<float> u(-1,1);const uint32_t count=32768;std::vector<Ray> rays(count);
  for(unsigned i=0;i<count;++i){rays[i].origin=simd_make_float4(2*u(rng),2*u(rng),3,.001f);rays[i].direction=simd_make_float4(.2f*u(rng),.2f*u(rng),-1,std::numeric_limits<float>::infinity());rays[i].params=simd_make_uint4(i%4==0?0xFFu:1u<<(i%3),0,0,0);
    if(i%13==0){rays[i].direction.x=0;rays[i].direction.y=0;}if(i%23==0)rays[i].direction.z=1;}
  auto rayBuf=buf(d,rays.data(),rays.size()*sizeof(Ray));auto outBuf=buf(d,nullptr,rays.size()*sizeof(Result));
  std::vector<Result> reference;uint64_t queryChecks=0,scheduleCases=0,useful=0;NSMutableArray* pipelines=[NSMutableArray array];
  for(int gi=0;gi<2;++gi)for(int shadow=0;shadow<2;++shadow){@autoreleasepool{
    std::string source=read(std::string(argv[1])+"/core_g"+std::to_string(gi)+"_s"+std::to_string(shadow)+"_glass"+(d.supportsRaytracingFromRender?"1":"0")+".metal");
    auto opt=[MTLCompileOptions new];opt.languageVersion=MTLLanguageVersion3_1;opt.fastMathEnabled=YES; // match app default
    auto lib=[d newLibraryWithSource:[NSString stringWithUTF8String:source.c_str()] options:opt error:&error];
    if(!lib)throw std::runtime_error(error.localizedDescription.UTF8String?:"full production shader compile");
    for(NSString* name in lib.functionNames){
      if(!([name hasPrefix:@"rtpt"]||[name hasPrefix:@"wr"]))continue;
      auto f=[lib newFunctionWithName:name];if(f.functionType!=MTLFunctionTypeKernel)continue;
      for(bool tuned:{false,true}){auto p=pipe(d,lib,name,tuned);
        const NSUInteger needed=([name isEqualToString:@"rtptSharcResolve"]||[name isEqualToString:@"rtptSurfCacheResolve"]||[name isEqualToString:@"wrSharcResolve"])?256:64;
        require(p.maxTotalThreadsPerThreadgroup>=needed,"actual dispatch threadgroup unavailable");
        [pipelines addObject:@{@"name":name,@"gi":@(gi),@"shadow":@(shadow),@"tuned":@(tuned),@"execution_width":@(p.threadExecutionWidth),@"max_threads":@(p.maxTotalThreadsPerThreadgroup),@"threadgroup_bytes":@(p.staticThreadgroupMemoryLength)}];}
    }
    auto audit=pipe(d,lib,@"rtptCoreTestRays",true);c=[queue commandBuffer];auto ce=[c computeCommandEncoder];
    [ce setComputePipelineState:audit];[ce setBuffer:rayBuf offset:0 atIndex:0];[ce setBuffer:outBuf offset:0 atIndex:1];[ce setAccelerationStructure:tlas atBufferIndex:2];[ce useResource:blas usage:MTLResourceUsageRead];[ce setBytes:&count length:sizeof(count) atIndex:3];
    [ce dispatchThreads:MTLSizeMake(count,1,1) threadsPerThreadgroup:MTLSizeMake(64,1,1)];[ce endEncoding];finish(c);
    const auto* r=static_cast<const Result*>(outBuf.contents);
    if(reference.empty())reference.assign(r,r+count);else for(unsigned i=0;i<count;++i){++queryChecks;
      require(r[i].hit==reference[i].hit&&r[i].blocked==reference[i].blocked&&r[i].instance==reference[i].instance,"visibility/material instance mismatch");
      require(std::isfinite(r[i].distance)&&std::abs(r[i].distance-reference[i].distance)<=1e-5f*(1+std::abs(reference[i].distance)),"nearest distance mismatch");}
    if(gi!=1||shadow!=1)continue;
    auto classify=pipe(d,lib,@"rtptCoreTestClassify",true),packed=pipe(d,lib,@"rtptCoreTestPacked",true);
    for(unsigned frame=0;frame<8;++frame)for(auto shape:{std::pair<unsigned,unsigned>{1,1},{9,5},{63,47},{129,65}})for(bool checker:{false,true}){
      const uint32_t w=shape.first,h=shape.second,qw=(w+1)/2,qh=(h+1)/2,nt=((w+7)/8)*((h+7)/8);simd_uint4 p=simd_make_uint4(w,h,frame,checker?1:0);
      std::vector<uint32_t> kinds(w*h),poison(qw*qh,0xBADCAFEu);for(auto& k:kinds)k=(frame==0)?0u:(rng()%7==0?1u:3u);
      uint32_t args[20]={};for(unsigned a=0;a<5;++a){args[a*4+1]=1;args[a*4+2]=1;}
      auto kb=buf(d,kinds.data(),kinds.size()*4),tb=buf(d,nullptr,nt*4),ab=buf(d,args,sizeof(args)),ob=buf(d,poison.data(),poison.size()*4);
      c=[queue commandBuffer];ce=[c computeCommandEncoder];[ce setComputePipelineState:classify];[ce setBuffer:kb offset:0 atIndex:0];[ce setBuffer:tb offset:0 atIndex:1];[ce setBuffer:ab offset:0 atIndex:2];[ce setBytes:&p length:sizeof(p) atIndex:3];
      [ce dispatchThreads:MTLSizeMake(nt,1,1) threadsPerThreadgroup:MTLSizeMake(64,1,1)];
      [ce memoryBarrierWithScope:MTLBarrierScopeBuffers];[ce setComputePipelineState:packed];[ce setBuffer:ob offset:0 atIndex:4];[ce dispatchThreadgroupsWithIndirectBuffer:ab indirectBufferOffset:64 threadsPerThreadgroup:MTLSizeMake(8,8,1)];[ce endEncoding];finish(c);
      auto*a=static_cast<const uint32_t*>(ab.contents);require(a[16]==rtptCoreGiGroupCount(a[4],checker),"GPU append/count mismatch");
      auto*actual=static_cast<const uint32_t*>(ob.contents);for(unsigned qy=0;qy<qh;++qy)for(unsigned qx=0;qx<qw;++qx){
        if(checker&&((qx^qy^frame)&1))continue;uint32_t sx=std::min(qx*2+(frame&1),w-1),sy=std::min(qy*2+((frame>>1)&1),h-1);
        if(kinds[sy*w+sx]!=1)continue;++useful;uint32_t value=((qx*1973u+qy*9277u)^(sx*17u+sy*37u+frame*26699u))|1u;
        require(actual[qy*qw+qx]==value,"GPU packed schedule missed/changed useful sample");
      }++scheduleCases;
    }
  }}
  require(useful>0&&queryChecks>0,"vacuous GPU test");
  NSDictionary* report=@{@"metal_executed":@YES,@"device":d.name,@"native_ray_inputs":@(count),@"cross_variant_query_checks":@(queryChecks),@"gpu_schedule_cases":@(scheduleCases),@"useful_schedule_samples":@(useful),@"pipelines":pipelines,@"mismatches":@0,@"bmview_rendered":@NO,@"fps_measured":@NO,@"distance_slack":@"1e-5 * (1 + abs(reference distance))"};
  auto data=[NSJSONSerialization dataWithJSONObject:report options:NSJSONWritingPrettyPrinted error:&error];require(data!=nil,"JSON");std::ofstream out(argv[2]);require(bool(out),"report output");out.write(static_cast<const char*>(data.bytes),std::streamsize(data.length));out<<'\n';
  std::cout<<"PASS native Metal core checks on "<<d.name.UTF8String<<". Viewer/image quality and speed remain separate tests.\n";
}catch(const std::exception&e){std::cerr<<"RTPT NATIVE FAIL: "<<e.what()<<'\n';return 1;}}}
