#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <nlohmann/json.hpp>
#include <random>
#include <sstream>
#include "bm/gen/car8/adopt.h"
#include "bm/gen/car8/colour.h"
#include "bm/gen/car8/export.h"
#include "bm/gen/car8/gates.h"
#include "bm/gen/car8/keepout.h"
#include "bm/gen/car8/look.h"
#include "bm/gen/car8/recipe.h"
#include "bm/gen/car8/spine.h"
#include "bm/io.h"
#include "commands.h"

namespace bm::cli {
namespace fs = std::filesystem;

namespace {
int check(const Args& args, gen::car8::Env& env) {
  bool bad = false;
  const std::string allowPath = option(args, "--allow", (env.repo / "native" / "data" / "car8" / "allow.json").string(), bad);
  if (bad) return kUsage;
  const gen::car8::Allow allow = gen::car8::loadAllowFile(allowPath, flag(args, "--real"));
  const Model model = io::load(fs::path(std::string(args[1])), env.library, &env.cache);
  gen::car8::CheckOptions options;
  options.certify = !flag(args, "--no-certify");
  options.realSet = flag(args, "--real");
  if (flag(args, "--keepouts")) options.keepOuts = gen::car8::wheelKeepOuts(model, env);
  const gen::car8::Report report = gen::car8::check(model, env, allow, options);
  std::printf("pieces     %zu\n%s", model.pieces().size(),
              gen::car8::format(report, model, static_cast<size_t>(std::atoi(option(args, "--faults", "20", bad).c_str()))).c_str());
  return report.pass() ? 0 : kFailure;
}

int list(const Args& args, gen::car8::Env& env) {
  bool bad = false;
  const fs::path modules = option(args, "--modules", (env.repo / "native" / "data" / "car8" / "modules").string(), bad);
  if (bad) return kUsage;
  std::printf("presets:  ");
  for (const auto& p : gen::car8::CarSpec::availablePresets()) std::printf(" %s", p.c_str());
  std::printf("\npalettes: ");
  for (const auto& p : gen::car8::availablePalettes()) std::printf(" %s", p.c_str());
  std::printf("\nchassis:   speed_champ icons_16w offroad_4x4 offroad_6x6 formula_f1 hotrod_drag dragster_rail parametric freeform\n"
              "param:     --wheelbase 8..24 --lift 0..3 --axles 2|3|4 --wheel-style street|slick|offroad|staggered|hover|tracked|quad_tracks|icons_bbs|icons_sport\n"
              "wings:     gt ducktail rally whaletail none\n"
              "liveries:  solid stripe two_tone\n"
              "hood mods: stock blower scoops twin_turbo\n"
              "roof mods: none police taxi rack scifi_array baja_lights\n"
              "glass:     smoke clear blue amber\n"
              "lights:    --head-lens clear|yellow|blue|red  --tail-lens red|afterburner|blue|green\n"
              "drive:     lhd rhd\n"
              "modules:\n");
  if (fs::exists(modules)) {
    std::vector<std::string> names;
    for (const auto& entry : fs::directory_iterator(modules))
      if (entry.path().extension() == ".car8") names.push_back(entry.path().stem().string());
    std::sort(names.begin(), names.end());
    for (const auto& n : names) std::printf("  %s\n", n.c_str());
  }
  const fs::path addonsDir = modules.parent_path() / "addons";
  if (fs::exists(addonsDir)) {
    std::printf("addons:\n");
    std::vector<std::string> names;
    for (const auto& entry : fs::directory_iterator(addonsDir))
      if (entry.path().extension() == ".car8") names.push_back(entry.path().stem().string());
    std::sort(names.begin(), names.end());
    for (const auto& n : names) std::printf("  %s\n", n.c_str());
  }
  return 0;
}

int schema(const Args& args, gen::car8::Env& env) {
  bool bad = false;
  const fs::path modules = option(args, "--modules", (env.repo / "native" / "data" / "car8" / "modules").string(), bad);
  if (bad) return kUsage;
  nlohmann::json j;
  j["engine"] = "BrickMotion Car8 Non-Rigid Vehicle Builder";
  j["coordinateFrame"] = {
      {"up", "-Y"}, {"front", "-Z"}, {"right", "+X"}, {"studPitchLDU", 20}, {"plateHeightLDU", 8}, {"brickHeightLDU", 24},
  };
  j["presets"] = gen::car8::CarSpec::availablePresets();
  j["palettes"] = gen::car8::availablePalettes();
  j["chassis"] = {
      {"speed_champ", {{"anchors", {"base", "axleF", "axleR", "guardFL", "guardFR", "guardRL", "guardRR"}}, {"wheelbaseLDU", 200}}},
      {"icons_16w", {{"anchors", {"base", "floorF1", "floorR1", "noseAnchor", "tailAnchor", "sillL", "sillR", "sillExtFL", "sillExtFR", "sillExtRL", "sillExtRR", "strutF", "strutR", "axleF", "axleR"}}, {"widthStuds", 16}, {"wheelbaseStuds", {20, 22, 24}}, {"rideHeightPlates", {0, 1}}, {"wheelStyles", {"icons_bbs", "icons_sport"}}}},
      {"offroad_4x4", {{"anchors", {"base", "railL", "railR", "deckF", "deckR", "axleF", "axleR"}}, {"wheelbaseLDU", 200}}},
      {"offroad_6x6", {{"anchors", {"base", "railL", "railR", "deckF", "deckR", "deckR2", "railExtL", "railExtR", "axleF", "axleMid", "axleR"}}, {"wheelbaseLDU", 280}}},
      {"formula_f1", {{"anchors", {"base", "keelF", "keelR", "axleF", "axleR"}}, {"wheelbaseLDU", 240}}},
      {"hotrod_drag", {{"anchors", {"base", "rail", "deckF", "deckR", "axleF", "axleR"}}, {"wheelbaseLDU", 220}}},
      {"dragster_rail", {{"anchors", {"base", "rail", "railFront", "railUnder", "deckR", "axleF", "axleR"}}, {"wheelbaseLDU", 320}}},
      {"parametric", {{"anchors", {"base", "railL", "railR", "deckF", "deckR", "axleF", "axleR"}}, {"wheelbaseStuds", {8, 10, 12, 14, 16}}, {"rideHeightPlates", {0, 1, 2, 3}}, {"axles", {2, 3, 4}}, {"wheelStyles", {"street", "slick", "offroad", "staggered", "hover", "tracked", "quad_tracks"}}}},
      {"freeform", {{"anchors", nlohmann::json::array()}, {"note", "Empty canvas: start with `name = root PART x y z r0 COLOUR` in inlineRecipe or recipeFiles!"}}},
  };
  j["colourSlots"] = {"primary", "secondary", "accent", "trim", "structure", "interior", "headlens", "taillens", "amber", "glass", "rim", "chrome", "engine"};
  j["dslVerbs"] = {
      "group <name>",
      "alias <socket> = <piece>",
      "<name> = root <part> <x> <y> <z> <rot> <colour>",
      "<name> = mate <onto> [@]<x> <y> <z> <part> <mx> <my> <mz> <rot> <colour>",
      "<name> = place <part> <x> <y> <z> <rot> <colour>",
      "mirror { ... }",
      "asymmetric { ... }",
      "if <flag | !flag | has name | a && b | a || b> { ... } else { ... }",
  };
  std::vector<std::string> modNames, addonNames;
  if (fs::exists(modules)) {
    for (const auto& e : fs::directory_iterator(modules))
      if (e.path().extension() == ".car8") modNames.push_back(e.path().stem().string());
    std::sort(modNames.begin(), modNames.end());
  }
  const fs::path addonsDir = modules.parent_path() / "addons";
  if (fs::exists(addonsDir)) {
    for (const auto& e : fs::directory_iterator(addonsDir))
      if (e.path().extension() == ".car8") addonNames.push_back(e.path().stem().string());
    std::sort(addonNames.begin(), addonNames.end());
  }
  j["modules"] = modNames;
  j["addons"] = addonNames;
  std::printf("%s\n", j.dump(2).c_str());
  return 0;
}

int build(const Args& args, gen::car8::Env& env) {
  bool bad = false;
  const std::string out = option(args, "--out", "", bad);
  const fs::path modules = option(args, "--modules", (env.repo / "native" / "data" / "car8" / "modules").string(), bad);
  const std::string specPath = option(args, "--spec", "", bad);
  const std::string presetName = option(args, "--preset", "", bad);
  const std::string paletteName = option(args, "--palette", "", bad);
  const std::string xmlOut = option(args, "--bricklink", "", bad);
  if (bad || out.empty()) return kUsage;

  const auto started = std::chrono::steady_clock::now();
  gen::car8::CarSpec spec;
  if (!specPath.empty()) {
    std::ifstream in(specPath);
    if (!in) {
      std::fprintf(stderr, "bm: cannot read spec %s\n", specPath.c_str());
      return kFailure;
    }
    std::stringstream ss;
    ss << in.rdbuf();
    spec = gen::car8::CarSpec::fromJson(ss.str());
  }
  if (!presetName.empty()) {
    const auto p = gen::car8::CarSpec::presetByName(presetName);
    if (!p) {
      std::fprintf(stderr, "bm: unknown preset '%s'\n", presetName.c_str());
      return kFailure;
    }
    spec = *p;
  }
  if (!paletteName.empty()) {
    const auto p = gen::car8::paletteByName(paletteName);
    if (!p) {
      std::fprintf(stderr, "bm: unknown palette '%s'\n", paletteName.c_str());
      return kFailure;
    }
    spec.palette = *p;
  }
  spec.chassis = option(args, "--chassis", spec.chassis, bad);
  if (const std::string wb = option(args, "--wheelbase", "", bad); !wb.empty())
    spec.chassisParams.wheelbaseStuds = std::atoi(wb.c_str());
  if (const std::string lift = option(args, "--lift", "", bad); !lift.empty())
    spec.chassisParams.rideHeightPlates = std::atoi(lift.c_str());
  if (const std::string ax = option(args, "--axles", "", bad); !ax.empty())
    spec.chassisParams.axles = std::atoi(ax.c_str());
  if (const std::string ws = option(args, "--wheel-style", "", bad); !ws.empty())
    spec.chassisParams.wheelStyle = ws;
  if (const std::string ad = option(args, "--addon", "", bad); !ad.empty())
    spec.addons.push_back(ad);
  if (const std::string rf = option(args, "--recipe", "", bad); !rf.empty())
    spec.recipeFiles.push_back(rf);
  spec.mudguard = option(args, "--mudguard", spec.mudguard, bad);
  spec.wheelFace = option(args, "--wheel", spec.wheelFace, bad);
  spec.front = option(args, "--front", spec.front, bad);
  spec.cabin = option(args, "--cabin", spec.cabin, bad);
  spec.rear = option(args, "--rear", spec.rear, bad);
  spec.wing = option(args, "--wing", spec.wing, bad);
  spec.livery = option(args, "--livery", spec.livery, bad);
  spec.drive = option(args, "--drive", spec.drive, bad);
  spec.hoodMod = option(args, "--hood", spec.hoodMod, bad);
  spec.roofMod = option(args, "--roof", spec.roofMod, bad);
  const std::string glassOpt = option(args, "--glass", "", bad);
  if (!glassOpt.empty()) {
    spec.glassTint = glassOpt;
    spec.palette.glass = gen::car8::glassColourForTint(glassOpt);
  }
  if (const std::string hl = option(args, "--head-lens", "", bad); !hl.empty()) {
    spec.palette.headLens = gen::car8::headLensColourByName(hl);
  }
  if (const std::string tl = option(args, "--tail-lens", "", bad); !tl.empty()) {
    spec.palette.tailLens = gen::car8::tailLensColourByName(tl);
  }
  const std::string synthSeed = option(args, "--seed", "", bad);
  if (!synthSeed.empty()) {
    const std::string theme = option(args, "--theme", "any", bad);
    spec = gen::car8::CarSpec::synthesize(static_cast<uint32_t>(std::strtoul(synthSeed.c_str(), nullptr, 10)), theme);
  }
  if (flag(args, "--no-overlap-check")) spec.checkOverlaps = false;
  if (flag(args, "--check-colours")) spec.checkColours = true;

  gen::car8::Builder b(env);
  gen::car8::ColourTable colours;
  if (spec.checkColours) {
    colours = gen::car8::ColourTable::loadFile(env.repo / "native" / "data" / "car8" / "colours.json");
    if (!colours.empty()) b.setColourTable(&colours, true);
  }

  gen::car8::Spine spine;
  std::string error;
  const bool mpd = fs::path(out).extension() == ".mpd";
  const auto write = [&] {
    if (mpd)
      std::ofstream(out) << b.mpd(fs::path(out).filename().string());
    else
      std::ofstream(out) << "0 Car8 " << spec.front << " / " << spec.cabin << " / " << spec.rear << "\n0 Name: " << fs::path(out).filename().string() << "\n" << b.ldr();
  };
  if (!gen::car8::buildCar(b, spec, modules, spine, error)) {
    std::fprintf(stderr, "bm: %s\n", error.c_str());
    write();  // what was built so far, to look at
    return kFailure;
  }
  const double buildMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - started).count();
  write();
  if (!xmlOut.empty()) {
    std::ofstream(xmlOut) << gen::car8::writeBrickLinkXml(b);
  }
  const auto bom = gen::car8::billOfMaterials(b);
  std::printf("built      %zu pieces (%zu unique lots), %zu mates in %.0f ms -> %s\n", b.pieces().size(), bom.size(),
              b.edges().size(), buildMs, out.c_str());
  const gen::car8::Allow allow = gen::car8::loadAllowFile(env.repo / "native" / "data" / "car8" / "allow.json");
  const Model model = io::load(fs::path(out), env.library, &env.cache);
  gen::car8::CheckOptions options;
  options.certify = flag(args, "--certify");
  if (!flag(args, "--no-keepouts")) options.keepOuts = gen::car8::wheelKeepOuts(model, env);
  const gen::car8::Report report = gen::car8::check(model, env, allow, options);
  std::printf("%s", gen::car8::format(report, model, static_cast<size_t>(std::atoi(option(args, "--faults", "20", bad).c_str()))).c_str());
  return report.pass() ? 0 : kFailure;
}

int fuzz(const Args& args, gen::car8::Env& env) {
  bool bad = false;
  const int count = std::atoi(option(args, "--count", "20", bad).c_str());
  const unsigned seed = static_cast<unsigned>(std::atoi(option(args, "--seed", "42", bad).c_str()));
  const fs::path modules = option(args, "--modules", (env.repo / "native" / "data" / "car8" / "modules").string(), bad);
  if (bad || count <= 0) return kUsage;

  const auto allow = gen::car8::loadAllowFile(env.repo / "native" / "data" / "car8" / "allow.json");
  const auto colours = gen::car8::ColourTable::loadFile(env.repo / "native" / "data" / "car8" / "colours.json");
  int passed = 0;
  for (int i = 0; i < count; i++) {
    gen::car8::CarSpec spec;
    if (i < static_cast<int>(gen::car8::CarSpec::availablePresets().size())) {
      spec = *gen::car8::CarSpec::presetByName(gen::car8::CarSpec::availablePresets()[static_cast<size_t>(i)]);
    } else {
      spec = gen::car8::CarSpec::synthesize(seed + static_cast<uint32_t>(i), "any");
    }
    gen::car8::Builder b(env);
    if (!colours.empty()) b.setColourTable(&colours, false);
    gen::car8::Spine spine;
    std::string err;
    if (!gen::car8::buildCar(b, spec, modules, spine, err)) {
      std::printf("[%d] BUILD FAIL (%s/%s/%s wing=%s): %s\n", i, spec.front.c_str(), spec.cabin.c_str(), spec.rear.c_str(), spec.wing.c_str(), err.c_str());
      continue;
    }
    const fs::path tmp = fs::temp_directory_path() / ("car8_fuzz_" + std::to_string(i) + ".ldr");
    std::ofstream(tmp) << b.ldr();
    const Model m = io::load(tmp, env.library, &env.cache);
    gen::car8::CheckOptions opts;
    opts.certify = false;
    opts.keepOuts = gen::car8::wheelKeepOuts(m, env);
    const auto rep = gen::car8::check(m, env, allow, opts);
    if (rep.pass()) {
      passed++;
    } else {
      std::printf("[%d] GATE FAIL (%s/%s/%s wing=%s):\n%s", i, spec.front.c_str(), spec.cabin.c_str(), spec.rear.c_str(), spec.wing.c_str(),
                  gen::car8::format(rep, m, 5).c_str());
    }
  }
  std::printf("fuzz       %d / %d passed (%.1f%%)\n", passed, count, 100.0 * passed / count);
  return passed == count ? 0 : kFailure;
}

int adopt(const Args& args, gen::car8::Env& env) {
  bool bad = false;
  const std::string out = option(args, "--out", "", bad);
  if (bad || out.empty()) return kUsage;
  const Model model = io::load(fs::path(std::string(args[1])), env.library, &env.cache);
  const auto& pieces = model.pieces();
  size_t root = pieces.size();
  for (size_t i = 0; i < pieces.size() && root == pieces.size(); i++)
    if (pieces[i].part == "65634.dat") root = i;
  if (root == pieces.size()) {
    std::fprintf(stderr, "bm: no 65634 car base to start from\n");
    return kFailure;
  }
  gen::car8::Builder b(env);
  gen::car8::AdoptOptions options;
  options.clash = flag(args, "--clash");
  options.reseat = flag(args, "--reseat");
  options.first = static_cast<size_t>(std::atol(option(args, "--first", "0", bad).c_str()));
  if (const std::string runs = option(args, "--donors", "", bad); !runs.empty()) {
    std::vector<std::pair<size_t, int>> starts;
    for (size_t at = 0; at < runs.size();) {
      size_t end = runs.find(',', at);
      if (end == std::string::npos) end = runs.size();
      const std::string run = runs.substr(at, end - at);
      const size_t colon = run.find(':');
      if (colon == std::string::npos) return kUsage;
      starts.emplace_back(static_cast<size_t>(std::atol(run.substr(0, colon).c_str())), std::atoi(run.substr(colon + 1).c_str()));
      at = end + 1;
    }
    options.donor.assign(model.pieces().size(), 0);
    for (size_t k = 0; k < starts.size(); k++)
      for (size_t i = starts[k].first; i < (k + 1 < starts.size() ? starts[k + 1].first : options.donor.size()) && i < options.donor.size(); i++) options.donor[i] = starts[k].second;
  }
  const gen::car8::Adopted adopted = gen::car8::adopt(b, env, model, root, options);
  const std::vector<size_t>& order = adopted.order;
  std::ofstream f(out);
  f << "# Adopted from " << fs::path(std::string(args[1])).filename().string() << ": " << order.size() - 1 << " of " << pieces.size() - 1
    << " pieces past the base, each placed only where it mates what came before.\ngroup adopted\n";
  char buf[512];
  for (size_t k = 1; k < order.size(); k++) {
    const Piece& p = pieces[order[k]];
    const Xform world = adopted.moved.count(order[k]) ? adopted.moved.at(order[k]) : p.world;
    const auto& r = world.r.m;
    std::snprintf(buf, sizeof buf, "p%zu = place %s %g %g %g [ %g %g %g %g %g %g %g %g %g ] %d\n", order[k], p.part.substr(0, p.part.size() - 4).c_str(), world.t.x, world.t.y,
                  world.t.z, r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], p.color);
    f << buf;
  }
  std::printf("adopted    %zu of %zu pieces -> %s\n", order.size(), pieces.size(), out.c_str());
  for (const auto& [i, w] : adopted.moved) {
    const Vec3 d = w.t - pieces[i].world.t;
    std::printf("  reseated %s by %g %g %g\n", pieces[i].part.c_str(), d.x, d.y, d.z);
  }
  const std::string mpd = option(args, "--mpd", "", bad);
  if (!mpd.empty()) std::ofstream(mpd) << b.mpd(fs::path(mpd).filename().string());
  if (const std::string edges = option(args, "--edges", "", bad); !edges.empty()) {
    std::ofstream e(edges);
    e << "a\tb\tpartA\tpartB\tx\ty\tz\tax\tay\taz\tgenderA\n";
    for (const gen::car8::Edge& g : b.edges()) {
      const connect::Connector c = b.connector(g.a, g.ca);
      const auto& pa = b.pieces()[g.a];
      const auto& pb = b.pieces()[g.b];
      e << pa.label << '\t' << pb.label << '\t' << pa.part << '\t' << pb.part << '\t' << c.start.x << '\t' << c.start.y << '\t' << c.start.z << '\t' << c.axis.x << '\t' << c.axis.y << '\t' << c.axis.z << '\t'
        << (c.gender == connect::Gender::Male ? 'M' : 'F') << '\n';
    }
  }
  for (const auto& [i, why] : adopted.left) std::printf("  left     %s at %.0f %.0f %.0f: %s\n", pieces[i].part.c_str(), pieces[i].world.t.x, pieces[i].world.t.y, pieces[i].world.t.z, why.c_str());
  for (const auto& [i, why] : adopted.dropped) std::printf("  dropped  %s at %.0f %.0f %.0f: %s\n", pieces[i].part.c_str(), pieces[i].world.t.x, pieces[i].world.t.y, pieces[i].world.t.z, why.c_str());
  return adopted.left.empty() ? 0 : kFailure;
}

int maps(const Args& args, gen::car8::Env& env) {
  bool bad = false;
  const std::string out = option(args, "--out", "", bad);
  if (bad || out.empty()) return kUsage;
  const Model model = io::load(fs::path(std::string(args[1])), env.library, &env.cache);
  const gen::car8::SurfaceMaps m = gen::car8::surfaceMaps(model, env.cache);
  std::ofstream f(out, std::ios::binary);
  f.write("BMMAP1", 6);
  const auto put = [&](const auto& v) { f.write(reinterpret_cast<const char*>(&v), sizeof v); };
  for (double v : {m.cell, m.lo.x, m.lo.y, m.lo.z}) put(v);
  for (int32_t v : {m.nx, m.ny, m.nz}) put(v);
  for (const auto* v : {&m.top, &m.right, &m.left}) f.write(reinterpret_cast<const char*>(v->data()), static_cast<std::streamsize>(v->size() * sizeof(float)));
  for (const auto* v : {&m.topColour, &m.rightColour, &m.leftColour})
    for (int c : *v) put(static_cast<int32_t>(c));
  std::printf("maps       %zu pieces -> %s\n", model.pieces().size(), out.c_str());
  return 0;
}
}  // namespace

int cmdCar8(const Args& args) {
  const bool isCheck = args.size() >= 2 && args[0] == "check";
  const bool isBuild = !args.empty() && args[0] == "build";
  const bool isAdopt = args.size() >= 2 && args[0] == "adopt";
  const bool isMaps = args.size() >= 2 && args[0] == "maps";
  const bool isList = !args.empty() && args[0] == "list";
  const bool isSchema = !args.empty() && args[0] == "schema";
  const bool isFuzz = !args.empty() && args[0] == "fuzz";
  if (!isCheck && !isBuild && !isAdopt && !isMaps && !isList && !isSchema && !isFuzz) {
    std::fprintf(stderr,
                 "usage: bm car8 list [--modules <dir>]\n"
                 "       bm car8 schema [--modules <dir>]\n"
                 "       bm car8 check <file> [--allow <allow.json>] [--keepouts] [--no-certify] [--real] [--faults N]\n"
                 "       bm car8 build --out <car.ldr|car.mpd> [--preset P] [--palette C] [--spec file.json]\n"
                 "                     [--chassis id] [--wheelbase N] [--lift N] [--axles N] [--wheel-style S]\n"
                 "                     [--mudguard id] [--wheel id] [--front M] [--cabin M] [--rear M]\n"
                 "                     [--wing gt|ducktail|rally|none] [--livery solid|stripe|two_tone] [--drive lhd|rhd]\n"
                 "                     [--hood M] [--roof M] [--addon M] [--recipe F] [--glass G] [--head-lens C] [--tail-lens C]\n"
                 "                     [--bricklink parts.xml] [--check-colours] [--no-keepouts] [--certify] [--modules <dir>]\n"
                 "       bm car8 fuzz [--count N] [--seed S] [--modules <dir>]\n"
                 "       bm car8 adopt <reference.ldr> --out <recipe.car8> [--mpd <rebuilt.mpd>] [--edges <mates.tsv>] [--reseat] [--clash] [--first N] [--donors i:car,...]\n"
                 "       bm car8 maps <car> --out <maps.bin>\n");
    return kUsage;
  }
  const std::string ldraw = defaultLDrawDir();
  if (ldraw.empty()) {
    std::fprintf(stderr, "bm: no LDraw library found; set BM_LDRAW_DIR\n");
    return kFailure;
  }
  try {
    gen::car8::Env env{fs::path(ldraw)};
    if (isCheck) return check(args, env);
    if (isBuild) return build(args, env);
    if (isAdopt) return adopt(args, env);
    if (isMaps) return maps(args, env);
    if (isList) return list(args, env);
    if (isSchema) return schema(args, env);
    return fuzz(args, env);
  } catch (const std::exception& e) {
    std::fprintf(stderr, "bm: %s\n", e.what());
    return kFailure;
  }
}

}  // namespace bm::cli
