#pragma once

#include <filesystem>
#include <functional>
#include "bmr/image.h"

namespace bmtools {

enum class MovieCodec { H264, Hevc, HevcMaster };  ///< both H.265s are Main 10: 10 bits a sample

/// H.264 aims at a bit rate (0 takes the size's own); H.265 at a constant quality.
struct MovieEncoding {
  MovieCodec codec = MovieCodec::H264;
  int bitRate = 0;
  double quality = 0;  ///< H.265 only, 0–1; 0 takes the codec's calibrated one
};

// Draws on a serial queue when the encoder has room. Throws on setup, drawing or encoding failure.
void encodeMovie(const std::filesystem::path& output, int width, int height, int fps, int frames,
                 const std::function<bmr::Image(int)>& draw, const MovieEncoding& encoding = {});

}  // namespace bmtools
