// The Pauses lane: choosing several pauses, editing them as one, and the switch that takes them all out.
use std::time::{Duration, Instant};

use brickmotion::{BrickMotionApp, Workspace, run};
use egui::{Key, Modifiers, Pos2};
use egui_kittest::Harness;
use egui_kittest::kittest::Queryable;

const HELI: &str = concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../../../samples/helicopter/helicopter.mpd"
);

type App = Harness<'static, BrickMotionApp>;

fn harness() -> App {
    let mut h = Harness::builder()
        .with_size([1440.0, 900.0])
        .build_eframe(|cc| {
            let mut app = BrickMotionApp::new_for_test_cc(cc, Some(HELI.into()));
            app.wait_loaded();
            app.dialogs_off();
            app.set_workspace(Workspace::Animate);
            app
        });
    plan_ready(&mut h);
    h.run_steps(3);
    assert!(h.state().session().steps().len() >= 4);
    h
}

fn plan_ready(h: &mut App) {
    let deadline = Instant::now() + Duration::from_secs(60);
    loop {
        h.step();
        let ver = h.state().session().version();
        let tr = &h.state().transport;
        if tr.ready() && tr.version == Some(ver) && !tr.state.stale {
            break;
        }
        assert!(Instant::now() < deadline, "plan never became ready");
        std::thread::sleep(Duration::from_millis(10));
    }
    h.run_steps(2);
}

fn button(h: &mut App, pos: Pos2, pressed: bool, modifiers: Modifiers) {
    h.event_modifiers(
        egui::Event::PointerButton {
            pos,
            button: egui::PointerButton::Primary,
            pressed,
            modifiers,
        },
        modifiers,
    );
    h.step();
}

fn click(h: &mut App, pos: Pos2, modifiers: Modifiers) {
    h.event(egui::Event::PointerMoved(pos));
    h.step();
    button(h, pos, true, modifiers);
    button(h, pos, false, modifiers);
    h.step();
}

fn drag(h: &mut App, from: Pos2, to: Pos2) {
    h.event(egui::Event::PointerMoved(from));
    h.step();
    button(h, from, true, Modifiers::NONE);
    for i in 1..=8 {
        h.event(egui::Event::PointerMoved(
            from + (to - from) * (i as f32 / 8.0),
        ));
        h.step();
    }
    button(h, to, false, Modifiers::NONE);
    h.run_steps(2);
}

fn hold(h: &App, step: usize) -> Pos2 {
    h.get_by_label(&format!("Hold after Step {}", step + 1))
        .rect()
        .center()
}

fn pick(h: &mut App, step: usize, modifiers: Modifiers) {
    let at = hold(h, step);
    click(h, at, modifiers);
}

fn picked(h: &App) -> Vec<usize> {
    h.state().timeline.pauses.picked()
}

fn pause(h: &App, step: usize) -> f64 {
    h.state().session().steps()[step].pause_after
}

fn gap(h: &App, step: usize) -> f64 {
    let lanes = h.state().transport.lanes.as_ref().unwrap();
    let run = lanes.runs.iter().rfind(|r| r.step == step as i32).unwrap();
    run.next - run.end
}

/// Nothing waits longer than the gap between any two parts.
fn assert_no_pause(h: &App) {
    // Every flight, those inside submodels too.
    let mut flights: Vec<(f64, f64)> = h
        .state()
        .transport
        .flights()
        .iter()
        .map(|f| (f.start, f.end))
        .collect();
    // A finished submodel's own move into the model is a flight too.
    let lanes = h.state().transport.lanes.clone().unwrap();
    flights.extend(
        lanes
            .submodels
            .iter()
            .filter(|s| s.scheduled)
            .filter_map(|s| Some((s.attach?, s.end))),
    );
    flights.sort_by(|a, b| a.0.total_cmp(&b.0));
    let mut busy_until = flights[0].1;
    for &(start, end) in &flights {
        assert!(start - busy_until < 0.12, "{busy_until} -> {start}");
        busy_until = busy_until.max(end);
    }
}

fn depth(h: &App) -> usize {
    h.state().session().undo_depth()
}

#[test]
fn a_range_is_deleted_as_one_edit_and_can_be_picked_again() {
    if !bm::metal_available() {
        return;
    }
    let mut h = harness();
    let before: Vec<f64> = (0..3).map(|i| gap(&h, i)).collect();
    let d = depth(&h);
    pick(&mut h, 0, Modifiers::NONE);
    pick(&mut h, 2, Modifiers::SHIFT);
    assert_eq!(picked(&h), [0, 1, 2]);
    pick(&mut h, 1, Modifiers::COMMAND);
    assert_eq!(picked(&h), [0, 2]);
    pick(&mut h, 1, Modifiers::COMMAND);
    h.key_press(Key::Backspace);
    h.run_steps(2);
    assert_eq!(depth(&h), d + 1);
    plan_ready(&mut h);
    for i in 0..3 {
        assert!(gap(&h, i) < 0.12, "{} after step {}", gap(&h, i), i + 1);
    }
    // Still chosen, so a second edit goes to the same three; and a pause of none can be clicked.
    assert_eq!(picked(&h), [0, 1, 2]);
    pick(&mut h, 1, Modifiers::NONE);
    assert_eq!(picked(&h), [1]);
    assert!(run(h.state_mut(), "edit.undo"));
    plan_ready(&mut h);
    for (i, b) in before.iter().enumerate() {
        assert!((gap(&h, i) - b).abs() < 1e-6);
    }
}

#[test]
fn dragging_one_gives_every_chosen_pause_its_length() {
    if !bm::metal_available() {
        return;
    }
    let mut h = harness();
    let d = depth(&h);
    pick(&mut h, 0, Modifiers::NONE);
    pick(&mut h, 2, Modifiers::COMMAND);
    let from = hold(&h, 0);
    let px = h.state().timeline.view.logical_width() / h.state().transport.duration();
    drag(&mut h, from, from + egui::vec2(px as f32, 0.0));
    assert_eq!(depth(&h), d + 1);
    let set = pause(&h, 0);
    assert!(set > 0.8, "{set}");
    assert_eq!(pause(&h, 2), set);
    assert_eq!(pause(&h, 1), 0.0);
}

#[test]
fn arrows_change_each_chosen_pause_even_before_the_plan_catches_up() {
    if !bm::metal_available() {
        return;
    }
    let mut h = harness();
    h.state_mut()
        .session()
        .set_step_pauses(&[(0, 1.0), (1, 2.0)]);
    plan_ready(&mut h);
    pick(&mut h, 0, Modifiers::NONE);
    pick(&mut h, 1, Modifiers::SHIFT);
    for _ in 0..3 {
        h.key_press(Key::ArrowRight);
        h.step();
    }
    assert!((pause(&h, 0) - 1.3).abs() < 1e-6, "{}", pause(&h, 0));
    assert!((pause(&h, 1) - 2.3).abs() < 1e-6, "{}", pause(&h, 1));
}

#[test]
fn a_typed_length_goes_to_every_chosen_pause() {
    if !bm::metal_available() {
        return;
    }
    let mut h = harness();
    h.state_mut()
        .session()
        .set_step_pauses(&[(0, 1.0), (1, 2.0)]);
    plan_ready(&mut h);
    pick(&mut h, 0, Modifiers::NONE);
    pick(&mut h, 1, Modifiers::SHIFT);
    let d = depth(&h);
    // Mixed lengths, and the length typed is the one the first already has.
    for typed in ["1.0", "0.7"] {
        let at = h.get_by_label("Length of Selected Pauses").rect().center();
        click(&mut h, at, Modifiers::NONE);
        assert_eq!(picked(&h), [0, 1], "a click in the head keeps the choice");
        h.event(egui::Event::Text(typed.into()));
        h.step();
        h.key_press(Key::Enter);
        h.run_steps(3);
        let want: f64 = typed.parse().unwrap();
        assert!((pause(&h, 0) - want).abs() < 1e-6, "{}", pause(&h, 0));
        assert!((pause(&h, 1) - want).abs() < 1e-6, "{}", pause(&h, 1));
    }
    assert_eq!(depth(&h), d + 2);
}

#[test]
fn a_drag_over_the_lane_and_select_all_choose_pauses() {
    if !bm::metal_available() {
        return;
    }
    let mut h = harness();
    let (a, b) = (hold(&h, 0), hold(&h, 1));
    drag(
        &mut h,
        egui::pos2(a.x - 14.0, a.y),
        egui::pos2(b.x + 1.0, b.y),
    );
    // Steps 3 and 5 are built in part between the two, and pause there.
    assert_eq!(picked(&h), [0, 1, 2, 4]);
    let pieces = h.state().session().selection_len();
    assert!(run(h.state_mut(), "edit.select_all"));
    h.run_steps(2);
    assert_eq!(picked(&h).len(), h.state().session().steps().len());
    assert_eq!(h.state().session().selection_len(), pieces);
    h.key_press(Key::Escape);
    h.run_steps(2);
    assert!(picked(&h).is_empty());
    assert!(run(h.state_mut(), "edit.select_all"));
    assert!(h.state().session().selection_len() > 0);
}

#[test]
fn the_choice_ends_with_a_click_elsewhere_or_moved_steps() {
    if !bm::metal_available() {
        return;
    }
    let mut h = harness();
    pick(&mut h, 0, Modifiers::NONE);
    pick(&mut h, 2, Modifiers::SHIFT);
    let d = depth(&h);
    let view = egui::pos2(760.0, 330.0); // over the model
    click(&mut h, view, Modifiers::NONE);
    assert!(picked(&h).is_empty());
    assert_eq!(depth(&h), d);

    pick(&mut h, 0, Modifiers::NONE);
    assert_eq!(picked(&h), [0]);
    let c = h.state_mut().session().move_step(0, 1);
    assert!(c.refused.is_none());
    h.run_steps(2);
    assert!(picked(&h).is_empty());
}

#[test]
fn the_switch_takes_every_pause_out_and_gives_the_lengths_back() {
    if !bm::metal_available() {
        return;
    }
    let mut h = harness();
    h.state_mut().session().set_step_pauses(&[(0, 1.5)]);
    plan_ready(&mut h);
    let duration = h.state().transport.duration();
    pick(&mut h, 0, Modifiers::NONE);
    let d = depth(&h);
    let at = h.get_by_label("Pauses Between Steps").rect().center();
    click(&mut h, at, Modifiers::NONE);
    assert!(h.state().session().build_settings().pauses_off);
    assert_eq!(depth(&h), d + 1);
    plan_ready(&mut h);
    assert!(picked(&h).is_empty());
    assert_no_pause(&h);
    assert_eq!(pause(&h, 0), 1.5);
    assert!(h.query_by_label("Hold after Step 1").is_none());

    let at = h.get_by_label("Pauses Between Steps").rect().center();
    click(&mut h, at, Modifiers::NONE);
    plan_ready(&mut h);
    assert!((h.state().transport.duration() - duration).abs() < 1e-6);
}

#[test]
fn deleting_every_pause_leaves_none_while_steps_are_interleaved() {
    if !bm::metal_available() {
        return;
    }
    let mut h = harness();
    // The build leaves Step 2 and comes back to it: that pause chooses the step too.
    let within = h
        .get_all_by_label("Pause within Step 2")
        .next()
        .unwrap()
        .rect()
        .center();
    click(&mut h, within, Modifiers::NONE);
    assert_eq!(picked(&h), [1]);
    assert!(run(h.state_mut(), "edit.select_all"));
    let d = depth(&h);
    h.key_press(Key::Delete);
    h.run_steps(2);
    assert_eq!(depth(&h), d + 1);
    plan_ready(&mut h);
    assert_no_pause(&h);
    // Nor does the lane still draw one, where a side build flies into place.
    for step in 1..=h.state().session().steps().len() {
        let label = format!("Pause within Step {step}");
        assert_eq!(h.query_all_by_label(&label).count(), 0, "step {step}");
    }
    // A long pause comes once, at the step's end, not at every return to it.
    h.state_mut().session().set_step_pauses(&[(1, 2.0)]);
    plan_ready(&mut h);
    let lanes = h.state().transport.lanes.clone().unwrap();
    let long = lanes.runs.iter().filter(|r| r.next - r.end > 1.9).count();
    assert_eq!(long, 1);
}

/// Right-clicks a pause and chooses `item` from its menu.
fn choose(h: &mut App, step: usize, item: &str) {
    let at = hold(h, step);
    h.event(egui::Event::PointerMoved(at));
    h.step();
    for pressed in [true, false] {
        h.event(egui::Event::PointerButton {
            pos: at,
            button: egui::PointerButton::Secondary,
            pressed,
            modifiers: Modifiers::NONE,
        });
        h.step();
    }
    h.run_steps(3);
    let row = h.get_by_label(item).rect().center();
    click(h, row, Modifiers::NONE);
    h.run_steps(2);
}

#[test]
fn the_menu_edits_the_pause_under_it_or_the_whole_choice() {
    if !bm::metal_available() {
        return;
    }
    let mut h = harness();
    let automatic: Vec<f64> = (0..3).map(|i| gap(&h, i)).collect();
    let d = depth(&h);
    choose(&mut h, 0, "Delete Pause After");
    assert_eq!(depth(&h), d + 1);
    plan_ready(&mut h);
    assert!(gap(&h, 0) < 0.12);

    h.state_mut()
        .session()
        .set_step_pauses(&[(0, 1.0), (1, 2.0), (2, 3.0)]);
    plan_ready(&mut h);
    pick(&mut h, 0, Modifiers::NONE);
    pick(&mut h, 2, Modifiers::SHIFT);
    let d = depth(&h);
    choose(&mut h, 1, "Automatic Pauses");
    assert_eq!(depth(&h), d + 1);
    plan_ready(&mut h);
    for (i, b) in automatic.iter().enumerate() {
        assert!((gap(&h, i) - b).abs() < 1e-6, "step {}", i + 1);
    }
}
