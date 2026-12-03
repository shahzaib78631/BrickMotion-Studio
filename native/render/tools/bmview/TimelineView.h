#pragma once
// The keyframe bar under a 3D scene: play, add/update/delete camera keys, and scrub through them.
#import <AppKit/AppKit.h>
#include "camera_track.h"

@class ViewportView;

@interface TimelineView : NSView
- (instancetype)initWithViewport:(ViewportView*)viewport;
- (const bmtools::CameraTrack&)track;
/// Stops playback (before an export takes the renderer).
- (void)stopPlaying;
@end
