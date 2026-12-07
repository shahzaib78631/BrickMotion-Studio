#include <catch2/catch_test_macros.hpp>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <memory>
#include <sstream>
#include <string>
#include <vector>
#include "bm/gen/car8/colour.h"
#include "bm/gen/car8/export.h"
#include "bm/gen/car8/keepout.h"
#include "bm/gen/car8/recipe.h"
#include "bm/io.h"

using namespace bm;
using namespace bm::gen::car8;
namespace fs = std::filesystem;

namespace {
Env& sharedEnv() {
  static std::unique_ptr<Env> e;
  if (!e) e = std::make_unique<Env>(fs::path(std::getenv("BM_LDRAW_DIR")));
  return *e;
}
fs::path dataDir() { return sharedEnv().repo / "native" / "data" / "car8"; }
const Allow& sharedAllow() {
  static Allow a = loadAllowFile(dataDir() / "allow.json");
  return a;
}
const ColourTable& sharedColours() {
  static ColourTable c = ColourTable::loadFile(dataDir() / "colours.json");
  return c;
}
const Catalog& sharedCatalog() {
  static Catalog cat = [] {
    std::ifstream in(dataDir() / "catalog.json");
    std::stringstream ss;
    ss << in.rdbuf();
    return Catalog::load(ss.str());
  }();
  return cat;
}

#define NEED_LDRAW \
  if (!std::getenv("BM_LDRAW_DIR")) SKIP("BM_LDRAW_DIR is not set")

struct BuiltCheck {
  bool built = false;
  std::string error;
  Report report;
  size_t pieces = 0;
  size_t uniqueLots = 0;
  int steeringWheels = 0;
  int steeringWheelsFacingDriver = 0;
  int bucketSeats = 0;
  std::string mpd;
  std::string xml;
};

BuiltCheck buildAndCheck(const CarSpec& spec, const std::string& tag, bool verifySymmetry = false) {
  BuiltCheck out;
  Env& e = sharedEnv();
  Builder b(e, sharedCatalog());
  if (spec.checkColours && !sharedColours().empty()) b.setColourTable(&sharedColours(), true);
  Spine spine;
  out.built = buildCar(b, spec, dataDir() / "modules", spine, out.error);
  if (!out.built) return out;

  out.pieces = b.pieces().size();
  out.uniqueLots = billOfMaterials(b).size();
  out.mpd = b.mpd(tag + ".mpd");
  out.xml = writeBrickLinkXml(b);

  for (const Placed& p : b.pieces()) {
    if (p.part == "3829c01.dat") {
      out.steeringWheels++;
      // Under r0 (Deg0), local +Z points backward toward the driver (+Z in car space); row 2 col 2 is r.m[8].
      if (p.world.r.m[8] > 0.5) out.steeringWheelsFacingDriver++;
    }
    if (p.part == "4079.dat") out.bucketSeats++;
  }

  if (verifySymmetry) {
    const Catalog& cat = sharedCatalog();
    for (const Placed& p : b.pieces()) {
      if (p.asymmetric) continue;
      const auto twin = cat.mirror.find(p.part);
      const std::string want = twin == cat.mirror.end() ? p.part : twin->second;
      bool found = false;
      for (const Placed& q : b.pieces()) {
        if (q.asymmetric) continue;
        if (q.part == want && q.colour == p.colour && std::abs(q.world.t.x + p.world.t.x) < 0.01 &&
            std::abs(q.world.t.y - p.world.t.y) < 0.01 && std::abs(q.world.t.z - p.world.t.z) < 0.01) {
          found = true;
          break;
        }
      }
      INFO(tag << ": asymmetric piece " << p.part << " colour=" << p.colour << " at (" << p.world.t.x << "," << p.world.t.y << ","
               << p.world.t.z << ") [" << p.label << "]");
      CHECK(found);
    }
  }

  const fs::path tmp = fs::temp_directory_path() / ("car8_fleet_" + tag + ".mpd");
  {
    std::ofstream f(tmp);
    f << out.mpd;
  }
  const Model m = io::load(tmp, e.library, &e.cache);
  CHECK(m.pieces().size() == b.pieces().size());
  CheckOptions opts;
  opts.certify = false;
  opts.keepOuts = wheelKeepOuts(m, e);
  out.report = check(m, e, sharedAllow(), opts);
  if (!out.report.pass()) out.error = format(out.report, m, 8);
  return out;
}
}  // namespace

TEST_CASE("all 21 flagship vehicles across 7 chassis pass gates, legal colours, mirror symmetry & interior geometry",
          "[car8][fleet]") {
  NEED_LDRAW;
  const std::vector<std::string> presets = {
      "supercar",      "gt_coupe",   "jdm",        "rally",      "hypercar",          "classic_muscle",
      "wedge_gt",      "wagon",      "police",     "lmp_lemans", "cyber_interceptor", "formula_f1",
      "hotrod",        "top_fuel",   "offroad",    "camper_4x4", "truck_6x6",         "cyber_truck",
      "hover_spinner", "baja_buggy", "semi_rig",
  };
  for (const std::string& name : presets) {
    auto spec = CarSpec::presetByName(name);
    REQUIRE(spec.has_value());
    spec->checkOverlaps = true;
    spec->checkColours = true;

    const BuiltCheck res = buildAndCheck(*spec, name, true);
    INFO(name << ": " << res.error);
    REQUIRE(res.built);
    CHECK(res.report.pass());
    CHECK(res.pieces >= 80);
    CHECK(res.uniqueLots >= 38);

    // Automated interior craftsmanship regression checks:
    // 1. Every flagship MUST have a driver-facing steering wheel (NEVER backwards toward the windscreen!).
    // 2. Every flagship MUST have real bucket seat(s) (`4079.dat`) in a visible non-black interior colour.
    CHECK(res.steeringWheels >= 1);
    CHECK(res.steeringWheelsFacingDriver == res.steeringWheels);
    CHECK(res.bucketSeats >= 1);
    CHECK(spec->palette.interior != 0);

    const GateResult* conn = res.report.find("connected");
    const GateResult* ovl = res.report.find("overlaps");
    const GateResult* piv = res.report.find("pivots");
    const GateResult* ko = res.report.find("keepout");
    const GateResult* craft = res.report.find("craft");
    const GateResult* stab = res.report.find("stability");
    REQUIRE(conn != nullptr);
    REQUIRE(ovl != nullptr);
    REQUIRE(piv != nullptr);
    REQUIRE(ko != nullptr);
    REQUIRE(craft != nullptr);
    REQUIRE(stab != nullptr);
    CHECK(conn->pass);
    CHECK(ovl->pass);
    CHECK(piv->pass);
    CHECK(ko->pass);
    CHECK(craft->pass);
    CHECK(stab->pass);

    CHECK(res.mpd.find("0 FILE chassis.ldr") != std::string::npos);
    CHECK(res.mpd.find("0 FILE front_assembly.ldr") != std::string::npos);
    CHECK(res.mpd.find("0 FILE cabin_mid.ldr") != std::string::npos);
    CHECK(res.mpd.find("0 FILE rear_assembly.ldr") != std::string::npos);
    CHECK(res.xml.find("<INVENTORY>") != std::string::npos);
    CHECK(res.xml.find("<ITEM>") != std::string::npos);
    CHECK(res.xml.find("</INVENTORY>") != std::string::npos);
  }
}

TEST_CASE("non-rigid parametric chassis (hover, staggered, 6x6, 8x8, wb 8..16), cross-mixes, and freeform inlineRecipe pass",
          "[car8][fleet]") {
  NEED_LDRAW;
  // 1. Parametric bare chassis sweep across wheelbases, lifts, axle counts, and propulsion modes.
  struct ParamCase {
    std::string tag, style;
    int wb, lift, axles;
  };
  const std::vector<ParamCase> paramCases = {
      {"hover10", "hover", 10, 0, 2},
      {"street8", "street", 8, 0, 2},
      {"stag12", "staggered", 12, 0, 2},
      {"slick6x6", "slick", 10, 0, 3},
      {"monster8x8", "offroad", 10, 3, 4},
      {"limo16", "street", 16, 0, 2},
  };
  for (const auto& pc : paramCases) {
    CarSpec s;
    s.chassis = "parametric";
    s.chassisParams.wheelbaseStuds = pc.wb;
    s.chassisParams.rideHeightPlates = pc.lift;
    s.chassisParams.axles = pc.axles;
    s.chassisParams.wheelStyle = pc.style;
    s.front = "none";
    s.cabin = "none";
    s.rear = "none";
    s.checkOverlaps = true;
    s.checkColours = true;
    const CarSpec rt = CarSpec::fromJson(s.toJson());
    CHECK(rt.chassisParams.wheelbaseStuds == pc.wb);
    CHECK(rt.chassisParams.rideHeightPlates == pc.lift);
    CHECK(rt.chassisParams.axles == pc.axles);
    CHECK(rt.chassisParams.wheelStyle == pc.style);
    const BuiltCheck res = buildAndCheck(rt, "param_" + pc.tag, false);
    INFO(pc.tag << ": " << res.error);
    REQUIRE(res.built);
    CHECK(res.report.pass());
  }

  // 2. Wild non-rigid cross-chassis body mixes (Flying Hover Cybertruck, 6x6 Cybertruck, Semi-Rig Camper!).
  {
    CarSpec s = *CarSpec::presetByName("hover_spinner");
    s.front = "cybertruck_front";
    s.cabin = "cybertruck_cabin";
    s.rear = "cybertruck_rear";
    s.roofMod = "scifi_array";
    s.checkColours = true;
    const BuiltCheck res = buildAndCheck(s, "hover_cybertruck", false);
    INFO("hover_cybertruck: " << res.error);
    REQUIRE(res.built);
    CHECK(res.report.pass());
  }
  {
    CarSpec s = *CarSpec::presetByName("truck_6x6");
    s.front = "cybertruck_front";
    s.cabin = "cybertruck_cabin";
    s.hoodMod = "twin_turbo";
    s.roofMod = "baja_lights";
    s.checkColours = true;
    const BuiltCheck res = buildAndCheck(s, "cyber_6x6_baja", false);
    INFO("cyber_6x6_baja: " << res.error);
    REQUIRE(res.built);
    CHECK(res.report.pass());
  }
  {
    CarSpec s = *CarSpec::presetByName("camper_4x4");
    s.front = "rig_front";
    s.cabin = "rig_cabin";
    s.checkColours = true;
    const BuiltCheck res = buildAndCheck(s, "rig_camper", false);
    INFO("rig_camper: " << res.error);
    REQUIRE(res.built);
    CHECK(res.report.pass());
  }

  // 3. Unconstrained `freeform` chassis + `root` verb inside `inlineRecipe` JSON blueprint!
  {
    CarSpec s;
    s.chassis = "freeform";
    s.front = "none";
    s.cabin = "none";
    s.rear = "none";
    s.inlineRecipe =
        "group freeform_pod\n"
        "hull = root 3032 0 0 0 r0 primary\n"
        "bridge = mate hull @-10 0 10 3003 -10 24 -10 r0 secondary\n"
        "nose = mate hull @-10 0 -30 15068 -10 0 -10 r0 primary\n";
    s.checkOverlaps = true;
    s.checkColours = true;
    const CarSpec rt = CarSpec::fromJson(s.toJson());
    CHECK(rt.inlineRecipe == s.inlineRecipe);
    const BuiltCheck res = buildAndCheck(rt, "freeform_inline", false);
    INFO("freeform_inline: " << res.error);
    REQUIRE(res.built);
    CHECK(res.pieces == 3);
    CHECK(res.report.pass());
  }
}

TEST_CASE("universal hood/roof add-ons, glow lighting, glass tints, wing/livery/LHD-RHD variants pass", "[car8][fleet]") {
  NEED_LDRAW;
  struct Variant {
    std::string preset, hood, roof, glass, wing, livery, drive, head, tail;
  };
  const std::vector<Variant> cases = {
      {"supercar", "twin_turbo", "scifi_array", "clear", "ducktail", "stripe", "rhd", "blue", "afterburner"},
      {"gt_coupe", "scoops", "taxi", "blue", "gt", "solid", "rhd", "yellow", "red"},
      {"jdm", "blower", "rack", "smoke", "rally", "two_tone", "lhd", "clear", "blue"},
      {"rally", "scoops", "baja_lights", "clear", "none", "stripe", "rhd", "yellow", "red"},
      {"hypercar", "twin_turbo", "none", "smoke", "ducktail", "solid", "rhd", "blue", "afterburner"},
      {"classic_muscle", "scoops", "taxi", "blue", "gt", "stripe", "rhd", "clear", "red"},
      {"wedge_gt", "blower", "police", "clear", "none", "two_tone", "lhd", "blue", "red"},
      {"wagon", "scoops", "rack", "blue", "none", "two_tone", "rhd", "clear", "red"},
      {"lmp_lemans", "scoops", "police", "clear", "rally", "solid", "rhd", "yellow", "afterburner"},
      {"cyber_interceptor", "twin_turbo", "scifi_array", "blue", "gt", "solid", "rhd", "blue", "afterburner"},
      {"offroad", "blower", "baja_lights", "clear", "none", "solid", "rhd", "clear", "red"},
      {"camper_4x4", "scoops", "taxi", "blue", "none", "two_tone", "lhd", "yellow", "red"},
      {"truck_6x6", "blower", "scifi_array", "clear", "none", "two_tone", "rhd", "blue", "afterburner"},
      {"cyber_truck", "twin_turbo", "scifi_array", "blue", "none", "two_tone", "rhd", "blue", "red"},
      {"hover_spinner", "twin_turbo", "scifi_array", "blue", "none", "two_tone", "rhd", "blue", "afterburner"},
      {"baja_buggy", "blower", "baja_lights", "smoke", "none", "two_tone", "rhd", "yellow", "red"},
      {"hotrod", "stock", "taxi", "blue", "none", "solid", "rhd", "clear", "red"},
  };

  for (size_t i = 0; i < cases.size(); i++) {
    const auto& c = cases[i];
    CarSpec s = *CarSpec::presetByName(c.preset);
    s.hoodMod = c.hood;
    s.roofMod = c.roof;
    s.glassTint = c.glass;
    s.palette.glass = glassColourForTint(c.glass);
    s.palette.headLens = headLensColourByName(c.head);
    s.palette.tailLens = tailLensColourByName(c.tail);
    s.wing = c.wing;
    s.livery = c.livery;
    s.drive = c.drive;
    s.checkOverlaps = true;
    s.checkColours = true;

    const CarSpec roundTripped = CarSpec::fromJson(s.toJson());
    CHECK(roundTripped.chassis == s.chassis);
    CHECK(roundTripped.hoodMod == s.hoodMod);
    CHECK(roundTripped.roofMod == s.roofMod);
    CHECK(roundTripped.glassTint == s.glassTint);
    CHECK(roundTripped.palette.glass == s.palette.glass);
    CHECK(roundTripped.palette.headLens == s.palette.headLens);
    CHECK(roundTripped.palette.tailLens == s.palette.tailLens);

    const BuiltCheck res = buildAndCheck(roundTripped, "var_" + std::to_string(i), false);
    INFO(c.preset << " hood=" << c.hood << " roof=" << c.roof << " glass=" << c.glass << ": " << res.error);
    REQUIRE(res.built);
    CHECK(res.report.pass());
  }
}

TEST_CASE("themed procedural synthesizer produces valid buildable cars across all 9 themes", "[car8][fleet]") {
  NEED_LDRAW;
  const std::vector<std::string> themes = {
      "any", "concept", "street", "race", "rally", "classic", "pursuit", "utility", "formula",
  };
  for (size_t t = 0; t < themes.size(); t++) {
    for (uint32_t k = 0; k < 2; k++) {
      CarSpec s = CarSpec::synthesize(1000u + static_cast<uint32_t>(t * 17 + k * 7), themes[t]);
      s.checkOverlaps = true;
      s.checkColours = true;
      const BuiltCheck res = buildAndCheck(s, "synth_" + themes[t] + "_" + std::to_string(k), false);
      INFO("theme=" << themes[t] << " " << s.chassis << "/" << s.front << "/" << s.cabin << "/" << s.rear << ": " << res.error);
      REQUIRE(res.built);
      CHECK(res.report.pass());
    }
  }
}

TEST_CASE("orthogonal 100-combo Speed Champions 10x10 matrix covers every front/cabin/rear pair", "[car8][fleet]") {
  NEED_LDRAW;
  const std::vector<std::string> fronts = {
      "supercar_front", "gt_front", "jdm_front", "rally_front", "hypercar_front",
      "muscle_front", "wedge_front", "wagon_front", "lemans_front", "cyber_front",
  };
  const std::vector<std::string> cabins = {
      "supercar_cabin", "gt_cabin", "jdm_cabin", "rally_cabin", "hypercar_cabin",
      "muscle_cabin", "wedge_cabin", "wagon_cabin", "lemans_cabin", "cyber_cabin",
  };
  const std::vector<std::string> rears = {
      "supercar_rear", "gt_rear", "jdm_rear", "rally_rear", "hypercar_rear",
      "muscle_rear", "wedge_rear", "wagon_rear", "lemans_rear", "cyber_rear",
  };

  int passed = 0;
  for (size_t i = 0; i < 10; i++) {
    for (size_t j = 0; j < 10; j++) {
      const size_t k = (i + j) % 10;
      CarSpec s;
      s.chassis = "speed_champ";
      s.mudguard = "18974";
      s.wheelFace = "18978a";
      s.front = fronts[i];
      s.cabin = cabins[j];
      s.rear = rears[k];
      s.wing = "gt";
      s.livery = "solid";
      s.drive = "lhd";
      s.checkOverlaps = true;
      const BuiltCheck res = buildAndCheck(s, "orth10_" + std::to_string(i * 10 + j), false);
      INFO("combo " << s.front << " + " << s.cabin << " + " << s.rear << ": " << res.error);
      CHECK(res.built);
      CHECK(res.report.pass());
      if (res.built && res.report.pass()) passed++;
    }
  }
  CHECK(passed == 100);
}

TEST_CASE("exhaustive 10x10x10 Speed Champions cross-module matrix passes every hard gate (1000/1000)", "[.][car8_matrix]") {
  NEED_LDRAW;
  const std::vector<std::string> fronts = {
      "supercar_front", "gt_front", "jdm_front", "rally_front", "hypercar_front",
      "muscle_front", "wedge_front", "wagon_front", "lemans_front", "cyber_front",
  };
  const std::vector<std::string> cabins = {
      "supercar_cabin", "gt_cabin", "jdm_cabin", "rally_cabin", "hypercar_cabin",
      "muscle_cabin", "wedge_cabin", "wagon_cabin", "lemans_cabin", "cyber_cabin",
  };
  const std::vector<std::string> rears = {
      "supercar_rear", "gt_rear", "jdm_rear", "rally_rear", "hypercar_rear",
      "muscle_rear", "wedge_rear", "wagon_rear", "lemans_rear", "cyber_rear",
  };

  int passed = 0;
  int total = 0;
  for (const auto& f : fronts) {
    for (const auto& c : cabins) {
      for (const auto& r : rears) {
        total++;
        CarSpec s;
        s.chassis = "speed_champ";
        s.mudguard = "18974";
        s.wheelFace = "18978a";
        s.front = f;
        s.cabin = c;
        s.rear = r;
        s.wing = "gt";
        s.livery = "solid";
        s.drive = "lhd";
        s.checkOverlaps = true;
        const BuiltCheck res = buildAndCheck(s, "mat10_" + std::to_string(total), false);
        INFO("combo " << f << " + " << c << " + " << r << ": " << res.error);
        CHECK(res.built);
        CHECK(res.report.pass());
        if (res.built && res.report.pass()) passed++;
      }
    }
  }
  CHECK(passed == 1000);
}
