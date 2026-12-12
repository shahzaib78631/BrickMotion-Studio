// bmcar: interactive native macOS Metal 3D LEGO vehicle builder & showroom garage.
#import <AppKit/AppKit.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#import "GarageDelegate.h"

int main(int argc, char** argv) {
  BmCarLaunch launch;
  for (int i = 1; i < argc; i++) {
    if (std::strcmp(argv[i], "--preset") == 0 && i + 1 < argc) launch.preset = argv[++i];
    else if (std::strcmp(argv[i], "--palette") == 0 && i + 1 < argc) launch.palette = argv[++i];
    else if (std::strcmp(argv[i], "--spec") == 0 && i + 1 < argc) launch.specPath = argv[++i];
    else if (std::strcmp(argv[i], "--chassis") == 0 && i + 1 < argc) launch.chassis = argv[++i];
    else if (std::strcmp(argv[i], "--wheelbase") == 0 && i + 1 < argc) launch.wheelbase = std::atoi(argv[++i]);
    else if (std::strcmp(argv[i], "--lift") == 0 && i + 1 < argc) launch.lift = std::atoi(argv[++i]);
    else if (std::strcmp(argv[i], "--axles") == 0 && i + 1 < argc) launch.axles = std::atoi(argv[++i]);
    else if (std::strcmp(argv[i], "--wheel-style") == 0 && i + 1 < argc) launch.wheelStyle = argv[++i];
    else if (std::strcmp(argv[i], "--front") == 0 && i + 1 < argc) launch.front = argv[++i];
    else if (std::strcmp(argv[i], "--cabin") == 0 && i + 1 < argc) launch.cabin = argv[++i];
    else if (std::strcmp(argv[i], "--rear") == 0 && i + 1 < argc) launch.rear = argv[++i];
    else if (std::strcmp(argv[i], "--wing") == 0 && i + 1 < argc) launch.wing = argv[++i];
    else if (std::strcmp(argv[i], "--livery") == 0 && i + 1 < argc) launch.livery = argv[++i];
    else if (std::strcmp(argv[i], "--drive") == 0 && i + 1 < argc) launch.drive = argv[++i];
    else if (std::strcmp(argv[i], "--hood") == 0 && i + 1 < argc) launch.hood = argv[++i];
    else if (std::strcmp(argv[i], "--roof") == 0 && i + 1 < argc) launch.roof = argv[++i];
    else if (std::strcmp(argv[i], "--glass") == 0 && i + 1 < argc) launch.glass = argv[++i];
    else if (std::strcmp(argv[i], "--head-lens") == 0 && i + 1 < argc) launch.headLens = argv[++i];
    else if (std::strcmp(argv[i], "--tail-lens") == 0 && i + 1 < argc) launch.tailLens = argv[++i];
    else if (std::strcmp(argv[i], "--exploded") == 0 && i + 1 < argc) launch.exploded = std::atof(argv[++i]);
    else if (std::strcmp(argv[i], "--rtpt") == 0) launch.rtpt = true;
    else if (std::strcmp(argv[i], "--turntable") == 0) launch.turntable = true;
    else if (std::strcmp(argv[i], "--screenshot") == 0 && i + 1 < argc) launch.screenshotOut = argv[++i];
    else if (std::strcmp(argv[i], "--help") == 0 || std::strcmp(argv[i], "-h") == 0) {
      std::printf(
          "usage: bmcar [--preset supercar|gt_coupe|jdm|rally|hypercar|classic_muscle|wedge_gt|wagon|police|\n"
          "                       lmp_lemans|cyber_interceptor|formula_f1|hotrod|top_fuel|offroad|camper_4x4|\n"
          "                       truck_6x6|cyber_truck|hover_spinner|baja_buggy|semi_rig]\n"
          "             [--palette <name>] [--spec <blueprint.car8.json>]\n"
          "             [--chassis id] [--wheelbase 8..16] [--lift 0..3] [--axles 2..4] [--wheel-style S]\n"
          "             [--front <mod>] [--cabin <mod>] [--rear <mod>]\n"
          "             [--wing gt|ducktail|rally|none] [--livery solid|stripe|two_tone]\n"
          "             [--hood stock|blower|scoops|twin_turbo] [--roof none|police|taxi|rack|scifi_array|baja_lights]\n"
          "             [--glass smoke|clear|blue|amber] [--head-lens clear|yellow|blue|red]\n"
          "             [--tail-lens red|afterburner|blue|green] [--exploded 0..1]\n"
          "             [--rtpt] [--turntable] [--screenshot <out.png>]\n");
      return 0;
    }
  }
  @autoreleasepool {
    NSApplication* app = NSApplication.sharedApplication;
    app.activationPolicy = launch.screenshotOut.empty()
                               ? NSApplicationActivationPolicyRegular
                               : NSApplicationActivationPolicyProhibited;
    GarageDelegate* delegate = [[GarageDelegate alloc] initWithLaunch:std::move(launch)];
    app.delegate = delegate;
    [app run];
  }
  return 0;
}
