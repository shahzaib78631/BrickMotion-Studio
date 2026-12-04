#pragma once
// Optional asynchronous measurements. No Metal objects or renderer pointers are owned here.
// Writes a buffered CSV only when BM_RTPT_TIMINGS is set. This diagnostic has overhead.
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <mutex>
#include <string>
#include <unistd.h>
namespace bmr {
inline std::uint64_t rtptCoreHash(const void* data, std::size_t n,
                                 std::uint64_t seed=1469598103934665603ull) {
  const auto* p=static_cast<const unsigned char*>(data);
  for(std::size_t i=0;i<n;++i) seed=(seed ^ p[i])*1099511628211ull;
  return seed;
}
struct RtptCoreFrameRecord {
  std::uint64_t sequence=0, camera=0, lighting=0, revision=0;
  unsigned mask=0, frame=0, still=0, width=0, height=0, traceWidth=0, traceHeight=0, maxSamples=0;
  bool split=false, drawable=false, alternateRenderer=false;
  double cpuMs=0.0, waitMs=0.0;
};
class RtptCoreFrameLog {
  std::FILE* file_=nullptr;
  std::string renderer_;
  std::mutex mutex_;
  std::atomic<std::uint64_t> sequence_{0};
  unsigned rows_=0;
  RtptCoreFrameLog(std::FILE* f,const char* name):file_(f),renderer_(name){
    std::setvbuf(file_,nullptr,_IOFBF,65536);
    std::fputs("event,sequence,renderer,mask,frame,still,width,height,trace_width,trace_height,max_samples,camera,lighting,revision,split_profile,drawable,alternate_renderer,completed,gpu_ms,cpu_ms,wait_ms,presented_seconds\n",file_);
    std::fflush(file_);
  }
  void row(const char* event,const RtptCoreFrameRecord& r,bool completed,double gpuMs,double presented) {
    std::lock_guard<std::mutex> lock(mutex_);
    std::fprintf(file_,"%s,%llu,%s,%u,%u,%u,%u,%u,%u,%u,%u,%llu,%llu,%llu,%d,%d,%d,%d,%.9f,%.9f,%.9f,%.9f\n",
       event,static_cast<unsigned long long>(r.sequence),renderer_.c_str(),r.mask,r.frame,r.still,r.width,r.height,
       r.traceWidth,r.traceHeight,r.maxSamples,static_cast<unsigned long long>(r.camera),
       static_cast<unsigned long long>(r.lighting),static_cast<unsigned long long>(r.revision),
       r.split,r.drawable,r.alternateRenderer,completed,gpuMs,r.cpuMs,r.waitMs,presented);
    if((++rows_ & 63u)==0u || !completed)std::fflush(file_);
  }
public:
  ~RtptCoreFrameLog(){if(file_)std::fclose(file_);}
  RtptCoreFrameLog(const RtptCoreFrameLog&)=delete;
  RtptCoreFrameLog& operator=(const RtptCoreFrameLog&)=delete;
  static std::shared_ptr<RtptCoreFrameLog> open(const char* renderer) {
    const char* prefix=std::getenv("BM_RTPT_TIMINGS");
    if(!prefix || !*prefix)return {};
    static std::atomic<unsigned> session{0};
    const std::string path=std::string(prefix)+"-"+renderer+"-"+std::to_string(getpid())+"-"+std::to_string(session.fetch_add(1))+".csv";
    std::FILE* f=std::fopen(path.c_str(),"wx");
    if(!f){std::fprintf(stderr,"RTPT timing log cannot be created: %s\n",path.c_str());return {};}
    std::fprintf(stderr,"RTPT timing log: %s (GPU time and presentation are separate metrics)\n",path.c_str());
    return std::shared_ptr<RtptCoreFrameLog>(new RtptCoreFrameLog(f,renderer));
  }
  std::uint64_t nextSequence(){return sequence_.fetch_add(1,std::memory_order_relaxed);}
  void complete(const RtptCoreFrameRecord& r,bool completed,double gpuMs){row("complete",r,completed,gpuMs,0.0);}
  void present(const RtptCoreFrameRecord& r,double seconds){row("present",r,true,0.0,seconds);}
};
} // namespace bmr
