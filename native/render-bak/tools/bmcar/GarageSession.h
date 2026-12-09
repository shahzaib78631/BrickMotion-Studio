#pragma once
// Shared state for the bmcar interactive 3D vehicle builder & Metal showroom.
#include <algorithm>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <memory>
#include <optional>
#include <string>
#include <vector>
#include <nlohmann/json.hpp>
#include "bm/gen/car8/builder.h"
#include "bm/gen/car8/colour.h"
#include "bm/gen/car8/export.h"
#include "bm/gen/car8/gates.h"
#include "bm/gen/car8/keepout.h"
#include "bm/gen/car8/recipe.h"
#include "bm/gen/car8/spine.h"
#include "bm/io.h"
#include "bm/jobs.h"
#include "bm/ldraw/library.h"
#include "bm/ldraw/part_cache.h"
#include "bm/model.h"
#include "bmr/renderer.h"
#include "engine.h"

namespace bmcar {

struct GateLine {
  std::string name;
  bool hard = true;
  bool pass = true;
  size_t faults = 0;
  std::string summary;
};

struct NamedPalette {
  std::string id;
  std::string label;
  bm::gen::car8::Palette palette;
};

struct DnaSummary {
  std::string id;
  std::string label;
  int pieces = 0;
  double snotPct = 0.0;
  std::string genre;
};

struct DiscoveredRecipes {
  std::vector<std::string> extraFronts;
  std::vector<std::string> extraCabins;
  std::vector<std::string> extraRears;
  std::vector<std::string> extraHoodMods;
  std::vector<std::string> extraRoofMods;
};

/// Dynamically discovers any extra custom/AI-authored `.car8` modules and add-ons on disk.
inline DiscoveredRecipes discoverCustomRecipes(const std::filesystem::path& modulesDir) {
  DiscoveredRecipes out;
  std::error_code ec;
  auto isBuiltIn = [](const std::string& s) {
    static const std::vector<std::string> kKnown = {
        "supercar_front", "gt_front", "jdm_front", "rally_front", "hypercar_front", "muscle_front",
        "wedge_front", "wagon_front", "lemans_front", "cyber_front", "offroad_front", "cybertruck_front",
        "rig_front", "hover_front", "baja_front", "f1_front", "hotrod_front", "dragster_front", "wedge_a",
        "supercar_cabin", "gt_cabin", "jdm_cabin", "rally_cabin", "hypercar_cabin", "muscle_cabin",
        "wedge_cabin", "wagon_cabin", "lemans_cabin", "cyber_cabin", "offroad_cabin", "cybertruck_cabin",
        "rig_cabin", "hover_cabin", "baja_cabin", "f1_cabin", "hotrod_cabin", "dragster_cabin", "canopy_a",
        "supercar_rear", "gt_rear", "jdm_rear", "rally_rear", "hypercar_rear", "muscle_rear",
        "wedge_rear", "wagon_rear", "lemans_rear", "cyber_rear", "offroad_rear", "camper_rear",
        "cybertruck_rear", "truck6x6_rear", "rig_rear", "hover_rear", "baja_rear", "f1_rear",
        "hotrod_rear", "dragster_rear", "deck_a", "snowcat_rear",
        "icons_cossie_front", "icons_e30_front", "icons_muscle_front", "icons_porsche_front",
        "icons_cossie_cabin", "icons_sedan_cabin", "icons_fastback_cabin",
        "icons_cossie_rear", "icons_coupe_rear", "icons_wagon_rear", "icons_porsche_rear",
    };
    return std::find(kKnown.begin(), kKnown.end(), s) != kKnown.end();
  };
  if (std::filesystem::exists(modulesDir, ec)) {
    for (const auto& entry : std::filesystem::directory_iterator(modulesDir, ec)) {
      if (entry.path().extension() != ".car8") continue;
      const std::string stem = entry.path().stem().string();
      if (isBuiltIn(stem)) continue;
      if (stem.size() > 6 && stem.compare(stem.size() - 6, 6, "_front") == 0) out.extraFronts.push_back(stem);
      else if (stem.size() > 6 && stem.compare(stem.size() - 6, 6, "_cabin") == 0) out.extraCabins.push_back(stem);
      else if (stem.size() > 5 && stem.compare(stem.size() - 5, 5, "_rear") == 0) out.extraRears.push_back(stem);
    }
    std::sort(out.extraFronts.begin(), out.extraFronts.end());
    std::sort(out.extraCabins.begin(), out.extraCabins.end());
    std::sort(out.extraRears.begin(), out.extraRears.end());
  }
  const std::filesystem::path addonsDir = modulesDir.parent_path() / "addons";
  if (std::filesystem::exists(addonsDir, ec)) {
    static const std::vector<std::string> kKnownHood = {"blower", "scoops", "twin_turbo"};
    static const std::vector<std::string> kKnownRoof = {"police", "taxi", "rack", "scifi_array", "baja_lights"};
    for (const auto& entry : std::filesystem::directory_iterator(addonsDir, ec)) {
      if (entry.path().extension() != ".car8") continue;
      const std::string stem = entry.path().stem().string();
      if (stem.rfind("hood_", 0) == 0) {
        const std::string id = stem.substr(5);
        if (std::find(kKnownHood.begin(), kKnownHood.end(), id) == kKnownHood.end()) out.extraHoodMods.push_back(id);
      } else if (stem.rfind("roof_", 0) == 0) {
        const std::string id = stem.substr(5);
        if (std::find(kKnownRoof.begin(), kKnownRoof.end(), id) == kKnownRoof.end()) out.extraRoofMods.push_back(id);
      }
    }
    std::sort(out.extraHoodMods.begin(), out.extraHoodMods.end());
    std::sort(out.extraRoofMods.begin(), out.extraRoofMods.end());
  }
  return out;
}

struct BuildOutcome {
  bool ok = false;
  bool verified = false;
  std::string error;
  bm::gen::car8::CarSpec spec;
  std::unique_ptr<bm::Model> model;
  std::string mpd;
  std::string brickLinkXml;
  size_t pieces = 0;
  size_t uniqueLots = 0;
  size_t mates = 0;
  double buildMs = 0;
  std::vector<GateLine> gates;
};

struct Session {
  std::string ldraw;
  std::filesystem::path modulesDir;
  std::filesystem::path corpusPalettesPath;
  std::filesystem::path dnaIndexPath;
  std::unique_ptr<bm::gen::car8::Env> env;
  bm::gen::car8::Allow allow;
  bm::gen::car8::ColourTable colours;
  std::vector<NamedPalette> corpusPalettes;
  std::vector<DnaSummary> dnaVehicles;
  DiscoveredRecipes discovered;

  std::unique_ptr<bm::ldraw::PartCache> full, low;
  std::unique_ptr<bm::Model> model;         ///< authoritative rest-pose model
  std::unique_ptr<bm::Model> displayModel;  ///< live model rendered by Metal (supports 120 FPS exploded view)
  std::unique_ptr<bmr::Renderer> renderer;

  bm::gen::car8::CarSpec spec;
  std::string mpd;
  std::string brickLinkXml;
  bool verified = false;
  size_t uniqueLots = 0;
  size_t mates = 0;
  double buildMs = 0;
  double explodedFactor = 0.0;
  bool interiorCutaway = false;
  std::vector<GateLine> gates;

  std::optional<bmtools::Planned> planned;
  std::shared_ptr<bm::CancelToken> planCancel = std::make_shared<bm::CancelToken>();
  bool rtpt = false;
  bool raytracedGlass = false;
  bool turntable = false;
};

/// Returns clean human sub-assembly group name for a model piece (e.g. "front_assembly", "cabin_mid").
inline std::string pieceGroupName(const bm::Piece& p) {
  for (const std::string& seg : p.path) {
    std::string g = seg;
    if (g.size() > 4 && g.substr(g.size() - 4) == ".ldr") g.resize(g.size() - 4);
    if (g == "chassis" || g == "front_assembly" || g == "cabin_mid" || g == "rear_assembly" ||
        g == "addon_hood" || g == "addon_roof") {
      return g;
    }
  }
  return p.path.empty() ? "chassis" : p.path.back();
}

/// Computes an exploded and/or interior-cutaway display pose into `displayModel` from rest `baseModel`.
/// Returns piece indices whose transforms changed so `bmr::Renderer::modelChanged(m, &moved)` runs at 120 FPS.
inline std::vector<uint32_t> applyExplodedView(bm::Model& displayModel, const bm::Model& baseModel, double factor,
                                               bool interiorCutaway = false) {
  const double t = std::clamp(factor, 0.0, 1.0);
  const auto& src = baseModel.pieces();
  std::vector<uint32_t> moved;
  moved.reserve(src.size());
  auto isCanopy = [](const std::string& part) {
    return part == "65633.dat" || part == "65632.dat" || part == "3383.dat" || part == "92583.dat" || part == "62360.dat";
  };
  for (size_t i = 0; i < src.size(); i++) {
    const std::string g = pieceGroupName(src[i]);
    bm::Vec3 delta{0, 0, 0};
    if (g == "front_assembly") delta = {0, -14.0 * t, -105.0 * t};
    else if (g == "rear_assembly") delta = {0, -14.0 * t, 105.0 * t};
    else if (g == "cabin_mid") delta = {0, -76.0 * t, 0};
    else if (g == "addon_hood") delta = {0, -88.0 * t, -105.0 * t};
    else if (g == "addon_roof") delta = {0, -148.0 * t, 0};
    if (interiorCutaway) {
      const bool hideRoof = (g == "addon_roof") || isCanopy(src[i].part) ||
                            (g == "cabin_mid" && src[i].world.t.y <= -62.0);
      if (hideRoof) delta.y -= 2400.0;
    }
    bm::Xform xf = src[i].world;
    xf.t = xf.t + delta;
    displayModel.setPlacement(static_cast<uint32_t>(i), xf);
    moved.push_back(static_cast<uint32_t>(i));
  }
  return moved;
}

/// Loads all indexed vehicle DNA summaries from `native/data/car8/dna_index.json` (produced by `dna_extractor.py`).
inline std::vector<DnaSummary> loadDnaIndex(const std::filesystem::path& path) {
  std::vector<DnaSummary> out;
  std::error_code ec;
  if (!std::filesystem::exists(path, ec)) return out;
  try {
    std::ifstream in(path);
    const nlohmann::json j = nlohmann::json::parse(in);
    if (!j.contains("vehicles") || !j["vehicles"].is_array()) return out;
    for (const auto& item : j["vehicles"]) {
      if (!item.is_object()) continue;
      DnaSummary d;
      d.id = item.value("id", "");
      d.label = item.value("label", d.id);
      d.pieces = item.value("pieces", 0);
      if (item.contains("techniques") && item["techniques"].is_object()) {
        d.snotPct = item["techniques"].value("snot_pct", 0.0);
      }
      if (item.contains("genres") && item["genres"].is_array() && !item["genres"].empty() && item["genres"][0].is_string()) {
        d.genre = item["genres"][0].get<std::string>();
      }
      if (!d.id.empty()) out.push_back(std::move(d));
    }
  } catch (...) {
  }
  return out;
}

/// Loads real-world palettes mined from the user's `cars8` corpus by `corpus_miner.py`.
inline std::vector<NamedPalette> loadCorpusPalettes(const std::filesystem::path& path) {
  std::vector<NamedPalette> out;
  std::error_code ec;
  if (!std::filesystem::exists(path, ec)) return out;
  try {
    std::ifstream in(path);
    const nlohmann::json j = nlohmann::json::parse(in);
    if (!j.contains("palettes") || !j["palettes"].is_array()) return out;
    for (const auto& item : j["palettes"]) {
      if (!item.is_object()) continue;
      NamedPalette np;
      np.id = item.value("id", "");
      np.label = item.value("label", np.id);
      if (np.id.empty()) continue;
      np.palette.primary = item.value("primary", 4);
      np.palette.secondary = item.value("secondary", 0);
      np.palette.accent = item.value("accent", 14);
      np.palette.trim = item.value("trim", 0);
      np.palette.interior = item.value("interior", 19);
      np.palette.rim = item.value("rim", 71);
      np.palette.glass = item.value("glass", 40);
      out.push_back(std::move(np));
    }
  } catch (...) {
  }
  return out;
}

inline BuildOutcome buildAndVerify(const bm::gen::car8::CarSpec& spec, bm::gen::car8::Env& env,
                                   const std::filesystem::path& modulesDir, const bm::gen::car8::Allow& allow,
                                   const bm::gen::car8::ColourTable& colours, bm::ldraw::PartCache& fullCache) {
  BuildOutcome out;
  out.spec = spec;
  const auto t0 = std::chrono::steady_clock::now();

  bm::gen::car8::Builder b(env);
  if (!colours.empty()) b.setColourTable(&colours, spec.checkColours);
  bm::gen::car8::Spine spine;
  std::string err;
  if (!bm::gen::car8::buildCar(b, spec, modulesDir, spine, err)) {
    out.ok = false;
    out.error = err;
    return out;
  }

  out.mpd = b.mpd("car8_garage.mpd");
  out.brickLinkXml = bm::gen::car8::writeBrickLinkXml(b);
  out.pieces = b.pieces().size();
  out.uniqueLots = bm::gen::car8::billOfMaterials(b).size();
  out.mates = b.edges().size();

  const std::filesystem::path tmp = std::filesystem::temp_directory_path() / "bmcar_garage_live.mpd";
  {
    std::ofstream f(tmp);
    f << out.mpd;
  }
  out.model = std::make_unique<bm::Model>(bm::io::load(tmp, env.library, &fullCache));

  bm::gen::car8::CheckOptions opts;
  opts.certify = false;
  opts.keepOuts = bm::gen::car8::wheelKeepOuts(*out.model, env);
  const bm::gen::car8::Report rep = bm::gen::car8::check(*out.model, env, allow, opts);
  out.verified = rep.pass();
  for (const auto& g : rep.gates) {
    out.gates.push_back({g.gate, g.hard, g.pass, g.faults.size(), g.summary});
  }
  out.buildMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
  out.ok = true;
  return out;
}

}  // namespace bmcar
