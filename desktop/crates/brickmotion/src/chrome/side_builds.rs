//! Groups whose pieces are joined before they go in: the Side builds lane's bars, and the menu
//! that says where a group is joined (from its bar, or from any of its parts).

use bm::timeline::{JoinMode, LaneSubmodel};
use egui::{
    Align2, CornerRadius, FontId, Rect, RichText, Sense, Stroke, StrokeKind, Ui, WidgetInfo, pos2,
    vec2,
};

use super::menu;
use crate::app::BrickMotionApp;
use crate::icons::{self, Icon};
use crate::theme::Theme;

/// What a bar's, or a part's, join menu asks for.
pub enum JoinAction {
    Set {
        pieces: Vec<u32>,
        from_file: bool,
        mode: JoinMode,
    },
    Create {
        pieces: Vec<u32>,
        mode: JoinMode,
    },
    Remove {
        pieces: Vec<u32>,
        from_file: bool,
    },
    Select {
        pieces: Vec<u32>,
        end: f64,
    },
    Open(Vec<String>),
    /// Opens the Side Build panel on this group.
    Settings(LaneSubmodel),
}

/// The choices for one group, the one that stands checked.
pub fn join_choices(
    ui: &mut Ui,
    t: &Theme,
    app: &BrickMotionApp,
    group: &LaneSubmodel,
) -> Option<JoinAction> {
    let mut out = None;
    let set = |mode| {
        Some(JoinAction::Set {
            pieces: group
                .pieces
                .iter()
                .map(|&p| app.transport.current_piece(p))
                .collect(),
            from_file: group.from_file,
            mode,
        })
    };
    if !group.reason.is_empty() {
        egui::Frame::NONE
            .inner_margin(egui::Margin::symmetric(10, 2))
            .show(ui, |ui| {
                ui.set_max_width(260.0);
                ui.with_layout(egui::Layout::top_down(egui::Align::Min), |ui| {
                    ui.add(
                        egui::Label::new(RichText::new(&group.reason).size(11.0).color(t.text3))
                            .wrap(),
                    );
                });
            });
    }
    let bs = app.doc.session().build_settings();
    let default = if group.from_file && bs.order == bm::settings::BuildOrder::BottomUp {
        "Built in place"
    } else if bs.join_at_model {
        "At the model"
    } else {
        "At the side"
    };
    let rows = [
        (JoinMode::Automatic, "Automatic", Some(default)),
        (JoinMode::Side, "At the Side", None),
        (JoinMode::Model, "At the Model", None),
        (
            JoinMode::OneByOne,
            "One by One",
            group.needed.then_some("Goes through a part"),
        ),
    ];
    for (mode, label, note) in rows {
        if menu::item_check_note(ui, t, label, note, group.choice == mode, group.adjustable)
            && group.choice != mode
        {
            out = set(mode);
        }
    }
    out
}

pub fn apply(app: &mut BrickMotionApp, action: JoinAction) {
    match action {
        JoinAction::Set {
            pieces,
            from_file,
            mode,
        } => {
            let change = app.doc.session().set_join(&pieces, from_file, mode);
            app.edited(change);
        }
        JoinAction::Create { pieces, mode } => {
            let change = app.doc.session().create_side_build(&pieces, mode);
            app.edited(change);
        }
        JoinAction::Remove { pieces, from_file } => {
            let change = app.doc.session().remove_side_build(&pieces, from_file);
            if change.refused.is_none()
                && app.side_build.target.as_ref().is_some_and(|t| {
                    let mut a = t.pieces.clone();
                    let mut b = pieces.clone();
                    a.sort_unstable();
                    b.sort_unstable();
                    a == b && t.from_file == from_file
                })
            {
                app.side_build.target = None;
                app.side_build.way = Default::default();
            }
            app.edited(change);
        }
        JoinAction::Select { pieces, end } => {
            app.doc.session().select(&pieces, bm::SelectMode::Replace);
            if let Some(vp) = app.doc.viewport() {
                app.transport.seek(vp, end);
            }
        }
        JoinAction::Open(path) => app.focus_submodel(&path),
        JoinAction::Settings(group) => super::side_build_panel::open(app, &group),
    }
}

pub const BAR_H: f32 = 20.0;
pub const ROW_GAP: f32 = 3.0;
pub const ROW_PITCH: f32 = BAR_H + ROW_GAP;
pub const LANE_INSET: f32 = 3.0;

/// One packed submodel bar: its index in `lanes.submodels` and assigned vertical sub-row.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct PackedBar {
    pub index: usize,
    pub row: usize,
}

/// Packed layout for one `(scheduled, depth)` lane.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct PackedLane {
    pub bars: Vec<PackedBar>,
    pub rows: usize,
}

/// Packs bars for one `(scheduled, depth)` lane into the minimum number of non-overlapping
/// horizontal sub-rows. Packing uses time intervals so row assignments stay stable while
/// zooming and panning; touching intervals (`a.end == b.start`) share a row cleanly.
pub fn pack_lane(submodels: &[LaneSubmodel], scheduled: bool, depth: i32) -> PackedLane {
    let mut order: Vec<usize> = submodels
        .iter()
        .enumerate()
        .filter_map(|(i, g)| (g.scheduled == scheduled && g.depth == depth).then_some(i))
        .collect();
    order.sort_by(|&a, &b| {
        let (ga, gb) = (&submodels[a], &submodels[b]);
        ga.start
            .total_cmp(&gb.start)
            .then_with(|| ga.end.total_cmp(&gb.end))
            .then_with(|| a.cmp(&b))
    });
    let mut row_ends: Vec<f64> = Vec::new();
    let mut bars = Vec::with_capacity(order.len());
    for idx in order {
        let g = &submodels[idx];
        let start = g.start;
        // Give zero-duration bars a tiny span so simultaneous marks stack instead of colliding.
        let end = g.end.max(start + 1e-3);
        let row = if let Some(r) = row_ends
            .iter()
            .position(|&prev_end| prev_end <= start + 1e-4)
        {
            row_ends[r] = end;
            r
        } else {
            row_ends.push(end);
            row_ends.len() - 1
        };
        bars.push(PackedBar { index: idx, row });
    }
    PackedLane {
        bars,
        rows: row_ends.len().max(1),
    }
}

/// Pixel height of a lane with `rows` stacked sub-rows (26 px for 1 row, +23 px per extra row).
pub fn lane_height(rows: usize) -> f32 {
    let n = rows.max(1);
    2.0 * LANE_INSET + n as f32 * BAR_H + (n - 1) as f32 * ROW_GAP
}

/// One lane of groups: those joined first (`scheduled`), or the file's submodels whose pieces
/// fly straight into the model.
pub fn lane(
    ui: &mut Ui,
    app: &mut BrickMotionApp,
    r: Rect,
    dur: f64,
    packed: &PackedLane,
    scheduled: bool,
    depth: i32,
) {
    let Some(lanes) = app.transport.lanes.clone() else {
        return;
    };
    if dur <= 0.0 {
        return;
    }
    let t = app.theme;
    let view = app.timeline.view;
    let margin = 96.0 * dur / view.logical_width().max(1.0);
    let vis0 = view.visible_start() * dur - margin;
    let vis1 = view.visible_end() * dur + margin;
    let clip_p = ui.painter_at(r);
    let raw_sel = app.doc.session().selection();
    let selected: std::collections::HashSet<u32> = raw_sel.iter().copied().collect();
    let local_sel: Vec<u32> = if scheduled {
        raw_sel
            .iter()
            .copied()
            .filter(|&p| crate::flights::is_local(app, p))
            .collect()
    } else {
        Vec::new()
    };

    if packed.rows > 1 {
        let sub_sep = Stroke::new(1.0, t.ink(10));
        for row in 1..packed.rows {
            let y = r.top() + LANE_INSET + row as f32 * ROW_PITCH - ROW_GAP * 0.5;
            clip_p.hline(r.x_range(), y, sub_sep);
        }
    }

    let mut action: Option<JoinAction> = None;
    if scheduled {
        let bg = ui.interact(
            r,
            ui.scope_id().with(("tl-sub-bg", scheduled, depth)),
            Sense::click(),
        );
        bg.context_menu(|ui| {
            menu::prepare_width(ui, 240.0);
            let can_create = local_sel.len() >= 2 && local_sel.len() == raw_sel.len();
            if menu::item(
                ui,
                &t,
                Some(Icon::Stage),
                "Create Side Build from Selection",
                None,
                can_create,
            ) {
                action = Some(JoinAction::Create {
                    pieces: local_sel.clone(),
                    mode: JoinMode::Automatic,
                });
            }
        });
    }
    for &PackedBar { index: idx, row } in &packed.bars {
        let Some(group) = lanes.submodels.get(idx) else {
            continue;
        };
        if group.end < vis0 || group.start > vis1 {
            continue;
        }
        let x0 = r.left() + view.screen_x(group.start, dur) as f32;
        let x1 = r.left() + view.screen_x(group.end, dur) as f32;
        let w = (x1 - x0 - 2.0).max(4.0);
        let y = r.top() + LANE_INSET + row as f32 * ROW_PITCH;
        let rect = Rect::from_min_size(pos2(x0 + 1.0, y), vec2(w, BAR_H));
        if rect.right() < r.left() || rect.left() > r.right() {
            continue;
        }
        let visible = rect.intersect(r);
        let pieces = || {
            group
                .pieces
                .iter()
                .map(|&p| app.transport.current_piece(p))
                .collect::<Vec<_>>()
        };
        let apart = group.joined == JoinMode::OneByOne;
        let place = match group.joined {
            JoinMode::Side => "Joined at the side",
            JoinMode::Model => "Joined at the model",
            JoinMode::OneByOne => "Built one by one",
            JoinMode::Automatic => "Built in place",
        };
        let resp = ui
            .interact(
                visible,
                ui.scope_id().with(("tl-sub", scheduled, idx)),
                Sense::click(),
            )
            .on_hover_ui(|ui| {
                ui.set_max_width(280.0);
                ui.label(
                    RichText::new(format!("{} · {place}", group.name))
                        .size(12.0)
                        .color(t.text1),
                );
                let n = group.pieces.len();
                let noun = if n == 1 { "part" } else { "parts" };
                ui.label(
                    RichText::new(format!(
                        "{n} {noun} · {:.1}s – {:.1}s",
                        group.start, group.end
                    ))
                    .size(11.0)
                    .color(t.text3),
                );
                if !group.reason.is_empty() {
                    ui.label(RichText::new(&group.reason).size(11.0).color(t.text2));
                }
            });
        let is_sel = !selected.is_empty()
            && group
                .pieces
                .iter()
                .all(|&p| selected.contains(&app.transport.current_piece(p)));
        resp.widget_info(|| {
            WidgetInfo::selected(
                egui::Role::Button,
                true,
                is_sel,
                format!("{} {place}", group.name),
            )
        });
        let fill = match (resp.hovered(), apart) {
            (true, _) => t.accent_a(55),
            (false, true) => t.bg2,
            (false, false) => t.bg3,
        };
        let stroke = if is_sel {
            t.accent
        } else if resp.hovered() {
            t.accent_a(170)
        } else {
            t.border2
        };
        clip_p.rect(
            rect,
            CornerRadius::same(4),
            fill,
            Stroke::new(1.0, stroke),
            StrokeKind::Inside,
        );
        if let Some(att) = group.attach {
            let ax = r.left() + view.screen_x(att, dur) as f32;
            if ax >= rect.left() && ax <= rect.right() {
                clip_p.rect_filled(
                    Rect::from_min_max(
                        pos2(ax, rect.top() + 2.0),
                        pos2(rect.right() - 1.0, rect.bottom() - 2.0),
                    ),
                    2.0,
                    t.accent_a(90),
                );
            }
        }
        // Keep the icon and label pinned to the visible left edge when zoomed into a long bar.
        let pinned_left = visible.left();
        let vis_w = visible.width();
        let mut text_x = pinned_left + 6.0;
        if vis_w > 22.0 {
            let glyph = match group.joined {
                JoinMode::Model => Icon::Seat,
                JoinMode::OneByOne => Icon::Step,
                JoinMode::Side => Icon::Stage,
                JoinMode::Automatic => {
                    if group.from_file {
                        Icon::Layers
                    } else {
                        Icon::Stage
                    }
                }
            };
            let at =
                Rect::from_center_size(pos2(pinned_left + 11.0, rect.center().y), vec2(12.0, 12.0));
            icons::paint(ui, glyph, at, 12.0, if apart { t.text3 } else { t.text2 });
            text_x = pinned_left + 20.0;
        }
        if vis_w > 44.0 && !group.name.is_empty() {
            let tc = Rect::from_min_max(
                pos2(text_x, rect.top()),
                pos2(rect.right() - 4.0, rect.bottom()),
            )
            .intersect(clip_p.clip_rect());
            if tc.width() > 2.0 {
                clip_p.with_clip_rect(tc).text(
                    pos2(text_x, rect.center().y),
                    Align2::LEFT_CENTER,
                    &group.name,
                    FontId::proportional(11.0),
                    if apart { t.text3 } else { t.text2 },
                );
            }
        }
        resp.context_menu(|ui| {
            menu::prepare_width(ui, 260.0);
            menu::header(ui, &t, &group.name, Some(place));
            if group.adjustable {
                menu::separator(ui, &t);
                menu::section(ui, &t, "Join its parts");
                if let Some(a) = join_choices(ui, &t, app, group) {
                    action = Some(a);
                }
            }
            menu::separator(ui, &t);
            let settings_label = if group.from_file {
                "Submodel Settings…"
            } else {
                "Side Build Settings…"
            };
            if group.adjustable
                && menu::item(ui, &t, Some(Icon::Sliders), settings_label, None, true)
            {
                action = Some(JoinAction::Settings(group.clone()));
            }
            if menu::item(ui, &t, Some(Icon::Target), "Select Parts", None, true) {
                action = Some(JoinAction::Select {
                    pieces: pieces(),
                    end: group.end,
                });
            }
            if group.from_file
                && !group.path.is_empty()
                && menu::item(ui, &t, Some(Icon::Extract), "Open Submodel", None, true)
            {
                action = Some(JoinAction::Open(group.path.clone()));
            }
            if !group.from_file {
                menu::separator(ui, &t);
                if menu::item_destructive(
                    ui,
                    &t,
                    Some(Icon::Close),
                    "Remove Side Build",
                    true,
                ) {
                    action = Some(JoinAction::Remove {
                        pieces: pieces(),
                        from_file: false,
                    });
                }
            }
        });
        if resp.double_clicked() && !group.path.is_empty() {
            action = Some(JoinAction::Open(group.path.clone()));
        } else if resp.double_clicked() && group.adjustable {
            action = Some(JoinAction::Settings(group.clone()));
        } else if resp.clicked() {
            action = Some(JoinAction::Select {
                pieces: pieces(),
                end: group.end,
            });
        }
    }
    if let Some(action) = action {
        apply(app, action);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sub(name: &str, start: f64, end: f64, scheduled: bool, depth: i32) -> LaneSubmodel {
        LaneSubmodel {
            item: 0,
            scheduled,
            flight: 0,
            depth,
            start,
            attach: None,
            end,
            name: name.to_owned(),
            path: vec![name.to_owned()],
            pieces: vec![1],
            reason: String::new(),
            from_file: true,
            custom: false,
            adjustable: true,
            needed: false,
            choice: JoinMode::Automatic,
            joined: JoinMode::Side,
        }
    }

    #[test]
    fn pack_lane_stacks_overlapping_groups_into_distinct_rows() {
        let items = vec![
            sub("step 46.ldr", 40.0, 48.0, true, 0),
            sub("step 47.ldr", 42.5, 50.0, true, 0),
            sub("step 49.ldr", 43.0, 46.0, true, 0),
            sub("step 48.ldr", 48.0, 54.0, true, 0),
            sub("nested.ldr", 41.0, 49.0, true, 1),
        ];
        let packed = pack_lane(&items, true, 0);
        assert_eq!(packed.rows, 3);
        assert_eq!(lane_height(packed.rows), 72.0);
        let row_of = |i: usize| packed.bars.iter().find(|b| b.index == i).unwrap().row;
        assert_eq!(row_of(0), 0); // 40.0..48.0
        assert_eq!(row_of(1), 1); // 42.5..50.0 overlaps row 0
        assert_eq!(row_of(2), 2); // 43.0..46.0 overlaps rows 0 & 1
        assert_eq!(row_of(3), 0); // 48.0..54.0 reuses row 0 cleanly after 48.0
        assert!(packed.bars.iter().all(|b| b.index != 4));
    }

    #[test]
    fn pack_lane_keeps_sequential_groups_on_single_row() {
        let items = vec![
            sub("a.ldr", 0.0, 5.0, true, 0),
            sub("b.ldr", 5.0, 10.0, true, 0),
            sub("c.ldr", 10.0, 15.0, true, 0),
        ];
        let packed = pack_lane(&items, true, 0);
        assert_eq!(packed.rows, 1);
        assert_eq!(lane_height(packed.rows), 26.0);
        assert!(packed.bars.iter().all(|b| b.row == 0));
    }

    #[test]
    fn pack_lane_separates_simultaneous_zero_duration_marks() {
        let items = vec![
            sub("a.ldr", 5.0, 5.0, false, 0),
            sub("b.ldr", 5.0, 5.0, false, 0),
        ];
        let packed = pack_lane(&items, false, 0);
        assert_eq!(packed.rows, 2);
        assert_ne!(packed.bars[0].row, packed.bars[1].row);
    }
}
