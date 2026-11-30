//! Groups whose pieces are joined before they go in: the Side builds lane's bars, and the menu
//! that says where a group is joined (from its bar, or from any of its parts).


use bm::timeline::{JoinMode, LaneSubmodel};
use egui::{Align2, CornerRadius, FontId, Rect, RichText, Sense, Stroke, StrokeKind, Ui, WidgetInfo, pos2, vec2};

use super::menu;
use crate::app::BrickMotionApp;
use crate::icons::{self, Icon};
use crate::theme::Theme;

/// What a bar's, or a part's, join menu asks for.
pub enum JoinAction {
    Set { pieces: Vec<u32>, from_file: bool, mode: JoinMode },
    Select { pieces: Vec<u32>, end: f64 },
    Open(Vec<String>),
}

/// The choices for one group, the one that stands checked.
pub fn join_choices(ui: &mut Ui, t: &Theme, app: &BrickMotionApp, group: &LaneSubmodel) -> Option<JoinAction> {
    let mut out = None;
    let set = |mode| {
        Some(JoinAction::Set {
            pieces: group.pieces.iter().map(|&p| app.transport.current_piece(p)).collect(),
            from_file: group.from_file,
            mode,
        })
    };
    if !group.reason.is_empty() {
        egui::Frame::NONE.inner_margin(egui::Margin::symmetric(10, 2)).show(ui, |ui| {
            ui.set_max_width(260.0);
            ui.with_layout(egui::Layout::top_down(egui::Align::Min), |ui| {
                ui.add(egui::Label::new(RichText::new(&group.reason).size(11.0).color(t.text3)).wrap());
            });
        });
    }
    let default = if app.doc.session().build_settings().join_at_model { "At the model" } else { "At the side" };
    let rows = [
        (JoinMode::Automatic, "Automatic", Some(default)),
        (JoinMode::Side, "At the Side", None),
        (JoinMode::Model, "At the Model", None),
        (JoinMode::OneByOne, "One by One", group.needed.then_some("Goes through a part")),
    ];
    for (mode, label, note) in rows {
        if menu::item_check_note(ui, t, label, note, group.choice == mode, group.adjustable) && group.choice != mode {
            out = set(mode);
        }
    }
    out
}

pub fn apply(app: &mut BrickMotionApp, action: JoinAction) {
    match action {
        JoinAction::Set { pieces, from_file, mode } => {
            let change = app.doc.session().set_join(&pieces, from_file, mode);
            app.edited(change);
        }
        JoinAction::Select { pieces, end } => {
            app.doc.session().select(&pieces, bm::SelectMode::Replace);
            if let Some(vp) = app.doc.viewport() {
                app.transport.seek(vp, end);
            }
        }
        JoinAction::Open(path) => app.focus_submodel(&path),
    }
}

/// One lane of groups: those joined first (`scheduled`), or the file's submodels whose pieces
/// fly straight into the model.
pub fn lane(ui: &mut Ui, app: &mut BrickMotionApp, r: Rect, dur: f64, depth: i32, scheduled: bool) {
    let Some(lanes) = app.transport.lanes.clone() else { return };
    if dur <= 0.0 {
        return;
    }
    let t = app.theme;
    let view = app.timeline.view;
    let margin = 96.0 * dur / view.logical_width().max(1.0);
    let vis0 = view.visible_start() * dur - margin;
    let vis1 = view.visible_end() * dur + margin;
    let clip_p = ui.painter_at(r);
    let selected: std::collections::HashSet<u32> = app.doc.session().selection().into_iter().collect();

    let mut action: Option<JoinAction> = None;
    for (idx, group) in lanes.submodels.iter().enumerate() {
        if group.scheduled != scheduled || group.depth != depth || group.end < vis0 || group.start > vis1 {
            continue;
        }
        let x0 = r.left() + view.screen_x(group.start, dur) as f32;
        let x1 = r.left() + view.screen_x(group.end, dur) as f32;
        let w = (x1 - x0 - 2.0).max(4.0);
        let rect = Rect::from_min_size(pos2(x0 + 1.0, r.top() + 4.0), vec2(w, r.height() - 8.0));
        if rect.right() < r.left() || rect.left() > r.right() {
            continue;
        }
        let pieces = || group.pieces.iter().map(|&p| app.transport.current_piece(p)).collect::<Vec<_>>();
        let apart = group.joined == JoinMode::OneByOne;
        let place = match group.joined {
            JoinMode::Side => "Joined at the side",
            JoinMode::Model => "Joined at the model",
            JoinMode::OneByOne => "Built one by one",
            JoinMode::Automatic => "Built in place",
        };
        let resp = ui
            .interact(rect.intersect(r), ui.scope_id().with(("tl-sub", scheduled, idx)), Sense::click())
            .on_hover_ui(|ui| {
                ui.set_max_width(280.0);
                ui.label(RichText::new(format!("{} · {place}", group.name)).size(12.0).color(t.text1));
                if !group.reason.is_empty() {
                    ui.label(RichText::new(&group.reason).size(11.0).color(t.text2));
                }
            });
        let is_sel = !selected.is_empty() && group.pieces.iter().all(|&p| selected.contains(&app.transport.current_piece(p)));
        resp.widget_info(|| WidgetInfo::selected(egui::Role::Button, true, is_sel, format!("{} {place}", group.name)));
        let fill = match (resp.hovered(), apart) {
            (true, _) => t.accent_a(55),
            (false, true) => t.bg2,
            (false, false) => t.bg3,
        };
        clip_p.rect(rect, CornerRadius::same(4), fill, Stroke::new(1.0, if is_sel { t.accent } else { t.border2 }), StrokeKind::Inside);
        if let Some(att) = group.attach {
            let ax = r.left() + view.screen_x(att, dur) as f32;
            if ax >= rect.left() && ax <= rect.right() {
                clip_p.rect_filled(
                    Rect::from_min_max(pos2(ax, rect.top() + 2.0), pos2(rect.right() - 1.0, rect.bottom() - 2.0)),
                    2.0,
                    t.accent_a(90),
                );
            }
        }
        // Where it is joined: on the stage, at the model, or (one by one) nowhere.
        let mut text_x = rect.left() + 6.0;
        if scheduled && w > 22.0 && rect.left() >= r.left() - 1.0 {
            let glyph = match group.joined {
                JoinMode::Model => Icon::Seat,
                JoinMode::OneByOne => Icon::Step,
                _ => Icon::Stage,
            };
            let at = Rect::from_center_size(pos2(rect.left() + 11.0, rect.center().y), vec2(12.0, 12.0));
            icons::paint(ui, glyph, at, 12.0, if apart { t.text3 } else { t.text2 });
            text_x = rect.left() + 20.0;
        }
        if w > 44.0 && !group.name.is_empty() {
            let tc = Rect::from_min_max(pos2(text_x, rect.top()), pos2(rect.right() - 4.0, rect.bottom())).intersect(r);
            if tc.width() > 2.0 {
                ui.painter().with_clip_rect(tc).text(
                    pos2(text_x, rect.center().y),
                    Align2::LEFT_CENTER,
                    &group.name,
                    FontId::proportional(11.0),
                    if apart { t.text3 } else { t.text2 },
                );
            }
        }
        if scheduled {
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
                if menu::item(ui, &t, Some(Icon::Target), "Select Parts", None, true) {
                    action = Some(JoinAction::Select { pieces: pieces(), end: group.end });
                }
                if group.from_file && !group.path.is_empty() && menu::item(ui, &t, Some(Icon::Extract), "Open Submodel", None, true) {
                    action = Some(JoinAction::Open(group.path.clone()));
                }
            });
        }
        if resp.double_clicked() && !group.path.is_empty() {
            action = Some(JoinAction::Open(group.path.clone()));
        } else if resp.clicked() {
            action = Some(JoinAction::Select { pieces: pieces(), end: group.end });
        }
    }
    if let Some(action) = action {
        apply(app, action);
    }
}
