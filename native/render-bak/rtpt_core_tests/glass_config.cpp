#include "../src/rtpt_core/config.h"
#include <iostream>
#include <stdexcept>
int main(){try{
  unsetenv("BM_RTPT_GLASS");unsetenv("BM_RTPT_GLASS_PACK");unsetenv("BM_RTPT_GLASS_DEFER");unsetenv("BM_RTPT_GLASS_GROUP");
  setenv("BM_RTPT_GLASS","1",1);setenv("BM_RTPT_GLASS_DEFER","0",1);setenv("BM_RTPT_GLASS_GROUP","64",1);
  const auto& c=bmr::rtptGlassConfig();if(!c.pack||c.defer||c.group!=64||c.mask()!=80)throw std::runtime_error("switch override");
  setenv("BM_RTPT_GLASS","0",1);setenv("BM_RTPT_GLASS_GROUP","32",1);
  if(!bmr::rtptGlassConfig().pack||bmr::rtptGlassConfig().group!=64)throw std::runtime_error("host/shader flag drift");
  auto pre=bmr::rtptCoreShaderPrefix();if(pre.find("#define BM_RTPT_GLASS_PACK 1\n#define BM_RTPT_GLASS_DEFER 0\n#define BM_RTPT_GLASS_GROUP 64\n")==std::string::npos)throw std::runtime_error("shader prefix");
  std::cout<<"PASS frozen glass configuration; no dependency on BM_RTPT_CORE\n";
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}
