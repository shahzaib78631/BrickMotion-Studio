#include "bm/gen/car8/span.h"

#include <algorithm>
#include <limits>

namespace bm::gen::car8 {

std::optional<std::vector<int>> solveSpan(int targetLdu, std::span<const int> steps) {
  if (targetLdu < 0) return std::nullopt;
  if (targetLdu == 0) return std::vector<int>{};

  // Deduplicate positive steps and sort descending so larger steps win ties.
  std::vector<int> sorted;
  sorted.reserve(steps.size());
  for (int s : steps)
    if (s > 0) sorted.push_back(s);
  std::sort(sorted.begin(), sorted.end(), std::greater<int>{});
  sorted.erase(std::unique(sorted.begin(), sorted.end()), sorted.end());
  if (sorted.empty()) return std::nullopt;

  constexpr int kInf = std::numeric_limits<int>::max() / 4;
  const size_t n = static_cast<size_t>(targetLdu) + 1;
  std::vector<int> dp(n, kInf);
  std::vector<int> pick(n, -1);
  dp[0] = 0;

  for (int v = 1; v <= targetLdu; v++) {
    for (int s : sorted) {
      if (s > v) continue;
      const int prev = dp[static_cast<size_t>(v - s)];
      if (prev >= kInf) continue;
      const int cand = prev + 1;
      // Strict '<' preserves the largest step `s` on ties because `sorted` is descending.
      if (cand < dp[static_cast<size_t>(v)]) {
        dp[static_cast<size_t>(v)] = cand;
        pick[static_cast<size_t>(v)] = s;
      }
    }
  }

  if (dp[static_cast<size_t>(targetLdu)] >= kInf) return std::nullopt;

  std::vector<int> out;
  out.reserve(static_cast<size_t>(dp[static_cast<size_t>(targetLdu)]));
  for (int v = targetLdu; v > 0;) {
    const int s = pick[static_cast<size_t>(v)];
    out.push_back(s);
    v -= s;
  }
  std::sort(out.begin(), out.end(), std::greater<int>{});
  return out;
}

}  // namespace bm::gen::car8
