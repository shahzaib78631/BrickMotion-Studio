#include "camera_track.h"

#include <algorithm>
#include <cmath>

namespace bmtools {

namespace {
constexpr double kPi = 3.14159265358979323846;
constexpr double kMaxPitch = 1.48;

/// One interpolated quantity at the keys, after yaw has been unwrapped.
struct Channel {
  double v[7];  // target x y z, yaw, pitch, log dist, fov
};

Channel channel(const CameraKey& k) {
  return {{k.target.x, k.target.y, k.target.z, k.yaw, k.pitch, std::log(std::max(1e-6, k.dist)), k.fovDeg}};
}
}  // namespace

CameraKey keyFromView(bm::Vec3 eye, bm::Vec3 target, double fovDeg, double time) {
  CameraKey k;
  k.time = time;
  k.target = target;
  k.fovDeg = fovDeg;
  bm::Vec3 f = target - eye;
  k.dist = std::max(1e-6, bm::length(f));
  f = f * (1.0 / k.dist);
  k.pitch = std::asin(std::clamp(f.y, -1.0, 1.0));
  k.yaw = std::atan2(f.x, f.z);
  return k;
}

CameraPose poseOf(const CameraKey& k) {
  const double pitch = std::clamp(k.pitch, -kMaxPitch, kMaxPitch), cp = std::cos(pitch);
  const bm::Vec3 fwd{cp * std::sin(k.yaw), std::sin(pitch), cp * std::cos(k.yaw)};
  return {k.target - fwd * k.dist, k.target, k.fovDeg};
}

void CameraTrack::sort() {
  std::stable_sort(keys_.begin(), keys_.end(), [](const CameraKey& a, const CameraKey& b) { return a.time < b.time; });
}

void CameraTrack::respace() {
  const size_t n = keys_.size();
  for (size_t i = 0; i < n; i++) keys_[i].time = n == 1 ? 0.0 : duration * double(i) / double(n - 1);
}

int CameraTrack::add(CameraKey key) {
  if (autoSpace) {
    keys_.push_back(key);
    respace();
    return static_cast<int>(keys_.size()) - 1;
  }
  key.time = std::clamp(key.time, 0.0, duration);
  const int same = keyNear(key.time, kSameTime);
  if (same >= 0) {
    keys_[same] = key;
    return same;
  }
  keys_.push_back(key);
  sort();
  return keyNear(key.time, kSameTime);
}

void CameraTrack::update(int index, const CameraKey& view) {
  if (index < 0 || index >= static_cast<int>(keys_.size())) return;
  const double t = keys_[index].time;
  keys_[index] = view;
  keys_[index].time = t;
}

void CameraTrack::remove(int index) {
  if (index < 0 || index >= static_cast<int>(keys_.size())) return;
  keys_.erase(keys_.begin() + index);
  if (autoSpace) respace();
}

int CameraTrack::retime(int index, double time) {
  if (index < 0 || index >= static_cast<int>(keys_.size())) return index;
  CameraKey k = keys_[index];
  k.time = std::clamp(time, 0.0, duration);
  keys_.erase(keys_.begin() + index);
  const auto at = std::upper_bound(keys_.begin(), keys_.end(), k.time, [](double t, const CameraKey& c) { return t < c.time; });
  return static_cast<int>(keys_.insert(at, k) - keys_.begin());
}

void CameraTrack::setDuration(double seconds) {
  seconds = std::max(kMinDuration, seconds);
  if (autoSpace) {
    duration = seconds;
    respace();
    return;
  }
  const double scale = seconds / duration;
  for (CameraKey& k : keys_) k.time *= scale;
  duration = seconds;
}

void CameraTrack::setAutoSpace(bool on) {
  autoSpace = on;
  if (on) respace();
}

int CameraTrack::keyNear(double time, double tolerance) const {
  int best = -1;
  double bestD = tolerance;
  for (size_t i = 0; i < keys_.size(); i++) {
    const double d = std::abs(keys_[i].time - time);
    if (d <= bestD) bestD = d, best = static_cast<int>(i);
  }
  return best;
}

std::optional<CameraKey> CameraTrack::at(double time) const {
  const size_t n = keys_.size();
  if (n == 0) return std::nullopt;
  if (n == 1 || time <= keys_.front().time) {
    CameraKey k = keys_.front();
    k.time = time;
    return k;
  }
  if (time >= keys_.back().time) {
    CameraKey k = keys_.back();
    k.time = time;
    return k;
  }
  // Yaw unwrapped so each step turns the short way round.
  std::vector<Channel> c(n);
  for (size_t i = 0; i < n; i++) {
    c[i] = channel(keys_[i]);
    if (i > 0) {
      double d = c[i].v[3] - c[i - 1].v[3];
      d -= 2 * kPi * std::round(d / (2 * kPi));
      c[i].v[3] = c[i - 1].v[3] + d;
    }
  }
  size_t i = 0;
  while (i + 2 < n && keys_[i + 1].time <= time) i++;
  const double t0 = keys_[i].time, t1 = keys_[i + 1].time, h = t1 - t0;
  const double s = h > 1e-9 ? std::clamp((time - t0) / h, 0.0, 1.0) : 1.0;
  Channel out;
  for (int q = 0; q < 7; q++) {
    const double p0 = c[i].v[q], p1 = c[i + 1].v[q];
    if (motion == KeyMotion::Linear) {
      out.v[q] = p0 + (p1 - p0) * s;
      continue;
    }
    // Hermite with non-uniform Catmull-Rom tangents; the first and last keys start and stop at rest.
    auto tangent = [&](size_t k) {
      if (k == 0 || k + 1 >= n) return 0.0;
      const double dt = keys_[k + 1].time - keys_[k - 1].time;
      return dt > 1e-9 ? (c[k + 1].v[q] - c[k - 1].v[q]) / dt : 0.0;
    };
    const double m0 = tangent(i) * h, m1 = tangent(i + 1) * h;
    const double s2 = s * s, s3 = s2 * s;
    out.v[q] = (2 * s3 - 3 * s2 + 1) * p0 + (s3 - 2 * s2 + s) * m0 + (-2 * s3 + 3 * s2) * p1 + (s3 - s2) * m1;
  }
  CameraKey k;
  k.time = time;
  k.target = {out.v[0], out.v[1], out.v[2]};
  k.yaw = out.v[3];
  k.pitch = std::clamp(out.v[4], -kMaxPitch, kMaxPitch);
  k.dist = std::exp(out.v[5]);
  k.fovDeg = out.v[6];
  return k;
}

}  // namespace bmtools
