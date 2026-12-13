#pragma once
// From a plan to an animation: where each unit waits, how it flies in, when, and a camera.
#include <filesystem>
#include <functional>
#include <memory>
#include <string>
#include <unordered_map>
#include <nlohmann/json.hpp>
#include "bm/connect/connectors.h"
#include "bm/connect/graph.h"
#include "bm/plan/certify.h"
#include "bm/plan/plan.h"
#include "bm/plan/staging.h"

namespace bm::plan {

/// How each leg of a flight is eased, as in the web app: minimum jerk, cosine, quintic, none.
enum class Ease : uint8_t { Smooth, Gentle, Soft, Linear };
double eased(Ease ease, double u);
bool parse(const std::string& name, Ease& out);
/// How a unit gets to its seat. Auto: carried straight there, turning on the way, and only lifted
/// over what stands when that way is not clear. Web: the web app's lift, level across, then down.
/// Arc: up and across as one rounded sweep.
enum class FlightShape : uint8_t { Auto, Web, Arc };
bool parse(const std::string& name, FlightShape& out);  ///< "auto", "web" or "arc"

/// Which planner lays the timeline out. Native: bm's own, which follows the plan's own way in
/// (the default). Legacy: the web app's Standard planner, ported as it is (src/anim/timeline.ts
/// planTimeline) — it derives its own units and order, and picks each way in from connector and
/// slot evidence.
enum class Planner : uint8_t { Native, Legacy };
bool parse(const std::string& name, Planner& out);  ///< "native" or "legacy"

/// Floor position in studs (x, z) and facing in degrees about the vertical axis (+Y down).
struct AssemblySpot {
  double x = 0;      ///< studs (1 stud = 20 LDU)
  double z = 0;      ///< studs (1 stud = 20 LDU)
  double angle = 0;  ///< degrees about vertical axis
};

/// The author's own settings for one side build: a group joined before it goes in. `pieces`
/// (ascending) and `use` name it as a JoinChoice does; it applies to the group of exactly them.
struct SideBuild {
  std::vector<uint32_t> pieces;
  bool use = false;
  bool hasSpot = false;  ///< built on `spot` (studs + degrees, the main model's unmoved frame) when at the side
  AssemblySpot spot;
  double front = -1;     ///< LDU: joined at least this far in front of its way in when at the model; < 0: as near as is clear
  /// The author's way from where it is built to its seat, when built beside the model: its middle's
  /// offsets from where it stands seated (LDU, the model's frame), first to last, without the two
  /// ends. Empty: the planner's.
  std::vector<Vec3> path;
};

struct Style {
  Planner planner = Planner::Native;
  double fps = 30;
  double piecesPerSecond = 2;  ///< how fast the build goes: a flight lasts at least 0.85 of a piece's slot, 0.35 s to 0.9 s, as the web's one by one
  double time = 1;             ///< multiplies every flight's length (2 = twice as slow)
  double gap = 0.05;           ///< seconds between one piece landing and the next leaving
  double stepPause = 0.25;     ///< seconds held where the build moves to its next step (at most a fifth of the build in all)
  bool stepPauses = true;      ///< false: no pause at any step, whatever `stepPause` or a set length says
  /// The video's length as the web sets it (targetSeconds > 0: on), which then decides the
  /// flights and pauses as the web's one-by-one pacing does (src/anim/pacing.ts choosePacing).
  /// Negative intro/build/outro: not set.
  double targetSeconds = 0, introSeconds = -1, buildSeconds = -1, outroSeconds = -1;
  bool heroOrbit = false;
  /// The floor, as in the web app.
  staging::Style floorStyle = staging::Style::Packed;
  staging::Sort floorSort = staging::Sort::Step;
  staging::Sides floorSides = staging::Sides::FrontBack;
  staging::Match floorMatch = staging::Match::Fill;
  double floorAspect = 1;
  Ease ease = Ease::Smooth;
  /// The flight's shape, as above.
  FlightShape shape = FlightShape::Auto;
  /// The way through the air: never closer than `clearance` above anything in the way (a brick),
  /// never faster than `speed`, and into the seat no faster than `seatSpeed` (LDU a second).
  double clearance = 24, speed = 10000, seatSpeed = 400;
  double landing = 0.25;       ///< share of a flight spent on the last leg, into the seat
  double hover = 0.1;          ///< share spent holding still at the start of that leg
  double corner = 20;          ///< LDU: the largest radius its own corners in open air are rounded to (under kExitMargin)
  /// Stage and animate flagged moves (Blocked, NoDirection, NoExit, Budget, AuthoredCrossing)
  /// using a fallback approach into their seat instead of popping them into place with 0 frames.
  bool animateFlagged = false;
  /// Where groups are joined when their own choice (`joins`) does not say: beside the model, or
  /// (joinAtModel) just in front of their way in.
  bool joinAtModel = false;
  std::vector<JoinChoice> joins;
  /// Groups found to have no clear room at the model (buildTimeline sets it for itself).
  std::vector<std::vector<uint32_t>> noRoom;
  /// Optional main-model assembly plane (studs + degrees) and whether loose floor pieces follow it.
  bool hasAssemblySpot = false;
  AssemblySpot assemblySpot;
  bool loosePiecesFollow = true;
  /// Unmoved floor layout override when `!loosePiecesFollow` plans on a spot-shifted model copy.
  bool hasFloorLayoutOverride = false;
  staging::Footprint floorLayoutOverride;
  /// Inverse of the seat shift when `!loosePiecesFollow`, so submodel `buildSpots` stay unmoved.
  Xform spotInverse;
  /// Per-submodel-use build spots (keyed by instance-key prefix or SubItem id), in the main model's
  /// unmoved frame (studs + degrees).
  std::unordered_map<std::string, AssemblySpot> buildSpots;
  /// Per-group settings the author made on the Side builds lane.
  std::vector<SideBuild> sideBuilds;
};

/// One unit's flight. Every pose is a motion from the unit's seat, as in Move::path.
struct Flight {
  uint32_t move = 0;             ///< index into Plan::moves: the top-level move it is, or helps build
  /// What it moves, and the flight of the unit it helps build (-1: none): a unit with moves of its
  /// own (Move::sub) is built piece by piece on its spot on the floor before it flies in, and
  /// its flight carries theirs (motionAt). Empty `pieces`: Plan::moves[move]'s.
  std::vector<uint32_t> pieces;
  int parent = -1;
  int depth = 0;                 ///< how many units it is inside
  Flag flag = Flag::None;
  Vec3 insertion;
  double seatTravel = 0;
  int startFrame = 0, frames = 0;  ///< frames == 0: the unit appears at its seat (a flagged move does not fly)
  int appearFrame = 0;           ///< when its pieces are first shown, waiting on the floor (a flight that does not fly: startFrame)
  /// Frames from startFrame to where the plan's own path begins, and to where the last leg, into
  /// the seat, begins (it ends at rest at startFrame + frames).
  double pathAt = 0, seatAt = 0;
  Xform staging;                 ///< where it waits on the floor
  std::vector<Xform> waypoints;  ///< staging first, seat (identity) last
  std::vector<double> at;        ///< 0..1 for each waypoint; the last leg takes Style::landing
  /// The open-air part as flown, from staging to where the hover begins, its corners rounded:
  /// one ease in, one ease out, no stop between. Empty: every leg eases on its own.
  std::vector<Vec3> air;
  std::vector<double> airAt;     ///< distance along `air` to each point
  std::vector<uint32_t> airLeg;  ///< the waypoint whose pose each point of `air` takes its rotation from
  uint32_t hoverAt = 0;          ///< the waypoint `air` ends at
  /// The flight as flown (empty `route`: the waypoints above). The unit turns about `pivot` (where
  /// its middle is at its seat) and the pivot follows `route` (the unit's frame, as motions are):
  /// motion = [R, c - R * pivot]. It waits turned by `turnFrom` and turns to its seat's way
  /// between `turnStart` and `turnEnd` (distances along the route).
  std::vector<Vec3> route;
  std::vector<double> routeAt;  ///< distance along route to each point
  Vec3 pivot;
  Mat3 turnFrom;
  double turnStart = 0, turnEnd = 0;
  std::vector<double> routeTurn;  ///< how much of its turn is done at each point of route (0..1), eased; empty: by turnStart/turnEnd
  /// The legs as timed: each eased from rest to rest, `frames` long from `start` (frames from
  /// startFrame), over route distances `from` to `to`. The last leg is the one into the seat.
  struct Phase {
    double start = 0, frames = 0, from = 0, to = 0;
  };
  std::vector<Phase> phases;
  /// The leg it turns on, by that leg's own clock (none before it, all of it after); -1: by
  /// distance, as `routeTurn` says.
  int turnPhase = -1;
  Ease ease = Ease::Smooth;
  double liftAt = 0;      ///< frames from startFrame when it has lifted clear of the floor
  double seatFrames = 0;  ///< how long the last leg, into the seat, takes
  bool fallback = false;  ///< no way through the air was found clear: it flies above everything
  int fallbackAt = 0;     ///< why: 1 no join with clear air above it, 2 no clear way across
  bool exitsBelow = false;  ///< the plan's way out ends going down: it goes in from below
  bool atModel = false;     ///< a group joined just in front of its way in, not on a spot beside the model
  bool keptAside = false;   ///< it was to be joined at the model, but there was no clear room there
  bool direct = false;      ///< carried straight to its way in, turning on the way, without lifting
  bool authored = false;    ///< follows the author's own edited flight waypoints directly (not planner-rerouted)
  /// The staging area turned about the model (the web's stagingTurns): degrees about the
  /// vertical through `swingAbout`. It waits swung, and the swing eases out by the start of the
  /// leg into the seat, so it lands as planned. Applied after planning; poseAt plays it.
  double swing = 0;
  Vec3 swingAbout;
  /// Its waiting spot dragged across the floor (the web's floorShift), LDU, after the swing. It
  /// eases out as the swing does, so the piece still lands as planned. Applied after planning.
  Vec3 shift;

  /// The Legacy planner's flight, exactly as the web's Standard planner plays it
  /// (src/anim/timeline.ts flightPose): it leaves `staging`, lifts to `skyY`, crosses to `to`
  /// turned by `entry`, and lowers, or pushes sideways, into the seat. `poseAt` reproduces that
  /// piecewise shape; the route/phases above are unused when this is set.
  struct Legacy {
    Xform from, to, rel;   ///< from/to in the unit's frame; rel: a member's offset within its unit
    bool hasRel = false;
    double skyY = 0, hold = 0;
    Vec3 entry;            ///< the seat minus where the push in starts (the way in, negated)
    bool stationary = false;
    bool hasStyle = false; ///< the web styles the landing (motionStyle.landingWarp); else its shape clock
    double landing = 0.25, hover = 0.1;
  };
  bool hasLegacy = false;
  Legacy legacy;
};

struct CameraKey {
  int frame = 0;
  Vec3 target;
  double distance = 0, azimuth = 0, elevation = 0;  ///< radians
};

struct Timeline {
  std::vector<Flight> flights;  ///< in the order played: one per move, a unit's own build before it
  std::vector<CameraKey> camera;  ///< one per second
  int frames = 0;
  /// Rigid world transform of the whole scene (when `assemblySpot` is set with `loosePiecesFollow`).
  Xform sceneTransform;
  /// Right-side transform mapping unmoved model coordinates into seated coordinates (when
  /// `assemblySpot` is set with `!loosePiecesFollow`).
  Xform seatTransform;
};

/// Rigid Y-rotation + XZ floor translation placing `box`'s footprint centre at `spot` (studs, deg).
Xform assemblySpotTransform(const AssemblySpot& spot, const Box& box);

/// Staging is the web app's floor: bands round the model, each unit built on a spot of its own
/// beside it with bands of its own. A piece waits turned as it is drawn (its part's own way up);
/// it lifts, turns on the way, crosses just above what is in its way (built, waiting, on a
/// spot), joins the plan's path as low as it can, and follows it into the seat.
/// The floor and easing a project (.brickmotion) was saved with in the web app; defaults for
/// anything else, or anything it does not say.
Style styleOf(const std::filesystem::path& project);

class FlightCheckCache {
 public:
  FlightCheckCache();
  ~FlightCheckCache();
  FlightCheckCache(const FlightCheckCache&) = delete;
  FlightCheckCache& operator=(const FlightCheckCache&) = delete;

  /// Reuse a checked set of samples with exactly the same geometry and obstacle poses.
  /// A cache belongs to one serialized planning workspace and its shape cache.
  bool validate(std::vector<uint64_t> input, const std::function<bool()>& check, const CancelToken* cancel = nullptr);
  size_t hits() const;

 private:
  struct State;
  std::unique_ptr<State> state_;
};

/// `connectors` and `graph` are the LDCad connector data the Legacy planner needs (the web reads
/// the same data off its Assembly). Given them, `style.planner == Planner::Legacy` builds the web's
/// own animation; without them, the Legacy planner falls back to the native one.
Timeline buildTimeline(const Model& model, ldraw::PartCache& parts, const Plan& plan, const Style& style = {}, Vec3 down = {0, 1, 0},
                       connect::ConnectorDb* connectors = nullptr, connect::Graph* graph = nullptr,
                       collide::ShapeCache* sharedShapes = nullptr, const CancelToken* cancel = nullptr,
                       FlightCheckCache* previousChecks = nullptr, collide::TravelCache* sharedTravel = nullptr);

/// The unit's motion from its seat at a frame: staging before its flight, the seat after it.
Xform poseAt(const Flight& flight, int frame);
/// The same between frames.
Xform poseAt(const Flight& flight, double frame);
/// Whether a flight's pieces are shown at a frame.
bool shownAt(const Flight& flight, double frame);
/// Each piece's innermost flight (-1: none), indexed like Model::pieces().
std::vector<int> owners(const Timeline& timeline, const Plan& plan, size_t pieces);

/// A flight's motion in the model at a frame: its own (poseAt), carried by the flights of the
/// units it helps build.
Xform motionAt(const Timeline& timeline, size_t flight, double frame);

/// The pieces a flight moves (Flight::pieces, or its move's).
const std::vector<uint32_t>& piecesOf(const Flight& flight, const Plan& plan);

/// Where the unit's flight takes it, start to seat, as straight segments: the corners of its
/// straight legs, and points at most `spacing` LDU apart along anything curved. What poseAt plays
/// lies on these segments.
std::vector<Vec3> playedPath(const Flight& flight, double spacing);

/// The plan for tools and tests: every move with its pieces' ids, axis, path, flag and, when a
/// certificate is given, whether it is certified.
nlohmann::json toJson(const Plan& plan, const Certificate* certificate, const Model& model);
nlohmann::json toJson(const Timeline& timeline);
/// The corrections as JSON: per piece its id, part, what holds it, the offset and turn, the
/// placement in the file and where it belongs (row-major rotation, then translation), applied or why not.
nlohmann::json toJson(const std::vector<connect::Correction>& corrections, const Model& model);

}  // namespace bm::plan
