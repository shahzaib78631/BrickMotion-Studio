#include "bm/gen/car8/keepout.h"

#include <algorithm>
#include <cmath>
#include <queue>
#include <set>
#include <string>

namespace bm::gen::car8 {
namespace {

std::string bare(std::string_view part) {
  std::string s(part);
  if (s.size() > 4 && s.compare(s.size() - 4, 4, ".dat") == 0) s.resize(s.size() - 4);
  for (char& ch : s)
    if (ch >= 'A' && ch <= 'Z') ch = static_cast<char>(ch - 'A' + 'a');
  return s;
}

bool isTyre(std::string_view part) {
  static constexpr const char* kTyres[] = {
      "18977", "50945", "50951", "44309", "65789", "30699", "61481", "6015",
      "92402", "58090", "56891", "56897", "30391", "11209",
  };
  const std::string b = bare(part);
  for (const char* t : kTyres)
    if (b == t) return true;
  return false;
}

bool isWheelHardware(std::string_view part) {
  static constexpr const char* kWheel[] = {
      "18977", "18976*", "18978*", "18979*", "29117*", "*66727*", "55982", "50945", "50951",
      "58090", "92402",  "56891",  "56897",  "3749",   "4274",    "6587",  "32062", "3705",
      "3706",  "4519",   "3737",   "44292",  "44309",  "65789",   "65635", "65634", "18974",
      "35789", "3387",   "1846",   "65783",  "66897",  "50745",   "98282", "24308*", "49098",
      "93593", "3700",   "6541",   "32000",  "4265c",  "3713",    "6590",
      "56145", "37195",  "65249",  "32123a", "32198",  "98138",
  };
  for (const char* p : kWheel)
    if (matches(p, part)) return true;
  return false;
}

}  // namespace

std::vector<KeepOut> wheelKeepOuts(const Model& model, const connect::Graph& graph, ldraw::PartCache& cache,
                                   double clearance) {
  const auto& pieces = model.pieces();
  // Adjacency over joints so each tyre exempts its own wheel assembly (rim, face cap, pin, axle carrier).
  std::vector<std::vector<uint32_t>> adj(pieces.size());
  for (const connect::Connection& j : graph.connections) {
    if (j.a < pieces.size() && j.b < pieces.size()) {
      adj[j.a].push_back(j.b);
      adj[j.b].push_back(j.a);
    }
  }

  std::vector<KeepOut> out;
  int wheelIndex = 0;
  for (uint32_t i = 0; i < pieces.size(); i++) {
    if (!isTyre(pieces[i].part)) continue;
    const auto mesh = model.mesh(pieces[i].part, cache);
    if (!mesh || mesh->positions.empty()) continue;

    // Compute world-space bounds of the tyre mesh. On a car facing -Z with -Y up, axles run along X.
    double minX = 1e18, maxX = -1e18, minY = 1e18, maxY = -1e18, minZ = 1e18, maxZ = -1e18;
    const auto& pos = mesh->positions;
    for (size_t v = 0; v + 2 < pos.size(); v += 3) {
      const Vec3 w = pieces[i].world.apply({pos[v], pos[v + 1], pos[v + 2]});
      minX = std::min(minX, w.x);
      maxX = std::max(maxX, w.x);
      minY = std::min(minY, w.y);
      maxY = std::max(maxY, w.y);
      minZ = std::min(minZ, w.z);
      maxZ = std::max(maxZ, w.z);
    }
    const double cx = 0.5 * (minX + maxX);
    const double cy = 0.5 * (minY + maxY);
    const double cz = 0.5 * (minZ + maxZ);
    const double radius = 0.25 * ((maxY - minY) + (maxZ - minZ));

    // Exempt the tyre + wheel hardware directly attached within 3 hops of this tyre (plus any arch
    // directly framing it — body plates/bricks/slopes remain checked!).
    std::set<uint32_t> exempt;
    std::queue<std::pair<uint32_t, int>> q;
    exempt.insert(i);
    q.push({i, 0});
    while (!q.empty()) {
      const auto [u, depth] = q.front();
      q.pop();
      if (depth >= 3) continue;
      for (uint32_t v : adj[u]) {
        if (exempt.count(v)) continue;
        if (isWheelHardware(pieces[v].part)) {
          exempt.insert(v);
          q.push({v, depth + 1});
        }
      }
    }
    // Also exempt mudguards / wheel arches positioned around this wheel well (they intentionally wrap
    // tightly over the tyre by LEGO design).
    for (uint32_t p = 0; p < pieces.size(); p++) {
      const std::string b = bare(pieces[p].part);
      if (b == "18974" || b == "35789" || b == "3387" || b == "1846" || b == "65783" || b == "66897" ||
          b == "50745" || b == "98282" || b == "62361" || b == "65734") {
        if (std::abs(pieces[p].world.t.z - cz) < 65.0 && (pieces[p].world.t.x * cx >= 0)) exempt.insert(p);
      }
    }

    KeepOut k;
    k.kind = KeepOut::Cylinder;
    const double padX = clearance * 0.5;
    k.a = {minX - padX, cy, cz};
    k.b = {maxX + padX, cy, cz};
    k.radius = radius + clearance;
    const char* side = cx >= 0 ? "R" : "L";
    const char* end = cz <= 0 ? "F" : "R";
    k.name = std::string("wheel_") + end + side + "_" + std::to_string(++wheelIndex);
    k.exempt.assign(exempt.begin(), exempt.end());
    out.push_back(std::move(k));
  }
  return out;
}

std::vector<KeepOut> wheelKeepOuts(const Model& model, Env& env, double clearance) {
  const connect::Graph graph = connect::buildGraph(model, env.db, &env.gears, &env.cache);
  return wheelKeepOuts(model, graph, env.cache, clearance);
}

KeepOut cockpitKeepOut(Vec3 seatOrigin, const std::vector<uint32_t>& exempt, double halfWidth, double height,
                       double halfDepth) {
  KeepOut k;
  k.kind = KeepOut::Box;
  // -Y is up in LDraw: reserve from 4 LDU above seat cushion up to `height` above it.
  k.a = {seatOrigin.x - halfWidth, seatOrigin.y - height, seatOrigin.z - halfDepth};
  k.b = {seatOrigin.x + halfWidth, seatOrigin.y - 4.0, seatOrigin.z + halfDepth};
  k.name = "cockpit_envelope";
  k.exempt = exempt;
  return k;
}

}  // namespace bm::gen::car8
