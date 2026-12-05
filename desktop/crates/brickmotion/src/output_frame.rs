//! The output frame: while Export Video or Export Still is open, the viewport looks through the
//! export's camera and the part outside the picture is dimmed. What the frame holds is what the
//! file will show, at the chosen shape.
use std::time::{Duration, Instant};

use bm::export::{
    FilmCamera, FrameShape, MovieCamera, MovieResolution, MovieSource, ViewAngles, movie_size,
    still_size,
};
use egui::{Align2, FontId, Rect, Stroke, StrokeKind, Ui, pos2, vec2};

use crate::chrome::{export_movie, export_still, float_panel, ribbon};
use crate::{BrickMotionApp, theme};

/// Room the Browser and the export panel take beside the frame, and the view bar under it.
const SIDE: f32 = 360.0;
const BAR: f32 = 64.0;
/// Over the frame, for its name.
const MARGIN: f32 = 24.0;
const SETTLE: Duration = Duration::from_millis(250);

#[derive(Clone, Debug, PartialEq)]
struct Shot {
    camera: FilmCamera,
    aspect: f64,
    angles: ViewAngles,
    scene_camera: String,
    generation: u64,
    keyframes: bool,
    /// The plan the shot was framed for (where its pieces wait is in the picture).
    planned: u64,
}

#[derive(Default)]
pub struct OutputFrame {
    shot: Option<Shot>,
    share: f64,
    rect: Option<Rect>,
    label: String,
    /// The camera as the frame was set up, and when the user last moved it off that.
    placed: Option<bm::Camera>,
    seen: Option<bm::Camera>,
    moved_at: Option<Instant>,
}

impl OutputFrame {
    /// Films the whole model again, after the user's own zoom or pan.
    pub fn reframe_row(ui: &mut Ui, t: &theme::Theme, angles: &mut ViewAngles) {
        if angles.framed {
            float_panel::link_row(ui, |ui| {
                if float_panel::link(ui, t, "Fit Model in Frame", t.accent).clicked() {
                    angles.framed = false;
                }
            });
        }
    }

    pub fn rect(&self) -> Option<Rect> {
        self.rect
    }

    /// The view's angles as an export takes them, without the room around the frame.
    pub fn angles(&self, vp: &bm::Viewport) -> ViewAngles {
        self.without_room(bm::export::view_angles(vp.shot_camera()))
    }

    fn without_room(&self, mut a: ViewAngles) -> ViewAngles {
        if self.shot.is_some() && a.present {
            a.fov_deg = 2.0
                * ((a.fov_deg.to_radians() / 2.0).tan() * self.share)
                    .atan()
                    .to_degrees();
        }
        a
    }
}

/// Where the viewport draws while a panel films: under the ribbon, over the timeline and the view
/// bar, so the frame is never behind them.
pub fn clear_area(all: Rect, timeline: f32) -> Rect {
    let top = all.top() + ribbon::SPACE;
    Rect::from_min_max(
        pos2(all.left(), top),
        pos2(all.right(), (all.bottom() - timeline - BAR).max(top + 80.0)),
    )
}

/// The frame of `aspect`, centred in the view, between the panels at its sides.
pub fn frame_rect(view: Rect, aspect: f64) -> Rect {
    frame_rect_beside(view, aspect, SIDE)
}

/// As `frame_rect`, keeping `side` clear on the left and right.
fn frame_rect_beside(view: Rect, aspect: f64, side: f32) -> Rect {
    let h = (view.height() - 2.0 * MARGIN).max(view.height() * 0.4);
    let w = (view.width() - 2.0 * side).max(view.width() * 0.4);
    let h = h.min(w / aspect as f32);
    Rect::from_center_size(view.center(), vec2(h * aspect as f32, h))
}

fn wanted(
    app: &mut BrickMotionApp,
) -> Option<(FilmCamera, FrameShape, (i32, i32), ViewAngles, String)> {
    if app.movie.open {
        // Submodel videos film another model than the one shown.
        if !app.movie.targets.is_empty() {
            return None;
        }
        let c = export_movie::choice(app, &[]);
        let camera = match (c.source, c.camera) {
            (MovieSource::Turntable, _) => FilmCamera::Turntable,
            (_, MovieCamera::Director) => FilmCamera::Director,
            (_, MovieCamera::Track) => FilmCamera::Track,
            (_, MovieCamera::Viewport) => FilmCamera::Angle,
            (_, MovieCamera::Saved) => FilmCamera::Saved,
        };
        let angles = if c.camera == MovieCamera::Viewport {
            c.angles
        } else {
            ViewAngles::default()
        };
        return Some((
            camera,
            c.shape,
            movie_size(c.shape, MovieResolution::Standard),
            angles,
            c.scene_camera_id,
        ));
    }
    if app.still.open {
        let c = export_still::choice(app);
        let mut angles = if c.viewport_angle {
            c.angles
        } else {
            ViewAngles::default()
        };
        angles.orthographic = false; // stills are always in perspective
        return Some((
            FilmCamera::Still,
            c.shape,
            still_size(c.shape, false),
            angles,
            String::new(),
        ));
    }
    None
}

/// Points the view through the export's camera, or puts it back, before the viewport draws.
/// Returns where the viewport draws.
pub fn sync(ui: &Ui, app: &mut BrickMotionApp, all: Rect, timeline: f32) -> Rect {
    let want = if app.has_document { wanted(app) } else { None };
    let Some((camera, shape, (w, h), angles, scene_camera)) = want else {
        if app.output_frame.shot.take().is_some() {
            if let Some(vp) = app.doc.viewport() {
                vp.end_film();
            }
            app.output_frame = OutputFrame::default();
        }
        return all;
    };
    // Studio layout: `all` is already the docked viewport, clear of the ribbon, timeline and panels.
    let docked = app.regions.is_some_and(|r| r.docked());
    let view = if docked {
        Rect::from_min_max(
            all.min,
            pos2(all.right(), (all.bottom() - BAR).max(all.top() + 80.0)),
        )
    } else {
        clear_area(all, timeline)
    };
    let aspect = f64::from(w) / f64::from(h.max(1));
    let rect = frame_rect_beside(view, aspect, if docked { MARGIN } else { SIDE });
    let share = f64::from(rect.height() / view.height().max(1.0));
    let generation = app.doc.session().generation();
    let keyframes = app.transport.clock() == crate::transport::Clock::Keyframes;
    let planned = app.transport.version.unwrap_or(0);
    let shot = Shot {
        camera,
        aspect,
        angles,
        scene_camera,
        generation,
        keyframes,
        planned,
    };
    let held = ui.input(|i| i.pointer.any_down());
    let movable = matches!(
        camera,
        FilmCamera::Angle | FilmCamera::Still | FilmCamera::Turntable
    ) && angles.present;
    let f = &mut app.output_frame;
    // Another shape is framed afresh.
    let reshaped = f
        .shot
        .as_ref()
        .is_some_and(|s| (s.aspect - aspect).abs() > 1e-6);
    let shot = if reshaped {
        Shot {
            angles: ViewAngles {
                framed: false,
                ..angles
            },
            ..shot
        }
    } else {
        shot
    };
    let angles = shot.angles;
    let Some(vp) = app.doc.viewport() else {
        return all;
    };

    // Turning the view picks the shot: once it rests, the export takes it, zoom and pan included.
    // The other cameras decide for themselves, so a fixed one goes back to where it films from.
    let now = vp.shot_camera();
    if f.seen != Some(now) {
        if f.seen.is_some() && f.placed.is_some_and(|p| p != now) {
            f.moved_at = Some(Instant::now());
        }
        f.seen = Some(now);
    }
    let mut again = false;
    let mut taken = None;
    if let Some(at) = f.moved_at {
        if held || at.elapsed() < SETTLE {
            ui.ctx().request_repaint_after(SETTLE);
        } else {
            f.moved_at = None;
            again = !matches!(camera, FilmCamera::Director | FilmCamera::Track);
            if movable && again {
                let a = bm::export::view_angles(now);
                let view = ViewAngles {
                    yaw_deg: a.yaw_deg,
                    pitch_deg: a.pitch_deg,
                    target: a.target,
                    distance: a.distance,
                    ..angles
                };
                taken = Some(ViewAngles {
                    framed: true,
                    ..view
                });
            }
        }
    }
    let shot = match taken {
        Some(angles) => Shot { angles, ..shot },
        None => shot,
    };
    if again || f.shot.as_ref() != Some(&shot) || (f.share - share).abs() > 1e-4 {
        vp.film(camera, aspect, share, shot.angles, &shot.scene_camera);
        let placed = vp.shot_camera();
        let fixed = !matches!(camera, FilmCamera::Director | FilmCamera::Track);
        f.placed = fixed.then_some(placed);
        f.seen = Some(placed);
        f.shot = Some(shot);
        f.share = share;
        ui.ctx().request_repaint();
    }
    f.rect = Some(rect);
    f.label = shape.title().to_owned();
    let kept = if app.movie.open {
        &mut app.movie.angles
    } else {
        &mut app.still.angles
    };
    if let Some(a) = taken {
        *kept = ViewAngles {
            orthographic: kept.orthographic,
            ..a
        };
    } else if reshaped {
        kept.framed = false;
    }
    view
}

/// Dims what the output leaves out and outlines the rest, over the picture and under the chrome.
pub fn paint(ui: &Ui, app: &BrickMotionApp, view: Rect) {
    let Some(r) = app.output_frame.rect else {
        return;
    };
    let p = ui.painter();
    let shade = theme::OUTPUT_SHADE;
    for part in [
        Rect::from_min_max(view.min, pos2(view.right(), r.top())),
        Rect::from_min_max(pos2(view.left(), r.bottom()), view.max),
        Rect::from_min_max(pos2(view.left(), r.top()), pos2(r.left(), r.bottom())),
        Rect::from_min_max(pos2(r.right(), r.top()), pos2(view.right(), r.bottom())),
    ] {
        p.rect_filled(part, 0.0, shade);
    }
    p.rect_stroke(
        r,
        0.0,
        Stroke::new(1.0, theme::OUTPUT_LINE),
        StrokeKind::Outside,
    );
    p.text(
        r.left_top() + vec2(0.0, -6.0),
        Align2::LEFT_BOTTOM,
        &app.output_frame.label,
        FontId::proportional(11.5),
        theme::OUTPUT_LINE,
    );
}
