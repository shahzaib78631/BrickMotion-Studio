#include "bm/gen/car8/adopt.h"
#include <algorithm>
#include "bm/collide/world.h"
#include "bm/connect/graph.h"

namespace bm::gen::car8 {
namespace {
/// Pieces of `b` whose origins lie within this of the newcomer's are tested against it.
constexpr double kNear = 200;
}  // namespace

bool passesThrough(Env& env, const Builder& b, const std::string& part, int colour, const Xform& world, const std::vector<bool>* against) {
  Model::Data data{{}, {}, {}, env.library.withInline({}), {}};
  const auto add = [&](const std::string& name, int c, const Xform& w) {
    Piece p;
    p.id = std::to_string(data.pieces.size());
    p.part = name;
    p.color = c;
    p.world = w;
    data.pieces.push_back(std::move(p));
  };
  for (size_t k = 0; k < b.pieces().size(); k++) {
    const auto& p = b.pieces()[k];
    if (length(p.world.t - world.t) < kNear && (!against || (k < against->size() && (*against)[k]))) add(p.part, p.colour, p.world);
  }
  add(part.size() > 4 && part.compare(part.size() - 4, 4, ".dat") == 0 ? part : part + ".dat", colour, world);
  const Model m(std::move(data));
  const connect::Graph graph = connect::buildGraph(m, env.db, &env.gears, &env.cache);
  const uint32_t last = static_cast<uint32_t>(m.pieces().size() - 1);
  for (const collide::Overlap& o : collide::findOverlaps(m, graph, env.cache, env.shapes).overlaps)
    if (o.a == last || o.b == last) return true;
  return false;
}

Adopted adopt(Builder& b, Env& env, const Model& model, size_t root, const AdoptOptions& options) {
  const auto& pieces = model.pieces();
  Adopted out;
  b.root(pieces[root].part, pieces[root].color, pieces[root].world, "chassis", "base");
  out.order.push_back(root);
  std::vector<size_t> left;
  for (size_t i = 0; i < pieces.size(); i++)
    if (i != root) left.push_back(i);
  const auto label = [](size_t i) { return "p" + std::to_string(i); };
  // Placed pieces (by builder index) from a car other than model piece i's, and the base.
  std::vector<size_t> placedFrom;  // builder index -> model piece
  const auto others = [&](size_t i) {
    std::vector<bool> out(b.pieces().size(), true);
    if (options.donor.size() != pieces.size()) return out;
    for (size_t k = 0; k < out.size() && k < placedFrom.size(); k++)
      out[k] = placedFrom[k] == root || options.donor[placedFrom[k]] != options.donor[i];
    return out;
  };
  const auto clashes = [&](size_t i, const Xform& w) {
    const std::vector<bool> against = others(i);
    return passesThrough(env, b, pieces[i].part, pieces[i].color, w, &against);
  };
  placedFrom.push_back(root);
  // Whether piece i at `w` would be accepted; with `clash`, also that it passes through nothing.
  const auto fits = [&](size_t i, const Xform& w) {
    Builder trial = b;
    // A moved piece is no longer where its designer put it: judged against every piece.
    return trial.place(pieces[i].part, pieces[i].color, w, label(i)) && !passesThrough(env, b, pieces[i].part, pieces[i].color, w);
  };

  // With tiers, the first tier is placed to a standstill before the rest is tried.
  const size_t tiers = options.first > 0 && options.first < pieces.size() ? 2 : 1;
  for (size_t tier = 0; tier < tiers; tier++)
  for (bool progress = true; progress && !left.empty();) {
    progress = false;
    std::vector<size_t> still;
    for (size_t i : left) {
      if (tiers == 2 && tier == 0 && i >= options.first) {
        still.push_back(i);
        continue;
      }
      if (options.clash) {
        Builder trial = b;
        if (trial.place(pieces[i].part, pieces[i].color, pieces[i].world, label(i)) && clashes(i, pieces[i].world)) {
          out.dropped[i] = label(i) + ": " + pieces[i].part + " passes through a piece already placed";
          out.left.erase(i);
          continue;
        }
      }
      if (b.place(pieces[i].part, pieces[i].color, pieces[i].world, label(i))) {
        placedFrom.push_back(i);
        out.order.push_back(i);
        out.left.erase(i);
        progress = true;
      } else {
        out.left[i] = b.error();
        still.push_back(i);
      }
    }
    left = std::move(still);
  }

  if (options.reseat) {
    std::vector<Vec3> steps;
    for (int dy = -24; dy <= 24; dy += 4)
      for (int dz = -60; dz <= 60; dz += 10)
        if (dy || dz) steps.push_back({0, static_cast<double>(dy), static_cast<double>(dz)});
    std::stable_sort(steps.begin(), steps.end(), [](Vec3 a, Vec3 c) { return length(a) < length(c); });
    for (bool progress = true; progress && !left.empty();) {
      progress = false;
      std::vector<size_t> still;
      for (size_t i : left) {
        bool done = false;
        for (Vec3 d : steps) {
          Xform w = pieces[i].world;
          w.t = w.t + d;
          if (!fits(i, w) || !b.place(pieces[i].part, pieces[i].color, w, label(i))) continue;
          placedFrom.push_back(i);
          out.moved[i] = w;
          out.order.push_back(i);
          out.left.erase(i);
          done = progress = true;
          break;
        }
        if (!done) still.push_back(i);
      }
      left = std::move(still);
    }
  }
  return out;
}

}  // namespace bm::gen::car8
