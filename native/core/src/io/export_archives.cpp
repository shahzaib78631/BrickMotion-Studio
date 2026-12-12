// Writing archives other apps open: BrickLink Studio .io, a ZIP of model.ldr protected with
// Studio's public format password.
#include <cstdint>
#include <string>
#include <vector>
#include <miniz.h>
#include "bm/io.h"

namespace bm::io {
namespace {

constexpr char kFormatPassword[] = "soho0909";
// 2026-01-01 00:00 in DOS form: archives are the same bytes for the same model.
constexpr uint16_t kDosTime = 0;
constexpr uint16_t kDosDate = ((2026 - 1980) << 9) | (1 << 5) | 1;

void put16(std::string& out, uint32_t v) {
  out += static_cast<char>(v & 255);
  out += static_cast<char>((v >> 8) & 255);
}
void put32(std::string& out, uint32_t v) {
  put16(out, v & 0xFFFF);
  put16(out, v >> 16);
}

uint32_t crcStep(uint32_t crc, unsigned char byte) {
  static const auto table = [] {
    std::vector<uint32_t> t(256);
    for (uint32_t i = 0; i < 256; i++) {
      uint32_t c = i;
      for (int b = 0; b < 8; b++) c = (c >> 1) ^ ((c & 1) ? 0xEDB88320u : 0u);
      t[i] = c;
    }
    return t;
  }();
  return (crc >> 8) ^ table[(crc ^ byte) & 255];
}

/// Traditional PKZIP encryption of `data` (already deflated), with its 12-byte header.
std::string encrypt(std::string_view data, uint32_t crc) {
  uint32_t k0 = 0x12345678, k1 = 0x23456789, k2 = 0x34567890;
  auto advance = [&](unsigned char byte) {
    k0 = crcStep(k0, byte);
    k1 = (k1 + (k0 & 255)) * 134775813u + 1;
    k2 = crcStep(k2, static_cast<unsigned char>(k1 >> 24));
  };
  for (const char* p = kFormatPassword; *p; p++) advance(static_cast<unsigned char>(*p));
  std::string plain;
  plain.reserve(12 + data.size());
  // The header's first 11 bytes only need to differ between files; derive them from the CRC.
  uint32_t seed = crc ^ 0x9E3779B9u;
  for (int i = 0; i < 11; i++) {
    seed = seed * 1664525u + 1013904223u;
    plain += static_cast<char>(seed >> 24);
  }
  plain += static_cast<char>(crc >> 24);  // the check byte readers compare (no data descriptor)
  plain.append(data);
  std::string out(plain.size(), '\0');
  for (size_t i = 0; i < plain.size(); i++) {
    const uint32_t temp = k2 | 2;
    const auto c = static_cast<unsigned char>(plain[i]);
    out[i] = static_cast<char>(c ^ static_cast<unsigned char>((temp * (temp ^ 1)) >> 8));
    advance(c);
  }
  return out;
}

struct ZipEntry {
  std::string name;
  std::string data;
};

/// A ZIP of deflated entries, each encrypted with the format password when `protect`.
std::string writeZip(const std::vector<ZipEntry>& entries, bool protect) {
  std::string out, directory;
  for (const ZipEntry& e : entries) {
    const auto* src = reinterpret_cast<const unsigned char*>(e.data.data());
    const auto crc = static_cast<uint32_t>(mz_crc32(MZ_CRC32_INIT, src, e.data.size()));
    size_t packedSize = 0;
    // Negative window bits: raw deflate, no zlib header, as ZIP wants.
    const int flags = static_cast<int>(tdefl_create_comp_flags_from_zip_params(6, -MZ_DEFAULT_WINDOW_BITS, MZ_DEFAULT_STRATEGY));
    void* packed = tdefl_compress_mem_to_heap(e.data.data(), e.data.size(), &packedSize, flags);
    if (!packed && !e.data.empty()) throw Error("Could not compress " + e.name + ".");
    std::string body(static_cast<const char*>(packed), packed ? packedSize : 0);
    mz_free(packed);
    if (protect) body = encrypt(body, crc);
    const uint32_t bits = protect ? 1u : 0u;
    const auto offset = static_cast<uint32_t>(out.size());
    put32(out, 0x04034B50u);
    put16(out, 20);
    put16(out, bits);
    put16(out, 8);
    put16(out, kDosTime);
    put16(out, kDosDate);
    put32(out, crc);
    put32(out, static_cast<uint32_t>(body.size()));
    put32(out, static_cast<uint32_t>(e.data.size()));
    put16(out, static_cast<uint32_t>(e.name.size()));
    put16(out, 0);
    out += e.name;
    out += body;

    put32(directory, 0x02014B50u);
    put16(directory, 20);
    put16(directory, 20);
    put16(directory, bits);
    put16(directory, 8);
    put16(directory, kDosTime);
    put16(directory, kDosDate);
    put32(directory, crc);
    put32(directory, static_cast<uint32_t>(body.size()));
    put32(directory, static_cast<uint32_t>(e.data.size()));
    put16(directory, static_cast<uint32_t>(e.name.size()));
    put16(directory, 0);  // extra
    put16(directory, 0);  // comment
    put16(directory, 0);  // disk
    put16(directory, 0);  // internal attributes
    put32(directory, 0);  // external attributes
    put32(directory, offset);
    directory += e.name;
  }
  if (out.size() + directory.size() > 0xFFFFFFF0u || entries.size() > 0xFFFE) throw Error("The archive is too large to write.");
  const auto directoryOffset = static_cast<uint32_t>(out.size());
  out += directory;
  put32(out, 0x06054B50u);
  put16(out, 0);
  put16(out, 0);
  put16(out, static_cast<uint32_t>(entries.size()));
  put16(out, static_cast<uint32_t>(entries.size()));
  put32(out, static_cast<uint32_t>(directory.size()));
  put32(out, directoryOffset);
  put16(out, 0);
  return out;
}

}  // namespace

std::string writeStudioIo(std::string_view ldraw, size_t partCount) {
  std::string model = "\xEF\xBB\xBF";  // Studio writes model.ldr with a byte-order mark
  model.append(ldraw);
  const std::string info = "{\"version\":\"2.2.12_1\",\"total_parts\":" + std::to_string(partCount) + "}";
  return writeZip({{"model.ldr", std::move(model)}, {".info", info}, {"errorPartList.err", "[]"}}, true);
}

}  // namespace bm::io
