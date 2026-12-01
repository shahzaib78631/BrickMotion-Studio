// The movie encoder's codecs: what each writes into the file, and that the picture survives.
#import <AVFoundation/AVFoundation.h>
#include <catch2/catch_test_macros.hpp>
#include <cstdlib>
#include <filesystem>
#include "movie_encoder.h"

#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"

namespace {
constexpr int kSize = 256, kFrames = 12;
constexpr int kBars[4][3] = {{200, 30, 30}, {30, 160, 60}, {40, 60, 190}, {245, 245, 245}};

bmr::Image bars(int) {
  bmr::Image image;
  image.width = image.height = kSize;
  image.rgba.resize(size_t(kSize) * kSize * 4);
  for (int y = 0; y < kSize; ++y)
    for (int x = 0; x < kSize; ++x)
      for (int c = 0; c < 4; ++c) image.rgba[size_t(y * kSize + x) * 4 + c] = c == 3 ? 255 : uint8_t(kBars[x / 64][c]);
  return image;
}

AVAssetTrack* encode(bmtools::MovieCodec codec, AVURLAsset* __strong& asset) {
  const auto path = std::filesystem::temp_directory_path() / ("bm-encoder-test-" + std::to_string(int(codec)) + ".mp4");
  std::filesystem::remove(path);
  bmtools::encodeMovie(path, kSize, kSize, 30, kFrames, bars, {codec});
  asset = [AVURLAsset URLAssetWithURL:[NSURL fileURLWithPath:@(path.c_str())] options:nil];
  return [asset tracksWithMediaType:AVMediaTypeVideo].firstObject;
}

int depth(CMFormatDescriptionRef format) {
  NSNumber* bits = (__bridge NSNumber*)CMFormatDescriptionGetExtension(format, kCMFormatDescriptionExtension_BitsPerComponent);
  return bits ? bits.intValue : 8;
}
}  // namespace

TEST_CASE("the movie encoder writes the codec it was asked for", "[movie]") {
  using bmtools::MovieCodec;
  for (const auto codec : {MovieCodec::H264, MovieCodec::Hevc, MovieCodec::HevcMaster}) {
    @autoreleasepool {
      CAPTURE(int(codec));
      AVURLAsset* asset = nil;
      AVAssetTrack* track = encode(codec, asset);
      REQUIRE(track);
      CMFormatDescriptionRef format = (__bridge CMFormatDescriptionRef)track.formatDescriptions.firstObject;
      // QuickTime and iPhones only play H.265 tagged hvc1.
      CHECK(CMFormatDescriptionGetMediaSubType(format) == (codec == MovieCodec::H264 ? 'avc1' : 'hvc1'));
      CHECK(depth(format) == (codec == MovieCodec::H264 ? 8 : 10));

      AVAssetReader* reader = [AVAssetReader assetReaderWithAsset:asset error:nil];
      AVAssetReaderTrackOutput* output = [AVAssetReaderTrackOutput
        assetReaderTrackOutputWithTrack:track
                         outputSettings:@{(__bridge NSString*)kCVPixelBufferPixelFormatTypeKey: @(kCVPixelFormatType_32BGRA)}];
      [reader addOutput:output];
      REQUIRE([reader startReading]);
      int frames = 0;
      while (CMSampleBufferRef sample = [output copyNextSampleBuffer]) {
        if (CVImageBufferRef buffer = CMSampleBufferGetImageBuffer(sample)) {
          if (frames++ == 0) {
            CVPixelBufferLockBaseAddress(buffer, kCVPixelBufferLock_ReadOnly);
            const auto* row = static_cast<const uint8_t*>(CVPixelBufferGetBaseAddress(buffer)) + CVPixelBufferGetBytesPerRow(buffer) * (kSize / 2);
            for (int bar = 0; bar < 4; ++bar)
              for (int c = 0; c < 3; ++c) {
                CAPTURE(bar, c);
                CHECK(std::abs(int(row[size_t(bar * 64 + 32) * 4 + size_t(2 - c)]) - kBars[bar][c]) <= 12);
              }
            CVPixelBufferUnlockBaseAddress(buffer, kCVPixelBufferLock_ReadOnly);
          }
        }
        CFRelease(sample);
      }
      CHECK(frames == kFrames);
    }
  }
}

#pragma clang diagnostic pop
