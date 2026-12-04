#include "../src/rtpt_core/config.h"
#include <stdexcept>
#include <iostream>
int main(){try{
  unsetenv("BM_RTPT_GLASS"); unsetenv("BM_RTPT_GLASS_PACK"); unsetenv("BM_RTPT_GLASS_DEFER"); unsetenv("BM_RTPT_GLASS_GROUP");
  unsetenv("BM_RTPT_CORE"); unsetenv("BM_RTPT_CORE_GI"); unsetenv("BM_RTPT_CORE_SHADOW");unsetenv("BM_RTPT_CORE_PIPELINES");unsetenv("BM_RTPT_CORE_INIT");
  setenv("BM_RTPT_CORE","1",1);setenv("BM_RTPT_CORE_GI","0",1);setenv("BM_RTPT_CORE_SHADOW","no",1);
  const auto c=bmr::rtptCoreConfig();
  if(c.mask()!=14)throw std::runtime_error("config/default override");
  setenv("BM_RTPT_CORE","0",1);setenv("BM_RTPT_CORE_GI","1",1);
  if(bmr::rtptCoreConfig().mask()!=14)throw std::runtime_error("configuration changed after shader compile");
  if(bmr::rtptCoreShaderPrefix()!="#define BM_RTPT_CORE_GI 0\n#define BM_RTPT_CORE_SHADOW 1\n#define BM_RTPT_GLASS_PACK 0\n#define BM_RTPT_GLASS_DEFER 0\n#define BM_RTPT_GLASS_GROUP 32\n")throw std::runtime_error("shader/host disagreement");
  std::cout<<"PASS frozen process configuration and explicit overrides\n";
}catch(const std::exception&e){std::cerr<<e.what()<<'\n';return 1;}}
