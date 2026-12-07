#pragma once
// Rebuilding a car through the builder from where its pieces already are: a reference car (to
// prove the builder carries a real build) or a car joined from parts of several.
#include <map>
#include <string>
#include <vector>
#include "bm/gen/car8/builder.h"
#include "bm/gen/car8/gates.h"
#include "bm/model.h"

namespace bm::gen::car8 {

struct AdoptOptions {
  /// A piece that would pass through one already placed is dropped for good: where two cars'
  /// pieces both cover a seam band, the one placed first wins.
  bool clash = false;
  /// A piece that mates nothing where it was may move up or down by half plates (to 24 LDU) and
  /// along the car by half studs (to 60 LDU), nearest first, to where it seats without passing
  /// through anything: a windscreen whose cowl came from another car.
  bool reseat = false;
  /// Model pieces [0, first) are placed, pass after pass, before any later piece is tried: the
  /// car that keeps its shape, with what holds it up, ahead of a part grafted on. 0: no tiers.
  size_t first = 0;
  /// Which car each model piece came from. With it, `clash` judges a piece only against pieces
  /// from another car (and the base): one car's own pieces sit as its designer put them, hinged
  /// ones crossing within their mates included. Empty: against every piece.
  std::vector<int> donor;
};

struct Adopted {
  std::vector<size_t> order;                 ///< model pieces in the order placed, the root first
  std::map<size_t, Xform> moved;             ///< pieces reseated, at where they went
  std::map<size_t, std::string> left;        ///< pieces never placed, and why
  std::map<size_t, std::string> dropped;     ///< pieces dropped for passing through another
};

/// Places `model`'s pieces into `b` (empty), starting from piece `root`, pass after pass, each
/// only where it mates something already placed. Labels are "p<index>", the root's "base".
Adopted adopt(Builder& b, Env& env, const Model& model, size_t root, const AdoptOptions& options = {});

/// Whether `part` at `world` passes through a piece of `b` near it, judged the way the overlaps
/// gate judges a car (pieces may cross inside their mates).
/// With `against`, only pieces of `b` it marks (by index) count.
bool passesThrough(Env& env, const Builder& b, const std::string& part, int colour, const Xform& world, const std::vector<bool>* against = nullptr);

}  // namespace bm::gen::car8
