#include "animation_authoring.h"

#include <map>
#include <optional>
#include "assembly_planes.h"
#include "commands.h"
#include "session_impl.h"

namespace bmapp {
namespace {

using Json = nlohmann::ordered_json;
using Chain = std::vector<bm::doc::ItemId>;

const Json& object(const Json& json, const char* key) {
  static const Json empty = Json::object();
  const auto it = json.is_object() ? json.find(key) : json.end();
  return it != json.end() && it->is_object() ? *it : empty;
}

double bounded(const Json& json, const char* key, double fallback, double low, double high) {
  if (const auto it = json.find(key); it != json.end() && it->is_number()) {
    const double value = it->get<double>();
    if (std::isfinite(value)) return std::clamp(value, low, high);
  }
  return fallback;
}

/// assembly.floorShift: [x, z] studs in the web's world (studs, +Y up), as LDU; nothing when
/// absent, zero or malformed.
std::optional<bm::Vec3> floorShiftOf(const Json& assembly) {
  const auto it = assembly.find("floorShift");
  if (it == assembly.end() || !it->is_array() || it->size() != 2 || !(*it)[0].is_number() || !(*it)[1].is_number())
    return std::nullopt;
  const double x = (*it)[0].get<double>(), z = (*it)[1].get<double>();
  if (!std::isfinite(x) || !std::isfinite(z) || (x == 0 && z == 0) || std::abs(x) > 1e5 || std::abs(z) > 1e5) return std::nullopt;
  return bm::Vec3{x * 20, 0, -z * 20};
}

void applyMotion(AnimationAuthoring::Motion& motion, const Json& json) {
  motion.time = bounded(json, "time", motion.time, 0.25, 4);
  motion.landing = bounded(json, "landing", motion.landing, 0.1, 0.7);
  motion.hover = bounded(json, "hover", motion.hover, 0, 0.4);
  if (const auto it = json.find("ease"); it != json.end() && it->is_string())
    bm::plan::parse(it->get<std::string>(), motion.ease);
}

struct ItemLocation {
  const bm::doc::Step* step;
  const bm::doc::Item* item;
  size_t stepIndex;
};

using Scope = std::pair<Chain, size_t>;

/// Translate a hint from the item's enclosing model to the view's current model.
void transformAxis(Json& assembly, const bm::Xform& parent) {
  const auto axis = assembly.find("insertionAxis");
  if (axis == assembly.end() || !axis->is_array() || axis->size() != 3 ||
      !std::all_of(axis->begin(), axis->end(), [](const auto& v) { return v.is_number(); })) return;
  const bm::Vec3 local{(*axis)[0].get<double>(), (*axis)[1].get<double>(), (*axis)[2].get<double>()};
  const auto world = bm::normalized(parent.r * local);
  *axis = Json::array({world.x, world.y, world.z});
}

}  // namespace

AnimationAuthoring animationAuthoring(const Session& session) {
  const auto& current = session.impl();
  const auto& source = current.source;
  AnimationAuthoring out;
  out.style.heroOrbit = sequenceMoveOf(current, SequenceSegment::Hero);
  if (current.base) {
    const auto& video = object(object(current.base->json, "settings"), "video");
    const auto staging = session.stagingSettings();
    bm::plan::staging::parse(staging.layout, out.style.floorStyle);
    bm::plan::staging::parse(staging.group, out.style.floorSort);
    bm::plan::staging::parse(staging.sides, out.style.floorSides);
    bm::plan::staging::parse(staging.match, out.style.floorMatch);
    out.style.floorAspect = staging.aspect;
    out.style.targetSeconds = bounded(video, "targetSeconds", 0, 0, 60 * 60);
    out.style.introSeconds = bounded(video, "introSeconds", -1, 0, 120);
    out.style.outroSeconds = bounded(video, "outroSeconds", -1, 0, 120);
    out.style.buildSeconds = bounded(video, "buildSeconds", -1, 0, 60 * 60);
  }
  const BuildSettings build = buildSettingsOf(current);
  out.order = build.order == BuildOrder::BottomUp ? bm::plan::Order::Forward : bm::plan::Order::Reverse;
  out.cleanGrownUnits = build.cleanGrownUnits;
  out.stagingTurn = stagingTurnOf(current);
  if (build.standardPlanner) out.style.planner = bm::plan::Planner::Legacy;
  out.style.shape = build.flight == FlightShape::Web ? bm::plan::FlightShape::Web
                  : build.flight == FlightShape::Arc ? bm::plan::FlightShape::Arc : bm::plan::FlightShape::Auto;
  out.style.piecesPerSecond = build.piecesPerSecond;
  out.style.gap = build.gap;
  out.style.stepPause = build.stepPause;
  out.style.stepPauses = !build.pausesOff;
  out.style.clearance = build.clearance;
  out.style.corner = build.corner;
  out.style.animateFlagged = build.animateFlagged;
  out.style.joinAtModel = build.joinAtModel;
  out.style.loosePiecesFollow = loosePiecesFollowOf(current);
  if (focusedDef(current).empty()) {
    if (const auto mainSpot = mainAssemblySpotOf(current)) {
      out.style.hasAssemblySpot = true;
      out.style.assemblySpot = {mainSpot->x, mainSpot->z, mainSpot->angle};
    }
  }
  if (!current.model) return out;
  const auto& model = *current.model;
  const auto* visible = source.def(focusedDef(current));
  if (visible)
    for (const auto& step : visible->steps) {
      if (build.pausesOff) {
        out.holds.push_back(-1);
        out.noPause.push_back(false);
        continue;
      }
      out.holds.push_back(bounded(step.extra, "pauseAfter", -1, 0, 10));
      const auto none = step.extra.is_object() ? step.extra.find("noPause") : step.extra.end();
      out.noPause.push_back(step.extra.is_object() && none != step.extra.end() && none->is_boolean() && none->get<bool>());
    }
  AnimationAuthoring::Motion root;
  applyMotion(root, object(source.extra, "motion"));

  std::unordered_map<bm::doc::ItemId, ItemLocation> byItem;
  auto index = [&](const bm::doc::Def& def) {
    for (size_t i = 0; i < def.steps.size(); ++i)
      for (const auto& item : def.steps[i].items) byItem.emplace(item.id, ItemLocation{&def.steps[i], &item, i});
  };
  index(source.root);
  for (const auto& [name, definition] : source.submodels) index(definition);
  std::map<std::pair<Chain, std::string>, std::string> qualified;
  for (size_t i = 0; i < current.refs.size(); ++i) {
    Chain path = current.refs[i].chain;
    if (path.empty()) continue;
    const auto& last = *byItem.at(path.back()).item;
    path.pop_back();
    if (const auto id = last.extra.find("id"); id != last.extra.end() && id->is_string())
      qualified.emplace(std::make_pair(std::move(path), id->get<std::string>()), model.pieces()[i].id);
  }
  std::map<Scope, Json> groups;
  std::map<Scope, const bm::doc::Step*> scopeStep;
  std::map<Scope, std::unordered_map<bm::doc::ItemId, std::vector<uint32_t>>> scopeItems;
  std::map<std::pair<bool, std::string>, bm::plan::JoinChoice> joins;
  struct SideDraft {
    SideBuildSettings settings;
    bool use = false;
    std::vector<uint32_t> pieces;
  };
  std::map<std::pair<bool, std::string>, SideDraft> sides;
  const auto joinOf = [](const Json& assembly) -> std::optional<bm::plan::Join> {
    const auto it = assembly.find("join");
    if (it == assembly.end() || !it->is_string()) return std::nullopt;
    const auto name = it->get<std::string>();
    if (name == "side") return bm::plan::Join::Side;
    if (name == "model") return bm::plan::Join::Model;
    if (name == "apart") return bm::plan::Join::Apart;
    return std::nullopt;
  };
  out.motion.reserve(current.refs.size());
  for (size_t i = 0; i < current.refs.size(); ++i) {
    auto motion = root;
    Chain path;
    bm::Xform parent;
    const auto& ref = current.refs[i].chain;
    for (size_t seg = 0; seg < ref.size(); ++seg) {
      const bm::doc::ItemId id = ref[seg];
      const auto& location = byItem.at(id);
      const auto& item = *location.item;
      const auto& step = location.step->extra;
      const Scope scope{path, location.stepIndex};
      scopeStep.try_emplace(scope, location.step);
      scopeItems[scope][id].push_back(static_cast<uint32_t>(i));
      applyMotion(motion, object(step, "motion"));
      const auto& assembly = object(item.extra, "assembly");
      applyMotion(motion, object(assembly, "motion"));
      std::string groupKey;  // the group this item's choices are for: its use, or its joinGroup
      if (item.submodel) {
        for (const bm::doc::ItemId use : path) groupKey += std::to_string(use) + "/";
        groupKey += std::to_string(id);
      } else if (const auto group = assembly.find("joinGroup"); group != assembly.end() && group->is_string()) {
        groupKey = group->get<std::string>();
      }
      const bool isCustom = !item.submodel && assembly.contains("joinCustom") && assembly["joinCustom"].is_boolean() &&
                            assembly["joinCustom"].get<bool>();
      const bool isHidden = !item.submodel && assembly.contains("joinRemoved") && assembly["joinRemoved"].is_boolean() &&
                            assembly["joinRemoved"].get<bool>();
      if (const auto join = joinOf(assembly); (join || isCustom) && !groupKey.empty()) {
        auto& choice = joins[{item.submodel, groupKey}];
        choice.join = join ? *join : (out.style.joinAtModel ? bm::plan::Join::Model : bm::plan::Join::Side);
        choice.use = item.submodel;
        choice.custom = choice.custom || isCustom;
        choice.hidden = choice.hidden || isHidden;
        choice.explicitJoin = join.has_value();
        choice.pieces.push_back(static_cast<uint32_t>(i));
      }
      if (const SideBuildSettings side = readSideBuild(object(assembly, "sideBuild")); side != SideBuildSettings{} && !groupKey.empty()) {
        auto& draft = sides[{item.submodel, groupKey}];
        draft.settings = side, draft.use = item.submodel;
        draft.pieces.push_back(static_cast<uint32_t>(i));
      }
      if (item.submodel) {
        if (const auto sp = buildSpotOf(item)) {
          const std::string& pid = model.pieces()[i].id;
          size_t pos = 0;
          bool foundSlash = true;
          for (size_t k = 0; k <= seg; ++k) {
            const size_t slash = pid.find('/', pos);
            if (slash == std::string::npos) {
              foundSlash = false;
              break;
            }
            pos = slash + 1;
          }
          if (foundSlash && pos > 1)
            out.style.buildSpots.try_emplace(pid.substr(0, pos - 1), bm::plan::AssemblySpot{sp->x, sp->z, sp->angle});
        }
      }
      if (!item.submodel) {
        Json hints = assembly;
        hints.erase("floorShift");  // where it waits is laid on after planning: a drag never replans
        transformAxis(hints, parent);
        const double floorTurn = bounded(assembly, "floorTurn", 0, -360, 360);
        if (std::abs(floorTurn) > 1e-6) out.waitingTurns.emplace_back(static_cast<uint32_t>(i), floorTurn);
        if (const auto shift = floorShiftOf(assembly)) out.waitingShifts.emplace_back(static_cast<uint32_t>(i), *shift);
        auto qualify = [&](Json& idValue) {
          if (!idValue.is_string()) return;
          const auto id = qualified.find({path, idValue.get<std::string>()});
          if (id != qualified.end()) idValue = id->second;
        };
        if (hints.contains("attachTo")) qualify(hints["attachTo"]);
        if (hints.contains("after") && hints["after"].is_array())
          for (auto& prior : hints["after"]) qualify(prior);
        auto& group = groups[scope];
        if (step.is_object() && step.contains("pinOrder") && step["pinOrder"].is_boolean()) group["pinOrder"] = step["pinOrder"];
        group["pieces"].push_back({{"part", item.name}, {"id", model.pieces()[i].id}, {"assembly", std::move(hints)}});
      }
      path.push_back(id);
      if (item.submodel) {
        if (const auto use = current.local.find(id); use != current.local.end()) parent = parent * use->second;
      }
    }
    out.motion.push_back(motion);
  }
  bm::io::PlanDoc authored;
  authored.json = {{"steps", Json::array()}};
  for (auto& [scope, step] : groups) authored.json["steps"].push_back(std::move(step));
  out.constraints = bm::plan::readConstraints(authored, model);
  for (auto& [key, choice] : joins)
    if (choice.pieces.size() > 1) out.style.joins.push_back(std::move(choice));
  out.constraints.joins = out.style.joins;
  for (auto& [key, draft] : sides) {
    if (draft.pieces.size() < 2) continue;
    std::sort(draft.pieces.begin(), draft.pieces.end());
    bm::plan::SideBuild b;
    b.pieces = draft.pieces, b.use = draft.use;
    b.hasSpot = draft.settings.hasSpot && !draft.use;  // a use keeps its own build spot
    b.spot = {draft.settings.spot.x, draft.settings.spot.z, draft.settings.spot.angle};
    b.front = draft.settings.front >= 0 ? draft.settings.front * 20 : -1;
    for (const bmapp::Vec3& p : draft.settings.path) b.path.push_back({p.x, p.y, p.z});
    out.style.sideBuilds.push_back(std::move(b));
    const MotionFields& m = draft.settings.motion;
    if (m.time >= 0 || m.landing >= 0 || m.hover >= 0 || m.ease >= 0) out.groupMotion.push_back({draft.pieces, m});
  }
  // Steps containing submodel uses omit those uses from `groups` above; capture their item-level
  // pinning (both whole-step `pinOrder` and individual `assembly.root`) as ordered buckets.
  auto itemPinned = [](const bm::doc::Item& item) {
    const auto& assembly = object(item.extra, "assembly");
    const auto root = assembly.find("root");
    return root != assembly.end() && root->is_boolean() && root->get<bool>();
  };
  for (const auto& [scope, stepPtr] : scopeStep) {
    if (!stepPtr) continue;
    const bool hasSubmodel = std::any_of(stepPtr->items.begin(), stepPtr->items.end(),
                                         [](const bm::doc::Item& item) { return item.submodel; });
    if (!hasSubmodel) continue;
    const bool pinStep = stepPtr->extra.is_object() && stepPtr->extra.contains("pinOrder") &&
                         stepPtr->extra["pinOrder"].is_boolean() && stepPtr->extra["pinOrder"].get<bool>();
    const bool anyRoot = std::any_of(stepPtr->items.begin(), stepPtr->items.end(), itemPinned);
    if (!pinStep && !anyRoot) continue;
    const auto& byId = scopeItems[scope];
    std::vector<std::vector<uint32_t>> buckets;
    std::vector<uint32_t> unpinned;
    for (const bm::doc::Item& item : stepPtr->items) {
      const auto found = byId.find(item.id);
      if (found == byId.end() || found->second.empty()) continue;
      const bool pinned = itemPinned(item);
      if (pinned || pinStep) out.constraints.forced.insert(out.constraints.forced.end(), found->second.begin(), found->second.end());
      if (pinStep || pinned) {
        if (!unpinned.empty()) {
          buckets.push_back(std::move(unpinned));
          unpinned.clear();
        }
        buckets.push_back(found->second);
      } else {
        unpinned.insert(unpinned.end(), found->second.begin(), found->second.end());
      }
    }
    if (!unpinned.empty()) buckets.push_back(std::move(unpinned));
    if (buckets.size() > 1) out.constraints.ordered.push_back(std::move(buckets));
  }
  std::sort(out.constraints.forced.begin(), out.constraints.forced.end());
  out.constraints.forced.erase(std::unique(out.constraints.forced.begin(), out.constraints.forced.end()), out.constraints.forced.end());
  return out;
}

namespace {

bm::Mat3 floorYaw(double degrees) {
  const double angle = degrees * std::acos(-1.0) / 180;
  const double c = std::cos(angle), s = std::sin(angle);
  return {{c, 0, s, 0, 1, 0, -s, 0, c}};
}

double orientationError(const bm::Mat3& rotation) {
  return 3 - rotation.m[0] - rotation.m[4] - rotation.m[8];
}

double routeDistanceAt(const bm::plan::Flight& flight, double time) {
  for (const auto& phase : flight.phases) {
    if (time > phase.start + phase.frames || phase.frames <= 0) continue;
    return std::lerp(phase.from, phase.to, bm::plan::eased(flight.ease, (time - phase.start) / phase.frames));
  }
  return flight.routeAt.back();
}

bool canApply(const bm::plan::Flight& flight) {
  if (flight.hasLegacy || flight.parent >= 0 || flight.direct || flight.routeAt.size() < 2 || flight.phases.empty() ||
      flight.pathAt <= flight.liftAt) return false;
  return orientationError(bm::plan::poseAt(flight, flight.startFrame + flight.pathAt).r) < 1e-8;
}

bool waitingPoseIsClear(const bm::Model& model, const bm::plan::Timeline& timeline, const bm::collide::World& world,
                        const std::vector<int>& owners, uint32_t piece, const bm::plan::Flight& flight,
                        const bm::CancelToken& cancel) {
  const auto& shape = world.shape(piece);
  const auto& placed = model.pieces()[piece].world;
  if (shape.bounds.empty()) return false;
  const double checkingUntil = flight.startFrame + flight.pathAt;
  const auto& seat = world.box(piece);
  const double radius = bm::length(seat.max - seat.min) + bm::length((seat.min + seat.max) * 0.5 - flight.pivot);
  bm::Box corridor;
  const bm::Vec3 pad{radius, radius, radius};
  for (const auto& point : flight.route) corridor.merge({point - pad, point + pad});
  const auto intersects = [](const bm::Box& a, const bm::Box& b) {
    return !a.empty() && !b.empty() && a.min.x <= b.max.x && a.max.x >= b.min.x &&
        a.min.y <= b.max.y && a.max.y >= b.min.y && a.min.z <= b.max.z && a.max.z >= b.min.z;
  };
  for (uint32_t other = 0; other < owners.size(); ++other) {
    if (cancel.cancelled()) return false;
    if (other == piece || world.shape(other).bounds.empty()) continue;
    const int owner = owners[other];
    const auto check = [&](double at) {
      if (owner >= 0 && !bm::plan::shownAt(timeline.flights[static_cast<size_t>(owner)], at)) return false;
      const bm::Xform their = owner < 0 ? world.pose(other) :
          bm::plan::motionAt(timeline, static_cast<size_t>(owner), at) * world.pose(other);
      const auto& obstacle = world.shape(other);
      const bm::Box obstacleBounds = obstacle.bounds.transformed(their);
      if (!intersects(corridor, obstacleBounds)) return false;
      const auto pose = bm::plan::poseAt(flight, at) * placed;
      if (!intersects(shape.bounds.transformed(pose), obstacleBounds)) return false;
      return bm::collide::overlap(shape, pose, obstacle, their);
    };
    const double shown = owner < 0 ? 0 : timeline.flights[static_cast<size_t>(owner)].appearFrame;
    double at = std::max<double>(flight.appearFrame, shown);
    // The stationary test needs a new sample only while either part is travelling.
    for (; at < checkingUntil; ) {
      if (check(at)) return false;
      bool moving = at >= flight.startFrame;
      double next = std::max(at, static_cast<double>(flight.startFrame));
      for (int i = owner, guard = 0; i >= 0 && guard < 64; i = timeline.flights[static_cast<size_t>(i)].parent, ++guard) {
        const auto& otherFlight = timeline.flights[static_cast<size_t>(i)];
        if (at >= otherFlight.startFrame && at < otherFlight.startFrame + otherFlight.frames) moving = true;
        else if (at < otherFlight.startFrame) next = std::min(next, static_cast<double>(otherFlight.startFrame));
      }
      at = moving ? at + 0.125 : next;
    }
  }
  return true;
}

void retimeFlight(bm::plan::Flight& flight, int frames, const AnimationAuthoring::Motion& motion) {
  const int original = flight.frames;
  if (!original) return;
  flight.ease = motion.ease;
  if (flight.authored || (motion.landing < 0 && motion.hover < 0)) {
    flight.frames = frames;
    const double scale = static_cast<double>(frames) / original;
    for (auto& phase : flight.phases) {
      phase.start *= scale;
      phase.frames *= scale;
    }
    flight.liftAt *= scale, flight.pathAt *= scale, flight.seatAt *= scale, flight.seatFrames *= scale;
    return;
  }
  double split = flight.phases.empty() ? 1.0 : flight.phases.back().start / original;
  if (flight.phases.empty() && flight.at.size() > 2) split = flight.at[flight.at.size() - 2];
  if (split <= 1e-6 || split >= 1 - 1e-6) {
    retimeFlight(flight, frames, {motion.time, -1, -1, motion.ease});
    return;
  }
  flight.frames = frames;
  const double landing = motion.landing >= 0 ? motion.landing : 1 - split;
  const double hover = std::clamp(motion.hover, 0.0, std::max(0.0, 0.95 - landing));
  const double cruise = 1 - landing - hover;
  const auto send = [&](double u) {
    return u < split ? cruise * u / split : cruise + hover + landing * (u - split) / (1 - split);
  };
  if (flight.phases.size() > 1) {
    for (size_t i = 0; i < flight.phases.size(); ++i) {
      auto& phase = flight.phases[i];
      const double begin = phase.start / original, end = (phase.start + phase.frames) / original;
      const double newStart = send(begin) * frames;
      const double newEnd = i + 2 == flight.phases.size() ? cruise * frames : send(end) * frames;
      phase.start = newStart;
      phase.frames = std::max(0.0, newEnd - newStart);
    }
  } else if (flight.waypoints.size() == flight.at.size() && flight.at.size() > 2) {
    for (auto& mark : flight.at) mark = send(mark);
    if (hover > 0) {
      const auto beforeLanding = flight.waypoints[flight.waypoints.size() - 2];
      flight.waypoints.insert(flight.waypoints.end() - 2, beforeLanding);
      flight.at.insert(flight.at.end() - 2, cruise);
    }
  }
  flight.liftAt = send(flight.liftAt / original) * frames;
  flight.pathAt = send(flight.pathAt / original) * frames;
  flight.seatAt = send(flight.seatAt / original) * frames;
  flight.seatFrames = frames - flight.seatAt;
}

}  // namespace

bool canTurnOnFloor(const bm::plan::Flight& flight) { return canApply(flight); }

double waitFacingSeat(const bm::plan::Flight& flight) {
  double best = 0, error = orientationError(flight.staging.r);
  for (double quarter : {90.0, -90.0, 180.0}) {
    const double gap = orientationError(floorYaw(quarter) * flight.staging.r);
    if (gap < error - 1e-6) best = quarter, error = gap;
  }
  return best;
}

void swingStaging(const bm::Model& model, bm::plan::Timeline& timeline, double degrees) {
  if (!std::isfinite(degrees) || std::abs(degrees) < 1e-6 || model.pieces().empty()) return;
  double minX = INFINITY, minZ = INFINITY, maxX = -INFINITY, maxZ = -INFINITY;
  for (const auto& piece : model.pieces()) {
    minX = std::min(minX, piece.world.t.x), maxX = std::max(maxX, piece.world.t.x);
    minZ = std::min(minZ, piece.world.t.z), maxZ = std::max(maxZ, piece.world.t.z);
  }
  const bm::Vec3 middle{(minX + maxX) / 2, 0, (minZ + maxZ) / 2};
  for (auto& flight : timeline.flights) {
    // A unit's own build is carried by its flight, but one joined at the model waits nowhere:
    // its pieces are the ones waiting on the floor, in its frame.
    if (flight.atModel || flight.authored || flight.frames <= 0) continue;
    bm::Vec3 about = middle;
    int up = flight.parent;
    for (; up >= 0 && timeline.flights[static_cast<size_t>(up)].atModel; up = timeline.flights[static_cast<size_t>(up)].parent)
      about = about - timeline.flights[static_cast<size_t>(up)].staging.t;
    if (up >= 0) continue;
    flight.swing = degrees;
    flight.swingAbout = about;
  }
}

void shiftWaitingParts(const bm::plan::Plan& plan, bm::plan::Timeline& timeline,
                       const std::vector<std::pair<uint32_t, bm::Vec3>>& shifts, size_t pieceCount) {
  for (auto& flight : timeline.flights) flight.shift = {};
  if (shifts.empty()) return;
  const auto owners = bm::plan::owners(timeline, plan, pieceCount);
  for (const auto& [piece, shift] : shifts) {
    const int owner = piece < owners.size() ? owners[piece] : -1;
    if (owner < 0) continue;
    auto& flight = timeline.flights[static_cast<size_t>(owner)];
    if (!flight.authored && bm::plan::piecesOf(flight, plan).size() == 1) flight.shift = shift;
  }
}

void orientWaitingParts(const bm::Model& model, const bm::plan::Plan& plan, bm::plan::Timeline& timeline,
                        const AnimationAuthoring& authored, bm::ldraw::PartCache& parts, bm::collide::ShapeCache& shapes,
                        std::vector<std::string>& notes, const bm::CancelToken& cancel) {
  if (authored.waitingTurns.empty() || cancel.cancelled()) return;
  const auto owners = bm::plan::owners(timeline, plan, model.pieces().size());
  const bm::collide::World world(model, parts, shapes);
  for (const auto& [piece, turn] : authored.waitingTurns) {
    const int owner = owners[piece];
    if (owner < 0 || cancel.cancelled()) continue;
    auto& base = timeline.flights[static_cast<size_t>(owner)];
    if (bm::plan::piecesOf(base, plan).size() == 1 && canApply(base)) {
      auto adjusted = base;
      adjusted.turnFrom = floorYaw(turn) * base.staging.r;
      adjusted.staging.r = adjusted.turnFrom;
      adjusted.staging.t = base.staging.apply(base.pivot) - adjusted.staging.r * base.pivot;
      adjusted.waypoints.front() = adjusted.staging;
      adjusted.turnPhase = -1;
      adjusted.routeTurn.clear();
      adjusted.turnStart = routeDistanceAt(base, base.liftAt);
      adjusted.turnEnd = routeDistanceAt(base, base.pathAt);
      if (adjusted.turnEnd > adjusted.turnStart + 1e-6 && waitingPoseIsClear(model, timeline, world, owners, piece, adjusted, cancel)) {
        base = std::move(adjusted);
        continue;
      }
    }
    notes.push_back(model.pieces()[piece].part + " needs its original waiting orientation to clear the approach.");
  }
}

void retimeAnimation(const bm::Model& model, const bm::plan::Plan& plan, bm::plan::Timeline& timeline,
                     const AnimationAuthoring& authored) {
  std::vector<int> appearances;
  const size_t count = timeline.flights.size();
  if (!count) return;
  appearances.reserve(count);
  std::vector<size_t> last(authored.holds.size(), count);
  for (size_t i = 0; i < count; ++i) {
    const auto& flight = timeline.flights[i];
    const auto& unit = bm::plan::piecesOf(flight, plan);
    if (flight.depth != 0 || unit.empty()) continue;
    const size_t step = static_cast<size_t>(model.pieces()[unit.front()].step);
    if (step < last.size()) last[step] = i;
  }
  std::map<int, int> clock;
  clock.emplace(0, 0);
  int previousSourceEnd = 0, previousEnd = 0, delay = 0;
  const int betweenFlights = static_cast<int>(std::lround(authored.style.gap * authored.style.fps));
  bool skipPause = false;
  // The longest planned pause left after the flight before: set by a step whose pause was chosen.
  int longestPause = -1;
  for (size_t i = 0; i < count; ++i) {
    auto& flight = timeline.flights[i];
    const int sourceStart = flight.startFrame;
    const int sourceEnd = sourceStart + flight.frames;
    appearances.push_back(flight.appearFrame);
    const auto& unit = bm::plan::piecesOf(flight, plan);
    const size_t piece = unit.empty() ? authored.motion.size() : unit.front();
    auto motion = piece < authored.motion.size() ? authored.motion[piece] : AnimationAuthoring::Motion{};
    if (unit.size() > 1 && !authored.groupMotion.empty()) {  // a side build's own move into the model
      std::vector<uint32_t> set(unit.begin(), unit.end());
      std::sort(set.begin(), set.end());
      const MotionFields* foundOwn = nullptr;
      size_t bestSize = SIZE_MAX;
      for (const auto& [pieces, own] : authored.groupMotion) {
        if (pieces == set) {
          foundOwn = &own;
          break;
        }
        if (pieces.size() > set.size() && pieces.size() < bestSize &&
            std::includes(pieces.begin(), pieces.end(), set.begin(), set.end())) {
          foundOwn = &own;
          bestSize = pieces.size();
        }
      }
      if (foundOwn) {
        const auto& own = *foundOwn;
        if (own.time >= 0) motion.time = std::clamp(own.time, 0.25, 4.0);
        if (own.landing >= 0) motion.landing = std::clamp(own.landing, 0.1, 0.7);
        if (own.hover >= 0) motion.hover = std::clamp(own.hover, 0.0, 0.4);
        static constexpr const char* eases[] = {"smooth", "gentle", "soft", "linear"};
        if (own.ease >= 0 && own.ease < 4) bm::plan::parse(eases[own.ease], motion.ease);
      }
    }
    const auto frames = flight.frames > 0 ? std::max(1, static_cast<int>(std::lround(flight.frames * motion.time))) : 0;
    int wait = std::max(0, sourceStart - previousSourceEnd);
    // The pause chosen for the step is the whole of it.
    if (skipPause) wait = delay > 0 ? 0 : std::min(wait, betweenFlights);
    // Other pauses of such a step, where the build leaves it for a while or inside its submodels,
    // are never longer than the one chosen. (A wait may be a frame over the gap from rounding.)
    else if (longestPause >= 0 && wait > betweenFlights + longestPause + 1) wait = betweenFlights + longestPause;
    flight.startFrame = previousEnd + wait + delay;
    retimeFlight(flight, frames, motion);
    previousSourceEnd = sourceEnd;
    previousEnd = flight.startFrame + flight.frames;
    clock[sourceStart] = flight.startFrame;
    if (sourceEnd > sourceStart) clock[sourceEnd] = previousEnd;
    delay = 0;
    skipPause = false;
    const size_t step = piece < model.pieces().size() ? static_cast<size_t>(model.pieces()[piece].step) : last.size();
    if (step < last.size() && last[step] == i && authored.holds[step] >= 0)
      delay = static_cast<int>(std::lround(authored.style.fps * authored.holds[step]));
    if (step < last.size() && last[step] == i && authored.noPause[step]) skipPause = true;
    longestPause = step < last.size() && authored.noPause[step]
                       ? static_cast<int>(std::lround(authored.style.fps * std::max(0.0, authored.holds[step])))
                       : -1;
  }
  const auto remap = [&](int frame) {
    if (frame <= 0) return 0;
    const auto after = clock.lower_bound(frame);
    if (after == clock.end()) return previousEnd + frame - previousSourceEnd;
    if (after == clock.begin() || after->first == frame) return after->second;
    const auto before = std::prev(after);
    const double u = static_cast<double>(frame - before->first) / (after->first - before->first);
    return static_cast<int>(std::lround(std::lerp(before->second, after->second, u)));
  };
  for (size_t i = 0; i < count; ++i)
    timeline.flights[i].appearFrame = std::min(timeline.flights[i].startFrame, remap(appearances[i]));
  for (auto& key : timeline.camera) key.frame = remap(key.frame);
  timeline.frames = previousEnd + std::max(0, timeline.frames - previousSourceEnd) + delay;
  if (authored.style.buildSeconds <= 0 || timeline.frames <= 0) return;

  // Retiming the Build clip never replans its routes. Limit compression so each
  // moving flight still has at least one frame and stays in the planned order.
  double minimumScale = 0;
  for (const auto& flight : timeline.flights)
    if (flight.frames > 0) minimumScale = std::max(minimumScale, 1.0 / flight.frames);
  const double requested = authored.style.buildSeconds * authored.style.fps / timeline.frames;
  const double scale = std::max(minimumScale, requested);
  const auto scaled = [&](int frame) { return static_cast<int>(std::lround(frame * scale)); };
  for (auto& flight : timeline.flights) {
    const int first = scaled(flight.startFrame);
    const int frames = scaled(flight.startFrame + flight.frames) - first;
    flight.startFrame = first;
    flight.appearFrame = scaled(flight.appearFrame);
    retimeFlight(flight, frames, {1.0, -1.0, -1.0, flight.ease});
  }
  for (auto& key : timeline.camera) key.frame = scaled(key.frame);
  timeline.frames = scaled(timeline.frames);
}

}  // namespace bmapp
