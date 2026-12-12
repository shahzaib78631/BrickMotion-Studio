//! The 38-px title bar beside the traffic lights: brand, File, undo, document tab, status.
use egui::{
    Align, CornerRadius, Frame, Layout, Panel, RichText, Sense, Stroke, Ui, Vec2, ViewportCommand,
};

use super::{icon_button, icon_button_tip};
use crate::BrickMotionApp;
use crate::commands::{enabled, find, title};
use crate::icons::{self, Icon};

pub fn show(ui: &mut Ui, app: &mut BrickMotionApp) {
    let t = app.theme;
    Panel::top("titlebar")
        .exact_size(38.0)
        .resizable(false)
        .show_separator_line(false)
        .frame(Frame::NONE.fill(t.bg0))
        .show(ui, |ui| {
            // Text here is chrome, not content: clicks on it belong to the bar (drag, double-click).
            ui.style_mut().interaction.selectable_labels = false;
            let bar = ui.max_rect();
            // The empty bar moves the window.
            let drag = ui.interact(bar, ui.scope_id().with("drag"), Sense::click_and_drag());
            if drag.drag_started() {
                ui.ctx().send_viewport_cmd(ViewportCommand::StartDrag);
            }
            // Double-click does what the system setting says (Zoom by default), like any Mac app.
            if drag.double_clicked() {
                match double_click_action() {
                    DoubleClick::Zoom => {
                        let max = ui.ctx().input(|i| i.viewport().maximized.unwrap_or(false));
                        ui.ctx().send_viewport_cmd(ViewportCommand::Maximized(!max));
                    }
                    DoubleClick::Minimize => {
                        ui.ctx().send_viewport_cmd(ViewportCommand::Minimized(true))
                    }
                    DoubleClick::Nothing => {}
                }
            }
            ui.painter().hline(
                bar.x_range(),
                bar.bottom() - 0.5,
                Stroke::new(1.0, t.border),
            );
            ui.horizontal_centered(|ui| {
                ui.spacing_mut().item_spacing.x = 6.0;
                ui.add_space(78.0); // traffic lights
                icons::icon(ui, Icon::Brick, 16.0, t.accent);
                ui.label(RichText::new("BrickMotion").strong().color(t.text1));
                ui.add_space(6.0);
                if icon_button(ui, &t, Icon::File, "Open…", true, false, 28.0).clicked() {
                    app.requested.push("file.open");
                }
                ui.menu_button(RichText::new("File").color(t.text2), |ui| {
                    file_menu(ui, app)
                });
                let ctx = app.ctx();
                for (icon, id) in [(Icon::Undo, "edit.undo"), (Icon::Redo, "edit.redo")] {
                    let c = find(id).expect("registered");
                    let (name, on) = (title(c, &ctx), enabled(c, &ctx));
                    let tip = if on {
                        name.clone()
                    } else {
                        format!("{} — nothing to {}", c.title, c.title.to_lowercase())
                    };
                    if icon_button_tip(ui, &t, icon, c.title, &tip, on, false, 28.0).clicked() {
                        app.requested.push(c.id);
                    }
                }
                let home = app.shows_home();
                tab_strip(ui, app, bar, if home { 40.0 } else { 200.0 });
                if !home {
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        ui.spacing_mut().item_spacing.x = 4.0;
                        ui.add_space(4.0);
                        plan_status(ui, app);
                    });
                }
            });
        });
}

#[derive(Debug, PartialEq)]
enum DoubleClick {
    Zoom,
    Minimize,
    Nothing,
}

/// System Settings › Desktop & Dock › "Double-click a window's title bar to".
fn double_click_action() -> DoubleClick {
    #[cfg(target_os = "macos")]
    {
        let out = std::process::Command::new("defaults")
            .args(["read", "-g", "AppleActionOnDoubleClick"])
            .output();
        if let Ok(o) = out {
            return parse_double_click(&String::from_utf8_lossy(&o.stdout));
        }
    }
    DoubleClick::Zoom
}

fn parse_double_click(value: &str) -> DoubleClick {
    match value.trim() {
        "Minimize" => DoubleClick::Minimize,
        "None" | "Do Nothing" => DoubleClick::Nothing,
        _ => DoubleClick::Zoom, // "Maximize", "Fill" or unset
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn double_click_follows_system_setting() {
        assert_eq!(parse_double_click("Maximize\n"), DoubleClick::Zoom);
        assert_eq!(parse_double_click(""), DoubleClick::Zoom);
        assert_eq!(parse_double_click("Minimize\n"), DoubleClick::Minimize);
        assert_eq!(parse_double_click("None"), DoubleClick::Nothing);
    }
}

/// What a click on the tab strip asked for.
enum TabAction {
    Show(usize),
    Close(usize),
}

/// The open files as tabs, then +. They share the room left of the status (`reserve` wide),
/// narrowing and eliding their names as more open.
fn tab_strip(ui: &mut Ui, app: &mut BrickMotionApp, bar: egui::Rect, reserve: f32) {
    let t = app.theme;
    let tabs = app.tab_infos();
    let plus = 30.0;
    let room = (bar.right() - ui.cursor().left() - reserve - plus).max(60.0);
    let gap = ui.spacing().item_spacing.x;
    let widest = ((room - gap * tabs.len() as f32) / tabs.len() as f32).clamp(64.0, 220.0);
    let mut action = None;
    ui.spacing_mut().item_spacing.x = 2.0;
    for (i, tab) in tabs.iter().enumerate() {
        if let Some(a) = document_tab(ui, &t, tab, widest, bar, tabs.len() > 1) {
            action = Some(match a {
                TabClick::Show => TabAction::Show(i),
                TabClick::Close => TabAction::Close(i),
            });
        }
    }
    ui.add_space(2.0);
    if icon_button(ui, &t, Icon::Plus, "New Tab (⌘T)", true, false, 24.0).clicked() {
        app.requested.push("file.new_tab");
    }
    ui.spacing_mut().item_spacing.x = 6.0;
    match action {
        Some(TabAction::Show(i)) => app.switch_tab(i),
        Some(TabAction::Close(i)) => app.close_tab(i),
        None => {}
    }
}

enum TabClick {
    Show,
    Close,
}

/// One open file as a tab. The shown one joins the ribbon below it; the others sit flat
/// until hovered. × closes (it stands where the edited dot is while the pointer is over it);
/// a middle click closes too. The only tab has no × (it would close to Home).
fn document_tab(
    ui: &mut Ui,
    t: &crate::Theme,
    tab: &crate::TabInfo,
    widest: f32,
    bar: egui::Rect,
    closable: bool,
) -> Option<TabClick> {
    let font = egui::FontId::proportional(12.5);
    let color = if tab.active { t.text1 } else { t.text2 };
    let side = 18.0; // the × / edited dot
    let pad = 12.0;
    let mut job = egui::text::LayoutJob::simple_singleline(tab.title.clone(), font, color);
    job.wrap = egui::text::TextWrapping::truncate_at_width(widest - pad * 2.0 - side);
    let galley = ui.fonts_mut(|f| f.layout_job(job));
    let w = (galley.size().x + pad * 2.0 + side).min(widest);
    let (slot, resp) = ui.allocate_exact_size(Vec2::new(w, 30.0), Sense::click());
    let tip = tab
        .path
        .as_ref()
        .map(|p| p.display().to_string())
        .unwrap_or_else(|| tab.title.clone());
    resp.widget_info(|| egui::WidgetInfo::selected(egui::Role::Tab, true, tab.active, &tab.title));
    let r = egui::Rect::from_min_max(
        egui::pos2(slot.left(), bar.top() + 8.0),
        egui::pos2(slot.right(), bar.bottom() + 1.0),
    );
    let hovered = resp.hovered();
    let close_rect = egui::Rect::from_center_size(
        egui::pos2(r.right() - pad / 2.0 - side / 2.0 + 2.0, r.center().y),
        Vec2::splat(side),
    );
    let close_resp = ui.interact(
        close_rect,
        resp.id.with("close"),
        if closable || tab.edited {
            Sense::click()
        } else {
            Sense::hover()
        },
    );
    let p = ui.painter();
    let round = CornerRadius {
        nw: 7,
        ne: 7,
        sw: 0,
        se: 0,
    };
    if tab.active {
        p.rect(
            r,
            round,
            t.bg2,
            Stroke::new(1.0, t.border),
            egui::StrokeKind::Inside,
        );
        p.hline(
            r.x_range().shrink(1.0),
            bar.bottom() - 0.5,
            Stroke::new(1.5, t.bg2),
        );
    } else if hovered || close_resp.hovered() {
        p.rect_filled(r.shrink2(Vec2::new(0.0, 2.0)), 6.0, t.bg1);
    }
    p.galley(
        egui::pos2(r.left() + pad, r.center().y - galley.size().y / 2.0),
        galley,
        color,
    );
    let over = hovered || close_resp.hovered();
    let show_close = closable && (over || (tab.active && !tab.edited));
    if show_close {
        if close_resp.hovered() {
            p.rect_filled(close_rect.shrink(2.0), 4.0, t.bg3);
        }
        icons::paint(ui, Icon::Close, close_rect, 10.0, t.text2);
    } else if tab.edited {
        p.circle_filled(close_rect.center(), 3.0, t.text2);
    }
    let edited = if tab.edited { " — Edited" } else { "" };
    let resp = resp.on_hover_text(format!("{tip}{edited}"));
    if show_close && close_resp.clicked() || resp.middle_clicked() && closable {
        return Some(TabClick::Close);
    }
    if resp.clicked() && !tab.active {
        return Some(TabClick::Show);
    }
    None
}

/// New, Open, Open Recent, Save and Save As, each with its shortcut and state.
fn file_menu(ui: &mut Ui, app: &mut BrickMotionApp) {
    use super::menu;
    let t = app.theme;
    let ctx = app.ctx();
    menu::prepare(ui);
    let item = |ui: &mut Ui, app: &mut BrickMotionApp, id: &'static str| {
        let c = find(id).expect("registered");
        if menu::item(
            ui,
            &t,
            Some(c.icon),
            &title(c, &ctx),
            c.keys,
            enabled(c, &ctx),
        ) {
            app.requested.push(c.id);
        }
    };
    item(ui, app, "file.new");
    item(ui, app, "file.open");
    let recent: Vec<std::path::PathBuf> = app
        .recents
        .existing()
        .into_iter()
        .map(|p| p.to_path_buf())
        .collect();
    menu::submenu(ui, &t, Some(Icon::File), "Open Recent", |ui| {
        if recent.is_empty() {
            menu::item(ui, &t, None, "No recent files", None, false);
        }
        for p in &recent {
            let name = p
                .file_name()
                .map(|n| n.to_string_lossy().into_owned())
                .unwrap_or_default();
            if menu::item_tip(
                ui,
                &t,
                Some(Icon::File),
                &name,
                &p.display().to_string(),
                true,
            ) {
                app.open(p.clone());
            }
        }
        menu::separator(ui, &t);
        if menu::item(
            ui,
            &t,
            Some(Icon::Close),
            "Clear Menu",
            None,
            !app.recents.0.is_empty(),
        ) {
            app.recents.clear();
            let _ = app.recents.save(&app.support);
        }
    });
    menu::separator(ui, &t);
    item(ui, app, "file.save");
    item(ui, app, "file.save_as");
}

/// Plan status right of the title bar (before ⚙ and ?), per `m4-rulings.md`.
fn plan_status(ui: &mut Ui, app: &mut BrickMotionApp) {
    let t = app.theme;
    let n = app.piece_count();
    let pieces = format!("{n} {}", if n == 1 { "piece" } else { "pieces" });
    if app.transport.busy() {
        // Right-to-left: progress line sits to the right of the stage label.
        let (track, _) = ui.allocate_exact_size(Vec2::new(72.0, 14.0), Sense::hover());
        let bar = egui::Rect::from_center_size(track.center(), Vec2::new(72.0, 2.0));
        ui.painter().rect_filled(bar, 1.0, t.bg3);
        let phase = (ui.input(|i| i.time) * 0.9).fract() as f32;
        let seg_w = 26.0;
        let x0 = (bar.left() - seg_w + phase * (bar.width() + seg_w)).max(bar.left());
        let x1 = (bar.left() - seg_w + phase * (bar.width() + seg_w) + seg_w).min(bar.right());
        if x1 > x0 {
            ui.painter().rect_filled(
                egui::Rect::from_min_max(egui::pos2(x0, bar.top()), egui::pos2(x1, bar.bottom())),
                1.0,
                t.accent,
            );
        }
        ui.add_space(6.0);
        ui.label(
            RichText::new(app.transport.stage_label())
                .size(12.0)
                .color(t.text2),
        );
        return;
    }
    match app.transport.state.plan {
        bm::playback::PlanState::Failed => {
            let resp = ui
                .add(
                    egui::Button::new(RichText::new("Plan failed").size(12.0).color(t.text2))
                        .frame(false),
                )
                .on_hover_text(if app.transport.failure.is_empty() {
                    "Switch to Animate to see why planning failed"
                } else {
                    app.transport.failure.as_str()
                });
            if resp.clicked() {
                app.set_workspace(crate::Workspace::Animate);
            }
        }
        bm::playback::PlanState::Ready if app.transport.state.stale => {
            let resp = ui
                .add(
                    egui::Button::new(RichText::new("Out of date").size(12.0).color(t.text3))
                        .frame(false),
                )
                .on_hover_text("Model edited since the last plan — click to replan");
            if resp.clicked() {
                app.requested.push("video.plan_build");
            }
        }
        bm::playback::PlanState::Ready => {
            let label = format!("Planned · {pieces}");
            let resp = ui
                .add(egui::Button::new(RichText::new(label).size(12.0).color(t.text3)).frame(false))
                .on_hover_text("Click to refresh the build plan");
            if resp.clicked() {
                app.requested.push("video.plan_build");
            }
        }
        _ => {
            if app.has_document && n > 0 {
                let resp = ui
                    .add(
                        egui::Button::new(RichText::new(pieces).size(12.0).color(t.text3))
                            .frame(false),
                    )
                    .on_hover_text("Click to plan the build");
                if resp.clicked() {
                    app.requested.push("video.plan_build");
                }
            } else {
                ui.label(RichText::new(pieces).size(12.0).color(t.text3));
            }
        }
    }
}
