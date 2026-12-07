#include "bm/plan/plan.h"

#include <algorithm>
#include <limits>
#include <chrono>
#include <cmath>
#include <functional>
#include <map>
#include <numeric>
#include <optional>
#include <set>
#include <unordered_map>
#include "bm/plan/tolerances.h"
#include "blocker_index.h"

namespace bm::plan {

bool parse(std::string_view text, Order& out) {
  if (text == "reverse") return out = Order::Reverse, true;
  if (text == "forward") return out = Order::Forward, true;
  return false;
}

std::vector<int> stepsOf(const Piece& piece) {
  if (!piece.steps.empty()) return piece.steps;
  std::vector<int> out;
  size_t at = 0;
  while (at <= piece.id.size()) {
    const size_t slash = piece.id.find('/', at);
    const std::string level = piece.id.substr(at, slash == std::string::npos ? std::string::npos : slash - at);
    const size_t colon = level.find(':');
    if (colon == std::string::npos || colon == 0 || level.find_first_not_of("0123456789") != colon) return {piece.step};
    out.push_back(std::atoi(level.c_str()));
    if (slash == std::string::npos) break;
    at = slash + 1;
  }
  if (out.empty()) return {piece.step};
  return out;
}

bool carriesZone(const connect::Release& release, Vec3 direction) {
  if (release.kind != connect::ReleaseKind::Across) return true;
  return length(direction) > 0 && std::abs(dot(normalized(direction), release.axis)) >= kReleaseAgree;
}

bool laterSteps(const std::vector<int>& a, const std::vector<int>& b) {
  for (size_t i = 0; i < a.size() && i < b.size(); i++)
    if (a[i] != b[i]) return a[i] > b[i];
  return a.size() < b.size();
}
namespace {

Unit growUnitAllowed(const Context& ctx, uint32_t piece, const collide::World::Present* present, const std::vector<uint8_t>* allowed, std::vector<uint32_t>* read) {
  auto there = [&](uint32_t p) {
    if (read) read->push_back(p);
    return !present || (p < present->size() && (*present)[p]);
  };
  Unit unit{{piece}};
  // What leaveDirections looks at: the unit's pieces and what they are joined to.
  auto noting = [&](Unit u) {
    if (read)
      for (uint32_t p : u.pieces) {
        read->push_back(p);
        for (uint32_t ci : ctx.connectionsOf[p]) read->push_back(ctx.graph.connections[ci].a == p ? ctx.graph.connections[ci].b : ctx.graph.connections[ci].a);
      }
    return u;
  };
  while (static_cast<int>(unit.pieces.size()) < kMaxGroup) {
    if (unit.pieces.size() > 1 && !leaveDirections(ctx, unit, present).empty()) return noting(unit);
    // The neighbour that ties it down least to the rest: the one with the fewest other joints.
    uint32_t best = UINT32_MAX;
    size_t bestTies = 0;
    for (uint32_t p : unit.pieces)
      for (uint32_t ci : ctx.connectionsOf[p]) {
        const connect::Connection& c = ctx.graph.connections[ci];
        const uint32_t other = c.a == p ? c.b : c.a;
        if (allowed && (other >= allowed->size() || !(*allowed)[other])) continue;
        if (!there(other) || std::binary_search(unit.pieces.begin(), unit.pieces.end(), other) || c.zoneCount == 0) continue;
        size_t ties = 0;
        for (uint32_t cj : ctx.connectionsOf[other]) {
          const connect::Connection& d = ctx.graph.connections[cj];
          const uint32_t far = d.a == other ? d.b : d.a;
          if (there(far) && !std::binary_search(unit.pieces.begin(), unit.pieces.end(), far)) ties++;
        }
        if (best == UINT32_MAX || ties < bestTies || (ties == bestTies && other < best)) best = other, bestTies = ties;
      }
    if (best == UINT32_MAX) break;
    unit.pieces.insert(std::upper_bound(unit.pieces.begin(), unit.pieces.end(), best), best);
  }
  const bool leaves = unit.pieces.size() > 1 && !leaveDirections(ctx, unit, present).empty();
  noting(unit);
  return leaves ? unit : Unit{};
}

using collide::World;
using connect::Connection;

Unit unitOf(std::vector<uint32_t> pieces) {
  std::sort(pieces.begin(), pieces.end());
  pieces.erase(std::unique(pieces.begin(), pieces.end()), pieces.end());
  return {std::move(pieces)};
}

/// Whether the present pieces of `set`, without `unit`, are still joined to each other.
bool staysJoined(const Context& ctx, const std::vector<uint32_t>& set, const World::Present& present, const Unit& unit, std::vector<uint32_t>& stack, std::vector<uint8_t>& seen) {
  uint32_t start = UINT32_MAX;
  size_t left = 0;
  for (uint32_t p : set) {
    if (!present[p] || std::binary_search(unit.pieces.begin(), unit.pieces.end(), p)) continue;
    if (start == UINT32_MAX) start = p;
    left++;
  }
  if (left <= 1) return true;
  std::fill(seen.begin(), seen.end(), 0);
  for (uint32_t p : unit.pieces) seen[p] = 1;
  stack.assign(1, start);
  seen[start] = 1;
  size_t reached = 0;
  while (!stack.empty()) {
    const uint32_t p = stack.back();
    stack.pop_back();
    reached++;
    for (uint32_t ci : ctx.connectionsOf[p]) {
      const Connection& c = ctx.graph.connections[ci];
      const uint32_t other = c.a == p ? c.b : c.a;
      if (seen[other] || !present[other]) continue;
      seen[other] = 1;
      stack.push_back(other);
    }
  }
  return reached == left;
}

/// The same question, asked of a set whose present pieces are joined to each other and to
/// nothing else present. Then what is left is joined exactly when the pieces the unit touches
/// are joined to each other without it: any way between two pieces that went through the unit
/// can go round it instead, from where it went in to where it came out. So the search starts
/// from those pieces at once, a step from each in turn, and searches that meet go on as one
/// until all have met; one that runs out of pieces to reach first has found pieces held to the
/// rest only through the unit. That costs what the smaller side of a cut costs, not the whole set.
class Joined {
 public:
  Joined(const Context& ctx, size_t n) : ctx_(ctx), mark_(n, 0), from_(n, 0) {}

  /// Whether the present pieces of the set stay joined without `unit` (all of whose pieces are
  /// present), `leftAfter` of them being left; nothing if it cannot tell (the unit touches
  /// nothing present).
  std::optional<bool> without(const World::Present& present, const Unit& unit, size_t leftAfter) {
    if (leftAfter <= 1) return true;
    if (++stamp_ == 0) {
      std::fill(mark_.begin(), mark_.end(), 0);
      stamp_ = 1;
    }
    for (uint32_t p : unit.pieces) mark_[p] = stamp_, from_[p] = kUnit;
    parent_.clear();
    size_t searches = 0;
    for (uint32_t p : unit.pieces)
      for (uint32_t ci : ctx_.connectionsOf[p]) {
        const uint32_t q = other(ci, p);
        if (!present[q] || mark_[q] == stamp_) continue;
        mark_[q] = stamp_, from_[q] = static_cast<uint32_t>(searches);
        if (fronts_.size() <= searches) fronts_.emplace_back();
        fronts_[searches].assign(1, q);
        parent_.push_back(static_cast<uint32_t>(searches));
        searches++;
      }
    if (searches == 0) return std::nullopt;
    size_t apart = searches;
    while (apart > 1) {
      for (uint32_t s = 0; s < searches && apart > 1; s++) {
        if (parent_[s] != s) continue;  // gone on as part of another
        std::vector<uint32_t>& front = fronts_[s];
        if (front.empty()) return false;  // all it can reach is held to the rest only through the unit
        const uint32_t p = front.back();
        front.pop_back();
        for (uint32_t ci : ctx_.connectionsOf[p]) {
          const uint32_t q = other(ci, p);
          if (!present[q]) continue;
          if (mark_[q] != stamp_) {
            mark_[q] = stamp_, from_[q] = s;
            front.push_back(q);
            continue;
          }
          if (from_[q] == kUnit) continue;
          const uint32_t t = root(from_[q]);
          if (t == s) continue;
          parent_[t] = s;  // they meet: one search from here on
          front.insert(front.end(), fronts_[t].begin(), fronts_[t].end());
          fronts_[t].clear();
          apart--;
        }
      }
    }
    return true;
  }

 private:
  static constexpr uint32_t kUnit = UINT32_MAX;
  uint32_t other(uint32_t ci, uint32_t p) const {
    const Connection& c = ctx_.graph.connections[ci];
    return c.a == p ? c.b : c.a;
  }
  uint32_t root(uint32_t s) {
    while (parent_[s] != s) s = parent_[s] = parent_[parent_[s]];
    return s;
  }
  const Context& ctx_;
  std::vector<uint32_t> mark_, from_;  // per piece: the search that reached it (when mark_ is stamp_)
  uint32_t stamp_ = 0;
  std::vector<uint32_t> parent_;  // per search: the one it went on as
  std::vector<std::vector<uint32_t>> fronts_;
};

struct AuthoredOrder {
  std::vector<uint8_t> forced;
  std::vector<uint8_t> inPinChain;
  std::vector<std::vector<uint32_t>> removeFirst;
  std::vector<std::vector<uint32_t>> mustPrecede;
  std::vector<std::vector<std::vector<uint32_t>>> chains;
  std::vector<std::vector<std::pair<uint32_t, uint32_t>>> pieceChains;

  AuthoredOrder(size_t n, const Constraints* authored)
      : forced(n, 0), inPinChain(n, 0), removeFirst(n), mustPrecede(n), pieceChains(n) {
    if (!authored) return;
    for (uint32_t p : authored->forced)
      if (p < n) forced[p] = 1;
    for (const auto& [first, second] : authored->after)
      if (first < n && second < n && first != second) {
        removeFirst[first].push_back(second);
        mustPrecede[second].push_back(first);
      }
    auto addChain = [&](const std::vector<std::vector<uint32_t>>& rawBuckets, bool markForced) {
      std::vector<std::vector<uint32_t>> clean;
      for (const auto& bucket : rawBuckets) {
        std::vector<uint32_t> valid;
        for (uint32_t p : bucket)
          if (p < n) valid.push_back(p);
        std::sort(valid.begin(), valid.end());
        valid.erase(std::unique(valid.begin(), valid.end()), valid.end());
        if (!valid.empty()) clean.push_back(std::move(valid));
      }
      if (clean.size() <= 1) return;
      const uint32_t ci = static_cast<uint32_t>(chains.size());
      for (uint32_t bi = 0; bi < clean.size(); ++bi) {
        for (uint32_t p : clean[bi]) {
          inPinChain[p] = 1;
          if (markForced) forced[p] = 1;
          pieceChains[p].emplace_back(ci, bi);
        }
      }
      chains.push_back(std::move(clean));
    };
    for (const std::vector<uint32_t>& order : authored->pinned) {
      std::vector<std::vector<uint32_t>> buckets;
      buckets.reserve(order.size());
      for (uint32_t p : order)
        if (p < n) buckets.push_back({p});
      addChain(buckets, true);
    }
    for (const auto& buckets : authored->ordered) addChain(buckets, false);
  }

  bool anyConstrained(const Unit& u) const {
    for (uint32_t p : u.pieces)
      if (inPinChain[p] || forced[p] || !removeFirst[p].empty() || !mustPrecede[p].empty()) return true;
    return false;
  }

  bool metForwardPiece(uint32_t p, const World::Present& placed, const std::vector<uint8_t>& active) const {
    for (uint32_t first : mustPrecede[p])
      if (active[first] && !placed[first]) return false;
    for (const auto& [ci, bi] : pieceChains[p]) {
      const auto& chain = chains[ci];
      for (size_t b2 = 0; b2 < bi; ++b2)
        for (uint32_t first : chain[b2])
          if (active[first] && !placed[first]) return false;
    }
    return true;
  }

  bool metForwardUnit(const Unit& u, const World::Present& placed, const std::vector<uint8_t>& active) const {
    for (uint32_t p : u.pieces) {
      for (uint32_t first : mustPrecede[p])
        if (active[first] && !placed[first] && !std::binary_search(u.pieces.begin(), u.pieces.end(), first)) return false;
      for (const auto& [ci, bi] : pieceChains[p]) {
        const auto& chain = chains[ci];
        for (size_t b2 = 0; b2 < bi; ++b2)
          for (uint32_t first : chain[b2])
            if (active[first] && !placed[first] && !std::binary_search(u.pieces.begin(), u.pieces.end(), first)) return false;
      }
    }
    return true;
  }
};

struct Sequencer {
  Context& ctx;  // its floor is a sub-assembly's own while that is taken apart
  const Units& units;
  const Options& options;
  const AuthoredOrder& authored;
  JobPool& pool;
  std::chrono::steady_clock::time_point started;
  size_t extractions = 0;
  bool stopped = false;

  static bool hasFlaggedMove(const Plan& plan) {
    for (const Move& m : plan.moves)
      if (!flown(m.flag)) return true;
    for (const Plan& sub : plan.subs)
      if (hasFlaggedMove(sub)) return true;
    return false;
  }

  static size_t countFlagged(const Plan& plan) {
    size_t n = 0;
    for (const Move& m : plan.moves)
      if (!flown(m.flag)) n++;
    for (const Plan& sub : plan.subs) n += countFlagged(sub);
    return n;
  }

  bool outOfTime() {
    if (stopped) return true;
    if (options.cancel && options.cancel->cancelled()) stopped = true;
    if (options.budgetSeconds > 0 && std::chrono::duration<double>(std::chrono::steady_clock::now() - started).count() > options.budgetSeconds) stopped = true;
    return stopped;
  }
  bool apart(const std::vector<uint32_t>& pieces, UnitSource source) const {
    return options.authored && keptApart(options.authored->joins, ctx.model, pieces, source);
  }
  bool hasAuthoredFlight(uint32_t piece) const {
    return options.authored && piece < options.authored->flight.size() && options.authored->flight[piece].size() >= 2;
  }
  bool explicitUnit(const std::vector<uint32_t>& pieces, UnitSource source) const {
    if (!options.authored) return false;
    const JoinChoice* c = joinChoice(options.authored->joins, ctx.model, pieces, source);
    if (!c || c->join == Join::Apart) return false;
    return c->use ? c->explicitJoin : c->custom;
  }
  Vec3 authoredAxis(uint32_t piece) const {
    if (!options.authored || piece >= options.authored->insertionAxis.size()) return {};
    return options.authored->insertionAxis[piece];
  }

  /// Takes `set` (joined pieces, or all of a unit's) apart; `out` gets the moves in build order.
  /// `depth` bounds how far units of units go.
  void takeApart(const std::vector<uint32_t>& set, Plan& out, int depth, const World::Present* built = nullptr) {
    const size_t n = ctx.model.pieces().size();
    // A unit is built on its own, standing on the table: its floor is its own lowest, and
    // nothing of it goes in from under that.
    struct Floor {
      Context& ctx;
      double was;
      ~Floor() { ctx.floor = was; }
    } floorGuard{ctx, ctx.floor};
    if (depth > 0) {
      double lowest = -std::numeric_limits<double>::infinity();
      for (uint32_t p : set) {
        const Box& b = ctx.world.box(p);
        if (b.empty()) continue;
        for (int c = 0; c < 8; c++) lowest = std::max(lowest, dot(ctx.down, Vec3{c & 1 ? b.max.x : b.min.x, c & 2 ? b.max.y : b.min.y, c & 4 ? b.max.z : b.min.z}));
      }
      if (std::isfinite(lowest)) ctx.floor = lowest;
    }
    // What was built before this set stands where it is the whole time, in the way like anything else.
    World::Present present = built ? *built : World::Present(n, 0);
    Box bounds;
    for (uint32_t p = 0; p < n; p++)
      if (present[p]) bounds.merge(ctx.world.box(p));
    Vec3 centre{};
    for (uint32_t p : set) {
      present[p] = 1;
      bounds.merge(ctx.world.box(p));
    }
    if (!bounds.empty()) centre = (bounds.min + bounds.max) * 0.5;
    size_t left = set.size();
    std::vector<Extraction> single(n);
    std::vector<std::vector<int>> stepKey(n);  // each piece's steps, level by level
    for (uint32_t p = 0; p < n; p++) stepKey[p] = stepsOf(ctx.model.pieces()[p]);
    BlockerIndex blockerIndex(n);
    std::vector<uint8_t> dirty(n, 0), seen(n, 0), reason(n, 0);  // dirty: 1 its mates changed, 2 it must be tried again
    std::vector<uint8_t> deferred(n, 0);  // could not leave with its step: goes in before it
    std::vector<uint32_t> stack, todo;
    for (uint32_t p : set) dirty[p] = 2;
    // Whether the set's pieces are joined to each other and to nothing else present. Every piece
    // taken out leaves them so (only what stays joined is taken), and then Joined can tell.
    std::vector<uint8_t> inSet(n, 0);
    for (uint32_t p : set) inSet[p] = 1;
    bool joinedAlone = !set.empty();
    bool anchoredToBuilt = false;
    for (uint32_t p : set)
      for (uint32_t ci : ctx.connectionsOf[p]) {
        const Connection& c = ctx.graph.connections[ci];
        const uint32_t other = c.a == p ? c.b : c.a;
        if (present[other] && !inSet[other]) {
          joinedAlone = false;
          if (built && (*built)[other]) anchoredToBuilt = true;
        }
      }
    if (joinedAlone) {
      std::fill(seen.begin(), seen.end(), 0);
      stack.assign(1, set.front());
      seen[set.front()] = 1;
      size_t reached = 0;
      while (!stack.empty()) {
        const uint32_t p = stack.back();
        stack.pop_back();
        reached++;
        for (uint32_t ci : ctx.connectionsOf[p]) {
          const Connection& c = ctx.graph.connections[ci];
          const uint32_t other = c.a == p ? c.b : c.a;
          if (seen[other] || !inSet[other]) continue;
          seen[other] = 1;
          stack.push_back(other);
        }
      }
      joinedAlone = reached == set.size();
    }
    Joined cuts(ctx, n);
    auto oneLeft = [&](const Unit& u) {  // what is left without `u` is one joined whole
      if (joinedAlone && std::all_of(u.pieces.begin(), u.pieces.end(), [&](uint32_t q) { return inSet[q] != 0; }))
        if (const std::optional<bool> known = cuts.without(present, u, left - u.pieces.size())) return *known;
      return staysJoined(ctx, set, present, u, stack, seen);
    };
    // What rests on the table: matches certify.cpp (the model's floor at depth 0, or the
    // sub-assembly's own lowest at depth > 0, which ctx.floor was already updated to above).
    constexpr double kOnTable = 0.5;  // LDU
    auto bottomOf = [&](uint32_t p) {
      const Box& b = ctx.world.box(p);
      double hi = -std::numeric_limits<double>::infinity();
      for (int c = 0; c < 8; c++) hi = std::max(hi, dot(ctx.down, Vec3{c & 1 ? b.max.x : b.min.x, c & 2 ? b.max.y : b.min.y, c & 4 ? b.max.z : b.min.z}));
      return hi;
    };
    std::vector<uint8_t> onTable(n, 0), anchored(n, 0);
    size_t anchoredLeft = 0;
    for (uint32_t p : set) {
      if (!ctx.world.box(p).empty() && bottomOf(p) >= ctx.floor - kOnTable) onTable[p] = 1;
      if (onTable[p] || authored.forced[p] || (set.size() > 1 && ctx.connectionsOf[p].empty())) {
        anchored[p] = 1;
        if (present[p]) anchoredLeft++;
      }
    }
    // Every group of what is left rests on the table (or on `built` when anchored, or holds a
    // forced root piece): groups may stand apart, none may hang in the air.
    auto allRest = [&](const Unit& u) {
      std::fill(seen.begin(), seen.end(), 0);
      for (uint32_t q : u.pieces) seen[q] = 1;
      for (uint32_t start : set) {
        if (!present[start] || seen[start]) continue;
        bool rests = false;
        stack.assign(1, start);
        seen[start] = 1;
        while (!stack.empty()) {
          const uint32_t p = stack.back();
          stack.pop_back();
          rests = rests || anchored[p];
          for (uint32_t ci : ctx.connectionsOf[p]) {
            const Connection& c = ctx.graph.connections[ci];
            const uint32_t other = c.a == p ? c.b : c.a;
            if (anchoredToBuilt && built && (*built)[other] && !inSet[other]) {
              rests = true;
              continue;
            }
            if (seen[other] || !present[other] || !inSet[other]) continue;
            seen[other] = 1;
            stack.push_back(other);
          }
        }
        if (!rests) return false;
      }
      return true;
    };
    // Whether `u` itself lands supported onto `present \ u` (on the table, forced, or joined to it).
    auto unitAnchored = [&](const Unit& u) {
      for (uint32_t p : u.pieces) {
        if (anchored[p]) return true;
        for (uint32_t ci : ctx.connectionsOf[p]) {
          const Connection& c = ctx.graph.connections[ci];
          const uint32_t other = c.a == p ? c.b : c.a;
          if (present[other] && !std::binary_search(u.pieces.begin(), u.pieces.end(), other)) return true;
        }
      }
      return false;
    };
    // Whether `u` may be taken now. What is built stands on the table or is held by what does;
    // only when nothing can be taken so (`relaxed`) is what is left only kept joined, as before.
    bool relaxed = false;
    auto joined = [&](const Unit& u) {
      if (anchoredToBuilt) return unitAnchored(u) && (u.pieces.size() >= left || allRest(u));
      if (u.pieces.size() >= left) return true;
      size_t resting = anchoredLeft;
      for (uint32_t q : u.pieces) resting -= (anchored[q] && present[q]) ? 1 : 0;
      if (oneLeft(u)) return relaxed || resting > 0;
      return resting > 0 && allRest(u);
    };
    // Track present counts per authored bucket chain for O(1) single-piece ordering checks.
    std::vector<std::vector<uint32_t>> chainPresent(authored.chains.size());
    std::vector<int> chainHigh(authored.chains.size(), -1);
    for (size_t ci = 0; ci < authored.chains.size(); ++ci) {
      chainPresent[ci].resize(authored.chains[ci].size(), 0);
      for (size_t bi = 0; bi < authored.chains[ci].size(); ++bi) {
        for (uint32_t q : authored.chains[ci][bi])
          if (present[q]) chainPresent[ci][bi]++;
        if (chainPresent[ci][bi] > 0) chainHigh[ci] = static_cast<int>(bi);
      }
    }
    auto free = [&](const Unit& u) {
      if (u.pieces.size() == 1) {
        const uint32_t p = u.pieces[0];
        for (uint32_t later : authored.removeFirst[p])
          if (present[later]) return false;
        for (const auto& [ci, bi] : authored.pieceChains[p])
          if (chainHigh[ci] > static_cast<int>(bi)) return false;
        return true;
      }
      for (uint32_t p : u.pieces) {
        for (uint32_t later : authored.removeFirst[p])
          if (present[later] && !std::binary_search(u.pieces.begin(), u.pieces.end(), later)) return false;
        for (const auto& [ci, bi] : authored.pieceChains[p]) {
          const int hi = chainHigh[ci];
          for (int b2 = static_cast<int>(bi) + 1; b2 <= hi; ++b2) {
            if (chainPresent[ci][static_cast<size_t>(b2)] == 0) continue;
            for (uint32_t later : authored.chains[ci][static_cast<size_t>(b2)])
              if (present[later] && !std::binary_search(u.pieces.begin(), u.pieces.end(), later)) return false;
          }
        }
      }
      return true;
    };
    std::vector<Move> removed;  // in the order taken off
    const Piece* last = nullptr;
    // An attempt that failed fails again for as long as everything that stopped it and every
    // mate it had are still there: pieces only ever leave. Such attempts are kept, with when
    // they were made, and not made again until one of those has gone.
    struct Tried {
      Extraction found;
      uint32_t when = 0;  // 0: never tried
    };
    std::vector<uint32_t> removedAt(n, 0);  // the round a piece left in
    uint32_t round = 1;
    std::vector<Tried> turnedBefore(n);
    std::map<std::vector<uint32_t>, Tried> togetherBefore;
    // A unit grown from a piece is the same again for as long as every piece whose presence the
    // growing looked at is as it was.
    struct Grown {
      Unit unit;
      uint32_t when = 0;          // 0: never grown
      std::vector<uint32_t> read;  // the pieces it looked at
    };
    std::vector<Grown> grownBefore(n);
    auto stillHolds = [&](const Unit& u, const Tried& t) {
      if (t.when == 0) return false;
      if (t.found.ok) return true;  // what could leave still can
      for (uint32_t stop : t.found.stoppedBy)
        if (removedAt[stop] >= t.when) return false;
      for (uint32_t p : u.pieces)
        for (uint32_t ci : ctx.connectionsOf[p]) {
          const Connection& c = ctx.graph.connections[ci];
          if (removedAt[c.a == p ? c.b : c.a] >= t.when) return false;
        }
      return true;
    };
    auto take = [&](Unit unit, UnitSource source, const Extraction& e, Flag flag) {
      Move m;
      m.unit = std::move(unit);
      m.source = source;
      m.insertion = -e.direction;
      m.seatTravel = e.seatTravel;
      m.path = flag == Flag::None ? e.path : std::vector<Xform>{};
      m.flag = flag;
      m.blocker = e.blocker;
      if (joinedAlone && !oneLeft(m.unit)) joinedAlone = false;  // groups standing apart: Joined cannot tell now
      relaxed = false;
      for (uint32_t p : m.unit.pieces) {
        if (anchored[p] && present[p]) anchoredLeft--;
        if (present[p]) {
          for (const auto& [ci, bi] : authored.pieceChains[p]) {
            if (chainPresent[ci][bi] > 0) chainPresent[ci][bi]--;
            while (chainHigh[ci] >= 0 && chainPresent[ci][static_cast<size_t>(chainHigh[ci])] == 0) chainHigh[ci]--;
          }
        }
        present[p] = 0;
        removedAt[p] = round;
        left--;
        for (uint32_t ci : ctx.connectionsOf[p]) {
          const Connection& c = ctx.graph.connections[ci];
          const uint32_t other = c.a == p ? c.b : c.a;
          if (present[other] && !dirty[other]) dirty[other] = 1;  // its mates have changed: perhaps its directions too
        }
      }
      for (uint32_t removedPiece : m.unit.pieces)
        blockerIndex.blockerRemoved(removedPiece, [&](uint32_t q) {
          if (present[q] && !single[q].ok)
            dirty[q] = 2;  // a known obstacle was removed: retry its extraction
        });
      round++;
      last = &ctx.model.pieces()[m.unit.pieces.front()];
      removed.push_back(std::move(m));
    };
    // The reverse of how it should be built. Within a step: what leaves upward first (it goes in
    // from above), then continuing the run of its submodel, then top first, outside first.
    auto ranked = [&](uint32_t a, uint32_t b) {
      const Piece &pa = ctx.model.pieces()[a], &pb = ctx.model.pieces()[b];
      const bool ua = single[a].ok && dot(single[a].direction, -ctx.down) > 0.5, ub = single[b].ok && dot(single[b].direction, -ctx.down) > 0.5;
      if (ua != ub) return ua;
      if (last) {
        const bool ra = pa.path == last->path, rb = pb.path == last->path;
        if (ra != rb) return ra;
      }
      const Box &ba = ctx.world.box(a), &bb = ctx.world.box(b);
      const double ha = -dot(ctx.down, (ba.min + ba.max) * 0.5), hb = -dot(ctx.down, (bb.min + bb.max) * 0.5);
      if (std::abs(ha - hb) > 1) return ha > hb;
      auto radial = [&](const Box& box) {
        const Vec3 v = (box.min + box.max) * 0.5 - centre;
        return length(v - ctx.down * dot(v, ctx.down));
      };
      const double oa = radial(ba), ob = radial(bb);
      if (std::abs(oa - ob) > 1) return oa > ob;
      return a < b;
    };
    // Across steps (only when the latest step has nothing that can leave): later steps first.
    auto before = [&](uint32_t a, uint32_t b) {
      if (stepKey[a] != stepKey[b]) return laterSteps(stepKey[a], stepKey[b]);
      return ranked(a, b);
    };
    // Pieces that go in together, tried as one; false if they cannot leave now.
    std::vector<int> frontier;
    std::set<std::vector<uint32_t>> rejectedGrown;
    std::map<std::vector<uint32_t>, Plan> validatedSubs;
    auto together = [&](const Unit& u, UnitSource source) {
      if (!std::all_of(u.pieces.begin(), u.pieces.end(), [&](uint32_t q) { return inSet[q] != 0 && present[q] != 0; })) return false;
      if (apart(u.pieces, source)) return false;
      const bool explicitReq = explicitUnit(u.pieces, source);
      if (!explicitReq && source != UnitSource::Authored &&
          std::any_of(u.pieces.begin(), u.pieces.end(), [&](uint32_t q) { return hasAuthoredFlight(q); }))
        return false;
      const bool mustClean = !explicitReq && (options.cleanGrownUnits || authored.anyConstrained(u));
      if (mustClean && source == UnitSource::Grown && rejectedGrown.count(u.pieces)) return false;
      const auto known = togetherBefore.find(u.pieces);
      if (known != togetherBefore.end() && !known->second.found.ok && stillHolds(u, known->second)) return false;
      if (!free(u) || !joined(u)) return false;
      Tried& tried = togetherBefore[u.pieces];
      if (!stillHolds(u, tried)) {
        tried = {extract(ctx, u, &present, bounds, {}, explicitReq), round};
        extractions++;
      }
      const Extraction e = tried.found;
      if (!e.ok) return false;
      if (mustClean && source == UnitSource::Grown && depth < 4) {
        Plan sub;
        takeApart(u.pieces, sub, depth + 1);
        if (hasFlaggedMove(sub)) {
          rejectedGrown.insert(u.pieces);
          return false;
        }
        validatedSubs[u.pieces] = std::move(sub);
      }
      uint32_t stuck = UINT32_MAX;
      for (uint32_t q : u.pieces)
        if (source != UnitSource::Authored && !explicitReq && stuck == UINT32_MAX && !single[q].ok) stuck = q;
      const uint32_t stuckBy = stuck == UINT32_MAX ? UINT32_MAX : single[stuck].blocker;
      const Flag stuckWhy = stuck == UINT32_MAX ? Flag::None : single[stuck].why;
      take(u, source, e, Flag::None);
      removed.back().stuck = stuck, removed.back().stuckBy = stuckBy, removed.back().stuckWhy = stuckWhy;
      return true;
    };
    auto whole = [&](const Unit& u, bool allowFull = false) {
      const bool allowEqual = anchoredToBuilt || (allowFull && depth == 0 && set.size() < n);
      return (allowEqual ? u.pieces.size() <= left : u.pieces.size() < left) &&
             std::all_of(u.pieces.begin(), u.pieces.end(), [&](uint32_t q) { return inSet[q] != 0 && present[q] != 0; });
    };
    // The unit grown from `p`, kept while nothing it looked at has changed.
    auto grownFrom = [&](uint32_t p) -> const Unit& {
      Grown& grown = grownBefore[p];
      if (grown.when == 0 || std::any_of(grown.read.begin(), grown.read.end(), [&](uint32_t q) { return removedAt[q] >= grown.when; })) {
        grown.read.clear();
        grown.unit = growUnitAllowed(ctx, p, &present, anchoredToBuilt ? &inSet : nullptr, &grown.read);
        std::sort(grown.read.begin(), grown.read.end());
        grown.read.erase(std::unique(grown.read.begin(), grown.read.end()), grown.read.end());
        grown.when = round;
      }
      return grown.unit;
    };
    // The one-turn ways out of `pieces` that need one, tried again only when something changed.
    auto turnAll = [&](const std::vector<uint32_t>& pieces) {
      std::vector<uint32_t> again;
      for (uint32_t p : pieces)
        if (single[p].why == Flag::NoExit && !stillHolds(unitOf({p}), turnedBefore[p])) again.push_back(p);
      pool.parallelFor(again.size(), [&](size_t i) { turnedBefore[again[i]] = {extract(ctx, unitOf({again[i]}), &present, bounds, authoredAxis(again[i]), true), round}; });
      extractions += again.size();
    };
    auto takeTurned = [&](const std::vector<uint32_t>& pieces) {
      for (uint32_t p : pieces) {
        if (single[p].why != Flag::NoExit) continue;
        const Unit u = unitOf({p});
        const Extraction& turned = turnedBefore[p].found;
        if (!turned.ok || !free(u) || !joined(u)) continue;
        const Extraction way = turned;  // take() ends the round; the kept attempt is not touched by it
        take(u, UnitSource::Piece, way, Flag::None);
        return true;
      }
      return false;
    };

    while (left > 0) {
      if (outOfTime()) {
        for (uint32_t p : set)
          if (present[p]) take(unitOf({p}), UnitSource::Piece, {}, Flag::Budget);
        break;
      }
      // Try again whatever has changed around it.
      todo.clear();
      for (uint32_t p : set)
        if (present[p] && dirty[p]) todo.push_back(p), reason[p] = dirty[p], dirty[p] = 0;
      std::vector<uint8_t> skipped(todo.size(), 0);
      pool.parallelFor(todo.size(), [&](size_t i) {
        const uint32_t p = todo[i];
        // Only its mates changed. If the directions they allow are the same as before, every
        // attempt would meet the same pieces as before, which are all still there.
        if (reason[p] == 1 && single[p].ok) {  // what could leave still can: only things in its way have gone
          skipped[i] = 1;
          return;
        }
        if (reason[p] == 1 && !single[p].ok && !single[p].tried.empty() && length(authoredAxis(p)) == 0) {
          const std::vector<Leave> now = leaveDirections(ctx, unitOf({p}), &present);
          bool same = now.size() == single[p].tried.size();
          for (size_t k = 0; same && k < now.size(); k++) same = dot(now[k].direction, single[p].tried[k]) >= kReleaseAgree;
          if (same) {
            skipped[i] = 1;
            return;
          }
        }
        single[p] = extract(ctx, unitOf({p}), &present, bounds, authoredAxis(p), false);
      });
      for (size_t i = 0; i < todo.size(); i++) {
        if (skipped[i]) continue;
        extractions++;
        const uint32_t p = todo[i];
        blockerIndex.updated(p, single[p].stoppedBy, single[p].ok);
      }
      // The file's steps lead: the latest step that still has pieces is taken apart first, its
      // submodels as one, then its pieces, then those of its pieces that only leave together.
      // A piece that could not leave with its step (deferred) goes in earlier: it joins every
      // later round until it can leave, so it is built as late as it can be, alone.
      frontier.clear();
      bool any = false;
      for (uint32_t p : set)
        if (present[p] && !deferred[p] && (!any || laterSteps(stepKey[p], frontier))) frontier = stepKey[p], any = true;
      if (!any)
        for (uint32_t p : set)
          if (present[p] && (!any || laterSteps(stepKey[p], frontier))) frontier = stepKey[p], any = true;
      std::vector<uint32_t> latest;
      for (uint32_t p : set)
        if (present[p] && (stepKey[p] == frontier || deferred[p])) latest.push_back(p);
      std::sort(latest.begin(), latest.end(), ranked);
      auto ofLatest = [&](const Unit& u) { return std::all_of(u.pieces.begin(), u.pieces.end(), [&](uint32_t q) { return !laterSteps(frontier, stepKey[q]); }); };
      // A submodel is placed in the step of its use: its pieces' steps up to its own level.
      auto placedLatest = [&](const Unit& u) {
        if (u.pieces.empty()) return false;
        const std::string& first = ctx.model.pieces()[u.pieces.front()].id;
        size_t common = first.size();
        for (uint32_t q : u.pieces) {
          const std::string& id = ctx.model.pieces()[q].id;
          size_t k = 0;
          while (k < common && k < id.size() && id[k] == first[k]) k++;
          common = k;
        }
        const size_t levels = static_cast<size_t>(std::count(first.begin(), first.begin() + static_cast<std::ptrdiff_t>(common), '/'));
        std::vector<int> placed = stepKey[u.pieces.front()];
        if (levels == 0 || levels >= placed.size()) return ofLatest(u);
        placed.resize(levels);
        return !laterSteps(frontier, placed);
      };
      bool took = false;
      if (depth < 4)
        for (uint32_t p : latest) {  // a submodel or user-created side build placed in this step, outermost first
          for (size_t k = units.authoredOf[p].size(); k-- > 0 && !took;) {
            const Unit& u = units.authored[units.authoredOf[p][k]];
            if (whole(u, explicitUnit(u.pieces, UnitSource::Authored)) && placedLatest(u)) took = together(u, UnitSource::Authored);
          }
          for (size_t k = units.customOf[p].size(); k-- > 0 && !took;) {
            const Unit& u = units.custom[units.customOf[p][k]];
            if (whole(u, true)) took = together(u, UnitSource::Grown);
          }
          if (took || outOfTime()) break;
        }
      if (took) continue;
      // Avoid breaking apart an intact user-created side build or explicitly joined submodel
      // while other non-member pieces in `latest` can still leave first.
      auto inIntactExplicit = [&](uint32_t p) {
        if (depth >= 4) return false;
        for (uint32_t gi : units.customOf[p])
          if (whole(units.custom[gi], true)) return true;
        for (uint32_t gi : units.authoredOf[p])
          if (explicitUnit(units.authored[gi].pieces, UnitSource::Authored) && whole(units.authored[gi], true)) return true;
        return false;
      };
      for (bool allowExplicit : {false, true}) {
        for (uint32_t p : latest) {
          if (!single[p].ok) continue;
          if (!allowExplicit && inIntactExplicit(p)) continue;
          const Unit u = unitOf({p});
          if (!free(u) || !joined(u)) continue;
          take(u, UnitSource::Piece, single[p], Flag::None);
          took = true;
          break;
        }
        if (took) break;
      }
      if (took) continue;
      turnAll(latest);
      if (takeTurned(latest)) continue;
      // An earlier step's piece that frees one of the latest step's pieces: in its way, or holding
      // it where it has no way out at all, or doing so for a piece that is in its way, nearest first.
      auto takeInWay = [&]() -> bool {
        std::vector<uint32_t> hop(present.size(), UINT32_MAX), queue;
        for (uint32_t p : latest)
          if (!single[p].ok) hop[p] = 0, queue.push_back(p);
        std::vector<uint32_t> ready;
        auto reach = [&](uint32_t from, uint32_t q) {
          if (q >= present.size() || !present[q] || !inSet[q] || hop[q] != UINT32_MAX) return;
          hop[q] = hop[from] + 1;
          if (single[q].ok) {
            if (laterSteps(frontier, stepKey[q])) ready.push_back(q);
          } else {
            queue.push_back(q);
          }
        };
        for (size_t k = 0; k < queue.size(); k++) {
          const uint32_t q = queue[k];
          for (uint32_t r : single[q].stoppedBy) reach(q, r);
          if (single[q].why == Flag::NoDirection || single[q].why == Flag::Blocked || single[q].why == Flag::NoExit)
            for (uint32_t ci : ctx.connectionsOf[q]) {
              const Connection& c = ctx.graph.connections[ci];
              reach(q, c.a == q ? c.b : c.a);
            }
        }
        std::stable_sort(ready.begin(), ready.end(), [&](uint32_t a, uint32_t b) { return hop[a] != hop[b] ? hop[a] < hop[b] : before(a, b); });
        for (uint32_t q : ready) {
          const Unit u = unitOf({q});
          if (!free(u) || !joined(u)) continue;
          take(u, UnitSource::Piece, single[q], Flag::None);
          return true;
        }
        return false;
      };
      if (depth < 4) {  // the step's own pieces joined to each other, as one
        std::vector<uint8_t> inStep(present.size(), 0), done(present.size(), 0);
        for (uint32_t p : latest) inStep[p] = stepKey[p] == frontier ? 1 : 0;
        for (uint32_t p : latest) {
          if (took || outOfTime()) break;
          if (done[p] || single[p].ok || !inStep[p]) continue;
          Unit u;
          std::vector<uint32_t> todoStep{p};
          done[p] = 1;
          while (!todoStep.empty()) {
            const uint32_t q = todoStep.back();
            todoStep.pop_back();
            u.pieces.push_back(q);
            for (uint32_t ci : ctx.connectionsOf[q]) {
              const Connection& c = ctx.graph.connections[ci];
              const uint32_t other = c.a == q ? c.b : c.a;
              if (inStep[other] && !done[other]) done[other] = 1, todoStep.push_back(other);
            }
          }
          std::sort(u.pieces.begin(), u.pieces.end());
          if (u.pieces.size() > 1 && u.pieces.size() < left) took = together(u, UnitSource::Grown);
        }
      }
      if (took) continue;
      if (depth < 4)
        for (uint32_t p : latest) {
          if (took || outOfTime()) break;
          if (single[p].ok) continue;
          for (uint32_t gi : units.bodyOf[p])
            if (!took && whole(units.bodies[gi]) && ofLatest(units.bodies[gi])) took = together(units.bodies[gi], UnitSource::Body);
          if (took) break;
          const Unit& grown = grownFrom(p);
          if (grown.pieces.size() > 1 && grown.pieces.size() < left && ofLatest(grown)) took = together(grown, UnitSource::Grown);
        }
      if (took) continue;
      const bool latestHasPin = std::any_of(latest.begin(), latest.end(), [&](uint32_t p) {
        return authored.inPinChain[p] || authored.forced[p];
      });
      auto takeConstrainedFromLatest = [&](bool allowBlockedByEarlierStep) -> bool {
        // First take any free piece in `latest` that already has a clear path (only held back by `joined`).
        for (uint32_t p : latest) {
          const Unit u = unitOf({p});
          if (!free(u)) continue;
          if (single[p].ok) {
            take(u, UnitSource::Piece, single[p], Flag::None);
            return true;
          }
          if (single[p].why == Flag::NoExit && turnedBefore[p].found.ok) {
            const Extraction way = turnedBefore[p].found;
            take(u, UnitSource::Piece, way, Flag::None);
            return true;
          }
        }
        auto blockedByEarlierStep = [&](uint32_t p) {
          for (uint32_t r : single[p].stoppedBy)
            if (r < n && present[r] && inSet[r] && laterSteps(frontier, stepKey[r])) return true;
          if (single[p].blocker < n && present[single[p].blocker] && inSet[single[p].blocker] &&
              laterSteps(frontier, stepKey[single[p].blocker]))
            return true;
          return false;
        };
        for (uint32_t p : latest) {
          const Unit u = unitOf({p});
          if (!free(u)) continue;
          if (allowBlockedByEarlierStep || authored.forced[p] || !blockedByEarlierStep(p)) {
            const Flag why = single[p].why == Flag::None ? Flag::Blocked : single[p].why;
            take(u, UnitSource::Piece, single[p], why);
            return true;
          }
        }
        return false;
      };
      if (latestHasPin && takeConstrainedFromLatest(false)) continue;
      {  // what of this step cannot leave yet goes in before it
        bool more = false, rest = false;
        for (uint32_t p : latest)
          if (!single[p].ok && !deferred[p] && !authored.inPinChain[p] && !authored.forced[p]) deferred[p] = 1, more = true;
        for (uint32_t p : set)
          if (present[p] && !deferred[p]) rest = true;
        if (more && rest) continue;
      }
      // Nothing of the latest step can leave alone or with its own step. Borrow as little as helps:
      // first an earlier piece that frees one of its pieces, then a unit grown from one of its
      // pieces into earlier steps (what it is attached to)...
      if (takeInWay()) continue;
      if (depth < 4)
        for (uint32_t p : latest) {
          if (took || outOfTime()) break;
          if (single[p].ok) continue;
          const Unit& grown = grownFrom(p);
          if (grown.pieces.size() > 1 && grown.pieces.size() < left && !authored.anyConstrained(grown))
            took = together(grown, UnitSource::Grown);
        }
      if (took) continue;
      if (latestHasPin && takeConstrainedFromLatest(true)) continue;
      // ...and only then any earlier step's piece (each built after the step: an inversion, which
      // certifyPlay counts), later steps first.
      std::vector<uint32_t> ready;
      for (uint32_t p : set)
        if (present[p] && single[p].ok) ready.push_back(p);
      std::sort(ready.begin(), ready.end(), before);
      for (uint32_t p : ready) {
        const Unit u = unitOf({p});
        if (!free(u) || !joined(u)) continue;
        take(u, UnitSource::Piece, single[p], Flag::None);
        took = true;
        break;
      }
      if (took) continue;
      std::vector<uint32_t> stuck;
      for (uint32_t p : set)
        if (present[p]) stuck.push_back(p);
      std::sort(stuck.begin(), stuck.end(), before);
      // Nothing leaves by a straight way out. Those that do leave their seats: a way out with a turn in it.
      turnAll(stuck);
      if (takeTurned(stuck)) continue;
      // Nothing leaves alone: pieces that must go in together.
      std::vector<std::pair<Unit, UnitSource>> allTries;
      for (uint32_t p : stuck) {
        if (took || outOfTime()) break;
        std::vector<std::pair<Unit, UnitSource>> tries;
        if (depth < 4) {
          for (uint32_t gi : units.authoredOf[p])
            if (whole(units.authored[gi])) tries.emplace_back(units.authored[gi], UnitSource::Authored);
          for (uint32_t gi : units.customOf[p])
            if (whole(units.custom[gi])) tries.emplace_back(units.custom[gi], UnitSource::Grown);
          for (uint32_t gi : units.bodyOf[p])
            if (whole(units.bodies[gi])) tries.emplace_back(units.bodies[gi], UnitSource::Body);
          const Unit& grown = grownFrom(p);
          if (grown.pieces.size() > 1 && grown.pieces.size() < left) tries.emplace_back(grown, UnitSource::Grown);
        }
        for (auto& t : tries) allTries.push_back(std::move(t));
      }
      if (!took) {  // the author's units first, then the smallest
        std::stable_sort(allTries.begin(), allTries.end(), [](const auto& a, const auto& b) {
          const bool aa = a.second == UnitSource::Authored, ab = b.second == UnitSource::Authored;
          if (aa != ab) return aa;
          return a.first.pieces.size() < b.first.pieces.size();
        });
        std::vector<const std::vector<uint32_t>*> tried;
        for (auto& [u, source] : allTries) {
          if (outOfTime()) break;
          bool seen = false;
          for (const auto* prev : tried)
            if (*prev == u.pieces) {
              seen = true;
              break;
            }
          if (seen) continue;
          tried.push_back(&u.pieces);
          if (together(u, source)) {
            took = true;
            break;
          }
        }
      }
      if (took) continue;
      // Nothing can be taken with what is left standing: ask only that it stays joined.
      if (!relaxed) {
        relaxed = true;
        continue;
      }
      // Still nothing: the engine cannot show how this piece goes in, and says so on it.
      // Always honor authored ordering (`free(u)`) before breaking connectivity (`joined(u)`),
      // and pick the piece whose removal best breaks the deadlock.
      {
        std::vector<uint32_t> unblocks(n, 0);
        for (uint32_t q : stuck) {
          for (uint32_t r : single[q].stoppedBy)
            if (r < n && r != q) unblocks[r]++;
          if (single[q].blocker < n && single[q].blocker != q &&
              std::find(single[q].stoppedBy.begin(), single[q].stoppedBy.end(), single[q].blocker) == single[q].stoppedBy.end())
            unblocks[single[q].blocker]++;
        }
        auto pickBest = [&](bool requireFree, bool requireJoined) {
          uint32_t best = UINT32_MAX;
          bool bestOnTable = true;
          uint32_t bestUnblocks = 0;
          for (uint32_t p : stuck) {
            const Unit u = unitOf({p});
            if (requireFree && !free(u)) continue;
            if (requireJoined && !joined(u)) continue;
            const bool tbl = onTable[p] != 0;
            const uint32_t ub = unblocks[p];
            if (best == UINT32_MAX || (tbl != bestOnTable ? !tbl : ub > bestUnblocks)) {
              best = p;
              bestOnTable = tbl;
              bestUnblocks = ub;
            }
          }
          return best;
        };
        uint32_t best = pickBest(true, true);
        if (best == UINT32_MAX) best = pickBest(true, false);
        if (best == UINT32_MAX) best = pickBest(false, true);
        if (best != UINT32_MAX) {
          const Flag why = single[best].ok ? Flag::None : (single[best].why == Flag::None ? Flag::Blocked : single[best].why);
          take(unitOf({best}), UnitSource::Piece, single[best], why);
          took = true;
        }
      }
      if (!took) {  // only reachable if authored constraints themselves form a cycle
        const uint32_t p = stuck.front();
        const Flag why = single[p].ok ? Flag::None : (single[p].why == Flag::None ? Flag::Blocked : single[p].why);
        take(unitOf({p}), UnitSource::Piece, single[p], why);
        joinedAlone = false;  // what is left may not be joined now
      }
    }
    std::reverse(removed.begin(), removed.end());
    for (Move& m : removed) {
      if (m.unit.pieces.size() > 1 && depth < 4) {
        m.sub = static_cast<int>(out.subs.size());
        out.subs.emplace_back();
        const auto cached = validatedSubs.find(m.unit.pieces);
        if (cached != validatedSubs.end()) {
          out.subs[static_cast<size_t>(m.sub)] = std::move(cached->second);
        } else {
          Plan sub;
          takeApart(m.unit.pieces, sub, depth + 1);
          out.subs[static_cast<size_t>(m.sub)] = std::move(sub);
        }
      }
      out.moves.push_back(std::move(m));
    }
  }

  /// Builds `set` forward in step order and bottom-up, with local splice / minimal 2-piece
  /// subassembly repair when a piece is blocked by one already placed.
  void buildForward(const std::vector<uint32_t>& set, Plan& out, const World::Present* built = nullptr, int depth = 0) {
    const size_t n = ctx.model.pieces().size();
    struct Floor {
      Context& ctx;
      double was;
      ~Floor() { ctx.floor = was; }
    } floorGuard{ctx, ctx.floor};
    if (depth > 0) {
      double lowest = -std::numeric_limits<double>::infinity();
      for (uint32_t p : set) {
        const Box& b = ctx.world.box(p);
        if (b.empty()) continue;
        for (int c = 0; c < 8; c++) lowest = std::max(lowest, dot(ctx.down, Vec3{c & 1 ? b.max.x : b.min.x, c & 2 ? b.max.y : b.min.y, c & 4 ? b.max.z : b.min.z}));
      }
      if (std::isfinite(lowest)) ctx.floor = lowest;
    }
    World::Present placed = built ? *built : World::Present(n, 0);
    std::vector<uint8_t> remaining(n, 0);
    Box bounds;
    for (uint32_t p = 0; p < n; p++)
      if (placed[p]) bounds.merge(ctx.world.box(p));
    for (uint32_t p : set) {
      remaining[p] = 1;
      bounds.merge(ctx.world.box(p));
    }
    auto bottomOf = [&](uint32_t p) {
      const Box& b = ctx.world.box(p);
      if (b.empty()) return -std::numeric_limits<double>::infinity();
      double hi = -std::numeric_limits<double>::infinity();
      for (int c = 0; c < 8; c++)
        hi = std::max(hi, dot(ctx.down, Vec3{c & 1 ? b.max.x : b.min.x, c & 2 ? b.max.y : b.min.y, c & 4 ? b.max.z : b.min.z}));
      return hi;
    };
    // Matches certify.cpp: a piece stands on the table only if it rests on the model's floor.
    constexpr double kOnTable = 0.5;  // LDU
    std::vector<uint8_t> onTable(n, 0);
    bool anyOnTableInSet = false;
    for (uint32_t p : set)
      if (!ctx.world.box(p).empty() && bottomOf(p) >= ctx.floor - kOnTable) onTable[p] = 1, anyOnTableInSet = true;
    std::vector<std::vector<int>> stepKey(n);
    for (uint32_t p : set) stepKey[p] = stepsOf(ctx.model.pieces()[p]);
    std::vector<uint8_t> active(n, 0);
    for (uint32_t p = 0; p < n; p++)
      if (placed[p] || remaining[p]) active[p] = 1;
    auto earlierSteps = [](const std::vector<int>& a, const std::vector<int>& b) { return laterSteps(b, a); };
    auto connectedToPlaced = [&](uint32_t p, const World::Present& state) {
      for (uint32_t ci : ctx.connectionsOf[p]) {
        const Connection& c = ctx.graph.connections[ci];
        const uint32_t other = c.a == p ? c.b : c.a;
        if (state[other]) return true;
      }
      return false;
    };
    auto selfAnchored = [&](uint32_t p) {
      return onTable[p] != 0 || authored.forced[p] != 0 || (set.size() > 1 && ctx.connectionsOf[p].empty());
    };
    auto supported = [&](uint32_t p, const World::Present& state) {
      return selfAnchored(p) || connectedToPlaced(p, state);
    };
    auto moveSupported = [&](const Unit& u, const World::Present& state, bool anyInSetPlaced) {
      if (!anyInSetPlaced) return true;
      for (uint32_t q : u.pieces)
        if (selfAnchored(q) || connectedToPlaced(q, state)) return true;
      return false;
    };
    auto constraintsMet = [&](uint32_t p, const World::Present& state) {
      return authored.metForwardPiece(p, state, active);
    };
    auto moveConstraintsMet = [&](const Unit& u, const World::Present& state) {
      return authored.metForwardUnit(u, state, active);
    };
    auto allowsRelease = [](const connect::Release& r, Vec3 d) {
      const double along = dot(d, r.axis);
      switch (r.kind) {
        case connect::ReleaseKind::Along: return along >= kReleaseAgree;
        case connect::ReleaseKind::Either: return std::abs(along) >= kReleaseAgree;
        case connect::ReleaseKind::Across: return std::abs(along) <= kAcrossAgree || (r.orAlong && std::abs(along) >= kReleaseAgree);
        case connect::ReleaseKind::Any: return true;
      }
      return true;
    };
    auto makeMove = [](Unit unit, UnitSource source, const Extraction& e, Flag flag) {
      Move m;
      m.unit = std::move(unit);
      m.source = source;
      m.insertion = -e.direction;
      m.seatTravel = e.seatTravel;
      m.path = flag == Flag::None ? e.path : std::vector<Xform>{};
      m.flag = flag;
      m.blocker = e.blocker;
      return m;
    };
    auto connectedTo = [&](uint32_t p, const Unit& u) {
      for (uint32_t ci : ctx.connectionsOf[p]) {
        const Connection& c = ctx.graph.connections[ci];
        const uint32_t other = c.a == p ? c.b : c.a;
        if (std::binary_search(u.pieces.begin(), u.pieces.end(), other)) return true;
      }
      return false;
    };
    auto sweptBox = [&](const Move& m) {
      Box s;
      for (uint32_t q : m.unit.pieces) {
        const Box& b = ctx.world.box(q);
        if (b.empty()) continue;
        if (m.path.empty()) s.merge(b);
        else
          for (const Xform& x : m.path) s.merge(b.transformed(x));
      }
      return s;
    };
    auto boxesOverlap = [](const Box& a, const Box& b, double pad) {
      if (a.empty() || b.empty()) return false;
      return a.min.x - pad <= b.max.x && a.max.x + pad >= b.min.x &&
             a.min.y - pad <= b.max.y && a.max.y + pad >= b.min.y &&
             a.min.z - pad <= b.max.z && a.max.z + pad >= b.min.z;
    };

    std::vector<Move> builtMoves;
    std::vector<std::optional<Plan>> builtSubs;
    builtMoves.reserve(set.size());
    builtSubs.reserve(set.size());
    const Piece* last = nullptr;
    size_t left = set.size();

    auto flaggedInMove = [&](size_t k) -> size_t {
      size_t count = flown(builtMoves[k].flag) ? 0 : 1;
      if (builtSubs[k]) count += countFlagged(*builtSubs[k]);
      return count;
    };

    auto forwardRank = [&](uint32_t a, uint32_t b) {
      if (stepKey[a] != stepKey[b]) return earlierSteps(stepKey[a], stepKey[b]);
      // Base pieces resting on the floor must be placed before pieces above them in the same
      // step, otherwise a higher plate can bridge over a floor plate and trap it against the floor.
      if (onTable[a] != onTable[b]) return onTable[a] != 0;
      // Bottom-up: larger bottomOf means lower resting base (closer to the floor).
      const double la = bottomOf(a), lb = bottomOf(b);
      if (std::abs(la - lb) > 1.0) return la > lb;
      // Within the same layer, prefer attaching to already-placed pieces and continuing the submodel.
      const bool ca = connectedToPlaced(a, placed), cb = connectedToPlaced(b, placed);
      if (ca != cb) return ca;
      const Piece &pa = ctx.model.pieces()[a], &pb = ctx.model.pieces()[b];
      if (last) {
        const bool ra = pa.path == last->path, rb = pb.path == last->path;
        if (ra != rb) return ra;
      }
      return a < b;
    };

    // Re-verifies builtMoves[from..] when `extraPiece` is added to the state at `state`.
    auto verifySuffix = [&](size_t from, World::Present state, uint32_t extraPiece, std::vector<std::pair<size_t, Extraction>>& updates) -> bool {
      const Box boxP = ctx.world.box(extraPiece);
      for (size_t k = from; k < builtMoves.size(); k++) {
        const Move& m = builtMoves[k];
        if (m.flag == Flag::None) {
          const bool touches = connectedTo(extraPiece, m.unit) || boxesOverlap(sweptBox(m), boxP, 2.0);
          if (touches) {
            World::Present withM = state;
            for (uint32_t q : m.unit.pieces) withM[q] = 1;
            const Vec3 only = m.unit.pieces.size() == 1 ? authoredAxis(m.unit.pieces[0]) : Vec3{};
            Extraction ek = extract(ctx, m.unit, &withM, bounds, only, true);
            extractions++;
            if (!ek.ok) return false;
            updates.emplace_back(k, std::move(ek));
          }
        }
        for (uint32_t q : m.unit.pieces) state[q] = 1;
      }
      return true;
    };

    auto collectBlockers = [&](uint32_t p, const Extraction& epFail) {
      std::vector<uint32_t> blockers = epFail.stoppedBy;
      if (epFail.blocker != UINT32_MAX) blockers.push_back(epFail.blocker);
      // Placed mates can force `p` into the floor (NoExit), into an obstacle (Blocked), or into
      // conflicting axes (NoDirection). Include them so splice / subassembly / defer repair can
      // act on the mate that trapped `p`, not only the obstacle `p` bumped into.
      for (uint32_t ci : ctx.connectionsOf[p]) {
        const Connection& c = ctx.graph.connections[ci];
        const uint32_t other = c.a == p ? c.b : c.a;
        if (placed[other]) blockers.push_back(other);
      }
      std::sort(blockers.begin(), blockers.end());
      blockers.erase(std::unique(blockers.begin(), blockers.end()), blockers.end());
      return blockers;
    };

    auto blockerMoveIndices = [&](const std::vector<uint32_t>& blockers) {
      std::vector<size_t> idxs;
      for (size_t k = builtMoves.size(); k-- > 0;)
        for (uint32_t q : builtMoves[k].unit.pieces)
          if (std::binary_search(blockers.begin(), blockers.end(), q)) {
            idxs.push_back(k);
            break;
          }
      return idxs;
    };

    // Defer blocking/conflicting moves (and their forward dependents) after `p`, verifying either
    // directly in their relative order or by locally re-planning the deferred patch with takeApart.
    auto tryDeferRepair = [&](uint32_t p, const Extraction& epFail) -> bool {
      if (builtMoves.empty() || outOfTime()) return false;
      std::vector<size_t> moveOfPiece(n, SIZE_MAX);
      for (size_t k = 0; k < builtMoves.size(); k++)
        for (uint32_t q : builtMoves[k].unit.pieces) moveOfPiece[q] = k;

      std::vector<std::vector<size_t>> seeds;
      auto addSeed = [&](std::vector<size_t> s) {
        std::sort(s.begin(), s.end());
        s.erase(std::unique(s.begin(), s.end()), s.end());
        if (s.empty()) return;
        for (const auto& existing : seeds)
          if (existing == s) return;
        seeds.push_back(std::move(s));
      };

      const Vec3 up = -ctx.down;
      auto conflictingMatesFor = [&](uint32_t piece, Vec3 dir, const World::Present& state) {
        std::vector<size_t> conf;
        bool impossible = false;
        for (uint32_t ci : ctx.connectionsOf[piece]) {
          const Connection& c = ctx.graph.connections[ci];
          const uint32_t other = c.a == piece ? c.b : c.a;
          if (!state[other]) continue;
          bool ok = true;
          for (uint32_t z = 0; z < c.zoneCount; z++) {
            const size_t at = static_cast<size_t>(c.firstZone) + z;
            if (at >= ctx.graph.releases.size()) break;
            connect::Release r = ctx.graph.releases[at];
            if (c.a == piece) r.axis = -r.axis;
            if (!allowsRelease(r, dir)) {
              ok = false;
              break;
            }
          }
          if (!ok) {
            if (moveOfPiece[other] == SIZE_MAX) {
              impossible = true;
              break;
            }
            conf.push_back(moveOfPiece[other]);
          }
        }
        if (impossible) conf.clear();
        return conf;
      };

      if (epFail.why == Flag::NoDirection) {
        std::vector<Vec3> dirs;
        auto offerDir = [&](Vec3 d) {
          if (!(length(d) > 0)) return;
          d = normalized(d);
          for (const Vec3& have : dirs)
            if (dot(have, d) >= kReleaseAgree) return;
          dirs.push_back(d);
        };
        offerDir(up);
        for (uint32_t ci : ctx.connectionsOf[p]) {
          const Connection& c = ctx.graph.connections[ci];
          const uint32_t other = c.a == p ? c.b : c.a;
          if (!placed[other]) continue;
          for (uint32_t z = 0; z < c.zoneCount; z++) {
            const size_t at = static_cast<size_t>(c.firstZone) + z;
            if (at >= ctx.graph.releases.size()) break;
            connect::Release r = ctx.graph.releases[at];
            if (c.a == p) r.axis = -r.axis;
            if (r.kind == connect::ReleaseKind::Along) offerDir(r.axis);
            else if (r.kind == connect::ReleaseKind::Either) offerDir(r.axis), offerDir(-r.axis);
          }
        }
        for (size_t di = 0; di < dirs.size() && di < 4; di++) addSeed(conflictingMatesFor(p, dirs[di], placed));
      } else {
        std::vector<size_t> obs;
        for (uint32_t q : epFail.stoppedBy)
          if (q < n && moveOfPiece[q] != SIZE_MAX) obs.push_back(moveOfPiece[q]);
        if (epFail.blocker < n && moveOfPiece[epFail.blocker] != SIZE_MAX) obs.push_back(moveOfPiece[epFail.blocker]);
        addSeed(std::move(obs));
        addSeed(conflictingMatesFor(p, up, placed));
        // Also try deferring individual placed mates (latest first, up to 4).
        std::vector<size_t> mateMoves;
        for (uint32_t ci : ctx.connectionsOf[p]) {
          const Connection& c = ctx.graph.connections[ci];
          const uint32_t other = c.a == p ? c.b : c.a;
          if (placed[other] && moveOfPiece[other] != SIZE_MAX) mateMoves.push_back(moveOfPiece[other]);
        }
        std::sort(mateMoves.begin(), mateMoves.end(), std::greater<size_t>());
        mateMoves.erase(std::unique(mateMoves.begin(), mateMoves.end()), mateMoves.end());
        for (size_t mi = 0; mi < mateMoves.size() && mi < 4; mi++) addSeed({mateMoves[mi]});
      }

      // If any previously flagged move is adjacent to `p` or blocked by the same pieces, also try
      // including it so a multi-piece overlap deadlock can be collapsed to the single culprit.
      std::vector<size_t> adjFlagged;
      const std::vector<uint32_t> pBlockers = collectBlockers(p, epFail);
      for (size_t k = 0; k < builtMoves.size(); k++) {
        if (flown(builtMoves[k].flag)) continue;
        bool related = connectedTo(p, builtMoves[k].unit);
        if (!related && builtMoves[k].blocker < n && std::binary_search(pBlockers.begin(), pBlockers.end(), builtMoves[k].blocker)) related = true;
        if (!related)
          for (uint32_t q : builtMoves[k].unit.pieces)
            if (std::binary_search(pBlockers.begin(), pBlockers.end(), q)) {
              related = true;
              break;
            }
        if (related) adjFlagged.push_back(k);
      }
      if (!adjFlagged.empty()) {
        const size_t baseCount = std::min<size_t>(seeds.size(), 2);
        for (size_t si = 0; si < baseCount; si++) {
          std::vector<size_t> combined = seeds[si];
          combined.insert(combined.end(), adjFlagged.begin(), adjFlagged.end());
          addSeed(std::move(combined));
        }
      }
      if (seeds.size() > 5) seeds.resize(5);

      constexpr size_t kMaxDefer = 36;
      constexpr size_t kMaxPatchPieces = 48;
      constexpr size_t kMaxTier2Pieces = 20;
      constexpr int kMaxRounds = 4;
      std::vector<uint8_t> patchIn(n, 0), patchSeen(n, 0);
      std::vector<uint32_t> patchStack;

      // After moving `deferredMask` out of `kept`, any previously flagged move in `kept` whose
      // blocker was deferred may now have a clean flight: re-test and heal it in place.
      auto healKept = [&](std::vector<Move>& keptMoves, const std::vector<size_t>& keptOrigIdxs, const std::vector<uint8_t>& defMask) {
        size_t firstDef = builtMoves.size();
        for (size_t k = 0; k < defMask.size(); k++)
          if (defMask[k]) {
            firstDef = k;
            break;
          }
        World::Present state = built ? *built : World::Present(n, 0);
        for (size_t i = 0; i < keptMoves.size(); i++) {
          Move& m = keptMoves[i];
          if (!flown(m.flag) && keptOrigIdxs[i] > firstDef && m.unit.pieces.size() == 1 &&
              moveSupported(m.unit, state, i > 0) && moveConstraintsMet(m.unit, state)) {
            const uint32_t q = m.unit.pieces[0];
            bool maybeFreed = (m.blocker < n && moveOfPiece[m.blocker] != SIZE_MAX && defMask[moveOfPiece[m.blocker]]);
            if (!maybeFreed)
              for (uint32_t ci : ctx.connectionsOf[q]) {
                const Connection& c = ctx.graph.connections[ci];
                const uint32_t other = c.a == q ? c.b : c.a;
                if (moveOfPiece[other] != SIZE_MAX && defMask[moveOfPiece[other]]) {
                  maybeFreed = true;
                  break;
                }
              }
            if (maybeFreed) {
              World::Present withQ = state;
              withQ[q] = 1;
              Extraction eq = extract(ctx, m.unit, &withQ, bounds, authoredAxis(q), true);
              extractions++;
              if (eq.ok) m = makeMove(m.unit, m.source, eq, Flag::None);
            }
          }
          for (uint32_t q : m.unit.pieces) state[q] = 1;
        }
      };

      for (const std::vector<size_t>& seed : seeds) {
        if (outOfTime()) break;
        std::vector<uint8_t> deferredMask(builtMoves.size(), 0);
        for (size_t idx : seed) deferredMask[idx] = 1;

        for (int round = 0; round < kMaxRounds; round++) {
          if (outOfTime()) break;
          World::Present keptState = built ? *built : World::Present(n, 0);
          bool anyKeptInSet = false;
          std::vector<size_t> keptIdxs, deferredIdxs;
          size_t deferredPieces = 0, oldFlagged = 1;
          for (size_t k = 0; k < builtMoves.size(); k++) {
            const Move& m = builtMoves[k];
            if (deferredMask[k] || !moveSupported(m.unit, keptState, anyKeptInSet) || !moveConstraintsMet(m.unit, keptState)) {
              deferredMask[k] = 1;
              deferredIdxs.push_back(k);
              deferredPieces += m.unit.pieces.size();
              oldFlagged += flaggedInMove(k);
            } else {
              keptIdxs.push_back(k);
              anyKeptInSet = true;
              for (uint32_t q : m.unit.pieces) keptState[q] = 1;
            }
          }
          if (deferredIdxs.empty() || deferredIdxs.size() > kMaxDefer || deferredPieces + 1 > kMaxPatchPieces) break;

          std::vector<size_t> nextExpand;
          auto addExpandFrom = [&](uint32_t piece, const Extraction& ex, const World::Present& stateNow) {
            for (uint32_t q : ex.stoppedBy)
              if (q < n && moveOfPiece[q] != SIZE_MAX && !deferredMask[moveOfPiece[q]]) nextExpand.push_back(moveOfPiece[q]);
            if (ex.blocker < n && moveOfPiece[ex.blocker] != SIZE_MAX && !deferredMask[moveOfPiece[ex.blocker]])
              nextExpand.push_back(moveOfPiece[ex.blocker]);
            if (ex.why == Flag::NoDirection || ex.why == Flag::NoExit) {
              for (size_t idx : conflictingMatesFor(piece, up, stateNow))
                if (!deferredMask[idx]) nextExpand.push_back(idx);
            }
          };

          // Tier 1: fast direct verification of [kept..., p, deferred...] in original order.
          bool epOk = false;
          if (moveSupported(unitOf({p}), keptState, anyKeptInSet) && constraintsMet(p, keptState)) {
            World::Present withP = keptState;
            withP[p] = 1;
            Extraction ep = extract(ctx, unitOf({p}), &withP, bounds, authoredAxis(p), true);
            extractions++;
            if (ep.ok) {
              epOk = true;
              World::Present state = withP;
              std::vector<Move> newDefMoves;
              std::vector<std::optional<Plan>> newDefSubs;
              newDefMoves.reserve(deferredIdxs.size());
              newDefSubs.reserve(deferredIdxs.size());
              size_t newFlagged = 0;
              bool directOk = true;
              for (size_t k : deferredIdxs) {
                const Move& orig = builtMoves[k];
                if (!moveSupported(orig.unit, state, true) || !moveConstraintsMet(orig.unit, state)) {
                  directOk = false;
                  break;
                }
                World::Present withM = state;
                for (uint32_t q : orig.unit.pieces) withM[q] = 1;
                const Vec3 only = orig.unit.pieces.size() == 1 ? authoredAxis(orig.unit.pieces[0]) : Vec3{};
                Extraction ek = extract(ctx, orig.unit, &withM, bounds, only, true);
                extractions++;
                if (ek.ok) {
                  Move updated = makeMove(orig.unit, orig.source, ek, Flag::None);
                  newDefMoves.push_back(std::move(updated));
                  newDefSubs.push_back(builtSubs[k]);
                  if (builtSubs[k]) newFlagged += countFlagged(*builtSubs[k]);
                } else if (!flown(orig.flag)) {
                  newDefMoves.push_back(orig);
                  newDefSubs.push_back(builtSubs[k]);
                  newFlagged += flaggedInMove(k);
                } else {
                  if (orig.unit.pieces.size() == 1) addExpandFrom(orig.unit.pieces[0], ek, state);
                  directOk = false;
                  break;
                }
                for (uint32_t q : orig.unit.pieces) state[q] = 1;
              }
              if (directOk && newFlagged < oldFlagged) {
                std::vector<Move> nextMoves;
                std::vector<std::optional<Plan>> nextSubs;
                nextMoves.reserve(builtMoves.size() + 1);
                nextSubs.reserve(builtSubs.size() + 1);
                for (size_t k : keptIdxs) {
                  nextMoves.push_back(std::move(builtMoves[k]));
                  nextSubs.push_back(std::move(builtSubs[k]));
                }
                healKept(nextMoves, keptIdxs, deferredMask);
                nextMoves.push_back(makeMove(unitOf({p}), UnitSource::Piece, ep, Flag::None));
                nextSubs.emplace_back(std::nullopt);
                for (size_t j = 0; j < newDefMoves.size(); j++) {
                  nextMoves.push_back(std::move(newDefMoves[j]));
                  nextSubs.push_back(std::move(newDefSubs[j]));
                }
                builtMoves = std::move(nextMoves);
                builtSubs = std::move(nextSubs);
                placed[p] = 1;
                remaining[p] = 0;
                left--;
                last = &ctx.model.pieces()[p];
                return true;
              }
            } else {
              addExpandFrom(p, ep, keptState);
            }
          }

          std::sort(nextExpand.begin(), nextExpand.end());
          nextExpand.erase(std::unique(nextExpand.begin(), nextExpand.end()), nextExpand.end());

          // Tier 2: locally re-plan `{p} U deferred` against `keptState` via takeApart, only once
          // blockers from `kept` have been pulled into the patch (or on the final round), so we
          // never waste sub-planning calls while `kept` still directly blocks `p`.
          const bool tryTier2 = (deferredPieces + 1 <= kMaxTier2Pieces) && (nextExpand.empty() || round + 1 == kMaxRounds || (epOk && deferredPieces + 1 <= 12));
          if (tryTier2 && !outOfTime()) {
            std::vector<uint32_t> patchPieces{p};
            for (size_t k : deferredIdxs)
              patchPieces.insert(patchPieces.end(), builtMoves[k].unit.pieces.begin(), builtMoves[k].unit.pieces.end());
            std::sort(patchPieces.begin(), patchPieces.end());
            patchPieces.erase(std::unique(patchPieces.begin(), patchPieces.end()), patchPieces.end());

            bool patchAnchored = true;
            if (anyKeptInSet) {
              for (uint32_t q : patchPieces) patchIn[q] = 1, patchSeen[q] = 0;
              for (uint32_t start : patchPieces) {
                if (patchSeen[start]) continue;
                bool grounded = false;
                patchStack.assign(1, start);
                patchSeen[start] = 1;
                while (!patchStack.empty()) {
                  const uint32_t cur = patchStack.back();
                  patchStack.pop_back();
                  if (selfAnchored(cur)) grounded = true;
                  for (uint32_t ci : ctx.connectionsOf[cur]) {
                    const Connection& c = ctx.graph.connections[ci];
                    const uint32_t other = c.a == cur ? c.b : c.a;
                    if (keptState[other] && !patchIn[other]) grounded = true;
                    else if (patchIn[other] && !patchSeen[other]) {
                      patchSeen[other] = 1;
                      patchStack.push_back(other);
                    }
                  }
                }
                if (!grounded) {
                  patchAnchored = false;
                  break;
                }
              }
              for (uint32_t q : patchPieces) patchIn[q] = 0;
            }
            if (patchAnchored) {
              Plan repairedTail;
              takeApart(patchPieces, repairedTail, 0, anyKeptInSet ? &keptState : built);
              if (!stopped && countFlagged(repairedTail) < oldFlagged) {
                std::vector<Move> nextMoves;
                std::vector<std::optional<Plan>> nextSubs;
                nextMoves.reserve(keptIdxs.size() + repairedTail.moves.size());
                nextSubs.reserve(keptIdxs.size() + repairedTail.moves.size());
                for (size_t k : keptIdxs) {
                  nextMoves.push_back(std::move(builtMoves[k]));
                  nextSubs.push_back(std::move(builtSubs[k]));
                }
                healKept(nextMoves, keptIdxs, deferredMask);
                for (Move& rm : repairedTail.moves) {
                  std::optional<Plan> sub;
                  if (rm.sub >= 0 && static_cast<size_t>(rm.sub) < repairedTail.subs.size()) {
                    sub = std::move(repairedTail.subs[static_cast<size_t>(rm.sub)]);
                    rm.sub = -1;
                  }
                  nextMoves.push_back(std::move(rm));
                  nextSubs.push_back(std::move(sub));
                }
                builtMoves = std::move(nextMoves);
                builtSubs = std::move(nextSubs);
                placed[p] = 1;
                remaining[p] = 0;
                left--;
                last = &ctx.model.pieces()[p];
                return true;
              }
            }
          }

          if (nextExpand.empty()) break;
          for (size_t idx : nextExpand) deferredMask[idx] = 1;
        }
      }
      return false;
    };

    // Avoid quadratic retries of Pass 1 and Pass 3 on consecutive stuck candidates:
    // - Once a piece fails straight Pass 1 extraction, adding non-mate obstacles can never make it
    //   succeed, so skip re-testing it in Pass 1 until a mate lands or a Pass 3 repair reorders moves.
    // - Once a piece fails Pass 3, skip re-trying it until a clean placement/repair occurs or a
    //   related neighbor/blocker changes.
    std::vector<uint8_t> pass1Failed(n, 0);
    std::vector<Extraction> cachedFail(n);
    std::vector<uint8_t> repairFailed(n, 0);
    auto resetCaches = [&] {
      std::fill(pass1Failed.begin(), pass1Failed.end(), 0);
      std::fill(repairFailed.begin(), repairFailed.end(), 0);
    };
    auto clearMatesPass1 = [&](uint32_t placedP) {
      for (uint32_t ci : ctx.connectionsOf[placedP]) {
        const Connection& c = ctx.graph.connections[ci];
        pass1Failed[c.a == placedP ? c.b : c.a] = 0;
      }
    };

    // Explicitly requested submodels (Join::Side / Join::Model) and user-created side builds
    // active within `set` (largest first so outermost submodels take precedence at this depth).
    struct RequestedUnit {
      Unit unit;
      UnitSource source;
      std::vector<int> earliestStep;
    };
    std::vector<RequestedUnit> requestedUnits;
    if (depth < 4) {
      const bool allowFullSet = (depth == 0 && set.size() < n);
      auto addReq = [&](const Unit& u, UnitSource source) {
        if (u.pieces.size() < 2 || (allowFullSet ? u.pieces.size() > set.size() : u.pieces.size() >= set.size())) return;
        for (uint32_t q : u.pieces)
          if (!remaining[q]) return;
        for (const auto& existing : requestedUnits)
          if (existing.unit.pieces == u.pieces) return;
        std::vector<int> firstStep = stepKey[u.pieces.front()];
        for (uint32_t q : u.pieces)
          if (earlierSteps(stepKey[q], firstStep)) firstStep = stepKey[q];
        requestedUnits.push_back({u, source, std::move(firstStep)});
      };
      for (const Unit& u : units.authored)
        if (explicitUnit(u.pieces, UnitSource::Authored)) addReq(u, UnitSource::Authored);
      for (const Unit& u : units.custom)
        if (!apart(u.pieces, UnitSource::Grown)) addReq(u, UnitSource::Grown);
      std::sort(requestedUnits.begin(), requestedUnits.end(), [](const RequestedUnit& a, const RequestedUnit& b) {
        return a.unit.pieces.size() != b.unit.pieces.size() ? a.unit.pieces.size() > b.unit.pieces.size() : a.unit.pieces < b.unit.pieces;
      });
    }
    auto intactRequested = [&](const RequestedUnit& req) {
      return std::all_of(req.unit.pieces.begin(), req.unit.pieces.end(), [&](uint32_t q) { return remaining[q] != 0; });
    };
    auto inIntactRequested = [&](uint32_t p) -> int {
      for (size_t ui = 0; ui < requestedUnits.size(); ui++)
        if (intactRequested(requestedUnits[ui]) &&
            std::binary_search(requestedUnits[ui].unit.pieces.begin(), requestedUnits[ui].unit.pieces.end(), p))
          return static_cast<int>(ui);
      return -1;
    };
    auto placeRequested = [&](const RequestedUnit& req, bool allowFlagged) -> bool {
      World::Present withU = placed;
      for (uint32_t q : req.unit.pieces) withU[q] = 1;
      Extraction eu = extract(ctx, req.unit, &withU, bounds, {}, true);
      extractions++;
      if (!eu.ok && !allowFlagged) return false;
      Plan sub;
      buildForward(req.unit.pieces, sub, nullptr, depth + 1);
      const Flag flag = eu.ok ? Flag::None : (eu.why == Flag::None ? Flag::Blocked : eu.why);
      builtMoves.push_back(makeMove(req.unit, req.source, eu, flag));
      builtSubs.push_back(std::move(sub));
      for (uint32_t q : req.unit.pieces) {
        placed[q] = 1;
        remaining[q] = 0;
        left--;
        last = &ctx.model.pieces()[q];
      }
      resetCaches();
      return true;
    };

    while (left > 0) {
      if (outOfTime()) {
        std::vector<uint32_t> rest;
        for (uint32_t p : set)
          if (remaining[p]) rest.push_back(p);
        std::sort(rest.begin(), rest.end(), forwardRank);
        for (uint32_t p : rest) {
          Move m;
          m.unit = unitOf({p});
          m.flag = Flag::Budget;
          m.insertion = ctx.down;
          builtMoves.push_back(std::move(m));
          builtSubs.emplace_back(std::nullopt);
          remaining[p] = 0;
          placed[p] = 1;
          left--;
        }
        break;
      }
      // Earliest step with remaining pieces.
      std::vector<int> frontier;
      bool any = false;
      for (uint32_t p : set)
        if (remaining[p] && (!any || earlierSteps(stepKey[p], frontier))) frontier = stepKey[p], any = true;

      // Pass 0: place an explicitly requested submodel or user-created side build as a whole unit
      // once its step reaches the frontier, its constraints are met, and it is supported.
      bool placedUnit = false;
      for (const RequestedUnit& req : requestedUnits) {
        if (!intactRequested(req)) continue;
        const bool touchesFrontier = !laterSteps(req.earliestStep, frontier);
        if (!touchesFrontier || !moveConstraintsMet(req.unit, placed) || !moveSupported(req.unit, placed, !builtMoves.empty())) continue;
        if (placeRequested(req, false)) {
          placedUnit = true;
          break;
        }
      }
      if (placedUnit) continue;

      std::vector<uint32_t> candidates;
      for (uint32_t p : set)
        if (remaining[p] && stepKey[p] == frontier && supported(p, placed) && constraintsMet(p, placed)) candidates.push_back(p);
      // Stay inside the same top-level step (e.g. a submodel whose connection to the model lies in
      // a later sub-step) before jumping ahead to later steps that could bury it.
      if (candidates.empty() && frontier.size() > 1)
        for (uint32_t p : set)
          if (remaining[p] && !stepKey[p].empty() && stepKey[p][0] == frontier[0] && supported(p, placed) && constraintsMet(p, placed)) candidates.push_back(p);
      // When a supported piece in `frontier` is held back only by an authored ordering constraint
      // (e.g. an unpinned piece listed before a pinned piece it rests on), place the unconstrained
      // frontier prerequisite right here instead of jumping ahead to later steps.
      if (candidates.empty()) {
        const bool frontierBlockedByOrder = std::any_of(set.begin(), set.end(), [&](uint32_t p) {
          return remaining[p] && stepKey[p] == frontier && supported(p, placed) && !constraintsMet(p, placed);
        });
        if (frontierBlockedByOrder)
          for (uint32_t p : set)
            if (remaining[p] && stepKey[p] == frontier && constraintsMet(p, placed)) candidates.push_back(p);
      }
      if (candidates.empty())
        for (uint32_t p : set)
          if (remaining[p] && supported(p, placed) && constraintsMet(p, placed)) candidates.push_back(p);
      if (candidates.empty())
        for (uint32_t p : set)
          if (remaining[p] && stepKey[p] == frontier && constraintsMet(p, placed)) candidates.push_back(p);
      if (candidates.empty())
        for (uint32_t p : set)
          if (remaining[p] && constraintsMet(p, placed)) candidates.push_back(p);
      if (candidates.empty())
        for (uint32_t p : set)
          if (remaining[p] && stepKey[p] == frontier) candidates.push_back(p);
      std::sort(candidates.begin(), candidates.end(), forwardRank);

      // Hold back pieces belonging to an intact requested unit while other non-unit candidates exist,
      // so the unit's prerequisites/support build first rather than splitting the unit apart.
      if (!requestedUnits.empty()) {
        std::vector<uint32_t> nonUnit;
        for (uint32_t p : candidates)
          if (inIntactRequested(p) < 0) nonUnit.push_back(p);
        if (!nonUnit.empty()) {
          candidates = std::move(nonUnit);
        } else {
          // Only pieces of intact requested units remain in `candidates` (e.g. unsupported or blocked):
          // place the unit cleanly if possible, otherwise as a flagged unit rather than splitting it.
          for (uint32_t p : candidates) {
            const int ui = inIntactRequested(p);
            if (ui >= 0 && placeRequested(requestedUnits[static_cast<size_t>(ui)], false)) {
              placedUnit = true;
              break;
            }
          }
          if (placedUnit) continue;
          // Try any supported non-unit piece outside `frontier` first so a unit's support can land.
          for (uint32_t p : set)
            if (remaining[p] && inIntactRequested(p) < 0 && supported(p, placed) && constraintsMet(p, placed)) nonUnit.push_back(p);
          if (!nonUnit.empty()) {
            std::sort(nonUnit.begin(), nonUnit.end(), forwardRank);
            candidates = std::move(nonUnit);
          } else {
            const int ui = inIntactRequested(candidates.front());
            if (ui >= 0 && placeRequested(requestedUnits[static_cast<size_t>(ui)], true)) continue;
          }
        }
      }

      // Pass 1: straight insertion for any ready candidate in this frontier (first valid wins).
      bool placedOne = false;
      std::vector<Extraction> failed(candidates.size());
      std::vector<uint8_t> fromCache(candidates.size(), 0);
      for (size_t i = 0; i < candidates.size(); i++) {
        const uint32_t p = candidates[i];
        if (pass1Failed[p]) {
          failed[i] = cachedFail[p];
          fromCache[i] = 1;
          continue;
        }
        World::Present withP = placed;
        withP[p] = 1;
        Extraction e = extract(ctx, unitOf({p}), &withP, bounds, authoredAxis(p), false);
        extractions++;
        if (e.ok) {
          builtMoves.push_back(makeMove(unitOf({p}), UnitSource::Piece, e, Flag::None));
          builtSubs.emplace_back(std::nullopt);
          placed[p] = 1;
          remaining[p] = 0;
          left--;
          last = &ctx.model.pieces()[p];
          clearMatesPass1(p);
          std::fill(repairFailed.begin(), repairFailed.end(), 0);
          placedOne = true;
          break;
        }
        pass1Failed[p] = 1;
        cachedFail[p] = e;
        failed[i] = std::move(e);
      }
      if (placedOne) continue;

      // Pass 2: one-turn insertion for any NoExit candidate.
      for (size_t i = 0; i < candidates.size(); i++) {
        if (failed[i].why != Flag::NoExit) continue;
        const uint32_t p = candidates[i];
        World::Present withP = placed;
        withP[p] = 1;
        Extraction e = extract(ctx, unitOf({p}), &withP, bounds, authoredAxis(p), true);
        extractions++;
        if (e.ok) {
          builtMoves.push_back(makeMove(unitOf({p}), UnitSource::Piece, e, Flag::None));
          builtSubs.emplace_back(std::nullopt);
          placed[p] = 1;
          remaining[p] = 0;
          left--;
          last = &ctx.model.pieces()[p];
          clearMatesPass1(p);
          std::fill(repairFailed.begin(), repairFailed.end(), 0);
          placedOne = true;
          break;
        }
        cachedFail[p] = e;
        fromCache[i] = 0;
        failed[i] = std::move(e);
      }
      if (placedOne) continue;

      auto ensureFresh = [&](size_t ci) {
        if (!fromCache[ci]) return;
        const uint32_t p = candidates[ci];
        World::Present withP = placed;
        withP[p] = 1;
        failed[ci] = extract(ctx, unitOf({p}), &withP, bounds, authoredAxis(p), false);
        extractions++;
        cachedFail[p] = failed[ci];
        fromCache[ci] = 0;
      };

      // Pass 3: local repair across stuck candidates before flagging anything:
      // (a) splice `p` right before a blocking move or trapping mate (latest first),
      // (b) merge `p` into a connected already-placed move to form a clean subassembly,
      // (c) defer blocking/conflicting moves (and their dependents) after `p`.
      bool repaired = false;
      std::vector<size_t> repairCandidates;
      for (size_t ci = 0; ci < candidates.size() && repairCandidates.size() < 8; ci++)
        if (!repairFailed[candidates[ci]]) {
          ensureFresh(ci);
          repairCandidates.push_back(ci);
        }

      // 3a: Try splicing each stuck candidate right before each blocking move / mate (latest first).
      for (size_t ri = 0; ri < repairCandidates.size() && !repaired && !outOfTime(); ri++) {
        const size_t ci = repairCandidates[ri];
        const uint32_t p = candidates[ci];
        const std::vector<size_t> blockerIdxs = blockerMoveIndices(collectBlockers(p, failed[ci]));
        const bool pConstrained = authored.inPinChain[p] || authored.forced[p];
        for (size_t idx : blockerIdxs) {
          if (outOfTime()) break;
          if (pConstrained || authored.anyConstrained(builtMoves[idx].unit)) {
            bool crossesStep = false;
            for (uint32_t q : builtMoves[idx].unit.pieces)
              if (earlierSteps(stepKey[q], stepKey[p])) {
                crossesStep = true;
                break;
              }
            if (crossesStep) continue;
          }
          if (idx == 0 && !builtMoves.empty() && anyOnTableInSet && !onTable[p] && !connectedTo(p, builtMoves[0].unit)) continue;
          World::Present beforeB = built ? *built : World::Present(n, 0);
          for (size_t k = 0; k < idx; k++)
            for (uint32_t q : builtMoves[k].unit.pieces) beforeB[q] = 1;
          if (!moveSupported(unitOf({p}), beforeB, idx > 0) || !constraintsMet(p, beforeB)) continue;
          World::Present withP = beforeB;
          withP[p] = 1;
          if (idx == 0 && !builtMoves.empty() && !moveSupported(builtMoves[0].unit, withP, true)) continue;
          Extraction ep = extract(ctx, unitOf({p}), &withP, bounds, authoredAxis(p), true);
          extractions++;
          if (!ep.ok) continue;
          std::vector<std::pair<size_t, Extraction>> updates;
          if (!verifySuffix(idx, withP, p, updates)) continue;
          for (auto& [k, ek] : updates) {
            Move& m = builtMoves[k];
            m.insertion = -ek.direction;
            m.seatTravel = ek.seatTravel;
            m.path = std::move(ek.path);
          }
          builtMoves.insert(builtMoves.begin() + static_cast<std::ptrdiff_t>(idx), makeMove(unitOf({p}), UnitSource::Piece, ep, Flag::None));
          builtSubs.insert(builtSubs.begin() + static_cast<std::ptrdiff_t>(idx), std::nullopt);
          placed[p] = 1;
          remaining[p] = 0;
          left--;
          last = &ctx.model.pieces()[p];
          resetCaches();
          repaired = true;
          break;
        }
      }
      if (repaired) continue;

      // 3b: Merge `p` into a connected already-placed move (up to kMaxGroup pieces).
      const size_t mergeCap = std::min<size_t>(repairCandidates.size(), 4);
      for (size_t ri = 0; ri < mergeCap && !repaired && !outOfTime(); ri++) {
        const size_t ci = repairCandidates[ri];
        const uint32_t p = candidates[ci];
        const std::vector<size_t> blockerIdxs = blockerMoveIndices(collectBlockers(p, failed[ci]));
        size_t triedMerges = 0;
        for (size_t idx : blockerIdxs) {
          if (outOfTime() || triedMerges >= 4) break;
          const Move& mb = builtMoves[idx];
          if (authored.inPinChain[p] || authored.forced[p] || authored.anyConstrained(mb.unit)) continue;
          if (hasAuthoredFlight(p) ||
              std::any_of(mb.unit.pieces.begin(), mb.unit.pieces.end(), [&](uint32_t q) { return hasAuthoredFlight(q); }))
            continue;
          if (mb.unit.pieces.size() >= static_cast<size_t>(kMaxGroup) || mb.flag != Flag::None || !connectedTo(p, mb.unit)) continue;
          triedMerges++;
          World::Present beforeB = built ? *built : World::Present(n, 0);
          for (size_t k = 0; k < idx; k++)
            for (uint32_t q : builtMoves[k].unit.pieces) beforeB[q] = 1;
          std::vector<uint32_t> mergedPieces = mb.unit.pieces;
          mergedPieces.push_back(p);
          Unit merged = unitOf(std::move(mergedPieces));
          if (apart(merged.pieces, UnitSource::Grown)) continue;
          if (!moveConstraintsMet(merged, beforeB)) continue;
          World::Present withMerged = beforeB;
          for (uint32_t q : merged.pieces) withMerged[q] = 1;
          Extraction eu = extract(ctx, merged, &withMerged, bounds, {}, true);
          extractions++;
          if (!eu.ok) continue;
          Plan sub;
          takeApart(merged.pieces, sub, 1);
          if (hasFlaggedMove(sub)) continue;
          std::vector<std::pair<size_t, Extraction>> updates;
          if (!verifySuffix(idx + 1, withMerged, p, updates)) continue;
          for (auto& [k, ek] : updates) {
            Move& m = builtMoves[k];
            m.insertion = -ek.direction;
            m.seatTravel = ek.seatTravel;
            m.path = std::move(ek.path);
          }
          builtMoves[idx] = makeMove(std::move(merged), UnitSource::Grown, eu, Flag::None);
          builtMoves[idx].stuck = p, builtMoves[idx].stuckBy = failed[ci].blocker, builtMoves[idx].stuckWhy = failed[ci].why;
          builtSubs[idx] = std::move(sub);
          placed[p] = 1;
          remaining[p] = 0;
          left--;
          last = &ctx.model.pieces()[p];
          resetCaches();
          repaired = true;
          break;
        }
      }
      if (repaired) continue;

      // 3c: Defer blocking/conflicting moves (and their dependents) after `p`.
      const size_t deferCap = std::min<size_t>(repairCandidates.size(), 2);
      for (size_t ri = 0; ri < deferCap && !repaired && !outOfTime(); ri++) {
        const size_t ci = repairCandidates[ri];
        if (tryDeferRepair(candidates[ci], failed[ci])) {
          resetCaches();
          repaired = true;
        }
      }
      if (repaired) continue;
      for (size_t ri = 0; ri < deferCap; ri++) repairFailed[candidates[repairCandidates[ri]]] = 1;

      // Pass 4: unresolvable overlap/deadlock — flag `p` in place in its own step so earlier steps
      // are never disturbed.
      ensureFresh(0);
      const uint32_t p = candidates.front();
      const Extraction& epFail = failed.front();
      const Flag why = epFail.why == Flag::None ? Flag::Blocked : epFail.why;
      builtMoves.push_back(makeMove(unitOf({p}), UnitSource::Piece, epFail, why));
      builtSubs.emplace_back(std::nullopt);
      placed[p] = 1;
      remaining[p] = 0;
      left--;
      last = &ctx.model.pieces()[p];
      clearMatesPass1(p);
      // Connected neighbours (and stuck candidates sharing a blocker) may now participate in a repair.
      const std::vector<uint32_t> flaggedBlockers = collectBlockers(p, epFail);
      for (uint32_t ci : ctx.connectionsOf[p]) {
        const Connection& c = ctx.graph.connections[ci];
        const uint32_t other = c.a == p ? c.b : c.a;
        repairFailed[other] = 0;
      }
      for (size_t ci = 1; ci < candidates.size(); ci++) {
        const uint32_t q = candidates[ci];
        if (!repairFailed[q]) continue;
        if (failed[ci].blocker < n && std::binary_search(flaggedBlockers.begin(), flaggedBlockers.end(), failed[ci].blocker)) {
          repairFailed[q] = 0;
          continue;
        }
        for (uint32_t b : failed[ci].stoppedBy)
          if (std::binary_search(flaggedBlockers.begin(), flaggedBlockers.end(), b)) {
            repairFailed[q] = 0;
            break;
          }
      }
    }

    for (size_t k = 0; k < builtMoves.size(); k++) {
      if (builtSubs[k]) {
        builtMoves[k].sub = static_cast<int>(out.subs.size());
        out.subs.push_back(std::move(*builtSubs[k]));
      } else {
        builtMoves[k].sub = -1;
      }
      out.moves.push_back(std::move(builtMoves[k]));
    }
  }
};

}  // namespace

Units findUnits(const Model& model, const connect::Graph& graph) {
  Units out;
  const auto& pieces = model.pieces();
  const uint32_t n = static_cast<uint32_t>(pieces.size());
  out.authoredOf.resize(n);
  out.bodyOf.resize(n);
  // Every use of a submodel: the pieces whose ids start with that use's item ("<item>/" per
  // level). Not the submodel's name: two uses of one submodel are two things, in two places.
  std::map<std::string, std::vector<uint32_t>> byUse;
  for (uint32_t i = 0; i < n; i++) {
    const std::string& id = pieces[i].id;
    size_t from = 0;
    for (size_t depth = 0; depth < pieces[i].path.size(); depth++) {
      const size_t slash = id.find('/', from);
      if (slash == std::string::npos) break;
      byUse[id.substr(0, slash)].push_back(i);
      from = slash + 1;
    }
  }
  // A use goes in as one only where its pieces hold each other: each set of them joined through
  // the use's own pieces is a unit of its own. Pieces of a use that are not joined to each other
  // (a loose part left in a submodel, things fixed to the model each on its own) have nothing to
  // be carried in on together, and a unit made of them would put some of them in floating.
  std::vector<std::vector<uint32_t>> joinedTo(n);
  for (const connect::Connection& c : graph.connections)
    if (c.a < n && c.b < n) joinedTo[c.a].push_back(c.b), joinedTo[c.b].push_back(c.a);
  std::vector<uint32_t> inUse(n, 0), seen(n, 0);  // per piece: the last use it was in, and looked at in
  uint32_t use = 0;
  std::vector<Unit> authored;
  for (auto& [name, list] : byUse) {
    if (list.size() < 2 || list.size() >= n) continue;
    use++;
    for (uint32_t p : list) inUse[p] = use;
    for (uint32_t start : list) {
      if (seen[start] == use) continue;
      seen[start] = use;
      std::vector<uint32_t> set{start}, todo{start};
      while (!todo.empty()) {
        const uint32_t p = todo.back();
        todo.pop_back();
        for (uint32_t q : joinedTo[p])
          if (inUse[q] == use && seen[q] != use) seen[q] = use, set.push_back(q), todo.push_back(q);
      }
      if (set.size() < 2) continue;
      std::sort(set.begin(), set.end());
      authored.push_back({std::move(set)});
    }
  }
  std::sort(authored.begin(), authored.end(), [](const Unit& a, const Unit& b) { return a.pieces.size() != b.pieces.size() ? a.pieces.size() < b.pieces.size() : a.pieces < b.pieces; });
  authored.erase(std::unique(authored.begin(), authored.end(), [](const Unit& a, const Unit& b) { return a.pieces == b.pieces; }), authored.end());
  out.authored = std::move(authored);
  for (uint32_t g = 0; g < out.authored.size(); g++)
    for (uint32_t p : out.authored[g].pieces) out.authoredOf[p].push_back(g);
  // Rigid bodies of more than one piece.
  std::map<uint32_t, std::vector<uint32_t>> byBody;
  for (uint32_t i = 0; i < n && i < graph.body.size(); i++) byBody[graph.body[i]].push_back(i);
  for (auto& [id, list] : byBody) {
    if (list.size() < 2 || list.size() >= n) continue;
    for (uint32_t p : list) out.bodyOf[p].push_back(static_cast<uint32_t>(out.bodies.size()));
    out.bodies.push_back({list});
  }
  return out;
}

namespace {

/// The use of a submodel these pieces all lie in: the ids' common path.
std::string commonUse(const Model& model, const std::vector<uint32_t>& pieces) {
  if (pieces.empty()) return {};
  const std::string& first = model.pieces()[pieces.front()].id;
  size_t common = first.size();
  for (uint32_t p : pieces) {
    const std::string& id = model.pieces()[p].id;
    size_t k = 0;
    while (k < common && k < id.size() && id[k] == first[k]) k++;
    common = k;
  }
  const size_t slash = first.substr(0, common).rfind('/');
  return slash == std::string::npos ? std::string{} : first.substr(0, slash);
}

}  // namespace

const JoinChoice* joinChoice(const std::vector<JoinChoice>& choices, const Model& model, const std::vector<uint32_t>& pieces, UnitSource source) {
  const JoinChoice* best = nullptr;
  for (const JoinChoice& c : choices) {
    if (pieces.size() < 2 || pieces.size() > c.pieces.size() || c.use != (source == UnitSource::Authored)) continue;
    if (!std::includes(c.pieces.begin(), c.pieces.end(), pieces.begin(), pieces.end())) continue;
    if (c.use && pieces.size() != c.pieces.size() && commonUse(model, pieces) != commonUse(model, c.pieces)) continue;
    if (!best || c.pieces.size() < best->pieces.size()) best = &c;
  }
  return best;
}

bool keptApart(const std::vector<JoinChoice>& choices, const Model& model, const std::vector<uint32_t>& pieces, UnitSource source) {
  if (const JoinChoice* choice = joinChoice(choices, model, pieces, source)) return choice->join == Join::Apart;
  if (source == UnitSource::Authored) return false;
  for (const JoinChoice& c : choices) {  // not regrouped with others either
    if (c.join != Join::Apart) continue;
    if (c.use) {
      if (c.pieces == pieces) return true;
      continue;
    }
    size_t shared = 0;
    for (uint32_t p : pieces) shared += std::binary_search(c.pieces.begin(), c.pieces.end(), p) ? 1 : 0;
    if (shared > 1) return true;
  }
  return false;
}

Unit growUnit(const Context& ctx, uint32_t piece, const World::Present* present, std::vector<uint32_t>* read) {
  return growUnitAllowed(ctx, piece, present, nullptr, read);
}

Plan planInternal(const Model& model, const connect::Graph& graph, const World& world, const Options& options) {
  const auto started = std::chrono::steady_clock::now();
  Plan out;
  const uint32_t n = static_cast<uint32_t>(model.pieces().size());
  if (n == 0) return out;
  Context ctx(model, graph, world, options.down);
  Units units = findUnits(model, graph);
  units.customOf.resize(n);
  if (options.authored) {
    for (const JoinChoice& c : options.authored->joins) {
      if (c.join == Join::Apart || c.pieces.size() < 2 || c.pieces.size() >= n) continue;
      std::vector<uint32_t> sorted = c.pieces;
      std::sort(sorted.begin(), sorted.end());
      sorted.erase(std::unique(sorted.begin(), sorted.end()), sorted.end());
      if (sorted.size() < 2 || sorted.size() >= n || sorted.back() >= n) continue;
      if (c.use) {
        const bool exists = std::any_of(units.authored.begin(), units.authored.end(),
                                        [&](const Unit& u) { return u.pieces == sorted; });
        if (!exists) {
          const uint32_t gi = static_cast<uint32_t>(units.authored.size());
          units.authored.push_back({sorted});
          for (uint32_t p : sorted) units.authoredOf[p].push_back(gi);
        }
      } else if (c.custom) {
        const bool exists = std::any_of(units.custom.begin(), units.custom.end(),
                                        [&](const Unit& u) { return u.pieces == sorted; });
        if (!exists) {
          const uint32_t gi = static_cast<uint32_t>(units.custom.size());
          units.custom.push_back({sorted});
          for (uint32_t p : sorted) units.customOf[p].push_back(gi);
        }
      }
    }
  }
  const AuthoredOrder authored(n, options.authored);
  Sequencer seq{ctx, units, options, authored, options.pool ? *options.pool : JobPool::shared(), started, 0, false};

  // Groups of joined pieces (also merging components linked by authored ordering constraints),
  // largest first; unconstrained pieces joined to nothing come after.
  std::vector<uint32_t> parent(n);
  std::iota(parent.begin(), parent.end(), 0u);
  auto findRoot = [&](uint32_t x) {
    while (parent[x] != x) x = parent[x] = parent[parent[x]];
    return x;
  };
  auto unite = [&](uint32_t a, uint32_t b) {
    if (a >= n || b >= n) return;
    a = findRoot(a), b = findRoot(b);
    if (a != b) parent[std::max(a, b)] = std::min(a, b);
  };
  {
    std::unordered_map<uint32_t, uint32_t> firstInGroup;
    for (uint32_t i = 0; i < n; i++) {
      const uint32_t g = i < graph.group.size() ? graph.group[i] : i;
      const auto [it, fresh] = firstInGroup.try_emplace(g, i);
      if (!fresh) unite(it->second, i);
    }
    if (options.authored) {
      for (const auto& [first, second] : options.authored->after) unite(first, second);
      for (const auto& chain : authored.chains) {
        uint32_t anchor = UINT32_MAX;
        for (const auto& bucket : chain)
          for (uint32_t p : bucket)
            if (anchor == UINT32_MAX) anchor = p;
            else unite(anchor, p);
      }
      for (const JoinChoice& c : options.authored->joins) {
        if (c.join == Join::Apart || c.pieces.size() < 2 || (!c.custom && !c.use)) continue;
        for (size_t k = 1; k < c.pieces.size(); ++k) unite(c.pieces[0], c.pieces[k]);
      }
    }
  }
  std::map<uint32_t, std::vector<uint32_t>> groups;
  for (uint32_t i = 0; i < n; i++) groups[findRoot(i)].push_back(i);
  std::vector<std::vector<uint32_t>> order;
  std::vector<uint32_t> loose;
  for (auto& [id, list] : groups) {
    if (list.size() == 1 && ctx.connectionsOf[list[0]].empty() && groups.size() > 1 &&
        !authored.forced[list[0]] && !authored.inPinChain[list[0]])
      loose.push_back(list[0]);
    else
      order.push_back(std::move(list));
  }
  std::sort(order.begin(), order.end(), [](const auto& a, const auto& b) { return a.size() != b.size() ? a.size() > b.size() : a.front() < b.front(); });
  World::Present built(n, 0);
  for (const std::vector<uint32_t>& set : order) {
    if (options.order == Order::Forward) seq.buildForward(set, out, &built);
    else seq.takeApart(set, out, 0, &built);
    for (uint32_t p : set) built[p] = 1;
  }

  // A piece joined to nothing in the file cannot be put in "joined to what is built". It is set
  // down after everything else, from above if the way is clear, and says so.
  if (!loose.empty()) {
    World::Present all(n, 1);
    Box bounds;
    for (uint32_t i = 0; i < n; i++) bounds.merge(world.box(i));
    std::vector<Extraction> found(loose.size());
    seq.pool.parallelFor(loose.size(), [&](size_t i) { found[i] = extract(ctx, Unit{{loose[i]}}, &all, bounds); });
    for (size_t i = 0; i < loose.size(); i++) {
      Move m;
      m.unit = {{loose[i]}};
      m.flag = Flag::Unjoined;
      m.insertion = found[i].ok ? -found[i].direction : ctx.down;
      m.path = found[i].ok ? found[i].path : std::vector<Xform>{};
      out.moves.push_back(std::move(m));
    }
  }
  // What the author set stands. An axis is marked; a flight replaces the planner's path, and is
  // flagged if it passes through something already built.
  if (options.authored) {
    struct Quat {
      double w = 1, x = 0, y = 0, z = 0;
    };
    auto quatOf = [](const Mat3& r) -> Quat {
      const double* m = r.m;
      Quat q;
      const double tr = m[0] + m[4] + m[8];
      if (tr > 0) {
        const double s = std::sqrt(tr + 1) * 2;
        q = {0.25 * s, (m[7] - m[5]) / s, (m[2] - m[6]) / s, (m[3] - m[1]) / s};
      } else if (m[0] > m[4] && m[0] > m[8]) {
        const double s = std::sqrt(1 + m[0] - m[4] - m[8]) * 2;
        q = {(m[7] - m[5]) / s, 0.25 * s, (m[1] + m[3]) / s, (m[2] + m[6]) / s};
      } else if (m[4] > m[8]) {
        const double s = std::sqrt(1 + m[4] - m[0] - m[8]) * 2;
        q = {(m[2] - m[6]) / s, (m[1] + m[3]) / s, 0.25 * s, (m[5] + m[7]) / s};
      } else {
        const double s = std::sqrt(1 + m[8] - m[0] - m[4]) * 2;
        q = {(m[3] - m[1]) / s, (m[2] + m[6]) / s, (m[5] + m[7]) / s, 0.25 * s};
      }
      const double l = std::sqrt(q.w * q.w + q.x * q.x + q.y * q.y + q.z * q.z);
      return l > 0 ? Quat{q.w / l, q.x / l, q.y / l, q.z / l} : Quat{};
    };
    auto matOf = [](Quat q) -> Mat3 {
      const double w = q.w, x = q.x, y = q.y, z = q.z;
      return Mat3{{1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w),
                   2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w),
                   2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)}};
    };
    auto slerp = [](Quat a, Quat b, double u) -> Quat {
      double d = a.w * b.w + a.x * b.x + a.y * b.y + a.z * b.z;
      if (d < 0) b = {-b.w, -b.x, -b.y, -b.z}, d = -d;
      if (d > 0.9995) {
        Quat q{a.w + (b.w - a.w) * u, a.x + (b.x - a.x) * u, a.y + (b.y - a.y) * u, a.z + (b.z - a.z) * u};
        const double l = std::sqrt(q.w * q.w + q.x * q.x + q.y * q.y + q.z * q.z);
        return l > 0 ? Quat{q.w / l, q.x / l, q.y / l, q.z / l} : Quat{};
      }
      const double th = std::acos(std::clamp(d, -1.0, 1.0)), s = std::sin(th);
      const double ka = std::sin((1 - u) * th) / s, kb = std::sin(u * th) / s;
      return {ka * a.w + kb * b.w, ka * a.x + kb * b.x, ka * a.y + kb * b.y, ka * a.z + kb * b.z};
    };
    auto sameMat = [](const Mat3& a, const Mat3& b) {
      for (int i = 0; i < 9; ++i)
        if (std::abs(a.m[i] - b.m[i]) > 1e-6) return false;
      return true;
    };
    World::Present placed(n, 0);
    std::vector<uint32_t> nearPieces;
    std::function<void(Plan&, World::Present&)> applyAuthored = [&](Plan& plan, World::Present& state) {
      for (Move& m : plan.moves) {
        if (m.sub >= 0 && static_cast<size_t>(m.sub) < plan.subs.size()) {
          World::Present subState(n, 0);
          applyAuthored(plan.subs[static_cast<size_t>(m.sub)], subState);
        }
        if (m.unit.pieces.size() == 1) {
          const uint32_t p = m.unit.pieces[0];
          if (p < options.authored->insertionAxis.size() && length(options.authored->insertionAxis[p]) > 0) m.authoredAxis = true;
          if (p < options.authored->flight.size() && options.authored->flight[p].size() >= 2 && m.flag != Flag::Budget) {
            const std::vector<Xform>& flight = options.authored->flight[p];
            m.path.assign(flight.rbegin(), flight.rend());  // seat first
            m.authoredFlight = true;
            m.flag = Flag::None;
            m.blocker = UINT32_MAX;
            const Box pBox = world.box(p);
            const Vec3 pivot = pBox.empty() ? Vec3{} : (pBox.min + pBox.max) * 0.5;
            const double radius = pBox.empty() ? 0.0 : 0.5 * length(pBox.max - pBox.min);
            Vec3 in{};
            for (size_t k = 1; k < m.path.size(); ++k) {
              const Vec3 delta = pivot - m.path[k].apply(pivot);
              const double d = length(delta);
              if (d > 1e-6) {
                in = delta * (1.0 / d);
                break;
              }
            }
            if (length(in) > 0) m.insertion = in;
            // Exempt the piece's own mate zones with already-placed neighbors near its seat so
            // densely sampled seating legs sliding onto mating studs/pins are not falsely flagged.
            std::vector<collide::Zone> mateZones;
            double seatReach = 0;
            const Vec3 outDir = length(in) > 0 ? -in : Vec3{};
            for (uint32_t ci : ctx.connectionsOf[p]) {
              const Connection& c = graph.connections[ci];
              const uint32_t other = c.a == p ? c.b : c.a;
              if (other >= state.size() || !state[other]) continue;
              for (uint32_t k = 0; k < c.zoneCount; ++k) {
                const size_t at = static_cast<size_t>(c.firstZone) + k;
                if (at >= graph.releases.size() || at >= graph.zones.size()) break;
                if (graph.releases[at].kind != connect::ReleaseKind::Any)
                  seatReach = std::max(seatReach, graph.releases[at].travel);
              }
            }
            const double mateMargin = seatReach + kClearMargin;
            for (uint32_t ci : ctx.connectionsOf[p]) {
              const Connection& c = graph.connections[ci];
              const uint32_t other = c.a == p ? c.b : c.a;
              if (other >= state.size() || !state[other]) continue;
              for (uint32_t k = 0; k < c.zoneCount; ++k) {
                const size_t at = static_cast<size_t>(c.firstZone) + k;
                if (at >= graph.releases.size() || at >= graph.zones.size()) break;
                const connect::MateZone& z = graph.zones[at];
                const double stride = std::max(1.0, z.radius);
                const double carried = length(outDir) > 0 && carriesZone(graph.releases[at], outDir) ? mateMargin + stride : 0;
                for (double s = 0; s <= carried; s += stride)
                  mateZones.push_back({z.a + outDir * s, z.b + outDir * s, z.radius, p, other});
              }
            }
            // For sparse paths (<= 3 poses), skip leg 1 (the seat leg, the certifier's to judge).
            // For dense paths (> 3 poses), check all legs with mate zones exempt near the seat,
            // and sweep rotating legs around the piece's pivot rather than shifting by raw Xform::t.
            const size_t minLeg = m.path.size() > 3 ? 1 : 2;
            const std::vector<collide::Zone> noZones;
            const auto& shape = world.shape(p);
            const Xform& restPose = world.pose(p);
            for (size_t leg = m.path.size(); leg-- > minLeg && m.flag == Flag::None;) {
              const Xform& a = m.path[leg];
              const Xform& b = m.path[leg - 1];
              const Vec3 pa = a.apply(pivot), pb = b.apply(pivot);
              const Vec3 step = pb - pa;
              const double len = length(step);
              const bool nearSeat = leg == 1 || length(pa - pivot) <= mateMargin + kTravelTol ||
                                    length(pb - pivot) <= mateMargin + kTravelTol;
              const auto& zones = nearSeat ? mateZones : noZones;
              if (sameMat(a.r, b.r)) {
                if (len > 0 && world.clearTravel(m.unit.pieces, step * (1 / len), len, &state, zones, &m.blocker, a) < len - kTravelTol)
                  m.flag = Flag::AuthoredCrossing;
              } else if (!shape.nodes.empty()) {
                const Quat qa = quatOf(a.r), qb = quatOf(b.r);
                const double dotQ = std::clamp(std::abs(qa.w * qb.w + qa.x * qb.x + qa.y * qb.y + qa.z * qb.z), 0.0, 1.0);
                const double arc = radius * 2 * std::acos(dotQ);
                const int steps = std::clamp(static_cast<int>(std::ceil((len + arc) / collide::kSweepStep)), 1, 64);
                Box swept;
                const Vec3 pad{radius + 1.0, radius + 1.0, radius + 1.0};
                swept.grow(pa - pad), swept.grow(pa + pad), swept.grow(pb - pad), swept.grow(pb + pad);
                nearPieces.clear();
                world.near(swept, &state, nearPieces);
                for (int si = 0; si <= steps && m.flag == Flag::None; ++si) {
                  if (leg == 1 && si == steps) continue;  // seated rest overlap is not this flight's crossing
                  const double u = static_cast<double>(si) / steps;
                  const Mat3 r = matOf(slerp(qa, qb, u));
                  const Vec3 c = pa + step * u;
                  const Xform pose = Xform{r, c - r * pivot} * restPose;
                  const Box curBox = shape.bounds.transformed(pose);
                  for (uint32_t q : nearPieces) {
                    if (q == p) continue;
                    const Box& qbBox = world.box(q);
                    if (qbBox.min.x > curBox.max.x || curBox.min.x > qbBox.max.x ||
                        qbBox.min.y > curBox.max.y || curBox.min.y > qbBox.max.y ||
                        qbBox.min.z > curBox.max.z || curBox.min.z > qbBox.max.z) continue;
                    if (collide::overlap(shape, pose, world.shape(q), world.pose(q), zones)) {
                      m.flag = Flag::AuthoredCrossing;
                      m.blocker = q;
                      break;
                    }
                  }
                }
              }
            }
          }
        }
        for (uint32_t p : m.unit.pieces) state[p] = 1;
      }
    };
    applyAuthored(out, placed);
  }
  out.complete = !seq.stopped;
  out.extractions = seq.extractions;
  out.planMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - started).count();
  return out;
}

Plan plan(const Model& model, const connect::Graph& graph, ldraw::PartCache& parts, collide::ShapeCache& shapes, const Options& options) {
  const auto started = std::chrono::steady_clock::now();
  const World world(model, parts, shapes, options.travelCache);
  Plan out = planInternal(model, graph, world, options);
  out.planMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - started).count();
  return out;
}

Plan planInferred(const Model& model, connect::Graph& graph, connect::ConnectorDb& connectors, ldraw::PartCache& parts, collide::ShapeCache& shapes,
                  const Options& options, connect::Inferred* inferred) {
  const World world(model, parts, shapes, options.travelCache);
  connect::Inferred got = connect::inferJoints(graph, model, connectors, world);
  Plan out = planInternal(model, graph, world, options);
  if (got.relaxed + got.documented > 0 && out.complete) {
    std::vector<uint8_t> stuck(model.pieces().size(), 0);
    std::function<void(const Plan&)> mark = [&](const Plan& p) {
      for (const Move& m : p.moves)
        if (m.flag == Flag::Blocked || m.flag == Flag::NoDirection)
          for (uint32_t q : m.unit.pieces)
            if (q < stuck.size()) stuck[q] = 1;
      for (const Plan& s : p.subs) mark(s);
    };
    mark(out);
    const size_t before = graph.connections.size();
    std::erase_if(graph.connections, [&](const Connection& c) { return c.found != connect::Found::Connectors && (stuck[c.a] || stuck[c.b]); });
    got.dropped = static_cast<uint32_t>(before - graph.connections.size());
    if (got.dropped > 0) {
      connect::regroup(graph);
      out = planInternal(model, graph, world, options);
    }
  }
  if (inferred) *inferred = got;
  return out;
}

}  // namespace bm::plan
