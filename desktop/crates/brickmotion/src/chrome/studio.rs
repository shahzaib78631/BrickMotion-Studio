//! The Studio layout's own chrome (Settings › Appearance › Interface layout): the left rail
//! (Browser tabs), the right rail (Properties and the editors), the bar over the viewport (the
//! document and its exports) and, in Animate, the tool strip above the timeline.
//!
//! Every button here runs a registry command or switches what is shown; nothing is new
//! behaviour, only a docked way to reach it.
use egui::{
    Align2, CornerRadius, CursorIcon, FontId, Rect, Response, Role, Sense, Stroke, StrokeKind, Ui,
    WidgetInfo, pos2, vec2,
};

use super::layout::{self, Regions, Shown};
use super::{checks_panel, look_panel, motion_panel, queue_panel};
use crate::BrickMotionApp;
use crate::commands::{self, find};
use crate::icons::{self, Icon};
use crate::theme::Theme;

/// What the user opened or closed with the rails. Not kept between launches.
pub struct StudioState {
    pub left_open: bool,
    pub right_open: bool,
}

impl Default for StudioState {
    fn default() -> Self {
        StudioState {
            left_open: true,
            right_open: true,
        }
    }
}

/// The Browser tabs, in the Browser's own order.
const TABS: [(Icon, &str); 4] = [
    (Icon::Layers, "Models"),
    (Icon::Step, "Steps"),
    (Icon::Brick, "Parts"),
    (Icon::Inventory, "Library"),
];

/// The editors on the right rail: icon, hover text, the command that toggles it, and whether
/// it is open.
type IsOpen = fn(&BrickMotionApp) -> bool;
const EDITORS: [(Icon, &str, &str, IsOpen); 5] = [
    (Icon::Sun, "Look", "view.look", look_panel::is_open),
    (Icon::Cam, "Camera", "video.scene_cameras", |a| {
        a.panels.camera
    }),
    (
        Icon::Fly,
        "Build Motion",
        "motion.build",
        motion_panel::is_open,
    ),
    (
        Icon::Checks,
        "Model Checks",
        "inspect.model_checks",
        checks_panel::is_open,
    ),
    (
        Icon::Queue,
        "Render Queue",
        "output.render_queue",
        queue_panel::is_open,
    ),
];

/// The Animate tool strip: command and its short label.
const STRIP: [(&str, &str); 8] = [
    ("video.plan_build", "Plan"),
    ("video.add_key", "Key"),
    ("video.camera_key", "Camera Key"),
    ("video.flights", "Flights"),
    ("video.bake_flight", "Bake"),
    ("video.staging", "Staging"),
    ("video.snap_sound", "Sound"),
    ("view.record", "Record"),
];

/// What the Studio layout shows this frame. An editor opened from anywhere (ribbon, palette,
/// menu) brings the right column back so it never floats over the model.
pub fn shown(app: &BrickMotionApp, editing: bool) -> Shown {
    Shown {
        left: app.studio.left_open,
        right: app.studio.right_open || editing,
        strip: app.workspace == crate::Workspace::Animate,
    }
}

/// Draws the rails, the bar over the viewport and the strip, where `regions` puts them.
pub fn show(ui: &mut Ui, app: &mut BrickMotionApp, regions: &Regions) {
    if let Some(r) = regions.left_rail {
        left_rail(ui, app, r);
    }
    if let Some(r) = regions.right_rail {
        right_rail(ui, app, r);
    }
    if let Some(r) = regions.top_bar {
        top_bar(ui, app, r);
    }
    if let Some(r) = regions.strip {
        strip(ui, app, r);
    }
}

fn left_rail(ui: &mut Ui, app: &mut BrickMotionApp, rect: Rect) {
    let t = app.theme;
    let mut y = rect.top() + 4.0;
    for (i, (icon, label)) in TABS.iter().enumerate() {
        let r = Rect::from_min_size(pos2(rect.left() + 4.0, y), vec2(rect.width() - 8.0, 52.0));
        let on = app.studio.left_open && app.browser_tab == i;
        let tip = if on {
            format!("Hide {label}")
        } else {
            format!("Show {label}")
        };
        if labelled_button(ui, Role::Tab, &t, r, *icon, label, &tip, on, true).clicked() {
            if on {
                app.studio.left_open = false;
            } else {
                app.browser_tab = i;
                app.studio.left_open = true;
                app.browser.collapsed = false;
            }
        }
        y += 56.0;
    }
    // Settings sits at the foot of the rail.
    let r = Rect::from_min_size(
        pos2(rect.left() + 4.0, rect.bottom() - 56.0),
        vec2(rect.width() - 8.0, 52.0),
    );
    if labelled_button(
        ui,
        Role::Button,
        &t,
        r,
        Icon::Gear,
        "Settings",
        "Settings (⌘,)",
        false,
        true,
    )
    .clicked()
    {
        commands::run(app, "app.settings");
    }
}

fn right_rail(ui: &mut Ui, app: &mut BrickMotionApp, rect: Rect) {
    let t = app.theme;
    let ctx = app.ctx();
    let any_editor = EDITORS.iter().any(|e| (e.3)(app));
    let x = rect.center().x;
    let mut y = rect.top() + 4.0 + 18.0;
    let size = vec2(36.0, 36.0);

    // Properties: shown when no editor is; a second click hides the column.
    let props_on = app.studio.right_open && !any_editor;
    let r = Rect::from_center_size(pos2(x, y), size);
    let tip = if props_on {
        "Hide Properties"
    } else {
        "Properties"
    };
    if icon_button(ui, &t, r, Icon::Sliders, "Properties", tip, props_on, true).clicked() {
        if props_on {
            app.studio.right_open = false;
        } else {
            app.studio.right_open = true;
            app.properties.hidden = false;
            app.properties_page = super::properties::Page::Inspector;
            // Close the editors so Properties takes the column.
            for (_, _, id, is_open) in EDITORS {
                if is_open(app) {
                    commands::run(app, id);
                }
            }
        }
    }
    y += 44.0;
    divider(ui, &t, pos2(x, y - 4.0), 20.0);
    y += 6.0;
    for (icon, label, id, is_open) in EDITORS {
        let on = is_open(app);
        let enabled = find(id).is_some_and(|c| commands::enabled(c, &ctx));
        let tip = find(id)
            .and_then(|c| commands::why_disabled(c, &ctx))
            .filter(|_| !enabled)
            .map_or_else(|| label.to_owned(), |why| format!("{label} — {why}"));
        let r = Rect::from_center_size(pos2(x, y), size);
        if icon_button(ui, &t, r, icon, label, &tip, on, enabled).clicked() {
            app.studio.right_open = true;
            commands::run(app, id);
        }
        y += 44.0;
    }
}

fn top_bar(ui: &mut Ui, app: &mut BrickMotionApp, rect: Rect) {
    let t = app.theme;
    let ctx = app.ctx();
    let p = ui.painter();
    let cy = rect.center().y;
    icons::paint(
        ui,
        Icon::File,
        Rect::from_center_size(pos2(rect.left() + 12.0, cy), vec2(14.0, 14.0)),
        14.0,
        t.text2,
    );
    let name = p.text(
        pos2(rect.left() + 26.0, cy),
        Align2::LEFT_CENTER,
        app.title(),
        FontId::proportional(13.0),
        t.text1,
    );
    let count = app.piece_count();
    if count > 0 {
        p.text(
            pos2(name.right() + 10.0, cy),
            Align2::LEFT_CENTER,
            format!("{count} pieces"),
            FontId::proportional(12.0),
            t.text3,
        );
    }

    // Exports on the right: the movie as the one accent button, the still beside it.
    let mut right = rect.right() - 2.0;
    for (id, label, primary) in [
        ("output.export_movie", "Export Movie", true),
        ("output.export_still", "Export Still", false),
    ] {
        let Some(c) = find(id) else { continue };
        let enabled = commands::enabled(c, &ctx);
        let text_w = ui
            .painter()
            .layout_no_wrap(label.to_owned(), FontId::proportional(12.5), t.text1)
            .size()
            .x;
        let w = text_w + 40.0;
        let r = Rect::from_min_max(pos2(right - w, cy - 14.0), pos2(right, cy + 14.0));
        if bar_button(ui, &t, r, c.icon, label, primary, enabled).clicked() {
            commands::run(app, id);
        }
        right -= w + 8.0;
    }
}

fn strip(ui: &mut Ui, app: &mut BrickMotionApp, rect: Rect) {
    let t = app.theme;
    let ctx = app.ctx();
    ui.painter().rect(
        rect,
        CornerRadius::same(10),
        t.bg1,
        Stroke::new(1.0, t.border),
        StrokeKind::Inside,
    );
    let mut x = rect.left() + 8.0;
    let w = 72.0;
    for (id, label) in STRIP {
        let Some(c) = find(id) else { continue };
        let enabled = commands::enabled(c, &ctx);
        let r = Rect::from_min_size(pos2(x, rect.top() + 4.0), vec2(w, rect.height() - 8.0));
        let resp = labelled_button(
            ui,
            Role::Button,
            &t,
            r,
            c.icon,
            label,
            c.title,
            false,
            enabled,
        );
        if super::hover_card(resp, &t, c).clicked() {
            commands::run(app, id);
        }
        x += w + 2.0;
    }
}

/// A rail or strip button: icon above a short label.
#[allow(clippy::too_many_arguments)]
fn labelled_button(
    ui: &mut Ui,
    role: Role,
    t: &Theme,
    r: Rect,
    icon: Icon,
    label: &str,
    tip: &str,
    on: bool,
    enabled: bool,
) -> Response {
    let resp = ui.interact(
        r,
        egui::Id::unique(("studio-btn", label)),
        if enabled {
            Sense::click()
        } else {
            Sense::hover()
        },
    );
    resp.widget_info(|| WidgetInfo::selected(role, enabled, on, label));
    let hovered = enabled && resp.hovered();
    let p = ui.painter();
    if on {
        p.rect_filled(r, CornerRadius::same(8), t.accent_bg());
    } else if hovered {
        p.rect_filled(r, CornerRadius::same(8), t.ink(14));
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
    let icon_c = pos2(r.center().x, r.top() + r.height() * 0.38);
    icons::paint(
        ui,
        icon,
        Rect::from_center_size(icon_c, vec2(17.0, 17.0)),
        17.0,
        tint,
    );
    p.text(
        pos2(r.center().x, r.bottom() - r.height() * 0.2),
        Align2::CENTER_CENTER,
        label,
        FontId::proportional(10.5),
        if on || hovered { t.text1 } else { tint },
    );
    let resp = resp.on_hover_text(tip);
    if enabled {
        resp.on_hover_cursor(CursorIcon::PointingHand)
    } else {
        resp
    }
}

#[allow(clippy::too_many_arguments)]
fn icon_button(
    ui: &mut Ui,
    t: &Theme,
    r: Rect,
    icon: Icon,
    label: &str,
    tip: &str,
    on: bool,
    enabled: bool,
) -> Response {
    let resp = ui.interact(
        r,
        egui::Id::unique(("studio-icon", label)),
        if enabled {
            Sense::click()
        } else {
            Sense::hover()
        },
    );
    resp.widget_info(|| WidgetInfo::selected(Role::Button, enabled, on, format!("{label} Panel")));
    let hovered = enabled && resp.hovered();
    let p = ui.painter();
    if on {
        p.rect_filled(r, CornerRadius::same(8), t.accent_bg());
    } else if hovered {
        p.rect_filled(r, CornerRadius::same(8), t.ink(14));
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
    icons::paint(ui, icon, r, 17.0, tint);
    let resp = resp.on_hover_text(tip);
    if enabled {
        resp.on_hover_cursor(CursorIcon::PointingHand)
    } else {
        resp
    }
}

/// A button in the bar over the viewport: icon and label, accent-filled when `primary`.
fn bar_button(
    ui: &mut Ui,
    t: &Theme,
    r: Rect,
    icon: Icon,
    label: &str,
    primary: bool,
    enabled: bool,
) -> Response {
    let resp = ui.interact(
        r,
        egui::Id::unique(("studio-bar", label)),
        if enabled {
            Sense::click()
        } else {
            Sense::hover()
        },
    );
    resp.widget_info(|| WidgetInfo::labeled(Role::Button, enabled, label));
    let hovered = enabled && resp.hovered();
    let p = ui.painter();
    let (fill, ink) = match (primary, enabled) {
        (true, true) => (
            if hovered {
                t.accent.gamma_multiply(0.85)
            } else {
                t.accent
            },
            t.on_accent,
        ),
        (true, false) => (t.accent_a(60), t.text3),
        (false, _) => (
            if hovered { t.bg3 } else { t.bg2 },
            if enabled { t.text1 } else { t.text3 },
        ),
    };
    p.rect(
        r,
        CornerRadius::same(7),
        fill,
        Stroke::new(1.0, if primary { fill } else { t.border2 }),
        StrokeKind::Inside,
    );
    icons::paint(
        ui,
        icon,
        Rect::from_center_size(pos2(r.left() + 16.0, r.center().y), vec2(14.0, 14.0)),
        14.0,
        ink,
    );
    p.text(
        pos2(r.left() + 28.0, r.center().y),
        Align2::LEFT_CENTER,
        label,
        FontId::proportional(12.5),
        ink,
    );
    if enabled {
        resp.on_hover_cursor(CursorIcon::PointingHand)
    } else {
        resp
    }
}

fn divider(ui: &Ui, t: &Theme, c: egui::Pos2, w: f32) {
    ui.painter().hline(
        (c.x - w / 2.0)..=(c.x + w / 2.0),
        c.y,
        Stroke::new(1.0, t.border),
    );
}

/// The layout regions for this frame, from the app's state.
pub fn regions(app: &BrickMotionApp, all: Rect, timeline: f32, editing: bool) -> Regions {
    layout::split(
        layout::kind(app),
        all,
        timeline,
        super::ribbon::SPACE,
        shown(app, editing),
    )
}
