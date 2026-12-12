// `bm forge serve`: persistent C++20 stateful LEGO assembly, physics & verification server over JSON-RPC stdio.
// Loads LDraw, LDCad Shadow, Studio connectors, colour legality table, and mirror catalog ONCE in RAM, then
// executes transactional checkpoint/rollback, exact mesh collision checking, connector queries, mirrorX batches,
// full physical gate verification, and multi-submodel MPD / BrickLink XML export in milliseconds.
#include "commands.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <memory>
#include <nlohmann/json.hpp>
#include <set>
#include <sstream>
#include <string>
#include <vector>
#include "bm/gen/car8/builder.h"
#include "bm/gen/car8/colour.h"
#include "bm/gen/car8/export.h"
#include "bm/gen/car8/gates.h"
#include "bm/gen/car8/keepout.h"
#include "bm/gen/car8/recipe.h"
#include "bm/gen/car8/spine.h"
#include "bm/gen/forge/car_sdf.h"
#include "bm/gen/forge/sdf_diagnostics.h"
#include "bm/gen/forge/sdf_solver.h"
#include "bm/io.h"
#include "bm/model.h"

namespace bm::cli {
namespace {
namespace fs = std::filesystem;
namespace car8 = bm::gen::car8;
using json = nlohmann::json;

int resolveSlotColour(const json& v, const car8::Palette& p, bool& ok, bool& hidden) {
  hidden = false;
  if (v.is_number_integer()) return v.get<int>();
  if (!v.is_string()) {
    ok = false;
    return 16;
  }
  const std::string s = v.get<std::string>();
  hidden = (s == "structure");
  static const std::map<std::string, int car8::Palette::*> kSlots = {
      {"primary", &car8::Palette::primary},     {"secondary", &car8::Palette::secondary},
      {"accent", &car8::Palette::accent},       {"trim", &car8::Palette::trim},
      {"structure", &car8::Palette::structure}, {"interior", &car8::Palette::interior},
      {"headlens", &car8::Palette::headLens},   {"taillens", &car8::Palette::tailLens},
      {"amber", &car8::Palette::amberLens},     {"amberlens", &car8::Palette::amberLens},
      {"glass", &car8::Palette::glass},         {"rim", &car8::Palette::rim},
      {"chrome", &car8::Palette::chrome},       {"engine", &car8::Palette::engine},
  };
  if (auto it = kSlots.find(s); it != kSlots.end()) return p.*(it->second);
  try {
    size_t used = 0;
    const int n = std::stoi(s, &used);
    if (used == s.size()) return n;
  } catch (...) {
  }
  ok = false;
  return 16;
}

bool parseVec3(const json& v, Vec3& out) {
  if (!v.is_array() || v.size() != 3) return false;
  for (size_t i = 0; i < 3; i++)
    if (!v[i].is_number()) return false;
  out = {v[0].get<double>(), v[1].get<double>(), v[2].get<double>()};
  return true;
}

bool parseMat3(const json& v, Mat3& out) {
  if (v.is_null()) {
    out = car8::turnY(0);
    return true;
  }
  if (v.is_string()) {
    const std::string s = v.get<std::string>();
    if (s == "r0") { out = car8::turnY(0); return true; }
    if (s == "r1") { out = car8::turnY(1); return true; }
    if (s == "r2") { out = car8::turnY(2); return true; }
    if (s == "r3") { out = car8::turnY(3); return true; }
    return false;
  }
  if (v.is_number_integer()) {
    out = car8::turnY(v.get<int>());
    return true;
  }
  if (v.is_array() && v.size() == 9) {
    for (size_t i = 0; i < 9; i++) {
      if (!v[i].is_number()) return false;
      out.m[i] = v[i].get<double>();
    }
    return true;
  }
  return false;
}

json vecJson(const Vec3& v) { return json::array({v.x, v.y, v.z}); }

json matJson(const Mat3& r) {
  return json::array({r.m[0], r.m[1], r.m[2], r.m[3], r.m[4], r.m[5], r.m[6], r.m[7], r.m[8]});
}

std::string barePart(std::string_view part) {
  std::string s(part);
  if (s.size() > 4 && s.compare(s.size() - 4, 4, ".dat") == 0) s.resize(s.size() - 4);
  return s;
}

std::string formatMpdFiltered(const car8::Builder& b, const std::string& name, const std::set<std::string>& hideGroups) {
  if (hideGroups.empty()) return b.mpd(name);
  const auto& pieces = b.pieces();
  std::vector<std::string> order;
  std::map<std::string, std::vector<size_t>> byGroup;
  for (size_t i = 0; i < pieces.size(); i++) {
    const std::string& g = pieces[i].group;
    if (hideGroups.count(g)) continue;
    if (!byGroup.count(g)) order.push_back(g);
    byGroup[g].push_back(i);
  }
  std::ostringstream out;
  out << "0 FILE " << name << ".ldr\n";
  out << "0 Name: " << name << ".ldr\n";
  for (const std::string& g : order) {
    out << "1 16 0 0 0 1 0 0 0 1 0 0 0 1 " << g << ".ldr\n";
  }
  out << "0 NOFILE\n";
  for (const std::string& g : order) {
    out << "0 FILE " << g << ".ldr\n";
    out << "0 Name: " << g << ".ldr\n";
    for (size_t i : byGroup[g]) {
      const auto& p = pieces[i];
      char buf[512];
      std::snprintf(buf, sizeof buf, "1 %d %.4f %.4f %.4f %.6f %.6f %.6f %.6f %.6f %.6f %.6f %.6f %.6f %s\n",
                    p.colour, p.world.t.x, p.world.t.y, p.world.t.z,
                    p.world.r.m[0], p.world.r.m[1], p.world.r.m[2],
                    p.world.r.m[3], p.world.r.m[4], p.world.r.m[5],
                    p.world.r.m[6], p.world.r.m[7], p.world.r.m[8], p.part.c_str());
      out << buf;
    }
    out << "0 NOFILE\n";
  }
  return out.str();
}

struct ForgeSession {
  car8::Env env;
  car8::ColourTable colours;
  car8::Allow allow;
  std::unique_ptr<car8::Builder> builder;
  car8::Palette palette;
  std::map<std::string, uint32_t> names;
  std::map<int, std::pair<std::unique_ptr<car8::Builder>, std::map<std::string, uint32_t>>> snapshots;
  std::vector<car8::KeepOut> extraKeepOuts;
  std::unique_ptr<bm::gen::forge::SdfSculptLibrary> sdfLib;
  std::unique_ptr<bm::gen::forge::CarSdf> carSdf;
  int nextSnapId = 1;
  bool strictColours = true;

  explicit ForgeSession(const fs::path& ldrawDir)
      : env(ldrawDir),
        colours(car8::ColourTable::loadFile(env.repo / "native" / "data" / "car8" / "colours.json")),
        allow(car8::loadAllowFile(env.repo / "native" / "data" / "car8" / "allow.json")),
        builder(std::make_unique<car8::Builder>(env)) {
    builder->setCheckOverlaps(true);
    builder->setColourTable(&colours, true);
  }

  void applyPalette(const json& pjson) {
    if (pjson.is_string()) {
      if (auto p = car8::paletteByName(pjson.get<std::string>())) palette = *p;
    } else if (pjson.is_object()) {
      auto setc = [&](const char* k, int& dst) {
        if (pjson.contains(k) && pjson[k].is_number_integer()) dst = pjson[k].get<int>();
      };
      setc("primary", palette.primary);
      setc("secondary", palette.secondary);
      setc("accent", palette.accent);
      setc("trim", palette.trim);
      setc("structure", palette.structure);
      setc("interior", palette.interior);
      setc("headLens", palette.headLens);
      setc("headlens", palette.headLens);
      setc("tailLens", palette.tailLens);
      setc("taillens", palette.tailLens);
      setc("amberLens", palette.amberLens);
      setc("amber", palette.amberLens);
      setc("glass", palette.glass);
      setc("rim", palette.rim);
      setc("chrome", palette.chrome);
      setc("engine", palette.engine);
    }
  }

  bool resolveOnto(const json& req, uint32_t& outId, std::string& err) const {
    if (req.contains("onto_id") && req["onto_id"].is_number_unsigned()) {
      outId = req["onto_id"].get<uint32_t>();
      if (outId >= builder->pieces().size()) {
        err = "onto_id out of range";
        return false;
      }
      return true;
    }
    if (req.contains("onto") && req["onto"].is_number_unsigned()) {
      outId = req["onto"].get<uint32_t>();
      if (outId >= builder->pieces().size()) {
        err = "onto id out of range";
        return false;
      }
      return true;
    }
    if (req.contains("onto") && req["onto"].is_string()) {
      const std::string key = req["onto"].get<std::string>();
      auto it = names.find(key);
      if (it == names.end()) {
        err = "unknown piece name '" + key + "'";
        return false;
      }
      outId = it->second;
      return true;
    }
    err = "missing onto / onto_id";
    return false;
  }

  bool execSingleOp(car8::Builder& b, const json& op, uint32_t& placedId, std::string& placedName, std::string& err) {
    const std::string kind = op.value("op", op.value("cmd", ""));
    if (op.contains("group") && op["group"].is_string()) b.group(op["group"].get<std::string>());
    if (op.contains("asymmetric") && op["asymmetric"].is_boolean()) b.setAsymmetric(op["asymmetric"].get<bool>());

    if (kind == "group") {
      placedId = UINT32_MAX;
      return true;
    }

    const std::string part = op.value("part", "");
    if (part.empty()) {
      err = "missing part";
      return false;
    }
    bool colOk = true, slotHidden = false;
    const int colour = op.contains("colour") ? resolveSlotColour(op["colour"], palette, colOk, slotHidden)
                     : (op.contains("color") ? resolveSlotColour(op["color"], palette, colOk, slotHidden) : palette.primary);
    if (!colOk) {
      err = "bad colour";
      return false;
    }
    const bool hidden = op.value("hidden", slotHidden);
    const std::string label = op.value("label", op.value("name", part));
    placedName = op.value("name", "");

    Mat3 rot = car8::turnY(0);
    if (op.contains("rot") && !parseMat3(op["rot"], rot)) {
      err = "bad rot";
      return false;
    }

    if (kind == "root") {
      Vec3 t{};
      if (op.contains("pos") && !parseVec3(op["pos"], t)) {
        err = "bad pos";
        return false;
      }
      const std::string grp = op.value("group", b.currentGroup());
      placedId = b.root(part, colour, {rot, t}, grp, label);
      return true;
    }

    if (kind == "place") {
      Vec3 t{};
      if (!op.contains("pos") || !parseVec3(op["pos"], t)) {
        err = "bad pos";
        return false;
      }
      auto pid = b.place(part, colour, {rot, t}, label, hidden);
      if (!pid) {
        err = b.error();
        return false;
      }
      placedId = *pid;
      return true;
    }

    if (kind == "mate") {
      uint32_t ontoId = 0;
      if (!resolveOnto(op, ontoId, err)) return false;
      Vec3 ontoAt{}, mine{};
      if (!op.contains("at") || !parseVec3(op["at"], ontoAt) || !op.contains("mine") || !parseVec3(op["mine"], mine)) {
        err = "bad at or mine vec3";
        return false;
      }
      if (op.value("car_space", false)) {
        ontoAt = b.pieces()[ontoId].world.inverse().apply(ontoAt);
      }
      auto pid = b.mate({ontoId, ontoAt}, part, mine, rot, colour, label, hidden);
      if (!pid) {
        err = b.error();
        return false;
      }
      placedId = *pid;
      return true;
    }

    err = "unknown op '" + kind + "'";
    return false;
  }

  json handle(const json& req) {
    const std::string cmd = req.value("cmd", "");

    if (cmd == "ping" || cmd == "info") {
      return {
          {"ok", true},
          {"engine", "BrickMotion Forge Server"},
          {"repo", env.repo.string()},
          {"colours_parts", colours.legal.size()},
          {"pieces", builder->pieces().size()},
          {"snapshots", snapshots.size()},
      };
    }

    if (cmd == "reset") {
      builder = std::make_unique<car8::Builder>(env);
      const bool checkOv = req.value("check_overlaps", true);
      strictColours = req.value("check_colours", true);
      builder->setCheckOverlaps(checkOv);
      builder->setColourTable(&colours, strictColours);
      names.clear();
      snapshots.clear();
      extraKeepOuts.clear();
      nextSnapId = 1;
      palette = car8::Palette{};
      if (req.contains("palette")) applyPalette(req["palette"]);
      return {{"ok", true}, {"pieces", 0}};
    }

    if (cmd == "set_options") {
      if (req.contains("check_overlaps") && req["check_overlaps"].is_boolean())
        builder->setCheckOverlaps(req["check_overlaps"].get<bool>());
      if (req.contains("check_colours") && req["check_colours"].is_boolean()) {
        strictColours = req["check_colours"].get<bool>();
        builder->setColourTable(&colours, strictColours);
      }
      if (req.contains("asymmetric") && req["asymmetric"].is_boolean())
        builder->setAsymmetric(req["asymmetric"].get<bool>());
      if (req.contains("group") && req["group"].is_string()) builder->group(req["group"].get<std::string>());
      if (req.contains("palette")) applyPalette(req["palette"]);
      return {{"ok", true}};
    }

    if (cmd == "checkpoint") {
      const int id = nextSnapId++;
      snapshots.emplace(id, std::make_pair(std::make_unique<car8::Builder>(*builder), names));
      return {{"ok", true}, {"snap_id", id}, {"pieces", builder->pieces().size()}};
    }

    if (cmd == "rollback") {
      const int id = req.value("snap_id", -1);
      auto it = snapshots.find(id);
      if (it == snapshots.end()) return {{"ok", false}, {"error", "unknown snap_id"}};
      builder = std::make_unique<car8::Builder>(*it->second.first);
      names = it->second.second;
      if (req.value("drop_newer", true)) {
        for (auto jt = snapshots.begin(); jt != snapshots.end();) {
          if (jt->first > id) jt = snapshots.erase(jt);
          else ++jt;
        }
      }
      return {{"ok", true}, {"pieces", builder->pieces().size()}};
    }

    if (cmd == "root" || cmd == "place" || cmd == "mate") {
      const bool dryRun = req.value("dry_run", false);
      std::unique_ptr<car8::Builder> trial;
      if (dryRun) trial = std::make_unique<car8::Builder>(*builder);
      car8::Builder& target = dryRun ? *trial : *builder;
      json op = req;
      op["op"] = cmd;
      uint32_t pid = UINT32_MAX;
      std::string pname, err;
      if (!execSingleOp(target, op, pid, pname, err)) {
        return {{"ok", false}, {"error", err}};
      }
      if (!dryRun && !pname.empty() && pid != UINT32_MAX) names[pname] = pid;
      const auto& p = target.pieces()[pid];
      return {
          {"ok", true},
          {"dry_run", dryRun},
          {"id", pid},
          {"part", p.part},
          {"colour", p.colour},
          {"group", p.group},
          {"pos", vecJson(p.world.t)},
          {"rot", matJson(p.world.r)},
      };
    }

    if (cmd == "batch") {
      if (!req.contains("ops") || !req["ops"].is_array()) return {{"ok", false}, {"error", "missing ops array"}};
      const bool doMirror = req.value("mirror_x", false);
      const bool atomic = req.value("atomic", true);
      auto saved = std::make_unique<car8::Builder>(*builder);
      auto savedNames = names;
      std::vector<uint32_t> ids;
      std::vector<std::pair<std::string, uint32_t>> batchNamed;
      std::map<uint32_t, uint32_t> mirrorCopies;
      std::string err;
      int failIdx = -1;

      auto runOps = [&](car8::Builder& b) -> bool {
        int idx = 0;
        for (const auto& op : req["ops"]) {
          uint32_t pid = UINT32_MAX;
          std::string pname;
          if (!execSingleOp(b, op, pid, pname, err)) {
            failIdx = idx;
            return false;
          }
          if (pid != UINT32_MAX) {
            ids.push_back(pid);
            if (!pname.empty()) {
              names[pname] = pid;
              batchNamed.push_back({pname, pid});
            }
          }
          idx++;
        }
        return true;
      };

      bool ok = false;
      if (doMirror) {
        ok = builder->mirrorX(runOps, &mirrorCopies);
        if (!ok && err.empty()) err = builder->error();
      } else {
        ok = runOps(*builder);
      }

      if (!ok) {
        if (atomic) {
          builder = std::move(saved);
          names = std::move(savedNames);
        }
        return {{"ok", false}, {"failed_index", failIdx}, {"error", err}};
      }

      json mirroredMap = json::object();
      for (const auto& [nm, pid] : batchNamed) {
        if (mirrorCopies.count(pid)) {
          names[nm + "'"] = mirrorCopies[pid];
          mirroredMap[nm + "'"] = mirrorCopies[pid];
        }
      }
      json mirrorIdMap = json::object();
      for (const auto& [src, dst] : mirrorCopies) mirrorIdMap[std::to_string(src)] = dst;
      return {{"ok", true}, {"ids", ids}, {"mirrored_ids", mirrorIdMap}, {"mirrored_names", mirroredMap}, {"pieces", builder->pieces().size()}};
    }

    if (cmd == "add_keepout") {
      car8::KeepOut k;
      k.name = req.value("name", "custom_keepout");
      const std::string kind = req.value("kind", "box");
      k.kind = (kind == "cylinder") ? car8::KeepOut::Cylinder : car8::KeepOut::Box;
      if (!parseVec3(req["a"], k.a) || !parseVec3(req["b"], k.b)) return {{"ok", false}, {"error", "bad a/b"}};
      k.radius = req.value("radius", 0.0);
      if (req.contains("exempt") && req["exempt"].is_array()) {
        for (const auto& e : req["exempt"])
          if (e.is_number_unsigned()) k.exempt.push_back(e.get<uint32_t>());
      }
      extraKeepOuts.push_back(std::move(k));
      return {{"ok", true}, {"count", extraKeepOuts.size()}};
    }

    if (cmd == "part_info") {
      const std::string raw = req.value("part", "");
      if (raw.empty()) return {{"ok", false}, {"error", "missing part"}};
      const std::string bare = barePart(raw);
      const std::string dat = bare + ".dat";
      json conns = json::array();
      if (const auto list = env.db.get(dat)) {
        for (const auto& c : *list) {
          conns.push_back({
              {"at", vecJson(c.start)},
              {"axis", vecJson(c.axis)},
              {"gender", c.gender == connect::Gender::Male ? "M" : "F"},
              {"kind", c.kind == connect::SnapKind::Cyl ? "cyl" : (c.kind == connect::SnapKind::Finger ? "finger" : "generic")},
              {"radius", c.radius},
              {"length", c.length},
              {"group", c.group},
          });
        }
      }
      // Compute mesh bounding box directly from LDraw PartCache!
      json bbox = nullptr;
      if (const auto mesh = env.cache.get(dat); mesh && !mesh->positions.empty()) {
        double minX = 1e18, maxX = -1e18, minY = 1e18, maxY = -1e18, minZ = 1e18, maxZ = -1e18;
        const auto& pos = mesh->positions;
        for (size_t i = 0; i + 2 < pos.size(); i += 3) {
          minX = std::min(minX, static_cast<double>(pos[i]));
          maxX = std::max(maxX, static_cast<double>(pos[i]));
          minY = std::min(minY, static_cast<double>(pos[i + 1]));
          maxY = std::max(maxY, static_cast<double>(pos[i + 1]));
          minZ = std::min(minZ, static_cast<double>(pos[i + 2]));
          maxZ = std::max(maxZ, static_cast<double>(pos[i + 2]));
        }
        bbox = {minX, maxX, minY, maxY, minZ, maxZ};
      }
      json legalCols = json::array();
      if (const auto* s = colours.coloursFor(bare)) {
        for (int c : *s) legalCols.push_back(c);
      }
      const auto& cat = builder->catalog();
      std::string twin = cat.mirror.count(dat) ? barePart(cat.mirror.at(dat)) : bare;
      std::string plane = cat.plane.count(dat) ? cat.plane.at(dat) : "x";
      return {
          {"ok", true},
          {"part", bare},
          {"bbox", bbox},
          {"connectors", conns},
          {"legal_colours", legalCols},
          {"mirror_twin", twin},
          {"mirror_plane", plane},
      };
    }

    if (cmd == "free_ports") {
      const std::string grpFilter = req.value("group", "");
      const int pieceFilter = req.value("piece_id", -1);
      const bool hasMaleFilter = req.contains("male") && req["male"].is_boolean();
      const bool wantMale = req.value("male", true);
      const bool hasBbox = req.contains("bbox") && req["bbox"].is_array() && req["bbox"].size() == 6;
      double bminX = -1e18, bmaxX = 1e18, bminY = -1e18, bmaxY = 1e18, bminZ = -1e18, bmaxZ = 1e18;
      if (hasBbox) {
        bminX = req["bbox"][0].get<double>(); bmaxX = req["bbox"][1].get<double>();
        bminY = req["bbox"][2].get<double>(); bmaxY = req["bbox"][3].get<double>();
        bminZ = req["bbox"][4].get<double>(); bmaxZ = req["bbox"][5].get<double>();
      }
      Vec3 wantNormal{};
      const bool hasNormal = req.contains("normal") && parseVec3(req["normal"], wantNormal);
      if (hasNormal && length(wantNormal) > 0) wantNormal = normalized(wantNormal);
      const size_t limit = req.value("limit", static_cast<size_t>(256));

      json out = json::array();
      const auto& pcs = builder->pieces();
      for (const auto& fp : builder->freePorts()) {
        if (pieceFilter >= 0 && static_cast<int>(fp.piece) != pieceFilter) continue;
        if (!grpFilter.empty() && pcs[fp.piece].group != grpFilter) continue;
        if (hasMaleFilter && fp.male != wantMale) continue;
        if (hasBbox && (fp.start.x < bminX || fp.start.x > bmaxX || fp.start.y < bminY || fp.start.y > bmaxY ||
                        fp.start.z < bminZ || fp.start.z > bmaxZ))
          continue;
        if (hasNormal && dot(normalized(fp.axis), wantNormal) < 0.9) continue;
        out.push_back({
            {"piece", fp.piece},
            {"part", barePart(pcs[fp.piece].part)},
            {"group", pcs[fp.piece].group},
            {"label", pcs[fp.piece].label},
            {"local", vecJson(fp.local)},
            {"start", vecJson(fp.start)},
            {"axis", vecJson(fp.axis)},
            {"male", fp.male},
            {"length", fp.length},
        });
        if (out.size() >= limit) break;
      }
      return {{"ok", true}, {"ports", out}, {"count", out.size()}};
    }

    if (cmd == "pieces") {
      const std::string grpFilter = req.value("group", "");
      json arr = json::array();
      const auto& pcs = builder->pieces();
      for (uint32_t i = 0; i < pcs.size(); i++) {
        const auto& p = pcs[i];
        if (!grpFilter.empty() && p.group != grpFilter) continue;
        arr.push_back({
            {"id", i},
            {"part", barePart(p.part)},
            {"colour", p.colour},
            {"group", p.group},
            {"label", p.label},
            {"pos", vecJson(p.world.t)},
            {"rot", matJson(p.world.r)},
            {"mates", builder->mates(i)},
        });
      }
      return {{"ok", true}, {"pieces", arr}, {"count", arr.size()}};
    }

    if (cmd == "load_recipe") {
      const std::string text = req.value("text", "");
      const std::string file = req.value("file", "inline.car8");
      std::set<std::string> flags;
      if (req.contains("flags") && req["flags"].is_array()) {
        for (const auto& f : req["flags"])
          if (f.is_string()) flags.insert(f.get<std::string>());
      }
      const auto res = car8::runRecipe(*builder, text, file, palette, names, flags);
      if (!res.ok) return {{"ok", false}, {"error", res.error}};
      return {{"ok", true}, {"placed", res.placed}, {"pieces", builder->pieces().size()}};
    }

    if (cmd == "verify") {
      if (builder->pieces().empty()) return {{"ok", false}, {"error", "assembly is empty"}};
      const auto t0 = std::chrono::steady_clock::now();
      const fs::path tmp = fs::temp_directory_path() / "bm_forge_verify.ldr";
      {
        std::ofstream f(tmp);
        f << builder->ldr();
      }
      const Model model = io::load(tmp, env.library, &env.cache);
      car8::CheckOptions opts;
      opts.certify = req.value("certify", false);
      opts.realSet = req.value("real_set", false);
      if (req.value("keepouts", true)) {
        opts.keepOuts = car8::wheelKeepOuts(model, env);
      }
      for (const auto& k : extraKeepOuts) opts.keepOuts.push_back(k);

      const car8::Report rep = car8::check(model, env, allow, opts);
      const car8::VisualMetrics vis = car8::measureVisuals(*builder, env);
      const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - t0).count();

      const auto& pcs = builder->pieces();
      json gatesJson = json::object();
      json allFaults = json::array();
      for (const auto& g : rep.gates) {
        gatesJson[g.gate] = {
            {"pass", g.pass},
            {"hard", g.hard},
            {"faults", g.faults.size()},
            {"suppressed", g.suppressed},
            {"summary", g.summary},
        };
        for (const auto& f : g.faults) {
          json fPieces = json::array();
          std::set<std::string> groups;
          for (uint32_t pi : f.pieces) {
            if (pi < pcs.size()) {
              groups.insert(pcs[pi].group);
              fPieces.push_back({{"id", pi}, {"part", barePart(pcs[pi].part)}, {"group", pcs[pi].group}, {"label", pcs[pi].label}});
            }
          }
          allFaults.push_back({
              {"gate", f.gate},
              {"at", vecJson(f.at)},
              {"message", f.what},
              {"groups", std::vector<std::string>(groups.begin(), groups.end())},
              {"pieces", fPieces},
          });
        }
      }
      return {
          {"ok", true},
          {"pass", rep.pass()},
          {"elapsed_ms", ms},
          {"pieces", vis.pieces},
          {"unique_lots", vis.uniqueLots},
          {"exposed_top_studs", vis.exposedTopStuds},
          {"bbox_ldu", {{"width", vis.widthLdu}, {"length", vis.lengthLdu}, {"height", vis.heightLdu}}},
          {"gates", gatesJson},
          {"faults", allFaults},
      };
    }

    if (cmd == "sdf_sculpt") {
      if (!sdfLib) sdfLib = std::make_unique<bm::gen::forge::SdfSculptLibrary>(env, &colours);
      bm::gen::forge::SdfVolume vol;
      if (req.contains("sdf") && req["sdf"].is_array() && req.contains("dims") && req["dims"].is_array() &&
          req["dims"].size() == 3) {
        vol.nx = req["dims"][0].get<int>();
        vol.ny = req["dims"][1].get<int>();
        vol.nz = req["dims"][2].get<int>();
        if (req.contains("origin")) parseVec3(req["origin"], vol.origin);
        if (req.contains("step")) parseVec3(req["step"], vol.step);
        const size_t n = static_cast<size_t>(vol.nx) * vol.ny * vol.nz;
        vol.sdf.resize(n);
        const auto& arr = req["sdf"];
        for (size_t i = 0; i < std::min(n, arr.size()); ++i) vol.sdf[i] = arr[i].get<float>();
        vol.zone.assign(n, 0);
        if (req.contains("zone") && req["zone"].is_array()) {
          const auto& za = req["zone"];
          for (size_t i = 0; i < std::min(n, za.size()); ++i) vol.zone[i] = static_cast<uint8_t>(za[i].get<int>());
        }
      } else if (req.contains("vertices") && req.contains("faces")) {
        std::vector<Vec3> verts;
        for (const auto& v : req["vertices"]) {
          if (v.is_array() && v.size() >= 3)
            verts.push_back({v[0].get<double>(), v[1].get<double>(), v[2].get<double>()});
        }
        std::vector<std::array<int, 3>> faces;
        for (const auto& f : req["faces"]) {
          if (f.is_array() && f.size() >= 3)
            faces.push_back({f[0].get<int>(), f[1].get<int>(), f[2].get<int>()});
        }
        Vec3 step{10.0, 4.0, 10.0};
        if (req.contains("step")) parseVec3(req["step"], step);
        vol = bm::gen::forge::buildSdfFromMesh(verts, faces, step);
      } else {
        return {{"ok", false}, {"error", "sdf_sculpt requires either (dims, origin, step, sdf) or (vertices, faces)"}};
      }

      bm::gen::forge::SdfSculptOptions opts;
      opts.mirrorX = req.value("mirror_x", true);
      opts.allowSnotFlanks = req.value("allow_snot", true);
      opts.allowInverted = req.value("allow_inverted", true);
      opts.commitToBuilder = req.value("commit", true);
      opts.maxProtrusionLdu = req.value("max_protrusion", 5.5);
      opts.shellBandLdu = req.value("shell_band", 14.0);
      opts.primaryColour = req.value("primary", palette.primary);
      opts.secondaryColour = req.value("secondary", palette.secondary);
      opts.accentColour = req.value("accent", palette.accent);
      opts.trimColour = req.value("trim", palette.trim);
      opts.glassColour = req.value("glass", palette.glass);
      opts.group = req.value("group", std::string("sdf_skin"));

      std::vector<bm::gen::forge::SculptedPiece> plan;
      const auto st = sdfLib->sculpt(vol, *builder, opts, &plan);
      json planJson = json::array();
      if (req.value("return_plan", false)) {
        for (const auto& sp : plan) {
          planJson.push_back({
              {"part", sp.part},
              {"pos", vecJson(sp.world.t)},
              {"rot", json::array({sp.world.r.m[0], sp.world.r.m[1], sp.world.r.m[2], sp.world.r.m[3], sp.world.r.m[4],
                                   sp.world.r.m[5], sp.world.r.m[6], sp.world.r.m[7], sp.world.r.m[8]})},
              {"colour", sp.colour},
              {"role", sp.role},
              {"sdf_err", sp.sdfError},
              {"norm_align", sp.normalAlign},
          });
        }
      }
      return {
          {"ok", true},
          {"library_parts", sdfLib->partCount()},
          {"candidates_evaluated", st.candidatesEvaluated},
          {"skin_selected", st.skinSelected},
          {"skin_placed", st.skinPlaced},
          {"snot_skin_placed", st.snotSkinPlaced},
          {"inverted_placed", st.invertedPlaced},
          {"mean_sdf_error", st.meanSdfError},
          {"mean_normal_align", st.meanNormalAlign},
          {"elapsed_ms", st.elapsedMs},
          {"plan", planJson},
      };
    }

    if (cmd == "car_sdf_set") {
      auto params = bm::gen::forge::CarSdfParams::fromJson(req);
      carSdf = std::make_unique<bm::gen::forge::CarSdf>(std::move(params));
      const auto rep = carSdf->checkProportions();
      const auto b = carSdf->bounds(true);
      return {
          {"ok", true},
          {"name", carSdf->params().name},
          {"archetype", carSdf->params().archetype},
          {"proportions", rep.toJson()},
          {"bounds_min", vecJson(b.min)},
          {"bounds_max", vecJson(b.max)},
          {"params", carSdf->params().toJson()},
      };
    }

    if (cmd == "car_sdf_sheet") {
      if (!carSdf) {
        carSdf = std::make_unique<bm::gen::forge::CarSdf>(bm::gen::forge::CarSdfParams::presetTouringGt16w());
      }
      const std::string outPng = req.value("out_png", "");
      if (outPng.empty()) return {{"ok", false}, {"error", "car_sdf_sheet requires out_png"}};
      bm::gen::forge::CarSdfSheetOptions sopts;
      sopts.panelW = req.value("panel_w", 540);
      sopts.panelH = req.value("panel_h", 380);
      sopts.includeWheels = req.value("include_wheels", true);
      sopts.title = req.value("title", std::string(""));
      int elapsedMs = 0;
      const bool ok = bm::gen::forge::renderCarSdfSheet(*carSdf, outPng, sopts, &elapsedMs);
      if (!ok) return {{"ok", false}, {"error", "failed to write PNG to " + outPng}};
      return {
          {"ok", true},
          {"out_png", outPng},
          {"elapsed_ms", elapsedMs},
          {"proportions", carSdf->checkProportions().toJson()},
      };
    }

    if (cmd == "car_sdf_eval") {
      if (!carSdf) return {{"ok", false}, {"error", "no active car_sdf; call car_sdf_set first"}};
      if (!req.contains("points") || !req["points"].is_array()) {
        return {{"ok", false}, {"error", "car_sdf_eval requires points array"}};
      }
      const bool withNormal = req.value("normals", true);
      const bool withCurv = req.value("curvature", false);
      json results = json::array();
      for (const auto& ptj : req["points"]) {
        Vec3 pt{};
        if (!parseVec3(ptj, pt)) continue;
        const auto s = carSdf->evalBody(pt);
        json row = {
            {"dist", s.dist},
            {"zone", bm::gen::forge::carZoneName(s.zone)},
            {"zone_id", static_cast<int>(s.zone)},
        };
        if (withNormal) row["normal"] = vecJson(carSdf->normalBody(pt));
        if (withCurv) row["curvature"] = carSdf->curvatureBody(pt);
        results.push_back(std::move(row));
      }
      return {{"ok", true}, {"results", results}, {"count", results.size()}};
    }

    if (cmd == "sdf_sculpt_car") {
      if (!carSdf) {
        carSdf = std::make_unique<bm::gen::forge::CarSdf>(bm::gen::forge::CarSdfParams::presetTouringGt16w());
      }
      if (!sdfLib) sdfLib = std::make_unique<bm::gen::forge::SdfSculptLibrary>(env, &colours);
      bm::gen::forge::SdfSculptOptions opts;
      opts.mirrorX = req.value("mirror_x", true);
      opts.allowSnotFlanks = req.value("allow_snot", true);
      opts.allowInverted = req.value("allow_inverted", true);
      opts.routeSnotBacking = req.value("route_snot_backing", true);
      opts.commitToBuilder = req.value("commit", true);
      opts.maxProtrusionLdu = req.value("max_protrusion", 5.5);
      opts.shellBandLdu = req.value("shell_band", 14.0);
      opts.atlasPriorWeight = req.value("atlas_prior_weight", 1.6);
      opts.primaryColour = req.value("primary", palette.primary);
      opts.secondaryColour = req.value("secondary", palette.secondary);
      opts.accentColour = req.value("accent", palette.accent);
      opts.trimColour = req.value("trim", palette.trim);
      opts.glassColour = req.value("glass", palette.glass);
      opts.structureColour = req.value("structure", palette.structure);
      opts.group = req.value("group", std::string("sdf_skin"));
      if (req.contains("region_bbox") && req["region_bbox"].is_array() && req["region_bbox"].size() == 6) {
        opts.hasRegionBox = true;
        opts.regionBox.min = {req["region_bbox"][0].get<double>(), req["region_bbox"][2].get<double>(),
                              req["region_bbox"][4].get<double>()};
        opts.regionBox.max = {req["region_bbox"][1].get<double>(), req["region_bbox"][3].get<double>(),
                              req["region_bbox"][5].get<double>()};
      }
      if (req.contains("allowed_zones") && req["allowed_zones"].is_array()) {
        for (const auto& z : req["allowed_zones"]) {
          if (z.is_number_integer()) opts.allowedZones.insert(z.get<int>());
        }
      }
      std::vector<bm::gen::forge::SculptedPiece> plan;
      const auto st = sdfLib->sculptCarSdf(*carSdf, *builder, opts, &plan);
      return {
          {"ok", true},
          {"library_parts", st.libraryParts},
          {"atlas_parts_loaded", st.atlasPartsLoaded},
          {"candidates_evaluated", st.candidatesEvaluated},
          {"skin_selected", st.skinSelected},
          {"skin_placed", st.skinPlaced},
          {"snot_skin_placed", st.snotSkinPlaced},
          {"inverted_placed", st.invertedPlaced},
          {"brackets_placed", st.bracketsPlaced},
          {"mean_sdf_error", st.meanSdfError},
          {"mean_normal_align", st.meanNormalAlign},
          {"elapsed_ms", st.elapsedMs},
      };
    }

    if (cmd == "sdf_diagnose") {
      if (!carSdf) {
        carSdf = std::make_unique<bm::gen::forge::CarSdf>(bm::gen::forge::CarSdfParams::presetTouringGt16w());
      }
      bm::gen::forge::DiagnosticSheetOptions dopts;
      dopts.panelW = req.value("panel_w", 540);
      dopts.panelH = req.value("panel_h", 380);
      dopts.title = req.value("title", std::string(""));
      dopts.showTargetContour = req.value("show_target_contour", true);
      const fs::path outPng = req.contains("out_png") && req["out_png"].is_string()
                                  ? fs::path(req["out_png"].get<std::string>())
                                  : fs::path{};
      const auto rep = bm::gen::forge::evaluateAndRenderLegoDiagnostic(*builder, env, *carSdf, outPng, dopts);
      json res = rep.toJson();
      res["ok"] = true;
      if (!outPng.empty()) res["out_png"] = outPng.string();
      return res;
    }

    if (cmd == "export") {
      const std::string name = req.value("name", "forge_vehicle");
      std::set<std::string> hideGroups;
      if (req.contains("hide_groups") && req["hide_groups"].is_array()) {
        for (const auto& g : req["hide_groups"])
          if (g.is_string()) hideGroups.insert(g.get<std::string>());
      }
      json res = {{"ok", true}, {"pieces", builder->pieces().size()}};
      if (req.contains("out_mpd") && req["out_mpd"].is_string()) {
        const fs::path p = req["out_mpd"].get<std::string>();
        if (p.has_parent_path()) fs::create_directories(p.parent_path());
        std::ofstream f(p);
        f << formatMpdFiltered(*builder, name, hideGroups);
        res["mpd"] = p.string();
      }
      if (req.contains("out_ldr") && req["out_ldr"].is_string()) {
        const fs::path p = req["out_ldr"].get<std::string>();
        if (p.has_parent_path()) fs::create_directories(p.parent_path());
        std::ofstream f(p);
        f << builder->ldr();
        res["ldr"] = p.string();
      }
      if (req.contains("out_xml") && req["out_xml"].is_string()) {
        const fs::path p = req["out_xml"].get<std::string>();
        if (p.has_parent_path()) fs::create_directories(p.parent_path());
        std::ofstream f(p);
        f << car8::writeBrickLinkXml(*builder);
        res["xml"] = p.string();
      }
      return res;
    }

    if (cmd == "quit" || cmd == "exit") {
      return {{"ok", true}, {"bye", true}};
    }

    return {{"ok", false}, {"error", "unknown cmd '" + cmd + "'"}};
  }
};

}  // namespace

int cmdForge(const Args& args) {
  if (args.empty() || args[0] == "--help" || args[0] == "-h") {
    std::fprintf(stderr, "usage: bm forge serve\n\nStarts the persistent JSON-RPC stdio BrickMotion Forge physics & assembly server.\n");
    return args.empty() ? kUsage : 0;
  }
  if (args[0] != "serve") {
    std::fprintf(stderr, "bm forge: unknown subcommand '%.*s' (expected 'serve')\n",
                 static_cast<int>(args[0].size()), args[0].data());
    return kUsage;
  }

  try {
    ForgeSession session(defaultLDrawDir());
    // Emit one-line readiness banner so clients know Env is hot in RAM.
    std::cout << json({{"ok", true}, {"ready", true}, {"colours_parts", session.colours.legal.size()}}).dump() << "\n" << std::flush;

    std::string line;
    while (std::getline(std::cin, line)) {
      if (line.empty()) continue;
      json reply;
      try {
        const json req = json::parse(line);
        reply = session.handle(req);
        if (req.contains("req_id")) reply["req_id"] = req["req_id"];
      } catch (const std::exception& e) {
        reply = {{"ok", false}, {"error", std::string("json error: ") + e.what()}};
      }
      std::cout << reply.dump() << "\n" << std::flush;
      if (reply.value("bye", false)) break;
    }
    return 0;
  } catch (const std::exception& e) {
    std::fprintf(stderr, "bm forge serve: fatal error: %s\n", e.what());
    return kFailure;
  }
}

}  // namespace bm::cli
