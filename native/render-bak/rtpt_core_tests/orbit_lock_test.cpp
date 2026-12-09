// RTPT-OL shared predicate checks. Portable C++: the same scalar code the Metal shader runs.
#include "../shaders/orbit_lock.metal"
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>

static int checks = 0;
static void need(bool v, const char* what) {
  ++checks;
  if (!v) throw std::runtime_error(what);
}

int main() {
  try {
    // Threshold boundaries: a hair below either limit must retrace.
    need(rtptOrbitHistoryConverged(kRtptOrbitMinWeight, kRtptOrbitMinLen), "limits accepted");
    need(!rtptOrbitHistoryConverged(kRtptOrbitMinWeight - 1e-4f, kRtptOrbitMinLen), "weight below limit refused");
    need(!rtptOrbitHistoryConverged(kRtptOrbitMinWeight, kRtptOrbitMinLen - 1e-4f), "length below limit refused");
    need(!rtptOrbitHistoryConverged(0.0f, 1e9f), "no valid tap refused");
    need(!rtptOrbitHistoryConverged(1.0f, 0.0f), "cold history refused");

    std::printf("{\"checks\":%d,\"metal_executed\":false,\"scope\":\"shared GI lock thresholds\"}\n", checks);
    return 0;
  } catch (const std::exception& e) {
    std::cerr << "FAIL " << e.what() << '\n';
    return 1;
  }
}
