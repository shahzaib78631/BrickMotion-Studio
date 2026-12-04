// Executes production scheduling arithmetic; simulates arbitrary SIMD reservation order.
// Does not execute Metal, model glass transport, or benchmark a GPU.
#include "../shaders/path_rtpt_glass_work.metal"
#include <algorithm>
#include <atomic>
#include <cstdint>
#include <iostream>
#include <limits>
#include <numeric>
#include <random>
#include <stdexcept>
#include <thread>
#include <vector>
static std::uint64_t checks=0,cases=0,pixels=0;
static void need(bool p,const char* what){++checks;if(!p)throw std::runtime_error(what);}
static std::uint32_t hash32(std::uint32_t v){auto s=v*747796405u+2891336453u;auto w=((s>>((s>>28u)+4u))^s)*277803737u;return (w>>22u)^w;}
static std::uint32_t seed(std::uint32_t x,std::uint32_t y,std::uint32_t frame,std::uint32_t sample){return hash32(hash32(x*2971u+y*6553u)^((frame*2u+sample)*0x9E3779B9u+313u));}
struct Batch {std::vector<uint> xy;};
static void fixture(uint w,uint h,uint style,bool world,uint group,uint simd,std::mt19937& rng){
  std::vector<uint> kinds(std::size_t(w)*h),want;
  for(uint y=0;y<h;++y)for(uint x=0;x<w;++x){
    uint k=1;
    if(style==0)k=0;
    if(style==1)k=2;
    if(style==2)k=((x%8==0)&&(y%8==0))?2:1;
    if(style==3)k=(rng()%11==0)?2:((rng()%3==0)?4:3);
    if(style==4)k=(x==w/2||y==h/2)?4:2;
    if(style==5)k=rng()%8;
    kinds[std::size_t(y)*w+x]=k;
    if(k==2||(!world&&k==4))want.push_back(rtptGlassPackPixel(x,y));
  }
  std::vector<Batch> batches;
  for(uint ty=0;ty<(h+7)/8;++ty)for(uint tx=0;tx<(w+7)/8;++tx){
    for(uint wave=0;wave<64/simd;++wave){Batch b;
      for(uint l=0;l<simd;++l){uint lane=wave*simd+l,x=tx*8+(lane%8),y=ty*8+lane/8;
        if(x<w&&y<h&&rtptGlassEligible(kinds[std::size_t(y)*w+x],world))b.xy.push_back(rtptGlassPackPixel(x,y));}
      if(!b.xy.empty())batches.push_back(b);
    }
  }
  std::shuffle(batches.begin(),batches.end(),rng);
  std::vector<uint> queue(std::size_t(w)*h+64,0xDEADBEEFu),hits(std::size_t(w)*h,0);
  uint count=0,groups=0;
  for(const auto& b:batches){const uint first=count,n=uint(b.xy.size());count+=n;
    groups+=rtptGlassAddedGroups(first,n,group);
    for(uint l=0;l<n;++l)queue[first+l]=b.xy[l];}
  need(count==want.size(),"counter != eligible pixels");need(groups==rtptGlassGroups(count,group),"indirect group total");
  for(uint i=count;i<queue.size();++i)need(queue[i]==0xDEADBEEFu,"queue overwrite");
  for(uint g=0;g<groups;++g)for(uint ly=0;ly<group/8;++ly)for(uint lx=0;lx<8;++lx){
    uint i=g*group+ly*8+lx;if(i>=count)continue;uint p=queue[i],x=rtptGlassPixelX(p),y=rtptGlassPixelY(p);
    need(x<w&&y<h,"packed coordinate bounds");need(rtptGlassEligible(kinds[std::size_t(y)*w+x],world),"wrong material");
    need(++hits[std::size_t(y)*w+x]==1,"duplicate work");
    uint origIndex=y*w+x,origX=origIndex%w,origY=origIndex/w;
    for(uint gs=0;gs<8;++gs)need(seed(x,y,7919,gs)==seed(origX,origY,7919,gs),"random seed changed");
    ++pixels;
  }
  for(uint p:want)need(hits[std::size_t(rtptGlassPixelY(p))*w+rtptGlassPixelX(p)]==1,"missing glass pixel");
  ++cases;
}
int main(){try{
  std::mt19937 rng(0x91ADF00Du);
  for(auto sh: {std::pair<uint,uint>{1,1},{7,9},{31,17},{63,65},{128,79},{257,133}})
    for(uint style=0;style<6;++style)for(bool world:{false,true})for(uint group:{32u,64u})for(uint wave:{16u,32u,64u})
      fixture(sh.first,sh.second,style,world,group,wave,rng);
  // Full-screen capacity and large pixel-coordinate packing, not performance scenes.
  fixture(1920,1080,1,false,32,32,rng);fixture(1025,513,3,true,64,32,rng);
  for(uint x:{0u,1u,32767u,65535u})for(uint y:{0u,1u,32768u,65535u}){
    uint p=rtptGlassPackPixel(x,y);need(rtptGlassPixelX(p)==x&&rtptGlassPixelY(p)==y,"16-bit coordinate roundtrip");}
  // Count arithmetic near uint32 max must not overflow on ceil(count / group).
  for(uint g:{32u,64u})for(uint n=0;n<4096;++n){uint first=std::numeric_limits<uint>::max()-4096+n;
    uint count=std::min<uint>(64,std::numeric_limits<uint>::max()-first);
    auto ref=((std::uint64_t(first)+count+g-1)/g)-((std::uint64_t(first)+g-1)/g);
    need(rtptGlassAddedGroups(first,count,g)==ref,"high-range group reservation overflow");}
  // Actual concurrent atomic reservations, with irregular counts and delayed writes.
  constexpr uint workers=8,batches=8192;std::vector<uint> lens(workers*batches);uint total=0;
  for(auto&n:lens){n=1+rng()%32;total+=n;}
  std::vector<uint> queue(total,0);std::atomic<uint> cursor{0},groups{0};std::vector<std::thread> threads;
  for(uint t=0;t<workers;++t)threads.emplace_back([&,t]{for(uint j=0;j<batches;++j){uint k=t*batches+j,n=lens[k];
    uint first=cursor.fetch_add(n,std::memory_order_relaxed);
    groups.fetch_add(rtptGlassAddedGroups(first,n,32),std::memory_order_relaxed);
    for(uint l=0;l<n;++l)queue[first+l]=k+1;}});
  for(auto& t:threads) t.join();
  need(cursor==total,"concurrent count");need(groups==rtptGlassGroups(total,32),"concurrent indirect groups");
  std::vector<uint> seen(lens.size(),0);for(uint k:queue){need(k>0&&k<=lens.size(),"unwritten reservation");++seen[k-1];}
  for(uint i=0;i<lens.size();++i)need(seen[i]==lens[i],"reservation lost");
  std::cout<<"{\"checks\":"<<checks<<",\"fixtures\":"<<cases<<",\"eligible_pixels\":"<<pixels<<",\"concurrent_reservations\":"<<lens.size()<<",\"metal_executed\":false}\n";
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}
