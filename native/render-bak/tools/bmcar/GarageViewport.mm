#import "GarageViewport.h"

#import <QuartzCore/QuartzCore.h>
#include <algorithm>
#include <cmath>
#include "bm/plan/timeline.h"
#include "bmr/camera.h"
#include "bmr/device.h"
#include "bmr/image.h"
#include "bmr/tolerances.h"

namespace {
constexpr double kWheelZoom = 0.1;
constexpr double kClickSlop = 3.0;
constexpr double kReadoutSeconds = 0.2;
}  // namespace

@interface GarageViewport () <CAMetalDisplayLinkDelegate>
@end

@implementation GarageViewport {
  bmcar::Session* _session;
  CAMetalDisplayLink* _link;
  NSTextField* _topReadout;
  NSTextField* _statusPill;
  NSTextField* _inspectPill;
  NSTimer* _readoutTimer;

  bmr::OrbitCamera _orbit;
  bmr::FrameOptions _options;
  bool _dirty;
  CFTimeInterval _lastMotion;
  CFTimeInterval _rotateTick;
  bool _turntable;
  int _width, _height;

  double _frame;
  bool _playing, _userMoved;
  double _playStartTime, _playStartFrame;

  NSPoint _pressedAt, _lastAt;
  bool _dragged;

  double _cpuSum, _gpuSum;
  int _framesSummed;
  bmr::FrameStats _lastStats;
}

- (instancetype)initWithFrame:(NSRect)frame session:(bmcar::Session*)session {
  self = [super initWithFrame:frame];
  if (!self) return nil;
  _session = session;
  _frame = -1;
  _dirty = true;
  _turntable = session->turntable;
  _rotateTick = CACurrentMediaTime();

  _options.mapTrianglesPerFrame = bmr::kMapTrianglesPerFrame;
  _options.refractiveGlass = session->raytracedGlass;
  _options.studioLook = !session->rtpt;
  _options.neuralShader = !session->rtpt;
  _options.realtimePathTrace = session->rtpt;
  _options.floor = true;
  _options.shadows = true;
  _options.ambientOcclusion = true;
  _options.background[0] = 0.96f;
  _options.background[1] = 0.97f;
  _options.background[2] = 0.98f;

  self.wantsLayer = YES;
  self.layerContentsRedrawPolicy = NSViewLayerContentsRedrawNever;

  _topReadout = [NSTextField labelWithString:@""];
  _topReadout.font = [NSFont monospacedDigitSystemFontOfSize:11 weight:NSFontWeightMedium];
  _topReadout.textColor = [NSColor colorWithWhite:0.18 alpha:0.9];
  _topReadout.wantsLayer = YES;
  _topReadout.drawsBackground = YES;
  _topReadout.backgroundColor = [NSColor colorWithWhite:1.0 alpha:0.78];
  _topReadout.layer.cornerRadius = 6;
  _topReadout.layer.masksToBounds = YES;
  _topReadout.translatesAutoresizingMaskIntoConstraints = NO;
  [self addSubview:_topReadout];

  _statusPill = [NSTextField labelWithString:@"  Ready  "];
  _statusPill.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold];
  _statusPill.textColor = NSColor.whiteColor;
  _statusPill.wantsLayer = YES;
  _statusPill.drawsBackground = YES;
  _statusPill.backgroundColor = [NSColor colorWithRed:0.12 green:0.56 blue:0.28 alpha:0.92];
  _statusPill.layer.cornerRadius = 11;
  _statusPill.layer.masksToBounds = YES;
  _statusPill.translatesAutoresizingMaskIntoConstraints = NO;
  [self addSubview:_statusPill];

  _inspectPill = [NSTextField labelWithString:@"  Click brick to inspect · Drag to orbit · E: Explode · X: Interior Cutaway  "];
  _inspectPill.font = [NSFont monospacedSystemFontOfSize:10.5 weight:NSFontWeightMedium];
  _inspectPill.textColor = [NSColor colorWithWhite:0.15 alpha:0.92];
  _inspectPill.wantsLayer = YES;
  _inspectPill.drawsBackground = YES;
  _inspectPill.backgroundColor = [NSColor colorWithWhite:1.0 alpha:0.82];
  _inspectPill.layer.cornerRadius = 8;
  _inspectPill.layer.masksToBounds = YES;
  _inspectPill.translatesAutoresizingMaskIntoConstraints = NO;
  [self addSubview:_inspectPill];

  [NSLayoutConstraint activateConstraints:@[
    [_topReadout.leadingAnchor constraintEqualToAnchor:self.leadingAnchor constant:14],
    [_topReadout.topAnchor constraintEqualToAnchor:self.topAnchor constant:12],
    [_statusPill.leadingAnchor constraintEqualToAnchor:self.leadingAnchor constant:14],
    [_statusPill.bottomAnchor constraintEqualToAnchor:self.bottomAnchor constant:-14],
    [_statusPill.heightAnchor constraintEqualToConstant:24],
    [_inspectPill.trailingAnchor constraintEqualToAnchor:self.trailingAnchor constant:-14],
    [_inspectPill.bottomAnchor constraintEqualToAnchor:self.bottomAnchor constant:-14],
    [_inspectPill.heightAnchor constraintEqualToConstant:22],
  ]];

  return self;
}

- (CALayer*)makeBackingLayer {
  CAMetalLayer* layer = [CAMetalLayer layer];
  layer.device = (__bridge id<MTLDevice>)bmr::gpuDevice();
  layer.pixelFormat = MTLPixelFormatBGRA8Unorm_sRGB;
  layer.framebufferOnly = YES;
  CGColorSpaceRef srgb = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
  layer.colorspace = srgb;
  CGColorSpaceRelease(srgb);
  return layer;
}

- (CAMetalLayer*)metalLayer { return (CAMetalLayer*)self.layer; }
- (BOOL)acceptsFirstResponder { return YES; }
- (BOOL)isOpaque { return YES; }

- (void)viewDidMoveToWindow {
  [super viewDidMoveToWindow];
  if (!self.window) return;
  [self.window makeFirstResponder:self];
  [self updateSize];
  [self setCameraPreset:BmCarCameraPreset::HeroFront];
  if (!_link) {
    _link = [[CAMetalDisplayLink alloc] initWithMetalLayer:self.metalLayer];
    _link.delegate = self;
    _link.preferredFrameRateRange = CAFrameRateRangeMake(60, 120, 120);
    [_link addToRunLoop:NSRunLoop.mainRunLoop forMode:NSRunLoopCommonModes];
  }
  if (!_readoutTimer) {
    __weak GarageViewport* weakSelf = self;
    _readoutTimer = [NSTimer scheduledTimerWithTimeInterval:kReadoutSeconds
                                                    repeats:YES
                                                      block:^(NSTimer*) { [weakSelf showReadout]; }];
  }
  [self changed];
}

- (void)stop {
  [_link invalidate];
  _link = nil;
  [_readoutTimer invalidate];
  _readoutTimer = nil;
}

- (void)viewDidChangeBackingProperties {
  [super viewDidChangeBackingProperties];
  [self updateSize];
}

- (void)setFrameSize:(NSSize)size {
  [super setFrameSize:size];
  [self updateSize];
}

- (void)updateSize {
  const double scale = self.window ? self.window.backingScaleFactor : 2.0;
  self.metalLayer.contentsScale = scale;
  const int w = static_cast<int>(std::lround(self.bounds.size.width * scale));
  const int h = static_cast<int>(std::lround(self.bounds.size.height * scale));
  if (w == _width && h == _height) return;
  _width = w;
  _height = h;
  if (w > 0 && h > 0) self.metalLayer.drawableSize = CGSizeMake(w, h);
  if (_session && _session->renderer) _session->renderer->resize(w, h);
  [self changed];
}

- (double)aspect { return _height > 0 ? double(_width) / _height : 1.6; }
- (double)pixelsPerPoint { return self.window ? self.window.backingScaleFactor : 2.0; }

- (void)changed {
  _dirty = true;
  _link.paused = NO;
}

- (void)moved {
  _lastMotion = CACurrentMediaTime();
  if (_playing) _userMoved = true;
  [self changed];
}

- (void)modelDidSwap:(BOOL)refitCamera {
  _playing = false;
  _frame = -1;
  _inspectPill.stringValue = @"  Click brick to inspect · Drag to orbit · E: Explode · X: Interior Cutaway  ";
  if (_session->renderer && _session->model) {
    _session->displayModel = std::make_unique<bm::Model>(*_session->model);
    if (_session->explodedFactor > 1e-4 || _session->interiorCutaway) {
      bmcar::applyExplodedView(*_session->displayModel, *_session->model, _session->explodedFactor, _session->interiorCutaway);
    }
    _session->renderer->select({});
    _session->renderer->modelChanged(*_session->displayModel);
    if (refitCamera) {
      const bm::Box& box = _session->renderer->scene().bounds;
      if (!box.empty()) {
        _orbit = bmr::OrbitCamera::fitted(box, _orbit.fovY, self.aspect, _orbit.azimuth, _orbit.elevation);
      }
    }
  }
  [self moved];
}

- (void)setExplodedFactor:(double)factor {
  if (!_session || !_session->renderer || !_session->model || !_session->displayModel) return;
  _playing = false;
  _frame = -1;
  _session->explodedFactor = std::clamp(factor, 0.0, 1.0);
  const auto moved = bmcar::applyExplodedView(*_session->displayModel, *_session->model, _session->explodedFactor,
                                              _session->interiorCutaway);
  _session->renderer->modelChanged(*_session->displayModel, &moved);
  [self moved];
}

- (void)setInteriorCutaway:(BOOL)on {
  if (!_session || !_session->renderer || !_session->model || !_session->displayModel) return;
  _playing = false;
  _frame = -1;
  _session->interiorCutaway = on;
  const auto moved = bmcar::applyExplodedView(*_session->displayModel, *_session->model, _session->explodedFactor,
                                              _session->interiorCutaway);
  _session->renderer->modelChanged(*_session->displayModel, &moved);
  [self moved];
}

- (void)planReady:(BOOL)autoPlay {
  if (!_session->planned) return;
  if (_session->explodedFactor > 1e-4) [self setExplodedFactor:0.0];
  _frame = _session->planned->timeline.frames;
  if (autoPlay) [self togglePlay];
  [self changed];
}

- (void)stopPlayback {
  _playing = false;
  if (_session->renderer) _session->renderer->setRest();
  _frame = -1;
  [self changed];
}

- (void)togglePlay {
  if (!_session->planned) return;
  if (_playing) {
    _playing = false;
  } else {
    if (_session->explodedFactor > 1e-4) [self setExplodedFactor:0.0];
    if (_frame < 0 || _frame >= _session->planned->timeline.frames) [self showFrame:0];
    _playing = true;
    _userMoved = false;
    _playStartTime = CACurrentMediaTime();
    _playStartFrame = _frame;
  }
  [self changed];
}

- (void)showFrame:(double)f {
  if (!_session->planned || !_session->renderer) return;
  const bmtools::Planned& p = *_session->planned;
  f = std::clamp(f, 0.0, static_cast<double>(p.timeline.frames));
  if (f == _frame) return;
  _frame = f;
  _session->renderer->setFrame(p.plan, p.timeline, f);
  [self changed];
}

- (void)advance {
  if (!_session->planned) {
    _playing = false;
    return;
  }
  const bmtools::Planned& p = *_session->planned;
  const double fps = bm::plan::Style{}.fps;
  const double f = std::min(static_cast<double>(p.timeline.frames),
                            _playStartFrame + (CACurrentMediaTime() - _playStartTime) * fps);
  [self showFrame:f];
  if (f >= p.timeline.frames) _playing = false;
}

- (void)setCameraPreset:(BmCarCameraPreset)preset {
  if (!_session->renderer) return;
  double az = 0.62, el = 0.34, zoomMul = 1.0;
  switch (preset) {
    case BmCarCameraPreset::HeroFront: az = 0.62; el = 0.34; break;
    case BmCarCameraPreset::HeroRear: az = 2.48; el = 0.36; break;
    case BmCarCameraPreset::Side: az = 1.5708; el = 0.09; break;
    case BmCarCameraPreset::Front: az = 0.0; el = 0.14; break;
    case BmCarCameraPreset::Rear: az = 3.1416; el = 0.14; break;
    case BmCarCameraPreset::Top: az = 0.55; el = 1.05; break;
    case BmCarCameraPreset::CabinMacro: az = -0.82; el = 0.62; zoomMul = 0.48; break;
    case BmCarCameraPreset::FrontDetail: az = 1.05; el = 0.14; zoomMul = 0.52; break;
  }
  const bm::Box& box = _session->renderer->scene().bounds;
  if (!box.empty()) {
    _orbit = bmr::OrbitCamera::fitted(box, 0.58, self.aspect, az, el);
    if (zoomMul != 1.0) _orbit.zoom(zoomMul);
  }
  [self moved];
}

- (void)setTurntable:(BOOL)on {
  _turntable = on;
  _rotateTick = CACurrentMediaTime();
  [self changed];
}

- (void)setRealtimePathTrace:(BOOL)on {
  _options.realtimePathTrace = on;
  _options.studioLook = !on;
  _options.neuralShader = !on;
  [self changed];
}

- (void)setRaytracedGlass:(BOOL)on {
  _options.refractiveGlass = on;
  [self changed];
}

- (void)setClay:(BOOL)on {
  _options.clay = on;
  [self changed];
}

- (void)updateHudStatus:(NSString*)status verified:(BOOL)verified {
  _statusPill.stringValue = [NSString stringWithFormat:@"  %@  ", status];
  _statusPill.backgroundColor = verified
      ? [NSColor colorWithRed:0.10 green:0.56 blue:0.28 alpha:0.92]
      : [NSColor colorWithRed:0.78 green:0.18 blue:0.18 alpha:0.94];
}

- (BOOL)renderStudioPngTo:(NSURL*)url width:(int)width height:(int)height {
  if (!_session || !_session->renderer || width < 16 || height < 16) return NO;
  _link.paused = YES;
  bmr::Renderer& r = *_session->renderer;
  r.resize(width, height);
  bmr::FrameOptions opt = _options;
  opt.mapTrianglesPerFrame = 0;
  opt.realtimePathTrace = false;
  opt.studioLook = true;
  opt.neuralShader = true;
  opt.refractiveGlass = true;
  const bmr::Camera cam = _orbit.camera(double(width) / height, r.scene().bounds);
  r.draw(cam, opt, nullptr);
  const bmr::Image img = r.readback();
  const bool ok = bmr::writePng(img, url.fileSystemRepresentation);
  if (_width > 0 && _height > 0) r.resize(_width, _height);
  [self changed];
  return ok;
}

- (void)metalDisplayLink:(CAMetalDisplayLink*)link needsUpdate:(CAMetalDisplayLinkUpdate*)update {
  if (!_session || !_session->renderer) {
    link.paused = YES;
    return;
  }
  if (_playing) [self advance];
  if (_turntable && !_playing) {
    const CFTimeInterval now = CACurrentMediaTime();
    const double dt = std::clamp(now - _rotateTick, 0.0, 0.1);
    _rotateTick = now;
    _orbit.orbit(0.45 * dt, 0.0);
    _dirty = true;
  }
  if (!_dirty) {
    link.paused = YES;
    return;
  }
  bmr::Renderer& r = *_session->renderer;
  bmr::FrameOptions opt = _options;
  const bool still = !_playing && !_turntable && (CACurrentMediaTime() - _lastMotion >= 0.08);
  opt.refractiveGlass = _options.refractiveGlass && still;
  const bmr::FrameStats s = r.draw(_orbit.camera(self.aspect, r.scene().bounds), opt, (__bridge void*)update.drawable);
  _dirty = _playing || _turntable || (_options.refractiveGlass && !opt.refractiveGlass) || s.settling ||
           (!s.submitted && _width > 0 && _height > 0);
  if (s.submitted) {
    _lastStats = s;
    _cpuSum += s.cpuMs;
    _gpuSum += r.lastGpuMs();
    _framesSummed++;
  }
}

- (void)showReadout {
  if (!_session || !_session->renderer) return;
  const double gpu = _framesSummed ? _gpuSum / _framesSummed : _session->renderer->lastGpuMs();
  const double fps = gpu > 0.05 ? std::min(999.0, 1000.0 / gpu) : 0.0;
  NSString* mode = _options.realtimePathTrace ? @"RTPT" : (_options.clay ? @"CLAY" : @"STUDIO METAL");
  NSString* playInfo = (_playing && _session->planned)
      ? [NSString stringWithFormat:@" · Build %d/%d", static_cast<int>(_frame), _session->planned->timeline.frames]
      : (_session->explodedFactor > 0.01
             ? [NSString stringWithFormat:@" · Exploded %.0f%%", _session->explodedFactor * 100.0]
             : @"");
  _topReadout.stringValue = [NSString stringWithFormat:@"  %@ · %.0f fps (%.1f ms) · %.1fk tris · %zu pcs%@  ",
                                                       mode, fps, gpu, _lastStats.triangles / 1000.0,
                                                       _session->model ? _session->model->pieces().size() : 0,
                                                       playInfo];
  _cpuSum = _gpuSum = 0;
  _framesSummed = 0;
}

// ---- Mouse & keyboard navigation ----

- (void)mouseDown:(NSEvent*)event {
  _pressedAt = _lastAt = [self convertPoint:event.locationInWindow fromView:nil];
  _dragged = false;
}

- (void)mouseDragged:(NSEvent*)event {
  const NSPoint at = [self convertPoint:event.locationInWindow fromView:nil];
  if (std::hypot(at.x - _pressedAt.x, at.y - _pressedAt.y) > kClickSlop) _dragged = true;
  if (!_dragged) return;
  const double dx = at.x - _lastAt.x, dy = at.y - _lastAt.y;
  _lastAt = at;
  _orbit.drag(dx, -dy);
  [self moved];
}

- (void)mouseUp:(NSEvent*)event {
  if (_dragged || !_session->renderer) return;
  if (event.clickCount == 2) {
    const bm::Box box = _session->renderer->selectionBounds();
    const bm::Box& target = box.empty() ? _session->renderer->scene().bounds : box;
    if (!target.empty()) {
      _orbit = bmr::OrbitCamera::fitted(target, _orbit.fovY, self.aspect, _orbit.azimuth, _orbit.elevation);
      [self moved];
    }
    return;
  }
  const NSPoint at = [self convertPoint:event.locationInWindow fromView:nil];
  const double s = self.pixelsPerPoint;
  const uint32_t piece = _session->renderer->pick(static_cast<int>(at.x * s),
                                                  static_cast<int>((self.bounds.size.height - at.y) * s));
  if (piece == UINT32_MAX || !_session->model || piece >= _session->model->pieces().size()) {
    _session->renderer->select({});
    _inspectPill.stringValue = @"  Click any brick to inspect · Drag to orbit · E: Explode  ";
  } else {
    _session->renderer->select({piece});
    const bm::Piece& pc = _session->model->pieces()[piece];
    const std::string grp = bmcar::pieceGroupName(pc);
    _inspectPill.stringValue = [NSString stringWithFormat:@"  Brick #%u · %s · Col %d · %s · (%.0f, %.0f, %.0f)  ",
                                                          piece, pc.part.c_str(), pc.color, grp.c_str(),
                                                          pc.world.t.x, pc.world.t.y, pc.world.t.z];
  }
  [self changed];
}

- (void)rightMouseDown:(NSEvent*)event { _lastAt = [self convertPoint:event.locationInWindow fromView:nil]; }

- (void)rightMouseDragged:(NSEvent*)event {
  const NSPoint at = [self convertPoint:event.locationInWindow fromView:nil];
  const double s = self.pixelsPerPoint;
  _orbit.pan((at.x - _lastAt.x) * s, -(at.y - _lastAt.y) * s, _height);
  _lastAt = at;
  [self moved];
}

- (void)scrollWheel:(NSEvent*)event {
  if (event.hasPreciseScrollingDeltas) {
    const double s = self.pixelsPerPoint;
    _orbit.pan(event.scrollingDeltaX * s, event.scrollingDeltaY * s, _height);
    [self moved];
  } else if (event.scrollingDeltaY != 0) {
    _orbit.zoom(std::exp(-kWheelZoom * event.scrollingDeltaY));
    [self moved];
  }
}

- (void)magnifyWithEvent:(NSEvent*)event {
  _orbit.zoom(1.0 / std::max(0.1, 1.0 + event.magnification));
  [self moved];
}

- (void)keyDown:(NSEvent*)event {
  NSString* chars = event.charactersIgnoringModifiers.lowercaseString;
  if (chars.length == 0) return;
  const unichar ch = [chars characterAtIndex:0];
  switch (ch) {
    case ' ': [self togglePlay]; break;
    case 'e': [self setExplodedFactor:(_session->explodedFactor > 0.1 ? 0.0 : 0.85)]; break;
    case 'x': [self setInteriorCutaway:!_session->interiorCutaway]; break;
    case 'r': [self setTurntable:!_turntable]; break;
    case 't': [self setRealtimePathTrace:!_options.realtimePathTrace]; break;
    case 'g': [self setRaytracedGlass:!_options.refractiveGlass]; break;
    case 'c': [self setClay:!_options.clay]; break;
    case '1': [self setCameraPreset:BmCarCameraPreset::HeroFront]; break;
    case '2': [self setCameraPreset:BmCarCameraPreset::HeroRear]; break;
    case '3': [self setCameraPreset:BmCarCameraPreset::Side]; break;
    case '4': [self setCameraPreset:BmCarCameraPreset::Front]; break;
    case '5': [self setCameraPreset:BmCarCameraPreset::Rear]; break;
    case '6': [self setCameraPreset:BmCarCameraPreset::Top]; break;
    case '7': [self setCameraPreset:BmCarCameraPreset::CabinMacro]; break;
    case '8': [self setCameraPreset:BmCarCameraPreset::FrontDetail]; break;
    case 'f': [self setCameraPreset:BmCarCameraPreset::HeroFront]; break;
    default: [super keyDown:event]; break;
  }
}

@end
