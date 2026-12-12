#pragma once
// Camera keyframes for a 3D scene (+Y up): views set at times, and the view between them.
#include <optional>
#include <vector>
#include "bm/math.h"

namespace bmtools {

/// A view as an orbit: the point looked at, the direction looked in (yaw about +Y, measured from
/// +Z toward +X; pitch up from the horizon), the distance to the eye and the vertical field.
struct CameraKey {
  double time = 0;  ///< seconds
  bm::Vec3 target{0, 0, 0};
  double yaw = 0, pitch = 0, dist = 1, fovDeg = 45;
};

struct CameraPose {
  bm::Vec3 eye, target;
  double fovDeg = 45;
};

/// The orbit that looks from `eye` at `target`.
CameraKey keyFromView(bm::Vec3 eye, bm::Vec3 target, double fovDeg, double time = 0);
CameraPose poseOf(const CameraKey& key);

enum class KeyMotion { Smooth, Linear };

class CameraTrack {
 public:
  double duration = 6;     ///< seconds; at least kMinDuration
  bool autoSpace = true;   ///< keys stay evenly spread over the duration, in the order added
  KeyMotion motion = KeyMotion::Smooth;
  static constexpr double kMinDuration = 0.5;
  static constexpr double kSameTime = 1e-3;

  const std::vector<CameraKey>& keys() const { return keys_; }
  bool empty() const { return keys_.empty(); }

  /// Auto spacing: appends `key` and spreads every key again. Otherwise puts it at its own time
  /// (clamped to the duration), replacing a key at the same time. Returns its index.
  int add(CameraKey key);
  /// Keeps the key's time and replaces its view.
  void update(int index, const CameraKey& view);
  void remove(int index);
  void clear() { keys_.clear(); }
  /// Moves a key in time (clamped, kept in order: it may pass its neighbours). Returns its new index.
  int retime(int index, double time);
  /// Auto spacing spreads the keys over the new duration; otherwise their times scale with it.
  void setDuration(double seconds);
  void setAutoSpace(bool on);
  /// The index of a key within `tolerance` seconds of `time`, or -1.
  int keyNear(double time, double tolerance) const;

  /// The view at `time`: held before the first key and after the last. Empty without keys.
  std::optional<CameraKey> at(double time) const;

 private:
  std::vector<CameraKey> keys_;  ///< sorted by time
  void respace();
  void sort();
};

}  // namespace bmtools
