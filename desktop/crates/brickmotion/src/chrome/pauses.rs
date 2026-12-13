//! The Pauses lane: the pause after each step, chosen one or several at a time and edited together,
//! and the switch that takes every pause out while keeping its length.
use std::collections::{BTreeSet, HashMap};

use bm::timeline::LaneRun;
use egui::{
    Align, Align2, CursorIcon, DragValue, FontId, Key, Layout, Modifiers, Order, Rect, RichText,
    Sense, Stroke, StrokeKind, Ui, UiBuilder, WidgetInfo, pos2, vec2,
};

use super::menu;
use super::timeline::TimelineDrag;
use super::widgets::pill_switch;
use crate::icons::Icon;
use crate::theme::Theme;
use crate::transport::Clock;
use crate::{BrickMotionApp, Workspace};

/// A gap this short is only the one between any two parts: the step has no pause.
const NO_PAUSE: f64 = 0.12;
const LONGEST: f64 = 10.0;

#[derive(Default)]
pub struct Pauses {
    /// The chosen pauses, by the step they follow.
    picked: BTreeSet<usize>,
    /// Where a ⇧-click's range starts.
    anchor: Option<usize>,
    /// The document and structure the choice was made in; steps may have moved in any other.
    seen: Option<(u64, u64)>,
    /// Lengths written since the last finished plan, which the lane does not show yet.
    written: HashMap<usize, f64>,
    /// The length being typed or dragged in the lane's head.
    draft: Option<f64>,
    /// The switch, read once per version.
    off: bool,
    read: Option<(u64, u64)>,
    /// The lane was drawn since the last `sync`, and where.
    shown: bool,
    lane: Option<Rect>,
    head: Option<Rect>,
}

impl Pauses {
    /// Every pause is switched off.
    pub fn off(&self) -> bool {
        self.off
    }

    /// The steps whose pauses are chosen.
    pub fn picked(&self) -> Vec<usize> {
        self.picked.iter().copied().collect()
    }

    pub fn clear(&mut self) {
        self.picked.clear();
        self.anchor = None;
        self.draft = None;
    }

    fn pick_only(&mut self, step: usize) {
        self.picked = BTreeSet::from([step]);
        self.anchor = Some(step);
        self.draft = None;
    }
}

/// The runs of the build with the wait after each: from where its last piece, or the side build
/// joined after it, has landed (`end`) to where the next run starts (`next`).
fn waits(lanes: &bm::timeline::BuildLanes) -> Vec<LaneRun> {
    let mut runs = lanes.runs.clone();
    for s in lanes.submodels.iter().filter(|s| s.scheduled) {
        let Some(attach) = s.attach else { continue };
        let at = runs.partition_point(|run| run.next <= attach);
        if let Some(run) = runs.get_mut(at)
            && attach >= run.end - 1e-6
        {
            run.end = run.end.max(s.end).min(run.next);
        }
    }
    runs
}

/// The steps whose pause can be changed, with the run it follows, in the order they are built.
fn editable(app: &BrickMotionApp) -> Vec<(usize, LaneRun)> {
    app.transport
        .lanes
        .as_ref()
        .map_or_else(Vec::new, |lanes| editable_of(app, &waits(lanes)))
}

fn editable_of(app: &BrickMotionApp, runs: &[LaneRun]) -> Vec<(usize, LaneRun)> {
    // A step built in several runs has its pause after the last.
    let mut last: HashMap<i32, usize> = HashMap::new();
    for run in runs {
        last.insert(run.step, run.id);
    }
    runs.iter()
        .filter(|run| last.get(&run.step) == Some(&run.id))
        .filter_map(|run| {
            let step = usize::try_from(run.step).ok()?;
            app.steps.row(step).map(|_| (step, *run))
        })
        .collect()
}

/// How long the pause after `step` is: as last written, as chosen, or as the plan has it.
fn length(app: &BrickMotionApp, step: usize, run: &LaneRun) -> f64 {
    if let Some(&s) = app.timeline.pauses.written.get(&step) {
        return s;
    }
    let chosen = app.steps.row(step).map_or(0.0, |r| r.pause_after);
    if chosen > 0.0 {
        return chosen;
    }
    let gap = run.next - run.end;
    if gap < NO_PAUSE { 0.0 } else { tenths(gap) }
}

fn tenths(seconds: f64) -> f64 {
    ((seconds * 10.0).round() / 10.0).clamp(0.0, LONGEST)
}

/// Writes the pauses after these steps as one edit; negative as the planner has it.
pub fn commit(app: &mut BrickMotionApp, pauses: &[(usize, f64)]) {
    if pauses.is_empty() || app.timeline.pauses.off {
        return;
    }
    let s = app.doc.session();
    let c = s.set_step_pauses(pauses);
    let now = (s.generation(), s.structure_version());
    let refused = c.refused.is_some();
    app.edited(c);
    // This edit moved no step: the choice still names the same ones.
    app.timeline.pauses.seen = Some(now);
    if refused {
        return;
    }
    for &(step, seconds) in pauses {
        if seconds < 0.0 {
            app.timeline.pauses.written.remove(&step);
        } else {
            app.timeline.pauses.written.insert(step, tenths(seconds));
        }
    }
}

/// Gives every chosen pause this length.
pub fn commit_picked(app: &mut BrickMotionApp, seconds: f64) {
    let pauses: Vec<(usize, f64)> = app
        .timeline
        .pauses
        .picked
        .iter()
        .map(|&step| (step, seconds))
        .collect();
    commit(app, &pauses);
}

fn commit_draft(app: &mut BrickMotionApp) {
    if let Some(seconds) = app.timeline.pauses.draft.take() {
        commit_picked(app, seconds);
    }
}

/// Keeps the choice only while it can be seen and still names the same steps, and drops it when
/// the pointer is pressed elsewhere, so ⌫ never takes out pauses meant for something else.
pub fn sync(app: &mut BrickMotionApp, ctx: &egui::Context) {
    let s = app.doc.session();
    let version = (s.generation(), s.version());
    let structure = (s.generation(), s.structure_version());
    if app.timeline.pauses.read != Some(version) {
        app.timeline.pauses.off = s.build_settings().pauses_off;
        app.timeline.pauses.read = Some(version);
    }
    if app.transport.version == Some(version.1) {
        app.timeline.pauses.written.clear();
    }
    let shown = std::mem::take(&mut app.timeline.pauses.shown);
    if app.timeline.pauses.seen != Some(structure) {
        app.timeline.pauses.clear();
        app.timeline.pauses.written.clear();
        app.timeline.pauses.seen = Some(structure);
    }
    if app.timeline.pauses.picked.is_empty() {
        return;
    }
    if app.timeline.pauses.off || (!shown && app.transport.lanes.is_some()) {
        app.timeline.pauses.clear();
        return;
    }
    let pressed = ctx.input(|i| {
        i.pointer
            .any_pressed()
            .then(|| i.pointer.interact_pos())
            .flatten()
    });
    if let Some(at) = pressed {
        let p = &app.timeline.pauses;
        let own = [p.lane, p.head, app.timeline.last_ruler_rect]
            .into_iter()
            .flatten()
            .any(|r| r.contains(at));
        // A menu opened on a pause is over everything else.
        let over = ctx
            .layer_id_at(at)
            .is_some_and(|l| matches!(l.order, Order::Foreground | Order::Tooltip));
        if !own && !over {
            commit_draft(app);
            app.timeline.pauses.clear();
        }
    }
}

/// ⌫ takes the chosen pauses out, ← and → change each by a tenth, Esc drops the choice.
pub fn keyboard(app: &mut BrickMotionApp, ctx: &egui::Context) {
    if !can_edit(app)
        || app.text_focus
        || app.palette.open
        || app.timeline.drag.is_some()
        || egui::Popup::is_any_open(ctx)
        || super::widgets::slider_active(ctx)
    {
        return;
    }
    let pressed = |key| ctx.input_mut(|i| i.consume_key(Modifiers::NONE, key));
    if pressed(Key::Delete) | pressed(Key::Backspace) {
        commit_picked(app, 0.0);
    } else if pressed(Key::Escape) {
        app.timeline.pauses.clear();
    } else {
        let by =
            f64::from(i32::from(pressed(Key::ArrowRight)) - i32::from(pressed(Key::ArrowLeft)));
        if by != 0.0 {
            let pauses: Vec<(usize, f64)> = editable(app)
                .iter()
                .filter(|(step, _)| app.timeline.pauses.picked.contains(step))
                .map(|(step, run)| (*step, tenths(length(app, *step, run) + 0.1 * by)))
                .collect();
            commit(app, &pauses);
        }
    }
}

fn can_edit(app: &BrickMotionApp) -> bool {
    !app.timeline.pauses.picked.is_empty()
        && !app.timeline.pauses.off
        && app.workspace == Workspace::Animate
        && app.transport.clock() == Clock::Build
}

/// Select All while a pause is chosen chooses every pause. False when none is.
pub fn select_all(app: &mut BrickMotionApp) -> bool {
    if !can_edit(app) || app.text_focus {
        return false;
    }
    app.timeline.pauses.picked = editable(app).iter().map(|(step, _)| *step).collect();
    app.timeline.pauses.draft = None;
    true
}

/// Dragging over the lane chooses every pause it touches, with those it started with.
pub fn pick_between(app: &mut BrickMotionApp, base: &BTreeSet<usize>, from: f64, to: f64) {
    let (a, b) = (from.min(to), from.max(to));
    let mut picked = base.clone();
    let runs = app
        .transport
        .lanes
        .as_ref()
        .map_or_else(Vec::new, |l| waits(l));
    let own: BTreeSet<usize> = editable_of(app, &runs).iter().map(|(s, _)| *s).collect();
    picked.extend(
        runs.iter()
            .filter(|run| run.end <= b && run.next >= a)
            .filter_map(|run| usize::try_from(run.step).ok())
            .filter(|step| own.contains(step)),
    );
    app.timeline.pauses.anchor = picked.first().copied();
    app.timeline.pauses.picked = picked;
    app.timeline.pauses.draft = None;
}

/// What a step's menu and its pause's menu offer for the pause after it.
pub fn menu_items(ui: &mut Ui, t: &Theme, count: usize, enabled: bool, mut pick: impl FnMut(f64)) {
    let (one, auto, delete) = if count > 1 {
        ("1-Second Pauses", "Automatic Pauses", "Delete Pauses")
    } else {
        (
            "1-Second Pause After",
            "Automatic Pause After",
            "Delete Pause After",
        )
    };
    if menu::item(ui, t, Some(Icon::Plus), one, None, enabled) {
        pick(1.0);
    }
    if menu::item(ui, t, None, auto, None, enabled) {
        pick(-1.0);
    }
    if menu::item_destructive(ui, t, Some(Icon::Close), delete, enabled) {
        pick(0.0);
    }
}

/// The right of the lane's head: how many pauses are chosen, their length, and the switch.
pub fn head(ui: &mut Ui, app: &mut BrickMotionApp, r: Rect) {
    app.timeline.pauses.head = Some(r);
    let t = app.theme;
    let mut on = !app.timeline.pauses.off;
    let has_document = app.has_document;
    ui.scope_builder(
        UiBuilder::new()
            .max_rect(r.shrink2(vec2(10.0, 0.0)))
            .layout(Layout::right_to_left(Align::Center)),
        |ui| {
            ui.spacing_mut().item_spacing.x = 7.0;
            if pill_switch(ui, &t, "Pauses Between Steps", &mut on, has_document) {
                let mut settings = app.doc.session().build_settings();
                settings.pauses_off = !on;
                let c = app.doc.session().set_build_settings(&settings);
                app.edited(c);
                app.timeline.pauses.clear();
            }
            if on && !app.timeline.pauses.picked.is_empty() {
                length_field(ui, app);
                ui.label(
                    RichText::new(format!("{} selected", app.timeline.pauses.picked.len()))
                        .size(11.0)
                        .color(t.text2),
                );
            }
        },
    );
}

fn length_field(ui: &mut Ui, app: &mut BrickMotionApp) {
    let lengths: Vec<f64> = editable(app)
        .iter()
        .filter(|(step, _)| app.timeline.pauses.picked.contains(step))
        .map(|(step, run)| length(app, *step, run))
        .collect();
    let Some(&first) = lengths.first() else {
        return;
    };
    // Below zero stands for lengths that differ, so typing any one of them is still a change.
    let same = lengths.iter().all(|l| (l - first).abs() < 0.05);
    let mut seconds = app
        .timeline
        .pauses
        .draft
        .unwrap_or(if same { first } else { -1.0 });
    let field = ui
        .add(
            DragValue::new(&mut seconds)
                .range(0.0..=LONGEST)
                .clamp_existing_to_range(false)
                .speed(0.02)
                .custom_formatter(|v, _| {
                    if v < 0.0 {
                        "Mixed".to_owned()
                    } else {
                        format!("{v:.1} s")
                    }
                })
                .custom_parser(|text| text.trim().trim_end_matches('s').trim().parse().ok()),
        )
        .on_hover_text("Length of the selected pauses");
    field.widget_info(|| {
        WidgetInfo::labeled(egui::Role::SpinButton, true, "Length of Selected Pauses")
    });
    if field.changed() {
        app.timeline.pauses.draft = Some(tenths(seconds));
    }
    if ui.input(|i| i.key_pressed(Key::Escape)) {
        app.timeline.pauses.draft = None;
    } else if !field.has_focus() && !field.dragged() {
        commit_draft(app);
    }
}

pub fn lane(ui: &mut Ui, app: &mut BrickMotionApp, r: Rect, dur: f64) {
    app.timeline.pauses.shown = true;
    app.timeline.pauses.lane = Some(r);
    let Some(lanes) = app.transport.lanes.clone() else {
        return;
    };
    if dur <= 0.0 || lanes.runs.is_empty() {
        return;
    }
    let t = app.theme;
    if app.timeline.pauses.off {
        ui.painter().text(
            pos2(r.left() + 12.0, r.center().y),
            Align2::LEFT_CENTER,
            "Pauses are off. Their lengths are kept.",
            FontId::proportional(11.5),
            t.text3,
        );
        return;
    }
    let view = app.timeline.view;
    let margin = 96.0 * dur / view.logical_width().max(1.0);
    let vis0 = view.visible_start() * dur - margin;
    let vis1 = view.visible_end() * dur + margin;
    let mods = ui.input(|i| i.modifiers);
    let adding = mods.command || mods.shift;
    let p = ui.painter_at(r);

    // Under the pauses, so each of them still takes its own clicks.
    let back = ui.interact(r, ui.scope_id().with("tl-pauses"), Sense::click_and_drag());
    if back.clicked() && !adding {
        app.timeline.pauses.clear();
    }
    if back.drag_started()
        && let Some(at) = ui
            .input(|i| i.pointer.press_origin())
            .or_else(|| back.interact_pointer_pos())
    {
        let from = view.time_at(f64::from(at.x - r.left()), dur);
        let base = if adding {
            app.timeline.pauses.picked.clone()
        } else {
            BTreeSet::new()
        };
        app.timeline.drag = Some(TimelineDrag::PausePick {
            base,
            from,
            to: from,
        });
    }

    let runs = waits(&lanes);
    let editable = editable_of(app, &runs);
    let by_run: HashMap<usize, usize> =
        editable.iter().map(|(step, run)| (run.id, *step)).collect();
    let steps: BTreeSet<usize> = editable.iter().map(|(step, _)| *step).collect();
    let dragged = match &app.timeline.drag {
        Some(TimelineDrag::Hold { step, seconds, .. }) => Some((*step, *seconds)),
        _ => None,
    };
    let picked = app.timeline.pauses.picked.clone();
    let mut start: Option<(usize, usize, f32, f64)> = None;
    let mut clicked: Option<usize> = None;
    let mut menu_open: Option<usize> = None;
    let mut chosen: Option<f64> = None;
    let mut all = false;
    let mut last_mark = f32::NEG_INFINITY;

    // The steps' own pauses last, so their handles lie over the others'.
    let (own, others): (Vec<&LaneRun>, Vec<&LaneRun>) =
        runs.iter().partition(|run| by_run.contains_key(&run.id));
    for run in others.into_iter().chain(own) {
        let step = by_run.get(&run.id).copied();
        // Where the build leaves a step and comes back: its pause is chosen with the step's own.
        let between = if step.is_none() {
            usize::try_from(run.step).ok().filter(|s| steps.contains(s))
        } else {
            None
        };
        let is_picked = step.or(between).is_some_and(|s| picked.contains(&s));
        // The whole choice takes the length of the one being dragged.
        let preview = dragged.filter(|_| step.is_some() && is_picked);
        if preview.is_none() && (run.next < vis0 || run.end > vis1) {
            continue;
        }
        let gap = run.next - run.end;
        let seconds = preview.map_or(gap, |(_, seconds)| seconds);
        let x0 = r.left() + view.screen_x(run.end, dur) as f32;
        let x1 = r.left() + view.screen_x(run.end + seconds, dur) as f32;
        let fill = if is_picked || preview.is_some() {
            t.accent_a(if preview.is_some() { 150 } else { 110 })
        } else {
            Theme::alpha(t.text2, 68)
        };
        let none = seconds < NO_PAUSE;
        let (strip, hit) = if none {
            // No pause here: a thin mark to choose it by, at most one every few pixels.
            if step.is_none() || (!is_picked && x0 - last_mark < 4.0) {
                continue;
            }
            last_mark = x0;
            let strip = Rect::from_center_size(pos2(x0, r.center().y), vec2(2.0, 12.0));
            (strip, strip.expand2(vec2(4.0, 5.0)))
        } else {
            let w = (x1 - x0).max(4.0);
            let strip = Rect::from_min_size(pos2(x0, r.center().y - 6.0), vec2(w, 12.0));
            if step.is_some() {
                last_mark = strip.right();
            }
            // Wide enough to take hold of, but never over the next pause.
            let room = runs.get(run.id + 1).map_or(12.0, |next| {
                r.left() + view.screen_x(next.end, dur) as f32 - x0 - 1.0
            });
            let reach = if step.is_some() {
                12.0_f32.min(room)
            } else {
                w
            };
            let hit = Rect::from_min_size(
                pos2(x0, r.top() + 2.0),
                vec2(w.max(reach), r.height() - 4.0),
            );
            (strip, hit)
        };
        if strip.right() < r.left() || strip.left() > r.right() {
            continue;
        }
        let round = if none { 1.0 } else { 2.0 };
        p.rect_filled(strip, round, fill);
        if is_picked {
            p.rect_stroke(strip, round, Stroke::new(1.0, t.accent), StrokeKind::Inside);
        }
        if let Some(step) = between {
            let resp = ui
                .interact(
                    hit.intersect(r),
                    ui.scope_id().with(("tl-between", run.id)),
                    Sense::click(),
                )
                .on_hover_cursor(CursorIcon::PointingHand)
                .on_hover_text(format!(
                    "Pause while Step {} is still being built",
                    step + 1
                ));
            resp.widget_info(|| {
                WidgetInfo::selected(
                    egui::Role::Button,
                    true,
                    is_picked,
                    format!("Pause within Step {}", step + 1),
                )
            });
            if resp.clicked() {
                clicked = Some(step);
            }
            if resp.secondary_clicked() {
                menu_open = Some(step);
            }
            resp.context_menu(|ui| {
                menu::prepare(ui);
                let count = if is_picked { picked.len() } else { 1 };
                menu_items(ui, &t, count, true, |seconds| chosen = Some(seconds));
                menu::separator(ui, &t);
                if menu::item(ui, &t, None, "Select All Pauses", Some("⌘A"), true) {
                    all = true;
                }
            });
        }
        let Some(step) = step else { continue };
        if strip.width() >= 6.0 {
            p.rect_filled(
                Rect::from_center_size(pos2(strip.right() - 2.5, strip.center().y), vec2(2.0, 8.0)),
                1.0,
                Theme::alpha(t.text1, 90),
            );
        }
        let resp = ui
            .interact(
                hit.intersect(r),
                ui.scope_id().with(("tl-hold", run.id)),
                Sense::click_and_drag(),
            )
            .on_hover_cursor(CursorIcon::ResizeHorizontal);
        resp.widget_info(|| {
            WidgetInfo::selected(
                egui::Role::Slider,
                true,
                is_picked,
                format!("Hold after Step {}", step + 1),
            )
        });
        if resp.clicked() {
            clicked = Some(step);
        }
        if resp.secondary_clicked() {
            menu_open = Some(step);
        }
        resp.context_menu(|ui| {
            menu::prepare(ui);
            let count = if is_picked { picked.len() } else { 1 };
            menu_items(ui, &t, count, true, |seconds| chosen = Some(seconds));
            menu::separator(ui, &t);
            if menu::item(ui, &t, None, "Select All Pauses", Some("⌘A"), true) {
                all = true;
            }
        });
        if resp.drag_started()
            && let Some(at) = ui
                .input(|i| i.pointer.press_origin())
                .or_else(|| resp.interact_pointer_pos())
        {
            start = Some((run.id, step, at.x, length(app, step, run)));
        }
        if dragged.is_some_and(|(s, _)| s == step) {
            let badge = Rect::from_center_size(
                pos2(strip.right().min(r.right() - 20.0), r.center().y),
                vec2(36.0, 16.0),
            );
            p.rect_filled(badge, 4.0, t.bg2);
            p.rect_stroke(badge, 4.0, Stroke::new(1.0, t.accent), StrokeKind::Inside);
            p.text(
                badge.center(),
                Align2::CENTER_CENTER,
                format!("{seconds:.1} s"),
                FontId::monospace(10.0),
                t.text1,
            );
        }
    }

    if let Some(TimelineDrag::PausePick { from, to, .. }) = &app.timeline.drag {
        let x = |time: f64| r.left() + view.screen_x(time, dur) as f32;
        let band = Rect::from_x_y_ranges(
            x(from.min(*to))..=x(from.max(*to)),
            r.top() + 2.0..=r.bottom() - 3.0,
        );
        p.rect(
            band,
            2.0,
            t.accent_a(30),
            Stroke::new(1.0, t.accent_a(150)),
            StrokeKind::Inside,
        );
    }

    let pauses = &mut app.timeline.pauses;
    if let Some((run, step, start_x, original)) = start {
        if !pauses.picked.contains(&step) {
            pauses.pick_only(step);
        }
        app.timeline.drag = Some(TimelineDrag::Hold {
            run,
            step,
            start_x,
            original,
            seconds: original,
        });
    } else if all {
        pauses.picked = editable.iter().map(|(step, _)| *step).collect();
        pauses.draft = None;
    } else if let Some(seconds) = chosen {
        commit_picked(app, seconds);
    } else if let Some(step) = menu_open {
        if !pauses.picked.contains(&step) {
            pauses.pick_only(step);
        }
    } else if let Some(step) = clicked {
        pauses.draft = None;
        let place = |s: usize| editable.iter().position(|(e, _)| *e == s);
        if mods.shift
            && let Some(from) = pauses.anchor.and_then(place)
            && let Some(to) = place(step)
        {
            let range = editable[from.min(to)..=from.max(to)]
                .iter()
                .map(|(s, _)| *s);
            if mods.command {
                pauses.picked.extend(range);
            } else {
                pauses.picked = range.collect();
            }
        } else if mods.command {
            if !pauses.picked.remove(&step) {
                pauses.picked.insert(step);
            }
            pauses.anchor = Some(step);
        } else {
            pauses.pick_only(step);
        }
    }
}
