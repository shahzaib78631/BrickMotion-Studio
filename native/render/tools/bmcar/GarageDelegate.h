#pragma once
#import <AppKit/AppKit.h>
#include <string>

struct BmCarLaunch {
  std::string preset = "supercar";
  std::string palette;
  std::string specPath;
  std::string chassis;
  int wheelbase = 0;
  int lift = -1;
  int axles = 0;
  std::string wheelStyle;
  std::string front, cabin, rear;
  std::string wing, livery, drive, hood, roof, glass;
  std::string headLens, tailLens;
  double exploded = 0.0;
  bool rtpt = false;
  bool turntable = false;
  std::string screenshotOut;
};

@interface GarageDelegate : NSObject <NSApplicationDelegate, NSWindowDelegate>
- (instancetype)initWithLaunch:(BmCarLaunch)launch;
@end
