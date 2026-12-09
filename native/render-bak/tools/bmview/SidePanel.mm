#import "SidePanel.h"

#import <QuartzCore/QuartzCore.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#include <cmath>
#include <vector>
#import "TimelineView.h"
#import "ViewportView.h"

namespace {
constexpr CGFloat kPanelWidth = 280;
constexpr CGFloat kInset = 14;

struct OutputFormat {
  const char* name;
  int width, height;
};
const OutputFormat kFormats[] = {
    {"16:9 · 3840 × 2160", 3840, 2160}, {"16:9 · 1920 × 1080", 1920, 1080}, {"1:1 · 2048 × 2048", 2048, 2048},
    {"4:5 · 2160 × 2700", 2160, 2700},  {"9:16 · 2160 × 3840", 2160, 3840},
};
const int kFocalMm[] = {24, 35, 50, 85, 135};
const int kSamples[] = {64, 256, 1024};
const double kPreview[] = {0.0, 1.0, 0.75, 0.5, 0.35};  // 0: auto
const int kFps[] = {24, 30, 60};
const int kVideoSamples[] = {1, 16, 64};
bool on(id sender) { return [sender state] == NSControlStateValueOn; }
}  // namespace

/// Scroll content that hangs from the top.
@interface BmFlippedView : NSView
@end
@implementation BmFlippedView
- (BOOL)isFlipped { return YES; }
@end

@implementation SidePanel {
  __weak ViewportView* _viewport;
  NSStackView* _stack;
  NSPopUpButton* _focal;
  NSPopUpButton* _format;
  NSPopUpButton* _samples;
  NSSwitch* _crop;
  NSTextField* _exposureValue;
  NSTextField* _contrastValue;
  NSTextField* _saturationValue;
  NSButton* _renderButton;
  NSButton* _videoButton;
  NSPopUpButton* _fps;
  NSPopUpButton* _videoQuality;
  NSSwitch* _dof;
  NSSlider* _aperture;
  NSSlider* _focus;
  NSTextField* _apertureValue;
  NSTextField* _focusValue;
}

- (instancetype)initWithViewport:(ViewportView*)viewport {
  self = [super initWithFrame:NSMakeRect(0, 0, kPanelWidth, 600)];
  if (!self) return nil;
  _viewport = viewport;
  self.material = NSVisualEffectMaterialSidebar;
  self.blendingMode = NSVisualEffectBlendingModeBehindWindow;
  self.state = NSVisualEffectStateFollowsWindowActiveState;
  self.translatesAutoresizingMaskIntoConstraints = NO;
  [self.widthAnchor constraintEqualToConstant:kPanelWidth].active = YES;

  NSScrollView* scroll = [NSScrollView new];
  scroll.translatesAutoresizingMaskIntoConstraints = NO;
  scroll.drawsBackground = NO;
  scroll.hasVerticalScroller = YES;
  scroll.autohidesScrollers = YES;
  [self addSubview:scroll];

  _stack = [NSStackView new];
  _stack.orientation = NSUserInterfaceLayoutOrientationVertical;
  _stack.alignment = NSLayoutAttributeLeading;
  _stack.spacing = 8;
  _stack.edgeInsets = NSEdgeInsetsMake(kInset, kInset, kInset, kInset);
  _stack.translatesAutoresizingMaskIntoConstraints = NO;

  NSView* doc = [BmFlippedView new];
  doc.translatesAutoresizingMaskIntoConstraints = NO;
  [doc addSubview:_stack];
  scroll.documentView = doc;
  [NSLayoutConstraint activateConstraints:@[
    [scroll.topAnchor constraintEqualToAnchor:self.topAnchor],
    [scroll.bottomAnchor constraintEqualToAnchor:self.bottomAnchor],
    [scroll.leadingAnchor constraintEqualToAnchor:self.leadingAnchor],
    [scroll.trailingAnchor constraintEqualToAnchor:self.trailingAnchor],
    [doc.topAnchor constraintEqualToAnchor:scroll.contentView.topAnchor],
    [doc.leadingAnchor constraintEqualToAnchor:scroll.contentView.leadingAnchor],
    [doc.widthAnchor constraintEqualToAnchor:scroll.contentView.widthAnchor],
    [_stack.topAnchor constraintEqualToAnchor:doc.topAnchor],
    [_stack.leadingAnchor constraintEqualToAnchor:doc.leadingAnchor],
    [_stack.trailingAnchor constraintEqualToAnchor:doc.trailingAnchor],
    [_stack.bottomAnchor constraintEqualToAnchor:doc.bottomAnchor],
  ]];
  [self build];
  return self;
}

// ---- building blocks ----

- (void)addFullWidth:(NSView*)view {
  view.translatesAutoresizingMaskIntoConstraints = NO;
  [_stack addArrangedSubview:view];
  [view.widthAnchor constraintEqualToAnchor:_stack.widthAnchor constant:-2 * kInset].active = YES;
}

- (void)section:(NSString*)title {
  if (_stack.arrangedSubviews.count > 0) {
    NSBox* line = [NSBox new];
    line.boxType = NSBoxSeparator;
    [_stack setCustomSpacing:14 afterView:_stack.arrangedSubviews.lastObject];
    [self addFullWidth:line];
    [_stack setCustomSpacing:10 afterView:line];
  }
  NSTextField* label = [NSTextField labelWithString:title.uppercaseString];
  label.font = [NSFont systemFontOfSize:10.5 weight:NSFontWeightSemibold];
  label.textColor = NSColor.secondaryLabelColor;
  [_stack addArrangedSubview:label];
}

/// A row: the name on the left, `control` (and an optional value readout) on the right.
- (void)row:(NSString*)name control:(NSView*)control value:(NSTextField*)value {
  NSTextField* label = [NSTextField labelWithString:name];
  label.font = [NSFont systemFontOfSize:12];
  label.translatesAutoresizingMaskIntoConstraints = NO;
  control.translatesAutoresizingMaskIntoConstraints = NO;
  NSView* row = [NSView new];
  [row addSubview:label];
  [row addSubview:control];
  NSMutableArray* cs = [@[
    [label.leadingAnchor constraintEqualToAnchor:row.leadingAnchor],
    [label.centerYAnchor constraintEqualToAnchor:row.centerYAnchor],
    [label.widthAnchor constraintEqualToConstant:92],
    [control.centerYAnchor constraintEqualToAnchor:row.centerYAnchor],
    [control.leadingAnchor constraintEqualToAnchor:label.trailingAnchor constant:4],
    [row.heightAnchor constraintEqualToConstant:24],
  ] mutableCopy];
  if (value) {
    value.translatesAutoresizingMaskIntoConstraints = NO;
    value.alignment = NSTextAlignmentRight;
    value.font = [NSFont monospacedDigitSystemFontOfSize:11 weight:NSFontWeightRegular];
    value.textColor = NSColor.secondaryLabelColor;
    [row addSubview:value];
    [cs addObjectsFromArray:@[
      [value.trailingAnchor constraintEqualToAnchor:row.trailingAnchor],
      [value.centerYAnchor constraintEqualToAnchor:row.centerYAnchor],
      [value.widthAnchor constraintEqualToConstant:36],
      [control.trailingAnchor constraintEqualToAnchor:value.leadingAnchor constant:-6],
    ]];
  } else if ([control isKindOfClass:NSSwitch.class]) {
    [cs addObject:[control.trailingAnchor constraintEqualToAnchor:row.trailingAnchor]];
    cs[4] = [control.leadingAnchor constraintGreaterThanOrEqualToAnchor:label.trailingAnchor constant:4];
  } else {
    [cs addObject:[control.trailingAnchor constraintEqualToAnchor:row.trailingAnchor]];
  }
  [NSLayoutConstraint activateConstraints:cs];
  [self addFullWidth:row];
}

- (NSSwitch*)switchOn:(BOOL)on action:(SEL)action {
  NSSwitch* s = [NSSwitch new];
  s.controlSize = NSControlSizeSmall;
  s.state = on ? NSControlStateValueOn : NSControlStateValueOff;
  s.target = self, s.action = action;
  return s;
}

- (NSSlider*)sliderFrom:(double)lo to:(double)hi value:(double)v action:(SEL)action {
  NSSlider* s = [NSSlider sliderWithValue:v minValue:lo maxValue:hi target:self action:action];
  s.controlSize = NSControlSizeSmall;
  s.continuous = YES;
  return s;
}

- (NSPopUpButton*)popup:(NSArray<NSString*>*)items selected:(NSInteger)index action:(SEL)action {
  NSPopUpButton* p = [NSPopUpButton new];
  p.controlSize = NSControlSizeSmall;
  p.font = [NSFont systemFontOfSize:NSFont.smallSystemFontSize];
  [p addItemsWithTitles:items];
  [p selectItemAtIndex:index];
  p.target = self, p.action = action;
  return p;
}

- (NSTextField*)valueLabel { return [NSTextField labelWithString:@""]; }

// ---- the panel ----

- (void)build {
  bmr::WorldFrameOptions& o = [_viewport worldOptions];

  _renderButton = [NSButton buttonWithTitle:@"Render PNG…" target:self action:@selector(renderPng:)];
  _renderButton.bezelStyle = NSBezelStylePush;
  _renderButton.keyEquivalent = @"";
  _renderButton.hasDestructiveAction = NO;
  _renderButton.bezelColor = NSColor.controlAccentColor;
  _videoButton = [NSButton buttonWithTitle:@"Export Video…" target:self action:@selector(exportVideo:)];
  _videoButton.bezelStyle = NSBezelStylePush;
  NSButton* open = [NSButton buttonWithTitle:@"Open Model…" target:self action:@selector(openModel:)];
  open.bezelStyle = NSBezelStylePush;
  [self addFullWidth:open];
  NSStackView* top = [NSStackView stackViewWithViews:@[ _renderButton, _videoButton ]];
  top.distribution = NSStackViewDistributionFillEqually;
  [self addFullWidth:top];

  [self section:@"Camera"];
  NSSegmentedControl* views = [NSSegmentedControl segmentedControlWithLabels:@[ @"Front", @"Back", @"Side", @"Top" ]
                                                                trackingMode:NSSegmentSwitchTrackingMomentary
                                                                      target:self
                                                                      action:@selector(viewPreset:)];
  views.controlSize = NSControlSizeSmall;
  views.segmentDistribution = NSSegmentDistributionFillEqually;
  [self addFullWidth:views];
  NSMutableArray* focal = [NSMutableArray array];
  NSInteger focalIndex = 0;
  double best = 1e9;
  for (size_t i = 0; i < std::size(kFocalMm); i++) {
    [focal addObject:[NSString stringWithFormat:@"%d mm", kFocalMm[i]]];
    const double d = std::abs(std::log(kFocalMm[i] / std::max(1.0, [_viewport focalLengthMm])));
    if (d < best) best = d, focalIndex = static_cast<NSInteger>(i);
  }
  _focal = [self popup:focal selected:focalIndex action:@selector(focalLength:)];
  [self row:@"Focal length" control:_focal value:nil];
  [self row:@"Auto-rotate" control:[self switchOn:NO action:@selector(autoRotate:)] value:nil];
  _dof = [self switchOn:NO action:@selector(depthOfField:)];
  [self row:@"Depth of field" control:_dof value:nil];
  _apertureValue = [self valueLabel];
  _aperture = [self sliderFrom:0 to:1 value:0.35 action:@selector(depthOfField:)];
  [self row:@"Aperture" control:_aperture value:_apertureValue];
  _focusValue = [self valueLabel];
  _focus = [self sliderFrom:-1 to:1 value:0 action:@selector(depthOfField:)];
  [self row:@"Focus" control:_focus value:_focusValue];

  [self section:@"Light"];
  [self row:@"Studio" control:[self switchOn:o.studioRig action:@selector(studio:)] value:nil];
  [self row:@"Floor" control:[self switchOn:o.floor action:@selector(floor:)] value:nil];
  [self row:@"Clay" control:[self switchOn:o.clay action:@selector(clay:)] value:nil];
  _exposureValue = [self valueLabel];
  [self row:@"Exposure" control:[self sliderFrom:-2 to:2 value:std::log2(o.exposure / 1.24) action:@selector(exposure:)] value:_exposureValue];

  [self section:@"Image"];
  [self row:@"Curve" control:[self popup:@[ @"Neutral", @"ACES", @"Standard" ] selected:static_cast<NSInteger>(o.curve) action:@selector(curve:)] value:nil];
  _contrastValue = [self valueLabel];
  [self row:@"Contrast" control:[self sliderFrom:0.5 to:1.5 value:o.contrast action:@selector(contrast:)] value:_contrastValue];
  _saturationValue = [self valueLabel];
  [self row:@"Saturation" control:[self sliderFrom:0 to:2 value:o.saturation action:@selector(saturation:)] value:_saturationValue];

  [self section:@"Output"];
  NSMutableArray* formats = [NSMutableArray array];
  for (const OutputFormat& f : kFormats) [formats addObject:[NSString stringWithUTF8String:f.name]];
  _format = [self popup:formats selected:0 action:@selector(format:)];
  [self row:@"Format" control:_format value:nil];
  _samples = [self popup:@[ @"64", @"256", @"1024" ] selected:0 action:nil];
  [self row:@"Samples" control:_samples value:nil];
  _fps = [self popup:@[ @"24 fps", @"30 fps", @"60 fps" ] selected:1 action:nil];
  [self row:@"Frame rate" control:_fps value:nil];
  _videoQuality = [self popup:@[ @"Draft (live)", @"Good (16 samples)", @"Best (64 samples)" ] selected:1 action:nil];
  _videoQuality.toolTip = @"Draft renders each frame once, as the viewport does while moving (no depth of field)";
  [self row:@"Video" control:_videoQuality value:nil];
  _crop = [self switchOn:NO action:@selector(cropGuide:)];
  [self row:@"Crop guide" control:_crop value:nil];

  [self section:@"Quality"];
  [self row:@"Preview" control:[self popup:@[ @"Auto", @"100%", @"75%", @"50%", @"35%" ] selected:0 action:@selector(preview:)] value:nil];
  [self row:@"Light bounce" control:[self switchOn:o.lightBounce action:@selector(lightBounce:)] value:nil];
  [self row:@"Reflections" control:[self switchOn:o.reflections action:@selector(reflections:)] value:nil];
  [self row:@"Shadows" control:[self switchOn:o.shadows action:@selector(shadows:)] value:nil];
  [self row:@"Relief" control:[self switchOn:o.relief action:@selector(relief:)] value:nil];

  [self section:@"Keys"];
  NSTextField* help = [NSTextField wrappingLabelWithString:
      @"Drag: orbit · Right drag: pan · Wheel: zoom\nF: frame · O: fly mode (WASD, Q/E) · [ ]: sun · I: readout"];
  help.font = [NSFont systemFontOfSize:11];
  help.textColor = NSColor.secondaryLabelColor;
  [self addFullWidth:help];

  [self refreshValues];
}

- (void)refreshValues {
  const bmr::WorldFrameOptions& o = [_viewport worldOptions];
  _apertureValue.stringValue = [NSString stringWithFormat:@"%.2f", _aperture.doubleValue];
  _focusValue.stringValue = [NSString stringWithFormat:@"%+.2f", _focus.doubleValue];
  _aperture.enabled = _focus.enabled = on(_dof);
  _exposureValue.stringValue = [NSString stringWithFormat:@"%+.1f", std::log2(o.exposure / 1.24)];
  _contrastValue.stringValue = [NSString stringWithFormat:@"%.2f", o.contrast];
  _saturationValue.stringValue = [NSString stringWithFormat:@"%.2f", o.saturation];
}

- (void)apply {
  [self refreshValues];
  [_viewport worldOptionsChanged];
}


// ---- actions ----

- (void)viewPreset:(NSSegmentedControl*)sender {
  static const BmViewPreset presets[] = {BmViewPreset::Front, BmViewPreset::Back, BmViewPreset::Side, BmViewPreset::Top};
  if (sender.selectedSegment >= 0 && sender.selectedSegment < 4) [_viewport setViewPreset:presets[sender.selectedSegment]];
}
- (void)focalLength:(NSPopUpButton*)sender { [_viewport setFocalLengthMm:kFocalMm[sender.indexOfSelectedItem]]; }
- (void)autoRotate:(id)sender { [_viewport setAutoRotate:on(sender)]; }
- (void)depthOfField:(id)sender {
  [_viewport setDepthOfField:on(_dof) aperture:_aperture.doubleValue focus:_focus.doubleValue];
  [self refreshValues];
}
- (void)studio:(id)sender { [_viewport worldOptions].studioRig = on(sender); [self apply]; }
- (void)floor:(id)sender { [_viewport worldOptions].floor = on(sender); [self apply]; }
- (void)clay:(id)sender { [_viewport worldOptions].clay = on(sender); [self apply]; }
- (void)exposure:(NSSlider*)sender { [_viewport worldOptions].exposure = static_cast<float>(1.24 * std::exp2(sender.doubleValue)); [self apply]; }
- (void)curve:(NSPopUpButton*)sender {
  [_viewport worldOptions].curve = static_cast<bmr::WorldFrameOptions::Curve>(sender.indexOfSelectedItem);
  [self apply];
}
- (void)contrast:(NSSlider*)sender { [_viewport worldOptions].contrast = static_cast<float>(sender.doubleValue); [self apply]; }
- (void)saturation:(NSSlider*)sender { [_viewport worldOptions].saturation = static_cast<float>(sender.doubleValue); [self apply]; }
- (void)format:(id)sender { [self cropGuide:_crop]; }
- (void)cropGuide:(id)sender {
  const OutputFormat& f = kFormats[_format.indexOfSelectedItem];
  [_viewport setCropAspect:on(_crop) ? double(f.width) / f.height : 0.0];
}
- (void)preview:(NSPopUpButton*)sender { [_viewport worldOptions].renderScale = static_cast<float>(kPreview[sender.indexOfSelectedItem]); [self apply]; }
- (void)lightBounce:(id)sender { [_viewport worldOptions].lightBounce = on(sender); [self apply]; }
- (void)reflections:(id)sender { [_viewport worldOptions].reflections = on(sender); [self apply]; }
- (void)shadows:(id)sender { [_viewport worldOptions].shadows = on(sender); [self apply]; }
- (void)relief:(id)sender { [_viewport worldOptions].relief = on(sender); [self apply]; }

- (void)openModel:(id)sender {
  NSOpenPanel* panel = [NSOpenPanel openPanel];
  panel.message = @"Choose a .glb, .gltf, .obj, .ldr, .mpd or .io file";
  if ([panel runModal] != NSModalResponseOK || !panel.URL) return;
  // A model opens in a window of its own, as `bmview <file>` would.
  NSURL* exe = NSBundle.mainBundle.executableURL;
  if (!exe) return;
  NSTask* task = [NSTask new];
  task.executableURL = exe;
  task.arguments = @[ panel.URL.path, @"--studio-rig" ];
  [task launchAndReturnError:nil];
}

- (void)exportVideo:(id)sender {
  if (_viewport.exporting) {
    [_viewport cancelExport];
    return;
  }
  TimelineView* timeline = _timeline;
  if (!timeline || timeline.track.keys().size() < 2) {
    NSAlert* alert = [NSAlert new];
    alert.messageText = @"Add at least two keyframes first.";
    alert.informativeText = @"Set up a view and press + Keyframe under the viewport; then change the view and add another.";
    [alert beginSheetModalForWindow:self.window completionHandler:nil];
    return;
  }
  const OutputFormat f = kFormats[_format.indexOfSelectedItem];
  const int fps = kFps[_fps.indexOfSelectedItem], samples = kVideoSamples[_videoQuality.indexOfSelectedItem];
  NSSavePanel* panel = [NSSavePanel savePanel];
  NSString* base = self.window.representedURL.lastPathComponent.stringByDeletingPathExtension ?: @"video";
  panel.allowedContentTypes = @[ UTTypeMPEG4Movie ];
  panel.nameFieldStringValue = [NSString stringWithFormat:@"%@ %dx%d.mp4", base, f.width, f.height];
  if ([panel runModal] != NSModalResponseOK || !panel.URL) return;
  [timeline stopPlaying];
  NSURL* url = panel.URL;
  _renderButton.enabled = NO;
  _videoButton.title = @"Cancel";
  const CFTimeInterval started = CACurrentMediaTime();
  __weak SidePanel* weakSelf = self;
  [_viewport exportVideoTo:url width:f.width height:f.height fps:fps samples:samples track:timeline.track
      progress:^(int frame, int frames) {
        SidePanel* me = weakSelf;
        if (!me) return;
        me->_videoButton.title = [NSString stringWithFormat:@"Cancel · %d%%", frame * 100 / frames];
        const double perFrame = (CACurrentMediaTime() - started) / frame;
        me.window.subtitle = [NSString stringWithFormat:@"Exporting frame %d of %d · about %.0f s left", frame, frames, perFrame * (frames - frame)];
      }
      done:^(NSString* error) {
        SidePanel* me = weakSelf;
        if (!me) return;
        me->_videoButton.title = @"Export Video…";
        me->_renderButton.enabled = YES;
        if (!error) {
          me.window.subtitle = [NSString stringWithFormat:@"Saved %@ (%.0f s)", url.lastPathComponent, CACurrentMediaTime() - started];
        } else if ([error isEqualToString:@"Cancelled."]) {
          me.window.subtitle = @"Export cancelled";
        } else {
          me.window.subtitle = @"";
          NSAlert* alert = [NSAlert new];
          alert.messageText = @"The video could not be exported.";
          alert.informativeText = error;
          [alert beginSheetModalForWindow:me.window completionHandler:nil];
        }
      }];
}

- (void)renderPng:(id)sender {
  const OutputFormat f = kFormats[_format.indexOfSelectedItem];
  const int samples = kSamples[_samples.indexOfSelectedItem];
  NSSavePanel* panel = [NSSavePanel savePanel];
  NSString* base = self.window.representedURL.lastPathComponent.stringByDeletingPathExtension ?: @"render";
  panel.allowedContentTypes = @[ UTTypePNG ];
  panel.nameFieldStringValue = [NSString stringWithFormat:@"%@ %dx%d.png", base, f.width, f.height];
  if ([panel runModal] != NSModalResponseOK || !panel.URL) return;
  _renderButton.enabled = NO;
  _renderButton.title = @"Rendering…";
  [_renderButton display];
  const BOOL ok = [_viewport renderPngTo:panel.URL width:f.width height:f.height samples:samples];
  _renderButton.title = @"Render PNG…";
  _renderButton.enabled = YES;
  if (ok) {
    self.window.subtitle = [NSString stringWithFormat:@"Saved %@", panel.URL.lastPathComponent];
  } else {
    NSAlert* alert = [NSAlert new];
    alert.messageText = @"The picture could not be rendered or saved.";
    [alert beginSheetModalForWindow:self.window completionHandler:nil];
  }
}

@end
