//! The Side Build panel: one group on the Side builds lane, set as the author wants it. Where its
//! parts are joined, where it is built beside the model, how far in front of its way in it is
//! joined at the model, and the timing of its move into the model. Unset values are the
//! planner's and read "Automatic" or "Inherit · value" in grey, as the Build Motion panel does.
use bm::motion::{MotionFields, MotionScope, SideBuildSettings, effective_motion};
use bm::settings::AssemblySpot;
use bm::timeline::{JoinMode, LaneSubmodel};
use egui::{CornerRadius, RichText, Stroke, Ui, vec2};

use super::float_panel::{self, Head, PanelKind, group_heading};
use super::motion_panel::{multiplier, percent};
use super::side_builds::JoinAction;
use super::widgets::{
    SliderEvent, SliderLook, footnote, hairline, inset_group, parse_number, popup_row,
    secondary_button, slider_row_with, switch_row,
};
use crate::BrickMotionApp;
use crate::icons::Icon;

/// A timing slider: label, own value, inherited value, range and format.
type TimingRow = (
    &'static str,
    f64,
    f64,
    std::ops::RangeInclusive<f64>,
    fn(f64) -> String,
);

/// The group the panel edits, by the pieces it had when it was opened.
#[derive(Clone, Debug, PartialEq)]
pub struct SideBuildTarget {
    pub pieces: Vec<u32>,
    pub from_file: bool,
    pub custom: bool,
    pub item: u64,
    pub name: String,
}

#[derive(Default)]
pub struct SideBuildPanel {
    /// Open while Some.
    pub target: Option<SideBuildTarget>,
    /// Changes made (tests read it).
    pub commits: usize,
    /// The structure the target's piece indices were read in; a removal closes the panel.
    structure: Option<u64>,
    /// The way home drawn in the view.
    pub way: crate::group_path::WayEdit,
}

/// Opens the panel on a lane group.
pub fn open(app: &mut BrickMotionApp, group: &LaneSubmodel) {
    let pieces = group
        .pieces
        .iter()
        .map(|&p| app.transport.current_piece(p))
        .collect();
    app.side_build.target = Some(SideBuildTarget {
        pieces,
        from_file: group.from_file,
        custom: group.custom,
        item: group.item,
        name: group.name.clone(),
    });
    app.side_build.structure = Some(app.doc.session().structure_version());
    app.panels.unfold(PanelKind::SideBuild);
}

pub fn is_open(app: &BrickMotionApp) -> bool {
    app.side_build.target.is_some()
}

/// The lane's group of these pieces now, if the plan still makes it (on Side builds or Submodels).
fn live_group(app: &BrickMotionApp, target: &SideBuildTarget) -> Option<LaneSubmodel> {
    let lanes = app.transport.lanes.as_ref()?;
    let mut want = target.pieces.clone();
    want.sort_unstable();
    let matches_pieces = |g: &LaneSubmodel| {
        let mut have: Vec<u32> = g
            .pieces
            .iter()
            .map(|&p| app.transport.current_piece(p))
            .collect();
        have.sort_unstable();
        have == want
    };
    lanes
        .submodels
        .iter()
        .filter(|g| g.scheduled)
        .find(|g| matches_pieces(g))
        .or_else(|| {
            lanes
                .submodels
                .iter()
                .filter(|g| !g.scheduled)
                .find(|g| matches_pieces(g))
        })
        .or_else(|| {
            (target.from_file && target.item != 0).then(|| {
                lanes
                    .submodels
                    .iter()
                    .filter(|g| g.from_file && g.item == target.item)
                    .max_by_key(|g| g.scheduled)
            })?
        })
        .cloned()
}

fn commit(app: &mut BrickMotionApp, target: &SideBuildTarget, settings: SideBuildSettings) {
    let c = app
        .doc
        .session()
        .set_side_build(&target.pieces, target.from_file, settings);
    app.side_build.commits += 1;
    app.edited(c);
}

/// A submodel use's own build spot (its assembly plane), and where it is built now.
fn file_spot(app: &mut BrickMotionApp, item: u64) -> (Option<AssemblySpot>, Option<AssemblySpot>) {
    let Some(vp) = app.doc.viewport() else {
        return (None, None);
    };
    let planes = vp.assembly_planes();
    let Some(row) = planes.rows.iter().find(|r| r.item == item) else {
        return (None, None);
    };
    (
        row.placed.then_some(row.spot),
        row.has_display.then_some(row.display),
    )
}

fn set_file_spot(app: &mut BrickMotionApp, item: u64, spot: Option<AssemblySpot>) {
    let c = app.doc.session().set_assembly_spot(item, spot, false);
    app.side_build.commits += 1;
    app.edited(c);
}

pub fn show(ui: &mut Ui, app: &mut BrickMotionApp, area: egui::Rect, next_top: &mut f32) {
    if app
        .side_build
        .structure
        .is_some_and(|v| v != app.doc.session().structure_version())
    {
        app.side_build.target = None;
        app.side_build.structure = None;
        app.side_build.way = Default::default();
    }
    let Some(target) = app.side_build.target.clone() else {
        return;
    };
    let out = float_panel::show(
        ui,
        app,
        area,
        next_top,
        PanelKind::SideBuild,
        Head {
            icon: if target.from_file {
                Icon::Layers
            } else {
                Icon::Stage
            },
            title: if target.from_file { "Submodel" } else { "" },
            subtitle: &target.name,
        },
        |ui, app| body(ui, app, &target),
    );
    if out.close {
        app.side_build.target = None;
        app.side_build.way = Default::default();
    }
}

fn body(ui: &mut Ui, app: &mut BrickMotionApp, target: &SideBuildTarget) {
    let t = app.theme;
    let group = live_group(app, target);
    let effective_item = group
        .as_ref()
        .map(|g| g.item)
        .filter(|&id| id != 0)
        .unwrap_or(target.item);
    let resolved = SideBuildTarget {
        item: effective_item,
        custom: group.as_ref().map_or(target.custom, |g| g.custom),
        ..target.clone()
    };
    let target = &resolved;
    let own = app
        .doc
        .session()
        .side_build(&target.pieces, target.from_file);
    let joined = group.as_ref().map_or(JoinMode::Automatic, |g| g.joined);
    let choice = group.as_ref().map_or(JoinMode::Automatic, |g| g.choice);
    let adjustable = group.as_ref().is_some_and(|g| g.adjustable);

    // Where its parts are joined.
    group_heading(ui, &t, "Join its parts", "");
    inset_group(ui, |ui| {
        let bs = app.doc.session().build_settings();
        let default = if target.from_file && bs.order == bm::settings::BuildOrder::BottomUp {
            "Built in place"
        } else if bs.join_at_model {
            "At the Model"
        } else {
            "At the Side"
        };
        let auto = format!("Automatic · {default}");
        let options = [auto.as_str(), "At the Side", "At the Model", "One by One"];
        let modes = [
            JoinMode::Automatic,
            JoinMode::Side,
            JoinMode::Model,
            JoinMode::OneByOne,
        ];
        let mut at = modes.iter().position(|m| *m == choice).unwrap_or(0);
        let current = options[at].to_owned();
        if popup_row(
            ui,
            &t,
            "side_build_join",
            "Join",
            &current,
            &options,
            &mut at,
            adjustable,
        ) && modes[at] != choice
        {
            super::side_builds::apply(
                app,
                JoinAction::Set {
                    pieces: target.pieces.clone(),
                    from_file: target.from_file,
                    mode: modes[at],
                },
            );
            app.side_build.commits += 1;
        }
    });
    match &group {
        None => footnote(
            ui,
            &t,
            "The plan does not make this group now. Its settings are kept for when it does.",
        ),
        Some(g) if !g.reason.is_empty() => footnote(ui, &t, &g.reason),
        _ => {}
    }

    match joined {
        JoinMode::Side => {
            side_section(ui, app, target, own);
            way_section(ui, app, target);
        }
        JoinMode::Model => model_section(ui, app, target, own),
        _ => {}
    }
    if matches!(joined, JoinMode::Side | JoinMode::Model) {
        move_section(ui, app, target, own);
    }

    if !target.from_file {
        ui.add_space(6.0);
        inset_group(ui, |ui| {
            ui.horizontal(|ui| {
                ui.add_space(10.0);
                let btn = egui::Button::new(
                    RichText::new("Remove Side Build")
                        .size(12.0)
                        .color(t.danger),
                )
                .fill(t.ink(10))
                .stroke(Stroke::new(0.5, t.ink(20)))
                .corner_radius(CornerRadius::same(6))
                .min_size(vec2(0.0, 26.0));
                if ui.add(btn).clicked() {
                    super::side_builds::apply(
                        app,
                        JoinAction::Remove {
                            pieces: target.pieces.clone(),
                            from_file: false,
                        },
                    );
                    app.side_build.commits += 1;
                }
            });
            ui.add_space(4.0);
        });
        footnote(
            ui,
            &t,
            if target.custom {
                "Removes this custom side build so its parts fly on their own."
            } else {
                "Dissolves this side build and removes it from the lane so its parts fly one by one."
            },
        );
    }

    let mut reset = false;
    float_panel::footer(
        ui,
        &t,
        "Saves live · one undo per release",
        "Reset All",
        || reset = true,
    );
    if reset {
        commit(app, target, SideBuildSettings::default());
        if target.from_file && target.item != 0 && file_spot(app, target.item).0.is_some() {
            set_file_spot(app, target.item, None);
        }
    }
}

/// Built beside the model: Automatic, or on a spot the author placed.
fn side_section(
    ui: &mut Ui,
    app: &mut BrickMotionApp,
    target: &SideBuildTarget,
    own: SideBuildSettings,
) {
    let t = app.theme;
    let use_file_spot = target.from_file && target.item != 0;
    let (placed, now) = if use_file_spot {
        file_spot(app, target.item)
    } else {
        let now = app
            .doc
            .viewport()
            .and_then(|vp| vp.side_build_spot(&target.pieces))
            .map(|(x, z)| AssemblySpot { x, z, angle: 0.0 });
        (
            own.spot.map(|(x, z, angle)| AssemblySpot { x, z, angle }),
            now,
        )
    };
    let write = |app: &mut BrickMotionApp, spot: Option<AssemblySpot>| {
        if use_file_spot {
            set_file_spot(app, target.item, spot);
        } else {
            let next = SideBuildSettings {
                spot: spot.map(|s| (s.x, s.z, s.angle)),
                ..own
            };
            commit(app, target, next);
        }
    };

    group_heading(ui, &t, "Built beside the model", "");
    inset_group(ui, |ui| {
        let options = ["Automatic", "Placed"];
        let mut at = usize::from(placed.is_some());
        let current = options[at].to_owned();
        if popup_row(
            ui,
            &t,
            "side_build_place",
            "Place",
            &current,
            &options,
            &mut at,
            true,
        ) {
            if at == 0 {
                write(app, None);
            } else if placed.is_none() {
                // Placed starts where it is built now, so nothing jumps.
                let start = now.unwrap_or(AssemblySpot {
                    x: 0.0,
                    z: 0.0,
                    angle: 0.0,
                });
                write(app, Some(start));
            }
        }
        let Some(spot) = placed else { return };
        hairline(ui);
        let rows: [(&str, f64, std::ops::RangeInclusive<f64>, f64); 3] = [
            ("X Position", spot.x, -120.0..=120.0, 0.5),
            ("Z Position", spot.z, -120.0..=120.0, 0.5),
            ("Turn", spot.angle, 0.0..=359.0, 1.0),
        ];
        for (i, (label, value, range, step)) in rows.into_iter().enumerate() {
            let mut v = value;
            let shown = move |x: f64| {
                if i == 2 {
                    format!("{}°", x.round() as i64)
                } else {
                    format!("{x:.1} studs")
                }
            };
            let parse = |s: &str| parse_number(s.trim_end_matches("studs").trim_end_matches('°'));
            let (ev, _) = slider_row_with(
                ui,
                &t,
                ("side_build_spot", label),
                label,
                &mut v,
                range,
                step,
                shown,
                parse,
                true,
                &SliderLook::default(),
            );
            if let SliderEvent::Committed(x) = ev {
                let mut next = spot;
                match i {
                    0 => next.x = x,
                    1 => next.z = x,
                    _ => next.angle = x,
                }
                write(app, Some(next));
            }
        }
    });
    footnote(
        ui,
        &t,
        if placed.is_some() {
            "Studs from the middle of the model's floor."
        } else {
            "Automatic: beside the model, clear of the parts waiting on the floor."
        },
    );
}

/// The way it flies from where it is built to its seat: the planner's, or one drawn in the view.
fn way_section(ui: &mut Ui, app: &mut BrickMotionApp, target: &SideBuildTarget) {
    let t = app.theme;
    let drawn = app
        .doc
        .session()
        .side_build_path(&target.pieces, target.from_file)
        .len();
    group_heading(ui, &t, "Way into the model", "");
    inset_group(ui, |ui| {
        let mut on = app.side_build.way.on;
        if switch_row(ui, &t, "Edit in the View", &mut on, true) {
            app.side_build.way.on = on;
            app.side_build.way.picked = None;
            if on {
                // The way is drawn on the Build clock, still.
                app.set_workspace(crate::Workspace::Animate);
                if app.transport.state.playing
                    && let Some(vp) = app.doc.viewport()
                {
                    app.transport.toggle(vp);
                }
            }
        }
        if drawn > 0 {
            hairline(ui);
            ui.horizontal(|ui| {
                ui.add_space(10.0);
                if secondary_button(ui, &t, "Return to Planner", true).clicked() {
                    let c = app.doc.session().set_side_build_path(
                        &target.pieces,
                        target.from_file,
                        &[],
                    );
                    app.side_build.commits += 1;
                    app.side_build.way.picked = None;
                    app.edited(c);
                }
            });
            ui.add_space(4.0);
        }
    });
    let note = match drawn {
        0 => "The planner's way. Edit in the view to bend it.".to_owned(),
        1 => "Drawn through 1 point.".to_owned(),
        n => format!("Drawn through {n} points."),
    };
    footnote(ui, &t, &note);
}

/// Joined at the model: how far in front of its way in.
fn model_section(
    ui: &mut Ui,
    app: &mut BrickMotionApp,
    target: &SideBuildTarget,
    own: SideBuildSettings,
) {
    let t = app.theme;
    group_heading(ui, &t, "Joined at the model", "");
    inset_group(ui, |ui| {
        let set = own.front >= 0.0;
        let mut v = if set { own.front } else { 0.0 };
        let look = SliderLook {
            inherited: !set,
            reset: set.then(|| "Reset distance".to_owned()),
        };
        let shown = move |x: f64| {
            if set {
                format!("{x:.1} studs")
            } else {
                "Nearest clear".to_owned()
            }
        };
        let parse = |s: &str| parse_number(s.trim_end_matches("studs"));
        let (ev, reset) = slider_row_with(
            ui,
            &t,
            "side_build_front",
            "Distance",
            &mut v,
            0.0..=40.0,
            0.5,
            shown,
            parse,
            true,
            &look,
        );
        if let SliderEvent::Committed(x) = ev {
            commit(app, target, SideBuildSettings { front: x, ..own });
        }
        if reset {
            commit(app, target, SideBuildSettings { front: -1.0, ..own });
        }
    });
    footnote(
        ui,
        &t,
        "How far out along its way in it is joined. Farther where nearer is not clear.",
    );
}

/// The timing of its move into the model; unset values come from its first part.
fn move_section(
    ui: &mut Ui,
    app: &mut BrickMotionApp,
    target: &SideBuildTarget,
    own: SideBuildSettings,
) {
    let t = app.theme;
    let first = target.pieces.first().copied();
    let session = app.doc.session();
    let step = first
        .and_then(|p| {
            (0..session.steps().len())
                .find(|&st| session.step_items(st).iter().any(|i| i.pieces.contains(&p)))
        })
        .unwrap_or(0);
    let parts: Vec<u32> = first.into_iter().collect();
    let from_part = session.motion_fields(MotionScope::Parts, step, &parts);
    let inherited = effective_motion(session, MotionScope::Parts, step, from_part);
    let m = own.motion;

    group_heading(ui, &t, "Move into the model", "");
    inset_group(ui, |ui| {
        let rows: [TimingRow; 3] = [
            ("Duration", m.time, inherited.time, 0.25..=4.0, multiplier),
            ("Landing", m.landing, inherited.landing, 0.1..=0.7, percent),
            ("Hover", m.hover, inherited.hover, 0.0..=0.4, percent),
        ];
        for (i, (label, value, from, range, format)) in rows.into_iter().enumerate() {
            let set = value >= 0.0;
            let mut v = if set { value } else { from };
            let look = SliderLook {
                inherited: !set,
                reset: set.then(|| format!("Reset {}", label.to_lowercase())),
            };
            let shown = move |x: f64| {
                if set {
                    format(x)
                } else {
                    format!("Inherit · {}", format(x))
                }
            };
            let percent_row = i > 0;
            let parse = move |s: &str| {
                let n = parse_number(s.trim_start_matches("Inherit · "))?;
                Some(if percent_row { n / 100.0 } else { n })
            };
            let (ev, reset) = slider_row_with(
                ui,
                &t,
                ("side_build_motion", label),
                label,
                &mut v,
                range,
                0.01,
                shown,
                parse,
                true,
                &look,
            );
            let with = |f: MotionFields, x: f64| match i {
                0 => MotionFields { time: x, ..f },
                1 => MotionFields { landing: x, ..f },
                _ => MotionFields { hover: x, ..f },
            };
            if let SliderEvent::Committed(x) = ev {
                commit(
                    app,
                    target,
                    SideBuildSettings {
                        motion: with(m, x),
                        ..own
                    },
                );
            }
            if reset {
                commit(
                    app,
                    target,
                    SideBuildSettings {
                        motion: with(m, -1.0),
                        ..own
                    },
                );
            }
        }
        hairline(ui);
        let names: Vec<String> = std::iter::once(format!(
            "Inherit · {}",
            MotionFields::ease_name(inherited.ease)
        ))
        .chain((0..4).map(|e| MotionFields::ease_name(e).to_owned()))
        .collect();
        let options: Vec<&str> = names.iter().map(String::as_str).collect();
        let mut at = (m.ease.clamp(-1, 3) + 1) as usize;
        let current = options[at].to_owned();
        if popup_row(
            ui,
            &t,
            "side_build_ease",
            "Easing",
            &current,
            &options,
            &mut at,
            true,
        ) {
            commit(
                app,
                target,
                SideBuildSettings {
                    motion: MotionFields {
                        ease: at as i32 - 1,
                        ..m
                    },
                    ..own
                },
            );
        }
    });
    footnote(
        ui,
        &t,
        "Its parts keep their own timing on the way into the group.",
    );
}
