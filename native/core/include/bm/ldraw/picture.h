#pragma once
// The pictures BrickLink Studio embeds in printed parts (`0 PE_TEX_INFO`), turned into flat
// coloured triangles, so that every renderer can draw a print without sampling images.
#include <cstdint>
#include <optional>
#include <string_view>
#include <vector>

namespace bm::ldraw {

struct Image {
  int width = 0, height = 0;
  std::vector<uint8_t> rgba;  ///< 4 bytes per pixel, top row first, not premultiplied
};

/// A picture as triangles that cover its whole rectangle once.
struct Picture {
  std::vector<float> points;        ///< x right, y down, both 0..1
  std::vector<uint32_t> triangles;  ///< 3 points each
  std::vector<uint32_t> colors;     ///< per triangle: 0xFFRRGGBB (sRGB), or 0 where the picture is transparent
  /// How large a thing may be missing or out of place, as a share of the picture's shorter side.
  float lost = 0;
};

/// How finely a picture is traced: the most triangles it may have, and about how many pixels
/// across it is looked at.
struct TraceDetail {
  size_t triangles = 10000;
  int side = 1000;
};
/// For parts drawn small.
inline constexpr TraceDetail kLowTraceDetail{1500, 500};

/// Reads a base64 PNG of the one kind Studio writes (8-bit RGBA, not interlaced). Nothing for
/// anything else, or if it is damaged.
std::optional<Image> decodePicture(std::string_view base64);

/// Traces the areas of one colour and triangulates them, with more detail lost the fewer
/// triangles are allowed. Colours that are blends along a soft edge go to one side of it.
Picture tracePicture(const Image& image, TraceDetail detail = {});

}  // namespace bm::ldraw
