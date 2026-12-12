//! A side build's way home, drawn in the view on the Build clock while the Side Build panel edits
//! it. The line is the way it flies now; the dots between its ends shape it. Drag a dot to move it
//! (one undo step on release), double-click the line to add one, ⌫ takes the picked one out, Esc
//! drops the pick. Where it is built and its seat stay where they are. The way is kept as the
//! middle's offsets from where it stands seated (`assembly.sideBuild.path`); with no dots left it
//! flies the planner's way again.
use bm::Vec3;
use bm::keys::FlightPathPoint;
use egui::{Align2, FontId, Pos2, Rect, Stroke, StrokeKind, Ui, pos2, vec2};

use crate::BrickMotionApp;
use crate::flight_points as fp;
use crate::transport::Clock;

const DOT_HIT: f32 = 9.0;
const LINE_HIT: f32 = 6.0;
pub const HINT: &str = "Drag a point · double-click the line to add · ⌫ removes · Esc stops";

/// The way as it is drawn: where it is built, the dots, its seat, and the line it flies now.
#[derive(Clone, Debug, PartialEq)]
pub struct Way {
    pub start: Vec3,
    pub seat: Vec3,
    pub mids: Vec<Vec3>,
    pub line: Vec<Vec3>,
    /// The author drew it (else the dots are the planner's way's bends).
    pub drawn: bool,
}

#[derive(Clone, Debug)]
pub struct WayDrag {
    index: usize,
    through: Vec3,
    start: (f64, f64),
    moved: bool,
    to: Vec3,
}

/// A way read for (document version, plan shown) and its pieces.
type WayCache = ((u64, usize), Vec<u32>, Option<Way>);

/// The editor's state, kept on the Side Build panel.
#[derive(Default)]
pub struct WayEdit {
    /// Drawing in the view.
    pub on: bool,
    pub picked: Option<usize>,
    drag: Option<WayDrag>,
    cache: Option<WayCache>,
    dots: Vec<(usize, Pos2)>,
    line: Vec<Pos2>,
}

fn vadd(a: Vec3, b: Vec3) -> Vec3 {
    Vec3::new(a.x + b.x, a.y + b.y, a.z + b.z)
}

fn vsub(a: Vec3, b: Vec3) -> Vec3 {
    Vec3::new(a.x - b.x, a.y - b.y, a.z - b.z)
}

/// The group being edited, when the view shows its way.
fn target(app: &BrickMotionApp) -> Option<(Vec<u32>, bool)> {
    let t = app.side_build.target.as_ref()?;
    (app.side_build.way.on
        && app.has_document
        && app.workspace == crate::Workspace::Animate
        && app.edit.placement.is_none()
        && app.transport.clock() == Clock::Build
        && !app.transport.state.playing)
        .then(|| (t.pieces.clone(), t.from_file))
}

/// The way of the group of `pieces`, read again when the document or the plan shown changed.
pub fn way(app: &mut BrickMotionApp, pieces: &[u32], from_file: bool) -> Option<Way> {
    let version = (
        app.doc.session().version(),
        app.transport
            .timeline
            .as_ref()
            .map_or(0, |t| std::rc::Rc::as_ptr(t) as usize),
    );
    if let Some((v, p, w)) = &app.side_build.way.cache
        && *v == version
        && p == pieces
    {
        return w.clone();
    }
    let route = app
        .doc
        .viewport()
        .map(|vp| vp.side_build_route(pieces))
        .unwrap_or_default();
    let w = (route.len() >= 2).then(|| {
        let start = route[0];
        let seat = *route.last().unwrap();
        let own = app.doc.session().side_build_path(pieces, from_file);
        let drawn = !own.is_empty();
        let mids = if drawn {
            own.iter().map(|o| vadd(seat, *o)).collect()
        } else {
            let keys: Vec<FlightPathPoint> = route
                .iter()
                .enumerate()
                .map(|(i, at)| FlightPathPoint {
                    frame: i as i32,
                    at: *at,
                })
                .collect();
            let frames = fp::shape(&keys);
            fp::points(&keys, &frames)
                .iter()
                .filter(|p| p.first > 0 && p.last + 1 < keys.len())
                .map(|p| keys[p.first].at)
                .collect()
        };
        Way {
            start,
            seat,
            mids,
            line: route,
            drawn,
        }
    });
    app.side_build.way.cache = Some((version, pieces.to_vec(), w.clone()));
    w
}

/// Saves these dots as the group's way (none: the planner's again).
pub fn commit(
    app: &mut BrickMotionApp,
    pieces: &[u32],
    from_file: bool,
    seat: Vec3,
    mids: &[Vec3],
) {
    let offsets: Vec<Vec3> = mids.iter().map(|m| vsub(*m, seat)).collect();
    let c = app
        .doc
        .session()
        .set_side_build_path(pieces, from_file, &offsets);
    app.side_build.way.picked = None;
    app.edited(c);
}

fn local(rect: Rect, p: Pos2) -> (f64, f64) {
    (f64::from(p.x - rect.left()), f64::from(p.y - rect.top()))
}

/// Where along the drawn line `p` falls: the 3D point there and the line index before it.
fn on_line(app: &BrickMotionApp, way: &Way, p: Pos2) -> Option<(Vec3, usize)> {
    let pts = &app.side_build.way.line;
    let mut best: Option<(f32, usize, f32)> = None;
    for (i, w) in pts.windows(2).enumerate() {
        let (a, b) = (w[0], w[1]);
        let ab = b - a;
        let len2 = ab.length_sq().max(1e-6);
        let t = ((p - a).dot(ab) / len2).clamp(0.0, 1.0);
        let d = (a + ab * t).distance(p);
        if d <= LINE_HIT && best.is_none_or(|(bd, _, _)| d < bd) {
            best = Some((d, i, t));
        }
    }
    let (_, i, t) = best?;
    let a = way.line.get(i)?;
    let b = way.line.get(i + 1)?;
    let t = f64::from(t);
    Some((
        Vec3::new(
            a.x + (b.x - a.x) * t,
            a.y + (b.y - a.y) * t,
            a.z + (b.z - a.z) * t,
        ),
        i,
    ))
}

/// Which dot a line index lies after: the dots are ordered along the line.
fn insert_at(way: &Way, line_index: usize) -> usize {
    let nearest = |m: &Vec3| {
        way.line
            .iter()
            .enumerate()
            .map(|(i, l)| (i, fp::length(vsub(*l, *m))))
            .min_by(|a, b| a.1.total_cmp(&b.1))
            .map_or(0, |(i, _)| i)
    };
    way.mids.iter().filter(|m| nearest(m) <= line_index).count()
}

/// Takes the primary button for the way. True while the way owns the pointer, so the viewport
/// does not pick or orbit. Runs before the viewport, with last frame's dots.
pub fn handle_pointer(ui: &Ui, app: &mut BrickMotionApp) -> bool {
    let (Some(rect), Some((pieces, from_file))) = (app.viewport.last_rect, target(app)) else {
        app.side_build.way.drag = None;
        return false;
    };
    let Some(way) = way(app, &pieces, from_file) else {
        return false;
    };
    let (pressed, down, pos, double) = ui.input(|i| {
        (
            i.pointer.primary_pressed(),
            i.pointer.primary_down(),
            i.pointer.latest_pos(),
            i.pointer
                .button_double_clicked(egui::PointerButton::Primary),
        )
    });

    if let Some(mut d) = app.side_build.way.drag.take() {
        if down {
            if let (Some(p), Some(vp)) = (pos, app.doc.viewport()) {
                let (x, y) = local(rect, p);
                if d.moved || ((x - d.start.0).powi(2) + (y - d.start.1).powi(2)).sqrt() > 3.0 {
                    d.moved = true;
                    d.to = vadd(
                        d.through,
                        vp.drag_facing_view(d.through, d.start.0, d.start.1, x, y),
                    );
                }
            }
            app.side_build.way.drag = Some(d);
            return true;
        }
        if d.moved && d.index < way.mids.len() {
            let mut mids = way.mids.clone();
            mids[d.index] = d.to;
            commit(app, &pieces, from_file, way.seat, &mids);
        } else {
            app.side_build.way.picked = Some(d.index);
        }
        return true;
    }

    let Some(p) = pos.filter(|p| rect.contains(*p)) else {
        return false;
    };
    let hit = app
        .side_build
        .way
        .dots
        .iter()
        .filter(|(_, at)| at.distance(p) <= DOT_HIT)
        .min_by(|a, b| a.1.distance(p).total_cmp(&b.1.distance(p)))
        .map(|(i, _)| *i);
    if double && let Some((at, i)) = on_line(app, &way, p).filter(|_| hit.is_none()) {
        let mut mids = way.mids.clone();
        mids.insert(insert_at(&way, i), at);
        commit(app, &pieces, from_file, way.seat, &mids);
        return true;
    }
    if pressed {
        if let Some(index) = hit {
            let through = way.mids[index];
            app.side_build.way.drag = Some(WayDrag {
                index,
                through,
                start: local(rect, p),
                moved: false,
                to: through,
            });
            return true;
        }
        if on_line(app, &way, p).is_some() {
            return true; // the line is the editor's: a first click of a double-click
        }
        app.side_build.way.picked = None;
    }
    hit.is_some() || app.side_build.way.drag.is_some()
}

/// ⌫ or Delete takes the picked dot out; Esc drops the pick, and a second Esc stops editing.
/// Before the shortcuts, as the flight path's keys are.
pub fn keyboard(app: &mut BrickMotionApp, ctx: &egui::Context) {
    let Some((pieces, from_file)) = target(app) else {
        return;
    };
    if app.side_build.way.drag.is_some()
        || app.text_focus
        || app.palette.open
        || egui::Popup::is_any_open(ctx)
        || crate::chrome::widgets::slider_active(ctx)
    {
        return;
    }
    let none = egui::Modifiers::NONE;
    if ctx.input_mut(|i| i.consume_key(none, egui::Key::Escape)) {
        if app.side_build.way.picked.take().is_none() {
            app.side_build.way.on = false;
        }
        return;
    }
    let Some(i) = app.side_build.way.picked else {
        return;
    };
    if ctx.input_mut(|i| {
        i.consume_key(none, egui::Key::Backspace) || i.consume_key(none, egui::Key::Delete)
    }) && let Some(way) = way(app, &pieces, from_file)
        && i < way.mids.len()
    {
        let mut mids = way.mids.clone();
        mids.remove(i);
        commit(app, &pieces, from_file, way.seat, &mids);
    }
}

/// Draws the way over the view.
pub fn show(ui: &Ui, app: &mut BrickMotionApp) {
    app.side_build.way.dots.clear();
    app.side_build.way.line.clear();
    let (Some(rect), Some((pieces, from_file))) = (app.viewport.last_rect, target(app)) else {
        return;
    };
    let Some(mut way) = way(app, &pieces, from_file) else {
        return;
    };
    // While a dot is dragged, the way is drawn through where it is now.
    let dragging = app
        .side_build
        .way
        .drag
        .as_ref()
        .filter(|d| d.moved)
        .cloned();
    if let Some(d) = &dragging
        && d.index < way.mids.len()
    {
        way.mids[d.index] = d.to;
        way.line = std::iter::once(way.start)
            .chain(way.mids.iter().copied())
            .chain(std::iter::once(way.seat))
            .collect();
    }
    let Some(vp) = app.doc.viewport() else { return };
    let cam = vp.camera();
    let view = bm::Vec2::new(f64::from(rect.width()), f64::from(rect.height()));
    let project = |at: Vec3| -> Option<Pos2> {
        bm::gizmo::project(&cam, view, at)
            .filter(|p| p.x.is_finite() && p.y.is_finite())
            .map(|p| pos2(rect.left() + p.x as f32, rect.top() + p.y as f32))
    };
    let t = app.theme;
    let painter = ui.painter_at(rect);
    let line: Vec<Pos2> = way.line.iter().filter_map(|a| project(*a)).collect();
    if line.len() == way.line.len() {
        app.side_build.way.line = line.clone();
    }
    painter.add(egui::Shape::line(line, Stroke::new(2.0, t.accent)));
    for end in [way.start, way.seat] {
        if let Some(p) = project(end) {
            painter.rect(
                Rect::from_center_size(p, vec2(8.0, 8.0)),
                1.0,
                t.knob,
                Stroke::new(1.5, t.accent),
                StrokeKind::Middle,
            );
        }
    }
    for (i, m) in way.mids.iter().enumerate() {
        let Some(p) = project(*m) else { continue };
        app.side_build.way.dots.push((i, p));
        let picked =
            app.side_build.way.picked == Some(i) || dragging.as_ref().is_some_and(|d| d.index == i);
        painter.circle(
            p,
            4.5,
            if picked { t.accent } else { t.knob },
            Stroke::new(1.5, if picked { t.knob } else { t.accent }),
        );
        if picked {
            painter.circle_stroke(p, 8.5, Stroke::new(1.2, t.accent));
        }
    }

    let tl = app.timeline.shown_height() + 16.0;
    let at = pos2(rect.center().x, rect.bottom() - tl - 84.0);
    let galley = painter.layout_no_wrap(HINT.to_owned(), FontId::proportional(11.5), t.text2);
    painter.rect(
        Rect::from_center_size(at, galley.size() + vec2(22.0, 12.0)),
        8.0,
        t.float_fill(),
        Stroke::new(1.0, t.border2),
        StrokeKind::Inside,
    );
    painter.text(
        at,
        Align2::CENTER_CENTER,
        HINT,
        FontId::proportional(11.5),
        t.text2,
    );
}
