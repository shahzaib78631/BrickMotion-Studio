#include "bm/gen/car8/export.h"

#include <algorithm>
#include <cstdio>
#include <fstream>
#include <map>
#include <sstream>
#include "bm/io.h"

namespace bm::gen::car8 {

int ldrawToBrickLinkColour(int c) {
  static const std::map<int, int> kMap = {
      {0, 11},    // Black
      {1, 7},     // Blue
      {2, 6},     // Green
      {3, 39},    // Dark Turquoise
      {4, 5},     // Red
      {5, 47},    // Dark Pink
      {6, 8},     // Brown
      {7, 9},     // Light Gray
      {8, 10},    // Dark Gray
      {9, 42},    // Light Blue
      {10, 36},   // Bright Green
      {14, 3},    // Yellow
      {15, 1},    // White
      {19, 2},    // Tan
      {22, 24},   // Purple
      {25, 4},    // Orange
      {26, 71},   // Magenta
      {27, 34},   // Lime
      {28, 69},   // Dark Tan
      {33, 14},   // Trans-Dark Blue
      {34, 20},   // Trans-Green
      {36, 17},   // Trans-Red
      {40, 13},   // Trans-Black (Trans-Brown)
      {41, 15},   // Trans-Light Blue
      {42, 16},   // Trans-Neon Green
      {46, 19},   // Trans-Yellow
      {47, 12},   // Trans-Clear
      {57, 98},   // Trans-Orange
      {70, 88},   // Reddish Brown
      {71, 86},   // Light Bluish Gray
      {72, 85},   // Dark Bluish Gray
      {179, 95},  // Flat Silver
      {191, 110}, // Bright Light Orange
      {212, 105}, // Bright Light Blue
      {272, 63},  // Dark Blue
      {288, 80},  // Dark Green
      {297, 115}, // Pearl Gold
      {308, 120}, // Dark Brown
      {320, 59},  // Dark Red
      {321, 153}, // Dark Azure
      {322, 156}, // Medium Azure
      {323, 152}, // Light Aqua
      {326, 158}, // Yellowish Green
      {330, 155}, // Olive Green
      {334, 21},  // Chrome Gold
      {378, 48},  // Sand Green
      {379, 55},  // Sand Blue
      {484, 68},  // Dark Orange
  };
  const auto it = kMap.find(c);
  return it != kMap.end() ? it->second : 0;
}

std::string ldrawToBrickLinkPart(std::string_view ldrawPart) {
  std::string s(ldrawPart);
  if (s.size() > 4 && s.compare(s.size() - 4, 4, ".dat") == 0) s.resize(s.size() - 4);
  // Common LDraw -> BrickLink ID mappings where LDraw uses sub-mold letters.
  static const std::map<std::string, std::string> kPartMap = {
      {"18978a", "18978"},
      {"3829c01", "3829c01"},
      {"4592c01", "4592c02"},
      {"66727", "66727c01"},
      {"3070b", "3070"},
      {"3069b", "3069"},
      {"3068b", "3068"},
      {"2412b", "2412b"},
      {"3040b", "3040"},
      {"3747b", "3747b"},
      {"60470b", "60470b"},
      {"4865b", "4865b"},
      {"4215b", "4215b"},
      {"3794b", "15573"},
      {"2436b", "2436b"},
      {"3062b", "3062"},
      {"4081b", "4081b"},
      {"3839b", "3839b"},
      {"4265c", "4265c"},
  };
  const auto it = kPartMap.find(s);
  return it != kPartMap.end() ? it->second : s;
}

std::vector<BomEntry> billOfMaterials(const Builder& b) {
  std::map<std::pair<std::string, int>, size_t> counts;
  for (const Placed& p : b.pieces()) {
    counts[{ldrawToBrickLinkPart(p.part), p.colour}]++;
  }
  std::vector<BomEntry> out;
  out.reserve(counts.size());
  for (const auto& [key, n] : counts) {
    out.push_back({key.first, key.second, ldrawToBrickLinkColour(key.second), n});
  }
  std::sort(out.begin(), out.end(), [](const BomEntry& a, const BomEntry& c) {
    if (a.count != c.count) return a.count > c.count;
    if (a.part != c.part) return a.part < c.part;
    return a.ldrawColour < c.ldrawColour;
  });
  return out;
}

std::string writeBrickLinkXml(const Builder& b) {
  const auto bom = billOfMaterials(b);
  std::ostringstream out;
  out << "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<INVENTORY>\n";
  for (const BomEntry& e : bom) {
    out << "  <ITEM>\n"
        << "    <ITEMTYPE>P</ITEMTYPE>\n"
        << "    <ITEMID>" << e.part << "</ITEMID>\n"
        << "    <COLOR>" << e.brickLinkColour << "</COLOR>\n"
        << "    <MINQTY>" << e.count << "</MINQTY>\n"
        << "  </ITEM>\n";
  }
  out << "</INVENTORY>\n";
  return out.str();
}

VisualMetrics measureVisuals(const Builder& b, Env& env) {
  VisualMetrics vm;
  vm.pieces = b.pieces().size();
  vm.uniqueLots = billOfMaterials(b).size();
  const auto tmp = std::filesystem::temp_directory_path() / "car8_metrics.ldr";
  {
    std::ofstream f(tmp);
    f << b.ldr();
  }
  const Model m = io::load(tmp, env.library, &env.cache);
  const Box box = m.bounds(env.cache);
  vm.widthLdu = box.max.x - box.min.x;
  vm.heightLdu = box.max.y - box.min.y;
  vm.lengthLdu = box.max.z - box.min.z;

  // Count upward free studs not covered by any piece strictly above them.
  for (const Builder::FreePort& f : b.freePorts()) {
    if (!f.male || f.axis.y > -0.9 || f.length > 8.5) continue;
    bool covered = false;
    for (uint32_t q = 0; q < m.pieces().size() && !covered; q++) {
      if (q == f.piece) continue;
      const Box qbox = m.mesh(m.pieces()[q].part, env.cache)->bounds.transformed(m.pieces()[q].world);
      covered = f.start.x > qbox.min.x + 0.5 && f.start.x < qbox.max.x - 0.5 &&
                f.start.z > qbox.min.z + 0.5 && f.start.z < qbox.max.z - 0.5 &&
                qbox.min.y < f.start.y - 1.0;
    }
    if (!covered) vm.exposedTopStuds++;
  }
  return vm;
}

}  // namespace bm::gen::car8
