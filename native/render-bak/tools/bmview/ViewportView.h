#pragma once
// The viewport: a CAMetalLayer drawn by bmr::Renderer when something has changed, with the
// mouse and keys to look around and play the build.
#import <AppKit/AppKit.h>

#include <filesystem>
#include <memory>
#include <optional>
#include "bm/jobs.h"
#include "bm/ldraw/library.h"
#include "bm/ldraw/part_cache.h"
#include "bm/model.h"
#include "bmr/renderer.h"
#include "bmr/world_renderer.h"
#include "camera_track.h"
#include "engine.h"

namespace bmview {

/// Everything one window shows, owned together so that it goes together.
struct Session {
  std::filesystem::path file;
  std::string ldraw;
  std::unique_ptr<bm::ldraw::Library> library;
  std::unique_ptr<bm::ldraw::PartCache> full, low;
  std::unique_ptr<bm::Model> model;
  std::unique_ptr<bmr::Renderer> renderer;
  // Native 3D World Asset (.glb/.gltf/.obj) rendered directly via WorldRenderer (no conversion).
  bool isWorld = false;
  std::unique_ptr<bmr::WorldRenderer> world;
  bmr::WorldFrameOptions worldOptions;
  bool worldHasDefaultView = false;
  bm::Vec3 worldDefaultEye{0, 0, 0};
  bm::Vec3 worldDefaultTarget{0, 0, 0};
  double worldDefaultFovDeg = 45.0;
  std::optional<bmtools::Planned> planned;  ///< set on the main thread once planning is done
  bm::CancelToken cancel;                   ///< stops planning when the window goes
  bool raytracedGlass = false;              ///< --raytraced-glass: start with ray-traced glass (G toggles it)
  bool realtimePathTrace = false;           ///< --rtpt: start with live Real-Time Path Tracing (T toggles it)
  bool noPlan = false;                      ///< --no-plan: skip LEGO build-order planning (e.g. CAD/showcase models)
  bm::plan::FlightShape flight = bm::plan::FlightShape::Auto;  ///< --flight auto|web|arc (W cycles it)
  bm::plan::Planner planner = bm::plan::Planner::Native;       ///< --planner native|legacy
};

}  // namespace bmview

enum class BmViewPreset { Front, Back, Side, Top };

@interface ViewportView : NSView
- (instancetype)initWithFrame:(NSRect)frame session:(bmview::Session*)session;
/// The plan has arrived (main thread): playing is possible; with `play`, it starts.
- (void)planReady:(BOOL)play;
/// Stops drawing; called before the session goes.
- (void)stop;

// ---- 3D scene settings, for the side panel ----
/// The scene's frame options; call -worldOptionsChanged after changing them.
- (bmr::WorldFrameOptions&)worldOptions;
- (void)worldOptionsChanged;
- (void)setViewPreset:(BmViewPreset)preset;
/// Full-frame (36 x 24 mm) focal length; keeps the subject the same size on screen.
- (void)setFocalLengthMm:(double)mm;
- (double)focalLengthMm;
- (void)setAutoRotate:(BOOL)on;
/// Thin-lens blur: aperture 0..1 (share of the largest blur), focus -1..1 (from the orbit target
/// toward the near or far side of the model). Applied once the view is still.
- (void)setDepthOfField:(BOOL)on aperture:(double)aperture focus:(double)focus;
/// Output frame shown over the viewport; 0 hides it.
- (void)setCropAspect:(double)aspect;
/// The current view as a camera key (time 0), and showing a key's view.
- (bmtools::CameraKey)currentKey;
- (void)showKey:(const bmtools::CameraKey&)key;
/// Renders `track` to an H.264 .mp4 off the main thread; the viewport stops drawing meanwhile.
/// samples 1: one frame each, carried on from the frame before (the live look, no depth of
/// field); more: each frame converged from scratch. `progress` and `done` come on the main
/// thread; `done` gets nil on success, else the reason ("Cancelled." after -cancelExport).
- (void)exportVideoTo:(NSURL*)url width:(int)width height:(int)height fps:(int)fps samples:(int)samples
                track:(const bmtools::CameraTrack&)track
             progress:(void (^)(int frame, int frames))progress
                 done:(void (^)(NSString* error))done;
- (void)cancelExport;
- (BOOL)exporting;
/// Renders the current view at width x height with `samples` accumulated frames and writes a PNG.
- (BOOL)renderPngTo:(NSURL*)url width:(int)width height:(int)height samples:(int)samples;
@end
