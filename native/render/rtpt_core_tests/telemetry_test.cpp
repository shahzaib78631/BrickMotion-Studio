#include "../src/rtpt_core/telemetry.h"
#include <filesystem>
#include <fstream>
#include <set>
#include <sstream>
#include <stdexcept>
#include <thread>
#include <vector>
#include <iostream>
int main(){namespace fs=std::filesystem;try{
  fs::path dir=fs::temp_directory_path()/("rtpt-core-log-"+std::to_string(getpid()));fs::create_directories(dir);
  setenv("BM_RTPT_TIMINGS",(dir/"run").c_str(),1);
  auto log=bmr::RtptCoreFrameLog::open("test");if(!log)throw std::runtime_error("open");
  std::vector<std::thread> threads;
  for(unsigned t=0;t<8;++t)threads.emplace_back([log,t]{for(unsigned i=0;i<1000;++i){
    bmr::RtptCoreFrameRecord r;r.sequence=log->nextSequence();r.camera=t;
    log->complete(r,true,1.0);log->present(r,double(r.sequence+1)/60.0);
  }});
  log.reset(); // callbacks/threads must retain their own owner
  for(auto&t:threads)t.join();
  unsigned lines=0;std::set<unsigned> complete,present;
  for(const auto& ent:fs::directory_iterator(dir)){
    std::ifstream in(ent.path());std::string row;std::getline(in,row);
    while(std::getline(in,row)){++lines;std::istringstream stream(row);std::string event,id;std::getline(stream,event,',');std::getline(stream,id,',');
      (event=="complete"?complete:present).insert(unsigned(std::stoul(id)));
    }
  }
  if(lines!=16000||complete.size()!=8000||complete!=present)throw std::runtime_error("lost/interleaved telemetry");
  fs::remove_all(dir);std::cout<<"PASS 16000 concurrent rows, 8000 unique complete/present pairs, shared lifetime\n";
}catch(const std::exception&e){std::cerr<<e.what()<<'\n';return 1;}}
