#import "GaragePanel.h"

#include <algorithm>
#include <cctype>
#include <string>
#include <vector>

namespace {
constexpr CGFloat kPanelWidth = 376;
constexpr CGFloat kInset = 12;

struct NamedOpt {
  const char* id;
  const char* label;
};

struct LegoSwatch {
  int code;
  const char* name;
  CGFloat r, g, b;
};

// Accurate LDraw sRGB colours for clickable visual LEGO Paint Shop swatches!
const LegoSwatch kSwatches[] = {
    {4, "Rosso Red", 0.79, 0.10, 0.04},
    {320, "Dark Crimson", 0.45, 0.05, 0.09},
    {25, "Papaya Orange", 0.96, 0.50, 0.08},
    {14, "Modena Yellow", 0.96, 0.80, 0.14},
    {27, "Acid Lime", 0.65, 0.79, 0.15},
    {288, "British Green", 0.09, 0.28, 0.17},
    {323, "Gulf Aqua", 0.65, 0.82, 0.89},
    {1, "Bayside Blue", 0.00, 0.34, 0.66},
    {272, "Midnight Navy", 0.05, 0.20, 0.42},
    {15, "Rally White", 0.96, 0.96, 0.96},
    {71, "Silver LBG", 0.63, 0.65, 0.66},
    {179, "Flat Silver", 0.54, 0.57, 0.60},
    {72, "Stealth DBG", 0.38, 0.41, 0.43},
    {0, "Obsidian Black", 0.10, 0.11, 0.12},
    {19, "Overland Tan", 0.88, 0.80, 0.60},
    {70, "Leather Brown", 0.35, 0.16, 0.09},
};

const NamedOpt kPresets[] = {
    {"big_cossie", "★ 16W Icons: The Big Cossie (Sierra RS500)"},
    {"icons_e30", "★ 16W Icons: BMW E30 3-Series Sport Sedan"},
    {"icons_wagon", "★ 16W Icons: Timeless Touring Estate Wagon"},
    {"icons_foxbody", "★ 16W Icons: Fox-Body Mustang GT"},
    {"icons_911_rs", "★ 16W Icons: Racing Eleven Porsche 911 RS"},
    {"icons_spear", "★ 16W Icons: The Spear Muscle Fastback"},
    {"supercar", "Italian V12 Supercar (SNOT Scoop)"},
    {"gt_coupe", "V8 GT Muscle Coupe (SNOT Cove)"},
    {"jdm", "JDM Pop-Up Street Coupe (RHD)"},
    {"rally", "Group B Turbo Rally Hatch"},
    {"hypercar", "Open-Cockpit Track Speedster"},
    {"classic_muscle", "1970s Classic Muscle + Blower"},
    {"wedge_gt", "1980s Retro Wedge Supercar"},
    {"wagon", "Performance Touring Wagon"},
    {"police", "Police Pursuit Interceptor"},
    {"lmp_lemans", "Le Mans LMP1 Endurance Hypercar"},
    {"cyber_interceptor", "Cyber Interceptor / Batmobile"},
    {"formula_f1", "Formula 1 Open-Wheel Racer"},
    {"hotrod", "1932 Pro-Street Drag Hot Rod"},
    {"top_fuel", "NHRA Top-Fuel Nitro Dragster"},
    {"offroad", "Lifted 4×4 Overland Pickup"},
    {"camper_4x4", "4×4 Expedition Overland Camper"},
    {"truck_6x6", "6×6 Tactical Expedition Truck"},
    {"cyber_truck", "Origami Stainless Cybertruck"},
    {"hover_spinner", "Anti-Gravity Hover-Spinner (0 Wheels!)"},
    {"baja_buggy", "Dakar Open-Wheel Trophy Buggy"},
    {"semi_rig", "6×6 Cab-Over Semi-Truck Rig"},
};

const NamedOpt kThemes[] = {
    {"any", "Any Vehicle (All 8 Chassis)"},
    {"icons", "★ 16-Wide Icons Collector Scale (1:13)"},
    {"concept", "Crazy Concepts (Hover · Cyber · Nitro)"},
    {"street", "Street & Exotic Coupes"},
    {"race", "Track, Le Mans & Formula"},
    {"rally", "Group B Rally Stage"},
    {"classic", "Classic Muscle & Hot Rod"},
    {"pursuit", "Police & NYC Taxi Fleet"},
    {"utility", "4×4, 6×6, Baja & Semi Rigs"},
    {"formula", "Formula 1 Grid Livery"},
};

const NamedOpt kChassis[] = {
    {"icons_16w", "★ Icons 16-Wide Collector Scale (1:13)"},
    {"speed_champ", "Speed Champions 8-Wide (1,000 Combos)"},
    {"parametric", "Parametric Custom (Hover · Tracks · 8×8)"},
    {"offroad_4x4", "Off-Road 4×4 Ladder Frame"},
    {"offroad_6x6", "Off-Road 6×6 Triple-Axle"},
    {"formula_f1", "Formula 1 Open-Wheel Monocoque"},
    {"hotrod_drag", "Hot Rod Staggered Drag Frame"},
    {"dragster_rail", "NHRA Top-Fuel 320-LDU Rail"},
};

const NamedOpt kIconsFronts[] = {
    {"icons_cossie_front", "Sierra RS500 Cosworth (Louvers + Intercooler)"},
    {"icons_e30_front", "BMW E30 Twin-Kidney + Quad Lamps"},
    {"icons_muscle_front", "Muscle / Fox-Body Slat Grille"},
    {"icons_porsche_front", "Porsche 911 Frog-Eye Sloped Frunk"},
};

const NamedOpt kIconsCabins[] = {
    {"icons_cossie_cabin", "Cosworth 2+2 Pinstripe + Racing Buckets"},
    {"icons_sedan_cabin", "4-Door Classic Sport Sedan (E30)"},
    {"icons_fastback_cabin", "Swept Fastback Coupe + Roll-Bar"},
};

const NamedOpt kIconsRears[] = {
    {"icons_cossie_rear", "RS500 Hatchback + Bi-Plane Whale-Tail"},
    {"icons_coupe_rear", "Classic 3-Box Coupe Trunk (E30 / Fox)"},
    {"icons_wagon_rear", "Timeless Estate Touring Wagon Roof"},
    {"icons_porsche_rear", "Porsche 911 Louvered Deck + Ducktail"},
};

const NamedOpt kScFronts[] = {
    {"supercar_front", "Italian Supercar Wedge"},
    {"gt_front", "V8 GT Upright Grille"},
    {"jdm_front", "JDM Pop-Up Headlights"},
    {"rally_front", "Group B 6-Lamp Rally"},
    {"hypercar_front", "Hypercar F1 S-Duct"},
    {"muscle_front", "1970s Chrome Muscle Grille"},
    {"wedge_front", "1980s Flush Wedge Nose"},
    {"wagon_front", "Performance Estate Grille"},
    {"lemans_front", "Le Mans Vertical-LED Prototype"},
    {"cyber_front", "Cyber Batmobile Armored Nose"},
};

const NamedOpt kScCabins[] = {
    {"supercar_cabin", "Supercar Curved SNOT Boomerang"},
    {"gt_cabin", "GT Fastback Curved SNOT Cove"},
    {"jdm_cabin", "JDM Sloped Coupe"},
    {"rally_cabin", "Group B Rally + Roof Scoop"},
    {"hypercar_cabin", "Open-Cockpit SNOT Speedster"},
    {"muscle_cabin", "Classic Muscle Chrome Trim"},
    {"wedge_cabin", "80s Testarossa Side Strakes"},
    {"wagon_cabin", "Touring Estate Greenhouse"},
    {"lemans_cabin", "Le Mans Curved Venturi Sidepods"},
    {"cyber_cabin", "Cyber Armored SNOT Turbine"},
};

const NamedOpt kScRears[] = {
    {"supercar_rear", "V12 Engine Bay + Quad Exhaust"},
    {"gt_rear", "GT Louvered Fastback"},
    {"jdm_rear", "90s JDM Light Bar + Cannons"},
    {"rally_rear", "Group B Hatchback + Mudflaps"},
    {"hypercar_rear", "Speedster Humps + LED Blade"},
    {"muscle_rear", "Muscle Tunnel Fastback"},
    {"wedge_rear", "80s Countach Louvered Tail"},
    {"wagon_rear", "Full Glass Touring Estate Tail"},
    {"lemans_rear", "Le Mans Shark-Fin Prototype Tail"},
    {"cyber_rear", "Cyber Twin Bat-Fins + Jet Nozzle"},
};

const NamedOpt kLadderFronts[] = {
    {"offroad_front", "4×4 Winch Bullbar & Grille"},
    {"cybertruck_front", "Cybertruck Full-Width LED Nose"},
    {"rig_front", "Semi-Rig Flat Chrome COE Grille"},
    {"hover_front", "Hover-Spinner Dual Pontoons"},
    {"baja_front", "Baja Open-Wheel Bash Nose"},
};

const NamedOpt kLadderCabins[] = {
    {"offroad_cabin", "4×4 Cab & Expedition Rack"},
    {"cybertruck_cabin", "Cybertruck Origami Apex Cab"},
    {"rig_cabin", "Semi Sleeper Cab + Smokestacks"},
    {"hover_cabin", "Hover-Spinner Holo Cockpit"},
    {"baja_cabin", "Baja Open Tubular Roll-Cage"},
};

const NamedOpt kLadder4x4Rears[] = {
    {"offroad_rear", "Pickup Bed & Chase Rollbar"},
    {"camper_rear", "Pop-Top Solar Overland Camper"},
    {"cybertruck_rear", "Cybertruck Armored Vault Tail"},
    {"hover_rear", "Hover-Spinner Plasma Thrusters"},
    {"baja_rear", "Baja Mid-Engine Radiator Cage"},
};

const NamedOpt kLadder6x6Rears[] = {
    {"truck6x6_rear", "Extended 6×6 Tandem Bed & Floodlights"},
    {"rig_rear", "6×6 Semi Fifth-Wheel & Saddle Tanks"},
};

const NamedOpt kF1Fronts[] = {{"f1_front", "F1 Multi-Plane Front Wing & Nose"}};
const NamedOpt kF1Cabins[] = {{"f1_cabin", "F1 Survival Cell, Sidepods & T-Cam"}};
const NamedOpt kF1Rears[] = {{"f1_rear", "F1 Coke-Bottle Cover & DRS Wing"}};
const NamedOpt kHotrodFronts[] = {{"hotrod_front", "1932 Chrome Radiator & Exposed V8"}};
const NamedOpt kHotrodCabins[] = {{"hotrod_cabin", "Chopped Deuce Coupe & Lake Pipes"}};
const NamedOpt kHotrodRears[] = {{"hotrod_rear", "Bobtail Trunk & Twin Drag Pipes"}};
const NamedOpt kDragsterFronts[] = {{"dragster_front", "Top-Fuel Tapered Needle Nose"}};
const NamedOpt kDragsterCabins[] = {{"dragster_cabin", "11,000-HP Nitro Hemi V8 & Roll-Cage"}};
const NamedOpt kDragsterRears[] = {{"dragster_rear", "Top-Fuel Wing, Chute & Wheelie Bar"}};

const NamedOpt kParamWheelbases[] = {
    {"8", "8 Studs (160 LDU · Compact)"},
    {"10", "10 Studs (200 LDU · Standard)"},
    {"12", "12 Studs (240 LDU · Long)"},
    {"14", "14 Studs (280 LDU · Stretch)"},
    {"16", "16 Studs (320 LDU · Limo)"},
};

const NamedOpt kParamLifts[] = {
    {"0", "0 Plates (Street / Low Hover)"},
    {"1", "+1 Plate (Baja / Rally Lift)"},
    {"2", "+2 Plates (Lifted 4×4 Crawler)"},
    {"3", "+3 Plates (Extreme Monster)"},
};

const NamedOpt kParamAxles[] = {
    {"2", "2 Axles (4×4 / Standard)"},
    {"3", "3 Axles (6×6 Tandem)"},
    {"4", "4 Axles (8×8 Heavy Crawler)"},
};

const NamedOpt kParamWheelStyles[] = {
    {"icons_bbs", "Icons 28-Spoke BBS Mesh (37195 + 44309)"},
    {"icons_sport", "Icons 6-Dual-Spoke Sport Alloy (56145)"},
    {"offroad", "Off-Road Mud-Terrain (92402)"},
    {"hover", "Zero-Wheel Hover Pods (Anti-Grav!)"},
    {"tracked", "Continuous Snowcat / Tank Tracks!"},
    {"quad_tracks", "4-Pod Quad-Track Desert Crawler!"},
    {"slick", "VR Wide Racing Slicks (58090)"},
    {"street", "Street Low-Profile Alloys (18977)"},
    {"staggered", "Staggered Drag (18977 F / 58090 R)"},
};

const NamedOpt kWings[] = {
    {"whaletail", "RS500 Bi-Plane Whale-Tail Wing"},
    {"gt", "GT Motorsport Wing"},
    {"ducktail", "Ducktail Lip Spoiler"},
    {"rally", "Group B Box Rally Wing"},
    {"none", "Clean Deck (No Wing)"},
};

const NamedOpt kHoodMods[] = {
    {"stock", "Stock Hood"},
    {"blower", "Chrome V8 Supercharger Blower"},
    {"scoops", "Twin Ram-Air Hood Scoops"},
    {"twin_turbo", "Exposed Twin-Turbo + Intercooler"},
};

const NamedOpt kRoofMods[] = {
    {"none", "Clean Roof (None)"},
    {"police", "Police Pursuit Lightbar"},
    {"taxi", "NYC Illuminated TAXI Sign"},
    {"rack", "Expedition Cargo Crossbar"},
    {"scifi_array", "Sci-Fi Flux / Cyber Radar Array"},
    {"baja_lights", "Dakar Quad-Pod Baja Lightbar"},
};

const NamedOpt kGlassTints[] = {
    {"smoke", "Smoke Trans-Black (40)"},
    {"clear", "Crystal Trans-Clear (47)"},
    {"blue", "Ice Trans-Light-Blue (41)"},
    {"amber", "Racing Trans-Yellow (46)"},
};

const NamedOpt kHeadLenses[] = {
    {"47", "Crystal Clear (47)"},
    {"46", "GT3 Racing Yellow (46)"},
    {"41", "Cyber Plasma Blue (41)"},
    {"57", "Sinister Amber Glow (57)"},
    {"36", "Crimson Demon Red (36)"},
};

const NamedOpt kTailLenses[] = {
    {"36", "Ruby Tail Red (36)"},
    {"57", "Jet Afterburner Orange (57)"},
    {"41", "Ion Plasma Blue (41)"},
    {"42", "Toxic Neon Green (42)"},
};

const NamedOpt kWheels[] = {
    {"18978a", "5-Spoke Sport (18978a)"},
    {"18978b", "10-Angled Aero (18978b)"},
    {"18979a", "7 Y-Spoke GT (18979a)"},
    {"18979b", "10-Spoke Rally (18979b)"},
    {"29117a", "5-Wide Deep (29117a)"},
    {"29117b", "5-Split Drift (29117b)"},
};

const NamedOpt kLiveries[] = {
    {"solid", "Solid Body Paint"},
    {"stripe", "Center Racing Stripes"},
    {"two_tone", "Two-Tone Contrast"},
};

const NamedOpt kDrives[] = {
    {"lhd", "Left-Hand Drive (LHD)"},
    {"rhd", "Right-Hand Drive (RHD)"},
};

const NamedOpt kPalettes[] = {
    {"rosso", "Rosso Corsa (Red)"},
    {"giallo", "Giallo Modena (Yellow)"},
    {"midnight", "Midnight Blue & White"},
    {"british_green", "British Racing Green"},
    {"rally_white", "Group B Rally White"},
    {"stealth", "Stealth Dark Grey"},
    {"papaya", "McLaren Papaya Orange"},
    {"bayside", "JDM Bayside Blue"},
    {"overland", "Overland Desert Tan"},
    {"crimson", "Dark Red Crimson"},
    {"gulf", "Gulf Racing Blue & Orange"},
    {"police", "Police Black & White"},
    {"taxi", "NYC Yellow Cab"},
    {"martini", "Martini Motorsport White"},
    {"acid_lime", "Acid Lime Exotic"},
    {"silver_arrow", "Silver Arrow Metallic"},
    {"hot_rod", "Obsidian Black & Red"},
    {"team_f1", "Formula 1 Navy / Red / Gold"},
};

template <size_t N>
void populatePopup(NSPopUpButton* p, const NamedOpt (&opts)[N]) {
  [p removeAllItems];
  for (size_t i = 0; i < N; i++) {
    [p addItemWithTitle:[NSString stringWithUTF8String:opts[i].label]];
    p.lastItem.representedObject = [NSString stringWithUTF8String:opts[i].id];
  }
}

void appendDiscovered(NSPopUpButton* p, const std::vector<std::string>& extra) {
  if (extra.empty()) return;
  [p.menu addItem:[NSMenuItem separatorItem]];
  for (const auto& id : extra) {
    [p addItemWithTitle:[NSString stringWithFormat:@"★ %s", id.c_str()]];
    p.lastItem.representedObject = [NSString stringWithUTF8String:id.c_str()];
  }
}

void selectById(NSPopUpButton* p, const std::string& id) {
  NSString* target = [NSString stringWithUTF8String:id.c_str()];
  for (NSMenuItem* item in p.itemArray) {
    if ([item.representedObject isKindOfClass:[NSString class]] && [item.representedObject isEqualToString:target]) {
      [p selectItem:item];
      return;
    }
  }
  if (p.numberOfItems > 0) [p selectItemAtIndex:0];
}

std::string selectedId(NSPopUpButton* p) {
  id obj = p.selectedItem.representedObject;
  if ([obj isKindOfClass:[NSString class]]) return std::string([(NSString*)obj UTF8String]);
  return {};
}

std::string lowerStr(std::string s) {
  for (char& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
  return s;
}

}  // namespace

@interface BmCarFlippedView : NSView
@end
@implementation BmCarFlippedView
- (BOOL)isFlipped { return YES; }
@end

@implementation GaragePanel {
  __weak GarageViewport* _viewport;
  __weak id<GaragePanelDelegate> _delegate;
  const std::vector<bmcar::NamedPalette>* _corpusPalettes;
  const std::vector<bmcar::DnaSummary>* _dnaVehicles;
  const bmcar::DiscoveredRecipes* _discovered;
  bm::gen::car8::CarSpec _spec;
  BOOL _syncing;

  // Persistent Header & Tab Switcher
  NSSegmentedControl* _tabCtrl;
  NSButton* _undoBtn;
  NSButton* _redoBtn;
  NSButton* _cutawayQuickBtn;
  NSView* _tabContainer;
  NSArray<NSView*>* _tabPages;

  // Tab 0: AI & DNA
  NSTextField* _aiPromptField;
  NSButton* _aiGoBtn;
  NSButton* _aiPhotoBtn;
  NSSwitch* _dreamSw;
  NSTextField* _aiStatusLbl;
  NSTextField* _dnaFilterField;
  NSPopUpButton* _dnaPop;
  NSPopUpButton* _donorAPop;
  NSPopUpButton* _donorBPop;
  NSSlider* _blendSlider;
  NSTextField* _blendLbl;
  NSPopUpButton* _themePop;

  // Tab 1: Chassis & Presets
  NSPopUpButton* _presetPop;
  NSPopUpButton* _chassisPop;
  NSPopUpButton* _wheelStylePop;
  NSPopUpButton* _wbPop;
  NSPopUpButton* _liftPop;
  NSPopUpButton* _axlesPop;
  NSPopUpButton* _wheelPop;
  NSPopUpButton* _drivePop;

  // Tab 2: Sculpt & Tuning
  NSPopUpButton* _frontPop;
  NSPopUpButton* _cabinPop;
  NSPopUpButton* _rearPop;
  NSPopUpButton* _wingPop;
  NSPopUpButton* _hoodPop;
  NSPopUpButton* _roofPop;
  NSPopUpButton* _glassPop;
  NSPopUpButton* _headLensPop;
  NSPopUpButton* _tailLensPop;

  // Tab 3: Visual LEGO Paint Shop
  NSPopUpButton* _palettePop;
  NSPopUpButton* _liveryPop;
  NSSegmentedControl* _paintSlotCtrl;
  NSTextField* _activeColourLbl;
  NSMutableArray<NSButton*>* _swatchBtns;
  NSSwitch* _strictColours;

  // Tab 4: Inspect, Explode & Live Blueprint Editor
  NSSlider* _explodeSlider;
  NSTextField* _explodeLbl;
  NSSwitch* _cutawaySw;
  NSSwitch* _turntableSw;
  NSSwitch* _rtptSw;
  NSSwitch* _glassSw;
  NSButton* _playBtn;
  NSTextView* _codeView;

  // Persistent Bottom Physical & Craftsmanship Gate Footer
  NSTextField* _gateBadge;
  NSTextField* _gateDetails;
}

- (instancetype)initWithViewport:(GarageViewport*)viewport
                        delegate:(id<GaragePanelDelegate>)delegate
                  corpusPalettes:(const std::vector<bmcar::NamedPalette>*)corpusPalettes
                     dnaVehicles:(const std::vector<bmcar::DnaSummary>*)dnaVehicles
                      discovered:(const bmcar::DiscoveredRecipes*)discovered {
  self = [super initWithFrame:NSMakeRect(0, 0, kPanelWidth, 900)];
  if (!self) return nil;
  _viewport = viewport;
  _delegate = delegate;
  _corpusPalettes = corpusPalettes;
  _dnaVehicles = dnaVehicles;
  _discovered = discovered;
  _swatchBtns = [NSMutableArray new];

  self.material = NSVisualEffectMaterialSidebar;
  self.blendingMode = NSVisualEffectBlendingModeBehindWindow;
  self.state = NSVisualEffectStateFollowsWindowActiveState;
  self.translatesAutoresizingMaskIntoConstraints = NO;
  [self.widthAnchor constraintEqualToConstant:kPanelWidth].active = YES;

  [self buildStudioLayout];
  return self;
}

// ---- Layout Helpers ----

- (NSStackView*)makeTabStack {
  NSStackView* st = [NSStackView new];
  st.orientation = NSUserInterfaceLayoutOrientationVertical;
  st.alignment = NSLayoutAttributeLeading;
  st.spacing = 7.0;
  st.edgeInsets = NSEdgeInsetsMake(10, kInset, 12, kInset);
  st.translatesAutoresizingMaskIntoConstraints = NO;
  return st;
}

- (NSView*)wrapScrollable:(NSStackView*)stack {
  NSScrollView* scroll = [NSScrollView new];
  scroll.translatesAutoresizingMaskIntoConstraints = NO;
  scroll.drawsBackground = NO;
  scroll.hasVerticalScroller = YES;
  scroll.autohidesScrollers = YES;
  NSView* doc = [BmCarFlippedView new];
  doc.translatesAutoresizingMaskIntoConstraints = NO;
  [doc addSubview:stack];
  scroll.documentView = doc;
  [NSLayoutConstraint activateConstraints:@[
    [doc.topAnchor constraintEqualToAnchor:scroll.contentView.topAnchor],
    [doc.leadingAnchor constraintEqualToAnchor:scroll.contentView.leadingAnchor],
    [doc.widthAnchor constraintEqualToAnchor:scroll.contentView.widthAnchor],
    [stack.topAnchor constraintEqualToAnchor:doc.topAnchor],
    [stack.leadingAnchor constraintEqualToAnchor:doc.leadingAnchor],
    [stack.trailingAnchor constraintEqualToAnchor:doc.trailingAnchor],
    [stack.bottomAnchor constraintEqualToAnchor:doc.bottomAnchor],
  ]];
  return scroll;
}

- (void)addFull:(NSView*)v to:(NSStackView*)st {
  v.translatesAutoresizingMaskIntoConstraints = NO;
  [st addArrangedSubview:v];
  [v.widthAnchor constraintEqualToAnchor:st.widthAnchor constant:-2 * kInset].active = YES;
}

- (void)addSection:(NSString*)title to:(NSStackView*)st {
  if (st.arrangedSubviews.count > 0) {
    NSBox* sep = [NSBox new];
    sep.boxType = NSBoxSeparator;
    [st setCustomSpacing:10 afterView:st.arrangedSubviews.lastObject];
    [self addFull:sep to:st];
    [st setCustomSpacing:6 afterView:sep];
  }
  NSTextField* lbl = [NSTextField labelWithString:title.uppercaseString];
  lbl.font = [NSFont systemFontOfSize:10.5 weight:NSFontWeightBold];
  lbl.textColor = NSColor.secondaryLabelColor;
  [self addFull:lbl to:st];
}

- (NSPopUpButton*)addPopupRow:(NSString*)label action:(SEL)action to:(NSStackView*)st {
  NSStackView* row = [NSStackView new];
  row.orientation = NSUserInterfaceLayoutOrientationHorizontal;
  row.alignment = NSLayoutAttributeCenterY;
  row.spacing = 6;
  NSTextField* lbl = [NSTextField labelWithString:label];
  lbl.font = [NSFont systemFontOfSize:12];
  lbl.textColor = NSColor.labelColor;
  [lbl setContentHuggingPriority:NSLayoutPriorityDefaultHigh forOrientation:NSLayoutConstraintOrientationHorizontal];
  [lbl.widthAnchor constraintEqualToConstant:82].active = YES;

  NSPopUpButton* pop = [[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO];
  pop.controlSize = NSControlSizeSmall;
  pop.font = [NSFont systemFontOfSize:11.5];
  pop.target = self;
  pop.action = action;
  [pop setContentCompressionResistancePriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];

  [row addArrangedSubview:lbl];
  [row addArrangedSubview:pop];
  [self addFull:row to:st];
  return pop;
}

- (NSSwitch*)addSwitchRow:(NSString*)label action:(SEL)action on:(BOOL)on to:(NSStackView*)st {
  NSStackView* row = [NSStackView new];
  row.orientation = NSUserInterfaceLayoutOrientationHorizontal;
  row.alignment = NSLayoutAttributeCenterY;
  NSTextField* lbl = [NSTextField labelWithString:label];
  lbl.font = [NSFont systemFontOfSize:12];
  lbl.textColor = NSColor.labelColor;
  NSView* spacer = [NSView new];
  [spacer setContentHuggingPriority:1 forOrientation:NSLayoutConstraintOrientationHorizontal];
  NSSwitch* sw = [NSSwitch new];
  sw.controlSize = NSControlSizeSmall;
  sw.state = on ? NSControlStateValueOn : NSControlStateValueOff;
  sw.target = self;
  sw.action = action;
  [row addArrangedSubview:lbl];
  [row addArrangedSubview:spacer];
  [row addArrangedSubview:sw];
  [self addFull:row to:st];
  return sw;
}

// ---- Main Studio Layout ----

- (void)buildStudioLayout {
  // 1. Top Studio Header + Quick Actions Bar
  NSStackView* header = [NSStackView new];
  header.orientation = NSUserInterfaceLayoutOrientationVertical;
  header.alignment = NSLayoutAttributeLeading;
  header.spacing = 7;
  header.edgeInsets = NSEdgeInsetsMake(12, kInset, 8, kInset);
  header.translatesAutoresizingMaskIntoConstraints = NO;
  [self addSubview:header];

  NSStackView* titleRow = [NSStackView new];
  titleRow.orientation = NSUserInterfaceLayoutOrientationHorizontal;
  titleRow.alignment = NSLayoutAttributeCenterY;
  titleRow.spacing = 4;
  NSTextField* title = [NSTextField labelWithString:@"CarForge V4 Studio"];
  title.font = [NSFont systemFontOfSize:15 weight:NSFontWeightBold];
  NSView* sp = [NSView new];
  [sp setContentHuggingPriority:1 forOrientation:NSLayoutConstraintOrientationHorizontal];
  _undoBtn = [NSButton buttonWithTitle:@"↶" target:self action:@selector(undoClicked:)];
  _undoBtn.bezelStyle = NSBezelStyleRounded;
  _undoBtn.controlSize = NSControlSizeSmall;
  _undoBtn.toolTip = @"Undo (⌘Z)";
  _undoBtn.enabled = NO;
  _redoBtn = [NSButton buttonWithTitle:@"↷" target:self action:@selector(redoClicked:)];
  _redoBtn.bezelStyle = NSBezelStyleRounded;
  _redoBtn.controlSize = NSControlSizeSmall;
  _redoBtn.toolTip = @"Redo (⌘⇧Z)";
  _redoBtn.enabled = NO;
  _cutawayQuickBtn = [NSButton buttonWithTitle:@"Cutaway" target:self action:@selector(quickCutawayClicked:)];
  _cutawayQuickBtn.bezelStyle = NSBezelStyleRounded;
  _cutawayQuickBtn.controlSize = NSControlSizeSmall;
  _cutawayQuickBtn.buttonType = NSButtonTypePushOnPushOff;
  _cutawayQuickBtn.toolTip = @"Toggle Interior Cutaway (X)";
  [titleRow addArrangedSubview:title];
  [titleRow addArrangedSubview:sp];
  [titleRow addArrangedSubview:_cutawayQuickBtn];
  [titleRow addArrangedSubview:_undoBtn];
  [titleRow addArrangedSubview:_redoBtn];
  [self addFull:titleRow to:header];

  _tabCtrl = [NSSegmentedControl segmentedControlWithLabels:@[@"AI & DNA", @"Chassis", @"Sculpt", @"Paint", @"Inspect"]
                                               trackingMode:NSSegmentSwitchTrackingSelectOne
                                                     target:self
                                                     action:@selector(tabChanged:)];
  _tabCtrl.controlSize = NSControlSizeSmall;
  _tabCtrl.segmentDistribution = NSSegmentDistributionFillEqually;
  _tabCtrl.selectedSegment = 0;
  [self addFull:_tabCtrl to:header];

  NSBox* topSep = [NSBox new];
  topSep.boxType = NSBoxSeparator;
  topSep.translatesAutoresizingMaskIntoConstraints = NO;
  [self addSubview:topSep];

  // 2. Center Tab Container
  _tabContainer = [NSView new];
  _tabContainer.translatesAutoresizingMaskIntoConstraints = NO;
  [self addSubview:_tabContainer];

  // 3. Persistent Bottom Gate & Verification Footer
  NSBox* botSep = [NSBox new];
  botSep.boxType = NSBoxSeparator;
  botSep.translatesAutoresizingMaskIntoConstraints = NO;
  [self addSubview:botSep];

  NSStackView* footer = [NSStackView new];
  footer.orientation = NSUserInterfaceLayoutOrientationVertical;
  footer.alignment = NSLayoutAttributeLeading;
  footer.spacing = 4;
  footer.edgeInsets = NSEdgeInsetsMake(8, kInset, 10, kInset);
  footer.translatesAutoresizingMaskIntoConstraints = NO;
  [self addSubview:footer];

  _gateBadge = [NSTextField labelWithString:@"Building…"];
  _gateBadge.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightBold];
  [self addFull:_gateBadge to:footer];
  _gateDetails = [NSTextField wrappingLabelWithString:@""];
  _gateDetails.font = [NSFont monospacedSystemFontOfSize:10.0 weight:NSFontWeightRegular];
  _gateDetails.textColor = NSColor.secondaryLabelColor;
  [self addFull:_gateDetails to:footer];

  [NSLayoutConstraint activateConstraints:@[
    [header.topAnchor constraintEqualToAnchor:self.topAnchor],
    [header.leadingAnchor constraintEqualToAnchor:self.leadingAnchor],
    [header.trailingAnchor constraintEqualToAnchor:self.trailingAnchor],
    [topSep.topAnchor constraintEqualToAnchor:header.bottomAnchor],
    [topSep.leadingAnchor constraintEqualToAnchor:self.leadingAnchor],
    [topSep.trailingAnchor constraintEqualToAnchor:self.trailingAnchor],
    [_tabContainer.topAnchor constraintEqualToAnchor:topSep.bottomAnchor],
    [_tabContainer.leadingAnchor constraintEqualToAnchor:self.leadingAnchor],
    [_tabContainer.trailingAnchor constraintEqualToAnchor:self.trailingAnchor],
    [_tabContainer.bottomAnchor constraintEqualToAnchor:botSep.topAnchor],
    [botSep.leadingAnchor constraintEqualToAnchor:self.leadingAnchor],
    [botSep.trailingAnchor constraintEqualToAnchor:self.trailingAnchor],
    [botSep.bottomAnchor constraintEqualToAnchor:footer.topAnchor],
    [footer.leadingAnchor constraintEqualToAnchor:self.leadingAnchor],
    [footer.trailingAnchor constraintEqualToAnchor:self.trailingAnchor],
    [footer.bottomAnchor constraintEqualToAnchor:self.bottomAnchor],
  ]];

  NSView* p0 = [self buildAiDnaTab];
  NSView* p1 = [self buildChassisTab];
  NSView* p2 = [self buildSculptTab];
  NSView* p3 = [self buildPaintTab];
  NSView* p4 = [self buildInspectTab];
  _tabPages = @[p0, p1, p2, p3, p4];
  for (NSView* page in _tabPages) {
    [_tabContainer addSubview:page];
    [NSLayoutConstraint activateConstraints:@[
      [page.topAnchor constraintEqualToAnchor:_tabContainer.topAnchor],
      [page.bottomAnchor constraintEqualToAnchor:_tabContainer.bottomAnchor],
      [page.leadingAnchor constraintEqualToAnchor:_tabContainer.leadingAnchor],
      [page.trailingAnchor constraintEqualToAnchor:_tabContainer.trailingAnchor],
    ]];
    page.hidden = YES;
  }
  _tabPages[0].hidden = NO;
}

// ---- Tab 0: AI Co-Designer, 248-Car DNA Browser & DNA Crossbreeder ----
- (NSView*)buildAiDnaTab {
  NSStackView* st = [self makeTabStack];

  [self addSection:@"✨ CarForge-Net V4 Neural Co-Designer" to:st];
  _aiPromptField = [NSTextField new];
  _aiPromptField.placeholderString = @"Any car, concept, or 'crossbreed Stratos and Tumbler'…";
  _aiPromptField.font = [NSFont systemFontOfSize:11.5];
  _aiPromptField.controlSize = NSControlSizeSmall;
  _aiPromptField.target = self;
  _aiPromptField.action = @selector(aiDesignClicked:);
  [self addFull:_aiPromptField to:st];

  NSStackView* aiRow = [NSStackView new];
  aiRow.distribution = NSStackViewDistributionFillEqually;
  aiRow.spacing = 6;
  _aiGoBtn = [NSButton buttonWithTitle:@"✨ Neural AI Design" target:self action:@selector(aiDesignClicked:)];
  _aiGoBtn.bezelStyle = NSBezelStyleRounded;
  _aiGoBtn.controlSize = NSControlSizeSmall;
  _aiPhotoBtn = [NSButton buttonWithTitle:@"📷 Photo → Car…" target:self action:@selector(photoToCarClicked:)];
  _aiPhotoBtn.bezelStyle = NSBezelStyleRounded;
  _aiPhotoBtn.controlSize = NSControlSizeSmall;
  [aiRow addArrangedSubview:_aiGoBtn];
  [aiRow addArrangedSubview:_aiPhotoBtn];
  [self addFull:aiRow to:st];

  _dreamSw = [self addSwitchRow:@"🧠 Neural Dream (CLIP + Critic)" action:nil on:YES to:st];
  _aiStatusLbl = [NSTextField labelWithString:@"CarForge-Net MPS · Photo-to-Car · 248 DNA Ready"];
  _aiStatusLbl.font = [NSFont systemFontOfSize:10.5];
  _aiStatusLbl.textColor = NSColor.secondaryLabelColor;
  _aiStatusLbl.lineBreakMode = NSLineBreakByTruncatingTail;
  [self addFull:_aiStatusLbl to:st];

  [self addSection:@"🧬 248-Car Corpus DNA Browser (cars8)" to:st];
  _dnaFilterField = [NSTextField new];
  _dnaFilterField.placeholderString = @"Filter cars8 DNA (e.g. Stratos, Porsche, Unimog…)";
  _dnaFilterField.font = [NSFont systemFontOfSize:11.5];
  _dnaFilterField.controlSize = NSControlSizeSmall;
  _dnaFilterField.target = self;
  _dnaFilterField.action = @selector(dnaFilterChanged:);
  [self addFull:_dnaFilterField to:st];

  _dnaPop = [self addPopupRow:@"DNA Model" action:nil to:st];
  NSStackView* dnaBtnRow = [NSStackView new];
  dnaBtnRow.distribution = NSStackViewDistributionFillEqually;
  dnaBtnRow.spacing = 6;
  NSButton* adoptBtn = [NSButton buttonWithTitle:@"🧬 Adopt Car DNA" target:self action:@selector(dnaAdoptClicked:)];
  adoptBtn.bezelStyle = NSBezelStyleRounded;
  adoptBtn.controlSize = NSControlSizeSmall;
  NSButton* scanBtn = [NSButton buttonWithTitle:@"↻ Extract cars8 DNA" target:self action:@selector(scanCorpusClicked:)];
  scanBtn.bezelStyle = NSBezelStyleRounded;
  scanBtn.controlSize = NSControlSizeSmall;
  [dnaBtnRow addArrangedSubview:adoptBtn];
  [dnaBtnRow addArrangedSubview:scanBtn];
  [self addFull:dnaBtnRow to:st];

  [self addSection:@"🧬 DNA Crossbreeder (Hybridize Any 2 Cars)" to:st];
  _donorAPop = [self addPopupRow:@"Donor A" action:nil to:st];
  _donorBPop = [self addPopupRow:@"Donor B" action:nil to:st];

  NSStackView* blendRow = [NSStackView new];
  blendRow.orientation = NSUserInterfaceLayoutOrientationHorizontal;
  blendRow.alignment = NSLayoutAttributeCenterY;
  blendRow.spacing = 6;
  _blendLbl = [NSTextField labelWithString:@"Blend 50/50"];
  _blendLbl.font = [NSFont monospacedDigitSystemFontOfSize:11 weight:NSFontWeightMedium];
  [_blendLbl.widthAnchor constraintEqualToConstant:82].active = YES;
  _blendSlider = [NSSlider sliderWithValue:0.5 minValue:0.0 maxValue:1.0 target:self action:@selector(blendSliderMoved:)];
  _blendSlider.continuous = YES;
  _blendSlider.controlSize = NSControlSizeSmall;
  [blendRow addArrangedSubview:_blendLbl];
  [blendRow addArrangedSubview:_blendSlider];
  [self addFull:blendRow to:st];

  NSButton* xbBtn = [NSButton buttonWithTitle:@"🧬  Crossbreed New Hybrid Vehicle" target:self action:@selector(dnaCrossbreedClicked:)];
  xbBtn.bezelStyle = NSBezelStyleRounded;
  [self addFull:xbBtn to:st];

  [self addSection:@"🎲 Themed Procedural Synthesizer" to:st];
  _themePop = [self addPopupRow:@"Theme" action:nil to:st];
  populatePopup(_themePop, kThemes);
  NSButton* randBtn = [NSButton buttonWithTitle:@"🎲  Synthesize Custom Vehicle" target:self action:@selector(synthesizeClicked:)];
  randBtn.bezelStyle = NSBezelStyleRounded;
  [self addFull:randBtn to:st];

  [self populateDnaMenusWithFilter:@""];
  return [self wrapScrollable:st];
}

// ---- Tab 1: Flagship Fleet & Parametric Chassis Studio ----
- (NSView*)buildChassisTab {
  NSStackView* st = [self makeTabStack];

  [self addSection:@"21 Flagship Vehicles" to:st];
  _presetPop = [self addPopupRow:@"Preset" action:@selector(presetPicked:) to:st];
  populatePopup(_presetPop, kPresets);

  [self addSection:@"7 Physical Chassis Architectures" to:st];
  _chassisPop = [self addPopupRow:@"Platform" action:@selector(chassisPicked:) to:st];
  populatePopup(_chassisPop, kChassis);

  [self addSection:@"Parametric Chassis Studio (Custom Stance)" to:st];
  _wheelStylePop = [self addPopupRow:@"Propulsion" action:@selector(parametricPicked:) to:st];
  populatePopup(_wheelStylePop, kParamWheelStyles);
  _wbPop = [self addPopupRow:@"Wheelbase" action:@selector(parametricPicked:) to:st];
  populatePopup(_wbPop, kParamWheelbases);
  _liftPop = [self addPopupRow:@"Lift" action:@selector(parametricPicked:) to:st];
  populatePopup(_liftPop, kParamLifts);
  _axlesPop = [self addPopupRow:@"Axles" action:@selector(parametricPicked:) to:st];
  populatePopup(_axlesPop, kParamAxles);

  [self addSection:@"Wheels & Cockpit Layout" to:st];
  _wheelPop = [self addPopupRow:@"Rim Face" action:@selector(modulePicked:) to:st];
  populatePopup(_wheelPop, kWheels);
  _drivePop = [self addPopupRow:@"Drive Side" action:@selector(modulePicked:) to:st];
  populatePopup(_drivePop, kDrives);

  return [self wrapScrollable:st];
}

// ---- Tab 2: 3-Zone Sculpture, Plug-In Tuning & Lighting Glow ----
- (NSView*)buildSculptTab {
  NSStackView* st = [self makeTabStack];

  [self addSection:@"3-Zone Modular Bodywork" to:st];
  _frontPop = [self addPopupRow:@"Front" action:@selector(modulePicked:) to:st];
  _cabinPop = [self addPopupRow:@"Cabin" action:@selector(modulePicked:) to:st];
  _rearPop = [self addPopupRow:@"Rear" action:@selector(modulePicked:) to:st];
  _wingPop = [self addPopupRow:@"Aero Wing" action:@selector(modulePicked:) to:st];
  populatePopup(_wingPop, kWings);

  NSButton* relBtn = [NSButton buttonWithTitle:@"↻  Reload Custom .car8 Recipes from Disk" target:self action:@selector(reloadRecipesClicked:)];
  relBtn.bezelStyle = NSBezelStyleRounded;
  relBtn.controlSize = NSControlSizeSmall;
  [self addFull:relBtn to:st];

  [self addSection:@"Universal Plug-In Hood & Roof Add-Ons" to:st];
  _hoodPop = [self addPopupRow:@"Hood Mod" action:@selector(tuningPicked:) to:st];
  _roofPop = [self addPopupRow:@"Roof Gear" action:@selector(tuningPicked:) to:st];
  [self populateAddonMenus];

  [self addSection:@"Canopy Glass & Glow Lighting" to:st];
  _glassPop = [self addPopupRow:@"Glass Tint" action:@selector(tuningPicked:) to:st];
  populatePopup(_glassPop, kGlassTints);
  _headLensPop = [self addPopupRow:@"Headlights" action:@selector(tuningPicked:) to:st];
  populatePopup(_headLensPop, kHeadLenses);
  _tailLensPop = [self addPopupRow:@"Tail / Jet" action:@selector(tuningPicked:) to:st];
  populatePopup(_tailLensPop, kTailLenses);

  return [self wrapScrollable:st];
}

// ---- Tab 3: Visual LEGO Swatch Paint Shop & 211+ Corpus Palettes ----
- (NSView*)buildPaintTab {
  NSStackView* st = [self makeTabStack];

  [self addSection:@"Curated & 211 Corpus Palettes (cars8)" to:st];
  _palettePop = [self addPopupRow:@"Palette" action:@selector(palettePicked:) to:st];
  [self populatePaletteMenu];
  _liveryPop = [self addPopupRow:@"Livery" action:@selector(modulePicked:) to:st];
  populatePopup(_liveryPop, kLiveries);

  [self addSection:@"Visual LEGO Swatch Picker" to:st];
  _paintSlotCtrl = [NSSegmentedControl segmentedControlWithLabels:@[@"Body", @"Stripe", @"Accent", @"Trim", @"Seats", @"Rims"]
                                                     trackingMode:NSSegmentSwitchTrackingSelectOne
                                                           target:self
                                                           action:@selector(paintSlotChanged:)];
  _paintSlotCtrl.controlSize = NSControlSizeSmall;
  _paintSlotCtrl.segmentDistribution = NSSegmentDistributionFillEqually;
  _paintSlotCtrl.selectedSegment = 0;
  [self addFull:_paintSlotCtrl to:st];

  _activeColourLbl = [NSTextField labelWithString:@"Body Colour: Rosso Red (4)"];
  _activeColourLbl.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
  [self addFull:_activeColourLbl to:st];

  // 4 x 4 real LEGO colour swatch chip grid!
  for (int row = 0; row < 4; row++) {
    NSStackView* swRow = [NSStackView new];
    swRow.orientation = NSUserInterfaceLayoutOrientationHorizontal;
    swRow.distribution = NSStackViewDistributionFillEqually;
    swRow.spacing = 6;
    for (int col = 0; col < 4; col++) {
      const int idx = row * 4 + col;
      const LegoSwatch& sw = kSwatches[idx];
      NSButton* b = [NSButton buttonWithTitle:@"" target:self action:@selector(swatchClicked:)];
      b.bordered = NO;
      b.tag = sw.code;
      b.toolTip = [NSString stringWithFormat:@"%s (LDraw %d)", sw.name, sw.code];
      b.wantsLayer = YES;
      b.layer.backgroundColor = [NSColor colorWithSRGBRed:sw.r green:sw.g blue:sw.b alpha:1.0].CGColor;
      b.layer.cornerRadius = 6;
      b.layer.borderWidth = 1.5;
      b.layer.borderColor = [NSColor colorWithWhite:0.0 alpha:0.25].CGColor;
      [b.heightAnchor constraintEqualToConstant:30].active = YES;
      [_swatchBtns addObject:b];
      [swRow addArrangedSubview:b];
    }
    [self addFull:swRow to:st];
  }

  _strictColours = [self addSwitchRow:@"Enforce Real LEGO Molded Colours" action:@selector(strictColoursToggled:) on:NO to:st];

  return [self wrapScrollable:st];
}

// ---- Tab 4: Showroom Cameras, Cutaway, Exploded View, Live Code Editor & Export ----
- (NSView*)buildInspectTab {
  NSStackView* st = [self makeTabStack];

  [self addSection:@"Showroom & Macro Cameras" to:st];
  struct CamBtn { const char* title; NSInteger tag; };
  const CamBtn camRows[2][4] = {
      {{"3/4 F", 0}, {"3/4 R", 1}, {"Side", 2}, {"Top", 5}},
      {{"Front", 3}, {"Rear", 4}, {"Cabin", 6}, {"Fender", 7}},
  };
  for (int r = 0; r < 2; r++) {
    NSStackView* row = [NSStackView new];
    row.distribution = NSStackViewDistributionFillEqually;
    row.spacing = 4;
    for (int c = 0; c < 4; c++) {
      NSButton* btn = [NSButton buttonWithTitle:[NSString stringWithUTF8String:camRows[r][c].title]
                                         target:self
                                         action:@selector(cameraBtnClicked:)];
      btn.tag = camRows[r][c].tag;
      btn.controlSize = NSControlSizeSmall;
      btn.bezelStyle = NSBezelStyleRounded;
      [row addArrangedSubview:btn];
    }
    [self addFull:row to:st];
  }

  [self addSection:@"120 FPS Inspector & Build Playback" to:st];
  NSStackView* expRow = [NSStackView new];
  expRow.orientation = NSUserInterfaceLayoutOrientationHorizontal;
  expRow.alignment = NSLayoutAttributeCenterY;
  expRow.spacing = 6;
  _explodeLbl = [NSTextField labelWithString:@"Explode 0%"];
  _explodeLbl.font = [NSFont monospacedDigitSystemFontOfSize:11.5 weight:NSFontWeightMedium];
  [_explodeLbl.widthAnchor constraintEqualToConstant:82].active = YES;
  _explodeSlider = [NSSlider sliderWithValue:0.0 minValue:0.0 maxValue:1.0 target:self action:@selector(explodeSliderMoved:)];
  _explodeSlider.continuous = YES;
  _explodeSlider.controlSize = NSControlSizeSmall;
  [expRow addArrangedSubview:_explodeLbl];
  [expRow addArrangedSubview:_explodeSlider];
  [self addFull:expRow to:st];

  _cutawaySw = [self addSwitchRow:@"Interior Cutaway (Hide Roof · X)" action:@selector(cutawayToggled:) on:NO to:st];
  _turntableSw = [self addSwitchRow:@"Turntable Auto-Rotate" action:@selector(turntableToggled:) on:NO to:st];
  _rtptSw = [self addSwitchRow:@"Real-Time Path Trace" action:@selector(rtptToggled:) on:NO to:st];
  _glassSw = [self addSwitchRow:@"Ray-Traced Glass" action:@selector(glassToggled:) on:NO to:st];

  _playBtn = [NSButton buttonWithTitle:@"▶  Play Brick-by-Brick Build" target:self action:@selector(playClicked:)];
  _playBtn.bezelStyle = NSBezelStyleRounded;
  [self addFull:_playBtn to:st];

  [self addSection:@"Live Blueprint JSON / inlineRecipe Editor" to:st];
  NSScrollView* codeScroll = [NSScrollView new];
  codeScroll.hasVerticalScroller = YES;
  codeScroll.borderType = NSBezelBorder;
  codeScroll.translatesAutoresizingMaskIntoConstraints = NO;
  [codeScroll.heightAnchor constraintEqualToConstant:145].active = YES;
  _codeView = [[NSTextView alloc] initWithFrame:NSMakeRect(0, 0, 320, 145)];
  _codeView.font = [NSFont monospacedSystemFontOfSize:10.5 weight:NSFontWeightRegular];
  _codeView.automaticQuoteSubstitutionEnabled = NO;
  _codeView.automaticDashSubstitutionEnabled = NO;
  _codeView.automaticSpellingCorrectionEnabled = NO;
  _codeView.autoresizingMask = NSViewWidthSizable;
  codeScroll.documentView = _codeView;
  [self addFull:codeScroll to:st];

  NSButton* applyBtn = [NSButton buttonWithTitle:@"▶  Apply Blueprint & Hot-Reload in Metal"
                                          target:self
                                          action:@selector(applyCodeClicked:)];
  applyBtn.bezelStyle = NSBezelStyleRounded;
  applyBtn.controlSize = NSControlSizeSmall;
  [self addFull:applyBtn to:st];

  [self addSection:@"Save & Real MOC Export" to:st];
  NSStackView* ioRow = [NSStackView new];
  ioRow.distribution = NSStackViewDistributionFillEqually;
  ioRow.spacing = 4;
  NSButton* saveBp = [NSButton buttonWithTitle:@"Save .json" target:self action:@selector(saveBlueprintClicked:)];
  saveBp.bezelStyle = NSBezelStyleRounded;
  saveBp.controlSize = NSControlSizeSmall;
  NSButton* loadBp = [NSButton buttonWithTitle:@"Load .json" target:self action:@selector(loadBlueprintClicked:)];
  loadBp.bezelStyle = NSBezelStyleRounded;
  loadBp.controlSize = NSControlSizeSmall;
  [ioRow addArrangedSubview:saveBp];
  [ioRow addArrangedSubview:loadBp];
  [self addFull:ioRow to:st];

  NSStackView* expBtns = [NSStackView new];
  expBtns.distribution = NSStackViewDistributionFillEqually;
  expBtns.spacing = 4;
  NSButton* mpdBtn = [NSButton buttonWithTitle:@"Studio .mpd" target:self action:@selector(exportMpdClicked:)];
  mpdBtn.bezelStyle = NSBezelStyleRounded;
  mpdBtn.controlSize = NSControlSizeSmall;
  NSButton* blBtn = [NSButton buttonWithTitle:@"BrickLink .xml" target:self action:@selector(exportBlClicked:)];
  blBtn.bezelStyle = NSBezelStyleRounded;
  blBtn.controlSize = NSControlSizeSmall;
  NSButton* pngBtn = [NSButton buttonWithTitle:@"Studio .png" target:self action:@selector(exportPngClicked:)];
  pngBtn.bezelStyle = NSBezelStyleRounded;
  pngBtn.controlSize = NSControlSizeSmall;
  [expBtns addArrangedSubview:mpdBtn];
  [expBtns addArrangedSubview:blBtn];
  [expBtns addArrangedSubview:pngBtn];
  [self addFull:expBtns to:st];

  return [self wrapScrollable:st];
}

// ---- Dynamic Data Population ----

- (void)populatePaletteMenu {
  [_palettePop removeAllItems];
  for (const auto& pal : kPalettes) {
    [_palettePop addItemWithTitle:[NSString stringWithUTF8String:pal.label]];
    _palettePop.lastItem.representedObject = [NSString stringWithUTF8String:pal.id];
  }
  if (_corpusPalettes && !_corpusPalettes->empty()) {
    [_palettePop.menu addItem:[NSMenuItem separatorItem]];
    NSMenuItem* hdr = [[NSMenuItem alloc]
        initWithTitle:[NSString stringWithFormat:@"── Corpus Palettes (%zu from cars8) ──", _corpusPalettes->size()]
               action:nil
        keyEquivalent:@""];
    hdr.enabled = NO;
    [_palettePop.menu addItem:hdr];
    for (const auto& cp : *_corpusPalettes) {
      [_palettePop addItemWithTitle:[NSString stringWithFormat:@"★ %s", cp.label.c_str()]];
      _palettePop.lastItem.representedObject = [NSString stringWithUTF8String:cp.id.c_str()];
    }
  }
}

- (void)populateDnaMenusWithFilter:(NSString*)filter {
  const std::string q = filter ? lowerStr(std::string(filter.UTF8String)) : "";
  [_dnaPop removeAllItems];
  if (!_dnaVehicles || _dnaVehicles->empty()) {
    [_dnaPop addItemWithTitle:@"(Click 'Extract cars8 DNA' to index)"];
    return;
  }
  auto addItem = [](NSPopUpButton* pop, const bmcar::DnaSummary& d) {
    NSString* title = [NSString stringWithFormat:@"%s · %d pcs · SNOT %.0f%% [%s]",
                                                 d.label.c_str(), d.pieces, d.snotPct, d.genre.c_str()];
    [pop addItemWithTitle:title];
    pop.lastItem.representedObject = [NSString stringWithUTF8String:d.id.c_str()];
  };
  for (const auto& d : *_dnaVehicles) {
    if (!q.empty()) {
      const std::string hay = lowerStr(d.label + " " + d.genre);
      if (hay.find(q) == std::string::npos) continue;
    }
    addItem(_dnaPop, d);
  }
  if (_dnaPop.numberOfItems == 0) {
    [_dnaPop addItemWithTitle:@"(No matching cars8 DNA)"];
  }
  // Populate Donor A & Donor B on first load / reload (full unfiltered list)
  if (_donorAPop.numberOfItems == 0 || q.empty()) {
    [_donorAPop removeAllItems];
    [_donorBPop removeAllItems];
    for (const auto& d : *_dnaVehicles) {
      addItem(_donorAPop, d);
      addItem(_donorBPop, d);
    }
    if (_donorBPop.numberOfItems > 1) [_donorBPop selectItemAtIndex:1];
  }
}

- (void)populateAddonMenus {
  populatePopup(_hoodPop, kHoodMods);
  populatePopup(_roofPop, kRoofMods);
  if (_discovered) {
    appendDiscovered(_hoodPop, _discovered->extraHoodMods);
    appendDiscovered(_roofPop, _discovered->extraRoofMods);
  }
}

- (void)reloadCorpusPalettes:(const std::vector<bmcar::NamedPalette>*)corpusPalettes {
  _corpusPalettes = corpusPalettes;
  [self populatePaletteMenu];
}

- (void)reloadDnaVehicles:(const std::vector<bmcar::DnaSummary>*)dnaVehicles {
  _dnaVehicles = dnaVehicles;
  [_donorAPop removeAllItems];
  [self populateDnaMenusWithFilter:_dnaFilterField.stringValue];
}

- (void)reloadDiscoveredRecipes:(const bmcar::DiscoveredRecipes*)discovered {
  _discovered = discovered;
  [self populateAddonMenus];
  [self populateModulesForChassis:_spec.chassis];
}

- (void)setAiBusy:(BOOL)busy status:(NSString*)status {
  _aiGoBtn.enabled = !busy;
  _aiPhotoBtn.enabled = !busy;
  _aiGoBtn.title = busy ? @"Designing…" : @"✨ Neural AI Design";
  _aiStatusLbl.stringValue = status ?: @"";
}

- (void)setUndoEnabled:(BOOL)canUndo redoEnabled:(BOOL)canRedo {
  _undoBtn.enabled = canUndo;
  _redoBtn.enabled = canRedo;
}

- (void)populateModulesForChassis:(const std::string&)chassis {
  const BOOL isParam = (chassis == "parametric");
  const BOOL isIcons = (chassis == "icons_16w");
  _wbPop.enabled = isParam;
  _liftPop.enabled = isParam || isIcons;
  _axlesPop.enabled = isParam;
  _wheelStylePop.enabled = isParam || isIcons;

  if (isIcons) {
    populatePopup(_frontPop, kIconsFronts);
    populatePopup(_cabinPop, kIconsCabins);
    populatePopup(_rearPop, kIconsRears);
    _wingPop.enabled = YES;
    _wheelPop.enabled = NO;
  } else if (chassis == "offroad_4x4" || chassis == "parametric") {
    populatePopup(_frontPop, kLadderFronts);
    populatePopup(_cabinPop, kLadderCabins);
    populatePopup(_rearPop, kLadder4x4Rears);
    if (isParam && _spec.chassisParams.axles >= 3) {
      for (const auto& r : kLadder6x6Rears) {
        [_rearPop addItemWithTitle:[NSString stringWithUTF8String:r.label]];
        _rearPop.lastItem.representedObject = [NSString stringWithUTF8String:r.id];
      }
    }
    _wingPop.enabled = NO;
    _wheelPop.enabled = (isParam && (_spec.chassisParams.wheelStyle == "street" || _spec.chassisParams.wheelStyle == "staggered"));
  } else if (chassis == "offroad_6x6") {
    populatePopup(_frontPop, kLadderFronts);
    populatePopup(_cabinPop, kLadderCabins);
    populatePopup(_rearPop, kLadder6x6Rears);
    _wingPop.enabled = NO;
    _wheelPop.enabled = NO;
  } else if (chassis == "formula_f1") {
    populatePopup(_frontPop, kF1Fronts);
    populatePopup(_cabinPop, kF1Cabins);
    populatePopup(_rearPop, kF1Rears);
    _wingPop.enabled = NO;
    _wheelPop.enabled = NO;
  } else if (chassis == "hotrod_drag") {
    populatePopup(_frontPop, kHotrodFronts);
    populatePopup(_cabinPop, kHotrodCabins);
    populatePopup(_rearPop, kHotrodRears);
    _wingPop.enabled = NO;
    _wheelPop.enabled = YES;
  } else if (chassis == "dragster_rail") {
    populatePopup(_frontPop, kDragsterFronts);
    populatePopup(_cabinPop, kDragsterCabins);
    populatePopup(_rearPop, kDragsterRears);
    _wingPop.enabled = NO;
    _wheelPop.enabled = YES;
  } else {
    populatePopup(_frontPop, kScFronts);
    populatePopup(_cabinPop, kScCabins);
    populatePopup(_rearPop, kScRears);
    _wingPop.enabled = YES;
    _wheelPop.enabled = YES;
  }
  if (_discovered && !isIcons) {
    appendDiscovered(_frontPop, _discovered->extraFronts);
    appendDiscovered(_cabinPop, _discovered->extraCabins);
    appendDiscovered(_rearPop, _discovered->extraRears);
  }
}

- (int)activeSlotColourCode {
  switch (_paintSlotCtrl.selectedSegment) {
    case 0: return _spec.palette.primary;
    case 1: return _spec.palette.secondary;
    case 2: return _spec.palette.accent;
    case 3: return _spec.palette.trim;
    case 4: return _spec.palette.interior;
    case 5: return _spec.palette.rim;
    default: return _spec.palette.primary;
  }
}

- (void)refreshSwatchHighlight {
  const int cur = [self activeSlotColourCode];
  NSString* slotName = [_paintSlotCtrl labelForSegment:_paintSlotCtrl.selectedSegment] ?: @"Body";
  const char* colName = "Custom";
  for (const auto& sw : kSwatches) {
    if (sw.code == cur) {
      colName = sw.name;
      break;
    }
  }
  _activeColourLbl.stringValue = [NSString stringWithFormat:@"%@: %s (LDraw %d)", slotName, colName, cur];
  for (NSButton* b in _swatchBtns) {
    const BOOL active = (b.tag == cur);
    b.layer.borderWidth = active ? 3.0 : 1.2;
    b.layer.borderColor = active ? NSColor.whiteColor.CGColor : [NSColor colorWithWhite:0.0 alpha:0.25].CGColor;
  }
}

- (void)syncToSpec:(const bm::gen::car8::CarSpec&)spec {
  _syncing = YES;
  _spec = spec;
  selectById(_chassisPop, spec.chassis);
  selectById(_wbPop, std::to_string(spec.chassisParams.wheelbaseStuds));
  selectById(_liftPop, std::to_string(spec.chassisParams.rideHeightPlates));
  selectById(_axlesPop, std::to_string(spec.chassisParams.axles));
  selectById(_wheelStylePop, spec.chassisParams.wheelStyle.empty() ? "offroad" : spec.chassisParams.wheelStyle);

  [self populateModulesForChassis:spec.chassis];
  selectById(_frontPop, spec.front);
  selectById(_cabinPop, spec.cabin);
  selectById(_rearPop, spec.rear);
  selectById(_wingPop, spec.wing);
  selectById(_wheelPop, spec.wheelFace.empty() ? "18978a" : spec.wheelFace);
  selectById(_liveryPop, spec.livery);
  selectById(_drivePop, spec.drive);
  selectById(_hoodPop, spec.hoodMod.empty() ? "stock" : spec.hoodMod);
  selectById(_roofPop, spec.roofMod.empty() ? "none" : spec.roofMod);
  selectById(_glassPop, spec.glassTint.empty() ? "smoke" : spec.glassTint);
  selectById(_headLensPop, std::to_string(spec.palette.headLens));
  selectById(_tailLensPop, std::to_string(spec.palette.tailLens));

  if (spec.chassis == "icons_16w") {
    if (spec.front == "icons_cossie_front") selectById(_presetPop, "big_cossie");
    else if (spec.front == "icons_e30_front" && spec.rear == "icons_wagon_rear") selectById(_presetPop, "icons_wagon");
    else if (spec.front == "icons_e30_front") selectById(_presetPop, "icons_e30");
    else if (spec.front == "icons_porsche_front") selectById(_presetPop, "icons_911_rs");
    else if (spec.cabin == "icons_fastback_cabin") selectById(_presetPop, "icons_spear");
    else selectById(_presetPop, "icons_foxbody");
  } else if (spec.front == "supercar_front" && spec.cabin == "supercar_cabin" && spec.rear == "supercar_rear")
    selectById(_presetPop, "supercar");
  else if (spec.front == "gt_front" && spec.cabin == "gt_cabin" && spec.rear == "gt_rear")
    selectById(_presetPop, "gt_coupe");
  else if (spec.front == "jdm_front" && spec.cabin == "jdm_cabin" && spec.rear == "jdm_rear")
    selectById(_presetPop, "jdm");
  else if (spec.front == "rally_front" && spec.cabin == "rally_cabin" && spec.rear == "rally_rear")
    selectById(_presetPop, "rally");
  else if (spec.front == "hypercar_front" && spec.cabin == "hypercar_cabin" && spec.rear == "hypercar_rear")
    selectById(_presetPop, "hypercar");
  else if (spec.front == "muscle_front" && spec.cabin == "muscle_cabin" && spec.rear == "muscle_rear")
    selectById(_presetPop, "classic_muscle");
  else if (spec.front == "wedge_front" && spec.cabin == "wedge_cabin" && spec.rear == "wedge_rear")
    selectById(_presetPop, "wedge_gt");
  else if (spec.front == "wagon_front" && spec.cabin == "wagon_cabin" && spec.rear == "wagon_rear")
    selectById(_presetPop, spec.roofMod == "police" ? "police" : "wagon");
  else if (spec.front == "lemans_front" && spec.cabin == "lemans_cabin" && spec.rear == "lemans_rear")
    selectById(_presetPop, "lmp_lemans");
  else if (spec.front == "cyber_front" && spec.cabin == "cyber_cabin" && spec.rear == "cyber_rear")
    selectById(_presetPop, "cyber_interceptor");
  else if (spec.chassis == "formula_f1")
    selectById(_presetPop, "formula_f1");
  else if (spec.chassis == "hotrod_drag")
    selectById(_presetPop, "hotrod");
  else if (spec.chassis == "dragster_rail")
    selectById(_presetPop, "top_fuel");
  else if (spec.front == "hover_front")
    selectById(_presetPop, "hover_spinner");
  else if (spec.front == "baja_front")
    selectById(_presetPop, "baja_buggy");
  else if (spec.front == "rig_front" && spec.chassis == "offroad_6x6")
    selectById(_presetPop, "semi_rig");
  else if (spec.chassis == "offroad_6x6")
    selectById(_presetPop, "truck_6x6");
  else if (spec.front == "cybertruck_front")
    selectById(_presetPop, "cyber_truck");
  else if (spec.chassis == "offroad_4x4")
    selectById(_presetPop, spec.rear == "camper_rear" ? "camper_4x4" : "offroad");

  for (const auto& pal : kPalettes) {
    if (auto p = bm::gen::car8::paletteByName(pal.id)) {
      if (p->primary == spec.palette.primary && p->secondary == spec.palette.secondary &&
          p->accent == spec.palette.accent && p->rim == spec.palette.rim) {
        selectById(_palettePop, pal.id);
        break;
      }
    }
  }
  [self refreshSwatchHighlight];
  _strictColours.state = spec.checkColours ? NSControlStateValueOn : NSControlStateValueOff;
  _codeView.string = [NSString stringWithUTF8String:spec.toJson().c_str()] ?: @"{}";
  _syncing = NO;
}

- (void)setExplodedSlider:(double)factor {
  _explodeSlider.doubleValue = factor;
  _explodeLbl.stringValue = [NSString stringWithFormat:@"Explode %.0f%%", factor * 100.0];
}

- (void)updateReportFromSession:(const bmcar::Session&)s buildError:(NSString*)error {
  if (error.length > 0) {
    _gateBadge.stringValue = @"✗ BUILD REJECTED";
    _gateBadge.textColor = [NSColor systemRedColor];
    _gateDetails.stringValue = error;
    return;
  }
  _gateBadge.stringValue = s.verified
      ? [NSString stringWithFormat:@"✓ VERIFIED BUILDABLE (%zu pcs · %zu lots · %.0f ms)",
                                   s.model ? s.model->pieces().size() : 0, s.uniqueLots, s.buildMs]
      : @"✗ PHYSICAL GATE FAULT";
  _gateBadge.textColor = s.verified ? [NSColor systemGreenColor] : [NSColor systemRedColor];

  NSMutableString* lines = [NSMutableString new];
  for (const auto& g : s.gates) {
    [lines appendFormat:@"%@ %-9s %s\n", g.pass ? @"✓" : @"✗", g.name.c_str(), g.summary.c_str()];
  }
  _gateDetails.stringValue = lines;
}

- (void)setPlayButtonTitle:(NSString*)title enabled:(BOOL)enabled {
  _playBtn.title = title;
  _playBtn.enabled = enabled;
}

// ---- Actions ----

- (void)tabChanged:(NSSegmentedControl*)sender {
  const NSInteger idx = sender.selectedSegment;
  for (NSInteger i = 0; i < static_cast<NSInteger>(_tabPages.count); i++) {
    _tabPages[static_cast<NSUInteger>(i)].hidden = (i != idx);
  }
}

- (void)undoClicked:(id)sender { (void)sender; [_delegate garageUndoRequested]; }
- (void)redoClicked:(id)sender { (void)sender; [_delegate garageRedoRequested]; }

- (void)quickCutawayClicked:(NSButton*)sender {
  const BOOL on = (sender.state == NSControlStateValueOn);
  _cutawaySw.state = on ? NSControlStateValueOn : NSControlStateValueOff;
  [_viewport setInteriorCutaway:on];
}

- (void)cutawayToggled:(NSSwitch*)sender {
  const BOOL on = (sender.state == NSControlStateValueOn);
  _cutawayQuickBtn.state = on ? NSControlStateValueOn : NSControlStateValueOff;
  [_viewport setInteriorCutaway:on];
}

- (void)aiDesignClicked:(id)sender {
  (void)sender;
  NSString* txt = [_aiPromptField.stringValue stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
  if (txt.length == 0) {
    txt = @"sleek crimson Italian coastal grand tourer with sculpted scoops";
    _aiPromptField.stringValue = txt;
  }
  [_delegate garageAiDesignRequested:std::string(txt.UTF8String) dream:(_dreamSw.state == NSControlStateValueOn)];
}

- (void)photoToCarClicked:(id)sender {
  (void)sender;
  [_delegate garagePhotoToCarRequested:(_dreamSw.state == NSControlStateValueOn)];
}

- (void)dnaFilterChanged:(id)sender {
  (void)sender;
  [self populateDnaMenusWithFilter:_dnaFilterField.stringValue];
}

- (void)dnaAdoptClicked:(id)sender {
  (void)sender;
  const std::string id = selectedId(_dnaPop);
  if (!id.empty()) [_delegate garageDnaAdoptRequested:id];
}

- (void)blendSliderMoved:(NSSlider*)sender {
  const int b = static_cast<int>(std::lround(sender.doubleValue * 100.0));
  _blendLbl.stringValue = [NSString stringWithFormat:@"Blend %d/%d", 100 - b, b];
}

- (void)dnaCrossbreedClicked:(id)sender {
  (void)sender;
  const std::string a = selectedId(_donorAPop);
  const std::string b = selectedId(_donorBPop);
  if (!a.empty() && !b.empty()) {
    [_delegate garageDnaCrossbreedRequested:a donorB:b ratio:_blendSlider.doubleValue];
  }
}

- (void)presetPicked:(id)sender {
  (void)sender;
  if (_syncing) return;
  const std::string id = selectedId(_presetPop);
  if (auto p = bm::gen::car8::CarSpec::presetByName(id)) {
    p->checkColours = (_strictColours.state == NSControlStateValueOn);
    const bool chassisChanged = (p->chassis != _spec.chassis);
    [self syncToSpec:*p];
    [_delegate garageSpecChanged:_spec refitCamera:chassisChanged];
  }
}

- (void)chassisPicked:(id)sender {
  (void)sender;
  if (_syncing) return;
  const std::string ch = selectedId(_chassisPop);
  std::string defaultPreset = "supercar";
  if (ch == "icons_16w") defaultPreset = "big_cossie";
  else if (ch == "offroad_4x4") defaultPreset = "offroad";
  else if (ch == "offroad_6x6") defaultPreset = "truck_6x6";
  else if (ch == "formula_f1") defaultPreset = "formula_f1";
  else if (ch == "hotrod_drag") defaultPreset = "hotrod";
  else if (ch == "dragster_rail") defaultPreset = "top_fuel";
  else if (ch == "parametric") defaultPreset = "hover_spinner";
  if (auto p = bm::gen::car8::CarSpec::presetByName(defaultPreset)) {
    p->palette = _spec.palette;
    p->drive = _spec.drive;
    p->glassTint = _spec.glassTint;
    p->palette.glass = bm::gen::car8::glassColourForTint(_spec.glassTint);
    p->checkColours = _spec.checkColours;
    [self syncToSpec:*p];
    [_delegate garageSpecChanged:_spec refitCamera:YES];
  }
}

- (void)parametricPicked:(id)sender {
  (void)sender;
  if (_syncing) return;
  if (_spec.chassis != "icons_16w") _spec.chassis = "parametric";
  if (_spec.chassis == "parametric") {
    _spec.chassisParams.wheelbaseStuds = std::atoi(selectedId(_wbPop).c_str());
    _spec.chassisParams.axles = std::atoi(selectedId(_axlesPop).c_str());
  }
  _spec.chassisParams.rideHeightPlates = std::atoi(selectedId(_liftPop).c_str());
  _spec.chassisParams.wheelStyle = selectedId(_wheelStylePop);
  [self populateModulesForChassis:_spec.chassis];
  selectById(_frontPop, _spec.front);
  selectById(_cabinPop, _spec.cabin);
  selectById(_rearPop, _spec.rear);
  [_delegate garageSpecChanged:_spec refitCamera:YES];
}

- (void)modulePicked:(id)sender {
  (void)sender;
  if (_syncing) return;
  _spec.front = selectedId(_frontPop);
  _spec.cabin = selectedId(_cabinPop);
  _spec.rear = selectedId(_rearPop);
  _spec.wing = selectedId(_wingPop);
  const bool usesStreetCap = (_spec.chassis == "speed_champ" || _spec.chassis == "hotrod_drag" || _spec.chassis == "dragster_rail" ||
                              (_spec.chassis == "parametric" &&
                               (_spec.chassisParams.wheelStyle == "street" || _spec.chassisParams.wheelStyle == "staggered")));
  _spec.wheelFace = usesStreetCap ? selectedId(_wheelPop) : "";
  _spec.livery = selectedId(_liveryPop);
  _spec.drive = selectedId(_drivePop);
  [_delegate garageSpecChanged:_spec refitCamera:NO];
}

- (void)tuningPicked:(id)sender {
  (void)sender;
  if (_syncing) return;
  _spec.hoodMod = selectedId(_hoodPop);
  _spec.roofMod = selectedId(_roofPop);
  _spec.glassTint = selectedId(_glassPop);
  _spec.palette.glass = bm::gen::car8::glassColourForTint(_spec.glassTint);
  _spec.palette.headLens = std::atoi(selectedId(_headLensPop).c_str());
  _spec.palette.tailLens = std::atoi(selectedId(_tailLensPop).c_str());
  [_delegate garageSpecChanged:_spec refitCamera:NO];
}

- (void)palettePicked:(id)sender {
  (void)sender;
  if (_syncing) return;
  const std::string pid = selectedId(_palettePop);
  if (auto pal = bm::gen::car8::paletteByName(pid)) {
    _spec.palette = *pal;
    _spec.palette.glass = bm::gen::car8::glassColourForTint(_spec.glassTint);
    [self syncToSpec:_spec];
    [_delegate garageSpecChanged:_spec refitCamera:NO];
    return;
  }
  if (_corpusPalettes) {
    for (const auto& cp : *_corpusPalettes) {
      if (cp.id == pid) {
        _spec.palette = cp.palette;
        _spec.palette.glass = bm::gen::car8::glassColourForTint(_spec.glassTint);
        [self syncToSpec:_spec];
        [_delegate garageSpecChanged:_spec refitCamera:NO];
        return;
      }
    }
  }
}

- (void)paintSlotChanged:(id)sender {
  (void)sender;
  [self refreshSwatchHighlight];
}

- (void)swatchClicked:(NSButton*)sender {
  if (_syncing) return;
  const int code = static_cast<int>(sender.tag);
  switch (_paintSlotCtrl.selectedSegment) {
    case 0: _spec.palette.primary = code; break;
    case 1: _spec.palette.secondary = code; break;
    case 2: _spec.palette.accent = code; break;
    case 3: _spec.palette.trim = code; break;
    case 4: _spec.palette.interior = code; break;
    case 5: _spec.palette.rim = code; break;
    default: break;
  }
  [self refreshSwatchHighlight];
  _codeView.string = [NSString stringWithUTF8String:_spec.toJson().c_str()] ?: @"{}";
  [_delegate garageSpecChanged:_spec refitCamera:NO];
}

- (void)strictColoursToggled:(id)sender {
  (void)sender;
  if (_syncing) return;
  _spec.checkColours = (_strictColours.state == NSControlStateValueOn);
  [_delegate garageSpecChanged:_spec refitCamera:NO];
}

- (void)cameraBtnClicked:(NSButton*)sender {
  [_viewport setCameraPreset:static_cast<BmCarCameraPreset>(sender.tag)];
}

- (void)explodeSliderMoved:(NSSlider*)sender {
  const double v = sender.doubleValue;
  _explodeLbl.stringValue = [NSString stringWithFormat:@"Explode %.0f%%", v * 100.0];
  [_viewport setExplodedFactor:v];
}

- (void)turntableToggled:(NSSwitch*)sender { [_viewport setTurntable:(sender.state == NSControlStateValueOn)]; }
- (void)rtptToggled:(NSSwitch*)sender { [_viewport setRealtimePathTrace:(sender.state == NSControlStateValueOn)]; }
- (void)glassToggled:(NSSwitch*)sender { [_viewport setRaytracedGlass:(sender.state == NSControlStateValueOn)]; }
- (void)synthesizeClicked:(id)sender { (void)sender; [_delegate garageSynthesizeRequested:selectedId(_themePop)]; }
- (void)reloadRecipesClicked:(id)sender { (void)sender; [_delegate garageReloadRecipesRequested]; }
- (void)applyCodeClicked:(id)sender { (void)sender; [_delegate garageApplyBlueprintJsonRequested:std::string(_codeView.string.UTF8String)]; }
- (void)playClicked:(id)sender { (void)sender; [self setExplodedSlider:0.0]; [_delegate garagePlayBuildRequested]; }
- (void)saveBlueprintClicked:(id)sender { (void)sender; [_delegate garageSaveBlueprintRequested]; }
- (void)loadBlueprintClicked:(id)sender { (void)sender; [_delegate garageLoadBlueprintRequested]; }
- (void)scanCorpusClicked:(id)sender { (void)sender; [_delegate garageScanCorpusRequested]; }
- (void)exportMpdClicked:(id)sender { (void)sender; [_delegate garageExportMpdRequested]; }
- (void)exportBlClicked:(id)sender { (void)sender; [_delegate garageExportBrickLinkRequested]; }
- (void)exportPngClicked:(id)sender { (void)sender; [_delegate garageExportPngRequested]; }

@end
