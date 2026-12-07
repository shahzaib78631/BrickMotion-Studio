#pragma once
// Exact LDU span solver for LEGO 5:2 SNOT geometry (plate = 8, bracket = 4, jumper = 10, stud = 20, brick = 24).
#include <optional>
#include <span>
#include <vector>

namespace bm::gen::car8 {

/// Finds the fewest steps from `steps` that sum exactly to `targetLdu` (zero residual).
/// Ties are broken by preferring larger steps first (descending order). Returns std::nullopt
/// when no exact decomposition exists or targetLdu < 0.
std::optional<std::vector<int>> solveSpan(int targetLdu, std::span<const int> steps);

/// Standard LEGO SNOT vertical/lateral step sizes: plate (8), bracket plate (4), jumper half-stud (10).
inline constexpr int kSnotSteps[] = {8, 4, 10};

/// Standard LEGO full structural stack step sizes: brick (24), plate (8), bracket (4), jumper (10).
inline constexpr int kStackSteps[] = {24, 8, 4, 10};

}  // namespace bm::gen::car8
