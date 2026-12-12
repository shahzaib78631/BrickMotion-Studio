#include "bm/gen/car8/spine.h"

#include <nlohmann/json.hpp>
#include <random>

namespace bm::gen::car8 {

namespace {
Xform at(Vec3 t, std::initializer_list<double> r = {1, 0, 0, 0, 1, 0, 0, 0, 1}) {
  Xform x;
  int i = 0;
  for (double v : r) x.r.m[i++] = v;
  x.t = t;
  return x;
}
Xform at(Vec3 t, const Mat3& r) {
  Xform x;
  x.r = r;
  x.t = t;
  return x;
}
const std::initializer_list<double> kOutRight = {0, 0, -1, 0, 1, 0, 1, 0, 0};

bool buildSpeedChampSpine(Builder& b, const CarSpec& spec, Spine& out) {
  const Palette& c = spec.palette;
  b.group("chassis");
  out.base = b.root("65634", c.structure, at({0, 0, 0}), "chassis", "car base");
  auto need = [&](std::optional<uint32_t> p, uint32_t& into) {
    if (p) into = *p;
    return p.has_value();
  };
  if (!need(b.mate({out.base, {-30, 16, -110}}, "65635", {-30, 24, -10}, Rot::Deg0, c.structure, "front axle plate", true), out.axleFront)) return false;
  if (!need(b.mate({out.base, {-30, 16, 90}}, "65635", {-30, 24, -10}, Rot::Deg0, c.structure, "rear axle plate", true), out.axleRear)) return false;
  const double wheelY = b.pieces()[out.axleFront].world.t.y + 10;

  const std::string guardPart = spec.mudguard.empty() ? "18974" : spec.mudguard;
  const std::string facePart = spec.wheelFace.empty() ? "18978a" : spec.wheelFace;
  const Vec3 guardMine{-10, 32, 10};

  const bool prevOverlap = b.checkOverlaps();
  const size_t before = b.pieces().size();
  const bool ok = b.mirrorX([&](Builder& in) {
    for (double z : {out.frontAxleZ, out.rearAxleZ}) {
      const char* where = z < 0 ? "front" : "rear";
      const uint32_t plate = z < 0 ? out.axleFront : out.axleRear;
      const auto pin = in.place("3749", 72, at({60, wheelY, z}, {-1, 0, 0, 0, 1, 0, 0, 0, -1}), std::string(where) + " axle pin", true);
      if (!pin) return false;
      const auto rim = in.place("66727", c.rim, at({70, wheelY, z}, kOutRight), std::string(where) + " rim");
      if (!rim) return false;
      if (!in.place("18977", 0, at({76, wheelY, z}, kOutRight), std::string(where) + " tyre")) return false;
      if (!in.place(facePart, c.rim, at({86, wheelY, z}, kOutRight), std::string(where) + " wheel face")) return false;
      if (!in.mate({plate, {50, 0, -10}}, guardPart, guardMine, rows(kOutRight), c.primary, std::string(where) + " mudguard")) return false;
    }
    return true;
  });
  b.setCheckOverlaps(prevOverlap);
  if (!ok) return false;

  const std::string guardDat = guardPart + ".dat";
  for (size_t i = before; i < b.pieces().size(); i++) {
    const Placed& p = b.pieces()[i];
    if (p.part == guardDat) {
      const bool front = p.world.t.z < 0, right = p.world.t.x > 0;
      (front ? (right ? out.guardFR : out.guardFL) : (right ? out.guardRR : out.guardRL)) = static_cast<uint32_t>(i);
    } else {
      out.wheels.push_back(static_cast<uint32_t>(i));
    }
  }
  out.wheelbase = out.rearAxleZ - out.frontAxleZ;
  return true;
}

/// Lifted brick-built 8-wide 4x4 ladder chassis with chunky off-road wheels (55982 rim + 58090 tyre).
bool buildOffroad4x4Spine(Builder& b, const CarSpec& spec, Spine& out) {
  const Palette& c = spec.palette;
  b.group("chassis");
  out.frontAxleZ = -100;
  out.rearAxleZ = 100;
  out.wheelbase = 200;

  out.base = b.root("3033", c.trim, at({0, 0, 0}, turnY(1)), "chassis", "chassis deck");
  auto need = [&](std::optional<uint32_t> p, uint32_t& into) {
    if (p) into = *p;
    return p.has_value();
  };

  uint32_t railR = 0, railL = 0;
  std::map<uint32_t, uint32_t> copies;
  const bool railsOk = b.mirrorX(
      [&](Builder& in) {
        auto r = in.mate({out.base, {90, 8, 50}}, "2445", {90, 0, 10}, Rot::Deg90, c.structure, "ladder rail", true);
        if (!r) return false;
        railR = *r;
        return true;
      },
      &copies);
  if (!railsOk) return false;
  railL = copies[railR];
  out.extraNames["railR"] = railR;
  out.extraNames["railL"] = railL;

  uint32_t deckF = 0, deckR = 0;
  if (!need(b.mate({railR, {110, 0, 10}}, "3032", {50, 8, 30}, Rot::Deg0, c.trim, "front deck"), deckF)) return false;
  if (!need(b.mate({railR, {-110, 0, 10}}, "3032", {50, 8, -30}, Rot::Deg0, c.trim, "rear deck"), deckR)) return false;
  out.extraNames["deckF"] = deckF;
  out.extraNames["deckR"] = deckR;

  uint32_t axleBeamF = 0, axleBeamR = 0;
  if (!need(b.mate({railR, {90, 8, 10}}, "3795", {50, 0, 10}, Rot::Deg0, c.structure, "front axle crossmember", true), axleBeamF)) return false;
  if (!need(b.mate({railR, {-90, 8, 10}}, "3795", {50, 0, -10}, Rot::Deg0, c.structure, "rear axle crossmember", true), axleBeamR)) return false;
  out.axleFront = axleBeamF;
  out.axleRear = axleBeamR;

  const size_t before = b.pieces().size();
  const bool wheelsOk = b.mirrorX([&](Builder& in) {
    for (double z : {out.frontAxleZ, out.rearAxleZ}) {
      const char* where = z < 0 ? "front" : "rear";
      const uint32_t crossm = z < 0 ? out.axleFront : out.axleRear;
      if (!in.mate({crossm, {50, 8, -10}}, "3700", {10, 0, 0}, Rot::Deg90, c.structure, std::string(where) + " hub", true)) return false;
      if (!in.mate({crossm, {30, 8, -10}}, "3700", {10, 0, 0}, Rot::Deg90, c.structure, std::string(where) + " inner hub", true)) return false;
      if (!in.place("4519", 0, at({60, 34, z}), std::string(where) + " axle", true)) return false;
      if (!in.place("55982", c.rim, at({80, 34, z}, kOutRight), std::string(where) + " offroad rim")) return false;
      if (!in.place("92402", 0, at({79, 34, z}, kOutRight), std::string(where) + " offroad tyre")) return false;
    }
    return true;
  });
  if (!wheelsOk) return false;

  if (!b.mate({out.axleFront, {-10, 8, -10}}, "3003", {-10, 0, -10}, Rot::Deg0, c.structure, "front diff", true)) return false;
  if (!b.mate({out.axleRear, {-10, 8, -10}}, "3003", {-10, 0, -10}, Rot::Deg0, c.structure, "rear diff", true)) return false;
  if (!b.mate({railR, {-10, 8, -10}}, "3032", {30, 0, 10}, Rot::Deg0, c.structure, "belly skid", true)) return false;

  for (size_t i = before; i < b.pieces().size(); i++) {
    const Placed& p = b.pieces()[i];
    if (p.part == "4519.dat" || p.part == "55982.dat" || p.part == "92402.dat") out.wheels.push_back(static_cast<uint32_t>(i));
  }
  return true;
}

/// Heavy-duty 6x6 3-Axle Tactical Expedition Ladder Chassis (6 chunky 92402 mud-terrain wheels!).
/// Shares front & cab anchors 100% identically with `offroad_4x4` (`base`, `deckF`, `railR/L`),
/// adding an extended rear ladder frame (`railExtR/L`, `deckR2`) and a third live tandem axle at z = +180!
bool buildOffroad6x6Spine(Builder& b, const CarSpec& spec, Spine& out) {
  const Palette& c = spec.palette;
  b.group("chassis");
  out.frontAxleZ = -100;
  out.rearAxleZ = 180;
  out.wheelbase = 280;

  out.base = b.root("3033", c.trim, at({0, 0, 0}, turnY(1)), "chassis", "6x6 chassis deck");
  auto need = [&](std::optional<uint32_t> p, uint32_t& into) {
    if (p) into = *p;
    return p.has_value();
  };

  uint32_t railR = 0, railL = 0;
  std::map<uint32_t, uint32_t> copies;
  const bool railsOk = b.mirrorX(
      [&](Builder& in) {
        auto r = in.mate({out.base, {90, 8, 50}}, "2445", {90, 0, 10}, Rot::Deg90, c.structure, "6x6 ladder rail", true);
        if (!r) return false;
        railR = *r;
        return true;
      },
      &copies);
  if (!railsOk) return false;
  railL = copies[railR];
  out.extraNames["railR"] = railR;
  out.extraNames["railL"] = railL;

  uint32_t deckF = 0, deckR = 0;
  if (!need(b.mate({railR, {110, 0, 10}}, "3032", {50, 8, 30}, Rot::Deg0, c.trim, "6x6 front deck"), deckF)) return false;
  if (!need(b.mate({railR, {-110, 0, 10}}, "3032", {50, 8, -30}, Rot::Deg0, c.trim, "6x6 mid rear deck"), deckR)) return false;
  out.extraNames["deckF"] = deckF;
  out.extraNames["deckR"] = deckR;

  // Extended rear ladder frame rails (3020 2x4 r1 at Z[+120..+200], X[+-20..+-60], Y[8..16]) carrying the 3rd axle!
  uint32_t railExtR = 0, railExtL = 0;
  std::map<uint32_t, uint32_t> extCopies;
  const bool extOk = b.mirrorX(
      [&](Builder& in) {
        auto r = in.mate({deckR, {50, 8, -10}}, "3020", {30, 0, 10}, Rot::Deg90, c.structure, "6x6 tandem rail ext", true);
        if (!r) return false;
        railExtR = *r;
        return true;
      },
      &extCopies);
  if (!extOk) return false;
  railExtL = extCopies[railExtR];
  out.extraNames["railExtR"] = railExtR;
  out.extraNames["railExtL"] = railExtL;

  uint32_t deckR2 = 0;
  if (!need(b.mate({railExtR, {-30, 0, 10}}, "3795", {50, 8, -10}, Rot::Deg0, c.trim, "6x6 rear deck ext"), deckR2)) return false;
  out.extraNames["deckR2"] = deckR2;

  uint32_t axleBeamF = 0, axleBeamM = 0, axleBeamR2 = 0;
  if (!need(b.mate({railR, {90, 8, 10}}, "3795", {50, 0, 10}, Rot::Deg0, c.structure, "6x6 front axle beam", true), axleBeamF)) return false;
  if (!need(b.mate({railR, {-90, 8, 10}}, "3795", {50, 0, -10}, Rot::Deg0, c.structure, "6x6 mid axle beam", true), axleBeamM)) return false;
  if (!need(b.mate({railExtR, {-10, 8, 10}}, "3795", {50, 0, -10}, Rot::Deg0, c.structure, "6x6 tandem axle beam", true), axleBeamR2)) return false;
  out.axleFront = axleBeamF;
  out.axleRear = axleBeamR2;
  out.extraNames["axleMid"] = axleBeamM;

  const size_t before = b.pieces().size();
  const std::array<std::pair<double, uint32_t>, 3> axles = {{
      {-100.0, axleBeamF},
      {100.0, axleBeamM},
      {180.0, axleBeamR2},
  }};
  const bool wheelsOk = b.mirrorX([&](Builder& in) {
    for (const auto& [z, crossm] : axles) {
      const std::string tag = z < 0 ? "front" : (z < 140 ? "mid" : "tandem");
      if (!in.mate({crossm, {50, 8, -10}}, "3700", {10, 0, 0}, Rot::Deg90, c.structure, tag + " 6x6 hub", true)) return false;
      if (!in.mate({crossm, {30, 8, -10}}, "3700", {10, 0, 0}, Rot::Deg90, c.structure, tag + " 6x6 inner hub", true)) return false;
      if (!in.place("4519", 0, at({60, 34, z}), tag + " 6x6 axle", true)) return false;
      if (!in.place("55982", c.rim, at({80, 34, z}, kOutRight), tag + " 6x6 rim")) return false;
      if (!in.place("92402", 0, at({79, 34, z}, kOutRight), tag + " 6x6 tyre")) return false;
    }
    return true;
  });
  if (!wheelsOk) return false;

  if (!b.mate({axleBeamF, {-10, 8, -10}}, "3003", {-10, 0, -10}, Rot::Deg0, c.structure, "6x6 front diff", true)) return false;
  if (!b.mate({axleBeamM, {-10, 8, -10}}, "3003", {-10, 0, -10}, Rot::Deg0, c.structure, "6x6 mid diff", true)) return false;
  if (!b.mate({axleBeamR2, {-10, 8, -10}}, "3003", {-10, 0, -10}, Rot::Deg0, c.structure, "6x6 tandem diff", true)) return false;
  if (!b.mate({railR, {-10, 8, -10}}, "3032", {30, 0, 10}, Rot::Deg0, c.structure, "6x6 belly skid", true)) return false;

  for (size_t i = before; i < b.pieces().size(); i++) {
    const Placed& p = b.pieces()[i];
    if (p.part == "4519.dat" || p.part == "55982.dat" || p.part == "92402.dat") out.wheels.push_back(static_cast<uint32_t>(i));
  }
  return true;
}

/// Open-wheel long-wheelbase (240 LDU) Formula 1 monocoque chassis with ultra-low ground-effect floor
/// (bottom at y = +16, tyre bottom at y = +24 -> 8 LDU ground clearance!) and wide 92402 racing slicks!
/// Anchors exported: base (3035 4x8 Z[-80..+80]), keelF (3034 Z[-160..0]), keelR (3034 Z[0..+160]),
/// axleF (3795 z = -120), axleR (3795 z = +120).
bool buildFormulaF1Spine(Builder& b, const CarSpec& spec, Spine& out) {
  const Palette& c = spec.palette;
  b.group("chassis");
  out.frontAxleZ = -120;
  out.rearAxleZ = 120;
  out.wheelbase = 240;

  // Narrow 4x8 survival-cell monocoque floor (X[-40..+40], Z[-80..+80], Y[0..8]).
  out.base = b.root("3035", c.trim, at({0, 0, 0}, turnY(1)), "chassis", "f1 monocoque floor");
  auto need = [&](std::optional<uint32_t> p, uint32_t& into) {
    if (p) into = *p;
    return p.has_value();
  };

  // Full-length underbody carbon plank keels: keelF Z[-160..0], keelR Z[0..+160], X[-20..+20], Y[8..16].
  // Note: under turnY(1), local (x, y, z) -> world (z, y, -x).
  // base local (70, 8, -10) -> world (-10, 8, -70); keelF local (-10, 0, -10) -> offset (-10, 0, +10) => origin (0, 8, -80) -> Z[-160..0]!
  uint32_t keelF = 0, keelR = 0;
  if (!need(b.mate({out.base, {70, 8, -10}}, "3034", {-10, 0, -10}, Rot::Deg90, c.trim, "f1 front keel"), keelF)) return false;
  if (!need(b.mate({out.base, {-70, 8, -10}}, "3034", {10, 0, -10}, Rot::Deg90, c.trim, "f1 rear keel"), keelR)) return false;
  out.extraNames["keelF"] = keelF;
  out.extraNames["keelR"] = keelR;

  // Front & rear suspension wishbone crossmembers (2x6 plates at z = -120 and z = +120, Y[0..8], X[-60..+60]).
  // keelF origin (0, 8, -80), local (50, 0, -10) -> world (-10, 8, -130)!
  // 3795 local (-10, 8, -10) -> origin (0, 0, -120) -> Z[-140..-100]!
  uint32_t axleF = 0, axleR = 0;
  if (!need(b.mate({keelF, {50, 0, -10}}, "3795", {-10, 8, -10}, Rot::Deg0, c.trim, "f1 front suspension beam"), axleF)) return false;
  if (!need(b.mate({keelR, {-50, 0, -10}}, "3795", {-10, 8, 10}, Rot::Deg0, c.trim, "f1 rear suspension beam"), axleR)) return false;
  out.axleFront = axleF;
  out.axleRear = axleR;

  // Upright double-shear Technic hubs sitting ON TOP of axleF/axleR (Y[-24..0], axle hole at y = -14!)
  // carrying 4519 3L axles, 55982 rims, and wide low-profile 92402 racing slicks (R = 38 -> bottom y = +24!).
  const size_t before = b.pieces().size();
  const bool wheelsOk = b.mirrorX([&](Builder& in) {
    for (double z : {out.frontAxleZ, out.rearAxleZ}) {
      const char* where = z < 0 ? "front" : "rear";
      const uint32_t beam = z < 0 ? out.axleFront : out.axleRear;
      // Outer hub at x = 50 (X[40..60], Y[-24..0], Z[z-20..z+20], hole along X at y = -14).
      std::optional<uint32_t> hubO =
          in.mate({beam, {50, 0, -10}}, "3700", {10, 24, 0}, Rot::Deg90, c.trim, std::string(where) + " f1 hub");
      if (!hubO) return false;
      if (!in.mate({beam, {30, 0, -10}}, "3700", {10, 24, 0}, Rot::Deg90, c.trim, std::string(where) + " f1 inner hub")) return false;
      // Tie & cap exposed double-wishbone carbon shroud across both 3700 hubs (X[20..60], Y[-32..-24]).
      if (!in.mate({*hubO, {10, 0, 0}}, "3068b", {10, 8, -10}, Rot::Deg0, c.trim, std::string(where) + " f1 wishbone cover")) return false;
      if (!in.place("4519", 0, at({60, -14, z}), std::string(where) + " f1 axle", true)) return false;
      if (!in.place("55982", c.rim, at({80, -14, z}, kOutRight), std::string(where) + " f1 rim")) return false;
      if (!in.place("58090", 0, at({79, -14, z}, kOutRight), std::string(where) + " f1 slick")) return false;
    }
    return true;
  });
  if (!wheelsOk) return false;

  for (size_t i = before; i < b.pieces().size(); i++) {
    const Placed& p = b.pieces()[i];
    if (p.part == "4519.dat" || p.part == "55982.dat" || p.part == "58090.dat") out.wheels.push_back(static_cast<uint32_t>(i));
  }
  return true;
}

/// 1932 Pro-Street Hot Rod Staggered-Wheel Rake Chassis (wheelbase 220 LDU):
/// - Narrow 4-wide classic Deuce Coupe hot-rod ladder frame (X[-40..+40], Z[-160..+140], Y[0..8])
/// - Skinny street front wheels (65635 + 3749 + 66727 + 18977, R = 30 at y = -6 -> bottom y = +24.0!)
/// - Massive fat rear drag slicks (3700 + 4519 + 55982 + 92402, R = 38 at y = -14 -> bottom y = +24.0!)
bool buildHotrodDragSpine(Builder& b, const CarSpec& spec, Spine& out) {
  const Palette& c = spec.palette;
  b.group("chassis");
  out.frontAxleZ = -120;
  out.rearAxleZ = 100;
  out.wheelbase = 220;

  // Main 4x8 hot-rod center floor (X[-40..+40], Z[-80..+80], Y[0..8]).
  out.base = b.root("3035", c.trim, at({0, 0, 0}, turnY(1)), "chassis", "hotrod center floor");
  auto need = [&](std::optional<uint32_t> p, uint32_t& into) {
    if (p) into = *p;
    return p.has_value();
  };

  // 2x12 underbody ladder spine shifted to Z[-100..+140], X[-20..+20], Y[8..16]:
  // base local (70, 8, -10) -> world (-10, 8, -70); 2445 local (90, 0, -10) -> offset (-10, 0, -90) => origin (0, 8, +20) -> Z[-100..+140]!
  uint32_t rail = 0;
  if (!need(b.mate({out.base, {70, 8, -10}}, "2445", {90, 0, -10}, Rot::Deg90, c.structure, "hotrod ladder spine", true), rail)) return false;
  out.extraNames["rail"] = rail;

  // Front narrow 4x4 engine-bay deck (3031 at X[-40..+40], Z[-160..-80], Y[0..8], mated onto rail at z = -90!).
  // rail origin (0, 8, +20), local (110, 0, -10) -> world (-10, 8, -90); 3031 local (-10, 8, 30) -> origin (0, 0, -120) -> Z[-160..-80]!
  uint32_t deckF = 0;
  if (!need(b.mate({rail, {110, 0, -10}}, "3031", {-10, 8, 30}, Rot::Deg0, c.trim, "hotrod engine deck"), deckF)) return false;
  out.extraNames["deckF"] = deckF;

  // Front axle carrier 65635 mated under deckF at z = -120 (Z[-140..-100], completely clear of rail ending at Z[-100]!).
  // deckF origin (0, 0, -120), local (-30, 8, -10) -> world (-30, 8, -130); 65635 local (-30, 24, -10) -> origin (0, -16, -120)!
  // Front axle hole y = -16 + 10 = -6 -> 18977 tyre (R = 30) bottom = +24.0 LDU!
  if (!need(b.mate({deckF, {-30, 8, -10}}, "65635", {-30, 24, -10}, Rot::Deg0, c.trim, "hotrod front axle"), out.axleFront)) return false;

  // Rear axle crossmember 3795 (2x6) at z = +100 (Z[+80..+120], Y[0..8]) mated onto rail at z = +90!
  // rail origin (0, 8, +20), local (-70, 0, -10) -> world (-10, 8, +90); 3795 local (-10, 8, -10) -> origin (0, 0, +100)!
  if (!need(b.mate({rail, {-70, 0, -10}}, "3795", {-10, 8, -10}, Rot::Deg0, c.trim, "hotrod rear axle beam"), out.axleRear)) return false;

  // Rear bobtail frame extension (3710 1x4 at z = +130, X[-40..+40], Y[0..8], mated onto rail's rear row z = +130!).
  uint32_t deckR = 0;
  if (!need(b.mate({rail, {-110, 0, -10}}, "3710", {-10, 8, 0}, Rot::Deg0, c.trim, "hotrod tail deck"), deckR)) return false;
  out.extraNames["deckR"] = deckR;

  const std::string facePart = spec.wheelFace.empty() ? "18978a" : spec.wheelFace;
  const size_t before = b.pieces().size();
  const bool wheelsOk = b.mirrorX([&](Builder& in) {
    // Front skinny street wheels (18977 R = 30 at y = -6 -> bottom y = +24.0!)
    if (!in.place("3749", 72, at({60, -6, out.frontAxleZ}, {-1, 0, 0, 0, 1, 0, 0, 0, -1}), "hotrod front pin", true)) return false;
    if (!in.place("66727", c.rim, at({70, -6, out.frontAxleZ}, kOutRight), "hotrod front rim")) return false;
    if (!in.place("18977", 0, at({76, -6, out.frontAxleZ}, kOutRight), "hotrod front tyre")) return false;
    if (!in.place(facePart, c.rim, at({86, -6, out.frontAxleZ}, kOutRight), "hotrod front cap")) return false;

    // Rear MASSIVE fat drag slicks (92402 R = 38, width 34 at y = -14 -> bottom y = +24.0!)
    std::optional<uint32_t> rHubO =
        in.mate({out.axleRear, {50, 0, -10}}, "3700", {10, 24, 0}, Rot::Deg90, c.trim, "hotrod rear hub");
    if (!rHubO) return false;
    if (!in.mate({out.axleRear, {30, 0, -10}}, "3700", {10, 24, 0}, Rot::Deg90, c.trim, "hotrod rear inner hub")) return false;
    if (!in.mate({*rHubO, {10, 0, 0}}, "3069b", {10, 8, 0}, Rot::Deg90, c.trim, "hotrod rear hub cap")) return false;
    if (!in.place("4519", 0, at({60, -14, out.rearAxleZ}), "hotrod rear axle", true)) return false;
    if (!in.place("55982", c.rim, at({80, -14, out.rearAxleZ}, kOutRight), "hotrod rear rim")) return false;
    if (!in.place("58090", 0, at({79, -14, out.rearAxleZ}, kOutRight), "hotrod rear drag slick")) return false;
    return true;
  });
  if (!wheelsOk) return false;

  for (size_t i = before; i < b.pieces().size(); i++) {
    const Placed& p = b.pieces()[i];
    if (p.part != "3700.dat" && p.part != "3069b.dat") out.wheels.push_back(static_cast<uint32_t>(i));
  }
  return true;
}

/// Extreme 320-LDU (16-stud wheelbase!) Top-Fuel Nitro Dragster Rail Chassis:
/// - Ultra-long 2-wide tapered front drag rail (`railFront` Z[-240..-80], `railUnder` Z[-180..-100])
/// - Exposed skinny front drag runners at z = -220 (`65635` + `18977`, bottom y = +24.0!)
/// - Giant fat rear drag slicks at z = +100 (`3700` + `58090`, bottom y = +24.0!)
bool buildDragsterRailSpine(Builder& b, const CarSpec& spec, Spine& out) {
  const Palette& c = spec.palette;
  b.group("chassis");
  out.frontAxleZ = -220;
  out.rearAxleZ = 100;
  out.wheelbase = 320;

  out.base = b.root("3035", c.trim, at({0, 0, 0}, turnY(1)), "chassis", "dragster cockpit tub");
  auto need = [&](std::optional<uint32_t> p, uint32_t& into) {
    if (p) into = *p;
    return p.has_value();
  };

  uint32_t rail = 0;
  if (!need(b.mate({out.base, {70, 8, -10}}, "2445", {90, 0, -10}, Rot::Deg90, c.structure, "dragster main rail", true), rail)) return false;
  out.extraNames["rail"] = rail;

  // Ultra-long 2x8 front needle rail extending from z = -90 all the way out to z = -230 (Z[-240..-80], Y[0..8])!
  uint32_t railFront = 0;
  if (!need(b.mate({rail, {110, 0, -10}}, "3034", {-70, 8, -10}, Rot::Deg90, c.primary, "dragster nose rail"), railFront)) return false;
  out.extraNames["railFront"] = railFront;

  // Structural lower double-rail stiffener (2x4 at Z[-180..-100], Y[8..16], butt-joined ahead of main rail!).
  uint32_t railUnder = 0;
  if (!need(b.mate({railFront, {-50, 8, -10}}, "3020", {-30, 0, -10}, Rot::Deg90, c.trim, "dragster under rail", true), railUnder)) return false;
  out.extraNames["railUnder"] = railUnder;

  // Exposed front drag-runner axle carrier 65635 at z = -220 (bottom y = +8, axle hole y = -6 -> 18977 bottom = +24.0!).
  if (!need(b.mate({railFront, {70, 8, -10}}, "65635", {-10, 24, -10}, Rot::Deg0, c.trim, "dragster front axle"), out.axleFront)) return false;

  // Rear axle crossmember 3795 (2x6) at z = +100 + rear parachute/wing tail deck 3710 at z = +130.
  if (!need(b.mate({rail, {-70, 0, -10}}, "3795", {-10, 8, -10}, Rot::Deg0, c.trim, "dragster rear axle beam"), out.axleRear)) return false;
  uint32_t deckR = 0;
  if (!need(b.mate({rail, {-110, 0, -10}}, "3710", {-10, 8, 0}, Rot::Deg0, c.trim, "dragster chute deck"), deckR)) return false;
  out.extraNames["deckR"] = deckR;

  const std::string facePart = spec.wheelFace.empty() ? "18978a" : spec.wheelFace;
  const size_t before = b.pieces().size();
  const bool wheelsOk = b.mirrorX([&](Builder& in) {
    if (!in.place("3749", 72, at({60, -6, out.frontAxleZ}, {-1, 0, 0, 0, 1, 0, 0, 0, -1}), "dragster front pin", true)) return false;
    if (!in.place("66727", c.rim, at({70, -6, out.frontAxleZ}, kOutRight), "dragster front rim")) return false;
    if (!in.place("18977", 0, at({76, -6, out.frontAxleZ}, kOutRight), "dragster front runner")) return false;
    if (!in.place(facePart, c.rim, at({86, -6, out.frontAxleZ}, kOutRight), "dragster front cap")) return false;

    std::optional<uint32_t> rHubO =
        in.mate({out.axleRear, {50, 0, -10}}, "3700", {10, 24, 0}, Rot::Deg90, c.trim, "dragster rear hub");
    if (!rHubO) return false;
    if (!in.mate({out.axleRear, {30, 0, -10}}, "3700", {10, 24, 0}, Rot::Deg90, c.trim, "dragster rear inner hub")) return false;
    if (!in.mate({*rHubO, {10, 0, 0}}, "3069b", {10, 8, 0}, Rot::Deg90, c.trim, "dragster rear hub cap")) return false;
    if (!in.place("4519", 0, at({60, -14, out.rearAxleZ}), "dragster rear axle", true)) return false;
    if (!in.place("55982", c.rim, at({80, -14, out.rearAxleZ}, kOutRight), "dragster rear rim")) return false;
    if (!in.place("58090", 0, at({79, -14, out.rearAxleZ}, kOutRight), "dragster rear slick")) return false;
    return true;
  });
  if (!wheelsOk) return false;

  for (size_t i = before; i < b.pieces().size(); i++) {
    const Placed& p = b.pieces()[i];
    if (p.part != "3700.dat" && p.part != "3069b.dat") out.wheels.push_back(static_cast<uint32_t>(i));
  }
  return true;
}

/// Universal Parametric Brick-Built Chassis Engine:
/// Supports ANY wheelbase (8, 10, 12, 14, 16 studs), ANY suspension lift (0..3 plates),
/// ANY axle count (2 = 4x4, 3 = 6x6, 4 = 8x8), AND 7 wheel/propulsion modes:
///   "street" (18977 + alloy face), "slick" (58090 VR), "offroad" (92402 knobby),
///   "staggered" (level-stance 18977 front + 58090 rear), "hover" (0-wheel glowing repulsor pods!),
///   "tracked" (full-length continuous armoured snowcat/tank tracks with 8 bogie rollers per side!), and
///   "quad_tracks" (four independent triangular articulated desert crawler track pods!).
bool buildParametricSpine(Builder& b, const CarSpec& spec, Spine& out) {
  const Palette& c = spec.palette;
  b.group("chassis");

  const int wb = (std::clamp(spec.chassisParams.wheelbaseStuds, 8, 16) / 2) * 2;
  const int lift = std::clamp(spec.chassisParams.rideHeightPlates, 0, 3);
  const std::string style = spec.chassisParams.wheelStyle.empty() ? "offroad" : spec.chassisParams.wheelStyle;
  const bool isHover = (style == "hover");
  const bool isTracked = (style == "tracked");
  const bool isQuadTracks = (style == "quad_tracks");
  const int axlesCount = (isHover || isTracked || isQuadTracks) ? 2 : std::clamp(spec.chassisParams.axles, 2, 4);
  const double halfWb = (wb / 2) * 20.0;

  auto need = [&](std::optional<uint32_t> p, uint32_t& into) {
    if (p) into = *p;
    return p.has_value();
  };
  auto mateWorld = [&](uint32_t onto, Vec3 worldPt, const std::string& part, Vec3 mine, Rot rot, int col,
                       const std::string& label, bool hidden = false) -> std::optional<uint32_t> {
    const Vec3 localPt = b.pieces()[onto].world.inverse().apply(worldPt);
    return b.mate({onto, localPt}, part, mine, rot, col, label, hidden);
  };

  // 1. Base center floor & primary ladder rails (matches offroad_4x4 coordinates identically when wb == 10!).
  const bool compact = (wb == 8);
  out.base = b.root(compact ? "3036" : "3033", c.trim, at({0, 0, 0}, turnY(1)), "chassis", "param chassis deck");

  uint32_t railR = 0, railL = 0;
  std::map<uint32_t, uint32_t> railCopies;
  const double baseEnd = compact ? 80.0 : 100.0;
  const bool railsOk = b.mirrorX(
      [&](Builder& in) {
        const Vec3 basePt = in.pieces()[out.base].world.inverse().apply({50, 8, -(baseEnd - 10.0)});
        const std::string railPart = compact ? "3832" : "2445";
        const Vec3 railMine = compact ? Vec3{70, 0, 10} : Vec3{90, 0, 10};
        auto r = in.mate({out.base, basePt}, railPart, railMine, Rot::Deg90, c.structure, "param ladder rail", true);
        if (!r) return false;
        railR = *r;
        return true;
      },
      &railCopies);
  if (!railsOk) return false;
  railL = railCopies[railR];
  out.extraNames["railR"] = railR;
  out.extraNames["railL"] = railL;

  double frontRailEnd = -(baseEnd + 20.0);
  double rearRailEnd = +(baseEnd + 20.0);
  double frontDeckEnd = frontRailEnd - 60.0;
  double rearDeckEnd = rearRailEnd + 60.0;

  uint32_t deckF = 0, deckR = 0;
  if (!need(mateWorld(railR, {50, 8, frontRailEnd + 10.0}, "3032", {50, 8, 30}, Rot::Deg0, c.trim, "param front deck"), deckF))
    return false;
  if (!need(mateWorld(railR, {50, 8, rearRailEnd - 10.0}, "3032", {50, 8, -30}, Rot::Deg0, c.trim, "param rear deck"), deckR))
    return false;
  out.extraNames["deckF"] = deckF;
  out.extraNames["deckR"] = deckR;

  // Track which right-side rail segment covers each Z interval [zLo, zHi].
  struct RailSeg {
    double zLo, zHi;
    uint32_t piece;
  };
  std::vector<RailSeg> railSegs = {{frontRailEnd, rearRailEnd, railR}};

  // 2. Extend front & rear rails symmetrically whenever wb >= 12 (maintaining invariant deckEnd = railEnd +- 60!).
  uint32_t lastDeckF = deckF;
  while (-halfWb < frontRailEnd + 20.0) {
    uint32_t extF = 0;
    std::map<uint32_t, uint32_t> cp;
    const bool ok = b.mirrorX(
        [&](Builder& in) {
          const Vec3 pt = in.pieces()[lastDeckF].world.inverse().apply({50, 8, frontRailEnd - 10.0});
          auto r = in.mate({lastDeckF, pt}, "3020", {-30, 0, 10}, Rot::Deg90, c.structure, "param front rail ext", true);
          if (!r) return false;
          extF = *r;
          return true;
        },
        &cp);
    if (!ok) return false;
    const double newFrontRailEnd = frontRailEnd - 80.0;
    railSegs.push_back({newFrontRailEnd, frontRailEnd, extF});
    uint32_t newDeckF = 0;
    if (!need(mateWorld(extF, {50, 8, frontDeckEnd - 10.0}, "3032", {50, 8, 30}, Rot::Deg0, c.trim, "param front deck ext"),
              newDeckF))
      return false;
    frontRailEnd = newFrontRailEnd;
    frontDeckEnd -= 80.0;
    lastDeckF = newDeckF;
    out.extraNames["deckF2"] = newDeckF;
  }

  uint32_t lastDeckR = deckR;
  auto extendRear = [&](const char* tag) -> bool {
    uint32_t extR = 0;
    std::map<uint32_t, uint32_t> cp;
    const bool ok = b.mirrorX(
        [&](Builder& in) {
          const Vec3 pt = in.pieces()[lastDeckR].world.inverse().apply({50, 8, rearRailEnd + 10.0});
          auto r = in.mate({lastDeckR, pt}, "3020", {30, 0, 10}, Rot::Deg90, c.structure, std::string("param ") + tag + " rail", true);
          if (!r) return false;
          extR = *r;
          return true;
        },
        &cp);
    if (!ok) return false;
    const double newRearRailEnd = rearRailEnd + 80.0;
    railSegs.push_back({rearRailEnd, newRearRailEnd, extR});
    uint32_t newDeckR = 0;
    if (!need(mateWorld(extR, {50, 8, rearDeckEnd + 10.0}, "3032", {50, 8, -30}, Rot::Deg0, c.trim, std::string("param ") + tag + " deck"),
              newDeckR))
      return false;
    rearRailEnd = newRearRailEnd;
    rearDeckEnd += 80.0;
    lastDeckR = newDeckR;
    out.extraNames["deckR2"] = newDeckR;
    return true;
  };

  while (halfWb > rearRailEnd - 20.0) {
    if (!extendRear("rear")) return false;
  }

  // 3. Collect all axle Z positions (front, primary rear, and optional tandem 6x6 / 8x8 rear axles!).
  std::vector<double> axleZs = {-halfWb, halfWb};
  for (int k = 1; k <= axlesCount - 2; k++) {
    const double zTandem = halfWb + 80.0 * k;
    while (zTandem > rearRailEnd - 20.0) {
      if (!extendRear("tandem")) return false;
    }
    axleZs.push_back(zTandem);
  }
  out.frontAxleZ = axleZs.front();
  out.rearAxleZ = axleZs.back();
  out.wheelbase = out.rearAxleZ - out.frontAxleZ;

  auto railCovering = [&](double zStud) -> uint32_t {
    for (const auto& seg : railSegs)
      if (zStud >= seg.zLo + 1.0 && zStud <= seg.zHi - 1.0) return seg.piece;
    return railR;
  };

  // 4. Build axle crossmembers, ride-height spacers, and wheels OR anti-gravity hover pods!
  const std::string facePart = spec.wheelFace.empty() ? "18978a" : spec.wheelFace;
  const size_t beforeWheels = b.pieces().size();
  for (size_t ai = 0; ai < axleZs.size(); ai++) {
    const double z = axleZs[ai];
    const bool isFront = (ai == 0);
    const std::string tag = isFront ? "front" : (ai == 1 ? "rear" : ("tandem" + std::to_string(ai)));
    const uint32_t hostRail = railCovering(z - 10.0);

    const bool wideBeam = (isHover || isTracked || isQuadTracks);
    const std::string beamPart = wideBeam ? "3034" : "3795";
    const Vec3 beamMine = Vec3{50, 0, -10};
    uint32_t beam = 0;
    if (!need(mateWorld(hostRail, {50, 16, z - 10.0}, beamPart, beamMine, Rot::Deg0, c.structure, "param " + tag + " beam", !wideBeam),
              beam))
      return false;

    const int extraDrop = (style == "staggered" && isFront) ? 1 : 0;
    for (int sp = 0; sp < lift + extraDrop; sp++) {
      uint32_t nextBeam = 0;
      if (!need(b.mate({beam, {50, 8, -10}}, beamPart, beamMine, Rot::Deg0, c.structure, "param " + tag + " lift", !wideBeam),
                nextBeam))
        return false;
      beam = nextBeam;
    }

    if (isFront) out.axleFront = beam;
    if (ai + 1 == axleZs.size()) out.axleRear = beam;
    if (ai == 1 && axleZs.size() > 2) out.extraNames["axleMid"] = beam;

    const double beamTopY = b.pieces()[beam].world.t.y;
    if (isHover) {
      // Zero-wheel anti-gravity glowing repulsor pods + crystal-clear trans-clear hover pillars!
      const bool podsOk = b.mirrorX([&](Builder& in) {
        auto emitter = in.mate({beam, {70, 8, -10}}, "3022", {10, 0, -10}, Rot::Deg0, c.headLens, tag + " hover emitter");
        if (!emitter) return false;
        if (!in.mate({*emitter, {10, 8, -10}}, "3065", {10, 0, 0}, Rot::Deg90, 47, tag + " hover beam")) return false;
        return true;
      });
      if (!podsOk) return false;
    } else if (isTracked) {
      // Continuous tracks are attached once both front & rear 3034 crossmembers exist (below the loop).
    } else if (isQuadTracks) {
      // Four independent articulated triangular desert-crawler caterpillar track pods (X[60..100], Z[z-40..z+40])!
      const bool qOk = b.mirrorX([&](Builder& in) {
        auto podTop = in.mate({beam, {70, 8, -10}}, "3020", {10, 0, -10}, Rot::Deg90, 72, tag + " quad-track deck");
        if (!podTop) return false;
        // Ribbed metallic tread cleats along outer x = 90 top shoulder (completely clear of body!)
        if (!in.mate({*podTop, {30, 0, 10}}, "2412b", {10, 8, 0}, Rot::Deg90, 71, tag + " quad-track cleat F")) return false;
        if (!in.mate({*podTop, {-10, 0, 10}}, "2412b", {10, 8, 0}, Rot::Deg90, 71, tag + " quad-track cleat R")) return false;
        // Front & rear 45-deg inverted crawler slopes forming a sharp symmetric triangular track pod!
        auto slopeF = in.mate({*podTop, {30, 8, -10}}, "3660", {-10, 0, -20}, Rot::Deg0, 71, tag + " quad-track ramp F");
        if (!slopeF) return false;
        auto slopeR = in.mate({*podTop, {-30, 8, -10}}, "3660", {10, 0, -20}, Rot::Deg180, 71, tag + " quad-track ramp R");
        if (!slopeR) return false;
        // Bottom flat rubber tread shoe tying both inverted ramps solidly together!
        if (!in.mate({*slopeF, {-10, 24, 0}}, "3022", {-10, 0, -10}, Rot::Deg0, 0, tag + " quad-track tread")) return false;
        return true;
      });
      if (!qOk) return false;
    } else {
      const bool useStreet = (style == "street") || (style == "staggered" && isFront);
      const std::string tyrePart = useStreet ? "18977" : (style == "slick" || style == "staggered" ? "58090" : "92402");
      const double axleY = beamTopY + 18.0;
      const bool wOk = b.mirrorX([&](Builder& in) {
        if (!in.mate({beam, {50, 8, -10}}, "3700", {10, 0, 0}, Rot::Deg90, c.structure, tag + " hub", true)) return false;
        if (!in.mate({beam, {30, 8, -10}}, "3700", {10, 0, 0}, Rot::Deg90, c.structure, tag + " inner hub", true)) return false;
        if (useStreet) {
          if (!in.place("3749", 72, at({60, axleY, z}, {-1, 0, 0, 0, 1, 0, 0, 0, -1}), tag + " pin", true)) return false;
          if (!in.place("66727", c.rim, at({70, axleY, z}, kOutRight), tag + " rim")) return false;
          if (!in.place(tyrePart, 0, at({76, axleY, z}, kOutRight), tag + " tyre")) return false;
          if (!in.place(facePart, c.rim, at({86, axleY, z}, kOutRight), tag + " wheel cap")) return false;
        } else {
          if (!in.place("4519", 0, at({60, axleY, z}), tag + " axle", true)) return false;
          if (!in.place("55982", c.rim, at({80, axleY, z}, kOutRight), tag + " rim")) return false;
          if (!in.place(tyrePart, 0, at({79, axleY, z}, kOutRight), tag + " tyre")) return false;
        }
        return true;
      });
      if (!wOk) return false;
      if (!b.mate({beam, {-10, 8, -10}}, "3003", {-10, 0, -10}, Rot::Deg0, c.structure, tag + " diff", true)) return false;
    }
  }

  if (isTracked) {
    // Full-length continuous armoured snowcat/tank tracks bridging front & rear 3034 beams (Z[-120..+120], X[+-60..+-100])
    // with 45-degree front/rear approach ramps, 8 exposed hollow-stud bogie road-wheels per side, and flat rubber treads!
    const Mat3 kBogieOut = {0, -1, 0, 1, 0, 0, 0, 0, 1};
    const bool trOk = b.mirrorX([&](Builder& in) {
      auto trackTop = in.mate({out.axleFront, {70, 8, -10}}, "2445", {110, 0, -10}, Rot::Deg90, 0, "tracked top rail");
      if (!trackTop) return false;
      auto innerCore = in.mate({*trackTop, {70, 8, -10}}, "3008", {70, 0, 0}, Rot::Deg90, 72, "tracked inner core");
      if (!innerCore) return false;
      auto bogieF = in.mate({*trackTop, {70, 8, 10}}, "30414", {-30, 0, 0}, Rot::Deg270, 0, "tracked bogie F");
      if (!bogieF) return false;
      auto bogieR = in.mate({*trackTop, {-10, 8, 10}}, "30414", {-30, 0, 0}, Rot::Deg270, 0, "tracked bogie R");
      if (!bogieR) return false;
      // 8 exposed hollow-stud bogie road-wheel hubs along the outer black track flank!
      for (double sx : {-30.0, -10.0, 10.0, 30.0}) {
        if (!in.mate({*bogieF, {sx, 10, -10}}, "85861", {0, 8, 0}, kBogieOut, c.rim, "tracked bogie roller F")) return false;
        if (!in.mate({*bogieR, {sx, 10, -10}}, "85861", {0, 8, 0}, kBogieOut, c.rim, "tracked bogie roller R")) return false;
      }
      // Front & rear 45-degree climbing track ramps + continuous flat bottom rubber tread shoe + top ribbed track cleats!
      if (!in.mate({*trackTop, {110, 8, -10}}, "3660", {-10, 0, -20}, Rot::Deg0, 0, "tracked climb ramp F")) return false;
      if (!in.mate({*trackTop, {-110, 8, -10}}, "3660", {10, 0, -20}, Rot::Deg180, 0, "tracked climb ramp R")) return false;
      if (!in.mate({*innerCore, {70, 24, 0}}, "3034", {70, 0, -10}, Rot::Deg90, 0, "tracked bottom tread")) return false;
      for (double sz : {110.0, 70.0, 30.0, -10.0, -50.0, -90.0}) {
        if (!in.mate({*trackTop, {sz, 0, 10}}, "2412b", {10, 8, 0}, Rot::Deg90, 0, "tracked top cleat")) return false;
      }
      return true;
    });
    if (!trOk) return false;
  }

  // Belly skid plate tying left & right rails rigidly at mid-chassis.
  if (!b.mate({railR, {-10, 8, -10}}, "3032", {30, 0, 10}, Rot::Deg0, c.structure, "param belly skid", true)) return false;

  for (size_t i = beforeWheels; i < b.pieces().size(); i++) {
    const Placed& p = b.pieces()[i];
    if (p.part == "4519.dat" || p.part == "3749.dat" || p.part == "55982.dat" || p.part == "66727.dat" ||
        p.part == "92402.dat" || p.part == "58090.dat" || p.part == "18977.dat") {
      out.wheels.push_back(static_cast<uint32_t>(i));
    }
  }
  return true;
}

/// 16-wide LEGO Icons / Creator Expert 1:13 collector-scale chassis (320 LDU wide, 38..44 studs long!).
/// Double-locked 14-wide monocoque floorpan, dual-bearing Technic live axles, 43.2x22ZR Icons collector
/// wheels (56145 + 44309 + optional 37195 28-spoke BBS mesh covers + 98138 caps), configurable wheelbase
/// (20..24 studs) and stance (0 = slammed track, 1 = classic Icons street).
/// Anchors exported in `out.extraNames`:
///   base       : central 6x12 floorpan (X[-60..+60], Z[-120..+120], top Y=0)
///   floorF1    : front tunnel deck (X[-100..+100], Z[-240..-120], top Y=0)
///   floorR1    : rear tunnel deck (X[-100..+100], Z[+120..+240], top Y=0)
///   noseAnchor : front subframe deck (X[-100..+100], Z[-360..-240], top Y=0)
///   tailAnchor : rear trunk deck (X[-100..+100], Z[+240..+360], top Y=0)
///   sillL/sillR: 14-wide cabin outer sills (X[+-60..+-140], Z[-120..+120], top Y=0)
///   sillExtFL/FR/RL/RR: cabin corner sills out to Z=+-140 (X[+-100..+-140], top Y=0)
///   strutF/strutR: elevated shock-tower cross-bridges above front/rear axles (X[-100..+100], top Y=-32/-40)
bool buildIcons16wSpine(Builder& b, const CarSpec& spec, Spine& out) {
  const Palette& c = spec.palette;
  const int rawWb = spec.chassisParams.wheelbaseStuds;
  const int wbStuds = std::clamp(((rawWb < 18 ? 22 : rawWb) / 2) * 2, 20, 24);
  const double halfWb = (wbStuds / 2) * 20.0;  // default 220 LDU (22 studs = 440 LDU)
  const int lift = std::clamp(spec.chassisParams.rideHeightPlates, 0, 1);  // 0 = slammed (-22), 1 = street (-14)
  const std::string style = spec.chassisParams.wheelStyle.empty() ? "icons_bbs" : spec.chassisParams.wheelStyle;
  const bool useBbsCover = (style != "icons_sport");

  out.frontAxleZ = -halfWb;
  out.rearAxleZ = halfWb;
  out.wheelbase = 2.0 * halfWb;

  b.group("chassis");
  // Central 6x12 cabin floorpan: Rot::Deg90 -> world X[-60..+60], Z[-120..+120], Y[0..8].
  out.base = b.root("3028", c.structure, at({0, 0, 0}, turnY(1)), "chassis", "icons base floorpan");

  auto need = [&](std::optional<uint32_t> p, uint32_t& into) {
    if (p) into = *p;
    return p.has_value();
  };
  auto mateWorld = [&](uint32_t host, Vec3 worldPt, const std::string& part, Vec3 mine, Rot rot, int col,
                       const std::string& label, bool hidden = false) {
    const Vec3 local = b.pieces()[host].world.inverse().apply(worldPt);
    return b.mate({host, local}, part, mine, rot, col, label, hidden);
  };

  // Lower structural cross-ties (Y[8..16]) bridging base, front/rear tunnels, and wide cabin sills.
  uint32_t underM = 0, underF = 0, underR = 0, floorF1 = 0, floorR1 = 0, underFF = 0, underRR = 0, floorF2 = 0, floorR2 = 0;
  if (!need(mateWorld(out.base, {10, 8, -10}, "3030", {10, 0, -10}, Rot::Deg0, c.structure, "icons under mid", true), underM))
    return false;
  if (!need(mateWorld(out.base, {10, 8, -110}, "3033", {10, 0, -10}, Rot::Deg0, c.structure, "icons under front", true), underF))
    return false;
  if (!need(mateWorld(out.base, {10, 8, 110}, "3033", {10, 0, 10}, Rot::Deg0, c.structure, "icons under rear", true), underR))
    return false;

  // Front & rear inner tunnel decks (X[-100..+100], Z[-240..-120] and Z[+120..+240], Y[0..8]).
  if (!need(mateWorld(underF, {10, 8, -150}, "3033", {10, 8, 30}, Rot::Deg0, c.structure, "icons floor F1", true), floorF1))
    return false;
  if (!need(mateWorld(underR, {10, 8, 150}, "3033", {10, 8, -30}, Rot::Deg0, c.structure, "icons floor R1", true), floorR1))
    return false;

  // Outer nose & tail subframe decks (X[-100..+100], Z[-360..-240] and Z[+240..+360], Y[0..8]).
  if (!need(mateWorld(floorF1, {10, 8, -230}, "3033", {10, 0, 10}, Rot::Deg0, c.structure, "icons under FF", true), underFF))
    return false;
  if (!need(mateWorld(floorR1, {10, 8, 230}, "3033", {10, 0, -10}, Rot::Deg0, c.structure, "icons under RR", true), underRR))
    return false;
  if (!need(mateWorld(underFF, {10, 8, -290}, "3033", {10, 8, 10}, Rot::Deg0, c.trim, "icons nose deck"), floorF2))
    return false;
  if (!need(mateWorld(underRR, {10, 8, 290}, "3033", {10, 8, -10}, Rot::Deg0, c.trim, "icons tail deck"), floorR2))
    return false;

  out.extraNames["floorF1"] = floorF1;
  out.extraNames["floorR1"] = floorR1;
  out.extraNames["noseAnchor"] = floorF2;
  out.extraNames["tailAnchor"] = floorR2;

  // Mirrored 14-wide cabin outer floor sills (X[+-60..+-140], Z[-140..+140], Y[0..8]) + lower rocker rails (Y[8..16]).
  uint32_t sillR = 0, sillExtFR = 0, sillExtRR = 0;
  std::map<uint32_t, uint32_t> sillCp;
  const bool sillOk = b.mirrorX(
      [&](Builder& in) {
        const Vec3 pUnder = in.pieces()[underM].world.inverse().apply({90, 8, -10});
        auto s = in.mate({underM, pUnder}, "3029", {10, 8, -10}, Rot::Deg90, c.structure, "icons cabin sill", true);
        if (!s) return false;
        sillR = *s;
        const Vec3 pSillF = in.pieces()[sillR].world.inverse().apply({110, 8, -110});
        auto uF = in.mate({sillR, pSillF}, "3034", {50, 0, -10}, Rot::Deg90, c.trim, "icons rocker rail F");
        if (!uF) return false;
        const Vec3 pSillR = in.pieces()[sillR].world.inverse().apply({110, 8, 110});
        auto uR = in.mate({sillR, pSillR}, "3795", {-30, 0, -10}, Rot::Deg90, c.trim, "icons rocker rail R");
        if (!uR) return false;
        const Vec3 pCorF = in.pieces()[*uF].world.inverse().apply({110, 8, -130});
        auto cF = in.mate({*uF, pCorF}, "3023", {-10, 8, 0}, Rot::Deg0, c.structure, "icons sill ext F", true);
        if (!cF) return false;
        sillExtFR = *cF;
        const Vec3 pCorR = in.pieces()[*uR].world.inverse().apply({110, 8, 130});
        auto cR = in.mate({*uR, pCorR}, "3023", {-10, 8, 0}, Rot::Deg0, c.structure, "icons sill ext R", true);
        if (!cR) return false;
        sillExtRR = *cR;
        return true;
      },
      &sillCp);
  if (!sillOk) return false;
  out.extraNames["sillR"] = sillR;
  out.extraNames["sillL"] = sillCp.count(sillR) ? sillCp[sillR] : sillR;
  out.extraNames["sillExtFR"] = sillExtFR;
  out.extraNames["sillExtFL"] = sillCp.count(sillExtFR) ? sillCp[sillExtFR] : sillExtFR;
  out.extraNames["sillExtRR"] = sillExtRR;
  out.extraNames["sillExtRL"] = sillCp.count(sillExtRR) ? sillCp[sillExtRR] : sillExtRR;

  // Front & rear dual-bearing Technic axle carriers, strut-tower cross-bridges, and 43.2x22ZR Icons collector wheels!
  const std::initializer_list<double> kOutRightPlusZ = {0, 0, 1, 0, 1, 0, -1, 0, 0};
  const std::initializer_list<double> kCapRight = {0, -1, 0, 1, 0, 0, 0, 0, 1};
  const double axleY = (lift == 0) ? -22.0 : -14.0;
  const double hubTopY = (lift == 0) ? -32.0 : -24.0;
  const size_t beforeWheels = b.pieces().size();

  for (int end = 0; end < 2; end++) {
    const bool isFront = (end == 0);
    const double z = isFront ? out.frontAxleZ : out.rearAxleZ;
    const std::string tag = isFront ? "front" : "rear";
    const uint32_t deck = isFront ? floorF1 : floorR1;

    uint32_t outerHubR = 0;
    const bool axOk = b.mirrorX([&](Builder& in) {
      uint32_t mountHost = deck;
      double mountTopY = 0.0;
      if (lift == 0) {
        const Vec3 pR = in.pieces()[deck].world.inverse().apply({70, 0, z - 10.0});
        auto riser = in.mate({deck, pR}, "3022", {-10, 8, -10}, Rot::Deg0, c.structure, tag + " slammed riser", true);
        if (!riser) return false;
        mountHost = *riser;
        mountTopY = -8.0;
      }
      const Vec3 pIn = in.pieces()[mountHost].world.inverse().apply({70, mountTopY, z - 10.0});
      auto hIn = in.mate({mountHost, pIn}, "3700", {10, 24, 0}, Rot::Deg90, c.structure, tag + " inner hub", true);
      if (!hIn) return false;
      const Vec3 pOut = in.pieces()[mountHost].world.inverse().apply({90, mountTopY, z - 10.0});
      auto hOut = in.mate({mountHost, pOut}, "3700", {10, 24, 0}, Rot::Deg90, c.structure, tag + " outer hub", true);
      if (!hOut) return false;
      outerHubR = *hOut;

      if (useBbsCover) {
        // Deep-dish +Z face outward with 28-spoke Flat Silver BBS wheel cover (37195) + black center cap (98138)!
        if (!in.place("3705", 0, at({90, axleY, z}), tag + " 4L axle", true)) return false;
        if (!in.place("56145", c.rim, at({130, axleY, z}, kOutRightPlusZ), tag + " Icons rim")) return false;
        if (!in.place("44309", 0, at({130, axleY, z}, kOutRightPlusZ), tag + " Icons ZR tyre")) return false;
        if (!in.place("37195", 179, at({146, axleY, z}, kOutRight), tag + " 28-spoke BBS cover")) return false;
        if (!in.place("98138", c.trim, at({154, axleY, z}, kCapRight), tag + " center cap")) return false;
      } else {
        // Exposed 6-dual-spoke sport alloy face (-Z outward, e.g. Porsche 911 RS / Fox-Body)!
        if (!in.place("3705", 0, at({110, axleY, z}), tag + " 4L axle", true)) return false;
        if (!in.place("56145", c.rim, at({130, axleY, z}, kOutRight), tag + " Icons sport rim")) return false;
        if (!in.place("44309", 0, at({130, axleY, z}, kOutRight), tag + " Icons ZR tyre")) return false;
      }
      return true;
    });
    if (!axOk) return false;

    // Transverse 2x10 strut-tower cross-bridge locking left & right Technic axle hubs solidly together!
    uint32_t strut = 0;
    if (!need(mateWorld(outerHubR, {90, hubTopY, z - 10.0}, "3832", {90, 8, -10}, Rot::Deg0, c.structure,
                        tag + " strut bridge", true),
              strut))
      return false;
    if (isFront) {
      out.axleFront = strut;
      out.extraNames["strutF"] = strut;
    } else {
      out.axleRear = strut;
      out.extraNames["strutR"] = strut;
    }
  }

  for (size_t i = beforeWheels; i < b.pieces().size(); i++) {
    const Placed& p = b.pieces()[i];
    if (p.part == "3705.dat" || p.part == "56145.dat" || p.part == "44309.dat" || p.part == "37195.dat" ||
        p.part == "98138.dat") {
      out.wheels.push_back(static_cast<uint32_t>(i));
    }
  }
  return true;
}

}  // namespace

int glassColourForTint(std::string_view tint) {
  if (tint == "clear") return 47;
  if (tint == "blue") return 41;
  if (tint == "amber") return 46;
  return 40;  // smoke trans-black (default)
}

int headLensColourByName(std::string_view name) {
  if (name == "yellow") return 46;
  if (name == "blue") return 41;
  if (name == "red") return 36;
  return 47;  // trans-clear (default)
}

int tailLensColourByName(std::string_view name) {
  if (name == "afterburner" || name == "orange") return 57;
  if (name == "blue") return 41;
  if (name == "green") return 42;
  return 36;  // trans-red (default)
}

std::optional<Palette> paletteByName(std::string_view name) {
  Palette p;
  if (name == "rosso" || name == "red") {
    p.primary = 4; p.secondary = 0; p.accent = 14; p.trim = 0; p.interior = 19; p.rim = 71; p.glass = 40; return p;
  }
  if (name == "giallo" || name == "yellow") {
    p.primary = 14; p.secondary = 0; p.accent = 4; p.trim = 0; p.interior = 72; p.rim = 0; p.glass = 40; return p;
  }
  if (name == "midnight" || name == "dark_blue") {
    p.primary = 272; p.secondary = 15; p.accent = 15; p.trim = 0; p.interior = 19; p.rim = 71; p.glass = 40; return p;
  }
  if (name == "british_green" || name == "green") {
    p.primary = 288; p.secondary = 15; p.accent = 14; p.trim = 0; p.interior = 19; p.rim = 71; p.glass = 40; return p;
  }
  if (name == "rally_white" || name == "white") {
    p.primary = 15; p.secondary = 14; p.accent = 4; p.trim = 0; p.interior = 4; p.rim = 15; p.glass = 40; return p;
  }
  if (name == "stealth" || name == "grey") {
    p.primary = 72; p.secondary = 0; p.accent = 25; p.trim = 0; p.interior = 4; p.rim = 0; p.glass = 40; return p;
  }
  if (name == "papaya" || name == "orange") {
    p.primary = 25; p.secondary = 0; p.accent = 72; p.trim = 0; p.interior = 72; p.rim = 72; p.glass = 40; return p;
  }
  if (name == "bayside" || name == "blue") {
    p.primary = 1; p.secondary = 15; p.accent = 14; p.trim = 0; p.interior = 72; p.rim = 71; p.glass = 40; return p;
  }
  if (name == "overland" || name == "tan") {
    p.primary = 19; p.secondary = 0; p.accent = 25; p.trim = 0; p.interior = 70; p.rim = 72; p.glass = 40; return p;
  }
  if (name == "crimson" || name == "dark_red") {
    p.primary = 320; p.secondary = 0; p.accent = 71; p.trim = 0; p.interior = 19; p.rim = 71; p.glass = 40; return p;
  }
  // 8 new curated palettes (100% real-world LEGO legal!)
  if (name == "gulf") {
    p.primary = 1; p.secondary = 25; p.accent = 15; p.trim = 0; p.interior = 72; p.rim = 0; p.glass = 40; return p;
  }
  if (name == "police") {
    p.primary = 0; p.secondary = 15; p.accent = 4; p.trim = 0; p.interior = 72; p.rim = 71; p.glass = 40; return p;
  }
  if (name == "taxi") {
    p.primary = 14; p.secondary = 0; p.accent = 15; p.trim = 0; p.interior = 72; p.rim = 71; p.glass = 40; return p;
  }
  if (name == "martini") {
    p.primary = 15; p.secondary = 1; p.accent = 4; p.trim = 0; p.interior = 4; p.rim = 15; p.glass = 40; return p;
  }
  if (name == "acid_lime" || name == "lime") {
    p.primary = 27; p.secondary = 0; p.accent = 14; p.trim = 0; p.interior = 72; p.rim = 0; p.glass = 40; return p;
  }
  if (name == "silver_arrow" || name == "silver") {
    p.primary = 71; p.secondary = 0; p.accent = 4; p.trim = 0; p.interior = 4; p.rim = 72; p.glass = 40; return p;
  }
  if (name == "hot_rod" || name == "obsidian") {
    p.primary = 0; p.secondary = 4; p.accent = 14; p.trim = 0; p.interior = 4; p.rim = 71; p.glass = 40; return p;
  }
  if (name == "team_f1") {
    p.primary = 272; p.secondary = 4; p.accent = 14; p.trim = 0; p.interior = 4; p.rim = 0; p.glass = 40; return p;
  }
  return std::nullopt;
}

std::vector<std::string> availablePalettes() {
  return {
      "rosso",    "giallo",       "midnight",  "british_green", "rally_white", "stealth",
      "papaya",   "bayside",      "overland",  "crimson",       "gulf",        "police",
      "taxi",     "martini",      "acid_lime", "silver_arrow",  "hot_rod",     "team_f1",
  };
}

std::set<std::string> CarSpec::flags() const {
  std::set<std::string> f;
  f.insert("chassis_" + chassis);
  f.insert("wing_" + wing);
  f.insert("livery_" + livery);
  f.insert("hood_" + hoodMod);
  f.insert("roof_" + roofMod);
  f.insert("glass_" + glassTint);
  f.insert(drive);
  if (chassis == "parametric" || chassis == "icons_16w") {
    f.insert("wheel_" + chassisParams.wheelStyle);
    f.insert("axles_" + std::to_string(chassisParams.axles));
    f.insert("wb_" + std::to_string(chassisParams.wheelbaseStuds));
    if (chassisParams.wheelStyle == "hover") f.insert("hover");
  }
  if (livery == "stripe") f.insert("stripe");
  if (livery == "two_tone") f.insert("two_tone");
  if (wing != "none") f.insert("has_wing");
  if (hoodMod != "stock") f.insert("has_hood_mod");
  if (roofMod != "none") f.insert("has_roof_mod");
  if (mudguard == "35789") f.insert("guard_rounded");
  if (mudguard == "18974") f.insert("guard_classic");
  return f;
}

std::optional<CarSpec> CarSpec::presetByName(std::string_view name) {
  CarSpec s;
  if (name == "slice1") {
    s.palette = *paletteByName("rosso");
    s.front = "wedge_a"; s.cabin = "canopy_a"; s.rear = "deck_a";
    return s;
  }
  if (name == "supercar") {
    s.palette = *paletteByName("rosso");
    s.chassis = "speed_champ"; s.mudguard = "18974"; s.wheelFace = "18978a";
    s.front = "supercar_front"; s.cabin = "supercar_cabin"; s.rear = "supercar_rear";
    s.wing = "gt"; s.livery = "solid"; s.drive = "lhd";
    return s;
  }
  if (name == "gt_coupe" || name == "gt") {
    s.palette = *paletteByName("midnight");
    s.chassis = "speed_champ"; s.mudguard = "18974"; s.wheelFace = "18979a";
    s.front = "gt_front"; s.cabin = "gt_cabin"; s.rear = "gt_rear";
    s.wing = "ducktail"; s.livery = "stripe"; s.drive = "lhd";
    return s;
  }
  if (name == "jdm" || name == "street_coupe") {
    s.palette = *paletteByName("bayside");
    s.chassis = "speed_champ"; s.mudguard = "18974"; s.wheelFace = "29117b";
    s.front = "jdm_front"; s.cabin = "jdm_cabin"; s.rear = "jdm_rear";
    s.wing = "gt"; s.livery = "solid"; s.drive = "rhd";
    return s;
  }
  if (name == "rally") {
    s.palette = *paletteByName("rally_white");
    s.chassis = "speed_champ"; s.mudguard = "18974"; s.wheelFace = "18979b";
    s.front = "rally_front"; s.cabin = "rally_cabin"; s.rear = "rally_rear";
    s.wing = "rally"; s.livery = "two_tone"; s.drive = "lhd";
    return s;
  }
  if (name == "hypercar" || name == "speedster") {
    s.palette = *paletteByName("papaya");
    s.chassis = "speed_champ"; s.mudguard = "18974"; s.wheelFace = "18978b";
    s.front = "hypercar_front"; s.cabin = "hypercar_cabin"; s.rear = "hypercar_rear";
    s.wing = "gt"; s.livery = "two_tone"; s.drive = "lhd";
    return s;
  }
  if (name == "classic_muscle" || name == "muscle") {
    s.palette = *paletteByName("hot_rod");
    s.chassis = "speed_champ"; s.mudguard = "18974"; s.wheelFace = "29117a";
    s.front = "muscle_front"; s.cabin = "muscle_cabin"; s.rear = "muscle_rear";
    s.wing = "ducktail"; s.livery = "solid"; s.hoodMod = "blower"; s.drive = "lhd";
    return s;
  }
  if (name == "wedge_gt" || name == "wedge") {
    s.palette = *paletteByName("acid_lime");
    s.chassis = "speed_champ"; s.mudguard = "18974"; s.wheelFace = "18978a";
    s.front = "wedge_front"; s.cabin = "wedge_cabin"; s.rear = "wedge_rear";
    s.wing = "gt"; s.livery = "solid"; s.drive = "lhd";
    return s;
  }
  if (name == "wagon" || name == "estate" || name == "police") {
    s.palette = *paletteByName(name == "police" ? "police" : "silver_arrow");
    s.chassis = "speed_champ"; s.mudguard = "18974"; s.wheelFace = "18979a";
    s.front = "wagon_front"; s.cabin = "wagon_cabin"; s.rear = "wagon_rear";
    s.wing = "none"; s.livery = name == "police" ? "two_tone" : "solid";
    s.roofMod = name == "police" ? "police" : "none"; s.drive = "lhd";
    return s;
  }
  if (name == "formula_f1" || name == "f1") {
    s.palette = *paletteByName("team_f1");
    s.chassis = "formula_f1"; s.mudguard = ""; s.wheelFace = "";
    s.front = "f1_front"; s.cabin = "f1_cabin"; s.rear = "f1_rear";
    s.wing = "gt"; s.livery = "two_tone"; s.drive = "lhd";
    return s;
  }
  if (name == "hotrod" || name == "deuce") {
    s.palette = *paletteByName("crimson");
    s.chassis = "hotrod_drag"; s.mudguard = ""; s.wheelFace = "29117a";
    s.front = "hotrod_front"; s.cabin = "hotrod_cabin"; s.rear = "hotrod_rear";
    s.wing = "none"; s.livery = "solid"; s.drive = "lhd";
    return s;
  }
  if (name == "offroad" || name == "pickup") {
    s.palette = *paletteByName("overland");
    s.chassis = "offroad_4x4"; s.mudguard = "1846"; s.wheelFace = "";
    s.front = "offroad_front"; s.cabin = "offroad_cabin"; s.rear = "offroad_rear";
    s.wing = "none"; s.livery = "two_tone"; s.drive = "lhd";
    return s;
  }
  if (name == "camper_4x4" || name == "camper") {
    s.palette = *paletteByName("british_green");
    s.chassis = "offroad_4x4"; s.mudguard = "1846"; s.wheelFace = "";
    s.front = "offroad_front"; s.cabin = "offroad_cabin"; s.rear = "camper_rear";
    s.wing = "none"; s.livery = "two_tone"; s.drive = "lhd";
    return s;
  }
  if (name == "lmp_lemans" || name == "lemans") {
    s.palette = *paletteByName("gulf");
    s.chassis = "speed_champ"; s.mudguard = "18974"; s.wheelFace = "18978b";
    s.front = "lemans_front"; s.cabin = "lemans_cabin"; s.rear = "lemans_rear";
    s.wing = "gt"; s.livery = "stripe"; s.drive = "lhd";
    return s;
  }
  if (name == "truck_6x6" || name == "6x6") {
    s.palette = *paletteByName("stealth");
    s.chassis = "offroad_6x6"; s.mudguard = "1846"; s.wheelFace = "";
    s.front = "offroad_front"; s.cabin = "offroad_cabin"; s.rear = "truck6x6_rear";
    s.wing = "none"; s.livery = "two_tone"; s.drive = "lhd";
    return s;
  }
  if (name == "cyber_interceptor" || name == "batmobile" || name == "cyber") {
    s.palette = *paletteByName("hot_rod");
    s.palette.secondary = 72;
    s.palette.accent = 25;
    s.palette.rim = 0;
    s.palette.headLens = 57;  // sinister glowing amber-orange headlights
    s.palette.tailLens = 57;  // roaring trans-orange jet afterburner!
    s.chassis = "speed_champ"; s.mudguard = "18974"; s.wheelFace = "18978b";
    s.front = "cyber_front"; s.cabin = "cyber_cabin"; s.rear = "cyber_rear";
    s.wing = "gt"; s.livery = "solid"; s.drive = "lhd";
    return s;
  }
  if (name == "cyber_truck" || name == "cybertruck") {
    s.palette = *paletteByName("silver_arrow");
    s.palette.secondary = 0;
    s.palette.accent = 72;
    s.palette.rim = 0;
    s.chassis = "offroad_4x4"; s.mudguard = "1846"; s.wheelFace = "";
    s.front = "cybertruck_front"; s.cabin = "cybertruck_cabin"; s.rear = "cybertruck_rear";
    s.wing = "none"; s.livery = "two_tone"; s.drive = "lhd";
    return s;
  }
  if (name == "top_fuel" || name == "dragster") {
    s.palette = *paletteByName("giallo");
    s.palette.secondary = 4;
    s.palette.accent = 15;
    s.palette.rim = 71;
    s.chassis = "dragster_rail"; s.mudguard = ""; s.wheelFace = "18978a";
    s.front = "dragster_front"; s.cabin = "dragster_cabin"; s.rear = "dragster_rear";
    s.wing = "gt"; s.livery = "two_tone"; s.drive = "lhd";
    return s;
  }
  if (name == "hover_spinner" || name == "hover" || name == "spinner") {
    s.palette = *paletteByName("stealth");
    s.palette.primary = 72;
    s.palette.secondary = 0;
    s.palette.accent = 25;
    s.palette.interior = 4;
    s.palette.headLens = 41;  // glowing trans-light-blue anti-gravity repulsors & headlights!
    s.palette.tailLens = 57;  // plasma trans-orange rear thrusters!
    s.palette.glass = 41;
    s.glassTint = "blue";
    s.chassis = "parametric";
    s.chassisParams.wheelbaseStuds = 10;
    s.chassisParams.rideHeightPlates = 0;
    s.chassisParams.axles = 2;
    s.chassisParams.wheelStyle = "hover";
    s.mudguard = ""; s.wheelFace = "";
    s.front = "hover_front"; s.cabin = "hover_cabin"; s.rear = "hover_rear";
    s.wing = "none"; s.livery = "two_tone"; s.drive = "lhd";
    return s;
  }
  if (name == "baja_buggy" || name == "buggy" || name == "dakar") {
    s.palette = *paletteByName("papaya");
    s.palette.secondary = 0;
    s.palette.accent = 14;
    s.palette.interior = 72;
    s.palette.rim = 0;
    s.chassis = "parametric";
    s.chassisParams.wheelbaseStuds = 10;
    s.chassisParams.rideHeightPlates = 1;
    s.chassisParams.axles = 2;
    s.chassisParams.wheelStyle = "offroad";
    s.mudguard = ""; s.wheelFace = "";
    s.front = "baja_front"; s.cabin = "baja_cabin"; s.rear = "baja_rear";
    s.wing = "none"; s.livery = "two_tone"; s.drive = "lhd";
    return s;
  }
  if (name == "semi_rig" || name == "rig" || name == "semi") {
    s.palette = *paletteByName("rosso");
    s.palette.secondary = 15;
    s.palette.accent = 14;
    s.palette.interior = 19;
    s.palette.rim = 71;
    s.chassis = "offroad_6x6"; s.mudguard = "1846"; s.wheelFace = "";
    s.front = "rig_front"; s.cabin = "rig_cabin"; s.rear = "rig_rear";
    s.wing = "none"; s.livery = "two_tone"; s.drive = "lhd";
    return s;
  }
  // ─── 16-Wide LEGO Icons / Creator Expert (1:13 Collector Scale) Flagship Presets! ───
  if (name == "big_cossie" || name == "cossie" || name == "cosworth") {
    // Inspired by CHO-013 The Big Cossie (Ford Sierra RS500 Cosworth): Gloss Black, Red pinstripe & red-lipped BBS wheels,
    // red/light-grey striped sculpted racing interior, louver hood vents, and iconic RS500 bi-plane whale-tail wing!
    s.palette = *paletteByName("hot_rod");
    s.palette.primary = 0;       // Gloss Black body
    s.palette.secondary = 71;    // Light Bluish Grey contrast interior stripes & mirrors
    s.palette.accent = 4;        // Iconic Cossie Rosso Red side pinstripe!
    s.palette.trim = 0;          // Black aero & grilles
    s.palette.interior = 4;      // Sculpted Red & Grey racing seats & dash!
    s.palette.rim = 4;           // Red-lipped 56145 rim behind 179 Flat Silver 37195 28-spoke BBS mesh!
    s.palette.glass = 47;
    s.chassis = "icons_16w";
    s.chassisParams.wheelbaseStuds = 22;
    s.chassisParams.rideHeightPlates = 1;
    s.chassisParams.wheelStyle = "icons_bbs";
    s.mudguard = ""; s.wheelFace = "";
    s.front = "icons_cossie_front"; s.cabin = "icons_cossie_cabin"; s.rear = "icons_cossie_rear";
    s.wing = "whaletail"; s.livery = "solid"; s.drive = "rhd";
    return s;
  }
  return std::nullopt;
}

std::vector<std::string> CarSpec::availablePresets() {
  return {
      "big_cossie",
      "supercar",      "gt_coupe",  "jdm",        "rally",      "hypercar",          "classic_muscle",
      "wedge_gt",      "wagon",     "police",     "lmp_lemans", "cyber_interceptor", "formula_f1",
      "hotrod",        "top_fuel",  "offroad",    "camper_4x4", "truck_6x6",         "cyber_truck",
      "hover_spinner", "baja_buggy","semi_rig",   "slice1",
  };
}

CarSpec CarSpec::synthesize(uint32_t seed, std::string_view theme) {
  std::mt19937 rng(seed);
  auto pick = [&](const std::vector<std::string>& v) -> std::string { return v[rng() % v.size()]; };

  static const std::vector<std::string> kScFronts = {
      "supercar_front", "gt_front", "jdm_front", "rally_front", "hypercar_front",
      "muscle_front",   "wedge_front", "wagon_front", "lemans_front", "cyber_front",
  };
  static const std::vector<std::string> kScCabins = {
      "supercar_cabin", "gt_cabin", "jdm_cabin", "rally_cabin", "hypercar_cabin",
      "muscle_cabin",   "wedge_cabin", "wagon_cabin", "lemans_cabin", "cyber_cabin",
  };
  static const std::vector<std::string> kScRears = {
      "supercar_rear", "gt_rear", "jdm_rear", "rally_rear", "hypercar_rear",
      "muscle_rear",   "wedge_rear", "wagon_rear", "lemans_rear", "cyber_rear",
  };
  static const std::vector<std::string> kWheels = {"18978a", "18978b", "18979a", "18979b", "29117a", "29117b"};
  static const std::vector<std::string> kWings = {"gt", "ducktail", "rally", "none"};
  static const std::vector<std::string> kLiveries = {"solid", "stripe", "two_tone"};
  const auto pals = availablePalettes();

  CarSpec s;
  if (theme == "icons" || theme == "collector") {
    s.chassis = "icons_16w";
    s.chassisParams.wheelbaseStuds = 22;
    s.chassisParams.rideHeightPlates = 1;
    s.chassisParams.wheelStyle = (rng() % 2 == 0) ? "icons_bbs" : "icons_sport";
    s.mudguard = ""; s.wheelFace = "";
    s.front = "icons_cossie_front";
    s.cabin = "icons_cossie_cabin";
    s.rear = "icons_cossie_rear";
    s.wing = pick({"whaletail", "ducktail", "gt", "none"});
    s.livery = pick({"solid", "stripe"});
    s.drive = (rng() % 3 == 0) ? "rhd" : "lhd";
    s.palette = *paletteByName(pick({"hot_rod", "rosso", "giallo", "bayside", "rally_white", "british_green", "midnight", "stealth"}));
    return s;
  }
  if (theme == "formula") {
    s = *presetByName("formula_f1");
    s.palette = *paletteByName(pick({"team_f1", "rosso", "papaya", "gulf", "silver_arrow", "acid_lime", "martini"}));
    return s;
  }
  if (theme == "concept" || theme == "crazy") {
    const uint32_t k = rng() % 6;
    if (k == 0) {
      s = *presetByName("cyber_interceptor");
      s.hoodMod = pick({"stock", "blower", "twin_turbo"});
      s.roofMod = pick({"none", "scifi_array"});
      return s;
    }
    if (k == 1) {
      s = *presetByName("top_fuel");
      s.palette = *paletteByName(pick({"giallo", "rosso", "acid_lime", "papaya", "gulf", "hot_rod"}));
      return s;
    }
    if (k == 2) {
      s = *presetByName("cyber_truck");
      s.palette = *paletteByName(pick({"silver_arrow", "stealth", "hot_rod", "acid_lime", "overland"}));
      s.roofMod = pick({"none", "scifi_array", "police", "rack"});
      return s;
    }
    if (k == 3) {
      s = *presetByName("hover_spinner");
      s.palette = *paletteByName(pick({"stealth", "hot_rod", "midnight", "silver_arrow", "papaya"}));
      s.palette.headLens = (rng() % 2 == 0) ? 41 : 57;
      s.palette.tailLens = (rng() % 2 == 0) ? 57 : 41;
      s.palette.glass = 41;
      s.glassTint = "blue";
      return s;
    }
    if (k == 4) {
      s = *presetByName("baja_buggy");
      s.palette = *paletteByName(pick({"papaya", "acid_lime", "giallo", "rosso", "gulf"}));
      return s;
    }
    s = *presetByName("truck_6x6");
    s.hoodMod = pick({"blower", "twin_turbo"});
    s.roofMod = pick({"scifi_array", "police", "none"});
    return s;
  }
  if (theme == "utility" || theme == "offroad") {
    const uint32_t k = rng() % 6;
    const char* pickName = k == 0 ? "offroad" : (k == 1 ? "camper_4x4" : (k == 2 ? "truck_6x6" : (k == 3 ? "cyber_truck" : (k == 4 ? "baja_buggy" : "semi_rig"))));
    s = *presetByName(pickName);
    s.palette = *paletteByName(pick({"overland", "british_green", "rosso", "bayside", "stealth", "rally_white", "silver_arrow", "papaya"}));
    s.livery = pick({"two_tone", "solid"});
    s.drive = rng() % 3 == 0 ? "rhd" : "lhd";
    return s;
  }
  if (theme == "pursuit") {
    const bool isPolice = (rng() % 2 == 0);
    s.chassis = "speed_champ"; s.mudguard = "18974";
    s.front = pick({"gt_front", "muscle_front", "wagon_front", "rally_front"});
    s.cabin = pick({"gt_cabin", "muscle_cabin", "wagon_cabin", "rally_cabin"});
    s.rear = pick({"gt_rear", "muscle_rear", "wagon_rear", "rally_rear"});
    s.wheelFace = pick({"18979a", "18979b", "29117a"});
    s.wing = isPolice ? pick({"ducktail", "none"}) : "none";
    s.livery = isPolice ? "two_tone" : "solid";
    s.palette = *paletteByName(isPolice ? "police" : "taxi");
    s.roofMod = isPolice ? "police" : "taxi";
    return s;
  }
  if (theme == "classic") {
    if (rng() % 3 == 0) {
      s = *presetByName("hotrod");
      s.palette = *paletteByName(pick({"crimson", "hot_rod", "rosso", "midnight", "british_green", "giallo"}));
      return s;
    }
    s.chassis = "speed_champ"; s.mudguard = "18974";
    s.front = pick({"muscle_front", "gt_front", "wedge_front", "jdm_front"});
    s.cabin = pick({"muscle_cabin", "gt_cabin", "wedge_cabin", "jdm_cabin"});
    s.rear = pick({"muscle_rear", "gt_rear", "wedge_rear", "jdm_rear"});
    s.wheelFace = pick({"29117a", "18979a", "29117b"});
    s.wing = pick({"ducktail", "none", "gt"});
    s.hoodMod = rng() % 2 == 0 ? "blower" : "scoops";
    s.livery = pick({"solid", "stripe"});
    s.palette = *paletteByName(pick({"hot_rod", "crimson", "midnight", "british_green", "giallo", "rosso", "gulf"}));
    return s;
  }
  if (theme == "race") {
    if (rng() % 4 == 0) return synthesize(seed + 17, "formula");
    s.chassis = "speed_champ"; s.mudguard = "18974";
    s.front = pick({"supercar_front", "hypercar_front", "wedge_front", "rally_front", "jdm_front"});
    s.cabin = pick({"supercar_cabin", "hypercar_cabin", "wedge_cabin", "jdm_cabin"});
    s.rear = pick({"supercar_rear", "hypercar_rear", "wedge_rear", "jdm_rear"});
    s.wheelFace = pick({"18978a", "18978b", "29117b"});
    s.wing = pick({"gt", "rally"});
    s.livery = pick({"stripe", "two_tone"});
    s.palette = *paletteByName(pick({"rosso", "papaya", "gulf", "martini", "acid_lime", "giallo", "team_f1", "silver_arrow"}));
    return s;
  }

  // "any" or "street": roll across all 7 chassis with curated aesthetics!
  const uint32_t roll = rng() % 12;
  if (roll == 0) return synthesize(seed + 1, "formula");
  if (roll == 1) return synthesize(seed + 2, "utility");
  if (roll == 2) return synthesize(seed + 3, "concept");
  if (roll == 3) {
    s = *presetByName("hotrod");
    s.palette = *paletteByName(pick({"crimson", "hot_rod", "rosso", "giallo", "bayside", "acid_lime"}));
    return s;
  }
  s.chassis = "speed_champ";
  s.mudguard = "18974";
  s.front = pick(kScFronts);
  s.cabin = pick(kScCabins);
  s.rear = pick(kScRears);
  s.wheelFace = pick(kWheels);
  s.wing = pick(kWings);
  s.livery = pick(kLiveries);
  s.drive = (rng() % 3 == 0) ? "rhd" : "lhd";
  s.hoodMod = (rng() % 4 == 0) ? pick({"blower", "scoops", "twin_turbo"}) : "stock";
  if (rng() % 5 == 0) s.roofMod = pick({"police", "taxi", "rack", "scifi_array"});
  s.palette = *paletteByName(pick(pals));
  return s;
}

CarSpec CarSpec::fromJson(std::string_view json) {
  const nlohmann::json j = nlohmann::json::parse(json);
  CarSpec s;
  if (j.contains("preset") && j["preset"].is_string()) {
    if (auto p = presetByName(j["preset"].get<std::string>())) s = *p;
  }
  if (j.contains("palette")) {
    if (j["palette"].is_string()) {
      if (auto p = paletteByName(j["palette"].get<std::string>())) s.palette = *p;
    } else if (j["palette"].is_object()) {
      const auto& p = j["palette"];
      auto getc = [&](const char* k, int& dst) {
        if (p.contains(k) && p[k].is_number_integer()) dst = p[k].get<int>();
      };
      getc("primary", s.palette.primary);
      getc("secondary", s.palette.secondary);
      getc("accent", s.palette.accent);
      getc("trim", s.palette.trim);
      getc("structure", s.palette.structure);
      getc("interior", s.palette.interior);
      getc("headLens", s.palette.headLens);
      getc("tailLens", s.palette.tailLens);
      getc("amberLens", s.palette.amberLens);
      getc("glass", s.palette.glass);
      getc("rim", s.palette.rim);
      getc("chrome", s.palette.chrome);
      getc("engine", s.palette.engine);
    }
  }
  auto gets = [&](const char* k, std::string& dst) {
    if (j.contains(k) && j[k].is_string()) dst = j[k].get<std::string>();
  };
  gets("chassis", s.chassis);
  if (j.contains("chassisParams") && j["chassisParams"].is_object()) {
    const auto& cp = j["chassisParams"];
    if (cp.contains("wheelbaseStuds") && cp["wheelbaseStuds"].is_number_integer())
      s.chassisParams.wheelbaseStuds = cp["wheelbaseStuds"].get<int>();
    if (cp.contains("rideHeightPlates") && cp["rideHeightPlates"].is_number_integer())
      s.chassisParams.rideHeightPlates = cp["rideHeightPlates"].get<int>();
    if (cp.contains("axles") && cp["axles"].is_number_integer())
      s.chassisParams.axles = cp["axles"].get<int>();
    if (cp.contains("wheelStyle") && cp["wheelStyle"].is_string())
      s.chassisParams.wheelStyle = cp["wheelStyle"].get<std::string>();
  }
  gets("mudguard", s.mudguard);
  gets("wheelFace", s.wheelFace);
  gets("front", s.front);
  gets("cabin", s.cabin);
  gets("rear", s.rear);
  gets("wing", s.wing);
  gets("livery", s.livery);
  gets("drive", s.drive);
  gets("hoodMod", s.hoodMod);
  gets("roofMod", s.roofMod);
  gets("glassTint", s.glassTint);
  if (j.contains("glassTint") && j["glassTint"].is_string() &&
      !(j.contains("palette") && j["palette"].is_object() && j["palette"].contains("glass"))) {
    s.palette.glass = glassColourForTint(s.glassTint);
  }
  if (j.contains("addons") && j["addons"].is_array()) {
    s.addons.clear();
    for (const auto& a : j["addons"])
      if (a.is_string()) s.addons.push_back(a.get<std::string>());
  }
  if (j.contains("recipeFiles") && j["recipeFiles"].is_array()) {
    s.recipeFiles.clear();
    for (const auto& r : j["recipeFiles"])
      if (r.is_string()) s.recipeFiles.push_back(r.get<std::string>());
  }
  gets("inlineRecipe", s.inlineRecipe);
  if (j.contains("checkOverlaps") && j["checkOverlaps"].is_boolean()) s.checkOverlaps = j["checkOverlaps"].get<bool>();
  if (j.contains("checkColours") && j["checkColours"].is_boolean()) s.checkColours = j["checkColours"].get<bool>();
  return s;
}

std::string CarSpec::toJson() const {
  nlohmann::json j;
  j["chassis"] = chassis;
  if (chassis == "parametric" || chassis == "icons_16w") {
    j["chassisParams"] = {
        {"wheelbaseStuds", chassisParams.wheelbaseStuds},
        {"rideHeightPlates", chassisParams.rideHeightPlates},
        {"axles", chassisParams.axles},
        {"wheelStyle", chassisParams.wheelStyle},
    };
  }
  j["mudguard"] = mudguard;
  j["wheelFace"] = wheelFace;
  j["front"] = front;
  j["cabin"] = cabin;
  j["rear"] = rear;
  j["wing"] = wing;
  j["livery"] = livery;
  j["drive"] = drive;
  j["hoodMod"] = hoodMod;
  j["roofMod"] = roofMod;
  j["glassTint"] = glassTint;
  if (!addons.empty()) j["addons"] = addons;
  if (!recipeFiles.empty()) j["recipeFiles"] = recipeFiles;
  if (!inlineRecipe.empty()) j["inlineRecipe"] = inlineRecipe;
  j["palette"] = {
      {"primary", palette.primary},     {"secondary", palette.secondary}, {"accent", palette.accent},
      {"trim", palette.trim},           {"structure", palette.structure}, {"interior", palette.interior},
      {"headLens", palette.headLens},   {"tailLens", palette.tailLens},   {"amberLens", palette.amberLens},
      {"glass", palette.glass},         {"rim", palette.rim},             {"chrome", palette.chrome},
      {"engine", palette.engine},
  };
  return j.dump(2);
}

bool buildSpine(Builder& b, const CarSpec& spec, Spine& out) {
  if (spec.chassis == "freeform") return true;
  if (spec.chassis == "icons_16w") return buildIcons16wSpine(b, spec, out);
  if (spec.chassis == "parametric") return buildParametricSpine(b, spec, out);
  if (spec.chassis == "offroad_4x4") return buildOffroad4x4Spine(b, spec, out);
  if (spec.chassis == "offroad_6x6") return buildOffroad6x6Spine(b, spec, out);
  if (spec.chassis == "formula_f1") return buildFormulaF1Spine(b, spec, out);
  if (spec.chassis == "hotrod_drag") return buildHotrodDragSpine(b, spec, out);
  if (spec.chassis == "dragster_rail") return buildDragsterRailSpine(b, spec, out);
  return buildSpeedChampSpine(b, spec, out);
}

}  // namespace bm::gen::car8
