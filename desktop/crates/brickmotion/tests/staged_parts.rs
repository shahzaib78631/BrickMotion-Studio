// Staged (waiting) parts: gestures move their floor spot, never the built piece, and Build can
// show the 0:00 floor.
use std::time::{Duration, Instant};

use brickmotion::edit::Tool;
use brickmotion::{BrickMotionApp, Workspace, run};
use egui::{Event, Modifiers, PointerButton, Pos2, pos2};
use egui_kittest::Harness;

const HELI: &str = concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../../../samples/helicopter/helicopter.mpd"
);

type H = Harness<'static, BrickMotionApp>;

fn harness() -> H {
    let mut h = Harness::builder()
        .with_size([1440.0, 900.0])
        .build_eframe(|cc| {
            let mut app = BrickMotionApp::new_for_test_cc(cc, Some(HELI.into()));
            app.wait_loaded();
            app.dialogs_off();
            app
        });
    h.run_steps(3);
    h
}

fn settle(h: &mut H) {
    let deadline = Instant::now() + Duration::from_secs(90);
    loop {
        h.step();
        let ver = h.state().session().version();
        let tr = &h.state().transport;
        if tr.ready() && tr.version == Some(ver) && !tr.state.stale {
            break;
        }
        assert!(
            Instant::now() < deadline,
            "plan never became ready (state={:?})",
            tr.state
        );
        std::thread::sleep(Duration::from_millis(10));
    }
    h.run_steps(4);
}

/// Build workspace, showing the staged parts.
fn staged() -> H {
    let mut h = harness();
    assert!(run(h.state_mut(), "view.staged_parts"));
    settle(&mut h);
    h
}

/// The built piece as LDraw: what must not change when only its waiting spot does.
fn seat(h: &H, piece: u32) -> String {
    h.state()
        .session()
        .copy(&[piece])
        .lines()
        .filter(|l| l.starts_with("1 "))
        .collect()
}

fn waiting_point(h: &mut H) -> (Pos2, u32) {
    let rect = h.state().viewport_rect().expect("viewport rect");
    for gy in 1..30 {
        for gx in 1..36 {
            let (x, y) = (
                rect.width() * (gx as f32 / 36.0),
                rect.height() * (gy as f32 / 30.0),
            );
            let at = pos2(rect.left() + x, rect.top() + y);
            // Clear of the floating chrome.
            if y < 140.0 || y > rect.height() - 80.0 || x < 340.0 || x > rect.width() - 360.0 {
                continue;
            }
            let hit = h.state_mut().doc.viewport().and_then(|vp| {
                vp.pick(x as f64, y as f64)
                    .filter(|&p| vp.can_move_waiting_part(p) && vp.can_turn_waiting_part(p))
            });
            if let Some(p) = hit {
                return (at, p);
            }
        }
    }
    panic!("no draggable waiting part on screen");
}

fn drag(h: &mut H, from: Pos2, by: egui::Vec2) {
    h.event(Event::PointerMoved(from));
    h.step();
    h.event(Event::PointerButton {
        pos: from,
        button: PointerButton::Primary,
        pressed: true,
        modifiers: Modifiers::NONE,
    });
    h.step();
    for k in 1..=4 {
        h.event(Event::PointerMoved(from + by * (k as f32 / 4.0)));
        h.step();
    }
    h.event(Event::PointerButton {
        pos: from + by,
        button: PointerButton::Primary,
        pressed: false,
        modifiers: Modifiers::NONE,
    });
    h.run_steps(3);
}

#[test]
fn build_shows_the_staged_parts_and_goes_back() {
    if !bm::metal_available() {
        return;
    }
    let mut h = staged();
    assert_eq!(h.state().workspace, Workspace::Build);
    assert!(
        !h.state().transport.state.at_rest,
        "staged view must show a build frame"
    );
    assert!(h.state().transport.time().abs() < 0.1);
    assert!(run(h.state_mut(), "view.staged_parts"));
    h.run_steps(3);
    assert!(
        h.state().transport.state.at_rest,
        "running it again returns to the built model"
    );
}

#[test]
fn move_tool_drag_moves_the_staged_part_not_the_built_piece() {
    if !bm::metal_available() {
        return;
    }
    let mut h = staged();
    let (at, piece) = waiting_point(&mut h);
    h.state_mut()
        .doc
        .session()
        .select(&[piece], bm::SelectMode::Replace);
    h.state_mut().edit.tool = Tool::Move;
    h.run_steps(3);
    assert_eq!(
        h.state().gizmo_lines(),
        0,
        "the gizmo belongs to the built piece, not the staged one"
    );
    let built = seat(&h, piece);
    drag(&mut h, at, egui::vec2(55.0, 20.0));
    assert_eq!(seat(&h, piece), built, "the built piece must not move");
    let shift = h.state().session().waiting_shift(piece);
    assert!(
        shift.x.abs() + shift.z.abs() > 1.0,
        "the staged part should have moved, shift={shift:?}"
    );
}

#[test]
fn keys_nudge_and_turn_the_staged_part_not_the_built_piece() {
    if !bm::metal_available() {
        return;
    }
    let mut h = staged();
    let (_, piece) = waiting_point(&mut h);
    h.state_mut()
        .doc
        .session()
        .select(&[piece], bm::SelectMode::Replace);
    h.run_steps(2);
    let built = seat(&h, piece);
    assert!(run(h.state_mut(), "edit.nudge_right"));
    settle(&mut h);
    assert_eq!(
        seat(&h, piece),
        built,
        "arrows must not move the built piece"
    );
    let shift = h.state().session().waiting_shift(piece);
    assert!(
        (shift.x.abs() + shift.z.abs() - bm::STUD).abs() < 0.5,
        "one stud, got {shift:?}"
    );
    let depth = h.state().session().undo_depth();
    assert!(run(h.state_mut(), "edit.raise"));
    assert_eq!(
        h.state().session().undo_depth(),
        depth,
        "a staged part stays on the floor"
    );
    assert_eq!(seat(&h, piece), built);
    assert!(run(h.state_mut(), "model.rotate"));
    settle(&mut h);
    assert_eq!(seat(&h, piece), built, "R must not turn the built piece");
    assert_eq!(
        h.state().session().undo_depth(),
        depth + 1,
        "R turns the staged part"
    );
    assert!(
        !h.state().transport.state.at_rest,
        "the staged view survives the replan"
    );
}

/// A part still waiting that cannot be given its own spot is left alone, in the model too.
#[test]
fn dragging_a_part_that_cannot_move_leaves_the_model() {
    if !bm::metal_available() {
        return;
    }
    let mut h = staged();
    let (at, piece) = waiting_point(&mut h);
    // Choose it with a second piece: a pair has no single waiting spot.
    let other = (0..h.state().piece_count() as u32)
        .find(|&p| p != piece)
        .unwrap();
    h.state_mut()
        .doc
        .session()
        .select(&[piece, other], bm::SelectMode::Replace);
    h.state_mut().edit.tool = Tool::Move;
    h.run_steps(3);
    let built = (seat(&h, piece), seat(&h, other));
    assert!(run(h.state_mut(), "edit.nudge_right"));
    h.run_steps(2);
    assert_eq!((seat(&h, piece), seat(&h, other)), built);
    drag(&mut h, at, egui::vec2(55.0, 20.0));
    assert_eq!((seat(&h, piece), seat(&h, other)), built);
}

#[test]
fn dragging_in_a_laid_out_view_leaves_the_model() {
    if !bm::metal_available() {
        return;
    }
    let mut h = harness();
    let (app, mode) = (h.state_mut(), bm::playback::AssemblyPreview::LaidOut);
    let vp = app.doc.viewport().expect("viewport");
    app.transport.arrange(vp, None, mode);
    app.edit.tool = Tool::Move;
    h.run_steps(4);
    let rect = h.state().viewport_rect().expect("viewport rect");
    let vp = h.state_mut().doc.viewport().unwrap();
    let (at, piece) = (6..30)
        .flat_map(|gy| (12..26).map(move |gx| (gx as f32 / 36.0, gy as f32 / 36.0)))
        .find_map(|(fx, fy)| {
            let (x, y) = (rect.width() * fx, rect.height() * fy);
            vp.pick(x as f64, y as f64)
                .map(|p| (pos2(rect.left() + x, rect.top() + y), p))
        })
        .expect("a laid out part on screen");
    let built = seat(&h, piece);
    let depth = h.state().session().undo_depth();
    drag(&mut h, at, egui::vec2(55.0, 20.0));
    assert_eq!(seat(&h, piece), built, "the built piece must not move");
    assert_eq!(h.state().session().undo_depth(), depth);
    assert!(h.state().edit.placement.is_none());
}

fn last_title(h: &H) -> String {
    h.state()
        .notices
        .last()
        .map(|n| n.title().to_owned())
        .unwrap_or_default()
}

#[test]
fn a_refusal_names_the_rule_that_stopped_it() {
    if !bm::metal_available() {
        return;
    }
    let mut h = staged();
    let (_, piece) = waiting_point(&mut h);
    let name = h
        .state()
        .session()
        .part_at(piece)
        .name
        .trim_end_matches(".dat")
        .to_owned();
    h.state_mut()
        .doc
        .session()
        .select(&[piece], bm::SelectMode::Replace);
    assert!(run(h.state_mut(), "edit.raise"));
    assert_eq!(last_title(&h), "Waiting parts stay on the floor");

    let at = |x: f64, z: f64| bm::keys::FlightPose {
        position: bm::Vec3::new(x, 0.0, z),
        rotation: [0.0, 0.0, 0.0, 1.0],
    };
    let c = h
        .state_mut()
        .doc
        .session()
        .use_flight_in_build(piece, &[at(-80.0, -140.0), at(0.0, 0.0)]);
    assert!(c.refused.is_none(), "{:?}", c.refused);
    settle(&mut h);
    h.state_mut()
        .doc
        .session()
        .select(&[piece], bm::SelectMode::Replace);
    let built = seat(&h, piece);
    assert!(run(h.state_mut(), "edit.nudge_right"));
    assert_eq!(last_title(&h), format!("{name} has its own flight path"));
    assert_eq!(seat(&h, piece), built);
}

#[test]
fn first_staged_part_at_flight_start_can_be_moved() {
    if !bm::metal_available() {
        return;
    }
    let mut h = staged();
    // Pick the earliest single-piece flight and seek directly to its exact start frame.
    let mut candidates: Vec<(f64, u32)> = h
        .state()
        .transport
        .flights()
        .iter()
        .filter(|f| f.end > f.start + 1e-6)
        .map(|f| (f.start, f.piece))
        .collect();
    candidates.sort_by(|a, b| a.0.total_cmp(&b.0));
    let (start_sec, first) = candidates
        .into_iter()
        .find(|&(_, p)| {
            h.state_mut()
                .doc
                .viewport()
                .is_some_and(|vp| vp.waiting_block(p) != Some(bm::WaitingBlock::Group))
        })
        .expect("expected at least one single-piece flight");
    {
        let app = h.state_mut();
        let vp = app.doc.viewport().unwrap();
        app.transport.seek(vp, start_sec);
    }
    h.run_steps(2);
    {
        let vp = h.state_mut().doc.viewport().unwrap();
        assert!(
            vp.can_move_waiting_part(first),
            "waiting piece at its exact startFrame must be movable"
        );
        assert_eq!(vp.waiting_block(first), None);
    }
    let built = seat(&h, first);
    h.state_mut()
        .doc
        .session()
        .select(&[first], bm::SelectMode::Replace);
    assert!(run(h.state_mut(), "edit.nudge_right"));
    h.run_steps(2);
    assert_eq!(seat(&h, first), built, "built piece must not move");
    let shift = h.state().session().waiting_shift(first);
    assert!(
        (shift.x.abs() + shift.z.abs() - bm::STUD).abs() < 0.5,
        "expected 1 stud floor shift, got {shift:?}"
    );
}

#[test]
fn transform_panel_edits_waiting_spot_never_the_built_piece() {
    use brickmotion::chrome::transform::{self, Field};
    if !bm::metal_available() {
        return;
    }
    let mut h = staged();
    let (_, piece) = waiting_point(&mut h);
    h.state_mut()
        .doc
        .session()
        .select(&[piece], bm::SelectMode::Replace);
    h.run_steps(2);
    let built = seat(&h, piece);

    // Position X and Z move the waiting spot on the floor without leaving the staged view.
    transform::nudge(h.state_mut(), Field::Position(0), 2.0, false);
    h.run_steps(2);
    assert_eq!(
        seat(&h, piece),
        built,
        "Position X must not move the built piece"
    );
    assert!((h.state().session().waiting_shift(piece).x - 2.0 * bm::STUD).abs() < 0.1);
    assert!(
        !h.state().transport.state.at_rest,
        "must stay in staged view"
    );

    transform::set(h.state_mut(), Field::Position(2), -3.0);
    h.run_steps(2);
    assert_eq!(
        seat(&h, piece),
        built,
        "Position Z must not move the built piece"
    );
    assert!((h.state().session().waiting_shift(piece).z + 3.0 * bm::STUD).abs() < 0.1);

    // Y, tilt, and scale refuse cleanly without touching the built piece.
    let depth = h.state().session().undo_depth();
    transform::nudge(h.state_mut(), Field::Position(1), 1.0, false);
    assert_eq!(last_title(&h), "Waiting parts stay on the floor");
    transform::nudge(h.state_mut(), Field::Rotation(0), 15.0, false);
    assert_eq!(last_title(&h), "Waiting parts stay flat on the floor");
    transform::nudge(h.state_mut(), Field::Scale(0), 0.5, false);
    assert_eq!(last_title(&h), "Waiting parts can't be scaled");
    assert_eq!(h.state().session().undo_depth(), depth);
    assert_eq!(seat(&h, piece), built);

    // Reset puts the waiting part's floor offset back to zero instead of editing built poses.
    transform::reset(h.state_mut());
    h.run_steps(2);
    assert_eq!(seat(&h, piece), built);
    let sh = h.state().session().waiting_shift(piece);
    assert!(
        sh.x.abs() < 0.1 && sh.z.abs() < 0.1,
        "reset must clear waiting shift, got {sh:?}"
    );

    // Multi-piece staged selection refuses all Transform edits without touching the model.
    let other = (0..h.state().piece_count() as u32)
        .find(|&p| p != piece)
        .unwrap();
    h.state_mut()
        .doc
        .session()
        .select(&[piece, other], bm::SelectMode::Replace);
    let built_both = (seat(&h, piece), seat(&h, other));
    let depth = h.state().session().undo_depth();
    transform::set(h.state_mut(), Field::Position(0), 5.0);
    transform::reset(h.state_mut());
    assert_eq!(h.state().session().undo_depth(), depth);
    assert_eq!((seat(&h, piece), seat(&h, other)), built_both);
}

#[test]
fn escape_cancels_waiting_drag_without_saving() {
    if !bm::metal_available() {
        return;
    }
    let mut h = staged();
    let (at, piece) = waiting_point(&mut h);
    let built = seat(&h, piece);
    let depth = h.state().session().undo_depth();

    h.event(Event::PointerMoved(at));
    h.step();
    h.event(Event::PointerButton {
        pos: at,
        button: PointerButton::Primary,
        pressed: true,
        modifiers: Modifiers::NONE,
    });
    h.step();
    let mid = at + egui::vec2(45.0, 15.0);
    h.event(Event::PointerMoved(mid));
    h.step();
    assert!(
        h.state().viewport.is_waiting_drag(),
        "drag should be active mid-drag"
    );
    h.event(Event::Key {
        key: egui::Key::Escape,
        physical_key: None,
        pressed: true,
        repeat: false,
        modifiers: Modifiers::NONE,
    });
    h.step();
    h.event(Event::PointerButton {
        pos: mid,
        button: PointerButton::Primary,
        pressed: false,
        modifiers: Modifiers::NONE,
    });
    h.run_steps(3);

    assert!(!h.state().viewport.is_waiting_drag());
    assert_eq!(
        h.state().session().undo_depth(),
        depth,
        "Esc must cancel waiting drag without pushing undo"
    );
    let sh = h.state().session().waiting_shift(piece);
    assert!(
        sh.x.abs() + sh.z.abs() < 1e-3,
        "Esc must put piece back, got {sh:?}"
    );
    assert_eq!(seat(&h, piece), built);
}
