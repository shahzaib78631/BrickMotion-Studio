//! The window around the viewport: title bar, ribbon, floating panels and the timeline.
pub mod about;
pub mod assembly_planes;
pub mod browser;
pub mod build_settings;
pub mod callout;
pub mod camera_lane;
pub mod camera_panel;
pub mod checks_panel;
pub mod confirm;
pub mod context_menu;
pub mod dope_sheet;
pub mod export_movie;
pub mod export_still;
pub mod fits_panel;
pub mod float_panel;
pub mod home;
pub mod joints;
pub mod keys_panel;
pub mod keys_track;
pub mod layout;
pub mod library;
pub mod look_panel;
pub mod loose_panel;
pub mod menu;
pub mod motion_panel;
pub mod naming;
pub mod navigator;
pub mod notices;
pub mod parts;
pub mod parts_lane;
pub mod path_group;
pub mod pauses;
pub mod preferences;
pub mod properties;
pub mod queue_panel;
pub mod replace;
pub mod ribbon;
pub mod rounding;
pub mod sheet;
pub mod side_build_panel;
pub mod side_builds;
pub mod sound;
pub mod staging;
pub mod steps;
pub mod studio;
pub mod swatches;
pub mod timeline;
pub mod titlebar;
pub mod transform;
pub mod tree;
pub mod viewbar;
pub mod widgets;

use egui::{
    Align2, Color32, CornerRadius, FontId, Frame, Margin, Rect, Response, Sense, Shadow, Stroke,
    Ui, Vec2, WidgetInfo,
};

use crate::BrickMotionApp;
use crate::commands::Command;
use crate::icons::{self, Icon};
use crate::theme::{SMALL, Theme};

/// The area between the title bar and the timeline: viewport, ribbon and floating panels.
pub fn central(ui: &mut Ui, app: &mut BrickMotionApp) {
    let t = app.theme;
    egui::CentralPanel::no_frame().show(ui, |ui| {
        let rect = ui.max_rect();
        let kind = layout::kind(app);
        ui.painter().rect_filled(
            rect,
            0.0,
            if kind == layout::Kind::Studio {
                t.bg0
            } else {
                t.bg1
            },
        );
        let playing = app.transport.state.playing;
        let planning = app.transport.busy() || app.transport.state.waiting_to_play;
        app.viewport.auto_key = (app.keys.auto_key
            && app.transport.clock() == crate::transport::Clock::Keyframes)
            .then(|| crate::viewport::AutoKey {
                frame: app.transport.key_frame(&app.transport.key_scene),
                key_submodel: app.keys.target().filter(|id| id.1).map(|id| id.0),
            });
        let timeline = if app.workspace == crate::Workspace::Animate {
            app.timeline.shown_height()
        } else {
            0.0
        };
        if app.panels.take_opened() {
            app.properties_page = properties::Page::Inspector;
        }
        let editing = !app.properties_page.is_settings()
            && (app.camera_selection.is_some()
                || app.panels.camera
                || keys_panel::is_open(app)
                || motion_panel::is_open(app)
                || side_build_panel::is_open(app)
                || joints::is_open(app)
                || look_panel::is_open(app)
                || queue_panel::is_open(app)
                || export_movie::is_open(app)
                || export_still::is_open(app)
                || checks_panel::is_open(app)
                || loose_panel::is_open(app)
                || fits_panel::is_open(app));
        // Studio: an editor or a Properties settings page brings the right column back.
        let regions = studio::regions(
            app,
            rect,
            timeline,
            editing || app.properties_page.is_settings(),
        );
        app.regions = Some(regions);
        let view = if regions.docked() {
            // The view region already ends above the timeline.
            crate::output_frame::sync(ui, app, regions.view, 0.0)
        } else {
            crate::output_frame::sync(ui, app, rect, timeline)
        };
        let path = crate::flight_path::handle_pointer(ui, app);
        let plane = assembly_planes::handle_pointer(ui, app);
        let way = crate::group_path::handle_pointer(ui, app);
        app.viewport.block_primary = path || way || plane || joints::handle_pointer(ui, app);
        app.viewport.suppress_rotate_gizmo = joints::owns_rotate_gizmo(app);
        app.viewport.suppress_auto_plan = app.joints.dragging() || app.assembly_planes.dragging();
        ui.scope_builder(egui::UiBuilder::new().max_rect(view), |ui| {
            ui.set_clip_rect(view);
            app.viewport.show(
                ui,
                &mut app.doc,
                &mut app.edit,
                &t,
                app.prefs.auto_plan,
                playing,
                planning,
            );
        });
        if let Some(c) = app.viewport.waiting_changed.take() {
            app.edited(c);
        }
        if let Some(pieces) = app.viewport.refused_staged.take() {
            crate::edit::refuse_staged(app, &pieces, crate::edit::StagedAsk::Move);
        }
        if let Some(resp) = app.viewport.response.take() {
            context_menu::show(app, &resp);
        }
        if let Some(piece) = app.viewport.double_clicked_piece.take() {
            if app.workspace == crate::Workspace::Animate {
                let start = app
                    .transport
                    .flights()
                    .iter()
                    .find(|f| f.piece == piece)
                    .map_or(0.0, |f| f.start);
                crate::flights::edit_flight(app, piece, start);
            } else {
                // In Build mode, double-clicking a piece inside a submodel opens that submodel.
                let sub = {
                    app.doc.session().select(&[piece], bm::SelectMode::Replace);
                    let snap = app.snapshot();
                    snap.described
                        .first()
                        .filter(|p| !p.submodel_path.is_empty())
                        .map(|p| {
                            p.submodel_path
                                .split('/')
                                .map(str::to_owned)
                                .collect::<Vec<_>>()
                        })
                };
                if let Some(path) = sub {
                    app.focus_submodel(&path);
                }
            }
        }
        crate::output_frame::paint(ui, app, regions.view);
        crate::flight_path::show(ui, app);
        crate::group_path::show(ui, app);
        joints::show(ui, app);
        assembly_planes::show_overlay(ui, app);
        // The ribbon floats over the top of the view; the other panels start below it.
        ribbon::show(ui, app, rect);
        submodel_breadcrumb(ui, app, rect);
        // Default: the panels float in `below`, the overlays keep to `safe` (both above the
        // timeline). Studio: each has its own docked column, the overlays keep to the viewport.
        let below = regions.panels;
        let safe = if regions.docked() {
            regions.view
        } else {
            Rect::from_min_max(rect.min, below.max)
        };
        if regions.docked() {
            studio::show(ui, app, &regions);
        }
        // Studio hides a column the user closed from its rail.
        if !regions.docked() || regions.left.is_some() {
            browser::show(ui, app, regions.browser);
        }
        // Floating editors take the top right under the navigator; Properties steps aside while one is open,
        // except when an explicit Properties settings page (Build Settings, Staging, Snap Sound) is active.
        let mut next_top = if regions.right.is_some() {
            below.top()
        } else {
            below.top() + navigator::CLEARANCE
        };
        if editing {
            checks_panel::show(ui, app, below, &mut next_top);
            loose_panel::show(ui, app, below, &mut next_top);
            fits_panel::show(ui, app, below, &mut next_top);
            joints::panel(ui, app, below, &mut next_top);
            // Look takes the edge from an export, which waits with its frame until Look closes.
            if !look_panel::is_open(app) {
                export_movie::show(ui, app, below, &mut next_top);
                export_still::show(ui, app, below, &mut next_top);
            }
            queue_panel::show(ui, app, below, &mut next_top);
            look_panel::show(ui, app, below, &mut next_top);
            motion_panel::show(ui, app, below, &mut next_top);
            side_build_panel::show(ui, app, below, &mut next_top);
            keys_panel::show(ui, app, below, &mut next_top);
            camera_panel::show(ui, app, below, &mut next_top);
        } else if !regions.docked() || regions.right.is_some() {
            properties::show(ui, app, below);
        }
        let nav_area = if regions.docked() {
            regions.view
        } else {
            below
        };
        navigator::show(ui, app, nav_area);
        callout::show(ui, app, safe);
        viewbar::show(ui, app, safe);
        notices::show(ui, app, safe);
        if app.workspace == crate::Workspace::Animate {
            timeline::show(ui, app, rect);
        }
    });
}

/// Floating breadcrumb chip shown at the top center when focused inside a submodel.
fn submodel_breadcrumb(ui: &mut Ui, app: &mut BrickMotionApp, area: Rect) {
    if !app.has_document {
        return;
    }
    let path = app.doc.session().focus_path();
    if path.is_empty() {
        return;
    }
    let t = app.theme;
    let mut target: Option<Vec<String>> = None;
    egui::Area::new(egui::Id::unique("submodel-breadcrumb"))
        .order(egui::Order::Middle)
        .anchor(Align2::CENTER_TOP, egui::vec2(0.0, ribbon::SPACE + 10.0))
        .constrain_to(area)
        .show(ui.ctx(), |ui| {
            float_frame(&t)
                .corner_radius(CornerRadius::same(8))
                .inner_margin(Margin::symmetric(10, 5))
                .show(ui, |ui| {
                    ui.horizontal(|ui| {
                        ui.spacing_mut().item_spacing.x = 6.0;
                        let root_btn = ui
                            .add(
                                egui::Button::new(
                                    egui::RichText::new("Main model").size(12.0).color(t.accent),
                                )
                                .frame(false),
                            )
                            .on_hover_cursor(egui::CursorIcon::PointingHand);
                        if root_btn.clicked() {
                            target = Some(Vec::new());
                        }
                        for (idx, seg) in path.iter().enumerate() {
                            ui.label(egui::RichText::new("›").size(12.0).color(t.text3));
                            let is_last = idx + 1 == path.len();
                            if is_last {
                                ui.label(
                                    egui::RichText::new(seg).strong().size(12.0).color(t.text1),
                                );
                            } else if ui
                                .add(
                                    egui::Button::new(
                                        egui::RichText::new(seg).size(12.0).color(t.accent),
                                    )
                                    .frame(false),
                                )
                                .on_hover_cursor(egui::CursorIcon::PointingHand)
                                .clicked()
                            {
                                target = Some(path[..=idx].to_vec());
                            }
                        }
                        ui.add_space(4.0);
                        if icon_button_tip(
                            ui,
                            &t,
                            Icon::Close,
                            "Exit Submodel",
                            "Return to Main model",
                            true,
                            false,
                            20.0,
                        )
                        .clicked()
                        {
                            target = Some(Vec::new());
                        }
                    });
                });
        });
    if let Some(p) = target {
        app.focus_submodel(&p);
    }
}

/// A floating panel over the viewport.
pub fn float_frame(t: &Theme) -> Frame {
    Frame::NONE
        .fill(t.float_fill())
        .stroke(Stroke::new(1.0, t.border2))
        .corner_radius(CornerRadius::same(10))
        .shadow(Shadow {
            offset: [0, 10],
            blur: 30,
            spread: 0,
            color: t.shade(90),
        })
}

/// A square icon button. Disabled buttons stay visible, dimmed, and keep their hover text.
pub fn icon_button(
    ui: &mut Ui,
    t: &Theme,
    i: Icon,
    label: &str,
    enabled: bool,
    on: bool,
    size: f32,
) -> Response {
    icon_button_tip(ui, t, i, label, label, enabled, on, size)
}

/// An icon button with its own hover text, for buttons that are disabled for a reason other
/// than not being built yet.
#[allow(clippy::too_many_arguments)]
pub fn icon_button_tip(
    ui: &mut Ui,
    t: &Theme,
    i: Icon,
    label: &str,
    tip: &str,
    enabled: bool,
    on: bool,
    size: f32,
) -> Response {
    let (rect, resp) = ui.allocate_exact_size(
        Vec2::splat(size),
        if enabled {
            Sense::click()
        } else {
            Sense::hover()
        },
    );
    resp.widget_info(|| WidgetInfo::selected(egui::Role::Button, enabled, on, label));
    let hovered = enabled && resp.hovered();
    if on {
        ui.painter().rect_filled(rect, t.radius, t.accent_bg());
    } else if hovered {
        ui.painter().rect_filled(rect, t.radius, t.bg3);
    }
    let tint = if on {
        t.accent
    } else if !enabled {
        t.text3
    } else if hovered {
        t.text1
    } else {
        t.text2
    };
    icons::paint(ui, i, rect, 16.0, tint);
    let resp = resp.on_hover_text(tip);
    if enabled {
        resp
    } else {
        resp.on_hover_cursor(egui::CursorIcon::Default)
    }
}

/// The hover card of a ribbon tool: title, shortcut and what it does.
pub fn hover_card(resp: Response, t: &Theme, c: &Command) -> Response {
    resp.on_hover_ui(|ui| {
        ui.set_max_width(260.0);
        ui.horizontal(|ui| {
            ui.label(egui::RichText::new(c.title).strong().color(t.text1));
            if let Some(k) = c.keys {
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    kbd(ui, t, k)
                });
            }
        });
        ui.label(egui::RichText::new(c.tip).color(t.text2));
    })
}

/// A keyboard shortcut in a small outlined box.
pub fn kbd(ui: &mut Ui, t: &Theme, text: &str) -> Response {
    let galley = ui
        .painter()
        .layout_no_wrap(text.to_owned(), FontId::proportional(11.0), t.text3);
    let (rect, resp) = ui.allocate_exact_size(galley.size() + Vec2::new(10.0, 2.0), Sense::hover());
    ui.painter().rect_stroke(
        rect,
        4.0,
        Stroke::new(1.0, t.border2),
        egui::StrokeKind::Inside,
    );
    ui.painter()
        .galley(rect.center() - galley.size() / 2.0, galley, t.text3);
    resp
}

/// Text painted at `pos` without taking layout space.
pub fn text(ui: &Ui, pos: egui::Pos2, anchor: Align2, s: &str, size: f32, color: Color32) -> Rect {
    ui.painter()
        .text(pos, anchor, s, FontId::proportional(size), color)
}

/// A small dimmed caption.
pub fn caption(s: &str, t: &Theme) -> egui::RichText {
    egui::RichText::new(s).size(SMALL).color(t.text3)
}
