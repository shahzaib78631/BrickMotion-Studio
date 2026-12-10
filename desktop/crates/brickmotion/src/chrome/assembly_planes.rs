//! Assembly Planes Properties page and interactive 3D floor-plane viewport markers.
//!
//! Each model or submodel use can be given a floor build location (`x`, `z` in studs and `angle`
//! in degrees around vertical) or left on `Auto`. Planes can be dragged from the panel onto the
//! viewport floor, dragged along the floor by their border/label, rotated via their facing arrow
//! handle, or edited numerically in the Transform inspector.
use bm::settings::{AssemblyPlaneRow, AssemblyPlanesState as EnginePlanes, AssemblySpot};
use egui::{
    Area, CornerRadius, CursorIcon, FontId, Frame, Id, Key, Margin, Modifiers, Order, Pos2, Rect,
    RichText, Sense, Shape, Stroke, StrokeKind, Ui, WidgetInfo, pos2, vec2,
};

use super::properties::Page;
use super::widgets::{
    SliderEvent, accent_button, footnote, hairline, inset_group, parse_number, secondary_button,
    section_header, slider_row, switch_row,
};
use super::{float_frame, menu};
use crate::BrickMotionApp;
use crate::icons::{self, Icon};
use crate::theme::Theme;
use crate::transport::Clock;

const STUD: f64 = 20.0;
const EDGE_HIT_PX: f32 = 9.0;
const HANDLE_HIT_PX: f32 = 11.0;
const CENTER_HIT_PX: f32 = 10.0;

#[derive(Clone, Copy, Debug)]
struct SpotDragPayload {
    item: u64,
}

#[derive(Clone, Copy, Debug)]
enum PlaneDragKind {
    Move {
        grab_offset_x: f64,
        grab_offset_z: f64,
    },
    Rotate {
        center_x: f64,
        center_z: f64,
    },
}

#[derive(Clone, Debug)]
struct LivePlaneDrag {
    item: u64,
    floor_y: f64,
    display_angle: f64,
    kind: PlaneDragKind,
    moved: bool,
}

#[derive(Clone, Debug)]
struct DrawnMarker {
    item: u64,
    floor_y: f64,
    display: AssemblySpot,
    corners: [Pos2; 4],
    center: Pos2,
    label_rect: Rect,
    rotate_handle: Option<Pos2>,
}

#[derive(Clone, Copy, Debug)]
struct PlaneContextMenu {
    item: u64,
    pos: Pos2,
}

/// UI and viewport-overlay state for Assembly Planes.
pub struct AssemblyPlanesState {
    pub selected_item: Option<u64>,
    draft_spot: AssemblySpot,
    synced: Option<(u64, u64, u64, Option<u64>)>,
    slider_dragging: bool,
    slider_start: Option<(u64, Option<AssemblySpot>)>,
    drag: Option<LivePlaneDrag>,
    markers: Vec<DrawnMarker>,
    context: Option<PlaneContextMenu>,
    cached_key: Option<(u64, u64, u64)>,
    cached: EnginePlanes,
}

impl Default for AssemblyPlanesState {
    fn default() -> Self {
        Self {
            selected_item: None,
            draft_spot: AssemblySpot::default(),
            synced: None,
            slider_dragging: false,
            slider_start: None,
            drag: None,
            markers: Vec::new(),
            context: None,
            cached_key: None,
            cached: EnginePlanes::default(),
        }
    }
}

impl AssemblyPlanesState {
    pub fn reset(&mut self) {
        *self = Self::default();
    }

    pub fn dragging(&self) -> bool {
        self.drag.is_some() || self.slider_dragging
    }

    fn refresh(&mut self, doc: &mut bm::Document) -> &EnginePlanes {
        let doc_gen = doc.session().generation();
        let ver = doc.session().version();
        let planned = doc.viewport().map_or(0, |vp| vp.planned_version());
        let key = (doc_gen, ver, planned);
        if self.cached_key != Some(key) {
            self.cached = match doc.viewport() {
                Some(vp) => vp.assembly_planes(),
                None => doc.session().assembly_planes(),
            };
            self.cached_key = Some(key);
        }
        &self.cached
    }
}

fn clean_zero(v: f64) -> f64 {
    if v.abs() < 1e-9 { 0.0 } else { v }
}

fn wrap_degrees(degrees: f64) -> f64 {
    let mut a = (((degrees % 360.0) + 540.0) % 360.0 - 180.0) * 10.0;
    a = a.round() / 10.0;
    if (a + 180.0).abs() < 1e-9 {
        a = 180.0;
    }
    clean_zero(a)
}

fn fmt_num(v: f64) -> String {
    let rounded = clean_zero((v * 100.0).round() / 100.0);
    if (rounded - rounded.round()).abs() < 1e-6 {
        format!("{:.0}", rounded).replace('-', "−")
    } else {
        let s = format!("{rounded:.2}");
        let trimmed = s.trim_end_matches('0').trim_end_matches('.');
        trimmed.replace('-', "−")
    }
}

fn format_spot(spot: AssemblySpot) -> String {
    let angle = clean_zero(((spot.angle % 360.0) + 360.0) % 360.0);
    format!(
        "X {} · Z {} studs · {}°",
        fmt_num(spot.x),
        fmt_num(spot.z),
        fmt_num(angle)
    )
}

fn stored_spot_of(
    state: &EnginePlanes,
    row: &AssemblyPlaneRow,
    shown: AssemblySpot,
) -> AssemblySpot {
    if row.main || !state.loose_pieces_follow {
        return shown;
    }
    let Some(main_row) = state.rows.iter().find(|r| r.main && r.placed) else {
        return shown;
    };
    let cx = (main_row.raw_min.x + main_row.raw_max.x) * 0.5;
    let cz = (main_row.raw_min.z + main_row.raw_max.z) * 0.5;
    let (s, c) = main_row.spot.angle.to_radians().sin_cos();
    let dx = shown.x * STUD - main_row.spot.x * STUD;
    let dz = shown.z * STUD - main_row.spot.z * STUD;
    AssemblySpot {
        x: clean_zero((cx + c * dx - s * dz) / STUD),
        z: clean_zero((cz + s * dx + c * dz) / STUD),
        angle: wrap_degrees(shown.angle - main_row.spot.angle),
    }
}

fn default_base_spot(state: &EnginePlanes, row: &AssemblyPlaneRow) -> AssemblySpot {
    if row.placed {
        return row.spot;
    }
    if row.has_display {
        return stored_spot_of(state, row, row.display);
    }
    let cx = (row.raw_min.x + row.raw_max.x) * 0.5;
    let cz = (row.raw_min.z + row.raw_max.z) * 0.5;
    if cx.is_finite() && cz.is_finite() && row.raw_max.x >= row.raw_min.x {
        stored_spot_of(
            state,
            row,
            AssemblySpot {
                x: cx / STUD,
                z: cz / STUD,
                angle: 0.0,
            },
        )
    } else {
        AssemblySpot::default()
    }
}

fn floor_corners_3d(
    row: &AssemblyPlaneRow,
    spot: AssemblySpot,
) -> ([bm::Vec3; 4], bm::Vec3, bm::Vec3, bm::Vec3) {
    let raw_cx = (row.raw_min.x + row.raw_max.x) * 0.5;
    let raw_cz = (row.raw_min.z + row.raw_max.z) * 0.5;
    let half_x = ((row.raw_max.x - row.raw_min.x) * 0.5).max(10.0);
    let half_z = ((row.raw_max.z - row.raw_min.z) * 0.5).max(10.0);
    let (s, c) = spot.angle.to_radians().sin_cos();
    let sx = spot.x * STUD;
    let sz = spot.z * STUD;
    // Slightly above the floor (+Y is down in LDraw) so lines sit crisp over the floor.
    let y = row.floor_y - 0.6;
    let xform = |dx: f64, dz: f64| bm::Vec3::new(sx + c * dx + s * dz, y, sz - s * dx + c * dz);
    let min_x = (row.raw_min.x - raw_cx).min(-half_x);
    let max_x = (row.raw_max.x - raw_cx).max(half_x);
    let min_z = (row.raw_min.z - raw_cz).min(-half_z);
    let max_z = (row.raw_max.z - raw_cz).max(half_z);
    let corners = [
        xform(min_x, min_z),
        xform(max_x, min_z),
        xform(max_x, max_z),
        xform(min_x, max_z),
    ];
    let center = bm::Vec3::new(sx, y, sz);
    let arrow_len = (half_z * 0.45).clamp(24.0, 56.0);
    let front = xform(0.0, max_z);
    let tip = xform(0.0, max_z + arrow_len);
    (corners, center, front, tip)
}

fn point_to_segment_dist(p: Pos2, a: Pos2, b: Pos2) -> f32 {
    let ab = b - a;
    let len_sq = ab.length_sq();
    let t = if len_sq > 1e-6 {
        ((p - a).dot(ab) / len_sq).clamp(0.0, 1.0)
    } else {
        0.0
    };
    p.distance(a + ab * t)
}

fn near_perimeter(p: Pos2, corners: &[Pos2; 4], tol: f32) -> bool {
    for i in 0..4 {
        if point_to_segment_dist(p, corners[i], corners[(i + 1) % 4]) <= tol {
            return true;
        }
    }
    false
}

fn paint_dashed_line(
    painter: &egui::Painter,
    a: Pos2,
    b: Pos2,
    dash: f32,
    gap: f32,
    stroke: Stroke,
) {
    let d = b - a;
    let len = d.length();
    if len <= 1e-3 {
        return;
    }
    let dir = d / len;
    let mut dist = 0.0;
    while dist < len {
        let end = (dist + dash).min(len);
        painter.line_segment([a + dir * dist, a + dir * end], stroke);
        dist += dash + gap;
    }
}

fn overlay_visible(app: &BrickMotionApp) -> bool {
    if !app.has_document
        || app.edit.placement.is_some()
        || app.transport.state.playing
        || app.transport.clock() == Clock::Keyframes
    {
        return false;
    }
    app.properties_page == Page::AssemblyPlanes
        || (app.workspace == crate::Workspace::Build
            && (app.assembly_planes.cached.show_model_at_spot
                || app.assembly_planes.cached.rows.iter().any(|r| r.placed)))
}

fn interactive(app: &BrickMotionApp) -> bool {
    app.properties_page == Page::AssemblyPlanes && overlay_visible(app)
}

/// Handles viewport pointer interaction for Assembly Planes (panel-to-floor drop, border/label
/// drag, rotation handle drag, and right-click context menu). Returns `true` while an assembly
/// plane owns the primary pointer so the viewport does not pick bricks or orbit.
pub fn handle_pointer(ui: &Ui, app: &mut BrickMotionApp) -> bool {
    let Some(rect) = app.viewport.last_rect else {
        if app.assembly_planes.drag.take().is_some() {
            app.doc.session().end_gesture();
        }
        return false;
    };
    if !app.has_document {
        app.assembly_planes.drag = None;
        app.assembly_planes.context = None;
        return false;
    }

    let (pressed, down, released, secondary_clicked, pos, shift) = ui.input(|i| {
        (
            i.pointer.primary_pressed(),
            i.pointer.primary_down(),
            i.pointer.primary_released(),
            i.pointer.secondary_clicked(),
            i.pointer.latest_pos(),
            i.modifiers.shift,
        )
    });
    let local = |p: Pos2| (f64::from(p.x - rect.left()), f64::from(p.y - rect.top()));

    // 1. Drag-and-drop from the Assembly Planes panel onto the viewport floor.
    if let Some(payload) = egui::DragAndDrop::payload::<SpotDragPayload>(ui.ctx()) {
        if released || !down {
            if let Some(p) = pos.filter(|p| rect.contains(*p)) {
                let state = app.assembly_planes.refresh(&mut app.doc).clone();
                if let Some(row) = state.rows.iter().find(|r| r.item == payload.item)
                    && let Some(vp) = app.doc.viewport()
                {
                    let (lx, ly) = local(p);
                    if let Some(hit) = vp.floor_point(lx, ly, row.floor_y) {
                        let snap = |v: f64| {
                            if shift {
                                (v * 100.0).round() / 100.0
                            } else {
                                v.round()
                            }
                        };
                        let shown = AssemblySpot {
                            x: clean_zero(snap(hit.x / STUD)),
                            z: clean_zero(snap(hit.z / STUD)),
                            angle: if row.placed { row.display.angle } else { 0.0 },
                        };
                        let stored = stored_spot_of(&state, row, shown);
                        let c = app
                            .doc
                            .session()
                            .set_assembly_spot(row.item, Some(stored), false);
                        app.edited(c);
                        app.assembly_planes.selected_item = Some(row.item);
                        app.assembly_planes.synced = None;
                    }
                }
            }
            egui::DragAndDrop::clear_payload(ui.ctx());
        }
        return pos.is_some_and(|p| rect.contains(p));
    }

    if !interactive(app) {
        if app.assembly_planes.drag.take().is_some() {
            app.doc.session().end_gesture();
        }
        app.assembly_planes.context = None;
        return false;
    }

    // 2. Active viewport move or rotate drag.
    if let Some(mut drag) = app.assembly_planes.drag.clone() {
        if ui.input_mut(|i| i.consume_key(Modifiers::NONE, Key::Escape)) {
            app.doc.session().end_gesture();
            app.assembly_planes.drag = None;
            return true;
        }
        if down {
            if let Some(p) = pos {
                let state = app.assembly_planes.refresh(&mut app.doc).clone();
                if let Some(row) = state.rows.iter().find(|r| r.item == drag.item)
                    && let Some(vp) = app.doc.viewport()
                {
                    let (lx, ly) = local(p);
                    if let Some(hit) = vp.floor_point(lx, ly, drag.floor_y) {
                        let shown = match drag.kind {
                            PlaneDragKind::Move {
                                grab_offset_x,
                                grab_offset_z,
                            } => {
                                let raw_x = (hit.x + grab_offset_x) / STUD;
                                let raw_z = (hit.z + grab_offset_z) / STUD;
                                let snap = |v: f64| {
                                    if shift {
                                        (v * 100.0).round() / 100.0
                                    } else {
                                        v.round()
                                    }
                                };
                                AssemblySpot {
                                    x: clean_zero(snap(raw_x)),
                                    z: clean_zero(snap(raw_z)),
                                    angle: drag.display_angle,
                                }
                            }
                            PlaneDragKind::Rotate { center_x, center_z } => {
                                let dx = hit.x - center_x;
                                let dz = hit.z - center_z;
                                if dx * dx + dz * dz > 4.0 {
                                    let raw = dx.atan2(dz).to_degrees();
                                    let snapped = if shift {
                                        wrap_degrees(raw)
                                    } else {
                                        wrap_degrees((raw / 15.0).round() * 15.0)
                                    };
                                    drag.display_angle = snapped;
                                }
                                AssemblySpot {
                                    x: center_x / STUD,
                                    z: center_z / STUD,
                                    angle: drag.display_angle,
                                }
                            }
                        };
                        let stored = stored_spot_of(&state, row, shown);
                        let c = app
                            .doc
                            .session()
                            .set_assembly_spot(row.item, Some(stored), true);
                        drag.moved = drag.moved || c.refused.is_none();
                        app.edited(c);
                        app.assembly_planes.synced = None;
                    }
                }
            }
            app.assembly_planes.drag = Some(drag);
        } else {
            app.doc.session().end_gesture();
            app.assembly_planes.drag = None;
        }
        return true;
    }

    let Some(p) = pos.filter(|p| rect.contains(*p)) else {
        return false;
    };
    if ui.ctx().layer_id_at(p) != Some(ui.layer_id()) {
        return false;
    }

    // 3. Hit-test drawn markers (selected/placed handles first, then labels/centers/perimeters).
    if pressed {
        app.assembly_planes.context = None;
        // 3a. Rotation handle hit
        for m in app.assembly_planes.markers.iter().rev() {
            if let Some(handle) = m.rotate_handle
                && handle.distance(p) <= HANDLE_HIT_PX
            {
                app.doc.session().end_gesture();
                app.assembly_planes.selected_item = Some(m.item);
                app.assembly_planes.synced = None;
                app.assembly_planes.drag = Some(LivePlaneDrag {
                    item: m.item,
                    floor_y: m.floor_y,
                    display_angle: m.display.angle,
                    kind: PlaneDragKind::Rotate {
                        center_x: m.display.x * STUD,
                        center_z: m.display.z * STUD,
                    },
                    moved: false,
                });
                return true;
            }
        }
        // 3b. Label pill, center grip, or perimeter strip hit
        for m in app.assembly_planes.markers.iter().rev() {
            if m.label_rect.contains(p)
                || m.center.distance(p) <= CENTER_HIT_PX
                || near_perimeter(p, &m.corners, EDGE_HIT_PX)
            {
                app.doc.session().end_gesture();
                app.assembly_planes.selected_item = Some(m.item);
                app.assembly_planes.synced = None;
                let (lx, ly) = local(p);
                let (off_x, off_z) = app
                    .doc
                    .viewport()
                    .and_then(|vp| vp.floor_point(lx, ly, m.floor_y))
                    .map_or((0.0, 0.0), |hit| {
                        (m.display.x * STUD - hit.x, m.display.z * STUD - hit.z)
                    });
                app.assembly_planes.drag = Some(LivePlaneDrag {
                    item: m.item,
                    floor_y: m.floor_y,
                    display_angle: m.display.angle,
                    kind: PlaneDragKind::Move {
                        grab_offset_x: off_x,
                        grab_offset_z: off_z,
                    },
                    moved: false,
                });
                return true;
            }
        }
    }

    // 4. Right-click on a plane marker opens its context menu.
    if secondary_clicked {
        for m in app.assembly_planes.markers.iter().rev() {
            if m.label_rect.contains(p)
                || m.center.distance(p) <= CENTER_HIT_PX
                || near_perimeter(p, &m.corners, EDGE_HIT_PX)
            {
                app.assembly_planes.selected_item = Some(m.item);
                app.assembly_planes.synced = None;
                app.assembly_planes.context = Some(PlaneContextMenu {
                    item: m.item,
                    pos: p,
                });
                return true;
            }
        }
    }

    false
}

/// Draws the 3D floor plane markers, facing arrows, drag-drop floor preview, and marker context menu.
pub fn show_overlay(ui: &Ui, app: &mut BrickMotionApp) {
    app.assembly_planes.markers.clear();
    if !app.has_document {
        return;
    }
    let state = app.assembly_planes.refresh(&mut app.doc).clone();
    if !overlay_visible(app) {
        return;
    }
    let Some(rect) = app.viewport.last_rect else {
        return;
    };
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
    let page_open = app.properties_page == Page::AssemblyPlanes;
    let selected = app.assembly_planes.selected_item;
    let hover_pos = ui.input(|i| i.pointer.hover_pos());
    let mut hover_cursor: Option<CursorIcon> = None;

    // Draw Auto planes first, then placed planes, then the selected plane on top.
    let mut order: Vec<usize> = (0..state.rows.len()).collect();
    order.sort_by_key(|&i| {
        let r = &state.rows[i];
        (selected == Some(r.item), r.placed, i)
    });

    for idx in order {
        let row = &state.rows[idx];
        if !row.has_display {
            continue;
        }
        if !page_open && !row.placed {
            continue;
        }
        let is_selected = page_open && selected == Some(row.item);
        let has_warning = !row.warning.is_empty();
        let color = if has_warning {
            t.warning
        } else if is_selected {
            t.accent
        } else if row.placed {
            t.success
        } else {
            t.text3
        };

        let (corners3, center3, front3, tip3) = floor_corners_3d(row, row.display);
        let (Some(c0), Some(c1), Some(c2), Some(c3), Some(center)) = (
            project(corners3[0]),
            project(corners3[1]),
            project(corners3[2]),
            project(corners3[3]),
            project(center3),
        ) else {
            continue;
        };
        let corners = [c0, c1, c2, c3];

        // Subtle translucent floor pad.
        let fill_alpha = if is_selected {
            34
        } else if row.placed {
            18
        } else {
            10
        };
        painter.add(Shape::convex_polygon(
            corners.to_vec(),
            Theme::alpha(color, fill_alpha),
            Stroke::NONE,
        ));

        // Perimeter border: solid for placed, dashed for Auto.
        let stroke_w = if is_selected {
            2.2
        } else if row.placed {
            1.6
        } else {
            1.2
        };
        let stroke = Stroke::new(
            stroke_w,
            Theme::alpha(color, if row.placed || is_selected { 235 } else { 150 }),
        );
        for i in 0..4 {
            let a = corners[i];
            let b = corners[(i + 1) % 4];
            if row.placed || is_selected {
                painter.line_segment([a, b], stroke);
            } else {
                paint_dashed_line(&painter, a, b, 6.0, 4.0, stroke);
            }
        }

        // Facing arrow + draggable rotation handle (for placed or selected planes).
        let mut rotate_handle = None;
        if (row.placed || is_selected)
            && let (Some(front), Some(tip)) = (project(front3), project(tip3))
        {
            painter.line_segment(
                [front, tip],
                Stroke::new(if is_selected { 2.2 } else { 1.6 }, color),
            );
            let dir = tip - front;
            let len = dir.length();
            if len > 4.0 {
                let u = dir / len;
                let n = vec2(-u.y, u.x);
                let head_a = tip - u * 7.0 + n * 4.5;
                let head_b = tip - u * 7.0 - n * 4.5;
                painter.line_segment([tip, head_a], Stroke::new(1.6, color));
                painter.line_segment([tip, head_b], Stroke::new(1.6, color));
            }
            if page_open {
                let is_hovered = hover_pos.is_some_and(|hp| hp.distance(tip) <= HANDLE_HIT_PX);
                let r = if is_hovered || is_selected { 5.5 } else { 4.5 };
                painter.circle(tip, r, t.knob, Stroke::new(2.0, color));
                if is_hovered {
                    hover_cursor = Some(CursorIcon::Grab);
                }
                rotate_handle = Some(tip);
            }
        }

        // Center grip dot.
        if page_open {
            painter.circle(
                center,
                if is_selected { 4.0 } else { 3.0 },
                if is_selected { t.knob } else { color },
                Stroke::new(1.5, color),
            );
        }

        // Crisp floating label pill at center.
        let galley = painter.layout_no_wrap(row.label.clone(), FontId::proportional(11.0), t.text1);
        let pill_size = galley.size() + vec2(14.0, 6.0);
        let pill_center = center - vec2(0.0, 14.0);
        let label_rect = Rect::from_center_size(pill_center, pill_size);
        painter.rect(
            label_rect,
            CornerRadius::same(6),
            Theme::alpha(t.bg0, 215),
            Stroke::new(
                if is_selected { 1.5 } else { 1.0 },
                Theme::alpha(color, if is_selected { 240 } else { 170 }),
            ),
            StrokeKind::Inside,
        );
        painter.galley(
            pos2(
                label_rect.left() + 7.0,
                label_rect.center().y - galley.size().y * 0.5,
            ),
            galley,
            t.text1,
        );

        if page_open
            && hover_cursor.is_none()
            && hover_pos.is_some_and(|hp| {
                label_rect.contains(hp)
                    || center.distance(hp) <= CENTER_HIT_PX
                    || near_perimeter(hp, &corners, EDGE_HIT_PX)
            })
        {
            hover_cursor = Some(CursorIcon::Grab);
        }

        app.assembly_planes.markers.push(DrawnMarker {
            item: row.item,
            floor_y: row.floor_y,
            display: row.display,
            corners,
            center,
            label_rect,
            rotate_handle,
        });
    }

    // Live floor ghost while dragging a row out of the Assembly Planes panel onto the viewport.
    if let Some(payload) = egui::DragAndDrop::payload::<SpotDragPayload>(ui.ctx())
        && let Some(hp) = ui
            .input(|i| i.pointer.latest_pos())
            .filter(|p| rect.contains(*p))
        && let Some(row) = state.rows.iter().find(|r| r.item == payload.item)
    {
        let shift = ui.input(|i| i.modifiers.shift);
        let lx = f64::from(hp.x - rect.left());
        let ly = f64::from(hp.y - rect.top());
        if let Some(hit) = vp.floor_point(lx, ly, row.floor_y) {
            let snap = |v: f64| {
                if shift {
                    (v * 100.0).round() / 100.0
                } else {
                    v.round()
                }
            };
            let ghost = AssemblySpot {
                x: clean_zero(snap(hit.x / STUD)),
                z: clean_zero(snap(hit.z / STUD)),
                angle: if row.placed { row.display.angle } else { 0.0 },
            };
            let (corners3, center3, _, _) = floor_corners_3d(row, ghost);
            if let (Some(c0), Some(c1), Some(c2), Some(c3), Some(center)) = (
                project(corners3[0]),
                project(corners3[1]),
                project(corners3[2]),
                project(corners3[3]),
                project(center3),
            ) {
                let pts = vec![c0, c1, c2, c3];
                painter.add(Shape::convex_polygon(
                    pts.clone(),
                    Theme::alpha(t.accent, 42),
                    Stroke::NONE,
                ));
                for i in 0..4 {
                    painter.line_segment([pts[i], pts[(i + 1) % 4]], Stroke::new(2.0, t.accent));
                }
                let coords = format!("X {} · Z {} studs", fmt_num(ghost.x), fmt_num(ghost.z));
                let galley =
                    painter.layout_no_wrap(coords, FontId::proportional(11.0), t.on_accent);
                let pr = Rect::from_center_size(
                    center - vec2(0.0, 14.0),
                    galley.size() + vec2(12.0, 6.0),
                );
                painter.rect_filled(pr, CornerRadius::same(6), t.accent);
                painter.galley(
                    pos2(pr.left() + 6.0, pr.center().y - galley.size().y * 0.5),
                    galley,
                    t.on_accent,
                );
            }
        }
    }

    if app.assembly_planes.drag.is_some() {
        ui.ctx().set_cursor_icon(CursorIcon::Grabbing);
    } else if let Some(cursor) = hover_cursor {
        ui.ctx().set_cursor_icon(cursor);
    }

    // Right-click context menu on a floor plane marker.
    if let Some(ctx_menu) = app.assembly_planes.context {
        let row = state.rows.iter().find(|r| r.item == ctx_menu.item).cloned();
        let mut close = false;
        let mut do_centre = false;
        let mut do_auto = false;
        if let Some(row) = row {
            let area_resp = Area::new(Id::unique("assembly-plane-ctx-menu"))
                .order(Order::Foreground)
                .fixed_pos(ctx_menu.pos)
                .show(ui.ctx(), |ui| {
                    float_frame(&t)
                        .corner_radius(CornerRadius::same(8))
                        .inner_margin(Margin::same(5))
                        .show(ui, |ui| {
                            menu::prepare_width(ui, 190.0);
                            menu::header(
                                ui,
                                &t,
                                &row.label,
                                Some(if row.placed { "Placed" } else { "Auto" }),
                            );
                            menu::separator(ui, &t);
                            if menu::item(ui, &t, Some(Icon::Fit), "Centre on Floor", None, true) {
                                do_centre = true;
                                close = true;
                            }
                            if menu::item(
                                ui,
                                &t,
                                Some(Icon::Close),
                                "Remove Plane",
                                None,
                                row.placed,
                            ) {
                                do_auto = true;
                                close = true;
                            }
                        });
                });
            if ui.input(|i| i.key_pressed(Key::Escape))
                || (ui.input(|i| i.pointer.any_pressed())
                    && ui
                        .input(|i| i.pointer.interact_pos())
                        .is_some_and(|p| !area_resp.response.rect.contains(p)))
            {
                close = true;
            }
            if do_centre {
                let angle = if row.placed { row.spot.angle } else { 0.0 };
                let c = app.doc.session().set_assembly_spot(
                    row.item,
                    Some(AssemblySpot {
                        x: 0.0,
                        z: 0.0,
                        angle,
                    }),
                    false,
                );
                app.edited(c);
                if !state.show_model_at_spot {
                    let c2 = app
                        .doc
                        .session()
                        .set_assembly_spot_options(state.loose_pieces_follow, true);
                    app.edited(c2);
                }
                app.assembly_planes.synced = None;
            } else if do_auto {
                let c = app.doc.session().set_assembly_spot(row.item, None, false);
                app.edited(c);
                app.assembly_planes.synced = None;
            }
        } else {
            close = true;
        }
        if close {
            app.assembly_planes.context = None;
        }
    }
}

/// Renders the Assembly Planes Properties page inside the floating Properties panel.
pub fn show(ui: &mut Ui, app: &mut BrickMotionApp, body_max_h: f32) {
    let t = app.theme;
    let state = app.assembly_planes.refresh(&mut app.doc).clone();
    let doc_gen = app.doc.session().generation();
    let ver = app.doc.session().version();
    let planned = app.doc.viewport().map_or(0, |vp| vp.planned_version());

    // Keep selection pointing at a valid row (defaulting to Main model).
    if app
        .assembly_planes
        .selected_item
        .is_none_or(|id| !state.rows.iter().any(|r| r.item == id))
    {
        app.assembly_planes.selected_item = state.rows.first().map(|r| r.item);
    }
    let selected_item = app.assembly_planes.selected_item;
    let selected_row = selected_item
        .and_then(|id| state.rows.iter().find(|r| r.item == id))
        .cloned();

    let sync_key = (doc_gen, ver, planned, selected_item);
    if !app.assembly_planes.slider_dragging && app.assembly_planes.synced != Some(sync_key) {
        if let Some(ref row) = selected_row {
            app.assembly_planes.draft_spot = default_base_spot(&state, row);
        } else {
            app.assembly_planes.draft_spot = AssemblySpot::default();
        }
        app.assembly_planes.synced = Some(sync_key);
    }

    let placed_count = state.rows.iter().filter(|r| r.placed).count();
    let total_count = state.rows.len();
    let auto_count = total_count.saturating_sub(placed_count);

    let mut select_row: Option<u64> = None;
    let mut commit_spot: Option<(u64, Option<AssemblySpot>, bool, bool)> = None; // (item, spot, continuing, end_gesture)
    let mut set_options: Option<(bool, bool)> = None;
    let mut centre_row: Option<(u64, f64)> = None;

    let mut still_dragging = false;

    egui::ScrollArea::vertical()
        .id_salt("assembly-planes-scroll")
        .max_height(body_max_h)
        .auto_shrink([false, true])
        .show(ui, |ui| {
            ui.add_space(10.0);

            // 1. Overview card
            inset_group(ui, |ui| {
                Frame::NONE.inner_margin(Margin::symmetric(12, 10)).show(ui, |ui| {
                    ui.horizontal(|ui| {
                        let (icon_r, _) = ui.allocate_exact_size(vec2(26.0, 26.0), Sense::hover());
                        ui.painter().rect_filled(icon_r, CornerRadius::same(7), t.accent_bg());
                        icons::paint(ui, Icon::Target, icon_r, 15.0, t.accent);
                        ui.add_space(4.0);
                        ui.vertical(|ui| {
                            ui.spacing_mut().item_spacing.y = 1.0;
                            ui.label(RichText::new("Build locations").size(12.5).strong().color(t.text1));
                            ui.label(
                                RichText::new(format!("{placed_count} placed · {auto_count} automatic"))
                                    .size(11.0)
                                    .color(t.text3),
                            );
                        });
                        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                            let badge = format!("{placed_count}/{total_count}");
                            let g = ui.painter().layout_no_wrap(badge, FontId::proportional(11.0), t.text2);
                            let (br, _) = ui.allocate_exact_size(g.size() + vec2(12.0, 6.0), Sense::hover());
                            ui.painter().rect_filled(br, CornerRadius::same(6), t.ink(14));
                            ui.painter().galley(pos2(br.left() + 6.0, br.center().y - g.size().y * 0.5), g, t.text2);
                        });
                    });
                });
            });

            // 2. Scene Outliner (draggable rows)
            section_header(ui, &t, "Scene Outliner", Some("Drag to place"));
            if state.rows.is_empty() {
                footnote(ui, &t, "Open a model to configure assembly planes.");
            } else {
                inset_group(ui, |ui| {
                    for (i, row) in state.rows.iter().enumerate() {
                        if i > 0 {
                            hairline(ui);
                        }
                        let active = selected_item == Some(row.item);
                        let indent = (row.depth.max(0) as f32) * 12.0;
                        let row_h = 44.0;
                        let (rect, resp) = ui.allocate_exact_size(vec2(ui.available_width(), row_h), Sense::click_and_drag());
                        resp.widget_info(|| WidgetInfo::selected(egui::Role::Button, true, active, &row.label));

                        if resp.clicked() {
                            select_row = Some(row.item);
                        }
                        if resp.drag_started() {
                            select_row = Some(row.item);
                            egui::DragAndDrop::set_payload(ui.ctx(), SpotDragPayload { item: row.item });
                        }
                        if resp.dragged()
                            && let Some(pos) = ui.input(|i| i.pointer.latest_pos())
                        {
                            Area::new(Id::unique("spot-drag-pill"))
                                .order(Order::Tooltip)
                                .interactable(false)
                                .fixed_pos(pos + vec2(12.0, 12.0))
                                .show(ui.ctx(), |ui| {
                                    Frame::NONE
                                        .fill(t.bg2)
                                        .stroke(Stroke::new(1.0, t.accent))
                                        .corner_radius(CornerRadius::same(6))
                                        .inner_margin(Margin::symmetric(8, 4))
                                        .show(ui, |ui| {
                                            ui.label(RichText::new(&row.label).size(11.5).color(t.text1));
                                        });
                                });
                        }

                        let p = ui.painter_at(rect);
                        if active {
                            p.rect_filled(rect, 0.0, t.accent_bg());
                            p.rect_filled(
                                Rect::from_min_size(rect.min, vec2(2.5, rect.height())),
                                0.0,
                                t.accent,
                            );
                        } else if resp.hovered() {
                            p.rect_filled(rect, 0.0, t.ink(10));
                        }

                        // Grip + model icon
                        let x0 = rect.left() + 10.0 + indent;
                        icons::paint(
                            ui,
                            Icon::Grip,
                            Rect::from_center_size(pos2(x0 + 5.0, rect.center().y), vec2(11.0, 11.0)),
                            11.0,
                            t.text3,
                        );
                        let icon = if row.main { Icon::Brick } else { Icon::Layers };
                        let icon_tint = if active { t.accent } else if row.placed { t.success } else { t.text2 };
                        icons::paint(
                            ui,
                            icon,
                            Rect::from_center_size(pos2(x0 + 21.0, rect.center().y), vec2(14.0, 14.0)),
                            14.0,
                            icon_tint,
                        );

                        // Right-side Set / Auto badge
                        let badge_text = if row.placed { "Set" } else { "Auto" };
                        let badge_fg = if row.placed { t.accent } else { t.text3 };
                        let badge_bg = if row.placed { t.accent_bg() } else { t.ink(12) };
                        let bg_g = p.layout_no_wrap(badge_text.to_owned(), FontId::proportional(10.5), badge_fg);
                        let badge_w = bg_g.size().x + 12.0;
                        let badge_rect = Rect::from_center_size(
                            pos2(rect.right() - 10.0 - badge_w * 0.5, rect.center().y),
                            vec2(badge_w, 18.0),
                        );
                        p.rect_filled(badge_rect, CornerRadius::same(5), badge_bg);
                        p.galley(
                            pos2(badge_rect.left() + 6.0, badge_rect.center().y - bg_g.size().y * 0.5),
                            bg_g,
                            badge_fg,
                        );

                        // Remove button on a placed plane, left of its badge.
                        let mut text_right = badge_rect.left();
                        if row.placed {
                            let remove_rect = Rect::from_center_size(
                                pos2(badge_rect.left() - 14.0, rect.center().y),
                                vec2(20.0, 20.0),
                            );
                            let remove = ui
                                .interact(remove_rect, Id::unique(("ap-remove", row.item)), Sense::click())
                                .on_hover_text("Remove this assembly plane");
                            remove.widget_info(|| {
                                WidgetInfo::labeled(egui::Role::Button, true, format!("Remove {} plane", row.label))
                            });
                            if remove.hovered() {
                                p.rect_filled(remove_rect, CornerRadius::same(5), t.ink(16));
                            }
                            icons::paint(
                                ui,
                                Icon::Close,
                                remove_rect,
                                11.0,
                                if remove.hovered() { t.text1 } else { t.text3 },
                            );
                            if remove.clicked() {
                                commit_spot = Some((row.item, None, false, true));
                            }
                            text_right = remove_rect.left();
                        }

                        // Title & coordinate subtitle (clipped cleanly before badge)
                        let text_x = x0 + 34.0;
                        let text_max_w = (text_right - text_x - 8.0).max(40.0);
                        let title_g = p.layout(
                            row.label.clone(),
                            FontId::proportional(12.0),
                            if active { t.text1 } else { t.text2 },
                            text_max_w,
                        );
                        let sub = if row.placed {
                            format_spot(row.spot)
                        } else {
                            "Automatic placement".to_owned()
                        };
                        let sub_g = p.layout(sub, FontId::proportional(10.5), t.text3, text_max_w);
                        let clip_p = ui.painter_at(Rect::from_min_max(
                            pos2(text_x, rect.top()),
                            pos2(text_right - 6.0, rect.bottom()),
                        ));
                        clip_p.galley(pos2(text_x, rect.top() + 7.0), title_g, t.text1);
                        clip_p.galley(pos2(text_x, rect.top() + 23.0), sub_g, t.text3);

                        let _ = resp
                            .on_hover_cursor(CursorIcon::Grab)
                            .on_hover_text("Click to edit, or drag onto the viewport floor to place.");

                        // Overlap warning strip if this plane overlaps another.
                        if !row.warning.is_empty() {
                            Frame::NONE
                                .fill(Theme::alpha(t.warning, 24))
                                .inner_margin(Margin { left: 12 + indent as i8, right: 12, top: 4, bottom: 5 })
                                .show(ui, |ui| {
                                    ui.horizontal(|ui| {
                                        ui.spacing_mut().item_spacing.x = 5.0;
                                        icons::icon(ui, Icon::Checks, 12.0, t.warning);
                                        ui.label(RichText::new(&row.warning).size(11.0).color(t.warning));
                                    });
                                });
                        }
                    }
                });
            }

            // 3. Transform editor for the selected plane
            if let Some(ref row) = selected_row {
                let status_lbl = if row.placed { "Placed" } else { "Automatic" };
                section_header(ui, &t, &format!("Transform · {}", row.label), Some(status_lbl));
                inset_group(ui, |ui| {
                    let draft = &mut app.assembly_planes.draft_spot;
                    let x_lim = draft.x.abs().max(40.0).ceil().clamp(40.0, 200.0);
                    let z_lim = draft.z.abs().max(40.0).ceil().clamp(40.0, 200.0);

                    let ev_x = slider_row(
                        ui,
                        &t,
                        ("ap-x", row.item),
                        "X Position",
                        &mut draft.x,
                        -x_lim..=x_lim,
                        1.0,
                        |v| format!("{} studs", fmt_num(v)),
                        parse_number,
                        true,
                    );
                    hairline(ui);
                    let ev_z = slider_row(
                        ui,
                        &t,
                        ("ap-z", row.item),
                        "Z Position",
                        &mut draft.z,
                        -z_lim..=z_lim,
                        1.0,
                        |v| format!("{} studs", fmt_num(v)),
                        parse_number,
                        true,
                    );
                    hairline(ui);
                    let ev_a = slider_row(
                        ui,
                        &t,
                        ("ap-angle", row.item),
                        "Y Rotation",
                        &mut draft.angle,
                        -180.0..=180.0,
                        15.0,
                        |v| format!("{}°", fmt_num(v)),
                        parse_number,
                        true,
                    );

                    let any_changing = matches!(ev_x, SliderEvent::Changing)
                        || matches!(ev_z, SliderEvent::Changing)
                        || matches!(ev_a, SliderEvent::Changing);
                    let any_committed = ev_x.committed().is_some()
                        || ev_z.committed().is_some()
                        || ev_a.committed().is_some();

                    if any_changing {
                        still_dragging = true;
                        if !app.assembly_planes.slider_dragging {
                            app.assembly_planes.slider_start = Some((row.item, row.placed.then_some(row.spot)));
                            commit_spot = Some((row.item, Some(*draft), false, false));
                        } else {
                            commit_spot = Some((row.item, Some(*draft), true, false));
                        }
                    } else if any_committed {
                        let cont = app.assembly_planes.slider_dragging;
                        app.assembly_planes.slider_start = None;
                        commit_spot = Some((row.item, Some(*draft), cont, true));
                    } else if app.assembly_planes.slider_dragging {
                        // Drag cancelled (e.g. Esc): restore starting spot cleanly.
                        if let Some((orig_item, orig_spot)) = app.assembly_planes.slider_start.take() {
                            commit_spot = Some((orig_item, orig_spot, true, true));
                        }
                    }

                    hairline(ui);
                    Frame::NONE.inner_margin(Margin::symmetric(12, 8)).show(ui, |ui| {
                        ui.horizontal(|ui| {
                            ui.spacing_mut().item_spacing.x = 6.0;
                            if !row.placed && accent_button(ui, &t, "Place Here", true).clicked() {
                                commit_spot = Some((row.item, Some(*draft), false, true));
                            }
                            if secondary_button(ui, &t, "Centre", true)
                                .on_hover_text("Put this model's footprint centre on the floor origin, keeping its facing.")
                                .clicked()
                            {
                                centre_row = Some((row.item, if row.placed { row.spot.angle } else { 0.0 }));
                            }
                            if secondary_button(ui, &t, "Remove Plane", row.placed)
                                .on_hover_text("Remove this assembly plane: the model goes back to automatic placement.")
                                .clicked()
                            {
                                commit_spot = Some((row.item, None, false, true));
                            }
                        });
                    });
                });
                if !row.placed {
                    footnote(
                        ui,
                        &t,
                        "Automatic placement. Adjust a field, click Place Here, or drag onto the floor to pin this build spot.",
                    );
                }
            }

            // 4. View & Animation options
            section_header(ui, &t, "View & Animation", None);
            inset_group(ui, |ui| {
                let mut show_at_spot = state.show_model_at_spot;
                if switch_row(ui, &t, "Show models at build spots", &mut show_at_spot, true) {
                    set_options = Some((state.loose_pieces_follow, show_at_spot));
                }
                hairline(ui);
                let mut loose_follow = state.loose_pieces_follow;
                if switch_row(ui, &t, "Loose pieces follow model", &mut loose_follow, true) {
                    set_options = Some((loose_follow, state.show_model_at_spot));
                }
            });
            footnote(
                ui,
                &t,
                "Show models at build spots moves placed models onto their floor pads while editing without changing brick connections. Turning off Loose pieces follow keeps waiting parts at the original floor layout.",
            );
            if !state.focused_is_root {
                footnote(
                    ui,
                    &t,
                    "Submodel editing is local. Main assembly placement applies only to the full set.",
                );
            }
            ui.add_space(12.0);
        });

    app.assembly_planes.slider_dragging = still_dragging;

    if let Some(id) = select_row {
        app.assembly_planes.selected_item = Some(id);
        app.assembly_planes.synced = None;
    }
    if let Some((item, spot, continuing, end_gesture)) = commit_spot {
        if !continuing {
            app.doc.session().end_gesture();
        }
        let c = app.doc.session().set_assembly_spot(item, spot, continuing);
        app.edited(c);
        if end_gesture {
            app.doc.session().end_gesture();
            app.assembly_planes.synced = None;
        }
    }
    if let Some((item, angle)) = centre_row {
        app.doc.session().end_gesture();
        let c = app.doc.session().set_assembly_spot(
            item,
            Some(AssemblySpot {
                x: 0.0,
                z: 0.0,
                angle,
            }),
            false,
        );
        app.edited(c);
        if !state.show_model_at_spot {
            let c2 = app
                .doc
                .session()
                .set_assembly_spot_options(state.loose_pieces_follow, true);
            app.edited(c2);
        }
        app.assembly_planes.synced = None;
    }
    if let Some((loose_follow, show_at_spot)) = set_options {
        let c = app
            .doc
            .session()
            .set_assembly_spot_options(loose_follow, show_at_spot);
        app.edited(c);
        app.assembly_planes.synced = None;
    }
}
