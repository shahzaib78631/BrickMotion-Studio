#pragma once
// Metal showroom viewport for bmcar: 120 FPS interactive orbit, turntable spin, camera presets,
// live exploded sub-assembly slider, brick click-to-inspect HUD, build playback, and instant hot-swap.
#import <AppKit/AppKit.h>

#include "GarageSession.h"

enum class BmCarCameraPreset {
  HeroFront,
  HeroRear,
  Side,
  Front,
  Rear,
  Top,
  CabinMacro,
  FrontDetail,
};

@interface GarageViewport : NSView
- (instancetype)initWithFrame:(NSRect)frame session:(bmcar::Session*)session;
/// Hot-swaps the newly built vehicle into the live Metal renderer without moving the camera.
- (void)modelDidSwap:(BOOL)refitCamera;
/// Live 120 FPS exploded sub-assembly view (`factor` in 0.0 .. 1.0).
- (void)setExplodedFactor:(double)factor;
/// Live 120 FPS interior cutaway mode (hides canopy & roof to inspect seats, steering wheel & dash).
- (void)setInteriorCutaway:(BOOL)on;
/// Called on the main thread when a build plan finishes generating for the current car.
- (void)planReady:(BOOL)autoPlay;
- (void)togglePlay;
- (void)stopPlayback;
- (void)setCameraPreset:(BmCarCameraPreset)preset;
- (void)setTurntable:(BOOL)on;
- (void)setRealtimePathTrace:(BOOL)on;
- (void)setRaytracedGlass:(BOOL)on;
- (void)setClay:(BOOL)on;
- (void)updateHudStatus:(NSString*)status verified:(BOOL)verified;
/// Renders a crisp offscreen studio PNG from the current camera angle.
- (BOOL)renderStudioPngTo:(NSURL*)url width:(int)width height:(int)height;
- (void)stop;
@end
