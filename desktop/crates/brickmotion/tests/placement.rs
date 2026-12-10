// Live part placement: snapping preview, click to commit, Esc cancel, R turn, stale guard, HUD.
use std::time::{Duration, Instant};

use bm::library::PartMatch;
use bm::placement::PlacementState;
use brickmotion::{BrickMotionApp, run};
use egui::{Event, Key, Modifiers, PointerButton, Pos2};
use egui_kittest::Harness;
use egui_kittest::kittest::Queryable;

const HELI: &str = concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../../../samples/helicopter/helicopter.mpd"
);

fn heli_harness() -> Harness<'static, BrickMotionApp> {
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

fn brick_3001() -> PartMatch {
    PartMatch {
        name: "3001.dat".into(),
        description: "Brick 2 x 4".into(),
        category: "Brick".into(),
    }
}

fn key(h: &mut Harness<'static, BrickMotionApp>, key: Key, modifiers: Modifiers) {
    for pressed in [true, false] {
        h.event(Event::Key {
            key,
            physical_key: None,
            pressed,
            repeat: false,
            modifiers,
        });
    }
}

fn click(h: &mut Harness<'static, BrickMotionApp>, pos: Pos2) {
    h.event(Event::PointerMoved(pos));
    for pressed in [true, false] {
        h.event(Event::PointerButton {
            pos,
            button: PointerButton::Primary,
            pressed,
            modifiers: Modifiers::NONE,
        });
    }
}

fn wait_settle(h: &mut Harness<'static, BrickMotionApp>, at: Pos2) -> PlacementState {
    h.event(Event::PointerMoved(at));
    let deadline = Instant::now() + Duration::from_secs(5);
    loop {
        h.step();
        if let Some(p) = &h.state().edit.placement
            && !matches!(
                p.state,
                PlacementState::Inactive | PlacementState::Preparing
            )
        {
            return p.state;
        }
        assert!(Instant::now() < deadline, "placement preview never settled");
        std::thread::sleep(Duration::from_millis(10));
    }
}

#[test]
fn click_places_one_piece() {
    if !bm::metal_available() {
        return;
    }
    let mut h = heli_harness();
    let n = h.state().piece_count();
    let centre = h.state().viewport_rect().unwrap().center();
    h.state_mut().begin_placement(brick_3001());
    let state = wait_settle(&mut h, centre);
    assert!(matches!(
        state,
        PlacementState::Free | PlacementState::Snapped | PlacementState::Blocked
    ));

    // If blocked at the exact centre, step slightly toward empty floor space so it is placeable.
    let target = if state.is_placeable() {
        centre
    } else {
        let off = centre + egui::vec2(180.0, 120.0);
        let s2 = wait_settle(&mut h, off);
        assert!(
            s2.is_placeable(),
            "expected placeable state off-centre, got {s2:?}"
        );
        off
    };

    click(&mut h, target);
    h.run_steps(4);
    assert_eq!(h.state().piece_count(), n + 1);
    assert!(h.state().edit.placement.is_none());
    assert_eq!(
        h.state()
            .history
            .recent_parts()
            .first()
            .map(|p| p.name.as_str()),
        Some("3001.dat")
    );
    assert!(run(h.state_mut(), "edit.undo"));
    assert_eq!(h.state().piece_count(), n);
}

#[test]
fn escape_cancels() {
    if !bm::metal_available() {
        return;
    }
    let mut h = heli_harness();
    let n = h.state().piece_count();
    h.state_mut().begin_placement(brick_3001());
    h.run_steps(2);
    assert!(h.state().edit.placement.is_some());
    key(&mut h, Key::Escape, Modifiers::NONE);
    h.run_steps(2);
    assert!(h.state().edit.placement.is_none());
    assert_eq!(h.state().piece_count(), n);
}

#[test]
fn r_turns_the_preview_not_the_selection() {
    if !bm::metal_available() {
        return;
    }
    let mut h = heli_harness();
    h.state_mut()
        .doc
        .session()
        .select(&[0], bm::SelectMode::Replace);
    let before = h.state().session().copy(&[0]);
    h.state_mut().begin_placement(brick_3001());
    h.run_steps(2);
    key(&mut h, Key::R, Modifiers::NONE);
    h.run_steps(2);
    assert_eq!(h.state().edit.placement.as_ref().unwrap().turns(), 1);
    assert_eq!(
        h.state().session().copy(&[0]),
        before,
        "R during placement must not rotate the selection"
    );
}

#[test]
fn placement_cancels_when_the_model_changes() {
    if !bm::metal_available() {
        return;
    }
    let mut h = heli_harness();
    let n = h.state().piece_count();
    h.state_mut()
        .doc
        .session()
        .select(&[0], bm::SelectMode::Replace);
    let centre = h.state().viewport_rect().unwrap().center();
    h.state_mut().begin_placement(brick_3001());
    let _ = wait_settle(&mut h, centre);

    assert!(run(h.state_mut(), "edit.delete"));
    h.run_steps(2);
    assert!(
        h.state().edit.placement.is_none(),
        "live placement must cancel when model changes"
    );
    click(&mut h, centre);
    h.run_steps(3);
    assert_eq!(
        h.state().piece_count(),
        n - 1,
        "clicking after cancel must not commit a stale pose"
    );
}

#[test]
fn hud_follows_the_state() {
    if !bm::metal_available() {
        return;
    }
    let mut h = heli_harness();
    let centre = h.state().viewport_rect().unwrap().center();
    h.state_mut().begin_placement(brick_3001());
    let _ = wait_settle(&mut h, centre);
    h.run_steps(2);
    let status = h.state().edit.placement.as_ref().unwrap().status_text();
    assert!(h.query_by_label("3001").is_some(), "HUD shows part name");
    assert!(
        h.query_by_label(&status).is_some(),
        "HUD shows current status '{status}'"
    );
}

#[test]
fn new_part_uses_the_chosen_colour() {
    if !bm::metal_available() {
        return;
    }
    let mut h = heli_harness();
    h.state_mut().edit.colour = 4;
    let centre = h.state().viewport_rect().unwrap().center();
    h.state_mut().begin_placement(brick_3001());
    let state = wait_settle(&mut h, centre);
    let target = if state.is_placeable() {
        centre
    } else {
        let off = centre + egui::vec2(180.0, 120.0);
        let _ = wait_settle(&mut h, off);
        off
    };
    click(&mut h, target);
    h.run_steps(4);
    let snap = h.state().session().snapshot();
    assert!(!snap.described.is_empty(), "newly placed piece is selected");
    assert_eq!(snap.described[0].color, 4);
}

#[test]
fn placement_ignores_moves_after_click() {
    if !bm::metal_available() {
        return;
    }
    let mut h = heli_harness();
    let centre = h.state().viewport_rect().unwrap().center();
    h.state_mut().begin_placement(brick_3001());
    wait_settle(&mut h, centre);
    let request = h.state().edit.placement.as_ref().unwrap().request();
    h.state_mut().edit.placement.as_mut().unwrap().accept();
    // The pointer moves on before the commit lands: the clicked pose must stay the one placed.
    h.event(Event::PointerMoved(centre + egui::vec2(160.0, 90.0)));
    h.step();
    if let Some(p) = &h.state().edit.placement {
        assert_eq!(
            p.request(),
            request,
            "a move after the click asked for a new pose"
        );
    }
}

#[test]
fn collision_toggle_updates_live_placement() {
    if !bm::metal_available() {
        return;
    }
    let mut h = heli_harness();
    let centre = h.state().viewport_rect().unwrap().center();
    h.state_mut().begin_placement(brick_3001());
    wait_settle(&mut h, centre);
    assert!(h.state().edit.placement.as_ref().unwrap().collision());
    assert!(run(h.state_mut(), "edit.collision"));
    h.step();
    assert!(!h.state().edit.placement.as_ref().unwrap().collision());
}

/// Copies piece 0, then pastes with the pointer at `at`: the paste hangs on the pointer.
fn paste_at(h: &mut Harness<'static, BrickMotionApp>, at: Pos2) -> (usize, String) {
    let n = h.state().piece_count();
    h.state()
        .doc
        .session()
        .select(&[0], bm::SelectMode::Replace);
    let copied = h.state().doc.session().copy(&[0]);
    assert!(run(h.state_mut(), "edit.copy"));
    h.event(Event::PointerMoved(at));
    h.run_steps(2);
    assert!(run(h.state_mut(), "edit.paste"));
    assert_eq!(
        h.state().piece_count(),
        n + 1,
        "the paste is in the model while it follows"
    );
    assert!(
        h.state()
            .edit
            .placement
            .as_ref()
            .is_some_and(|p| p.is_paste())
    );
    (n, copied)
}

#[test]
fn paste_follows_the_pointer_and_drops_as_one_undo() {
    if !bm::metal_available() {
        return;
    }
    let mut h = heli_harness();
    let rect = h.state().viewport_rect().unwrap();
    let mut target = rect.center() + egui::vec2(220.0, 140.0);
    let (n, copied) = paste_at(&mut h, target);
    if !wait_settle(&mut h, target).is_placeable() {
        target = rect.center() - egui::vec2(220.0, 140.0);
        assert!(
            wait_settle(&mut h, target).is_placeable(),
            "no placeable spot for the paste"
        );
    }
    click(&mut h, target);
    let deadline = Instant::now() + Duration::from_secs(5);
    while h.state().edit.placement.is_some() {
        assert!(Instant::now() < deadline, "the paste never dropped");
        h.step();
        std::thread::sleep(Duration::from_millis(10));
    }
    assert_eq!(h.state().piece_count(), n + 1);
    let pasted = h.state().doc.session().selection();
    assert_eq!(pasted.len(), 1);
    let dropped = h.state().doc.session().copy(&pasted);
    assert_ne!(
        dropped, copied,
        "the paste landed where it was copied, not at the pointer"
    );
    assert!(run(h.state_mut(), "edit.undo"));
    assert_eq!(
        h.state().piece_count(),
        n,
        "paste and drop are one undo step"
    );
}

#[test]
fn esc_takes_a_following_paste_back_out() {
    if !bm::metal_available() {
        return;
    }
    let mut h = heli_harness();
    let at = h.state().viewport_rect().unwrap().center() + egui::vec2(220.0, 140.0);
    let (n, _) = paste_at(&mut h, at);
    wait_settle(&mut h, at);
    key(&mut h, Key::Escape, Modifiers::NONE);
    h.run_steps(3);
    assert!(h.state().edit.placement.is_none());
    assert_eq!(h.state().piece_count(), n);
}
