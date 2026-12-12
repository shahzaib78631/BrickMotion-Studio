//! The live Build timeline: transport header, ruler with scrubbing and orange playhead,
//! Sequence trim strip, Step runs, editable Pause holds, Submodel lanes, and Snaps ticks.
use std::collections::{HashMap, HashSet};
use std::time::{Duration, Instant};

use bm::playback::{PlanState, Segment};
use bm::timeline::{TimelineView, tick_interval};
use egui::{
    Align, Align2, Area, Color32, CornerRadius, CursorIcon, FontId, Id, Key, Layout, Margin, Order,
    Rect, RichText, Sense, Stroke, StrokeKind, Ui, UiBuilder, WidgetInfo, pos2, vec2,
};

use super::widgets::{SliderEvent, slider_row};
use super::{float_frame, icon_button, icon_button_tip, menu};
use crate::BrickMotionApp;
use crate::commands::{enabled, find};
use crate::icons::{self, Icon};
use crate::theme::Theme;
use crate::transport::Clock;

const HEAD_W: f32 = 248.0;
const HEADER_H: f32 = 40.0;
const RULER_H: f32 = 26.0;
const TRACK_H: f32 = 32.0;
const SEQ_H: f32 = 28.0;
const STEPS_H: f32 = 34.0;
const PAUSE_H: f32 = 26.0;
const PARTS_PLACEHOLDER_H: f32 = 32.0;
const RATES: [f64; 6] = [0.25, 0.5, 1.0, 1.5, 2.0, 4.0];

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Track {
    Camera,
    Build,
    Keys,
    Snaps,
}

#[derive(Clone, Debug)]
pub enum TimelineDrag {
    Scrub,
    /// A camera key dragged along its lane; it moves once, on release.
    CameraKey {
        clock: bm::camera::CameraClock,
        id: String,
        start_x: f32,
        original: f64,
        seconds: f64,
    },
    /// Picked keys of the chosen object, retimed once on release.
    Keys {
        picks: Vec<(bm::keys::KeyChannel, i32)>,
        start_x: f32,
        offset: i32,
    },
    /// Picked frames on Keys rows, moved once on release.
    KeyRows {
        picks: Vec<(u32, bool, i32)>,
        start_x: f32,
        offset: i32,
    },
    Hold {
        run: usize,
        step: usize,
        start_x: f32,
        original: f64,
        seconds: f64,
    },
    /// A step dragged to another place; it moves once, on release. `at` is the gap it goes in.
    Step {
        step: usize,
        at: Option<usize>,
    },
    /// A step's end dragged: its flights take `seconds` in all, at `time` times their own.
    StepTime {
        run: usize,
        step: usize,
        start_x: f32,
        original: f64,
        from_time: f64,
        time: f64,
    },
    Trim {
        segment: Segment,
        start_x: f32,
        original: f64,
        seconds: f64,
    },
    Arrival {
        pieces: Vec<u32>,
        start_x: f32,
        target: Option<bm::timeline::ArrivalTarget>,
    },
}

pub struct TimelineState {
    pub view: TimelineView,
    pub open: HashSet<Track>,
    pub scrubbing: bool,
    pub follows_playhead: bool,
    pub drag: Option<TimelineDrag>,
    /// The card's full height; `shown_height` is what it takes up now.
    pub height: f32,
    /// Only the header shows: the clock, the time and the transport.
    pub minimized: bool,
    /// What the Side builds lanes have added to `height`, so they never push the Parts lane out of sight.
    side_build_height: f32,
    pub show_diagnostics: bool,
    focused_hold: Option<(usize, usize)>,
    pub last_lanes_rect: Option<Rect>,
    pub last_ruler_rect: Option<Rect>,
    pub last_camera_rect: Option<Rect>,
    pub last_parts_rect: Option<Rect>,
    pub last_frame_time: Duration,
    pub parts_lane: super::parts_lane::PartsLane,
}

impl Default for TimelineState {
    fn default() -> Self {
        let mut open = HashSet::new();
        open.insert(Track::Build);
        open.insert(Track::Keys);
        Self {
            view: TimelineView::default(),
            open,
            scrubbing: false,
            follows_playhead: true,
            drag: None,
            height: 300.0,
            minimized: false,
            side_build_height: 0.0,
            show_diagnostics: false,
            focused_hold: None,
            last_lanes_rect: None,
            last_ruler_rect: None,
            last_camera_rect: None,
            last_parts_rect: None,
            last_frame_time: Duration::ZERO,
            parts_lane: super::parts_lane::PartsLane::default(),
        }
    }
}

pub fn format_timecode(seconds: f64, fps: f64) -> String {
    let fps = fps.max(1.0);
    let total_frames = (seconds.max(0.0) * fps).round() as u64;
    let f_per_s = fps.round().max(1.0) as u64;
    let frames = total_frames % f_per_s;
    let total_secs = total_frames / f_per_s;
    let secs = total_secs % 60;
    let mins = total_secs / 60;
    format!("{mins:02}:{secs:02}:{frames:02}")
}

pub fn format_ruler(seconds: f64) -> String {
    let total = seconds.max(0.0).round() as u64;
    let mins = total / 60;
    let secs = total % 60;
    format!("{mins}:{secs:02}")
}

fn format_rate(r: f64) -> String {
    if (r - r.round()).abs() < 1e-6 {
        format!("{}×", r.round() as i32)
    } else if ((r * 10.0) - (r * 10.0).round()).abs() < 1e-6 {
        format!("{r:.1}×")
    } else {
        format!("{r:.2}×")
    }
}

pub fn show(ui: &mut Ui, app: &mut BrickMotionApp, area: Rect) {
    let frame_t0 = Instant::now();
    let t = app.theme;

    let max_h = (area.height() - super::ribbon::SPACE - 120.0).clamp(180.0, 520.0);
    if app.transport.lanes.is_some() {
        let scheduled_h: f32 = RowLayout::from_app(app)
            .submodel_lanes
            .iter()
            .filter(|(scheduled, _, _)| *scheduled)
            .map(|(_, _, packed)| super::side_builds::lane_height(packed.rows))
            .sum();
        let extra = scheduled_h.min(super::side_builds::lane_height(3));
        app.timeline.height += extra - app.timeline.side_build_height;
        app.timeline.side_build_height = extra;
    }
    let minimized = app.timeline.minimized;
    let h = if minimized {
        HEADER_H
    } else {
        app.timeline.height.clamp(180.0, max_h)
    };
    let w = (area.width() - 16.0).max(320.0);
    let card_pos = pos2(
        area.left() + 8.0,
        (area.bottom() - h - 8.0).max(area.top() + super::ribbon::SPACE + 8.0),
    );

    Area::new(Id::unique("timeline"))
        .order(Order::Middle)
        .fixed_pos(card_pos)
        .constrain(false)
        .show(ui.ctx(), |ui| {
            let full = Rect::from_min_size(card_pos, vec2(w, h));
            ui.set_min_size(full.size());
            ui.set_max_size(full.size());
            let line = Stroke::new(1.0, t.border);
            let card = super::float_frame(&t);
            ui.painter()
                .add(card.shadow.as_shape(full, card.corner_radius));
            ui.painter().rect(
                full,
                card.corner_radius,
                card.fill,
                card.stroke,
                StrokeKind::Inside,
            );

            if minimized {
                header_row(ui, app, full);
                return;
            }

            // Top-edge vertical resize grip.
            let grip = Rect::from_min_size(full.min, vec2(full.width(), 6.0));
            let grip_resp = ui
                .interact(grip, ui.scope_id().with("tl-resize"), Sense::drag())
                .on_hover_cursor(CursorIcon::ResizeVertical);
            if grip_resp.dragged() {
                app.timeline.height =
                    (app.timeline.height - grip_resp.drag_delta().y).clamp(180.0, max_h);
            }

            let header = Rect::from_min_size(full.min, vec2(full.width(), HEADER_H));
            ui.painter()
                .hline(full.x_range().shrink(1.0), header.bottom() - 0.5, line);
            header_row(ui, app, header);

            let body = Rect::from_min_max(pos2(full.left(), header.bottom()), full.max);
            let heads = Rect::from_min_max(body.min, pos2(body.left() + HEAD_W, body.bottom()));
            ui.painter()
                .vline(heads.right() - 0.5, body.y_range(), line);
            let lanes = Rect::from_min_max(pos2(heads.right(), body.top()), body.max);
            app.timeline.last_lanes_rect = Some(lanes);
            app.timeline.view.viewport_width = lanes.width().max(1.0) as f64;

            timeline_body(ui, app, heads, lanes);
        });

    if app.timeline.show_diagnostics {
        diagnostics_popover(ui, app);
    }

    app.timeline.last_frame_time = frame_t0.elapsed();
}

fn header_row(ui: &mut Ui, app: &mut BrickMotionApp, r: Rect) {
    let t = app.theme;
    let has_pieces = app.piece_count() > 0;
    let keyframes = app.transport.clock() == Clock::Keyframes;
    let ready = app.transport.ready() && !keyframes;
    let dur = app.transport.duration();
    let can_nav = if keyframes {
        dur > 0.0
    } else {
        ready || app.transport.stale_shown()
    };
    let cur = app.transport.time();
    let fps = app.transport.clock_fps();

    let minimized = app.timeline.minimized;
    // Left: disabled M8 editing tools, over the track heads they go with.
    let left_r = Rect::from_min_size(r.min + vec2(10.0, 6.0), vec2(HEAD_W - 14.0, 28.0));
    if !minimized {
        ui.scope_builder(UiBuilder::new().max_rect(left_r), |ui| {
            ui.horizontal(|ui| {
                ui.spacing_mut().item_spacing.x = 6.0;
                icon_button(ui, &t, Icon::Cursor, "Select", false, false, 28.0);
                icon_button(ui, &t, Icon::Razor, "Split", false, false, 28.0);
                icon_button(ui, &t, Icon::Magnet, "Snapping", false, false, 28.0);
                icon_button(ui, &t, Icon::Marker, "Add Marker", false, false, 28.0);
            });
        });
    }

    // Centre: clock switch, timecode, Start / Play-Pause / End, duration.
    let c = r.center();
    if has_pieces {
        let switch_r = Rect::from_min_size(pos2(c.x - 330.0, c.y - 13.0), vec2(152.0, 26.0));
        if let Some(clock) = clock_switch(ui, &t, switch_r, app.transport.clock()) {
            app.cancel_placement();
            if let Some(vp) = app.doc.viewport() {
                app.transport.set_clock(vp, clock);
            }
        }
    }
    let mono = FontId::monospace(13.0);
    ui.painter().text(
        pos2(c.x - 68.0, c.y),
        Align2::RIGHT_CENTER,
        format_timecode(cur, fps),
        mono,
        t.text1,
    );

    // Jump to Start
    let prev_r = Rect::from_center_size(c + vec2(-36.0, 0.0), vec2(28.0, 28.0));
    ui.scope_builder(UiBuilder::new().max_rect(prev_r), |ui| {
        if icon_button_tip(
            ui,
            &t,
            Icon::Prev,
            "Jump to Start",
            "Jump to Start (Home)",
            ready,
            false,
            28.0,
        )
        .clicked()
        {
            app.requested.push("transport.start");
        }
    });

    // Play / Pause circle
    let playing = app.transport.state.playing || app.transport.state.waiting_to_play;
    let play_r = Rect::from_center_size(c, vec2(32.0, 32.0));
    let play_resp = ui.interact(
        play_r,
        ui.scope_id().with("tl-play"),
        if has_pieces {
            Sense::click()
        } else {
            Sense::hover()
        },
    );
    let play_label = if playing { "Pause" } else { "Play" };
    play_resp.widget_info(|| WidgetInfo::labeled(egui::Role::Button, has_pieces, play_label));
    let circle_fill = if !has_pieces {
        t.bg3
    } else if play_resp.hovered() {
        t.knob
    } else {
        t.text1
    };
    ui.painter()
        .circle_filled(play_r.center(), 15.0, circle_fill);
    icons::paint(
        ui,
        if playing { Icon::Pause } else { Icon::Play },
        play_r,
        14.0,
        if has_pieces { t.bg0 } else { t.text3 },
    );
    if play_resp
        .on_hover_text(format!("{play_label} (Space)"))
        .clicked()
        && has_pieces
    {
        app.requested.push("transport.play");
    }

    // Jump to End
    let next_r = Rect::from_center_size(c + vec2(36.0, 0.0), vec2(28.0, 28.0));
    ui.scope_builder(UiBuilder::new().max_rect(next_r), |ui| {
        if icon_button_tip(
            ui,
            &t,
            Icon::Next,
            "Jump to End",
            "Jump to End (End)",
            ready,
            false,
            28.0,
        )
        .clicked()
        {
            app.requested.push("transport.end");
        }
    });

    ui.painter().text(
        pos2(c.x + 68.0, c.y),
        Align2::LEFT_CENTER,
        format_timecode(dur, fps),
        FontId::monospace(12.0),
        t.text3,
    );

    // Right: Auto Key & Curves (on Keyframes clock), rate menu, Loop, Fit, zoom - / slider / +, overflow ⋯ menu.
    let right_r = Rect::from_min_max(
        pos2(c.x + 140.0, r.top() + 4.0),
        pos2(r.right() - 8.0, r.bottom() - 4.0),
    );
    ui.scope_builder(
        UiBuilder::new()
            .max_rect(right_r)
            .layout(Layout::right_to_left(Align::Center)),
        |ui| {
            ui.spacing_mut().item_spacing.x = 4.0;

            let (icon, label) = if minimized {
                (Icon::Up, "Expand Timeline")
            } else {
                (Icon::Down, "Minimize Timeline")
            };
            if icon_button_tip(
                ui,
                &t,
                icon,
                label,
                &format!("{label} (T)"),
                true,
                false,
                24.0,
            )
            .clicked()
            {
                app.requested.push("view.timeline");
            }

            // ⋯ overflow menu
            ui.menu_button(RichText::new("⋯").size(15.0).color(t.text2), |ui| {
                timeline_overflow_menu(ui, app);
            });

            if !minimized {
                // Zoom +
                let can_zoom_in = can_nav && app.timeline.view.zoom < 64.0 - 1e-3;
                if icon_button_tip(
                    ui,
                    &t,
                    Icon::Plus,
                    "Zoom In",
                    "Zoom Timeline In",
                    can_zoom_in,
                    false,
                    24.0,
                )
                .clicked()
                {
                    app.timeline.view.zoom_by(1.6, cur, dur);
                }

                // Zoom slider (log scale 1..=64)
                let (trk_slot, trk_resp) = ui.allocate_exact_size(
                    vec2(64.0, 20.0),
                    if can_nav {
                        Sense::click_and_drag()
                    } else {
                        Sense::hover()
                    },
                );
                let trk = Rect::from_center_size(trk_slot.center(), vec2(58.0, 3.0));
                let primary_down = ui.input(|i| i.pointer.primary_down());
                if can_nav
                    && ((primary_down && trk_resp.is_pointer_button_down_on())
                        || trk_resp.dragged()
                        || trk_resp.clicked())
                    && let Some(pos) = trk_resp.interact_pointer_pos()
                {
                    let f = ((pos.x - trk.left()) / trk.width().max(1.0)).clamp(0.0, 1.0) as f64;
                    let target_zoom = 64.0_f64.powf(f);
                    let factor = target_zoom / app.timeline.view.zoom.max(1e-6);
                    app.timeline.view.zoom_by(factor, cur, dur);
                }
                ui.painter().rect_filled(trk, 1.5, t.border2);
                let frac =
                    (app.timeline.view.zoom.max(1.0).ln() / 64.0_f64.ln()).clamp(0.0, 1.0) as f32;
                let kx = trk.left() + frac * trk.width();
                ui.painter().rect_filled(
                    Rect::from_min_max(trk.min, pos2(kx, trk.bottom())),
                    1.5,
                    if can_nav { t.accent } else { t.text3 },
                );
                ui.painter().circle_filled(
                    pos2(kx, trk.center().y),
                    5.0,
                    if can_nav { t.text1 } else { t.text3 },
                );

                // Zoom −
                let can_zoom_out = can_nav && app.timeline.view.zoom > 1.0 + 1e-3;
                if icon_button_tip(
                    ui,
                    &t,
                    Icon::Minus,
                    "Zoom Out",
                    "Zoom Timeline Out",
                    can_zoom_out,
                    false,
                    24.0,
                )
                .clicked()
                {
                    app.timeline.view.zoom_by(1.0 / 1.6, cur, dur);
                }

                // Fit button
                let fit_label = if (app.timeline.view.zoom - 1.0).abs() < 0.01 {
                    "Fit".to_owned()
                } else {
                    format!("{}%", (app.timeline.view.zoom * 100.0).round() as i32)
                };
                let fit_btn = ui.add_enabled(
                    can_nav,
                    egui::Button::new(RichText::new(fit_label).size(11.5).color(if can_nav {
                        t.text2
                    } else {
                        t.text3
                    }))
                    .frame(false)
                    .min_size(vec2(34.0, 24.0)),
                );
                fit_btn.widget_info(|| {
                    WidgetInfo::labeled(egui::Role::Button, can_nav, "Fit Timeline")
                });
                if fit_btn.on_hover_text("Fit the entire timeline").clicked() {
                    app.timeline.view.fit();
                }
            }

            // Loop toggle
            let loop_on = app.transport.looping;
            if icon_button_tip(
                ui,
                &t,
                Icon::Loop,
                "Loop Playback",
                "Loop Playback",
                true,
                loop_on,
                26.0,
            )
            .clicked()
                && let Some(vp) = app.doc.viewport()
            {
                app.transport.set_looping(vp, !loop_on);
            }

            // Playback rate menu
            let rate_txt = format_rate(app.transport.rate);
            ui.menu_button(RichText::new(rate_txt).size(11.5).color(t.text2), |ui| {
                for r in RATES {
                    let chosen = (app.transport.rate - r).abs() < 1e-6;
                    if ui.selectable_label(chosen, format_rate(r)).clicked() {
                        if let Some(vp) = app.doc.viewport() {
                            app.transport.set_rate(vp, r);
                        }
                        ui.close();
                    }
                }
            });

            if keyframes {
                ui.add_space(4.0);
                // Curves (disabled, m5-rulings.md)
                let curves_btn = ui
                    .add_enabled(
                        false,
                        egui::Button::new(RichText::new("Curves").size(11.5).color(t.text3))
                            .fill(t.ink(8))
                            .stroke(Stroke::new(0.5, t.border))
                            .corner_radius(6)
                            .min_size(vec2(52.0, 24.0)),
                    )
                    .on_disabled_hover_text("The curve editor comes in a later milestone");
                curves_btn.widget_info(|| WidgetInfo::labeled(egui::Role::Button, false, "Curves"));

                // Auto Key red record toggle (m5-rulings.md)
                let on = app.keys.auto_key;
                let red = t.danger;
                let (ak_r, ak_resp) = ui.allocate_exact_size(vec2(78.0, 24.0), Sense::click());
                ak_resp
                    .widget_info(|| WidgetInfo::selected(egui::Role::Button, true, on, "Auto Key"));
                let fill = if on {
                    Theme::alpha(t.danger, 44)
                } else if ak_resp.hovered() {
                    t.bg3
                } else {
                    t.ink(12)
                };
                let stroke = Stroke::new(1.0, if on { red } else { t.border });
                ui.painter().rect(
                    ak_r,
                    CornerRadius::same(6),
                    fill,
                    stroke,
                    StrokeKind::Inside,
                );
                let dot_c = pos2(ak_r.left() + 13.0, ak_r.center().y);
                ui.painter().circle_filled(
                    dot_c,
                    4.0,
                    if on { red } else { red.gamma_multiply(0.55) },
                );
                ui.painter().text(
                    pos2(ak_r.left() + 23.0, ak_r.center().y),
                    Align2::LEFT_CENTER,
                    "Auto Key",
                    FontId::proportional(11.5),
                    if on { t.text1 } else { t.text2 },
                );
                if ak_resp
                    .on_hover_cursor(CursorIcon::PointingHand)
                    .on_hover_text("Record Move and Rotate gizmo drags as keys at the playhead")
                    .clicked()
                {
                    app.keys.auto_key = !on;
                }
            }
        },
    );
}

/// The Build | Keyframes clock switch (m5-rulings.md): returns the clock picked this frame.
fn clock_switch(ui: &mut Ui, t: &Theme, r: Rect, clock: Clock) -> Option<Clock> {
    let p = ui.painter();
    p.rect_filled(r, 7.0, t.ink(18));
    let inner = r.shrink(2.0);
    let options = [
        (Clock::Build, "Build", 58.0),
        (Clock::Keyframes, "Keyframes", inner.width() - 58.0),
    ];
    let mut x = inner.left();
    let mut picked = None;
    for (value, label, w) in options {
        let seg = Rect::from_min_size(pos2(x, inner.top()), vec2(w, inner.height()));
        x += w;
        let resp = ui.interact(seg, ui.scope_id().with(("tl-clock", label)), Sense::click());
        let on = clock == value;
        resp.widget_info(|| {
            WidgetInfo::selected(egui::Role::RadioButton, true, on, format!("{label} clock"))
        });
        if on {
            ui.painter().rect_filled(seg, 5.5, t.ink(44));
        } else if resp.hovered() {
            ui.painter().rect_filled(seg, 5.5, t.ink(12));
        }
        ui.painter().text(
            seg.center(),
            Align2::CENTER_CENTER,
            label,
            FontId::proportional(11.5),
            if on { t.text1 } else { t.text2 },
        );
        if resp.clicked() && !on {
            picked = Some(value);
        }
    }
    picked
}

fn timeline_overflow_menu(ui: &mut Ui, app: &mut BrickMotionApp) {
    let ctx = app.ctx();
    for (id, label) in [
        ("video.plan_build", "Plan Build"),
        ("video.regenerate", "Rebuild"),
        ("video.standard_preview", "Try Standard Preview"),
        ("video.order", "Regenerate Build Steps"),
    ] {
        let on = find(id).is_some_and(|c| enabled(c, &ctx));
        if ui.add_enabled(on, egui::Button::new(label)).clicked() {
            app.requested.push(id);
            ui.close();
        }
    }
    ui.separator();
    if ui
        .checkbox(&mut app.prefs.play_snap_sounds, "Play snap sounds")
        .changed()
    {
        let _ = app.prefs.save(&app.support);
    }
    if ui
        .checkbox(&mut app.prefs.auto_plan, "Plan automatically")
        .changed()
    {
        let _ = app.prefs.save(&app.support);
        app.apply_viewport_prefs();
    }
    ui.checkbox(&mut app.timeline.follows_playhead, "Follow playhead");
}

impl TimelineState {
    /// How much of the view's foot the card takes: just its header while minimized.
    pub fn shown_height(&self) -> f32 {
        if self.minimized {
            HEADER_H
        } else {
            self.height
        }
    }

    /// Minimizes the card to its header, or puts it back as it was.
    pub fn set_minimized(&mut self, on: bool) {
        if on {
            // Nothing out of sight may keep a drag or answer ⌫.
            self.drag = None;
            self.scrubbing = false;
            self.focused_hold = None;
            self.last_lanes_rect = None;
            self.last_ruler_rect = None;
            self.last_camera_rect = None;
            self.last_parts_rect = None;
        }
        self.minimized = on;
    }
}

/// Which row heights appear under the ruler for both the track heads and the lanes.
struct RowLayout {
    build_open: bool,
    /// (joined first, depth, packed sub-rows), the joined ones first.
    submodel_lanes: Vec<(bool, i32, super::side_builds::PackedLane)>,
    parts_h: f32,
}

impl RowLayout {
    fn from_app(app: &mut BrickMotionApp) -> Self {
        let build_open = app.timeline.open.contains(&Track::Build) && app.transport.lanes.is_some();
        let mut submodel_lanes: Vec<(bool, i32, super::side_builds::PackedLane)> = app
            .transport
            .lanes
            .as_ref()
            .map(|l| {
                let mut ds: Vec<(bool, i32)> =
                    l.submodels.iter().map(|s| (s.scheduled, s.depth)).collect();
                ds.sort_unstable_by_key(|&(scheduled, depth)| (!scheduled, depth));
                ds.dedup();
                ds.into_iter()
                    .map(|(scheduled, depth)| {
                        let packed = super::side_builds::pack_lane(&l.submodels, scheduled, depth);
                        (scheduled, depth, packed)
                    })
                    .collect()
            })
            .unwrap_or_default();
        let parts_h = if build_open && let Some(tl) = app.transport.timeline.clone() {
            let transport = &app.transport;
            app.timeline.parts_lane.ensure_layout(
                &tl,
                &app.timeline.view,
                &transport.pins,
                transport.remap_tag(),
                |p| transport.current_piece(p),
            );
            app.timeline.parts_lane.height()
        } else {
            PARTS_PLACEHOLDER_H
        };
        if !build_open {
            submodel_lanes.clear();
        }
        Self {
            build_open,
            submodel_lanes,
            parts_h,
        }
    }
}

fn timeline_body(ui: &mut Ui, app: &mut BrickMotionApp, heads: Rect, lanes: Rect) {
    let t = app.theme;
    let row_sep = Stroke::new(1.0, t.bg2);

    // Top ruler row (26 px), fixed above the scrollable tracks.
    let head_ruler = Rect::from_min_size(heads.min, vec2(heads.width(), RULER_H));
    let lane_ruler = Rect::from_min_size(lanes.min, vec2(lanes.width(), RULER_H));
    app.timeline.last_ruler_rect = Some(lane_ruler);
    ui.painter().hline(
        head_ruler.x_range(),
        head_ruler.bottom() - 0.5,
        Stroke::new(1.0, t.border),
    );
    ui.painter().hline(
        lane_ruler.x_range(),
        lane_ruler.bottom() - 0.5,
        Stroke::new(1.0, t.border),
    );

    // Handle ruler zoom/pan, scrub, follow playhead, and global drag release (Review Focus 5).
    let dur = app.transport.duration();
    let keyframes = app.transport.clock() == Clock::Keyframes;
    let can_nav = (keyframes || app.transport.ready() || app.transport.stale_shown()) && dur > 0.0;
    handle_navigation_and_drags(ui, app, lanes, lane_ruler, dur, can_nav);
    paint_ruler(ui, app, lane_ruler, dur, can_nav);

    // Below the ruler: Failed state replaces lanes with the single error row (m4-rulings.md).
    let tracks_body = Rect::from_min_max(pos2(heads.left(), head_ruler.bottom()), lanes.max);
    let tracks_lanes = Rect::from_min_max(pos2(lanes.left(), lane_ruler.bottom()), lanes.max);

    if keyframes {
        keyframes_body(ui, app, tracks_body, heads.width(), lanes.width(), row_sep);
        // Shade frames outside the key scene (m5-rulings.md).
        if dur > 0.0 {
            let x0 = lanes.left() + app.timeline.view.screen_x(0.0, dur) as f32;
            let x1 = lanes.left() + app.timeline.view.screen_x(dur, dur) as f32;
            let shade = t.shade(64);
            let sp = ui.painter_at(tracks_lanes);
            if x0 > tracks_lanes.left() {
                sp.rect_filled(
                    Rect::from_min_max(
                        tracks_lanes.min,
                        pos2(x0.min(tracks_lanes.right()), tracks_lanes.bottom()),
                    ),
                    0.0,
                    shade,
                );
            }
            if x1 < tracks_lanes.right() {
                sp.rect_filled(
                    Rect::from_min_max(
                        pos2(x1.max(tracks_lanes.left()), tracks_lanes.top()),
                        tracks_lanes.max,
                    ),
                    0.0,
                    shade,
                );
            }
            paint_playhead(ui, app, lanes, dur);
        }
        return;
    }

    if app.transport.state.plan == PlanState::Failed {
        draw_collapsed_heads(
            ui,
            app,
            Rect::from_min_max(pos2(heads.left(), head_ruler.bottom()), heads.max),
            row_sep,
        );
        failed_row(ui, app, tracks_lanes);
        return;
    }

    if app.transport.lanes.is_none() {
        draw_collapsed_heads(
            ui,
            app,
            Rect::from_min_max(pos2(heads.left(), head_ruler.bottom()), heads.max),
            row_sep,
        );
        empty_placeholder(ui, app, tracks_lanes);
        return;
    }

    let layout = RowLayout::from_app(app);

    // Synchronized vertical scroll for track heads + lanes together.
    ui.scope_builder(UiBuilder::new().max_rect(tracks_body), |ui| {
        egui::ScrollArea::vertical()
            .id_salt("tl-tracks-scroll")
            .auto_shrink([false, false])
            .show(ui, |ui| {
                ui.spacing_mut().item_spacing = vec2(0.0, 0.0);

                // 1. Camera (collapsed)
                let (hr, lr) = split_rects(ui, heads.width(), lanes.width(), TRACK_H, row_sep);
                camera_head(ui, app, hr, bm::camera::CameraClock::Build);
                super::camera_lane::show(ui, app, lr, dur, Clock::Build);

                // 2. Build header row
                let has_diag = app.transport.standard_preview()
                    || !app.transport.notes().is_empty()
                    || app
                        .transport
                        .lanes
                        .as_ref()
                        .is_some_and(|l| !l.diagnostics.is_empty());
                let diag_count = app
                    .transport
                    .lanes
                    .as_ref()
                    .map_or(0, |l| l.diagnostics.len());
                let diag_badge = if has_diag {
                    Some(if app.transport.standard_preview() {
                        "Standard Preview".to_owned()
                    } else if diag_count > 0 {
                        format!("{diag_count} flagged")
                    } else {
                        "Build Notes".to_owned()
                    })
                } else {
                    None
                };
                let mut toggle_build = false;
                let mut toggle_diag = false;
                split_row(
                    ui,
                    heads.width(),
                    lanes.width(),
                    TRACK_H,
                    row_sep,
                    |ui, hr| {
                        let (toggled, diag_clicked) = track_head(
                            ui,
                            &t,
                            hr,
                            Icon::Layers,
                            "Build",
                            true,
                            layout.build_open,
                            diag_badge.as_deref(),
                        );
                        toggle_build = toggled;
                        toggle_diag = diag_clicked;
                    },
                    |_ui, _lr| {},
                );
                if toggle_build && !app.timeline.open.remove(&Track::Build) {
                    app.timeline.open.insert(Track::Build);
                }
                if toggle_diag {
                    app.timeline.show_diagnostics = !app.timeline.show_diagnostics;
                }

                // Build sub-lanes when open
                if layout.build_open {
                    let sub_bg = Theme::alpha(t.bg0, 200);

                    // 2a. Sequence
                    split_row(
                        ui,
                        heads.width(),
                        lanes.width(),
                        SEQ_H,
                        row_sep,
                        |ui, hr| sub_head(ui, &t, hr, sub_bg, "Sequence"),
                        |ui, lr| {
                            ui.painter().rect_filled(lr, 0.0, sub_bg);
                            sequence_lane(ui, app, lr, dur);
                        },
                    );

                    // 2b. Steps
                    split_row(
                        ui,
                        heads.width(),
                        lanes.width(),
                        STEPS_H,
                        row_sep,
                        |ui, hr| sub_head(ui, &t, hr, sub_bg, "Steps"),
                        |ui, lr| {
                            ui.painter().rect_filled(lr, 0.0, sub_bg);
                            steps_lane(ui, app, lr, dur);
                        },
                    );

                    // 2c. Pauses
                    split_row(
                        ui,
                        heads.width(),
                        lanes.width(),
                        PAUSE_H,
                        row_sep,
                        |ui, hr| sub_head(ui, &t, hr, sub_bg, "Pauses"),
                        |ui, lr| {
                            ui.painter().rect_filled(lr, 0.0, sub_bg);
                            pauses_lane(ui, app, lr, dur);
                        },
                    );

                    // 2d. Side builds (one lane per depth, stacked into non-overlapping sub-rows),
                    // then submodels built in place.
                    for (scheduled, depth, packed) in &layout.submodel_lanes {
                        let scheduled = *scheduled;
                        let depth = *depth;
                        let kind = if scheduled {
                            "Side builds"
                        } else {
                            "Submodels"
                        };
                        let head_label = if depth == 0 {
                            kind.to_owned()
                        } else {
                            format!("{kind} ({})", depth + 1)
                        };
                        let lane_h = super::side_builds::lane_height(packed.rows);
                        let (can_create_sb, local_sel) = if scheduled && depth == 0 {
                            let raw = app.doc.session().selection();
                            let local: Vec<u32> = raw
                                .iter()
                                .copied()
                                .filter(|&p| crate::flights::is_local(app, p))
                                .collect();
                            (local.len() >= 2 && local.len() == raw.len(), local)
                        } else {
                            (false, Vec::new())
                        };
                        let mut create_sb = false;
                        split_row(
                            ui,
                            heads.width(),
                            lanes.width(),
                            lane_h,
                            row_sep,
                            |ui, hr| {
                                sub_head(ui, &t, hr, sub_bg, &head_label);
                                let mut right_x = hr.right() - 6.0;
                                if scheduled && depth == 0 {
                                    let btn_r = Rect::from_center_size(
                                        pos2(right_x - 9.0, hr.center().y),
                                        vec2(18.0, 18.0),
                                    );
                                    let tip = if can_create_sb {
                                        "Create Side Build from selected parts"
                                    } else {
                                        "Select 2 or more parts to create a side build"
                                    };
                                    ui.scope_builder(UiBuilder::new().max_rect(btn_r), |ui| {
                                        if icon_button_tip(
                                            ui,
                                            &t,
                                            Icon::Plus,
                                            "Create Side Build",
                                            tip,
                                            can_create_sb,
                                            false,
                                            18.0,
                                        )
                                        .clicked()
                                        {
                                            create_sb = true;
                                        }
                                    });
                                    right_x = btn_r.left() - 4.0;
                                }
                                if packed.rows > 1 {
                                    ui.painter().text(
                                        pos2(right_x - 4.0, hr.center().y),
                                        Align2::RIGHT_CENTER,
                                        format!("{} rows", packed.rows),
                                        FontId::proportional(10.5),
                                        t.text3,
                                    );
                                }
                            },
                            |ui, lr| {
                                ui.painter().rect_filled(lr, 0.0, sub_bg);
                                super::side_builds::lane(
                                    ui, app, lr, dur, packed, scheduled, depth,
                                );
                            },
                        );
                        if create_sb {
                            super::side_builds::apply(
                                app,
                                super::side_builds::JoinAction::Create {
                                    pieces: local_sel,
                                    mode: bm::timeline::JoinMode::Automatic,
                                },
                            );
                        }
                    }

                    // 2e. Parts lane
                    split_row(
                        ui,
                        heads.width(),
                        lanes.width(),
                        layout.parts_h,
                        row_sep,
                        |ui, hr| sub_head(ui, &t, hr, sub_bg, "Parts"),
                        |ui, lr| {
                            ui.painter().rect_filled(lr, 0.0, sub_bg);
                            app.timeline.last_parts_rect = Some(lr);
                            super::parts_lane::show(ui, app, lr, dur);
                        },
                    );
                }

                // 3. Keys (collapsed)
                split_row(
                    ui,
                    heads.width(),
                    lanes.width(),
                    TRACK_H,
                    row_sep,
                    |ui, hr| {
                        track_head(ui, &t, hr, Icon::Keys, "Keys", false, false, None);
                    },
                    |ui, lr| empty_lane(ui, &t, lr, "Keys play on the Keyframes clock"),
                );

                // 4. Snaps (seat ticks only)
                split_row(
                    ui,
                    heads.width(),
                    lanes.width(),
                    TRACK_H,
                    row_sep,
                    |ui, hr| {
                        track_head(ui, &t, hr, Icon::Wave, "Snaps", false, false, None);
                    },
                    |ui, lr| snaps_lane(ui, app, lr, dur),
                );
            });
    });

    // Grey out lanes while replanning (keep last Ready build visible underneath).
    if app.transport.busy() {
        ui.painter()
            .rect_filled(tracks_lanes, 0.0, Theme::alpha(t.bg1, 130));
    }

    // Orange playhead line + timecode cap drawn over ruler and all lanes.
    if dur > 0.0 {
        paint_playhead(ui, app, lanes, dur);
    }
}

/// The Keyframes clock: Camera and Keys only; the Build track and Snaps are hidden (m5-rulings.md).
fn keyframes_body(
    ui: &mut Ui,
    app: &mut BrickMotionApp,
    body: Rect,
    head_w: f32,
    lane_w: f32,
    sep: Stroke,
) {
    let dur = app.transport.duration();
    ui.scope_builder(UiBuilder::new().max_rect(body), |ui| {
        egui::ScrollArea::vertical()
            .id_salt("tl-keys-scroll")
            .auto_shrink([false, false])
            .show(ui, |ui| {
                ui.spacing_mut().item_spacing = vec2(0.0, 0.0);
                let (hr, lr) = split_rects(ui, head_w, lane_w, TRACK_H, sep);
                camera_head(ui, app, hr, bm::camera::CameraClock::Timeline);
                super::camera_lane::show(ui, app, lr, dur, Clock::Keyframes);
                keys_rows(ui, app, head_w, lane_w, sep);
            });
    });
}

/// The Keys track on the Keyframes clock: its head, one row per listed object, and the chosen
/// object's channel lanes.
fn keys_rows(ui: &mut Ui, app: &mut BrickMotionApp, head_w: f32, lane_w: f32, sep: Stroke) {
    let t = app.theme;
    let open = app.timeline.open.contains(&Track::Keys);
    let (hr, lr) = split_rects(ui, head_w, lane_w, TRACK_H, sep);
    let (toggled, _) = track_head(ui, &t, hr, Icon::Keys, "Keys", true, open, None);
    let note = super::keys_track::count_note(app);
    if !note.is_empty() {
        ui.painter().text(
            pos2(hr.right() - 12.0, hr.center().y),
            Align2::RIGHT_CENTER,
            note,
            FontId::proportional(11.0),
            t.text3,
        );
    }
    if toggled && !app.timeline.open.remove(&Track::Keys) {
        app.timeline.open.insert(Track::Keys);
    }
    let rows: Vec<bm::keys::KeyObject> = app.keys.rows().into_iter().cloned().collect();
    if rows.is_empty() {
        super::keys_track::empty_hint(ui, app, lr);
    }
    if !open {
        return;
    }
    let target = app.keys.target();
    for o in &rows {
        let (hr, lr) = split_rects(ui, head_w, lane_w, super::keys_track::ROW_H, sep);
        super::keys_track::row(ui, app, hr, lr, o);
        if target == Some((o.piece, o.submodel)) {
            let (hr, lr) = split_rects(ui, head_w, lane_w, super::dope_sheet::height(), sep);
            super::dope_sheet::show(ui, app, hr, lr, o);
        }
    }
}

/// The Camera head: its key count, and the lane's menu on right-click.
fn camera_head(ui: &mut Ui, app: &mut BrickMotionApp, hr: Rect, clock: bm::camera::CameraClock) {
    let t = app.theme;
    let n = app.doc.session().camera_keys(clock).len();
    track_head(ui, &t, hr, Icon::Cam, "Camera", false, false, None);
    if n > 0 {
        ui.painter().text(
            pos2(hr.right() - 12.0, hr.center().y),
            Align2::RIGHT_CENTER,
            if n == 1 {
                "1 key".to_owned()
            } else {
                format!("{n} keys")
            },
            FontId::proportional(11.0),
            t.text3,
        );
    }
    ui.interact(hr, ui.scope_id().with(("cam-head", clock)), Sense::click())
        .context_menu(|ui| super::camera_lane::lane_menu(ui, app, clock));
}

/// A track row's head and lane rects, for rows whose head and lane both need the app.
fn split_rects(ui: &mut Ui, head_w: f32, lane_w: f32, height: f32, sep: Stroke) -> (Rect, Rect) {
    let (row, _) = ui.allocate_exact_size(vec2(head_w + lane_w, height), Sense::hover());
    let hr = Rect::from_min_size(row.min, vec2(head_w, height));
    let lr = Rect::from_min_size(pos2(row.left() + head_w, row.top()), vec2(lane_w, height));
    ui.painter().hline(row.x_range(), row.bottom() - 0.5, sep);
    ui.painter().vline(
        hr.right() - 0.5,
        row.y_range(),
        Stroke::new(1.0, crate::theme::of(ui.ctx()).border),
    );
    (hr, lr)
}

fn split_row(
    ui: &mut Ui,
    head_w: f32,
    lane_w: f32,
    height: f32,
    sep: Stroke,
    head: impl FnOnce(&mut Ui, Rect),
    lane: impl FnOnce(&mut Ui, Rect),
) {
    let (row, _) = ui.allocate_exact_size(vec2(head_w + lane_w, height), Sense::hover());
    let hr = Rect::from_min_size(row.min, vec2(head_w, height));
    let lr = Rect::from_min_size(pos2(row.left() + head_w, row.top()), vec2(lane_w, height));
    head(ui, hr);
    lane(ui, lr);
    ui.painter().hline(row.x_range(), row.bottom() - 0.5, sep);
    ui.painter().vline(
        hr.right() - 0.5,
        row.y_range(),
        Stroke::new(1.0, crate::theme::of(ui.ctx()).border),
    );
}

fn draw_collapsed_heads(ui: &mut Ui, app: &BrickMotionApp, heads: Rect, sep: Stroke) {
    let t = app.theme;
    let mut y = heads.top();
    for (name, icon) in [
        ("Camera", Icon::Cam),
        ("Build", Icon::Layers),
        ("Keys", Icon::Keys),
        ("Snaps", Icon::Wave),
    ] {
        let hr = Rect::from_min_size(pos2(heads.left(), y), vec2(heads.width(), TRACK_H));
        track_head(ui, &t, hr, icon, name, false, false, None);
        ui.painter().hline(hr.x_range(), hr.bottom() - 0.5, sep);
        y += TRACK_H;
    }
}

#[allow(clippy::too_many_arguments)]
fn track_head(
    ui: &mut Ui,
    t: &Theme,
    r: Rect,
    icon: Icon,
    name: &str,
    expandable: bool,
    open: bool,
    badge: Option<&str>,
) -> (bool, bool) {
    let y = r.center().y;
    let mut toggled = false;
    let mut badge_clicked = false;
    ui.interact(r, ui.scope_id().with(("tl-head", name)), Sense::hover())
        .widget_info(|| WidgetInfo::labeled(egui::Role::Label, true, format!("{name} track")));
    let chev_r = Rect::from_center_size(pos2(r.left() + 16.0, y), vec2(16.0, 16.0));
    if expandable {
        let resp = ui.interact(
            chev_r,
            ui.scope_id().with(("tl-chev", name)),
            Sense::click(),
        );
        resp.widget_info(|| {
            WidgetInfo::selected(egui::Role::Button, true, open, format!("Toggle {name}"))
        });
        if resp.clicked() {
            toggled = true;
        }
    }
    icons::paint(
        ui,
        if open { Icon::Down } else { Icon::Chevron },
        chev_r,
        12.0,
        t.text3,
    );
    icons::paint(
        ui,
        icon,
        Rect::from_center_size(pos2(r.left() + 36.0, y), vec2(16.0, 16.0)),
        16.0,
        t.text3,
    );
    let lr = Rect::from_min_max(pos2(r.left() + 52.0, r.top()), r.max);
    ui.scope_builder(
        UiBuilder::new()
            .max_rect(lr)
            .layout(Layout::left_to_right(Align::Center)),
        |ui| {
            ui.label(RichText::new(name).color(t.text1));
            if let Some(b) = badge {
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    ui.add_space(8.0);
                    let resp = ui
                        .add(
                            egui::Button::new(RichText::new(b).size(11.0).color(t.accent))
                                .fill(t.accent_a(28))
                                .stroke(Stroke::NONE)
                                .corner_radius(4),
                        )
                        .on_hover_text("Show planner diagnostics");
                    if resp.clicked() {
                        badge_clicked = true;
                    }
                });
            }
        },
    );
    (toggled, badge_clicked)
}

fn sub_head(ui: &mut Ui, t: &Theme, r: Rect, bg: Color32, name: &str) {
    ui.painter().rect_filled(r, 0.0, bg);
    let lr = Rect::from_min_max(pos2(r.left() + 34.0, r.top()), r.max);
    ui.scope_builder(
        UiBuilder::new()
            .max_rect(lr)
            .layout(Layout::left_to_right(Align::Center)),
        |ui| {
            ui.label(RichText::new(name).size(11.5).color(t.text3));
        },
    );
}

fn empty_lane(ui: &Ui, t: &Theme, r: Rect, text: &str) {
    ui.painter().text(
        pos2(r.left() + 12.0, r.center().y),
        Align2::LEFT_CENTER,
        text,
        FontId::proportional(11.5),
        t.text3,
    );
}

fn empty_placeholder(ui: &mut Ui, app: &mut BrickMotionApp, r: Rect) {
    let t = app.theme;
    ui.scope_builder(UiBuilder::new().max_rect(r), |ui| {
        ui.vertical_centered(|ui| {
            ui.add_space((r.height() * 0.32).max(16.0));
            if app.transport.busy() {
                ui.label(
                    RichText::new(app.transport.stage_label())
                        .size(13.0)
                        .color(t.text1),
                );
                ui.add_space(6.0);
                let (slot, _) = ui.allocate_exact_size(vec2(120.0, 4.0), Sense::hover());
                ui.painter().rect_filled(slot, 2.0, t.bg3);
                let phase = (ui.input(|i| i.time) * 0.9).fract() as f32;
                let w = 40.0;
                let x0 = (slot.left() - w + phase * (slot.width() + w)).max(slot.left());
                let x1 = (slot.left() - w + phase * (slot.width() + w) + w).min(slot.right());
                if x1 > x0 {
                    ui.painter().rect_filled(
                        Rect::from_min_max(pos2(x0, slot.top()), pos2(x1, slot.bottom())),
                        2.0,
                        t.accent,
                    );
                }
            } else if app.piece_count() == 0 {
                ui.label(
                    RichText::new("Add parts to animate")
                        .size(12.5)
                        .color(t.text3),
                );
            } else {
                ui.label(
                    RichText::new("The build hasn't been planned yet.")
                        .size(12.5)
                        .color(t.text2),
                );
                ui.add_space(8.0);
                let btn = egui::Button::new(RichText::new("Plan Build").color(t.on_accent))
                    .fill(t.accent)
                    .stroke(Stroke::NONE)
                    .corner_radius(6);
                if ui.add(btn).clicked() {
                    app.requested.push("video.plan_build");
                }
            }
        });
    });
}

fn failed_row(ui: &mut Ui, app: &mut BrickMotionApp, r: Rect) {
    let t = app.theme;
    let card = Rect::from_min_size(
        r.min + vec2(12.0, 10.0),
        vec2((r.width() - 24.0).max(200.0), 44.0),
    );
    ui.painter().rect(
        card,
        CornerRadius::same(8),
        t.bg2,
        Stroke::new(1.0, t.border2),
        StrokeKind::Inside,
    );
    ui.scope_builder(
        UiBuilder::new().max_rect(card.shrink2(vec2(12.0, 6.0))),
        |ui| {
            ui.horizontal_centered(|ui| {
                ui.spacing_mut().item_spacing.x = 8.0;
                icons::icon(ui, Icon::Help, 16.0, t.warning);
                ui.label(
                    RichText::new("The build could not be planned.")
                        .strong()
                        .color(t.text1),
                );
                if !app.transport.failure.is_empty() {
                    ui.label(RichText::new(&app.transport.failure).color(t.text2));
                }
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    ui.spacing_mut().item_spacing.x = 8.0;
                    let again = egui::Button::new(RichText::new("Try Again").color(t.on_accent))
                        .fill(t.accent)
                        .stroke(Stroke::NONE)
                        .corner_radius(6);
                    if ui.add(again).clicked() {
                        app.requested.push("video.regenerate");
                    }
                    let std_btn =
                        egui::Button::new(RichText::new("Try Standard Preview").color(t.text1))
                            .fill(t.bg3)
                            .stroke(Stroke::new(1.0, t.border2))
                            .corner_radius(6);
                    if ui.add(std_btn).clicked() {
                        app.requested.push("video.standard_preview");
                    }
                });
            });
        },
    );
}

fn handle_navigation_and_drags(
    ui: &mut Ui,
    app: &mut BrickMotionApp,
    lanes: Rect,
    ruler: Rect,
    dur: f64,
    can_nav: bool,
) {
    // Follow playhead while playing.
    if can_nav
        && app.transport.state.playing
        && app.timeline.follows_playhead
        && !app.timeline.scrubbing
    {
        app.timeline.view.reveal(app.transport.time(), dur, false);
    }

    // Pinch / ⌘-scroll zoom and horizontal pan anywhere over the lanes area.
    let (primary_down, latest_pos, hover_pos, scroll, zoom_delta, mods, esc) = ui.input(|i| {
        (
            i.pointer.primary_down(),
            i.pointer.latest_pos(),
            i.pointer.hover_pos(),
            i.smooth_scroll_delta(),
            i.zoom_delta(),
            i.modifiers,
            i.key_pressed(Key::Escape),
        )
    });

    if can_nav && hover_pos.is_some_and(|p| lanes.contains(p)) {
        let local_x = hover_pos.map_or(lanes.width() * 0.5, |p| p.x - lanes.left()) as f64;
        if (zoom_delta - 1.0).abs() > 1e-4 {
            app.timeline.view.magnify(zoom_delta as f64, local_x);
        } else if mods.command && scroll.y.abs() > 0.1 {
            let factor = 1.003_f64.powf(scroll.y as f64);
            app.timeline.view.magnify(factor, local_x);
        } else {
            let pan_dx = if scroll.x.abs() > 0.1 {
                scroll.x
            } else if mods.shift && scroll.y.abs() > 0.1 {
                scroll.y
            } else {
                0.0
            };
            if pan_dx.abs() > 0.1 {
                let max_off = app.timeline.view.maximum_offset();
                app.timeline.view.offset =
                    (app.timeline.view.offset - pan_dx as f64).clamp(0.0, max_off);
            }
        }
    }

    // Ruler press starts scrubbing.
    let ruler_resp = ui.interact(
        ruler,
        ui.scope_id().with("tl-ruler"),
        if can_nav {
            Sense::click_and_drag()
        } else {
            Sense::hover()
        },
    );
    ruler_resp.widget_info(|| WidgetInfo::labeled(egui::Role::Slider, can_nav, "Timeline Ruler"));
    if can_nav
        && !matches!(app.timeline.drag, Some(TimelineDrag::Scrub))
        && (ruler_resp.is_pointer_button_down_on()
            || ruler_resp.clicked()
            || ruler_resp.drag_started())
    {
        app.timeline.scrubbing = true;
        app.timeline.drag = Some(TimelineDrag::Scrub);
        if let Some(pos) = ruler_resp.interact_pointer_pos().or(latest_pos) {
            let t = app
                .timeline
                .view
                .time_at((pos.x - lanes.left()) as f64, dur);
            if let Some(vp) = app.doc.viewport() {
                app.transport.seek(vp, t);
            }
        }
    }

    // Escape cancels Hold / Trim / Arrival drag without committing.
    if esc
        && matches!(
            app.timeline.drag,
            Some(
                TimelineDrag::Hold { .. }
                    | TimelineDrag::Step { .. }
                    | TimelineDrag::StepTime { .. }
                    | TimelineDrag::Trim { .. }
                    | TimelineDrag::Arrival { .. }
                    | TimelineDrag::CameraKey { .. }
                    | TimelineDrag::Keys { .. }
                    | TimelineDrag::KeyRows { .. }
            )
        )
    {
        app.timeline.drag = None;
    }

    // Active drag continuation & global release (even outside the window — Review Focus 5).
    if matches!(app.timeline.drag, Some(TimelineDrag::Arrival { .. })) {
        super::parts_lane::tick_arrival_drag(
            ui,
            app,
            lanes,
            dur,
            primary_down,
            latest_pos,
            mods.alt,
        );
    } else if let Some(drag) = app.timeline.drag.clone() {
        if primary_down {
            if let Some(pos) = latest_pos {
                let local_x = (pos.x - lanes.left()) as f64;
                if app.timeline.view.pan_at_edge(local_x) {
                    ui.ctx().request_repaint();
                }
                match drag {
                    TimelineDrag::Scrub => {
                        let t = app.timeline.view.time_at(local_x, dur);
                        let before = app.transport.time();
                        if let Some(vp) = app.doc.viewport() {
                            app.transport.scrub(vp, t);
                        }
                        if app.transport.time() != before {
                            // The viewport has already drawn this frame: show the new time without
                            // waiting for the pointer to move again.
                            ui.ctx().request_repaint();
                        }
                    }
                    TimelineDrag::Hold {
                        run,
                        step,
                        start_x,
                        original,
                        ..
                    } => {
                        let lw = app.timeline.view.logical_width().max(1.0);
                        let dx = (pos.x - start_x) as f64;
                        let raw = original + dx / lw * dur;
                        let seconds = ((raw * 10.0).round() / 10.0).clamp(0.0, 10.0);
                        app.timeline.drag = Some(TimelineDrag::Hold {
                            run,
                            step,
                            start_x,
                            original,
                            seconds,
                        });
                    }
                    TimelineDrag::Step { step, .. } => {
                        let at = app.transport.lanes.as_ref().and_then(|lanes| {
                            let s = app.timeline.view.time_at(local_x, dur);
                            let run =
                                lanes.runs.iter().filter(|r| r.step >= 0).min_by(|a, b| {
                                    let away = |r: &bm::timeline::LaneRun| {
                                        (r.start - s).max(s - r.end).max(0.0)
                                    };
                                    away(a).total_cmp(&away(b))
                                })?;
                            Some(run.step as usize + usize::from(s > (run.start + run.end) / 2.0))
                        });
                        app.timeline.drag = Some(TimelineDrag::Step { step, at });
                    }
                    TimelineDrag::StepTime {
                        run,
                        step,
                        start_x,
                        original,
                        from_time,
                        ..
                    } => {
                        let lw = app.timeline.view.logical_width().max(1.0);
                        let seconds = original + (pos.x - start_x) as f64 / lw * dur;
                        let time = ((from_time * seconds / original * 100.0).round() / 100.0)
                            .clamp(0.25, 4.0);
                        app.timeline.drag = Some(TimelineDrag::StepTime {
                            run,
                            step,
                            start_x,
                            original,
                            from_time,
                            time,
                        });
                    }
                    TimelineDrag::Trim {
                        segment,
                        start_x,
                        original,
                        ..
                    } => {
                        let lw = app.timeline.view.logical_width().max(1.0);
                        let dx = (pos.x - start_x) as f64;
                        // the Hero is held by its front: the video ends where the lane does
                        let dx = if segment == Segment::Hero { -dx } else { dx };
                        let raw = original + dx / lw * dur;
                        let (lo, hi) = if segment == Segment::Build {
                            (1.0, 1800.0)
                        } else {
                            (0.2, 120.0)
                        };
                        let seconds = ((raw * 10.0).round() / 10.0).clamp(lo, hi);
                        app.timeline.drag = Some(TimelineDrag::Trim {
                            segment,
                            start_x,
                            original,
                            seconds,
                        });
                    }
                    TimelineDrag::CameraKey {
                        clock,
                        id,
                        start_x,
                        original,
                        ..
                    } => {
                        let lw = app.timeline.view.logical_width().max(1.0);
                        let fps = super::camera_lane::clock_info(app, clock).fps.max(1.0);
                        let raw = original + (pos.x - start_x) as f64 / lw * dur;
                        let seconds = ((raw.clamp(0.0, dur)) * fps).round() / fps;
                        app.timeline.drag = Some(TimelineDrag::CameraKey {
                            clock,
                            id,
                            start_x,
                            original,
                            seconds,
                        });
                    }
                    TimelineDrag::Keys { picks, start_x, .. } => {
                        let fpp = super::keys_track::FrameScale::new(app, lanes)
                            .frames_per_px(&app.timeline.view);
                        let raw = ((pos.x - start_x) as f64 * fpp).round() as i32;
                        let offset =
                            bm::keys::clamp_offset(super::dope_sheet::limits(app, &picks), raw);
                        app.timeline.drag = Some(TimelineDrag::Keys {
                            picks,
                            start_x,
                            offset,
                        });
                    }
                    TimelineDrag::KeyRows { picks, start_x, .. } => {
                        let fpp = super::keys_track::FrameScale::new(app, lanes)
                            .frames_per_px(&app.timeline.view);
                        let raw = ((pos.x - start_x) as f64 * fpp).round() as i32;
                        let offset =
                            bm::keys::clamp_offset(super::keys_track::row_limits(app, &picks), raw);
                        app.timeline.drag = Some(TimelineDrag::KeyRows {
                            picks,
                            start_x,
                            offset,
                        });
                    }
                    TimelineDrag::Arrival { .. } => {}
                }
            }
        } else {
            // Pointer released anywhere -> commit once and clear drag.
            app.timeline.drag = None;
            app.timeline.scrubbing = false;
            match drag {
                TimelineDrag::Scrub => {
                    let t = app.transport.time();
                    if let Some(vp) = app.doc.viewport() {
                        app.transport.seek(vp, t);
                    }
                }
                TimelineDrag::Arrival { .. } => {}
                TimelineDrag::CameraKey {
                    clock,
                    id,
                    original,
                    seconds,
                    ..
                } => {
                    super::camera_lane::commit_drag(app, clock, &id, original, seconds);
                }
                TimelineDrag::Keys { picks, offset, .. } => {
                    super::dope_sheet::commit(app, &picks, offset)
                }
                TimelineDrag::KeyRows { picks, offset, .. } => {
                    super::keys_track::commit_rows(app, &picks, offset)
                }
                TimelineDrag::Hold {
                    step,
                    original,
                    seconds,
                    ..
                } => {
                    if (seconds - original).abs() >= 0.05 {
                        commit_hold(app, step, seconds);
                    }
                }
                TimelineDrag::Step { step, at } => {
                    if let Some(at) = at {
                        super::steps::drop_step(app, step, at);
                    }
                }
                TimelineDrag::StepTime {
                    step,
                    from_time,
                    time,
                    ..
                } => {
                    if (time - from_time).abs() >= 0.005 {
                        let scope = bm::motion::MotionScope::Step;
                        let s = app.doc.session();
                        let fields = bm::motion::MotionFields {
                            time,
                            ..s.motion_fields(scope, step, &[])
                        };
                        let c = s.set_motion_fields(scope, step, &[], fields);
                        app.edited(c);
                    }
                }
                TimelineDrag::Trim {
                    segment,
                    original,
                    seconds,
                    ..
                } => {
                    if (seconds - original).abs() >= 0.05 {
                        let c = app.doc.session().set_sequence_duration(segment, seconds);
                        app.edited(c);
                    }
                }
            }
        }
    } else if app.timeline.scrubbing && !primary_down {
        app.timeline.scrubbing = false;
    }

    // Keyboard ← / → on a focused hold handle adjust hold by ±0.1 s.
    if let Some((run_id, step)) = app.timeline.focused_hold
        && !app.text_focus
        && app.timeline.drag.is_none()
    {
        let left = ui.input_mut(|i| i.consume_key(egui::Modifiers::NONE, Key::ArrowLeft));
        let right = ui.input_mut(|i| i.consume_key(egui::Modifiers::NONE, Key::ArrowRight));
        if left || right {
            let run = app
                .transport
                .lanes
                .as_ref()
                .and_then(|l| l.runs.iter().find(|r| r.id == run_id).copied());
            let cur = run.map_or(0.0, |r| r.next - r.end);
            let next = ((cur + if right { 0.1 } else { -0.1 }) * 10.0).round() / 10.0;
            commit_hold(app, step, next.clamp(0.0, 10.0));
        }
    }
}

fn commit_hold(app: &mut BrickMotionApp, step: usize, seconds: f64) {
    let c = app
        .doc
        .session()
        .set_step_pause(step, seconds.clamp(0.0, 10.0));
    app.edited(c);
}

/// Delete or Backspace takes the chosen pause out.
pub fn delete_key(app: &mut BrickMotionApp, ctx: &egui::Context) {
    let Some((_, step)) = app.timeline.focused_hold else {
        return;
    };
    if app.text_focus
        || app.timeline.drag.is_some()
        || app.workspace != crate::Workspace::Animate
        || app.transport.clock() != Clock::Build
    {
        return;
    }
    let none = egui::Modifiers::NONE;
    if ctx.input_mut(|i| i.consume_key(none, Key::Delete) || i.consume_key(none, Key::Backspace)) {
        app.timeline.focused_hold = None;
        commit_hold(app, step, 0.0);
    }
}

fn paint_ruler(ui: &Ui, app: &BrickMotionApp, r: Rect, dur: f64, can_nav: bool) {
    let t = app.theme;
    let p = ui.painter_at(r);
    if !can_nav || dur <= 0.0 {
        return;
    }
    let view = app.timeline.view;
    let lw = view.logical_width();
    let keys = (app.transport.clock() == Clock::Keyframes).then_some(app.transport.key_scene);
    let mut major = tick_interval(dur, lw).max(0.01);
    if let Some(scene) = keys {
        // Whole frames, five minor ticks to a labelled one.
        let frame = 1.0 / f64::from(scene.fps.max(1));
        major = ((major / (5.0 * frame)).ceil() * 5.0 * frame).max(5.0 * frame);
    }
    let minor = major / 5.0;

    let v0 = (view.visible_start() * dur - major).max(0.0);
    let v1 = (view.visible_end() * dur + major).min(dur);
    let first_tick = (v0 / minor).floor() as i64;
    let last_tick = (v1 / minor).ceil() as i64;

    for k in first_tick..=last_tick {
        let time = k as f64 * minor;
        if time < -1e-6 || time > dur + 1e-6 {
            continue;
        }
        let sx = r.left() + view.screen_x(time.clamp(0.0, dur), dur) as f32;
        if sx < r.left() - 2.0 || sx > r.right() + 2.0 {
            continue;
        }
        let big = k.rem_euclid(5) == 0;
        let h = if big { 9.0 } else { 5.0 };
        p.vline(
            sx,
            (r.bottom() - h)..=r.bottom(),
            Stroke::new(1.0, if big { t.text3 } else { t.border2 }),
        );
        if big {
            p.text(
                pos2(sx + 4.0, r.top() + 5.0),
                Align2::LEFT_TOP,
                match keys {
                    Some(scene) => {
                        (scene.first + (time * f64::from(scene.fps)).round() as i32).to_string()
                    }
                    None => format_ruler(time),
                },
                FontId::monospace(10.5),
                t.text3,
            );
        }
    }
}

fn format_flag_time(app: &BrickMotionApp, cur: f64) -> String {
    if app.transport.clock() == Clock::Keyframes {
        format!("f {}", app.transport.key_frame(&app.transport.key_scene))
    } else {
        let clamped = cur.max(0.0);
        let tenths = (clamped * 10.0).round() as u64;
        let mins = tenths / 600;
        let secs = (tenths / 10) % 60;
        let frac = tenths % 10;
        format!("{mins}:{secs:02}.{frac}")
    }
}

fn paint_playhead(ui: &Ui, app: &BrickMotionApp, lanes: Rect, dur: f64) {
    let t = app.theme;
    let cur = app.transport.time();
    let sx = lanes.left() + app.timeline.view.screen_x(cur, dur) as f32;
    if sx < lanes.left() - 20.0 || sx > lanes.right() + 20.0 {
        return;
    }
    let p = ui.painter_at(lanes);
    // Vertical playhead hairline from under the flag down through all tracks.
    p.vline(
        sx,
        (lanes.top() + 18.0)..=lanes.bottom(),
        Stroke::new(1.5, t.playhead),
    );

    // Orange time flag pill in the ruler (m6-controls.html).
    let label = format_flag_time(app, cur);
    let ink = t.on_playhead;
    let g = p.layout_no_wrap(label, FontId::monospace(10.5), ink);
    let flag_w = (g.size().x + 12.0).max(34.0);
    let flag_h = 17.0;
    let flag_x = (sx - flag_w * 0.5).clamp(
        lanes.left() + 2.0,
        (lanes.right() - flag_w - 2.0).max(lanes.left() + 2.0),
    );
    let flag = Rect::from_min_size(pos2(flag_x, lanes.top() + 2.0), vec2(flag_w, flag_h));
    p.rect_filled(flag, CornerRadius::same(5), t.playhead);
    // Downward pointer connecting the flag to the playhead line.
    let tip_x = sx.clamp(flag.left() + 6.0, flag.right() - 6.0);
    p.add(egui::Shape::convex_polygon(
        vec![
            pos2(tip_x - 4.5, flag.bottom() - 0.5),
            pos2(tip_x + 4.5, flag.bottom() - 0.5),
            pos2(tip_x, flag.bottom() + 4.5),
        ],
        t.playhead,
        Stroke::NONE,
    ));
    let spoken = format!("Playhead {}", g.text());
    p.galley(
        pos2(
            flag.center().x - g.size().x * 0.5,
            flag.center().y - g.size().y * 0.5,
        ),
        g,
        ink,
    );
    ui.interact(
        flag,
        ui.scope_id().with("playhead-flag"),
        egui::Sense::hover(),
    )
    .widget_info(|| egui::WidgetInfo::labeled(egui::Role::Label, true, &spoken));
}

fn sequence_lane(ui: &mut Ui, app: &mut BrickMotionApp, r: Rect, dur: f64) {
    if dur <= 0.0 {
        return;
    }
    let t = app.theme;
    let view = app.timeline.view;
    let authored = [
        (Segment::Intro, "Intro", app.transport.build_start()),
        (
            Segment::Build,
            "Build",
            (app.transport.build_end() - app.transport.build_start()).max(0.0),
        ),
        (
            Segment::Hero,
            "Hero",
            (dur - app.transport.build_end()).max(0.0),
        ),
    ];
    let shown = |seg: Segment, def: f64| match &app.timeline.drag {
        Some(TimelineDrag::Trim {
            segment, seconds, ..
        }) if *segment == seg => *seconds,
        _ => def,
    };
    let d_intro = shown(Segment::Intro, authored[0].2);
    let d_build = shown(Segment::Build, authored[1].2);
    let d_hero = shown(Segment::Hero, authored[2].2);
    let items = [
        (Segment::Intro, "Intro", 0.0, d_intro, authored[0].2, None),
        (
            Segment::Build,
            "Build",
            d_intro,
            d_build,
            authored[1].2,
            Some((Segment::Intro, authored[0].2)),
        ),
        (
            Segment::Hero,
            "Hero",
            (dur - d_hero).max(0.0),
            d_hero,
            authored[2].2,
            Some((Segment::Build, authored[1].2)),
        ),
    ];
    // A second or two in a long video is a few pixels: the Intro and the Hero keep a width that
    // can be read and held, and the Build gives way.
    let least = SEQ_CLIP_W.min(view.logical_width() as f32 * 0.25);
    let at = |s: f64| r.left() + view.screen_x(s, dur) as f32;
    let intro_x = at(d_intro).max(at(0.0) + least);
    let hero_x = at(dur - d_hero).min(at(dur) - least);
    let moving = |seg: Segment| matches!(&app.timeline.drag, Some(TimelineDrag::Trim { segment, .. }) if *segment == seg);
    let build_x = if moving(Segment::Build) {
        at(d_intro + d_build)
    } else {
        hero_x
    };

    let clip_p = ui.painter_at(r);
    let mut seek_to: Option<f64> = None;
    let mut start_trim: Option<(Segment, f32, f64)> = None;
    let mut change: Option<bm::Changed> = None;
    let mut play: Option<Segment> = None;

    for (seg, title, from, len, orig, _prec) in items {
        let (x0, x1) = match seg {
            Segment::Intro => (at(0.0), intro_x),
            Segment::Build => (intro_x, build_x.max(intro_x)),
            Segment::Hero => (hero_x, at(dur)),
        };
        let w = (x1 - x0 - 2.0).max(0.0);
        if w < 3.0 || x1 < r.left() || x0 > r.right() {
            continue;
        }
        let rect = Rect::from_min_size(pos2(x0 + 1.0, r.top() + 4.0), vec2(w, r.height() - 8.0));
        let dragging_this = matches!(&app.timeline.drag, Some(TimelineDrag::Trim { segment, .. }) if *segment == seg);
        let fill = if dragging_this {
            t.accent_bg()
        } else {
            t.ink(19)
        };
        clip_p.rect_filled(rect, 4.0, fill);
        if dragging_this {
            clip_p.rect_stroke(rect, 4.0, Stroke::new(1.0, t.accent), StrokeKind::Inside);
        }

        // The trim handle: the clip's end, or the Hero's front.
        let handle_w = w.min(10.0);
        let hero = seg == Segment::Hero;
        let handle_x = if hero {
            rect.left()
        } else {
            rect.right() - handle_w
        };
        let handle_r =
            Rect::from_min_size(pos2(handle_x, rect.top()), vec2(handle_w, rect.height()));
        let body_r = if hero {
            Rect::from_min_max(pos2(handle_r.right(), rect.top()), rect.max)
        } else {
            Rect::from_min_max(
                rect.min,
                pos2(handle_r.left().max(rect.left()), rect.bottom()),
            )
        };

        let h_resp = ui
            .interact(
                handle_r,
                ui.scope_id().with(("seq-trim", title)),
                Sense::drag(),
            )
            .on_hover_cursor(CursorIcon::ResizeHorizontal);
        h_resp
            .widget_info(|| WidgetInfo::labeled(egui::Role::Slider, true, format!("Trim {title}")));
        if h_resp.hovered() || dragging_this {
            clip_p.rect_filled(
                Rect::from_center_size(
                    pos2(
                        if hero {
                            rect.left() + 3.0
                        } else {
                            rect.right() - 3.0
                        },
                        rect.center().y,
                    ),
                    vec2(2.0, 10.0),
                ),
                1.0,
                t.text2,
            );
        }
        if h_resp.drag_started()
            && let Some(pos) = ui
                .input(|i| i.pointer.press_origin())
                .or_else(|| h_resp.interact_pointer_pos())
        {
            start_trim = Some((seg, pos.x, orig));
        }

        if body_r.width() > 2.0 {
            let b_resp = ui.interact(
                body_r,
                ui.scope_id().with(("seq-body", title)),
                Sense::click(),
            );
            b_resp.widget_info(|| WidgetInfo::labeled(egui::Role::Button, true, title));
            if b_resp.clicked() {
                seek_to = Some(from);
            }
            if seg != Segment::Build {
                sequence_menu(app, &b_resp, seg, title, orig, &mut change, &mut play);
            }
        }

        if w > 36.0 {
            let label = if dragging_this {
                format!("{len:.1} s")
            } else {
                title.to_owned()
            };
            clip_p.text(
                rect.center(),
                Align2::CENTER_CENTER,
                label,
                FontId::proportional(11.0),
                t.text2,
            );
        }
    }

    if let Some((segment, start_x, original)) = start_trim {
        app.timeline.drag = Some(TimelineDrag::Trim {
            segment,
            start_x,
            original,
            seconds: original,
        });
    } else if let Some(s) = seek_to
        && let Some(vp) = app.doc.viewport()
    {
        app.transport.seek(vp, s);
    }
    if let Some(seg) = play
        && let Some(vp) = app.doc.viewport()
    {
        match seg {
            Segment::Intro => vp.play_range(0.0, app.transport.build_start()),
            _ => vp.play_range(app.transport.build_end(), 0.0),
        }
    }
    if let Some(c) = change {
        app.edited(c);
    }
}

/// The least width of the Intro and the Hero on the Sequence lane.
const SEQ_CLIP_W: f32 = 46.0;

/// The Intro's or the Hero's own menu, from a click on its clip: how long it lasts, and whether
/// the camera moves.
fn sequence_menu(
    app: &BrickMotionApp,
    resp: &egui::Response,
    seg: Segment,
    title: &str,
    length: f64,
    change: &mut Option<bm::Changed>,
    play: &mut Option<Segment>,
) {
    let t = app.theme;
    let open = (resp.clicked() || resp.secondary_clicked()).then_some(egui::SetOpenCommand::Toggle);
    egui::Popup::menu(resp)
        .open_memory(open)
        .close_behavior(egui::PopupCloseBehavior::CloseOnClickOutside)
        .show(|ui| {
            menu::prepare_width(ui, 250.0);
            let intro = seg == Segment::Intro;
            let about = if intro { "Before the first piece flies" } else { "After the last piece lands" };
            menu::header(ui, &t, title, Some(about));
            menu::separator(ui, &t);
            let id = ui.scope_id().with(("seq-length", title));
            let mut seconds = ui.data(|d| d.get_temp(id)).unwrap_or(length);
            let hi = length.max(10.0);
            match slider_row(ui, &t, ("seq-length", title), "Length", &mut seconds, 0.2..=hi, 0.1, |v| format!("{v:.1} s"), super::widgets::parse_number, true) {
                SliderEvent::Changing => {
                    ui.data_mut(|d| d.insert_temp(id, seconds));
                }
                SliderEvent::Committed(v) => {
                    ui.data_mut(|d| d.remove::<f64>(id));
                    if (v - length).abs() >= 0.05 {
                        *change = Some(app.doc.session().set_sequence_duration(seg, v));
                    }
                }
                SliderEvent::None => {
                    ui.data_mut(|d| d.remove::<f64>(id));
                }
            }
            if intro {
                let mut on = app.doc.session().sequence_move(seg);
                if super::widgets::switch_row(ui, &t, "Camera Moves In", &mut on, true) {
                    *change = Some(app.doc.session().set_sequence_move(seg, on));
                }
            } else {
                hero_choices(ui, app, change);
            }
            menu::separator(ui, &t);
            if menu::item(ui, &t, Some(Icon::Play), &format!("Play {title}"), None, app.transport.ready()) {
                *play = Some(seg);
            }
            if app.director {
                egui::Frame::NONE.inner_margin(egui::Margin::symmetric(10, 4)).show(ui, |ui| {
                    let note = "With Follow Camera on, the camera moves this way only where the Camera track has no keys.";
                    ui.add(egui::Label::new(RichText::new(note).size(11.0).color(t.text3)).wrap());
                });
            }
        });
}

/// What turns in the Hero, how far, and whether the camera closes in on the finished model.
fn hero_choices(ui: &mut Ui, app: &BrickMotionApp, change: &mut Option<bm::Changed>) {
    let t = app.theme;
    let saved = app.doc.session().hero_settings();
    let id = ui.scope_id().with("hero-draft");
    let mut hero = ui.data(|d| d.get_temp(id)).unwrap_or(saved);
    let (mut commit, mut held) = (false, false);

    let mut kind = if !hero.moves {
        2
    } else {
        usize::from(hero.turn_model)
    };
    egui::Frame::NONE
        .inner_margin(Margin::symmetric(0, 4))
        .show(ui, |ui| {
            if super::widgets::segmented(
                ui,
                &t,
                "hero-kind",
                &["Turn Camera", "Turn Model", "Still"],
                &mut kind,
                true,
            ) {
                hero.moves = kind != 2;
                if hero.moves {
                    hero.turn_model = kind == 1;
                }
                commit = true;
            }
        });
    let mut row = |ui: &mut Ui,
                   label: &str,
                   value: &mut f64,
                   range: std::ops::RangeInclusive<f64>,
                   step: f64,
                   show: fn(f64) -> String| {
        match slider_row(
            ui,
            &t,
            ("hero", label),
            label,
            value,
            range,
            step,
            show,
            super::widgets::parse_number,
            true,
        ) {
            SliderEvent::Changing => held = true,
            SliderEvent::Committed(v) => {
                *value = v;
                commit = true;
            }
            SliderEvent::None => {}
        }
    };
    let degrees = |v: f64| format!("{v:.0}°");
    if hero.moves {
        row(ui, "Turn", &mut hero.degrees, -360.0..=360.0, 5.0, degrees);
        row(ui, "Repeat", &mut hero.repeat, 1.0..=10.0, 1.0, |v| {
            if v.round() <= 1.0 {
                "Once".into()
            } else {
                format!("{v:.0}×")
            }
        });
    }
    let mut framed = hero.frame;
    super::widgets::switch_row(ui, &t, "Close In on the Model", &mut framed, true);
    if framed {
        row(ui, "Height", &mut hero.elevation, 5.0..=85.0, 1.0, degrees);
        row(ui, "Margin", &mut hero.margin, 1.0..=2.0, 0.01, |v| {
            format!("{v:.2}×")
        });
    }
    if framed != hero.frame {
        hero.frame = framed;
        commit = true;
    }
    if commit {
        ui.data_mut(|d| d.remove::<bm::playback::HeroSettings>(id));
        *change = Some(app.doc.session().set_hero_settings(&hero));
    } else if held {
        ui.data_mut(|d| d.insert_temp(id, hero));
    } else {
        ui.data_mut(|d| d.remove::<bm::playback::HeroSettings>(id));
    }
}

fn steps_lane(ui: &mut Ui, app: &mut BrickMotionApp, r: Rect, dur: f64) {
    let Some(lanes) = app.transport.lanes.clone() else {
        return;
    };
    if dur <= 0.0 || lanes.runs.is_empty() {
        return;
    }
    let t = app.theme;
    let view = app.timeline.view;
    let margin = 96.0 * dur / view.logical_width().max(1.0);
    let vis0 = view.visible_start() * dur - margin;
    let vis1 = view.visible_end() * dur + margin;
    let active_run = app.transport.playhead_run;
    let active_step = app.transport.current_step();

    let clip_p = ui.painter_at(r);
    let mut clicked_run: Option<(usize, usize)> = None;
    let mut double_clicked_step: Option<usize> = None;
    let mut menu_action: Option<(usize, StepMenuAction)> = None;
    let mut start_drag: Option<TimelineDrag> = None;
    let flights = app.transport.flights();
    let flown: HashMap<i32, f64> = lanes
        .steps
        .iter()
        .map(|s| {
            (
                s.step,
                s.flights
                    .iter()
                    .filter_map(|&i| flights.get(i))
                    .map(|f| f.end - f.start)
                    .sum(),
            )
        })
        .collect();
    let last_run: HashMap<i32, usize> = lanes.runs.iter().map(|r| (r.step, r.id)).collect();

    for run in &lanes.runs {
        if run.next < vis0 || run.start > vis1 {
            continue;
        }
        let Ok(step) = usize::try_from(run.step) else {
            continue;
        };
        let x0 = r.left() + view.screen_x(run.start, dur) as f32;
        let x1 = r.left() + view.screen_x(run.end, dur) as f32;
        let w = (x1 - x0 - 2.0).max(2.0);
        let rect = Rect::from_min_size(pos2(x0 + 1.0, r.top() + 5.0), vec2(w, r.height() - 10.0));
        if rect.right() < r.left() || rect.left() > r.right() {
            continue;
        }
        let visible_rect = rect.intersect(r);
        let handle;
        let selected = active_run == Some(run.id) || active_step == Some(step);

        let resp = ui.interact(
            visible_rect,
            ui.scope_id().with(("tl-run", run.id)),
            Sense::click_and_drag(),
        );
        if resp.drag_started_by(egui::PointerButton::Primary) && app.timeline.drag.is_none() {
            start_drag = Some(TimelineDrag::Step { step, at: None });
        }
        // The end of the step's last run stretches it.
        let seconds = flown.get(&run.step).copied().unwrap_or(0.0);
        let stretching = matches!(&app.timeline.drag, Some(TimelineDrag::StepTime { run: rid, .. }) if *rid == run.id);
        if (w >= 20.0 && seconds > 0.01 && last_run.get(&run.step) == Some(&run.id)) || stretching {
            let edge =
                Rect::from_min_max(pos2(rect.right() - 7.0, rect.top()), rect.max).intersect(r);
            let h = ui
                .interact(
                    edge,
                    ui.scope_id().with(("tl-run-end", run.id)),
                    Sense::drag(),
                )
                .on_hover_cursor(CursorIcon::ResizeHorizontal);
            h.widget_info(|| {
                WidgetInfo::labeled(
                    egui::Role::Slider,
                    true,
                    format!("Duration of Step {}", step + 1),
                )
            });
            if h.drag_started()
                && app.timeline.drag.is_none()
                && let Some(pos) = ui
                    .input(|i| i.pointer.press_origin())
                    .or_else(|| h.interact_pointer_pos())
            {
                let s = app.doc.session();
                let scope = bm::motion::MotionScope::Step;
                let now =
                    bm::motion::effective_motion(s, scope, step, s.motion_fields(scope, step, &[]))
                        .time;
                start_drag = Some(TimelineDrag::StepTime {
                    run: run.id,
                    step,
                    start_x: pos.x,
                    original: seconds,
                    from_time: now,
                    time: now,
                });
            }
            handle = h.hovered() || stretching;
        } else {
            handle = false;
        }
        let label_name = format!("Step {}", step + 1);
        resp.widget_info(|| WidgetInfo::selected(egui::Role::Button, true, selected, &label_name));

        let fill = if selected {
            t.accent_bg()
        } else if resp.hovered() {
            t.ink(26)
        } else {
            t.ink(15)
        };
        let stroke = Stroke::new(1.0, if selected { t.accent } else { t.ink(14) });
        clip_p.rect(
            rect,
            CornerRadius::same(6),
            fill,
            stroke,
            StrokeKind::Inside,
        );

        if w >= 22.0 {
            let title = app.steps.row(step).map(|s| s.title.as_str()).unwrap_or("");
            let text = if w > 88.0 && !title.is_empty() {
                format!("Step {} · {title}", step + 1)
            } else if w > 48.0 {
                format!("Step {}", step + 1)
            } else {
                format!("{}", step + 1)
            };
            let text_clip = rect.shrink2(vec2(6.0, 0.0)).intersect(r);
            if text_clip.width() > 2.0 {
                ui.painter().with_clip_rect(text_clip).text(
                    pos2(rect.left() + 7.0, rect.center().y),
                    Align2::LEFT_CENTER,
                    text,
                    FontId::proportional(11.0),
                    if selected { t.text1 } else { t.text2 },
                );
            }
        }

        if handle {
            clip_p.rect_filled(
                Rect::from_center_size(pos2(rect.right() - 4.0, rect.center().y), vec2(2.0, 12.0)),
                1.0,
                t.text2,
            );
        }
        match &app.timeline.drag {
            Some(TimelineDrag::StepTime {
                run: rid,
                original,
                from_time,
                time,
                ..
            }) if *rid == run.id => {
                let grown = original * time / from_time;
                let x = (x1 as f64 + (grown - original) / dur * view.logical_width()) as f32;
                clip_p.vline(x, r.y_range(), Stroke::new(1.5, t.accent));
                badge(
                    &clip_p,
                    &t,
                    pos2(x, r.center().y),
                    r,
                    &format!("{grown:.1} s · {time:.2}×"),
                );
            }
            Some(TimelineDrag::Step {
                step: from,
                at: Some(at),
            }) => {
                if *from == step {
                    clip_p.rect_filled(rect, 6.0, t.accent_a(50));
                }
                // The gap it goes in: before step `at`, or after the last one.
                let first = lanes
                    .runs
                    .iter()
                    .find(|q| q.step == *at as i32)
                    .map(|q| q.id);
                let x = if first == Some(run.id) {
                    Some(x0)
                } else if first.is_none() && step + 1 == *at {
                    Some(x1)
                } else {
                    None
                };
                if let Some(x) = x {
                    clip_p.vline(
                        x.max(r.left() + 1.0),
                        r.y_range(),
                        Stroke::new(2.0, t.accent),
                    );
                }
            }
            _ => {}
        }

        if resp.double_clicked() {
            double_clicked_step = Some(step);
        } else if resp.clicked() {
            clicked_run = Some((run.id, step));
        }

        let mut ctx_for_step = app.ctx();
        ctx_for_step.step = Some(step);
        resp.context_menu(|ui| {
            use super::menu;
            menu::prepare(ui);
            if menu::item(ui, &t, Some(Icon::Play), "Play Step", None, true) {
                menu_action = Some((step, StepMenuAction::PlayStep));
            }
            if menu::item(ui, &t, Some(Icon::Next), "Play to End", None, true) {
                menu_action = Some((step, StepMenuAction::PlayToEnd));
            }
            if menu::item(ui, &t, Some(Icon::Cursor), "Select Pieces", None, true) {
                menu_action = Some((step, StepMenuAction::SelectPieces));
            }
            if menu::item(ui, &t, Some(Icon::Fly), "Step Motion…", None, true) {
                menu_action = Some((step, StepMenuAction::Motion));
            }
            menu::separator(ui, &t);
            pause_menu(ui, &t, |seconds| {
                menu_action = Some((step, StepMenuAction::Pause(seconds)))
            });
            menu::separator(ui, &t);
            let entries: &[(&str, Icon, &str, bool)] = &[
                ("step.edit", Icon::Sliders, "Edit Step…", false),
                (
                    "step.insert_before",
                    Icon::Plus,
                    "Insert Step Before",
                    false,
                ),
                ("step.insert_after", Icon::Plus, "Insert Step After", false),
                ("step.split", Icon::Razor, "Split at Selection", false),
                ("step.merge", Icon::Group, "Merge with Next", false),
                ("model.to_step", Icon::Step, "Gather Selection Here", false),
                ("step.move_up", Icon::Up, "Move Step Up", false),
                ("step.move_down", Icon::Down, "Move Step Down", false),
                ("step.delete", Icon::Close, "Delete Step", true),
            ];
            for (k, &(cmd_id, ic, label, destructive)) in entries.iter().enumerate() {
                if matches!(k, 1 | 3 | 6 | 8) {
                    menu::separator(ui, &t);
                }
                let on = find(cmd_id).is_some_and(|c| enabled(c, &ctx_for_step));
                let clicked = if destructive {
                    menu::item_destructive(ui, &t, Some(ic), label, on)
                } else {
                    menu::item(ui, &t, Some(ic), label, None, on)
                };
                if clicked {
                    menu_action = Some((step, StepMenuAction::Command(cmd_id)));
                }
            }
        });
    }

    if let Some(drag) = start_drag {
        app.timeline.drag = Some(drag);
    } else if let Some(step) = double_clicked_step {
        app.edit.step = Some(step);
        let (session, vp) = app.doc.parts();
        if let Some(vp) = vp {
            app.transport.play_step(vp, session, step, false);
        }
    } else if let Some((run_id, step)) = clicked_run {
        app.edit.step = Some(step);
        if let Some(vp) = app.doc.viewport() {
            app.transport.select_run(vp, run_id);
        }
    } else if let Some((step, action)) = menu_action {
        app.edit.step = Some(step);
        match action {
            StepMenuAction::PlayStep => {
                let (session, vp) = app.doc.parts();
                if let Some(vp) = vp {
                    app.transport.play_step(vp, session, step, false);
                }
            }
            StepMenuAction::PlayToEnd => {
                let (session, vp) = app.doc.parts();
                if let Some(vp) = vp {
                    app.transport.play_step(vp, session, step, true);
                }
            }
            StepMenuAction::SelectPieces => {
                let pieces = app.doc.session().pieces_of_step(step);
                app.doc.session().select(&pieces, bm::SelectMode::Replace);
            }
            StepMenuAction::Motion => {
                let target = super::motion_panel::MotionTarget {
                    scope: bm::motion::MotionScope::Step,
                    step,
                    pieces: Vec::new(),
                };
                super::motion_panel::open(app, target);
            }
            StepMenuAction::Pause(seconds) => set_pause(app, step, seconds),
            StepMenuAction::Command(id) => {
                app.requested.push(id);
            }
        }
    }
}

enum StepMenuAction {
    PlayStep,
    PlayToEnd,
    SelectPieces,
    Motion,
    Pause(f64),
    Command(&'static str),
}

fn set_pause(app: &mut BrickMotionApp, step: usize, seconds: f64) {
    let c = app.doc.session().set_step_pause(step, seconds);
    app.edited(c);
}

/// What a step's menu and its pause's menu offer for the pause after it.
fn pause_menu(ui: &mut Ui, t: &Theme, mut pick: impl FnMut(f64)) {
    use super::menu;
    if menu::item(ui, t, Some(Icon::Plus), "1-Second Pause After", None, true) {
        pick(1.0);
    }
    if menu::item(ui, t, None, "Automatic Pause After", None, true) {
        pick(-1.0);
    }
    if menu::item_destructive(ui, t, Some(Icon::Close), "Delete Pause After", true) {
        pick(0.0);
    }
}

fn badge(p: &egui::Painter, t: &Theme, at: egui::Pos2, lane: Rect, text: &str) {
    let g = p.layout_no_wrap(text.to_owned(), FontId::monospace(10.0), t.text1);
    let w = g.size().x + 10.0;
    let x = at.x.clamp(
        lane.left() + w / 2.0,
        (lane.right() - w / 2.0).max(lane.left() + w / 2.0),
    );
    let r = Rect::from_center_size(pos2(x, at.y), vec2(w, 16.0));
    p.rect_filled(r, 4.0, t.bg2);
    p.rect_stroke(r, 4.0, Stroke::new(1.0, t.accent), StrokeKind::Inside);
    p.galley(r.center() - g.size() / 2.0, g, t.text1);
}

fn pauses_lane(ui: &mut Ui, app: &mut BrickMotionApp, r: Rect, dur: f64) {
    let Some(lanes) = app.transport.lanes.clone() else {
        return;
    };
    if dur <= 0.0 || lanes.runs.is_empty() {
        return;
    }
    let t = app.theme;
    let view = app.timeline.view;
    let margin = 96.0 * dur / view.logical_width().max(1.0);
    let vis0 = view.visible_start() * dur - margin;
    let vis1 = view.visible_end() * dur + margin;

    // Only the last run of each step owns that step's editable hold.
    let mut last_run: HashMap<i32, usize> = HashMap::new();
    for run in &lanes.runs {
        last_run.insert(run.step, run.id);
    }

    let clip_p = ui.painter_at(r);
    let mut start_hold: Option<(usize, usize, f32, f64)> = None;
    let mut focus_hold: Option<(usize, usize)> = None;
    let mut menu_pause: Option<(usize, f64)> = None;

    for run in &lanes.runs {
        let dragging_this = matches!(&app.timeline.drag, Some(TimelineDrag::Hold { run: rid, .. }) if *rid == run.id);
        if !dragging_this && (run.next < vis0 || run.end > vis1) {
            continue;
        }
        let gap = run.next - run.end;
        if !dragging_this && gap < 0.12 {
            continue;
        }
        let step_opt = usize::try_from(run.step)
            .ok()
            .filter(|&s| app.steps.row(s).is_some());
        let editable = step_opt.is_some() && last_run.get(&run.step) == Some(&run.id);

        let shown_secs = match &app.timeline.drag {
            Some(TimelineDrag::Hold {
                run: rid, seconds, ..
            }) if *rid == run.id => *seconds,
            _ => gap,
        };
        let x0 = r.left() + view.screen_x(run.end, dur) as f32;
        let x1 = r.left() + view.screen_x(run.end + shown_secs, dur) as f32;
        let w = (x1 - x0).max(4.0);
        let strip = Rect::from_min_size(pos2(x0, r.center().y - 6.0), vec2(w, 12.0));
        if strip.right() < r.left() || strip.left() > r.right() {
            continue;
        }
        let focused = app
            .timeline
            .focused_hold
            .is_some_and(|(rid, _)| rid == run.id);
        let fill = if dragging_this || focused {
            t.accent_a(110)
        } else {
            Theme::alpha(t.text2, 68)
        };
        clip_p.rect_filled(strip, 2.0, fill);

        if editable && let Some(step) = step_opt {
            let hit = Rect::from_min_size(
                pos2(strip.left(), r.top() + 2.0),
                vec2(w.max(12.0), r.height() - 4.0),
            )
            .intersect(r);
            let resp = ui
                .interact(
                    hit,
                    ui.scope_id().with(("tl-hold", run.id)),
                    Sense::click_and_drag(),
                )
                .on_hover_cursor(CursorIcon::ResizeHorizontal);
            resp.widget_info(|| {
                WidgetInfo::labeled(
                    egui::Role::Slider,
                    true,
                    format!("Hold after Step {}", step + 1),
                )
            });
            if w >= 6.0 {
                clip_p.rect_filled(
                    Rect::from_center_size(
                        pos2(strip.right() - 2.5, strip.center().y),
                        vec2(2.0, 8.0),
                    ),
                    1.0,
                    Theme::alpha(t.text1, 90),
                );
            }
            if resp.clicked() || resp.secondary_clicked() {
                focus_hold = Some((run.id, step));
            }
            resp.context_menu(|ui| {
                super::menu::prepare(ui);
                pause_menu(ui, &t, |seconds| menu_pause = Some((step, seconds)));
            });
            if resp.drag_started()
                && let Some(pos) = ui
                    .input(|i| i.pointer.press_origin())
                    .or_else(|| resp.interact_pointer_pos())
            {
                start_hold = Some((run.id, step, pos.x, gap));
            }
            if dragging_this {
                let badge = format!("{shown_secs:.1} s");
                let bg = Rect::from_center_size(
                    pos2(strip.right().min(r.right() - 20.0), r.center().y),
                    vec2(36.0, 16.0),
                );
                clip_p.rect_filled(bg, 4.0, t.bg2);
                clip_p.rect_stroke(bg, 4.0, Stroke::new(1.0, t.accent), StrokeKind::Inside);
                clip_p.text(
                    bg.center(),
                    Align2::CENTER_CENTER,
                    badge,
                    FontId::monospace(10.0),
                    t.text1,
                );
            }
        }
    }

    if let Some((run, step, start_x, original)) = start_hold {
        app.timeline.focused_hold = Some((run, step));
        app.timeline.drag = Some(TimelineDrag::Hold {
            run,
            step,
            start_x,
            original,
            seconds: original,
        });
    } else if let Some((step, seconds)) = menu_pause {
        app.timeline.focused_hold = None;
        set_pause(app, step, seconds);
    } else if let Some(fh) = focus_hold {
        app.timeline.focused_hold = Some(fh);
    } else if ui.input(|i| i.pointer.any_click()) {
        app.timeline.focused_hold = None; // clicked elsewhere
    }
}

/// Snaps track: one thin vertical tick at each flight's seat time (`end`), drawn only for visible times.
fn snaps_lane(ui: &Ui, app: &BrickMotionApp, r: Rect, dur: f64) {
    let t = app.theme;
    let flights = app.transport.flights();
    if dur <= 0.0 || flights.is_empty() {
        return;
    }
    let view = app.timeline.view;
    let vis0 = view.visible_start() * dur;
    let vis1 = view.visible_end() * dur;
    let p = ui.painter_at(r);
    let alpha = if app.prefs.play_snap_sounds { 95 } else { 32 };
    let stroke = Stroke::new(1.0, Theme::alpha(t.text1, alpha));
    let y0 = r.center().y - 7.0;
    let y1 = r.center().y + 7.0;
    // Track last painted pixel so 9,720 flights zoomed out never overdraw thousands of lines on one pixel.
    let mut last_px = i32::MIN;
    for f in flights {
        if f.end < vis0 || f.end > vis1 {
            continue;
        }
        let sx = r.left() + view.screen_x(f.end, dur) as f32;
        if sx < r.left() || sx > r.right() {
            continue;
        }
        let px = sx.round() as i32;
        if px == last_px {
            continue;
        }
        last_px = px;
        p.vline(sx, y0..=y1, stroke);
    }
}

fn diagnostics_popover(ui: &mut Ui, app: &mut BrickMotionApp) {
    let t = app.theme;
    let mut close = false;
    let mut pick: Option<(u32, f64)> = None;
    let diag_rows: Vec<(u32, f64, String, String, String, i32)> = app
        .transport
        .lanes
        .as_ref()
        .map(|l| {
            let flights = app.transport.flights();
            l.diagnostics
                .iter()
                .filter_map(|&idx| flights.get(idx))
                .map(|f| {
                    (
                        f.piece,
                        f.start,
                        f.name.clone(),
                        f.flag.clone(),
                        f.blocker.clone(),
                        f.step,
                    )
                })
                .collect()
        })
        .unwrap_or_default();
    let notes: Vec<String> = app.transport.notes().to_vec();

    let area = egui::Area::new(Id::unique("tl-diagnostics"))
        .order(Order::Foreground)
        .anchor(
            Align2::LEFT_BOTTOM,
            vec2(12.0, -(app.timeline.shown_height() + 10.0)),
        )
        .show(ui.ctx(), |ui| {
            float_frame(&t)
                .inner_margin(Margin::same(12))
                .show(ui, |ui| {
                    ui.set_width(320.0);
                    ui.horizontal(|ui| {
                        ui.label(RichText::new("Planner Diagnostics").strong().color(t.text1));
                        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                            if icon_button_tip(
                                ui,
                                &t,
                                Icon::Close,
                                "Close",
                                "Close",
                                true,
                                false,
                                22.0,
                            )
                            .clicked()
                            {
                                close = true;
                            }
                        });
                    });
                    ui.add_space(6.0);
                    for n in &notes {
                        ui.label(RichText::new(n).size(11.5).color(t.text2));
                    }
                    if !diag_rows.is_empty() {
                        ui.add_space(4.0);
                        egui::ScrollArea::vertical()
                            .max_height(220.0)
                            .auto_shrink([false, true])
                            .show(ui, |ui| {
                                for (piece, start, name, flag, blocker, step) in &diag_rows {
                                    let detail = if blocker.is_empty() {
                                        flag.clone()
                                    } else {
                                        format!("{flag} · {blocker}")
                                    };
                                    let label = format!("Step {} · {name} — {detail}", step + 1);
                                    if ui
                                        .add(
                                            egui::Button::new(
                                                RichText::new(label).size(11.5).color(t.text2),
                                            )
                                            .frame(false),
                                        )
                                        .clicked()
                                    {
                                        pick = Some((*piece, *start));
                                        close = true;
                                    }
                                }
                            });
                    }
                });
        });

    if area.response.clicked_elsewhere() {
        close = true;
    }
    if let Some((piece, start)) = pick {
        app.doc.session().select(&[piece], bm::SelectMode::Replace);
        if let Some(vp) = app.doc.viewport() {
            app.transport.seek(vp, start);
        }
    }
    if close {
        app.timeline.show_diagnostics = false;
    }
}
