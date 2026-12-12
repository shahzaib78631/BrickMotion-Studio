#pragma once
// The settings panel beside a 3D scene (.glb/.gltf/.obj): camera, look, image, output, quality.
#import <AppKit/AppKit.h>

@class ViewportView;
@class TimelineView;

@interface SidePanel : NSVisualEffectView
- (instancetype)initWithViewport:(ViewportView*)viewport;
/// The keyframes Export Video renders.
@property(nonatomic, weak) TimelineView* timeline;
@end
