#pragma once
// Next-Gen Tabbed Vehicle Design Workstation Panel for bmcar:
// 5 Studio Tabs (AI & DNA | Chassis | Sculpt | Paint | Inspect), visual 16-colour LEGO swatch grid,
// 248-car CarDNA Browser & Crossbreeder, Parametric Chassis controls, Live JSON/DSL hot-reload editor,
// Interior Cutaway & 120 FPS Exploded View, Undo/Redo, and physical/craftsmanship gate dashboard.
#import <AppKit/AppKit.h>

#include <string>
#include <vector>
#include "GarageSession.h"
#import "GarageViewport.h"

@protocol GaragePanelDelegate <NSObject>
- (void)garageSpecChanged:(const bm::gen::car8::CarSpec&)spec refitCamera:(BOOL)refit;
- (void)garageAiDesignRequested:(const std::string&)prompt dream:(BOOL)dream;
- (void)garagePhotoToCarRequested:(BOOL)dream;
- (void)garageDnaAdoptRequested:(const std::string&)dnaId;
- (void)garageDnaCrossbreedRequested:(const std::string&)donorA donorB:(const std::string&)donorB ratio:(double)ratio;
- (void)garageSynthesizeRequested:(const std::string&)theme;
- (void)garageReloadRecipesRequested;
- (void)garageUndoRequested;
- (void)garageRedoRequested;
- (void)garageApplyBlueprintJsonRequested:(const std::string&)jsonText;
- (void)garagePlayBuildRequested;
- (void)garageSaveBlueprintRequested;
- (void)garageLoadBlueprintRequested;
- (void)garageScanCorpusRequested;
- (void)garageExportMpdRequested;
- (void)garageExportBrickLinkRequested;
- (void)garageExportPngRequested;
@end

@interface GaragePanel : NSVisualEffectView
- (instancetype)initWithViewport:(GarageViewport*)viewport
                        delegate:(id<GaragePanelDelegate>)delegate
                  corpusPalettes:(const std::vector<bmcar::NamedPalette>*)corpusPalettes
                     dnaVehicles:(const std::vector<bmcar::DnaSummary>*)dnaVehicles
                      discovered:(const bmcar::DiscoveredRecipes*)discovered;
- (void)reloadCorpusPalettes:(const std::vector<bmcar::NamedPalette>*)corpusPalettes;
- (void)reloadDnaVehicles:(const std::vector<bmcar::DnaSummary>*)dnaVehicles;
- (void)reloadDiscoveredRecipes:(const bmcar::DiscoveredRecipes*)discovered;
- (void)setAiBusy:(BOOL)busy status:(NSString*)status;
- (void)syncToSpec:(const bm::gen::car8::CarSpec&)spec;
- (void)setExplodedSlider:(double)factor;
- (void)setUndoEnabled:(BOOL)canUndo redoEnabled:(BOOL)canRedo;
- (void)updateReportFromSession:(const bmcar::Session&)session buildError:(NSString*)error;
- (void)setPlayButtonTitle:(NSString*)title enabled:(BOOL)enabled;
@end
