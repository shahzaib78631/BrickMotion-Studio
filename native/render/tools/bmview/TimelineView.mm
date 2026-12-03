#import "TimelineView.h"

#import <QuartzCore/QuartzCore.h>
#include <algorithm>
#include <cmath>
#import "ViewportView.h"

namespace {
constexpr CGFloat kSide = 12;       // track inset from the bar's edges
constexpr CGFloat kKeyRadius = 5;   // half the diamond's width
constexpr double kGrabPoints = 7;   // how near a press must be to take a key

NSString* clock(double t) {
  t = std::max(0.0, t);
  const int minutes = static_cast<int>(t / 60);
  return [NSString stringWithFormat:@"%02d:%05.2f", minutes, t - minutes * 60];
}
}  // namespace

/// The ruler with its keys and playhead. Its owner draws nothing; it asks the owner for state.
@interface BmTrackView : NSView
@property(nonatomic, weak) TimelineView* owner;
@end

@interface TimelineView ()
- (double)playhead;
- (int)selected;
- (void)scrubTo:(double)t;
- (void)pickKey:(int)index;
- (int)retimeKey:(int)index to:(double)t;
@end

@implementation BmTrackView {
  int _dragKey;
}

- (BOOL)isFlipped { return YES; }

- (CGFloat)xFor:(double)t {
  const double d = std::max(1e-6, _owner.track.duration);
  return kSide + (self.bounds.size.width - 2 * kSide) * std::clamp(t / d, 0.0, 1.0);
}
- (double)timeFor:(CGFloat)x {
  const double w = std::max(1.0, self.bounds.size.width - 2 * kSide);
  return std::clamp((x - kSide) / w, 0.0, 1.0) * _owner.track.duration;
}

- (void)drawRect:(NSRect)dirty {
  const NSRect b = self.bounds;
  const bmtools::CameraTrack& track = _owner.track;
  const double d = track.duration;
  // The ruler: a tick every half second (every second past 12 s), labelled on whole seconds.
  const double step = d > 12 ? 1.0 : 0.5;
  NSDictionary* small = @{NSFontAttributeName: [NSFont monospacedDigitSystemFontOfSize:9.5 weight:NSFontWeightRegular],
                          NSForegroundColorAttributeName: NSColor.tertiaryLabelColor};
  [NSColor.separatorColor setFill];
  for (int i = 0; i * step <= d + 1e-9; i++) {
    const double t = i * step;
    const CGFloat x = std::round([self xFor:t]) + 0.5;
    const bool whole = std::abs(t - std::round(t)) < 1e-9;
    NSRectFill(NSMakeRect(x - 0.5, 0, 1, whole ? 7 : 4));
    if (whole) {
      NSString* label = [NSString stringWithFormat:@"%gs", t];
      const CGFloat w = [label sizeWithAttributes:small].width;
      const CGFloat lx = x + 3 + w > b.size.width - 2 ? x - 3 - w : x + 3;  // the last one sits left of its tick
      [label drawAtPoint:NSMakePoint(lx, -1) withAttributes:small];
    }
  }
  // The lane the keys sit on.
  const CGFloat laneY = 26;
  NSBezierPath* lane = [NSBezierPath bezierPathWithRoundedRect:NSMakeRect(kSide, laneY - 9, b.size.width - 2 * kSide, 18) xRadius:4 yRadius:4];
  [[NSColor.labelColor colorWithAlphaComponent:0.05] setFill];
  [lane fill];
  if (track.empty()) {
    NSDictionary* hint = @{NSFontAttributeName: [NSFont systemFontOfSize:11], NSForegroundColorAttributeName: NSColor.secondaryLabelColor};
    NSString* text = @"Set up a view and press + Keyframe; then change the view and add another.";
    const NSSize sz = [text sizeWithAttributes:hint];
    [text drawAtPoint:NSMakePoint(NSMidX(b) - sz.width / 2, laneY - sz.height / 2) withAttributes:hint];
  }
  // The span the keys cover, then the keys.
  if (track.keys().size() >= 2) {
    const CGFloat x0 = [self xFor:track.keys().front().time], x1 = [self xFor:track.keys().back().time];
    [[NSColor.controlAccentColor colorWithAlphaComponent:0.28] setFill];
    NSRectFill(NSMakeRect(x0, laneY - 1, x1 - x0, 2));
  }
  for (size_t i = 0; i < track.keys().size(); i++) {
    const CGFloat x = [self xFor:track.keys()[i].time];
    NSBezierPath* diamond = [NSBezierPath bezierPath];
    [diamond moveToPoint:NSMakePoint(x, laneY - kKeyRadius - 1)];
    [diamond lineToPoint:NSMakePoint(x + kKeyRadius, laneY)];
    [diamond lineToPoint:NSMakePoint(x, laneY + kKeyRadius + 1)];
    [diamond lineToPoint:NSMakePoint(x - kKeyRadius, laneY)];
    [diamond closePath];
    const bool sel = static_cast<int>(i) == _owner.selected;
    [(sel ? NSColor.controlAccentColor : NSColor.secondaryLabelColor) setFill];
    [diamond fill];
    if (sel) {
      [NSColor.whiteColor setStroke];
      diamond.lineWidth = 1;
      [diamond stroke];
    }
  }
  // The playhead.
  const CGFloat px = std::round([self xFor:_owner.playhead]) + 0.5;
  [NSColor.controlAccentColor setFill];
  NSRectFill(NSMakeRect(px - 0.75, 0, 1.5, b.size.height));
  NSBezierPath* cap = [NSBezierPath bezierPath];
  [cap moveToPoint:NSMakePoint(px - 4, 0)];
  [cap lineToPoint:NSMakePoint(px + 4, 0)];
  [cap lineToPoint:NSMakePoint(px, 5)];
  [cap closePath];
  [cap fill];
}

- (int)keyAt:(NSPoint)p {
  int best = -1;
  double bestD = kGrabPoints;
  const auto& keys = _owner.track.keys();
  for (size_t i = 0; i < keys.size(); i++) {
    const double d = std::abs([self xFor:keys[i].time] - p.x);
    if (d <= bestD && std::abs(p.y - 26) <= 12) bestD = d, best = static_cast<int>(i);
  }
  return best;
}

- (void)mouseDown:(NSEvent*)event {
  const NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
  _dragKey = [self keyAt:p];
  if (_dragKey >= 0) [_owner pickKey:_dragKey];
  else [_owner scrubTo:[self timeFor:p.x]];
}

- (void)mouseDragged:(NSEvent*)event {
  const NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
  if (_dragKey >= 0) {
    if (!_owner.track.autoSpace) _dragKey = [_owner retimeKey:_dragKey to:[self timeFor:p.x]];
    return;
  }
  [_owner scrubTo:[self timeFor:p.x]];
}

- (void)mouseUp:(NSEvent*)event { _dragKey = -1; }
@end

@implementation TimelineView {
  __weak ViewportView* _viewport;
  bmtools::CameraTrack _track;
  double _playhead;
  int _selected;
  BOOL _playing;
  CADisplayLink* _link;
  CFTimeInterval _lastTick;

  NSButton* _play;
  NSTextField* _clock;
  NSButton* _update;
  NSButton* _delete;
  NSButton* _deleteAll;
  NSTextField* _duration;
  BmTrackView* _trackView;
}

- (instancetype)initWithViewport:(ViewportView*)viewport {
  self = [super initWithFrame:NSMakeRect(0, 0, 800, 84)];
  if (!self) return nil;
  _viewport = viewport;
  _selected = -1;
  self.translatesAutoresizingMaskIntoConstraints = NO;
  [self.heightAnchor constraintEqualToConstant:84].active = YES;
  self.wantsLayer = YES;
  self.layer.backgroundColor = NSColor.windowBackgroundColor.CGColor;

  _play = [self symbolButton:@"play.fill" action:@selector(togglePlay:) tip:@"Play (from the start when at the end)"];
  _clock = [NSTextField labelWithString:@""];
  _clock.font = [NSFont monospacedDigitSystemFontOfSize:11.5 weight:NSFontWeightMedium];
  NSButton* add = [self button:@"+ Keyframe" action:@selector(addKey:)];
  _update = [self button:@"Update" action:@selector(updateKey:)];
  _delete = [self button:@"Delete" action:@selector(deleteKey:)];
  _deleteAll = [self button:@"Delete all" action:@selector(deleteAll:)];
  _update.toolTip = @"Replace the selected keyframe's view with the current one";

  NSButton* autoSpace = [NSButton checkboxWithTitle:@"Auto spacing" target:self action:@selector(autoSpace:)];
  autoSpace.controlSize = NSControlSizeSmall;
  autoSpace.font = [NSFont systemFontOfSize:11];
  autoSpace.state = NSControlStateValueOn;
  autoSpace.toolTip = @"Keep keyframes evenly spread over the duration; off: drag them in time";
  NSTextField* motionLabel = [self label:@"Motion"];
  NSPopUpButton* motion = [NSPopUpButton new];
  motion.controlSize = NSControlSizeSmall;
  motion.font = [NSFont systemFontOfSize:11];
  [motion addItemsWithTitles:@[ @"Smooth", @"Linear" ]];
  motion.target = self, motion.action = @selector(motion:);
  NSTextField* durationLabel = [self label:@"Duration"];
  _duration = [NSTextField textFieldWithString:@"6"];
  _duration.controlSize = NSControlSizeSmall;
  _duration.font = [NSFont monospacedDigitSystemFontOfSize:11 weight:NSFontWeightRegular];
  _duration.alignment = NSTextAlignmentRight;
  _duration.target = self, _duration.action = @selector(duration:);
  [_duration.widthAnchor constraintEqualToConstant:40].active = YES;
  NSTextField* seconds = [self label:@"s"];

  NSStackView* left = [NSStackView stackViewWithViews:@[ _play, _clock, add, _update, _delete, _deleteAll ]];
  left.spacing = 6;
  [left setCustomSpacing:12 afterView:_clock];
  NSStackView* right = [NSStackView stackViewWithViews:@[ autoSpace, motionLabel, motion, durationLabel, _duration, seconds ]];
  right.spacing = 6;
  [right setCustomSpacing:14 afterView:autoSpace];
  [right setCustomSpacing:14 afterView:motion];
  [right setCustomSpacing:2 afterView:_duration];

  _trackView = [BmTrackView new];
  _trackView.owner = self;
  NSBox* line = [NSBox new];
  line.boxType = NSBoxSeparator;
  for (NSView* v in @[ left, right, _trackView, line ]) {
    v.translatesAutoresizingMaskIntoConstraints = NO;
    [self addSubview:v];
  }
  [NSLayoutConstraint activateConstraints:@[
    [line.topAnchor constraintEqualToAnchor:self.topAnchor],
    [line.leadingAnchor constraintEqualToAnchor:self.leadingAnchor],
    [line.trailingAnchor constraintEqualToAnchor:self.trailingAnchor],
    [left.leadingAnchor constraintEqualToAnchor:self.leadingAnchor constant:kSide],
    [left.topAnchor constraintEqualToAnchor:self.topAnchor constant:8],
    [right.trailingAnchor constraintEqualToAnchor:self.trailingAnchor constant:-kSide],
    [right.centerYAnchor constraintEqualToAnchor:left.centerYAnchor],
    [right.leadingAnchor constraintGreaterThanOrEqualToAnchor:left.trailingAnchor constant:12],
    [_trackView.leadingAnchor constraintEqualToAnchor:self.leadingAnchor],
    [_trackView.trailingAnchor constraintEqualToAnchor:self.trailingAnchor],
    [_trackView.topAnchor constraintEqualToAnchor:left.bottomAnchor constant:8],
    [_trackView.bottomAnchor constraintEqualToAnchor:self.bottomAnchor constant:-4],
  ]];
  [self refresh];
  return self;
}

- (NSButton*)button:(NSString*)title action:(SEL)action {
  NSButton* b = [NSButton buttonWithTitle:title target:self action:action];
  b.controlSize = NSControlSizeSmall;
  b.font = [NSFont systemFontOfSize:11];
  b.bezelStyle = NSBezelStylePush;
  return b;
}

- (NSButton*)symbolButton:(NSString*)symbol action:(SEL)action tip:(NSString*)tip {
  NSButton* b = [NSButton buttonWithImage:[NSImage imageWithSystemSymbolName:symbol accessibilityDescription:tip] target:self action:action];
  b.controlSize = NSControlSizeSmall;
  b.bezelStyle = NSBezelStylePush;
  b.toolTip = tip;
  return b;
}

- (NSTextField*)label:(NSString*)text {
  NSTextField* l = [NSTextField labelWithString:text];
  l.font = [NSFont systemFontOfSize:11];
  l.textColor = NSColor.secondaryLabelColor;
  return l;
}

- (const bmtools::CameraTrack&)track { return _track; }
- (double)playhead { return _playhead; }
- (int)selected { return _selected; }

- (void)refresh {
  _clock.stringValue = [NSString stringWithFormat:@"%@ / %@", clock(_playhead), clock(_track.duration)];
  const bool has = !_track.empty(), sel = _selected >= 0 && _selected < static_cast<int>(_track.keys().size());
  _update.enabled = _delete.enabled = sel;
  _deleteAll.enabled = has;
  _play.enabled = _track.keys().size() >= 2;
  _play.image = [NSImage imageWithSystemSymbolName:_playing ? @"pause.fill" : @"play.fill" accessibilityDescription:_playing ? @"Pause" : @"Play"];
  _trackView.needsDisplay = YES;
}

/// Shows the track's view at the playhead.
- (void)showPlayhead {
  if (auto k = _track.at(_playhead)) [_viewport showKey:*k];
}

// ---- the track view's requests ----

- (void)scrubTo:(double)t {
  [self stopPlaying];
  _playhead = t;
  _selected = _track.keyNear(t, bmtools::CameraTrack::kSameTime);
  [self showPlayhead];
  [self refresh];
}

- (void)pickKey:(int)index {
  [self stopPlaying];
  _selected = index;
  _playhead = _track.keys()[index].time;
  [_viewport showKey:_track.keys()[index]];
  [self refresh];
}

- (int)retimeKey:(int)index to:(double)t {
  _selected = _track.retime(index, t);
  _playhead = _track.keys()[_selected].time;
  [self refresh];
  return _selected;
}

// ---- actions ----

- (void)addKey:(id)sender {
  [self stopPlaying];
  bmtools::CameraKey k = [_viewport currentKey];
  k.time = _playhead;
  _selected = _track.add(k);
  _playhead = _track.keys()[_selected].time;
  [self refresh];
}

- (void)updateKey:(id)sender {
  if (_selected < 0) return;
  _track.update(_selected, [_viewport currentKey]);
  [self refresh];
}

- (void)deleteKey:(id)sender {
  if (_selected < 0) return;
  _track.remove(_selected);
  _selected = -1;
  [self refresh];
}

- (void)deleteAll:(id)sender {
  [self stopPlaying];
  _track.clear();
  _selected = -1;
  _playhead = 0;
  [self refresh];
}

- (void)autoSpace:(NSButton*)sender {
  _track.setAutoSpace(sender.state == NSControlStateValueOn);
  if (_selected >= 0) _playhead = _track.keys()[_selected].time;
  [self refresh];
}

- (void)motion:(NSPopUpButton*)sender {
  _track.motion = sender.indexOfSelectedItem == 1 ? bmtools::KeyMotion::Linear : bmtools::KeyMotion::Smooth;
}

- (void)duration:(NSTextField*)sender {
  const double old = _track.duration;
  _track.setDuration(std::clamp(sender.doubleValue, bmtools::CameraTrack::kMinDuration, 600.0));
  _playhead = std::min(_track.duration, _playhead * _track.duration / old);
  sender.stringValue = [NSString stringWithFormat:@"%g", _track.duration];
  [self refresh];
}

// ---- playback ----

- (void)togglePlay:(id)sender {
  if (_playing) {
    [self stopPlaying];
    return;
  }
  if (_track.keys().size() < 2 || _viewport.exporting) return;
  if (_playhead >= _track.duration - 1e-6) _playhead = 0;
  _playing = YES;
  _selected = -1;
  _lastTick = CACurrentMediaTime();
  _link = [self displayLinkWithTarget:self selector:@selector(tick:)];
  [_link addToRunLoop:NSRunLoop.mainRunLoop forMode:NSRunLoopCommonModes];
  [self refresh];
}

- (void)tick:(CADisplayLink*)link {
  const CFTimeInterval now = CACurrentMediaTime();
  _playhead = std::min(_track.duration, _playhead + (now - _lastTick));
  _lastTick = now;
  [self showPlayhead];
  if (_playhead >= _track.duration) [self stopPlaying];
  [self refresh];
}

- (void)stopPlaying {
  if (!_playing) return;
  _playing = NO;
  [_link invalidate];
  _link = nil;
  [self refresh];
}

@end
