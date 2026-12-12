#include "rtpt_core/config.h"
#import "metal/impl.h"

#include "bmr/tolerances.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace bmr {

id<MTLBuffer> FrameBuffer::get(id<MTLDevice> device, uint64_t frame, size_t bytes) {
  id<MTLBuffer> __strong& slot = copies[frame % 3];
  if (!slot || slot.length < bytes) {
    size_t size = 4096;
    while (size < bytes) size *= 2;
    slot = [device newBufferWithLength:size options:MTLResourceStorageModeShared];
  }
  return slot;
}

namespace {

MTLVertexDescriptor* brickVertices() {
  // bmr::Vertex: position, normal, colour bytes (render_mesh.h), 28 bytes.
  MTLVertexDescriptor* d = [MTLVertexDescriptor new];
  d.attributes[0].format = MTLVertexFormatFloat3, d.attributes[0].offset = 0, d.attributes[0].bufferIndex = 0;
  d.attributes[1].format = MTLVertexFormatFloat3, d.attributes[1].offset = 12, d.attributes[1].bufferIndex = 0;
  d.attributes[2].format = MTLVertexFormatUChar4Normalized, d.attributes[2].offset = 24, d.attributes[2].bufferIndex = 0;
  d.layouts[0].stride = sizeof(Vertex);
  return d;
}

/// How a pipeline writes into the main pass's three targets.
enum class Writes { Depth, Opaque, Floor, Over, Glass, Transparent, Single, Dual, Least };

id<MTLRenderPipelineState> make(Device& device, NSString* vertex, NSString* fragment, Writes writes, MTLPixelFormat single, MTLPixelFormat depth, int samples, MTLVertexDescriptor* vertices,
                                std::string& error) {
  MTLRenderPipelineDescriptor* d = [MTLRenderPipelineDescriptor new];
  d.label = fragment ? fragment : vertex;
  d.vertexFunction = [device.library newFunctionWithName:vertex];
  d.fragmentFunction = fragment ? [device.library newFunctionWithName:fragment] : nil;
  d.depthAttachmentPixelFormat = depth;
  d.rasterSampleCount = static_cast<NSUInteger>(samples);
  d.vertexDescriptor = vertices;
  if (writes == Writes::Single || writes == Writes::Dual || writes == Writes::Least) {
    d.colorAttachments[0].pixelFormat = single;
    if (writes == Writes::Dual) d.colorAttachments[1].pixelFormat = single;
    if (writes == Writes::Least) {  // each channel keeps the least written to it
      MTLRenderPipelineColorAttachmentDescriptor* c = d.colorAttachments[0];
      c.blendingEnabled = YES;
      c.rgbBlendOperation = c.alphaBlendOperation = MTLBlendOperationMin;
      c.sourceRGBBlendFactor = c.sourceAlphaBlendFactor = c.destinationRGBBlendFactor = c.destinationAlphaBlendFactor = MTLBlendFactorOne;
    }
  } else {
    MTLRenderPipelineColorAttachmentDescriptor* c = d.colorAttachments[0];
    MTLRenderPipelineColorAttachmentDescriptor* sum = d.colorAttachments[1];
    MTLRenderPipelineColorAttachmentDescriptor* rev = d.colorAttachments[2];
    MTLRenderPipelineColorAttachmentDescriptor* amb = d.colorAttachments[3];
    c.pixelFormat = kColorFormat, sum.pixelFormat = kAccumFormat, rev.pixelFormat = kRevealFormat, amb.pixelFormat = kAmbientFormat;
    sum.writeMask = rev.writeMask = MTLColorWriteMaskNone;
    if (writes == Writes::Depth) c.writeMask = MTLColorWriteMaskNone;
    if (writes != Writes::Opaque && writes != Writes::Floor) amb.writeMask = MTLColorWriteMaskNone;
    if (writes == Writes::Over || writes == Writes::Floor) {
      // Colour arrives already multiplied by its coverage.
      c.blendingEnabled = YES;
      c.sourceRGBBlendFactor = c.sourceAlphaBlendFactor = MTLBlendFactorOne;
      c.destinationRGBBlendFactor = c.destinationAlphaBlendFactor = MTLBlendFactorOneMinusSourceAlpha;
    } else if (writes == Writes::Glass || writes == Writes::Transparent) {
      c.writeMask = MTLColorWriteMaskNone;
      sum.writeMask = rev.writeMask = MTLColorWriteMaskAll;
      sum.blendingEnabled = YES;  // accum += layer
      sum.sourceRGBBlendFactor = sum.sourceAlphaBlendFactor = MTLBlendFactorOne;
      sum.destinationRGBBlendFactor = sum.destinationAlphaBlendFactor = MTLBlendFactorOne;
      rev.blendingEnabled = YES;  // reveal += the layer's optical depth
      rev.sourceRGBBlendFactor = rev.sourceAlphaBlendFactor = MTLBlendFactorOne;
      rev.destinationRGBBlendFactor = rev.destinationAlphaBlendFactor = MTLBlendFactorOne;
      // Glass clears shares.g, which says the floor there is open (shaders/brick.metal).
      if (writes == Writes::Glass) amb.writeMask = MTLColorWriteMaskGreen;
    }
  }
  NSError* err = nil;
  id<MTLRenderPipelineState> state = d.vertexFunction && (d.fragmentFunction || !fragment) ? [device.device newRenderPipelineStateWithDescriptor:d error:&err] : nil;
  if (!state && error.empty()) error = std::string(d.label.UTF8String) + ": " + (err ? err.localizedDescription.UTF8String : "function not found");
  return state;
}

id<MTLDepthStencilState> depth(Device& device, MTLCompareFunction compare, bool write) {
  MTLDepthStencilDescriptor* d = [MTLDepthStencilDescriptor new];
  d.depthCompareFunction = compare;
  d.depthWriteEnabled = write;
  return [device.device newDepthStencilStateWithDescriptor:d];
}

}  // namespace

Pipelines makePipelines(Device& device, std::string& error) {
  Pipelines p;
  const MTLPixelFormat none = MTLPixelFormatInvalid, depth32 = MTLPixelFormatDepth32Float;
  p.brick = make(device, @"brickVertex", @"brickFragment", Writes::Opaque, none, depth32, kSamples, brickVertices(), error);
  p.glassPreview = make(device, @"brickVertex", @"glassFragment", Writes::Glass, none, depth32, kSamples, brickVertices(), error);
  p.glassDepth = make(device, @"brickVertex", nil, Writes::Depth, none, depth32, kSamples, brickVertices(), error);
  p.glass = make(device, @"brickVertex", @"glassTransportFragment", Writes::Opaque, none, depth32, kSamples, brickVertices(), error);
  p.transparent = make(device, @"brickVertex", @"transparentFragment", Writes::Transparent, none, depth32, kSamples, brickVertices(), error);
  p.floor = make(device, @"floorVertex", @"floorFragment", Writes::Floor, none, depth32, kSamples, nil, error);
  p.ao = make(device, @"screenVertex", @"aoFragment", Writes::Single, MTLPixelFormatRGBA8Unorm, none, 1, nil, error);
  p.aoBlur = make(device, @"screenVertex", @"aoBlurFragment", Writes::Single, MTLPixelFormatRGBA8Unorm, none, 1, nil, error);
  p.sspt = make(device, @"screenVertex", @"ssptFragment", Writes::Dual, MTLPixelFormatRGBA16Float, none, 1, nil, error);
  p.ssptBlur = make(device, @"screenVertex", @"ssptBlurFragment", Writes::Dual, MTLPixelFormatRGBA16Float, none, 1, nil, error);
  p.rmidtFront = make(device, @"brickVertex", @"rmidtFrontFragment", Writes::Dual, MTLPixelFormatRGBA16Float, depth32, 1, brickVertices(), error);
  p.rmidtBack = make(device, @"brickVertex", @"rmidtBackFragment", Writes::Single, MTLPixelFormatRGBA16Float, depth32, 1, brickVertices(), error);
  p.rmidtResolve = make(device, @"screenVertex", @"rmidtResolveFragment", Writes::Single, MTLPixelFormatRGBA16Float, none, 1, nil, error);
  p.pathResolve = make(device, @"screenVertex", @"pathResolveFragment", Writes::Single, MTLPixelFormatBGRA8Unorm_sRGB, none, 1, nil, error);
  p.rtptPresent = make(device, @"screenVertex", @"rtptPresentFragment", Writes::Single, MTLPixelFormatBGRA8Unorm_sRGB, none, 1, nil, error);
  auto makeRtptGbuf = [&](NSString* vertex, NSString* fragment, MTLVertexDescriptor* vd) -> id<MTLRenderPipelineState> {
    MTLRenderPipelineDescriptor* d = [MTLRenderPipelineDescriptor new];
    d.label = fragment;
    d.vertexFunction = [device.library newFunctionWithName:vertex];
    d.fragmentFunction = [device.library newFunctionWithName:fragment];
    d.depthAttachmentPixelFormat = depth32;
    d.rasterSampleCount = 1;
    d.vertexDescriptor = vd;
    d.colorAttachments[0].pixelFormat = MTLPixelFormatRGBA32Float;
    d.colorAttachments[1].pixelFormat = MTLPixelFormatRGBA16Float;
    d.colorAttachments[2].pixelFormat = MTLPixelFormatRGBA8Unorm;
    d.colorAttachments[3].pixelFormat = MTLPixelFormatRG16Float;
    NSError* err = nil;
    return d.vertexFunction && d.fragmentFunction ? [device.device newRenderPipelineStateWithDescriptor:d error:&err] : nil;
  };
  p.rtptGbufOpaque = makeRtptGbuf(@"rtptGbufVertex", @"rtptGbufOpaqueFragment", brickVertices());
  p.rtptGbufGlass = makeRtptGbuf(@"rtptGbufVertex", @"rtptGbufGlassFragment", brickVertices());
  p.rtptGbufFloor = makeRtptGbuf(@"rtptGbufFloorVertex", @"rtptGbufFloorFragment", nil);
  auto makeRtptMsaa = [&](NSString* vertex, NSString* fragment, MTLVertexDescriptor* vd) -> id<MTLRenderPipelineState> {
    MTLRenderPipelineDescriptor* d = [MTLRenderPipelineDescriptor new];
    d.label = fragment;
    d.vertexFunction = [device.library newFunctionWithName:vertex];
    d.fragmentFunction = [device.library newFunctionWithName:fragment];
    d.depthAttachmentPixelFormat = depth32;
    d.rasterSampleCount = 4;
    d.vertexDescriptor = vd;
    d.colorAttachments[0].pixelFormat = MTLPixelFormatRG32Uint;
    NSError* err = nil;
    return d.vertexFunction && d.fragmentFunction ? [device.device newRenderPipelineStateWithDescriptor:d error:&err] : nil;
  };
  p.rtptMsaaOpaque = makeRtptMsaa(@"rtptMsaaVertex", @"rtptMsaaOpaqueFragment", brickVertices());
  p.rtptMsaaGlass = makeRtptMsaa(@"rtptMsaaVertex", @"rtptMsaaGlassFragment", brickVertices());
  p.rtptMsaaFloor = makeRtptMsaa(@"rtptMsaaFloorVertex", @"rtptMsaaFloorFragment", nil);
  auto makeCompute = [&](NSString* name) -> id<MTLComputePipelineState> {
    if (id<MTLFunction> fn = [device.library newFunctionWithName:name]) {
      NSError* ce = nil;
      if (rtptCoreConfig().pipelines && [name hasPrefix:@"rtpt"]) {
        MTLComputePipelineDescriptor* d = [MTLComputePipelineDescriptor new];
        d.computeFunction = fn;
        d.label = name;
        d.maxTotalThreadsPerThreadgroup = ([name isEqualToString:@"rtptSharcResolve"] ||
                                           [name isEqualToString:@"rtptSurfCacheResolve"]) ? 256 : 64;
        return [device.device newComputePipelineStateWithDescriptor:d options:MTLPipelineOptionNone reflection:nil error:&ce];
      }
      return [device.device newComputePipelineStateWithFunction:fn error:&ce];
    }
    return nil;
  };
  p.pathTrace = makeCompute(@"pathTrace");
  p.hybridRtGlass = makeCompute(@"hybridRtGlass");
  p.hybridRtGiRefl = makeCompute(@"hybridRtGiRefl");
  p.hybridRtTemporal = makeCompute(@"hybridRtTemporal");
  p.neuralFeatures = makeCompute(@"neuralFeatureKernel");
  p.neuralInfer = makeCompute(@"neuralInferKernel");
  p.rtptSharcResolve = makeCompute(@"rtptSharcResolve");
  p.rtptSurfCacheResolve = makeCompute(@"rtptSurfCacheResolve");
  p.rtptDirectPass = makeCompute(@"rtptDirectPass");
  p.rtptSnapGbuffer = makeCompute(@"rtptSnapGbuffer");
  if (std::getenv("BM_RTPT_CENSUS")) p.rtptReuseCensus = makeCompute(@"rtptReuseCensus");  // foundation test 2
  p.rtptFloorPlateBake = makeCompute(@"rtptFloorPlateBake");
  p.rtptFloorPlateAbsorb = makeCompute(@"rtptFloorPlateAbsorb");
  p.rtptFloorPlateCommit = makeCompute(@"rtptFloorPlateCommit");
  p.rtptFloorPlateFilter = makeCompute(@"rtptFloorPlateFilter");
  p.rtptTraceFloorDeltaHalf = makeCompute(@"rtptTraceFloorDeltaHalf");
  p.rtptFilterFloorDeltaHalf = makeCompute(@"rtptFilterFloorDeltaHalf");
  p.rtptTraceFloor = makeCompute(@"rtptTraceFloor");
  p.rtptTraceGiQuarter = makeCompute(@"rtptTraceGiQuarter");
  p.rtptUpsampleGi = makeCompute(@"rtptUpsampleGi");
  p.rtptTraceSpec = makeCompute(@"rtptTraceSpec");
  // RTPT_Glass_NoDiag_v1: the default specialization keeps every diagnostic; the no-diagnostic one is built only when
  // BM_RTPT_GLASS_NODIAG=1 at launch (and used only for split view 0).
  auto makeGlassVariant = [&](bool fast, bool required) -> id<MTLComputePipelineState> {
    MTLFunctionConstantValues* cv = [MTLFunctionConstantValues new];
    [cv setConstantValue:&fast type:MTLDataTypeBool atIndex:31];
    NSError* fnErr = nil;
    id<MTLFunction> fn = [device.library newFunctionWithName:@"rtptTraceGlass" constantValues:cv error:&fnErr];
    NSError* psErr = nil;
    id<MTLComputePipelineState> ps = fn ? [device.device newComputePipelineStateWithFunction:fn error:&psErr] : nil;
    if (!ps) {
      NSString* detail = fnErr ? fnErr.localizedDescription : (psErr ? psErr.localizedDescription : @"unknown error");
      if (!required) NSLog(@"[RTPT] Optional no-diagnostic glass pipeline unavailable: %@. Using original.", detail);
      else std::fprintf(stderr, "rtptTraceGlass: %s\n", detail.UTF8String);
    }
    return ps;
  };
  p.rtptTraceGlass = makeGlassVariant(false, true);
  if (const char* fastGlass = std::getenv("BM_RTPT_GLASS_NODIAG"); fastGlass && std::strcmp(fastGlass, "1") == 0)
    p.rtptTraceGlassNoDiag = makeGlassVariant(true, false);
  p.rtptSvgfTemporal = makeCompute(@"rtptSvgfTemporal");
  p.rtptSvgfAtrous = makeCompute(@"rtptSvgfAtrous");
  p.rtptSvgfAtrousDiff = makeCompute(@"rtptSvgfAtrousDiff");
  p.rtptMovieSpecBlur = makeCompute(@"rtptMovieSpecBlur");
  p.rtptResolveTaa = makeCompute(@"rtptResolveTaa");
  p.rtptReModulateTrace = makeCompute(@"rtptReModulateTrace");
  p.rtptResolveTaau = makeCompute(@"rtptResolveTaau");
  p.edges = make(device, @"edgeVertex", @"edgeFragment", Writes::Over, none, depth32, kSamples, nil, error);
  p.height = make(device, @"heightVertex", @"heightFragment", Writes::Least, MTLPixelFormatRG16Float, none, 1, brickVertices(), error);
  p.shadow = make(device, @"shadowVertex", nil, Writes::Single, none, depth32, 1, brickVertices(), error);
  p.composite = make(device, @"screenVertex", @"compositeFragment", Writes::Single, MTLPixelFormatBGRA8Unorm_sRGB, none, 1, nil, error);
  p.lens = make(device, @"screenVertex", @"lensFragment", Writes::Single, MTLPixelFormatBGRA8Unorm_sRGB, none, 1, nil, error);
  p.mask = make(device, @"brickVertex", @"maskFragment", Writes::Single, MTLPixelFormatR8Unorm, none, 1, brickVertices(), error);
  p.ids = make(device, @"brickVertex", @"idFragment", Writes::Single, MTLPixelFormatR32Uint, depth32, 1, brickVertices(), error);
  p.shadowDepth = depth(device, MTLCompareFunctionLessEqual, true);  // the shadow map is not reversed: nearer the light is less
  // Depth is reversed (common.metal): nearer is greater.
  p.depthWrite = depth(device, MTLCompareFunctionGreaterEqual, true);
  p.depthWriteLess = depth(device, MTLCompareFunctionLessEqual, true);
  p.depthRead = depth(device, MTLCompareFunctionGreaterEqual, false);
  p.depthNone = depth(device, MTLCompareFunctionAlways, false);
  MTLSamplerDescriptor* s = [MTLSamplerDescriptor new];
  s.minFilter = s.magFilter = MTLSamplerMinMagFilterLinear;
  s.mipFilter = MTLSamplerMipFilterLinear;
  p.smooth = [device.device newSamplerStateWithDescriptor:s];
  MTLSamplerDescriptor* sh = [MTLSamplerDescriptor new];
  sh.minFilter = sh.magFilter = MTLSamplerMinMagFilterLinear;
  sh.compareFunction = MTLCompareFunctionLessEqual;  // the shadow map is an ordinary depth map: nearer the light is less
  sh.sAddressMode = sh.tAddressMode = MTLSamplerAddressModeClampToEdge;
  p.shadowSampler = [device.device newSamplerStateWithDescriptor:sh];
  p.ok = p.height && p.ao && p.aoBlur && p.mask && p.ids && p.brick && p.glassDepth && p.glassPreview && p.glass && p.transparent && p.floor && p.edges && p.shadow && p.composite && p.depthWrite && p.shadowDepth && p.smooth && p.shadowSampler;
  return p;
}

}  // namespace bmr
