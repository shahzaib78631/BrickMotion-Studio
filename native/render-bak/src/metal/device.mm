#import "metal/device.h"

#include "rtpt_core/config.h"
#include <mutex>
#include <string>
#include "bmr/device.h"

namespace bmr {
extern const char* const kShaderSource[];

namespace {
std::once_flag gOnce;
Device* gDevice = nullptr;
std::string gError;

void make() {
  @autoreleasepool {
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    if (!device) {
      gError = "no Metal device";
      return;
    }
    // The shaders are compiled here, from their text, because the offline compiler is an
    // optional download that this project does not require. A test compiles them too, so a
    // mistake in one fails the test run rather than the first launch.
    NSMutableString* source = [NSMutableString stringWithFormat:@"#define BM_GLASS_RAY_QUERY %d\n", device.supportsRaytracingFromRender ? 1 : 0];
    const auto& core = rtptCoreConfig();
    const auto& glass = rtptGlassConfig();
    // Banners only when a flag is on: tools promise one-line errors (bmexport test), so default runs stay silent.
    if (glass.pack || glass.defer || glass.stats || glass.x2 || glass.skip)
      std::fprintf(stderr, "RTPT GLASS: pack=%d defer=%d group=%u stats=%d x2=%u skip=%d overlap=%u (opt-in; native speed/image validation required)\n",
                   glass.pack, glass.defer, glass.group, glass.stats, glass.x2, glass.skip, glass.overlap);
    [source appendString:[NSString stringWithUTF8String:rtptCoreShaderPrefix().c_str()]];
    if (core.mask() != 0u)
      std::fprintf(stderr, "RTPT CORE: mask=%u gi=%d shadow=%d pipelines=%d init=%d (GPU speed unverified)\n",
                   core.mask(), core.gi, core.shadow, core.pipelines, core.init);
    for (size_t i = 0; kShaderSource[i]; i++) [source appendString:[NSString stringWithUTF8String:kShaderSource[i]]];
    MTLCompileOptions* options = [MTLCompileOptions new];
    options.languageVersion = MTLLanguageVersion3_1;
    NSError* error = nil;
    id<MTLLibrary> library = [device newLibraryWithSource:source options:options error:&error];
    if (!library) {
      gError = error ? std::string(error.localizedDescription.UTF8String) : "the shaders did not compile";
      return;
    }
    gDevice = new Device{device, [device newCommandQueue], library};
  }
}
}  // namespace

Device* sharedDevice() {
  std::call_once(gOnce, make);
  return gDevice;
}

bool gpuAvailable() { return sharedDevice() != nullptr; }
void* gpuDevice() {
  Device* d = sharedDevice();
  return d ? (__bridge void*)d->device : nullptr;
}
const char* shaderError() {
  sharedDevice();
  return gError.c_str();
}

}  // namespace bmr
