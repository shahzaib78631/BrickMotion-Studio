#include "assembly_planes.h"

#include <algorithm>
#include <cmath>
#include <set>
#include <unordered_map>
#include <unordered_set>
#include "bm/plan/staging.h"
#include "session_impl.h"

namespace bmapp {
namespace {

using Json = nlohmann::ordered_json;
constexpr double kStud = bm::plan::staging::kStud;
constexpr double kPi = 3.14159265358979323846;

double cleanZero(double v) { return std::abs(v) < 1e-9 ? 0.0 : v; }

double wrapDegrees(double degrees) {
  double a = std::round((std::fmod(std::fmod(degrees, 360.0) + 540.0, 360.0) - 180.0) * 10.0) / 10.0;
  if (a == -180.0) a = 180.0;
  return cleanZero(a);
}

bm::plan::AssemblySpot toPlanSpot(const AssemblySpot& spot) { return {spot.x, spot.z, spot.angle}; }

std::string prefixSegments(const std::string& id, int segments) {
  if (segments <= 0) return {};
  size_t pos = 0;
  for (int i = 0; i < segments; ++i) {
    const size_t slash = id.find('/', pos);
    if (slash == std::string::npos) return {};
    pos = slash + 1;
  }
  return pos > 0 ? id.substr(0, pos - 1) : std::string{};
}

bm::Box boxOfRow(const AssemblyPlaneRow& row) {
  return {{row.rawMin.x, row.rawMin.y, row.rawMin.z}, {row.rawMax.x, row.rawMax.y, row.rawMax.z}};
}

bm::Box spotFloorBox(const bm::Box& raw, const AssemblySpot& spot, double ground) {
  if (raw.empty()) return {};
  const double height = std::max(1.0, raw.max.y - raw.min.y);
  const bm::Box floorRaw{{raw.min.x, ground - height, raw.min.z}, {raw.max.x, ground, raw.max.z}};
  return floorRaw.transformed(bm::plan::assemblySpotTransform(toPlanSpot(spot), floorRaw));
}

bool footprintsOverlap(const bm::Box& a, const bm::Box& b) {
  if (a.empty() || b.empty()) return false;
  constexpr double kInset = 1.0;  // 1 LDU tolerance, matching web overlaps()
  return std::min(a.max.x, b.max.x) - std::max(a.min.x, b.min.x) > kInset &&
         std::min(a.max.z, b.max.z) - std::max(a.min.z, b.min.z) > kInset;
}

std::string stripExt(const std::string& name) {
  if (name.size() > 4) {
    const std::string tail = name.substr(name.size() - 4);
    if (tail == ".ldr" || tail == ".mpd" || tail == ".dat") return name.substr(0, name.size() - 4);
  }
  return name;
}

std::string rootDisplayName(const bm::doc::Source& source) {
  if (source.extra.is_object()) {
    if (const auto it = source.extra.find("name"); it != source.extra.end() && it->is_string() && !it->get<std::string>().empty())
      return it->get<std::string>();
  }
  if (!source.rootName.empty()) return stripExt(source.rootName);
  return "Main model";
}

}  // namespace

std::optional<AssemblySpot> readAssemblySpot(const Json& value) {
  if (!value.is_object()) return std::nullopt;
  const auto x = value.find("x"), z = value.find("z");
  if (x == value.end() || z == value.end() || !x->is_number() || !z->is_number()) return std::nullopt;
  const double sx = x->get<double>(), sz = z->get<double>();
  double ang = 0;
  if (const auto a = value.find("angle"); a != value.end() && a->is_number()) ang = a->get<double>();
  if (!std::isfinite(sx) || !std::isfinite(sz) || !std::isfinite(ang) || std::abs(sx) > 1e5 || std::abs(sz) > 1e5)
    return std::nullopt;
  return AssemblySpot{sx, sz, ang};
}

AssemblySpot normalizeAssemblySpot(const AssemblySpot& spot) {
  return {
      cleanZero(std::round(spot.x * 100.0) / 100.0),
      cleanZero(std::round(spot.z * 100.0) / 100.0),
      wrapDegrees(spot.angle),
  };
}

Json writeAssemblySpot(const AssemblySpot& spot) {
  const AssemblySpot n = normalizeAssemblySpot(spot);
  return Json{{"x", n.x}, {"z", n.z}, {"angle", n.angle}};
}

bool sameAssemblySpot(const AssemblySpot& a, const AssemblySpot& b) {
  return std::abs(a.x - b.x) < 1e-6 && std::abs(a.z - b.z) < 1e-6 &&
         std::abs(wrapDegrees(a.angle - b.angle)) < 1e-6;
}

bool loosePiecesFollowOf(const Session::Impl& s) {
  if (!s.source.extra.is_object()) return true;
  const auto it = s.source.extra.find("loosePiecesFollow");
  return it == s.source.extra.end() || !it->is_boolean() || it->get<bool>();
}

bool showModelAtSpotOf(const Session::Impl& s) {
  if (!s.source.extra.is_object()) return false;
  const auto it = s.source.extra.find("showModelAtSpot");
  return it != s.source.extra.end() && it->is_boolean() && it->get<bool>();
}

std::optional<AssemblySpot> mainAssemblySpotOf(const Session::Impl& s) {
  if (!s.source.extra.is_object()) return std::nullopt;
  const auto it = s.source.extra.find("assemblySpot");
  return it == s.source.extra.end() ? std::nullopt : readAssemblySpot(*it);
}

std::optional<AssemblySpot> buildSpotOf(const bm::doc::Item& item) {
  if (!item.submodel || !item.extra.is_object()) return std::nullopt;
  const auto assembly = item.extra.find("assembly");
  if (assembly == item.extra.end() || !assembly->is_object()) return std::nullopt;
  const auto spot = assembly->find("buildSpot");
  return spot == assembly->end() ? std::nullopt : readAssemblySpot(*spot);
}

AssemblySpot sceneSpotOf(const std::optional<AssemblySpot>& mainSpot, bool loosePiecesFollow,
                         const bm::Box& mainBox, const AssemblySpot& stored) {
  if (!mainSpot || !loosePiecesFollow || mainBox.empty()) return stored;
  const double cx = (mainBox.min.x + mainBox.max.x) * 0.5;
  const double cz = (mainBox.min.z + mainBox.max.z) * 0.5;
  const double rad = mainSpot->angle * kPi / 180.0;
  const double c = std::cos(rad), s = std::sin(rad);
  const double dx = stored.x * kStud - cx;
  const double dz = stored.z * kStud - cz;
  return {
      (mainSpot->x * kStud + c * dx + s * dz) / kStud,
      (mainSpot->z * kStud - s * dx + c * dz) / kStud,
      wrapDegrees(stored.angle + mainSpot->angle),
  };
}

AssemblySpot storedSpotOf(const std::optional<AssemblySpot>& mainSpot, bool loosePiecesFollow,
                          const bm::Box& mainBox, const AssemblySpot& shown) {
  if (!mainSpot || !loosePiecesFollow || mainBox.empty()) return shown;
  const double cx = (mainBox.min.x + mainBox.max.x) * 0.5;
  const double cz = (mainBox.min.z + mainBox.max.z) * 0.5;
  const double rad = mainSpot->angle * kPi / 180.0;
  const double c = std::cos(rad), s = std::sin(rad);
  const double dx = shown.x * kStud - mainSpot->x * kStud;
  const double dz = shown.z * kStud - mainSpot->z * kStud;
  return {
      (cx + c * dx - s * dz) / kStud,
      (cz + s * dx + c * dz) / kStud,
      wrapDegrees(shown.angle - mainSpot->angle),
  };
}

void fillAssemblyPlaneOverlaps(AssemblyPlanesState& state) {
  for (auto& row : state.rows) row.warning.clear();
  std::vector<bm::Box> boxes(state.rows.size());
  for (size_t i = 0; i < state.rows.size(); ++i) {
    const auto& row = state.rows[i];
    if (!row.hasDisplay) continue;
    boxes[i] = spotFloorBox(boxOfRow(row), row.display, row.floorY);
  }
  for (size_t i = 0; i < state.rows.size(); ++i) {
    if (!state.rows[i].hasDisplay || boxes[i].empty()) continue;
    for (size_t j = i + 1; j < state.rows.size(); ++j) {
      if (!state.rows[j].hasDisplay || boxes[j].empty()) continue;
      if (!state.rows[i].placed && !state.rows[j].placed) continue;
      if (!footprintsOverlap(boxes[i], boxes[j])) continue;
      if (state.rows[i].warning.empty()) state.rows[i].warning = "Overlaps " + state.rows[j].label;
      if (state.rows[j].warning.empty()) state.rows[j].warning = "Overlaps " + state.rows[i].label;
    }
  }
}

bm::Box modelBoundsOf(const Session::Impl& s) {
  bm::Box all;
  if (!s.model || !s.full) return all;
  for (const auto& piece : s.model->pieces()) {
    const auto mesh = s.model->mesh(piece.part, *s.full);
    if (mesh && !mesh->bounds.empty()) all.merge(mesh->bounds.transformed(piece.world));
  }
  return all;
}

AssemblyPlanesState assemblyPlanesOf(const Session::Impl& s) {
  AssemblyPlanesState state;
  state.loosePiecesFollow = loosePiecesFollowOf(s);
  state.showModelAtSpot = showModelAtSpotOf(s);
  state.focusedIsRoot = s.focus.empty();

  std::vector<bm::Box> pieceBoxes;
  bm::Box all;
  if (s.focus.empty() && s.model && s.full) {
    const auto& pieces = s.model->pieces();
    pieceBoxes.resize(pieces.size());
    for (size_t i = 0; i < pieces.size(); ++i) {
      const auto mesh = s.model->mesh(pieces[i].part, *s.full);
      if (mesh && !mesh->bounds.empty()) {
        pieceBoxes[i] = mesh->bounds.transformed(pieces[i].world);
        all.merge(pieceBoxes[i]);
      }
    }
  }
  const double ground = all.empty() ? 0.0 : all.max.y;
  const auto mainSpot = mainAssemblySpotOf(s);

  {
    AssemblyPlaneRow mainRow;
    mainRow.item = 0;
    mainRow.label = "Main model";
    mainRow.depth = 0;
    mainRow.main = true;
    mainRow.floorY = ground;
    if (!all.empty()) {
      mainRow.rawMin = {all.min.x, all.min.y, all.min.z};
      mainRow.rawMax = {all.max.x, all.max.y, all.max.z};
    }
    if (mainSpot) {
      mainRow.placed = true;
      mainRow.spot = *mainSpot;
      mainRow.display = *mainSpot;
      mainRow.hasDisplay = true;
    } else if (!all.empty()) {
      mainRow.display = {(all.min.x + all.max.x) * 0.5 / kStud, (all.min.z + all.max.z) * 0.5 / kStud, 0.0};
      mainRow.hasDisplay = true;
    }
    state.rows.push_back(std::move(mainRow));
  }

  const std::string rootName = rootDisplayName(s.source);
  std::unordered_set<std::string> visitedDefs{""};

  std::function<void(const std::string&, const bm::doc::Def&, int)> walk =
      [&](const std::string& defName, const bm::doc::Def& def, int depth) {
        const std::string parentLabel = defName.empty() ? rootName : stripExt(defName);
        for (const auto& step : def.steps) {
          for (const auto& item : step.items) {
            if (!item.submodel) continue;
            AssemblyPlaneRow row;
            row.item = item.id;
            row.model = defName;
            if (item.extra.is_object()) {
              if (const auto id = item.extra.find("id"); id != item.extra.end() && id->is_string())
                row.itemId = id->get<std::string>();
            }
            row.submodel = item.name;
            row.label = parentLabel + " – " + stripExt(item.name);
            row.depth = depth;
            row.main = false;
            row.floorY = ground;

            bm::Box raw;
            if (s.focus.empty() && s.model) {
              if (const auto found = s.piecesOf.find(item.id); found != s.piecesOf.end() && !found->second.empty()) {
                // Pick the first instance prefix when a nested submodel is used in multiple parents.
                std::string chosenPrefix;
                for (uint32_t p : found->second) {
                  if (p >= s.refs.size() || p >= s.model->pieces().size()) continue;
                  const auto& chain = s.refs[p].chain;
                  const auto pos = std::find(chain.begin(), chain.end(), item.id);
                  if (pos == chain.end()) continue;
                  const int segs = static_cast<int>(pos - chain.begin()) + 1;
                  const std::string prefix = prefixSegments(s.model->pieces()[p].id, segs);
                  if (chosenPrefix.empty()) chosenPrefix = prefix;
                  if (prefix == chosenPrefix && p < pieceBoxes.size() && !pieceBoxes[p].empty())
                    raw.merge(pieceBoxes[p]);
                }
                row.path = std::move(chosenPrefix);
              }
            }
            if (raw.empty()) {
              if (const auto b = s.body.find(item.id); b != s.body.end() && !b->second.empty()) {
                raw = b->second;
                if (const auto l = s.local.find(item.id); l != s.local.end()) raw = raw.transformed(l->second);
              }
            }
            if (!raw.empty()) {
              row.rawMin = {raw.min.x, raw.min.y, raw.min.z};
              row.rawMax = {raw.max.x, raw.max.y, raw.max.z};
            }
            if (const auto chosen = buildSpotOf(item)) {
              row.placed = true;
              row.spot = *chosen;
              row.display = sceneSpotOf(mainSpot, state.loosePiecesFollow, all, *chosen);
              row.hasDisplay = true;
            }
            state.rows.push_back(std::move(row));
            if (const auto* child = s.source.def(item.name); child && visitedDefs.insert(item.name).second)
              walk(item.name, *child, depth + 1);
          }
        }
      };

  walk("", s.source.root, 1);
  fillAssemblyPlaneOverlaps(state);
  return state;
}

void enrichAssemblyPlanesFromTimeline(AssemblyPlanesState& state, const bm::Model& model,
                                      const bm::plan::Plan& plan, const bm::plan::Timeline& timeline,
                                      const std::vector<bm::Box>& restBoxes) {
  if (state.rows.empty() || timeline.flights.empty()) return;
  const double mainAngle =
      state.rows[0].placed && state.loosePiecesFollow ? state.rows[0].display.angle : 0.0;

  // Map each sub-build flight's common piece-id prefix to its flight index.
  std::unordered_map<std::string, size_t> flightByPrefix;
  const auto& pieces = model.pieces();
  std::vector<bool> hasChildren(timeline.flights.size(), false);
  for (const auto& f : timeline.flights)
    if (f.parent >= 0 && static_cast<size_t>(f.parent) < hasChildren.size())
      hasChildren[static_cast<size_t>(f.parent)] = true;

  for (size_t fi = 0; fi < timeline.flights.size(); ++fi) {
    if (timeline.flights[fi].atModel) continue;  // joined at the model: it takes no spot on the floor
    if (!hasChildren[fi]) continue;
    const auto& unitPieces = bm::plan::piecesOf(timeline.flights[fi], plan);
    if (unitPieces.empty()) continue;
    std::string common = pieces[unitPieces.front()].id;
    for (size_t pi = 1; pi < unitPieces.size(); ++pi) {
      if (unitPieces[pi] >= pieces.size()) continue;
      const std::string& id = pieces[unitPieces[pi]].id;
      size_t k = 0;
      while (k < common.size() && k < id.size() && common[k] == id[k]) ++k;
      common.resize(k);
    }
    const size_t slash = common.rfind('/');
    if (slash != std::string::npos && slash > 0)
      flightByPrefix.try_emplace(common.substr(0, slash), fi);
  }

  for (auto& row : state.rows) {
    if (row.main || row.placed || row.path.empty()) continue;
    const auto it = flightByPrefix.find(row.path);
    if (it == flightByPrefix.end()) continue;
    const size_t fi = it->second;
    const auto& flight = timeline.flights[fi];
    const bm::Xform atSpot = bm::plan::motionAt(timeline, fi, static_cast<double>(flight.appearFrame));
    bm::Box waitBox;
    for (uint32_t p : bm::plan::piecesOf(flight, plan))
      if (p < restBoxes.size() && !restBoxes[p].empty()) waitBox.merge(restBoxes[p].transformed(atSpot));
    if (!waitBox.empty()) {
      row.display = {(waitBox.min.x + waitBox.max.x) * 0.5 / kStud,
                     (waitBox.min.z + waitBox.max.z) * 0.5 / kStud, mainAngle};
      row.hasDisplay = true;
    }
  }
  fillAssemblyPlaneOverlaps(state);
}

std::vector<bmr::PiecePose> assemblySpotRestPoses(const Session::Impl& s,
                                                  const std::vector<bm::Box>& restBoxes) {
  if (!s.focus.empty() || !showModelAtSpotOf(s) || !s.model) return {};
  const auto& pieces = s.model->pieces();
  if (pieces.empty() || restBoxes.size() < pieces.size()) return {};

  bm::Box all;
  for (size_t i = 0; i < pieces.size(); ++i)
    if (!restBoxes[i].empty()) all.merge(restBoxes[i]);
  if (all.empty()) return {};

  const auto mainSpot = mainAssemblySpotOf(s);
  const bool follow = loosePiecesFollowOf(s);

  std::unordered_map<bm::doc::ItemId, AssemblySpot> subSpots;
  auto collect = [&](const bm::doc::Def& def) {
    for (const auto& step : def.steps)
      for (const auto& item : step.items)
        if (const auto sp = buildSpotOf(item)) subSpots.emplace(item.id, *sp);
  };
  collect(s.source.root);
  for (const auto& [name, def] : s.source.submodels) collect(def);

  if (!mainSpot && subSpots.empty()) return {};

  const bm::Xform mainXf = mainSpot ? bm::plan::assemblySpotTransform(toPlanSpot(*mainSpot), all) : bm::Xform{};
  const double ground = all.max.y;

  // Group pieces per (use prefix) for any placed submodel use so each use moves as one rigid block.
  struct UseTransform {
    bm::Box box;
    AssemblySpot spot;
    bm::Xform xf;
  };
  std::unordered_map<std::string, UseTransform> useMap;
  std::vector<std::string> pieceUseKey(pieces.size());
  for (size_t i = 0; i < pieces.size() && i < s.refs.size(); ++i) {
    const auto& chain = s.refs[i].chain;
    for (size_t d = chain.size(); d-- > 1;) {
      const bm::doc::ItemId ancestor = chain[d - 1];
      const auto sp = subSpots.find(ancestor);
      if (sp == subSpots.end()) continue;
      const std::string key = prefixSegments(pieces[i].id, static_cast<int>(d));
      if (key.empty()) continue;
      pieceUseKey[i] = key;
      auto& entry = useMap[key];
      entry.spot = sp->second;
      if (!restBoxes[i].empty()) entry.box.merge(restBoxes[i]);
      break;
    }
  }
  for (auto& [key, entry] : useMap) {
    if (entry.box.empty()) continue;
    bm::Xform subXf = bm::plan::assemblySpotTransform(toPlanSpot(entry.spot), entry.box);
    subXf.t.y += ground - entry.box.max.y;
    entry.xf = (follow && mainSpot) ? (mainXf * subXf) : subXf;
  }

  std::vector<bmr::PiecePose> out;
  out.reserve(pieces.size());
  for (size_t i = 0; i < pieces.size(); ++i) {
    bm::Xform pose;
    if (!pieceUseKey[i].empty()) {
      pose = useMap[pieceUseKey[i]].xf * pieces[i].world;
    } else {
      pose = mainXf * pieces[i].world;
    }
    out.push_back({static_cast<uint32_t>(i), pose, false});
  }
  return out;
}

bm::Model transformedModel(const bm::Model& model, const bm::Xform& xf) {
  bm::Model copy = model;
  for (uint32_t i = 0; i < copy.pieces().size(); ++i)
    copy.setPlacement(i, xf * copy.pieces()[i].world);
  return copy;
}

}  // namespace bmapp
