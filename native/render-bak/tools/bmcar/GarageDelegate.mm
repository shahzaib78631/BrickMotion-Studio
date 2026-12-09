#import "GarageDelegate.h"

#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#include <atomic>
#include <cstdio>
#include <fstream>
#include <random>
#include <sstream>
#include "bmr/device.h"
#import "GaragePanel.h"
#import "GarageViewport.h"

namespace {
[[noreturn]] void failApp(NSString* title, const std::string& msg) {
  std::fprintf(stderr, "bmcar: %s: %s\n", title.UTF8String, msg.c_str());
  NSAlert* alert = [NSAlert new];
  alert.alertStyle = NSAlertStyleCritical;
  alert.messageText = title;
  alert.informativeText = [NSString stringWithUTF8String:msg.c_str()] ?: @"";
  [alert runModal];
  std::exit(1);
}

bmr::Rounding garageRounding() {
  bmr::Rounding r;
  r.studLogos = std::getenv("BM_VIEW_LOGOS") != nullptr;
  return r;
}

/// Resolves an absolute LDraw directory that works from CLI, `open bmcar.app` (cwd = /), and Finder.
std::string resolveLdrawDir() {
  namespace fs = std::filesystem;
  std::error_code ec;
  auto valid = [&](const fs::path& dir) -> std::string {
    if (dir.empty()) return "";
    const fs::path abs = fs::weakly_canonical(fs::absolute(dir, ec), ec);
    if (fs::exists(abs / "LDConfig.ldr", ec)) return abs.string();
    return "";
  };
  auto walkUp = [&](fs::path start) -> std::string {
    for (fs::path at = fs::weakly_canonical(start, ec); !at.empty(); at = at.parent_path()) {
      if (auto hit = valid(at / "public" / "ldraw"); !hit.empty()) return hit;
      if (at == at.root_path()) break;
    }
    return "";
  };

  if (const char* env = std::getenv("BM_LDRAW_DIR")) {
    if (auto hit = valid(env); !hit.empty()) return hit;
  }
  if (auto hit = walkUp(fs::current_path(ec)); !hit.empty()) return hit;
  if (NSString* bundlePath = NSBundle.mainBundle.bundlePath) {
    if (auto hit = walkUp(bundlePath.fileSystemRepresentation); !hit.empty()) return hit;
  }
#ifdef BM_REPO_ROOT
  if (auto hit = valid(fs::path(BM_REPO_ROOT) / "public" / "ldraw"); !hit.empty()) return hit;
#endif
  return "";
}
}  // namespace

@interface GarageDelegate () <GaragePanelDelegate>
@end

@implementation GarageDelegate {
  BmCarLaunch _launch;
  std::unique_ptr<bmcar::Session> _session;
  NSWindow* _window;
  GarageViewport* _viewport;
  GaragePanel* _panel;
  dispatch_queue_t _buildQueue;
  std::atomic<uint64_t> _generation;
  std::mt19937 _rng;
  std::vector<bm::gen::car8::CarSpec> _undoStack;
  std::vector<bm::gen::car8::CarSpec> _redoStack;
  BOOL _inHistoryNav;
}

- (instancetype)initWithLaunch:(BmCarLaunch)launch {
  self = [super init];
  if (self) {
    _launch = std::move(launch);
    _buildQueue = dispatch_queue_create("com.brickmotion.bmcar.build", DISPATCH_QUEUE_SERIAL);
    _generation.store(0);
    _rng.seed(std::random_device{}());
    _inHistoryNav = NO;
  }
  return self;
}

- (void)applicationDidFinishLaunching:(NSNotification*)note {
  (void)note;
  [self makeMenu];
  if (!bmr::gpuAvailable()) failApp(@"Metal GPU unavailable.", bmr::shaderError());

  auto s = std::make_unique<bmcar::Session>();
  s->ldraw = resolveLdrawDir();
  if (s->ldraw.empty()) failApp(@"No LDraw library found.", "Set BM_LDRAW_DIR to the folder holding LDConfig.ldr.");
  s->rtpt = _launch.rtpt;
  s->turntable = _launch.turntable;
  s->explodedFactor = std::clamp(_launch.exploded, 0.0, 1.0);

  try {
    s->env = std::make_unique<bm::gen::car8::Env>(s->ldraw);
    s->modulesDir = s->env->repo / "native" / "data" / "car8" / "modules";
    s->corpusPalettesPath = s->env->repo / "native" / "data" / "car8" / "corpus_palettes.json";
    s->dnaIndexPath = s->env->repo / "native" / "data" / "car8" / "dna_index.json";
    s->allow = bm::gen::car8::loadAllowFile(s->env->repo / "native" / "data" / "car8" / "allow.json");
    s->colours = bm::gen::car8::ColourTable::loadFile(s->env->repo / "native" / "data" / "car8" / "colours.json");
    s->corpusPalettes = bmcar::loadCorpusPalettes(s->corpusPalettesPath);
    s->dnaVehicles = bmcar::loadDnaIndex(s->dnaIndexPath);
    s->discovered = bmcar::discoverCustomRecipes(s->modulesDir);
    s->full = std::make_unique<bm::ldraw::PartCache>(s->env->library, bm::ldraw::PartCache::defaultDirectory());
    bm::ldraw::FlattenOptions lowOpt;
    lowOpt.lowResPrimitives = true;
    s->low = std::make_unique<bm::ldraw::PartCache>(
        s->env->library, bm::ldraw::PartCache::defaultDirectory().parent_path() / "parts-low", lowOpt);
  } catch (const std::exception& e) {
    failApp(@"Could not initialize Car Garage engine.", e.what());
  }

  bm::gen::car8::CarSpec spec = *bm::gen::car8::CarSpec::presetByName("supercar");
  if (!_launch.specPath.empty()) {
    std::ifstream in(_launch.specPath);
    if (!in) failApp(@"Cannot read blueprint JSON.", _launch.specPath);
    std::stringstream ss;
    ss << in.rdbuf();
    try {
      spec = bm::gen::car8::CarSpec::fromJson(ss.str());
    } catch (const std::exception& e) {
      failApp(@"Invalid blueprint JSON.", e.what());
    }
  } else if (auto specOpt = bm::gen::car8::CarSpec::presetByName(_launch.preset)) {
    spec = *specOpt;
  }
  if (!_launch.palette.empty()) {
    if (auto pal = bm::gen::car8::paletteByName(_launch.palette)) {
      spec.palette = *pal;
    } else {
      for (const auto& cp : s->corpusPalettes) {
        if (cp.id == _launch.palette) {
          spec.palette = cp.palette;
          break;
        }
      }
    }
  }
  if (!_launch.chassis.empty()) spec.chassis = _launch.chassis;
  if (_launch.wheelbase > 0) spec.chassisParams.wheelbaseStuds = _launch.wheelbase;
  if (_launch.lift >= 0) spec.chassisParams.rideHeightPlates = _launch.lift;
  if (_launch.axles > 0) spec.chassisParams.axles = _launch.axles;
  if (!_launch.wheelStyle.empty()) spec.chassisParams.wheelStyle = _launch.wheelStyle;
  if (!_launch.front.empty()) spec.front = _launch.front;
  if (!_launch.cabin.empty()) spec.cabin = _launch.cabin;
  if (!_launch.rear.empty()) spec.rear = _launch.rear;
  if (!_launch.wing.empty()) spec.wing = _launch.wing;
  if (!_launch.livery.empty()) spec.livery = _launch.livery;
  if (!_launch.drive.empty()) spec.drive = _launch.drive;
  if (!_launch.hood.empty()) spec.hoodMod = _launch.hood;
  if (!_launch.roof.empty()) spec.roofMod = _launch.roof;
  if (!_launch.glass.empty()) {
    spec.glassTint = _launch.glass;
    spec.palette.glass = bm::gen::car8::glassColourForTint(_launch.glass);
  }
  if (!_launch.headLens.empty()) spec.palette.headLens = bm::gen::car8::headLensColourByName(_launch.headLens);
  if (!_launch.tailLens.empty()) spec.palette.tailLens = bm::gen::car8::tailLensColourByName(_launch.tailLens);
  s->spec = spec;

  bmcar::BuildOutcome initBuild =
      bmcar::buildAndVerify(spec, *s->env, s->modulesDir, s->allow, s->colours, *s->full);
  if (!initBuild.ok || !initBuild.model) {
    failApp(@"Initial vehicle build failed.", initBuild.error);
  }
  s->model = std::move(initBuild.model);
  s->displayModel = std::make_unique<bm::Model>(*s->model);
  if (s->explodedFactor > 1e-4) {
    bmcar::applyExplodedView(*s->displayModel, *s->model, s->explodedFactor);
  }
  s->mpd = std::move(initBuild.mpd);
  s->brickLinkXml = std::move(initBuild.brickLinkXml);
  s->verified = initBuild.verified;
  s->uniqueLots = initBuild.uniqueLots;
  s->mates = initBuild.mates;
  s->buildMs = initBuild.buildMs;
  s->gates = std::move(initBuild.gates);

  s->renderer = bmr::Renderer::create(*s->displayModel, *s->full, *s->low, garageRounding());
  if (!s->renderer) failApp(@"Could not initialize Metal renderer.", bmr::shaderError());
  _session = std::move(s);

  // Headless smoke-test / studio PNG capture mode (`bmcar --screenshot out.png`).
  if (!_launch.screenshotOut.empty()) {
    GarageViewport* offView = [[GarageViewport alloc] initWithFrame:NSMakeRect(0, 0, 1280, 720) session:_session.get()];
    [offView setCameraPreset:BmCarCameraPreset::HeroFront];
    NSURL* url = [NSURL fileURLWithPath:[NSString stringWithUTF8String:_launch.screenshotOut.c_str()]];
    const BOOL ok = [offView renderStudioPngTo:url width:1280 height:720];
    std::printf("bmcar screenshot (%s, %zu pcs, verified=%s) -> %s\n",
                _launch.preset.c_str(), _session->model->pieces().size(),
                _session->verified ? "yes" : "no", _launch.screenshotOut.c_str());
    std::exit(ok && _session->verified ? 0 : 1);
  }

  _window = [[NSWindow alloc]
      initWithContentRect:NSMakeRect(0, 0, 1480, 900)
                styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                          NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable
                  backing:NSBackingStoreBuffered
                    defer:NO];
  _window.delegate = self;
  _window.collectionBehavior = NSWindowCollectionBehaviorFullScreenPrimary;
  _window.contentMinSize = NSMakeSize(840, 560);
  _window.title = @"BrickMotion Car Garage — CarForge V4 Neural Studio";

  _viewport = [[GarageViewport alloc] initWithFrame:NSMakeRect(0, 0, 1104, 900) session:_session.get()];
  _panel = [[GaragePanel alloc] initWithViewport:_viewport
                                        delegate:self
                                  corpusPalettes:&_session->corpusPalettes
                                     dnaVehicles:&_session->dnaVehicles
                                      discovered:&_session->discovered];
  [_panel syncToSpec:_session->spec];
  [_panel setExplodedSlider:_session->explodedFactor];
  [_panel setUndoEnabled:NO redoEnabled:NO];
  [_panel updateReportFromSession:*_session buildError:nil];
  [_viewport updateHudStatus:[NSString stringWithFormat:@"%s · %zu pcs · %s",
                                                        _session->spec.front.c_str(),
                                                        _session->model->pieces().size(),
                                                        _session->verified ? "✓ BUILDABLE" : "✗ FAULT"]
                    verified:_session->verified];

  NSView* root = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, 1480, 900)];
  _viewport.translatesAutoresizingMaskIntoConstraints = NO;
  [root addSubview:_viewport];
  [root addSubview:_panel];
  [NSLayoutConstraint activateConstraints:@[
    [_viewport.leadingAnchor constraintEqualToAnchor:root.leadingAnchor],
    [_viewport.topAnchor constraintEqualToAnchor:root.topAnchor],
    [_viewport.bottomAnchor constraintEqualToAnchor:root.bottomAnchor],
    [_viewport.trailingAnchor constraintEqualToAnchor:_panel.leadingAnchor],
    [_panel.topAnchor constraintEqualToAnchor:root.topAnchor],
    [_panel.bottomAnchor constraintEqualToAnchor:root.bottomAnchor],
    [_panel.trailingAnchor constraintEqualToAnchor:root.trailingAnchor],
  ]];

  _window.contentView = root;
  [_window center];
  [_window makeKeyAndOrderFront:nil];
  [NSApp activate];
}

- (void)garageSpecChanged:(const bm::gen::car8::CarSpec&)spec refitCamera:(BOOL)refit {
  const uint64_t gen = ++_generation;
  const bool recordHistory = !_inHistoryNav;
  if (_session->planCancel) _session->planCancel->cancel();
  _session->planned.reset();
  [_viewport stopPlayback];
  [_panel setPlayButtonTitle:@"▶  Play Brick-by-Brick Build" enabled:YES];
  [_viewport updateHudStatus:@"Building & verifying…" verified:YES];

  bm::gen::car8::CarSpec specCopy = spec;
  bmcar::Session* session = _session.get();
  __weak GarageDelegate* weakSelf = self;
  dispatch_async(_buildQueue, ^{
    GarageDelegate* strongSelf = weakSelf;
    if (!strongSelf || strongSelf->_generation.load() != gen) return;
    bmcar::BuildOutcome res =
        bmcar::buildAndVerify(specCopy, *session->env, session->modulesDir, session->allow, session->colours, *session->full);
    auto sharedRes = std::make_shared<bmcar::BuildOutcome>(std::move(res));
    dispatch_async(dispatch_get_main_queue(), ^{
      GarageDelegate* me = weakSelf;
      if (!me || me->_generation.load() != gen) return;
      if (!sharedRes->ok || !sharedRes->model) {
        NSString* err = [NSString stringWithUTF8String:sharedRes->error.c_str()] ?: @"Build error";
        [me->_panel updateReportFromSession:*session buildError:err];
        [me->_viewport updateHudStatus:@"Build Rejected (See Panel)" verified:NO];
        return;
      }
      if (recordHistory && sharedRes->spec.toJson() != session->spec.toJson()) {
        me->_undoStack.push_back(session->spec);
        if (me->_undoStack.size() > 50) me->_undoStack.erase(me->_undoStack.begin());
        me->_redoStack.clear();
        [me->_panel setUndoEnabled:!me->_undoStack.empty() redoEnabled:!me->_redoStack.empty()];
      }
      session->spec = sharedRes->spec;
      session->model = std::move(sharedRes->model);
      session->mpd = std::move(sharedRes->mpd);
      session->brickLinkXml = std::move(sharedRes->brickLinkXml);
      session->verified = sharedRes->verified;
      session->uniqueLots = sharedRes->uniqueLots;
      session->mates = sharedRes->mates;
      session->buildMs = sharedRes->buildMs;
      session->gates = std::move(sharedRes->gates);

      [me->_viewport modelDidSwap:refit];
      [me->_panel updateReportFromSession:*session buildError:nil];
      [me->_viewport updateHudStatus:[NSString stringWithFormat:@"%s · %zu pcs · %s",
                                                                session->verified ? "✓ VERIFIED BUILDABLE" : "✗ GATE FAULT",
                                                                session->model->pieces().size(),
                                                                session->spec.front.c_str()]
                            verified:session->verified];
    });
  });
}

- (void)garageUndoRequested {
  if (_undoStack.empty()) return;
  _redoStack.push_back(_session->spec);
  bm::gen::car8::CarSpec prev = std::move(_undoStack.back());
  _undoStack.pop_back();
  [_panel setUndoEnabled:!_undoStack.empty() redoEnabled:!_redoStack.empty()];
  const bool refit = (prev.chassis != _session->spec.chassis);
  [_panel syncToSpec:prev];
  _inHistoryNav = YES;
  [self garageSpecChanged:prev refitCamera:refit];
  _inHistoryNav = NO;
}

- (void)garageRedoRequested {
  if (_redoStack.empty()) return;
  _undoStack.push_back(_session->spec);
  bm::gen::car8::CarSpec next = std::move(_redoStack.back());
  _redoStack.pop_back();
  [_panel setUndoEnabled:!_undoStack.empty() redoEnabled:!_redoStack.empty()];
  const bool refit = (next.chassis != _session->spec.chassis);
  [_panel syncToSpec:next];
  _inHistoryNav = YES;
  [self garageSpecChanged:next refitCamera:refit];
  _inHistoryNav = NO;
}

- (void)garageApplyBlueprintJsonRequested:(const std::string&)jsonText {
  try {
    bm::gen::car8::CarSpec parsed = bm::gen::car8::CarSpec::fromJson(jsonText);
    const bool refit = (parsed.chassis != _session->spec.chassis);
    [_panel syncToSpec:parsed];
    [self garageSpecChanged:parsed refitCamera:refit];
  } catch (const std::exception& e) {
    NSString* err = [NSString stringWithUTF8String:e.what()] ?: @"Invalid CarSpec JSON";
    [_panel updateReportFromSession:*_session buildError:err];
    [_viewport updateHudStatus:@"JSON Parse Error (See Inspect)" verified:NO];
  }
}

- (void)runBrickForgeWithArgs:(NSArray<NSString*>*)args
                      outSpec:(const std::filesystem::path&)outSpec
                  busyMessage:(NSString*)busyMsg
                 doneFallback:(NSString*)doneFallback {
  bmcar::Session* session = _session.get();
  const std::filesystem::path repo = session->env->repo;
  const std::filesystem::path pyBin = repo / "python" / ".venv" / "bin" / "python";
  const std::filesystem::path forge = repo / "python" / "car8" / "brickforge.py";
  [_panel setAiBusy:YES status:busyMsg];
  [_viewport updateHudStatus:busyMsg verified:YES];

  std::filesystem::path outSpecCopy = outSpec;
  __weak GarageDelegate* weakSelf = self;
  dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
    NSTask* task = [NSTask new];
    std::error_code ec;
    NSString* execPath = std::filesystem::exists(pyBin, ec)
                             ? [NSString stringWithUTF8String:pyBin.c_str()]
                             : @"/usr/bin/python3";
    task.executableURL = [NSURL fileURLWithPath:execPath];
    NSMutableDictionary* env = [NSProcessInfo.processInfo.environment mutableCopy];
    env[@"BM_LDRAW_DIR"] = [NSString stringWithUTF8String:session->ldraw.c_str()];
    task.environment = env;
    NSMutableArray<NSString*>* fullArgs = [NSMutableArray arrayWithObject:[NSString stringWithUTF8String:forge.c_str()]];
    [fullArgs addObjectsFromArray:args];
    [fullArgs addObject:@"--out"];
    [fullArgs addObject:[NSString stringWithUTF8String:outSpecCopy.c_str()]];
    task.arguments = fullArgs;

    NSPipe* outPipe = [NSPipe pipe];
    NSPipe* errPipe = [NSPipe pipe];
    task.standardOutput = outPipe;
    task.standardError = errPipe;
    NSError* launchErr = nil;
    bool ok = false;
    std::string title;
    std::string errMsg;
    bm::gen::car8::CarSpec forged;

    if ([task launchAndReturnError:&launchErr]) {
      NSData* outData = [outPipe.fileHandleForReading readDataToEndOfFile];
      NSData* errData = [errPipe.fileHandleForReading readDataToEndOfFile];
      [task waitUntilExit];
      if (task.terminationStatus == 0 && std::filesystem::exists(outSpecCopy, ec)) {
        try {
          std::ifstream in(outSpecCopy);
          std::stringstream ss;
          ss << in.rdbuf();
          forged = bm::gen::car8::CarSpec::fromJson(ss.str());
          ok = true;
          if (outData.length > 0) {
            std::string raw(static_cast<const char*>(outData.bytes), outData.length);
            auto j = nlohmann::json::parse(raw, nullptr, false);
            if (!j.is_discarded() && j.contains("title") && j["title"].is_string()) {
              title = j["title"].get<std::string>();
            }
          }
        } catch (const std::exception& e) {
          errMsg = e.what();
        }
      } else {
        if (errData.length > 0) {
          errMsg.assign(static_cast<const char*>(errData.bytes), std::min<size_t>(errData.length, 160));
        } else {
          errMsg = "BrickForge exited with error";
        }
      }
    } else {
      errMsg = launchErr ? launchErr.localizedDescription.UTF8String : "Could not launch brickforge.py";
    }

    auto sharedSpec = std::make_shared<bm::gen::car8::CarSpec>(std::move(forged));
    dispatch_async(dispatch_get_main_queue(), ^{
      GarageDelegate* me = weakSelf;
      if (!me) return;
      if (!ok) {
        [me->_panel setAiBusy:NO status:[NSString stringWithFormat:@"✗ %s", errMsg.c_str()]];
        [me->_viewport updateHudStatus:@"BrickForge Failed" verified:NO];
        return;
      }
      const bool refit = (sharedSpec->chassis != session->spec.chassis);
      NSString* msg = title.empty() ? doneFallback : [NSString stringWithFormat:@"✓ %s", title.c_str()];
      [me->_panel setAiBusy:NO status:msg];
      [me->_panel syncToSpec:*sharedSpec];
      [me garageSpecChanged:*sharedSpec refitCamera:refit];
    });
  });
}

- (void)garageDnaAdoptRequested:(const std::string&)dnaId {
  if (dnaId.empty()) return;
  const auto outSpec = std::filesystem::temp_directory_path() / "bmcar_dna_adopted.car8.json";
  [self runBrickForgeWithArgs:@[@"--from-dna", [NSString stringWithUTF8String:dnaId.c_str()]]
                      outSpec:outSpec
                  busyMessage:@"🧬 Adopting CarDNA blueprint…"
                 doneFallback:@"✓ CarDNA Adopted"];
}

- (void)garageDnaCrossbreedRequested:(const std::string&)donorA
                              donorB:(const std::string&)donorB
                               ratio:(double)ratio {
  if (donorA.empty() || donorB.empty()) return;
  const auto outSpec = std::filesystem::temp_directory_path() / "bmcar_dna_crossbreed.car8.json";
  [self runBrickForgeWithArgs:@[
    @"--crossbreed",
    [NSString stringWithUTF8String:donorA.c_str()],
    [NSString stringWithUTF8String:donorB.c_str()],
    @"--ratio",
    [NSString stringWithFormat:@"%.2f", ratio],
  ]
                      outSpec:outSpec
                  busyMessage:@"⚡ Crossbreeding CarDNA hybrid…"
                 doneFallback:@"✓ DNA Hybrid Forged"];
}

- (void)garageSynthesizeRequested:(const std::string&)theme {
  bm::gen::car8::CarSpec s = bm::gen::car8::CarSpec::synthesize(_rng(), theme.empty() ? "any" : theme);
  s.checkColours = _session->spec.checkColours;
  const bool refit = (s.chassis != _session->spec.chassis);
  [_panel syncToSpec:s];
  [self garageSpecChanged:s refitCamera:refit];
}

- (void)runAiDesignerWithArgs:(NSArray<NSString*>*)args
                      outSpec:(const std::filesystem::path&)outSpec
                  busyMessage:(NSString*)busyMsg
                 doneFallback:(NSString*)doneFallback {
  bmcar::Session* session = _session.get();
  const std::filesystem::path repo = session->env->repo;
  const std::filesystem::path pyBin = repo / "python" / ".venv" / "bin" / "python";
  const std::filesystem::path designer = repo / "python" / "car8" / "ai_designer.py";
  [_panel setAiBusy:YES status:busyMsg];
  [_viewport updateHudStatus:busyMsg verified:YES];

  std::filesystem::path outSpecCopy = outSpec;
  __weak GarageDelegate* weakSelf = self;
  dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
    NSTask* task = [NSTask new];
    std::error_code ec;
    NSString* execPath = std::filesystem::exists(pyBin, ec)
                             ? [NSString stringWithUTF8String:pyBin.c_str()]
                             : @"/usr/bin/python3";
    task.executableURL = [NSURL fileURLWithPath:execPath];
    NSMutableDictionary* env = [NSProcessInfo.processInfo.environment mutableCopy];
    env[@"BM_LDRAW_DIR"] = [NSString stringWithUTF8String:session->ldraw.c_str()];
    task.environment = env;
    NSMutableArray<NSString*>* fullArgs = [NSMutableArray arrayWithObject:[NSString stringWithUTF8String:designer.c_str()]];
    [fullArgs addObjectsFromArray:args];
    [fullArgs addObject:@"--out"];
    [fullArgs addObject:[NSString stringWithUTF8String:outSpecCopy.c_str()]];
    task.arguments = fullArgs;

    NSPipe* outPipe = [NSPipe pipe];
    NSPipe* errPipe = [NSPipe pipe];
    task.standardOutput = outPipe;
    task.standardError = errPipe;
    NSError* launchErr = nil;
    bool ok = false;
    std::string aiTitle;
    std::string aiErr;
    bm::gen::car8::CarSpec designed;
    if ([task launchAndReturnError:&launchErr]) {
      NSData* data = [outPipe.fileHandleForReading readDataToEndOfFile];
      NSData* errData = [errPipe.fileHandleForReading readDataToEndOfFile];
      [task waitUntilExit];
      if (task.terminationStatus == 0 && std::filesystem::exists(outSpecCopy, ec)) {
        try {
          std::ifstream in(outSpecCopy);
          std::stringstream ss;
          ss << in.rdbuf();
          designed = bm::gen::car8::CarSpec::fromJson(ss.str());
          ok = true;
          if (data.length > 0) {
            std::string raw(static_cast<const char*>(data.bytes), data.length);
            auto j = nlohmann::json::parse(raw, nullptr, false);
            if (!j.is_discarded() && j.contains("best") && j["best"].contains("title")) {
              aiTitle = j["best"]["title"].get<std::string>();
            }
          }
        } catch (const std::exception& e) {
          aiErr = e.what();
        }
      } else {
        if (errData.length > 0) {
          aiErr.assign(static_cast<const char*>(errData.bytes), std::min<size_t>(errData.length, 160));
        } else {
          aiErr = "AI designer exited with error";
        }
      }
    } else {
      aiErr = launchErr ? launchErr.localizedDescription.UTF8String : "Could not launch ai_designer.py";
    }

    auto sharedSpec = std::make_shared<bm::gen::car8::CarSpec>(std::move(designed));
    dispatch_async(dispatch_get_main_queue(), ^{
      GarageDelegate* me = weakSelf;
      if (!me) return;
      if (!ok) {
        [me->_panel setAiBusy:NO status:[NSString stringWithFormat:@"✗ %s", aiErr.c_str()]];
        [me->_viewport updateHudStatus:@"Neural AI Design Failed" verified:NO];
        return;
      }
      const bool refit = (sharedSpec->chassis != session->spec.chassis);
      NSString* msg = aiTitle.empty()
                          ? doneFallback
                          : [NSString stringWithFormat:@"✓ %s", aiTitle.c_str()];
      [me->_panel setAiBusy:NO status:msg];
      [me->_panel syncToSpec:*sharedSpec];
      [me garageSpecChanged:*sharedSpec refitCamera:refit];
    });
  });
}

- (void)garageAiDesignRequested:(const std::string&)prompt dream:(BOOL)dream {
  if (prompt.empty()) return;
  const auto outSpec = std::filesystem::temp_directory_path() / "bmcar_ai_designed.car8.json";
  NSMutableArray<NSString*>* args = [NSMutableArray arrayWithObjects:
      [NSString stringWithUTF8String:prompt.c_str()],
      @"--mode", @"auto",
      nil];
  if (dream) [args addObject:@"--dream"];
  [self runAiDesignerWithArgs:args
                      outSpec:outSpec
                  busyMessage:(dream ? @"🧠 Neural Dream dreaming & verifying…" : @"✨ CarForge-Net designing…")
                 doneFallback:@"✓ Neural Blueprint Ready"];
}

- (void)garagePhotoToCarRequested:(BOOL)dream {
  NSOpenPanel* panel = [NSOpenPanel openPanel];
  panel.allowedContentTypes = @[UTTypeImage];
  panel.canChooseFiles = YES;
  panel.canChooseDirectories = NO;
  panel.prompt = @"Build LEGO Car";
  panel.message = @"Select ANY car photo, render, or sketch for CLIP Vision + CarForge-Net V4 Photo-to-LEGO-Car.";
  [panel beginSheetModalForWindow:_window completionHandler:^(NSModalResponse resp) {
    if (resp != NSModalResponseOK || !panel.URL) return;
    NSString* imgPath = panel.URL.path;
    const auto outSpec = std::filesystem::temp_directory_path() / "bmcar_photo_car.car8.json";
    NSMutableArray<NSString*>* args = [NSMutableArray arrayWithObjects:
        @"--mode", @"neural",
        @"--image", imgPath,
        nil];
    if (dream) [args addObject:@"--dream"];
    [self runAiDesignerWithArgs:args
                        outSpec:outSpec
                    busyMessage:@"📷 CLIP Vision + CarForge-Net building from photo…"
                   doneFallback:@"✓ Photo-to-Car Ready"];
  }];
}

- (void)photoToCarFromMenu:(id)sender {
  (void)sender;
  [self garagePhotoToCarRequested:YES];
}

- (void)garageReloadRecipesRequested {
  _session->discovered = bmcar::discoverCustomRecipes(_session->modulesDir);
  [_panel reloadDiscoveredRecipes:&_session->discovered];
  [_panel syncToSpec:_session->spec];
  [_viewport updateHudStatus:@"↻ Reloaded .car8 Modules & Add-Ons" verified:YES];
}

- (void)synthesizeAnyFromMenu:(id)sender {
  (void)sender;
  [self garageSynthesizeRequested:"any"];
}

- (void)garagePlayBuildRequested {
  if (_session->planned) {
    [_viewport togglePlay];
    return;
  }
  const uint64_t gen = _generation.load();
  if (_session->planCancel) _session->planCancel->cancel();
  auto token = std::make_shared<bm::CancelToken>();
  _session->planCancel = token;
  [_panel setPlayButtonTitle:@"Planning Build Order…" enabled:NO];
  bmcar::Session* session = _session.get();
  auto modelCopy = std::make_shared<bm::Model>(*session->model);
  __weak GarageDelegate* weakSelf = self;
  dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
    std::optional<bmtools::Planned> planned;
    try {
      bm::plan::Options opt;
      opt.cancel = token.get();
      opt.order = bm::plan::Order::Reverse;
      bm::plan::Style style;
      style.shape = bm::plan::FlightShape::Auto;
      planned = bmtools::planModel(*modelCopy, session->env->library, *session->full, session->ldraw, opt, style);
    } catch (...) {
    }
    auto sharedPlan = std::make_shared<std::optional<bmtools::Planned>>(std::move(planned));
    dispatch_async(dispatch_get_main_queue(), ^{
      GarageDelegate* me = weakSelf;
      if (!me || me->_generation.load() != gen) return;
      if (!sharedPlan->has_value()) {
        [me->_panel setPlayButtonTitle:@"▶  Play Brick-by-Brick Build" enabled:YES];
        return;
      }
      session->planned = std::move(*sharedPlan);
      [me->_panel setPlayButtonTitle:@"⏯  Play / Pause Build" enabled:YES];
      [me->_viewport planReady:YES];
    });
  });
}

- (void)garageSaveBlueprintRequested {
  NSSavePanel* panel = [NSSavePanel savePanel];
  panel.allowedContentTypes = @[UTTypeJSON];
  panel.nameFieldStringValue = [NSString stringWithFormat:@"%s_%s.car8.json",
                                                          _session->spec.front.c_str(),
                                                          _session->spec.rear.c_str()];
  [panel beginSheetModalForWindow:_window completionHandler:^(NSModalResponse resp) {
    if (resp != NSModalResponseOK || !panel.URL) return;
    std::ofstream out(panel.URL.fileSystemRepresentation);
    out << self->_session->spec.toJson() << "\n";
  }];
}

- (void)garageLoadBlueprintRequested {
  NSOpenPanel* panel = [NSOpenPanel openPanel];
  panel.allowedContentTypes = @[UTTypeJSON];
  panel.canChooseFiles = YES;
  panel.canChooseDirectories = NO;
  [panel beginSheetModalForWindow:_window completionHandler:^(NSModalResponse resp) {
    if (resp != NSModalResponseOK || !panel.URL) return;
    try {
      std::ifstream in(panel.URL.fileSystemRepresentation);
      std::stringstream ss;
      ss << in.rdbuf();
      bm::gen::car8::CarSpec loaded = bm::gen::car8::CarSpec::fromJson(ss.str());
      const bool refit = (loaded.chassis != self->_session->spec.chassis);
      [self->_panel syncToSpec:loaded];
      [self garageSpecChanged:loaded refitCamera:refit];
    } catch (const std::exception& e) {
      NSString* err = [NSString stringWithUTF8String:e.what()] ?: @"Invalid blueprint JSON";
      [self->_panel updateReportFromSession:*self->_session buildError:err];
    }
  }];
}

- (void)garageScanCorpusRequested {
  NSOpenPanel* panel = [NSOpenPanel openPanel];
  panel.canChooseFiles = NO;
  panel.canChooseDirectories = YES;
  panel.prompt = @"Extract CarDNA";
  panel.message = @"Select a folder of LEGO .io / .ldr / .mpd cars (e.g. BrickMotion-Data/MOC/cars8) to extract CarDNA V3 + palettes.";
  [panel beginSheetModalForWindow:_window completionHandler:^(NSModalResponse resp) {
    if (resp != NSModalResponseOK || !panel.URL) return;
    NSString* dirPath = panel.URL.path;
    bmcar::Session* session = self->_session.get();
    const std::filesystem::path repo = session->env->repo;
    const std::filesystem::path pyBin = repo / "python" / ".venv" / "bin" / "python";
    const std::filesystem::path extractor = repo / "python" / "car8" / "dna_extractor.py";
    const std::filesystem::path outDna = session->dnaIndexPath;
    const std::filesystem::path outPal = session->corpusPalettesPath;
    const std::filesystem::path outMd = repo / "docs" / "diagnostics" / "car8" / "corpus-dna-v3.md";
    [self->_panel setAiBusy:YES status:@"🧬 Extracting CarDNA from folder…"];
    [self->_viewport updateHudStatus:@"🧬 Scanning cars8 corpus for CarDNA…" verified:YES];

    __weak GarageDelegate* weakSelf = self;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSTask* task = [NSTask new];
      std::error_code ec;
      NSString* execPath = std::filesystem::exists(pyBin, ec)
                               ? [NSString stringWithUTF8String:pyBin.c_str()]
                               : @"/usr/bin/python3";
      task.executableURL = [NSURL fileURLWithPath:execPath];
      task.arguments = @[
        [NSString stringWithUTF8String:extractor.c_str()],
        dirPath,
        @"--out-dna", [NSString stringWithUTF8String:outDna.c_str()],
        @"--out-palettes", [NSString stringWithUTF8String:outPal.c_str()],
        @"--out-md", [NSString stringWithUTF8String:outMd.c_str()],
      ];
      NSError* launchErr = nil;
      if ([task launchAndReturnError:&launchErr]) {
        [task waitUntilExit];
      }
      auto reloadedPal = bmcar::loadCorpusPalettes(outPal);
      auto reloadedDna = bmcar::loadDnaIndex(outDna);
      dispatch_async(dispatch_get_main_queue(), ^{
        GarageDelegate* me = weakSelf;
        if (!me) return;
        session->corpusPalettes = std::move(reloadedPal);
        session->dnaVehicles = std::move(reloadedDna);
        [me->_panel reloadCorpusPalettes:&session->corpusPalettes];
        [me->_panel reloadDnaVehicles:&session->dnaVehicles];
        NSString* summary = [NSString stringWithFormat:@"✓ Indexed %zu CarDNA · %zu palettes",
                                                       session->dnaVehicles.size(),
                                                       session->corpusPalettes.size()];
        [me->_panel setAiBusy:NO status:summary];
        [me->_viewport updateHudStatus:summary verified:YES];
      });
    });
  }];
}

- (void)garageExportMpdRequested {
  NSSavePanel* panel = [NSSavePanel savePanel];
  panel.nameFieldStringValue = [NSString stringWithFormat:@"%s_%s.mpd",
                                                          _session->spec.front.c_str(),
                                                          _session->spec.rear.c_str()];
  [panel beginSheetModalForWindow:_window completionHandler:^(NSModalResponse resp) {
    if (resp != NSModalResponseOK || !panel.URL) return;
    std::ofstream out(panel.URL.fileSystemRepresentation);
    out << self->_session->mpd;
  }];
}

- (void)garageExportBrickLinkRequested {
  NSSavePanel* panel = [NSSavePanel savePanel];
  panel.nameFieldStringValue = @"brickmotion_car_wanted_list.xml";
  [panel beginSheetModalForWindow:_window completionHandler:^(NSModalResponse resp) {
    if (resp != NSModalResponseOK || !panel.URL) return;
    std::ofstream out(panel.URL.fileSystemRepresentation);
    out << self->_session->brickLinkXml;
  }];
}

- (void)garageExportPngRequested {
  NSSavePanel* panel = [NSSavePanel savePanel];
  panel.allowedContentTypes = @[UTTypePNG];
  panel.nameFieldStringValue = @"brickmotion_car_studio.png";
  [panel beginSheetModalForWindow:_window completionHandler:^(NSModalResponse resp) {
    if (resp != NSModalResponseOK || !panel.URL) return;
    [self->_viewport renderStudioPngTo:panel.URL width:1920 height:1080];
  }];
}

- (void)toggleCutawayFromMenu:(id)sender {
  (void)sender;
  if (!_session) return;
  [_viewport setInteriorCutaway:!_session->interiorCutaway];
}

- (void)makeMenu {
  NSMenu* bar = [NSMenu new];
  NSMenuItem* appItem = [NSMenuItem new];
  [bar addItem:appItem];
  NSMenu* app = [NSMenu new];
  [app addItemWithTitle:@"Quit bmcar" action:@selector(terminate:) keyEquivalent:@"q"];
  appItem.submenu = app;

  NSMenuItem* fileItem = [NSMenuItem new];
  [bar addItem:fileItem];
  NSMenu* fileMenu = [[NSMenu alloc] initWithTitle:@"File"];
  [fileMenu addItemWithTitle:@"Synthesize Random Vehicle" action:@selector(synthesizeAnyFromMenu:) keyEquivalent:@"r"];
  NSMenuItem* photoItem = [fileMenu addItemWithTitle:@"Photo → LEGO Car (CLIP Vision)…" action:@selector(photoToCarFromMenu:) keyEquivalent:@"P"];
  photoItem.keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagShift;
  [fileMenu addItem:[NSMenuItem separatorItem]];
  [fileMenu addItemWithTitle:@"Open Blueprint (.car8.json)…" action:@selector(garageLoadBlueprintRequested) keyEquivalent:@"o"];
  NSMenuItem* saveBp = [fileMenu addItemWithTitle:@"Save Blueprint (.car8.json)…" action:@selector(garageSaveBlueprintRequested) keyEquivalent:@"S"];
  saveBp.keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagShift;
  [fileMenu addItemWithTitle:@"Scan cars8 Folder for CarDNA + Palettes…" action:@selector(garageScanCorpusRequested) keyEquivalent:@"i"];
  [fileMenu addItemWithTitle:@"Reload Custom .car8 Recipes" action:@selector(garageReloadRecipesRequested) keyEquivalent:@"l"];
  [fileMenu addItem:[NSMenuItem separatorItem]];
  [fileMenu addItemWithTitle:@"Export Studio .mpd…" action:@selector(garageExportMpdRequested) keyEquivalent:@"s"];
  [fileMenu addItemWithTitle:@"Export BrickLink .xml…" action:@selector(garageExportBrickLinkRequested) keyEquivalent:@"b"];
  [fileMenu addItemWithTitle:@"Save Studio PNG…" action:@selector(garageExportPngRequested) keyEquivalent:@"p"];
  fileItem.submenu = fileMenu;

  NSMenuItem* editItem = [NSMenuItem new];
  [bar addItem:editItem];
  NSMenu* editMenu = [[NSMenu alloc] initWithTitle:@"Edit"];
  [editMenu addItemWithTitle:@"Undo Vehicle Change" action:@selector(garageUndoRequested) keyEquivalent:@"z"];
  NSMenuItem* redoItem = [editMenu addItemWithTitle:@"Redo Vehicle Change" action:@selector(garageRedoRequested) keyEquivalent:@"Z"];
  redoItem.keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagShift;
  [editMenu addItem:[NSMenuItem separatorItem]];
  [editMenu addItemWithTitle:@"Cut" action:@selector(cut:) keyEquivalent:@"x"];
  [editMenu addItemWithTitle:@"Copy" action:@selector(copy:) keyEquivalent:@"c"];
  [editMenu addItemWithTitle:@"Paste" action:@selector(paste:) keyEquivalent:@"v"];
  [editMenu addItemWithTitle:@"Select All" action:@selector(selectAll:) keyEquivalent:@"a"];
  editItem.submenu = editMenu;

  NSMenuItem* viewItem = [NSMenuItem new];
  [bar addItem:viewItem];
  NSMenu* view = [[NSMenu alloc] initWithTitle:@"View"];
  [view addItemWithTitle:@"Toggle Interior Cutaway" action:@selector(toggleCutawayFromMenu:) keyEquivalent:@"k"];
  NSMenuItem* full = [view addItemWithTitle:@"Enter Full Screen" action:@selector(toggleFullScreen:) keyEquivalent:@"f"];
  full.keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagControl;
  viewItem.submenu = view;
  NSApp.mainMenu = bar;
}

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication*)app {
  (void)app;
  return YES;
}

- (void)windowWillClose:(NSNotification*)note {
  (void)note;
  [self shutDown];
}

- (void)applicationWillTerminate:(NSNotification*)note {
  (void)note;
  [self shutDown];
}

- (void)shutDown {
  if (!_session) return;
  ++_generation;
  [_viewport stop];
  if (_session->planCancel) _session->planCancel->cancel();
  dispatch_sync(_buildQueue, ^{});
}

@end
