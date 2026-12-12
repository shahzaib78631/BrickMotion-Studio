//! A baked flight drawn through the air on the Keyframes clock, and its editor. The path shows the
//! few control points that shape it (`flight_points`) as dots, and a tick per key between, whose
//! spacing is the part's speed. Click a dot to pick it, ⇧ or ⌘ for more, or draw a box; drag a
//! picked dot or the arrows to move the pick (one undo step), double-click the line to add a point,
//! ⌫ takes the picked bends out, and Esc drops the pick. The seat cannot be moved.
use std::collections::BTreeSet;

use bm::gizmo::{GizmoKind, GizmoShape, Handle};
use bm::keys::{FlightPath, Interpolation, KeyChannel, Keyframe};
use egui::{Align2, FontId, Pos2, Rect, Stroke, StrokeKind, Ui, pos2, vec2};

use crate::BrickMotionApp;
use crate::edit::Tool;
use crate::flight_points::{self as fp, Point, Speed};
use crate::flights::{PathDrag, PathEdit, PointDrag, doc_key};
use crate::transport::Clock;

const DOT_HIT: f32 = 8.0;
const LINE_HIT: f32 = 5.0;
const GIZMO_HIT: f64 = 7.0;
pub const HINT: &str =
    "Click, ⇧-click or box points · drag to move · double-click the line to add · ⌫ removes";
const LOCATION: [KeyChannel; 3] = [
    KeyChannel::PositionX,
    KeyChannel::PositionY,
    KeyChannel::PositionZ,
];

/// The one selected piece whose flight path shows, if any.
fn piece(app: &BrickMotionApp) -> Option<u32> {
    if !app.has_document
        || app.edit.placement.is_some()
        || app.transport.clock() != Clock::Keyframes
        || app.transport.state.playing
    {
        return None;
    }
    match app.doc.session().selection().as_slice() {
        [p] => Some(*p),
        _ => None,
    }
}

/// Reads the path again if the document changed, and keeps the control points in step with it.
fn refresh(app: &mut BrickMotionApp) -> Option<(u32, FlightPath)> {
    let Some(piece) = piece(app) else {
        app.flights.picked.clear();
        return None;
    };
    let version = app.doc.session().version();
    if !matches!(app.flights.path, Some((p, v, _)) if p == piece && v == version) {
        let path = app.doc.viewport().and_then(|vp| vp.flight_path(piece));
        app.flights.path = Some((piece, version, path));
    }
    let path = app
        .flights
        .path
        .as_ref()
        .and_then(|(_, _, p)| p.clone())
        .filter(|p| !p.keys.is_empty());
    let Some(path) = path else {
        app.flights.picked.clear();
        app.flights.control_key = None;
        return None;
    };
    let now = (piece, doc_key(app));
    if app.flights.control_key != Some(now) {
        let same = app
            .flights
            .control_key
            .is_some_and(|(p, (g, _))| p == piece && g == now.1.0);
        let saved = if !same {
            app.doc.session().flight_points(piece)
        } else {
            Vec::new()
        };
        let f = &mut app.flights;
        if !same {
            f.control.clear();
            f.picked.clear();
            let mut restored = false;
            if saved.len() >= 2 {
                let ends = fp::points(&path.keys, &BTreeSet::new());
                if let (Some(first), Some(last)) = (ends.first(), ends.last())
                    && last.frame > first.frame
                {
                    let span = (last.frame - first.frame) as f64;
                    for u in saved {
                        let target = first.frame + (span * u.clamp(0.0, 1.0)).round() as i32;
                        if let Some(best) = path
                            .keys
                            .iter()
                            .filter(|k| k.frame >= first.frame && k.frame <= last.frame)
                            .min_by_key(|k| (k.frame - target).abs())
                        {
                            f.control.insert(best.frame);
                        }
                    }
                    restored = f.control.len() >= 2;
                }
            }
            if !restored {
                f.control.extend(fp::shape(&path.keys));
            }
        } else {
            // An edit from elsewhere (undo, the dope sheet, a new bake): what still stands stays, and
            // any bend it brought gets its point.
            let have: BTreeSet<i32> = path.keys.iter().map(|k| k.frame).collect();
            f.control.retain(|x| have.contains(x));
            f.control.extend(fp::shape(&path.keys));
        }
        f.control_key = Some(now);
    }
    let f = &mut app.flights;
    let names: BTreeSet<i32> = fp::points(&path.keys, &f.control)
        .iter()
        .map(|p| p.frame)
        .collect();
    f.picked.retain(|x| names.contains(x));
    Some((piece, path))
}

/// Marks the document as it is now as our own edit: the control points stay as they are.
fn keep_points(app: &mut BrickMotionApp, piece: u32) {
    app.flights.control_key = Some((piece, doc_key(app)));
}

fn begin(app: &mut BrickMotionApp) -> Option<PathEdit> {
    let (piece, path) = refresh(app)?;
    let key = (piece, doc_key(app));
    if let Some((k, edit)) = &app.flights.edit
        && *k == key
    {
        let mut edit = edit.clone();
        edit.points = fp::points(&edit.keys, &app.flights.control);
        return Some(edit);
    }
    app.keys.sync(app.doc.session());
    let object = app.keys.object((piece, false))?;
    let lanes = LOCATION.map(|c| {
        let mut lane: Vec<Keyframe> = object
            .keys
            .iter()
            .filter(|k| k.channel == c)
            .copied()
            .collect();
        lane.sort_by_key(|k| k.frame);
        lane
    });
    let curve = |lane: &[Keyframe], frame: i32| {
        let n = lane.partition_point(|k| k.frame <= frame);
        if n == 0 {
            Interpolation::Linear
        } else {
            lane[n - 1].interpolation
        }
    };
    let s = app.doc.session();
    // Reading a value through the session parses the whole track: only a channel with no key here needs it.
    let value = |i: usize, frame: i32| match lanes[i].binary_search_by_key(&frame, |k| k.frame) {
        Ok(at) => lanes[i][at].value,
        Err(_) => s.key_value(piece, LOCATION[i], f64::from(frame), false),
    };
    let studs = path
        .keys
        .iter()
        .map(|k| bm::Vec3::new(value(0, k.frame), value(1, k.frame), value(2, k.frame)))
        .collect();
    let curves = path
        .keys
        .iter()
        .map(|k| [0, 1, 2].map(|i| curve(&lanes[i], k.frame)))
        .collect();
    let points = fp::points(&path.keys, &app.flights.control);
    let partial = (0..path.keys.len())
        .filter(|i| {
            lanes.iter().any(|l| {
                l.binary_search_by_key(&path.keys[*i].frame, |k| k.frame)
                    .is_err()
            })
        })
        .collect();
    let edit = PathEdit {
        piece,
        keys: path.keys,
        points,
        studs,
        curves,
        partial,
    };
    app.flights.edit = Some((key, edit.clone()));
    Some(edit)
}

impl PathEdit {
    /// The last point, when it is the seat: moving it would leave the part off its studs.
    fn locked(&self) -> Vec<usize> {
        let seat = self.studs.last().is_some_and(|v| fp::length(*v) < 1e-3);
        if seat && !self.points.is_empty() {
            vec![self.points.len() - 1]
        } else {
            vec![]
        }
    }

    /// The moved keys, then the keys an axis is missing from, keyed where they are: without them a
    /// moved neighbour would pull that axis along.
    fn keyframes(&self, moved: &[(usize, bm::Vec3)]) -> Vec<Keyframe> {
        let mut out = Vec::with_capacity((moved.len() + self.partial.len()) * 3);
        let rest = self
            .partial
            .iter()
            .filter(|i| !moved.iter().any(|m| m.0 == **i))
            .map(|i| (*i, bm::Vec3::ZERO));
        for (i, d) in moved.iter().copied().chain(rest) {
            let i = &i;
            // LDU to the keys' studs (y and z flip: the web's axes).
            let v = [
                self.studs[*i].x + d.x / 20.0,
                self.studs[*i].y - d.y / 20.0,
                self.studs[*i].z - d.z / 20.0,
            ];
            for (a, channel) in LOCATION.into_iter().enumerate() {
                let value = if d == bm::Vec3::ZERO {
                    v[a]
                } else {
                    (v[a] * 1e5).round() / 1e5
                };
                out.push(Keyframe {
                    channel,
                    frame: self.keys[*i].frame,
                    value,
                    interpolation: self.curves[*i][a],
                });
            }
        }
        out
    }

    fn at(&self, p: &Point) -> bm::Vec3 {
        self.keys[p.first].at
    }
}

/// Moves the keys of an edit; false when nothing changed. The control points stay.
fn apply(
    app: &mut BrickMotionApp,
    edit: &PathEdit,
    moved: &[(usize, bm::Vec3)],
    continuing: bool,
) -> bool {
    if moved.is_empty() {
        return false;
    }
    if !continuing {
        app.doc.session().end_gesture();
    }
    let c = app
        .doc
        .session()
        .set_keys(edit.piece, &edit.keyframes(moved), continuing, false);
    let ok = c.refused.is_none();
    app.edited(c);
    if ok {
        keep_points(app, edit.piece);
    }
    ok
}

fn seek_frame(app: &mut BrickMotionApp, frame: i32) {
    let scene = app.doc.session().key_scene();
    if let Some(vp) = app.doc.viewport() {
        app.transport.seek_scene(
            vp,
            f64::from(frame - scene.first) / f64::from(scene.fps.max(1)),
        );
    }
}

fn nearest_dot(app: &BrickMotionApp, p: Pos2) -> Option<i32> {
    app.flights
        .dots
        .iter()
        .map(|(f, d)| (*f, d.distance(p)))
        .filter(|(_, d)| *d <= DOT_HIT)
        .min_by(|a, b| a.1.total_cmp(&b.1))
        .map(|(f, _)| f)
}

/// The frame where the line runs under `p`, within a few points of it.
fn line_frame(app: &BrickMotionApp, p: Pos2) -> Option<i32> {
    let mut best: Option<(i32, f32)> = None;
    for run in &app.flights.samples {
        for w in run.windows(2) {
            let ((fa, a), (fb, b)) = (w[0], w[1]);
            let d = b - a;
            let len = d.length_sq();
            let t = if len > 0.0 {
                ((p - a).dot(d) / len).clamp(0.0, 1.0)
            } else {
                0.0
            };
            let dist = p.distance(a + d * t);
            if dist <= LINE_HIT && best.is_none_or(|(_, b)| dist < b) {
                best = Some((if t < 0.5 { fa } else { fb }, dist));
            }
        }
    }
    best.map(|(f, _)| f)
}

/// Where the arrows stand: the middle of the picked points that can move.
fn centre(edit: &PathEdit, picked: &BTreeSet<i32>) -> Option<bm::Vec3> {
    let locked = edit.locked();
    let at: Vec<bm::Vec3> = edit
        .points
        .iter()
        .enumerate()
        .filter(|(i, p)| picked.contains(&p.frame) && !locked.contains(i))
        .map(|(_, p)| edit.at(p))
        .collect();
    let n = at.len() as f64;
    let sum = at.iter().fold(bm::Vec3::ZERO, |a, b| a + *b);
    (n > 0.0).then(|| bm::Vec3::new(sum.x / n, sum.y / n, sum.z / n))
}

fn view_of(rect: Rect) -> bm::Vec2 {
    bm::Vec2::new(f64::from(rect.width()), f64::from(rect.height()))
}

fn start_points(
    app: &BrickMotionApp,
    edit: PathEdit,
    through: bm::Vec3,
    handle: Option<Handle>,
    start: (f64, f64),
    single: Option<i32>,
) -> PathDrag {
    let weights = fp::weights(
        &edit.points,
        &app.flights.picked,
        app.flights.reach,
        &edit.locked(),
    );
    PathDrag::Points(Box::new(PointDrag {
        edit,
        weights,
        through,
        handle,
        start,
        moved: false,
        single,
    }))
}

fn continue_points(app: &mut BrickMotionApp, rect: Rect, d: &mut PointDrag, (x, y): (f64, f64)) {
    let far = ((x - d.start.0).powi(2) + (y - d.start.1).powi(2)).sqrt();
    if !d.moved && far < 3.0 {
        return;
    }
    let Some(vp) = app.doc.viewport() else { return };
    let m = match d.handle {
        Some(h) => bm::gizmo::drag_move(
            &vp.camera(),
            view_of(rect),
            d.through,
            bm::Mat3::IDENTITY,
            h,
            bm::Vec2::new(d.start.0, d.start.1),
            bm::Vec2::new(x, y),
            bm::Vec3::ZERO,
        ),
        None => vp.drag_facing_view(d.through, d.start.0, d.start.1, x, y),
    };
    let by: Vec<Option<bm::Vec3>> = d
        .weights
        .iter()
        .map(|w| (*w > 0.0).then(|| bm::Vec3::new(m.x * w, m.y * w, m.z * w)))
        .collect();
    let moved = fp::deform(&d.edit.keys, &d.edit.points, &by);
    // The press closed any open step; every move continues this one.
    d.moved |= apply(app, &d.edit, &moved, true);
}

/// Takes the primary button for the path. True while the path owns the pointer, so the viewport
/// does not pick, orbit or start a gizmo drag. Runs before the viewport, with last frame's dots.
pub fn handle_pointer(ui: &Ui, app: &mut BrickMotionApp) -> bool {
    let open = piece(app);
    let (Some(rect), Some(piece)) = (app.viewport.last_rect, open) else {
        if app.flights.drag.take().is_some() {
            app.doc.session().end_gesture();
        }
        return false;
    };
    let (pressed, down, pos, double, mods) = ui.input(|i| {
        (
            i.pointer.primary_pressed(),
            i.pointer.primary_down(),
            i.pointer.latest_pos(),
            i.pointer
                .button_double_clicked(egui::PointerButton::Primary),
            // The button's own modifiers: a key let go in the same frame still counts.
            i.events
                .iter()
                .rev()
                .find_map(|e| match e {
                    egui::Event::PointerButton {
                        button: egui::PointerButton::Primary,
                        modifiers,
                        ..
                    } => Some(*modifiers),
                    _ => None,
                })
                .unwrap_or(i.modifiers),
        )
    });
    let local = |p: Pos2| (f64::from(p.x - rect.left()), f64::from(p.y - rect.top()));
    let extend = mods.shift || mods.command;

    if let Some(mut drag) = app.flights.drag.take() {
        if down {
            if let (PathDrag::Points(d), Some(p)) = (&mut drag, pos)
                && d.edit.piece == piece
            {
                continue_points(app, rect, d, local(p));
            }
            app.flights.drag = Some(drag);
            return true;
        }
        match drag {
            PathDrag::Points(d) => {
                app.doc.session().end_gesture();
                if !d.moved
                    && let Some(frame) = d.single
                {
                    app.flights.picked = BTreeSet::from([frame]);
                }
            }
            PathDrag::Marquee(a) => {
                let b = pos.unwrap_or(a);
                if a.distance(b) > 3.5 {
                    let r = Rect::from_two_pos(a, b);
                    let found: Vec<i32> = app
                        .flights
                        .dots
                        .iter()
                        .filter(|d| r.contains(d.1))
                        .map(|d| d.0)
                        .collect();
                    if !extend {
                        app.flights.picked.clear();
                    }
                    app.flights.picked.extend(found);
                    app.keys.picks.clear();
                } else if !app.flights.picked.is_empty() {
                    app.flights.picked.clear();
                } else {
                    app.doc.session().select(&[], bm::SelectMode::Replace);
                }
            }
            PathDrag::Line => {
                if double
                    && let Some(p) = pos
                    && let Some(frame) = line_frame(app, p)
                {
                    add_point(app, piece, frame);
                }
            }
            PathDrag::Held => {}
        }
        return true;
    }

    let Some(p) = pos.filter(|p| rect.contains(*p)) else {
        return false;
    };
    if !pressed || ui.ctx().layer_id_at(p) != Some(ui.layer_id()) || app.flights.samples.is_empty()
    {
        return false;
    }
    if let Some(frame) = nearest_dot(app, p) {
        app.doc.session().end_gesture();
        app.keys.picks.clear();
        let was = app.flights.picked.contains(&frame);
        if extend {
            if was {
                app.flights.picked.remove(&frame);
            } else {
                app.flights.picked.insert(frame);
            }
        } else if !was {
            app.flights.picked = BTreeSet::from([frame]);
        }
        seek_frame(app, frame);
        app.flights.drag = Some(PathDrag::Held);
        if app.flights.picked.contains(&frame)
            && let Some(edit) = begin(app)
            && let Some(point) = edit.points.iter().position(|q| q.frame == frame)
            && !edit.locked().contains(&point)
        {
            let through = edit.at(&edit.points[point]);
            let single = (was && !extend).then_some(frame);
            app.flights.drag = Some(start_points(app, edit, through, None, local(p), single));
        }
        return true;
    }
    if let Some((h, at)) = gizmo_at(app, rect, p) {
        app.doc.session().end_gesture();
        if let Some(edit) = begin(app) {
            app.flights.drag = Some(start_points(app, edit, at, Some(h), local(p), None));
            return true;
        }
    }
    if line_frame(app, p).is_some() {
        // A click on the line belongs to the path: the selection stays.
        app.flights.drag = Some(PathDrag::Line);
        return true;
    }
    let (x, y) = local(p);
    let space = ui.input(|i| i.key_down(egui::Key::Space));
    if app.edit.tool == Tool::Select
        && !mods.alt
        && !mods.ctrl
        && !space
        && app.doc.viewport().is_some_and(|vp| vp.pick(x, y).is_none())
    {
        app.flights.drag = Some(PathDrag::Marquee(p));
        return true;
    }
    if !extend {
        app.flights.picked.clear();
    }
    false
}

fn gizmo_shape(app: &mut BrickMotionApp, rect: Rect) -> Option<(GizmoShape, bm::Vec3)> {
    if app.flights.picked.is_empty() {
        return None;
    }
    let edit = begin(app)?;
    let at = centre(&edit, &app.flights.picked)?;
    let cam = app.doc.viewport()?.camera();
    Some((
        GizmoShape::new(&cam, view_of(rect), at, bm::Mat3::IDENTITY, GizmoKind::Move),
        at,
    ))
}

fn gizmo_at(app: &mut BrickMotionApp, rect: Rect, p: Pos2) -> Option<(Handle, bm::Vec3)> {
    let (shape, at) = gizmo_shape(app, rect)?;
    let h = shape.hit(
        bm::Vec2::new(f64::from(p.x - rect.left()), f64::from(p.y - rect.top())),
        GIZMO_HIT,
    );
    (h != Handle::None).then_some((h, at))
}

/// A point on the line. Where the flight already has a key the key becomes a point; the flight
/// itself only changes when it needs a new key.
fn add_point(app: &mut BrickMotionApp, piece: u32, frame: i32) {
    let Some((_, path)) = refresh(app) else {
        return;
    };
    if !path.keys.iter().any(|k| k.frame == frame) {
        app.doc.session().end_gesture();
        let c = app.doc.session().add_flight_path_point(piece, frame);
        if c.refused.is_some() {
            crate::viewport::beep();
            return;
        }
        app.edited(c);
        keep_points(app, piece);
    }
    app.flights.control.insert(frame);
    seek_frame(app, frame);
    app.flights.picked = BTreeSet::from([frame]);
}

/// The path open now, for the panel.
pub struct Info {
    pub points: usize,
    pub picked: usize,
    /// The pick's place, in studs; None when nothing movable is picked.
    pub at: Option<bm::Vec3>,
    /// The pick spans two points or more.
    pub span: bool,
    /// Some picked point is a bend (not an end).
    pub bends: bool,
}

pub fn info(app: &mut BrickMotionApp) -> Option<Info> {
    let edit = begin(app)?;
    let picked = app.flights.picked.clone();
    let locked = edit.locked();
    let chosen: Vec<usize> = (0..edit.points.len())
        .filter(|i| picked.contains(&edit.points[*i].frame))
        .collect();
    let free: Vec<bm::Vec3> = chosen
        .iter()
        .filter(|i| !locked.contains(*i))
        .map(|i| edit.studs[edit.points[*i].first])
        .collect();
    let n = free.len() as f64;
    let sum = free.iter().fold(bm::Vec3::ZERO, |a, b| a + *b);
    Some(Info {
        points: edit.points.len(),
        picked: chosen.len(),
        at: (n > 0.0).then(|| bm::Vec3::new(sum.x / n, sum.y / n, sum.z / n)),
        span: chosen.len() > 1,
        bends: chosen.iter().any(|i| *i > 0 && *i + 1 < edit.points.len()),
    })
}

/// Moves the pick by `studs` (the panel's numbers), with its reach.
pub fn nudge(app: &mut BrickMotionApp, studs: bm::Vec3) {
    let Some(edit) = begin(app) else { return };
    let m = bm::Vec3::new(studs.x * 20.0, -studs.y * 20.0, -studs.z * 20.0);
    let w = fp::weights(
        &edit.points,
        &app.flights.picked,
        app.flights.reach,
        &edit.locked(),
    );
    let by: Vec<_> = w
        .iter()
        .map(|w| (*w > 0.0).then(|| bm::Vec3::new(m.x * w, m.y * w, m.z * w)))
        .collect();
    let moved = fp::deform(&edit.keys, &edit.points, &by);
    apply(app, &edit, &moved, false);
}

pub fn select_all(app: &mut BrickMotionApp) {
    if let Some(edit) = begin(app) {
        app.flights.picked = edit.points.iter().map(|p| p.frame).collect();
        app.keys.picks.clear();
    }
}

/// The first and last picked points (the whole path when fewer than two are picked).
fn span(edit: &PathEdit, picked: &BTreeSet<i32>) -> Option<(Point, Point)> {
    let mut at: Vec<&Point> = edit
        .points
        .iter()
        .filter(|p| picked.contains(&p.frame))
        .collect();
    if at.len() < 2 {
        at = edit.points.iter().collect();
    }
    (at.len() > 1).then(|| (*at[0], *at[at.len() - 1]))
}

/// The edit with a key on every frame between the points either side of each picked one: a bake
/// keeps no keys along a straight, and a straight cannot bend without them.
fn fill(
    mut edit: PathEdit,
    path: &FlightPath,
    picked: &BTreeSet<i32>,
    control: &BTreeSet<i32>,
) -> PathEdit {
    const MOST: i32 = 240;
    let mut want = BTreeSet::new();
    for i in 1..edit.points.len().saturating_sub(1) {
        if !picked.contains(&edit.points[i].frame) || edit.points[i].hold() {
            continue;
        }
        let (a, b) = (
            edit.keys[edit.points[i - 1].last].frame,
            edit.keys[edit.points[i + 1].first].frame,
        );
        want.extend((a + 1..b).step_by((((b - a) / MOST) + 1) as usize));
    }
    for s in path.line.iter().filter(|s| want.contains(&s.frame)) {
        let Err(i) = edit.keys.binary_search_by_key(&s.frame, |k| k.frame) else {
            continue;
        };
        if i == 0 {
            continue;
        }
        let (d, from) = (s.at - edit.keys[i - 1].at, edit.studs[i - 1]);
        edit.keys.insert(i, *s);
        edit.studs.insert(
            i,
            bm::Vec3::new(
                from.x + d.x / 20.0,
                from.y - d.y / 20.0,
                from.z - d.z / 20.0,
            ),
        );
        edit.curves.insert(i, edit.curves[i - 1]);
        edit.partial
            .iter_mut()
            .filter(|p| **p >= i)
            .for_each(|p| *p += 1);
    }
    edit.points = fp::points(&edit.keys, control);
    edit
}

pub fn soften(app: &mut BrickMotionApp) {
    let Some(edit) = begin(app) else { return };
    let Some((_, path)) = refresh(app) else {
        return;
    };
    let mut edit = fill(edit, &path, &app.flights.picked, &app.flights.control);
    let mut moved = fp::soften(
        &edit.keys,
        &edit.points,
        &app.flights.picked,
        !edit.locked().is_empty(),
    );
    // The rounded keys join in curves, from the key each stretch leaves: a short flight has too few
    // keys to look round in straight lines.
    for i in moved.iter().map(|m| m.0).collect::<Vec<_>>() {
        edit.curves[i] = [Interpolation::Smooth; 3];
        if !moved.iter().any(|m| m.0 + 1 == i) {
            edit.curves[i - 1] = [Interpolation::Smooth; 3];
            moved.push((i - 1, bm::Vec3::ZERO));
        }
    }
    apply(app, &edit, &moved, false);
}

pub fn straighten(app: &mut BrickMotionApp) {
    let Some(edit) = begin(app) else { return };
    let Some((a, b)) = span(&edit, &app.flights.picked) else {
        return;
    };
    let moved = fp::straighten(&edit.keys, &a, &b);
    apply(app, &edit, &moved, false);
}

/// Even or eased speed along the picked stretch. The shape stays; the part's turn keeps its place
/// along it, so position and rotation take each key's new time together.
pub fn retime(app: &mut BrickMotionApp, speed: Speed) {
    let Some(edit) = begin(app) else { return };
    let Some((a, b)) = span(&edit, &app.flights.picked) else {
        return;
    };
    let Some(object) = app.keys.object((edit.piece, false)).cloned() else {
        return;
    };
    let times = fp::retime(&edit.keys, &a, &b, speed);
    let s = app.doc.session();
    let mut out: Vec<Keyframe> = Vec::new();
    for (k, t) in times {
        let frame = edit.keys[k].frame;
        for (i, channel) in KeyChannel::ALL.into_iter().take(6).enumerate() {
            let keyed = object
                .keys
                .iter()
                .find(|q| q.channel == channel && q.frame == frame);
            if i >= 3 && keyed.is_none() {
                continue;
            }
            let interpolation = keyed.map_or_else(|| edit.curves[k][i % 3], |q| q.interpolation);
            out.push(Keyframe {
                channel,
                frame,
                value: s.key_value(edit.piece, channel, t, false),
                interpolation,
            });
        }
    }
    if out.is_empty() {
        return;
    }
    let keyed: BTreeSet<i32> = out.iter().map(|k| k.frame).collect();
    out.extend(
        edit.keyframes(&[])
            .into_iter()
            .filter(|k| !keyed.contains(&k.frame)),
    );
    s.end_gesture();
    let c = s.set_keys(edit.piece, &out, false, false);
    let ok = c.refused.is_none();
    app.edited(c);
    if ok {
        // The bends sit at other frames now: the stretch finds its points again.
        app.flights
            .control
            .retain(|f| *f <= a.frame || *f >= b.frame);
        app.flights.control_key = Some((edit.piece, (doc_key(app).0, u64::MAX)));
    }
}

/// Takes the picked bends out of the path. A key set by hand goes; a dense stretch keeps its keys
/// (and so its timing) and straightens.
pub fn delete_picked(app: &mut BrickMotionApp) {
    let Some(edit) = begin(app) else { return };
    let n = edit.points.len();
    let gone: Vec<Point> = edit
        .points
        .iter()
        .enumerate()
        .filter(|(i, p)| *i > 0 && *i + 1 < n && app.flights.picked.contains(&p.frame))
        .map(|(_, p)| *p)
        .collect();
    if gone.is_empty() {
        crate::viewport::beep();
        return;
    }
    let frames: BTreeSet<i32> = gone.iter().map(|p| p.frame).collect();
    let apart = |p: &Point| {
        !p.hold()
            && edit.keys[p.first].frame - edit.keys[p.first - 1].frame > 1
            && edit.keys[p.first + 1].frame - edit.keys[p.first].frame > 1
    };
    let ok = if gone.iter().all(apart) {
        let keys: Vec<Keyframe> = frames
            .iter()
            .flat_map(|f| LOCATION.map(|c| Keyframe::new(c, *f, 0.0)))
            .collect();
        app.doc.session().end_gesture();
        let c = app.doc.session().remove_keys(edit.piece, &keys, false);
        let ok = c.refused.is_none();
        app.edited(c);
        ok
    } else {
        let moved = fp::dissolve(&edit.keys, &edit.points, &frames);
        apply(app, &edit, &moved, false)
    };
    if ok {
        for p in &gone {
            let (a, b) = (edit.keys[p.first].frame, edit.keys[p.last].frame);
            app.flights.control.retain(|f| *f < a || *f > b);
        }
        app.flights.picked.clear();
        keep_points(app, edit.piece);
    }
}

/// ⌫ or Delete removes the picked points and Esc drops the pick; before the Keys track's own ⌫ and
/// the shortcuts.
pub fn keyboard(app: &mut BrickMotionApp, ctx: &egui::Context) {
    if app.flights.picked.is_empty()
        || piece(app).is_none()
        || app.text_focus
        || app.palette.open
        || egui::Popup::is_any_open(ctx)
        || crate::chrome::widgets::slider_active(ctx)
    {
        return;
    }
    let none = egui::Modifiers::NONE;
    if app.flights.drag.is_none() && ctx.input_mut(|i| i.consume_key(none, egui::Key::Escape)) {
        app.flights.picked.clear();
    } else if ctx.input_mut(|i| {
        i.consume_key(none, egui::Key::Backspace) || i.consume_key(none, egui::Key::Delete)
    }) && app.flights.drag.is_none()
    {
        delete_picked(app);
    }
}

/// Draws the path over the viewport; after the viewport, in its rectangle.
pub fn show(ui: &Ui, app: &mut BrickMotionApp) {
    app.flights.dots.clear();
    app.flights.samples.clear();
    let Some(rect) = app.viewport.last_rect else {
        return;
    };
    let Some((_, path)) = refresh(app) else {
        return;
    };
    let points = fp::points(&path.keys, &app.flights.control);
    let seat = begin(app).is_some_and(|e| !e.locked().is_empty());
    let Some(vp) = app.doc.viewport() else { return };
    let cam = vp.camera();
    let view = bm::Vec2::new(f64::from(rect.width()), f64::from(rect.height()));
    let project = |at: bm::Vec3| -> Option<Pos2> {
        bm::gizmo::project(&cam, view, at)
            .filter(|p| p.x.is_finite() && p.y.is_finite())
            .map(|p| pos2(rect.left() + p.x as f32, rect.top() + p.y as f32))
    };

    let t = app.theme;
    let painter = ui.painter_at(rect);
    let mut run: Vec<(i32, Pos2)> = Vec::new();
    for s in &path.line {
        match project(s.at) {
            Some(p) => run.push((s.frame, p)),
            None if !run.is_empty() => app.flights.samples.push(std::mem::take(&mut run)),
            None => {}
        }
    }
    if !run.is_empty() {
        app.flights.samples.push(run);
    }
    for r in &app.flights.samples {
        let pts: Vec<Pos2> = r.iter().map(|(_, p)| *p).collect();
        painter.add(egui::Shape::line(pts, Stroke::new(2.0, t.accent)));
    }

    let playhead = app.transport.key_frame(&app.doc.session().key_scene());
    let bounds = rect.expand(8.0);
    let mut playhead_pos: Option<Pos2> = None;
    // A tick per key between the points: the closer they are, the slower the part goes.
    // Off unless chosen in Settings › Animate.
    if app.prefs.flight_key_dots {
        for k in &path.keys {
            if let Some(p) = project(k.at).filter(|p| rect.contains(*p)) {
                painter.circle_filled(p, 1.6, t.knob);
            }
        }
    }
    for (i, point) in points.iter().enumerate() {
        let Some(p) = project(path.keys[point.first].at).filter(|p| bounds.contains(*p)) else {
            continue;
        };
        app.flights.dots.push((point.frame, p));
        let picked = app.flights.picked.contains(&point.frame);
        let fill = if picked { t.accent } else { t.knob };
        if seat && i + 1 == points.len() {
            // The seat: it can be picked to bound a stretch, not moved.
            painter.rect(
                Rect::from_center_size(p, vec2(8.0, 8.0)),
                1.0,
                fill,
                Stroke::new(1.5, t.accent),
                StrokeKind::Middle,
            );
        } else if point.frame == playhead && !picked {
            playhead_pos = Some(p);
        } else {
            painter.circle(
                p,
                4.0,
                fill,
                Stroke::new(1.5, if picked { t.knob } else { t.accent }),
            );
        }
        if picked {
            painter.circle_stroke(p, 8.0, Stroke::new(1.2, t.accent));
        }
    }
    // Show the playhead dot even between key frames by sampling the flight line.
    if playhead_pos.is_none() {
        playhead_pos = path
            .line
            .iter()
            .find(|s| s.frame == playhead)
            .and_then(|s| project(s.at))
            .or_else(|| {
                let w = path
                    .line
                    .windows(2)
                    .find(|w| w[0].frame <= playhead && playhead <= w[1].frame)?;
                let span = (w[1].frame - w[0].frame).max(1) as f64;
                let frac = (playhead - w[0].frame) as f64 / span;
                let at = bm::Vec3::new(
                    w[0].at.x + (w[1].at.x - w[0].at.x) * frac,
                    w[0].at.y + (w[1].at.y - w[0].at.y) * frac,
                    w[0].at.z + (w[1].at.z - w[0].at.z) * frac,
                );
                project(at)
            })
            .filter(|p| bounds.contains(*p));
    }
    if let Some(p) = playhead_pos {
        painter.circle(p, 5.5, t.playhead, Stroke::new(1.5, t.knob));
    }

    if !matches!(app.flights.drag, Some(PathDrag::Points(ref d)) if d.handle.is_none())
        && let Some((shape, _)) = gizmo_shape(app, rect)
    {
        let hover = ui
            .input(|i| i.pointer.latest_pos())
            .map_or(Handle::None, |p| {
                shape.hit(
                    bm::Vec2::new(f64::from(p.x - rect.left()), f64::from(p.y - rect.top())),
                    GIZMO_HIT,
                )
            });
        let active = match &app.flights.drag {
            Some(PathDrag::Points(d)) => d.handle.unwrap_or(Handle::None),
            _ => Handle::None,
        };
        crate::gizmo::paint(&painter, &t, rect, &shape, active, hover);
    }
    if let Some(PathDrag::Marquee(a)) = app.flights.drag
        && let Some(b) = ui.input(|i| i.pointer.latest_pos())
        && a.distance(b) > 3.5
    {
        let r = Rect::from_two_pos(a, b).intersect(rect);
        painter.rect(
            r,
            0.0,
            t.accent_a(30),
            Stroke::new(1.0, t.accent),
            StrokeKind::Inside,
        );
    }

    // The hint sits low in the view, above the floating view bar (and above the floating timeline in Animate).
    let tl_clearance = if app.workspace == crate::Workspace::Animate {
        app.timeline.shown_height() + 16.0
    } else {
        0.0
    };
    let at = pos2(rect.center().x, rect.bottom() - tl_clearance - 66.0);
    let galley = painter.layout_no_wrap(HINT.to_owned(), FontId::proportional(11.5), t.text2);
    let bg = Rect::from_center_size(at, galley.size() + vec2(22.0, 12.0));
    painter.rect(
        bg,
        8.0,
        t.float_fill(),
        Stroke::new(1.0, t.border2),
        egui::StrokeKind::Inside,
    );
    painter.text(
        at,
        Align2::CENTER_CENTER,
        HINT,
        FontId::proportional(11.5),
        t.text2,
    );
}
