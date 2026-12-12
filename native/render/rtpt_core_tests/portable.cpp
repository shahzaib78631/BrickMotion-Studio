#include "../shaders/path_rtpt_work.metal"
#include "../src/rtpt_core/config.h"
#include "../src/rtpt_core/telemetry.h"
#include <algorithm>
#include <atomic>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <random>
#include <set>
#include <sstream>
#include <stdexcept>
#include <thread>
#include <vector>
static std::uint64_t assertions=0,cases=0,validSamples=0;
static void check(bool v,const char* s){++assertions;if(!v)throw std::runtime_error(s);}
static uint sampleValue(uint x,uint y,uint sx,uint sy,uint frame){return ((x*1973u+y*9277u)^(sx*17u+sy*37u+frame*26699u))|1u;}
static void schedule(unsigned w,unsigned h,unsigned frame,bool checker,std::mt19937& rng,int pattern){
  ++cases; const uint qw=(w+1)/2,qh=(h+1)/2,tx=(w+7)/8,ty=(h+7)/8;
  std::vector<uint> kind(w*h,0),tiles,legacy(qw*qh,0),actual(qw*qh,0),seen(qw*qh,0);
  for(uint y=0;y<h;++y)for(uint x=0;x<w;++x){
    bool opaque=pattern==0 ? false : pattern==1 ? true : pattern==2 ? (x>w/3&&x<2*w/3&&y>h/4&&y<3*h/4) : rng()%7==0;
    kind[y*w+x]=opaque?1u: (rng()%3==0?2u:3u);
  }
  for(uint y=0;y<ty;++y)for(uint x=0;x<tx;++x){bool opaque=false;
    for(uint dy=0;dy<8;++dy)for(uint dx=0;dx<8;++dx)if(x*8+dx<w&&y*8+dy<h)opaque|=kind[(y*8+dy)*w+x*8+dx]==1u;
    if(opaque)tiles.push_back(x|(y<<16));
  }
  std::shuffle(tiles.begin(),tiles.end(),rng); // arbitrary GPU append order
  const uint offx=frame&1u,offy=(frame>>1)&1u;
  for(uint qy=0;qy<qh;++qy)for(uint qx=0;qx<qw;++qx){
    if(checker&&((qx^qy^frame)&1u))continue;
    uint sx=std::min(qx*2+offx,w-1),sy=std::min(qy*2+offy,h-1);
    if(kind[sy*w+sx]==1)legacy[qy*qw+qx]=sampleValue(qx,qy,sx,sy,frame);
  }
  uint count=0,per=rtptCoreGiTilesPerGroup(checker);
  for(uint i=0;i<tiles.size();++i)count+=((i&(per-1))==0);
  check(count==rtptCoreGiGroupCount(uint(tiles.size()),checker),"indirect count");
  for(uint g=0;g<count;++g)for(uint lane=0;lane<64;++lane){
    uint i=rtptCoreGiTileIndex(g,lane,checker); if(i>=tiles.size())continue;
    auto work=rtptCoreGiLane(g,lane,tiles[i],checker,frame);
    check(i==work.tileIndex,"tile index");
    if(work.qx>=qw||work.qy>=qh)continue;
    check(!checker||((work.qx^work.qy^frame)&1u)==0,"checker phase");
    uint sx=std::min(work.qx*2+offx,w-1),sy=std::min(work.qy*2+offy,h-1);
    if(kind[sy*w+sx]!=1)continue;
    const uint q=work.qy*qw+work.qx;
    check(++seen[q]==1,"duplicate useful lane");++validSamples;
    actual[q]=sampleValue(work.qx,work.qy,sx,sy,frame);
  }
  for(uint q=0;q<qw*qh;++q)check(actual[q]==legacy[q],"missing or extra scheduled sample");
  // Poison ALL skipped slots as though an object moved away. Current source-kind guard
  // must stop these slots before loading stale GI. No actual radiance/denoiser is simulated.
  for(uint q=0;q<qw*qh;++q)if(!actual[q])actual[q]=0xBADCAFEu;
  for(uint qy=0;qy<qh;++qy)for(uint qx=0;qx<qw;++qx){
    if(checker&&((qx^qy^frame)&1u))continue;
    uint sx=std::min(qx*2+offx,w-1),sy=std::min(qy*2+offy,h-1);
    uint guarded=kind[sy*w+sx]==1 ? actual[qy*qw+qx] : 0;
    check(guarded==legacy[qy*qw+qx],"stale data guard");
  }
}
int main(int argc,char** argv){try{
  std::mt19937 rng(912431);
  for(uint w=1;w<=41;++w)for(uint h=1;h<=37;++h)for(uint p=0;p<4;++p){
    const uint frame=rng();schedule(w,h,frame,false,rng,int(p));schedule(w,h,frame,true,rng,int(p));
  }
  for(uint f=0;f<16;++f)for(uint w:{63u,64u,65u,127u,128u,129u,257u})for(uint h:{1u,9u,63u,128u}){
    schedule(w,h,f,false,rng,3);schedule(w,h,f,true,rng,3);
  }
  for(uint n=0;n<100000;++n)for(bool checker:{false,true}){
    uint per=rtptCoreGiTilesPerGroup(checker),g=rtptCoreGiGroupCount(n,checker);
    check(g==(n+per-1)/per,"group arithmetic");
    check(g*per>=n && (g==0 || (g-1)*per<n),"tight dispatch count");
  }
  check(bmr::rtptCoreHash("a",1)!=bmr::rtptCoreHash("b",1),"hash differentiates");
  std::ostringstream report;report<<"{\n  \"portable_executed\": true,\n  \"metal_executed\": false,\n  \"schedule_cases\": "<<cases<<",\n  \"useful_samples_checked\": "<<validSamples<<",\n  \"assertions\": "<<assertions<<",\n  \"scope\": \"shared scalar schedule, unordered tile lists, odd sizes, phases, skipped-slot guard; NOT image quality or GPU speed\"\n}\n";
  std::cout<<report.str();if(argc>1){std::ofstream out(argv[1]);if(!out)throw std::runtime_error("report open");out<<report.str();}
}catch(const std::exception& e){std::cerr<<"FAIL "<<e.what()<<'\n';return 1;}}
