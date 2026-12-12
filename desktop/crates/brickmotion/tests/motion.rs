// Flight bake on a worker, flight keys from the Parts lane, the flight path overlay and Check Motion.
use std::time::{Duration, Instant};

use brickmotion::transport::Clock;
use brickmotion::{BrickMotionApp, Notice, Workspace, run};
use egui::{Pos2, vec2};
use egui_kittest::Harness;
use egui_kittest::kittest::Queryable;

const HELI: &str = concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../../../samples/helicopter/helicopter.mpd"
);

/// Piece 32 is a loose part (0–31 form a submodel) with a planned flight.
const PIECE: u32 = 32;

/// The helicopter in Animate with a ready Build plan.
fn planned() -> Harness<'static, BrickMotionApp> {
    let mut h = Harness::builder()
        .with_size([1440.0, 900.0])
        .build_eframe(|cc| {
            let mut app = BrickMotionApp::new_for_test_cc(cc, Some(HELI.into()));
            app.wait_loaded();
            app.dialogs_off();
            app
        });
    h.run_steps(3);
    h.state_mut().set_workspace(Workspace::Animate);
    let deadline = Instant::now() + Duration::from_secs(90);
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
    h.run_steps(3);
    h
}

/// The shortest timeline keeps the flight-path dots clear of the view bar above it.
fn path_room(h: &mut Harness<'static, BrickMotionApp>) {
    h.state_mut().timeline.height = 180.0;
    h.run_steps(2);
}

fn select(h: &mut Harness<'static, BrickMotionApp>, pieces: &[u32]) {
    h.state_mut()
        .doc
        .session()
        .select(pieces, bm::SelectMode::Replace);
    h.run_steps(2);
}

fn set_clock(h: &mut Harness<'static, BrickMotionApp>, clock: Clock) {
    let app = h.state_mut();
    let vp = app.doc.viewport().expect("viewport");
    app.transport.set_clock(vp, clock);
    h.run_steps(3);
}

fn wait_idle(h: &mut Harness<'static, BrickMotionApp>) {
    let deadline = Instant::now() + Duration::from_secs(60);
    loop {
        h.step();
        if !h.state().bake.busy() && !h.state().audit.busy() {
            break;
        }
        assert!(Instant::now() < deadline, "the worker never finished");
        std::thread::sleep(Duration::from_millis(10));
    }
    h.run_steps(2);
}

fn baked(h: &Harness<'static, BrickMotionApp>, piece: u32) -> bool {
    h.state()
        .session()
        .key_objects()
        .iter()
        .any(|o| o.piece == piece && !o.submodel && o.baked)
}

fn object_keys(h: &Harness<'static, BrickMotionApp>, piece: u32) -> Vec<bm::keys::Keyframe> {
    h.state()
        .session()
        .key_objects()
        .into_iter()
        .find(|o| o.piece == piece && !o.submodel)
        .map(|o| o.keys)
        .unwrap_or_default()
}

fn bake(h: &mut Harness<'static, BrickMotionApp>, piece: u32) {
    select(h, &[piece]);
    assert!(run(h.state_mut(), "video.bake_flight"));
    wait_idle(h);
    assert!(baked(h, piece), "piece {piece} baked");
}

fn last_warning(h: &Harness<'static, BrickMotionApp>) -> String {
    match h.state().notices().last() {
        Some(Notice::Warning { detail, .. }) => detail.clone(),
        other => panic!("no warning: {other:?}"),
    }
}

fn press(
    h: &mut Harness<'static, BrickMotionApp>,
    pos: Pos2,
    button: egui::PointerButton,
    pressed: bool,
) {
    h.event(egui::Event::PointerButton {
        pos,
        button,
        pressed,
        modifiers: egui::Modifiers::NONE,
    });
    h.step();
}

fn edit_something(h: &mut Harness<'static, BrickMotionApp>) {
    let k = [bm::keys::Keyframe::new(
        bm::keys::KeyChannel::PositionX,
        5,
        1.0,
    )];
    assert!(
        h.state_mut()
            .doc
            .session()
            .set_keys(33, &k, false, false)
            .refused
            .is_none()
    );
}

#[test]
fn bake_selected_flights() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    bake(&mut h, PIECE);
    let note = h.state().flights.note.clone().expect("a bake note");
    assert!(
        note.starts_with("Baked 1 flight into ") && note.ends_with(" editable keys."),
        "{note}"
    );
    assert!(!object_keys(&h, PIECE).is_empty());
}

#[test]
fn rebake_asks_first() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    bake(&mut h, PIECE);
    let before = object_keys(&h, PIECE);
    let depth = h.state().session().undo_depth();
    assert!(run(h.state_mut(), "video.bake_flight"));
    h.run_steps(2);
    assert!(h.state().flights.confirm.is_some(), "a confirm is up");
    assert!(h.query_by_label("Replace Existing Keyframes?").is_some());
    h.get_by_label("Cancel").click();
    h.run_steps(2);
    wait_idle(&mut h);
    assert!(h.state().flights.confirm.is_none());
    assert_eq!(object_keys(&h, PIECE), before);
    assert_eq!(h.state().session().undo_depth(), depth);
}

#[test]
fn bake_result_after_edit_is_dropped() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    select(&mut h, &[PIECE]);
    assert!(run(h.state_mut(), "video.bake_flight"));
    // An edit lands before the worker's result is taken.
    edit_something(&mut h);
    let depth = h.state().session().undo_depth();
    wait_idle(&mut h);
    assert!(!baked(&h, PIECE), "the stale bake was dropped");
    assert_eq!(h.state().session().undo_depth(), depth);
}

#[test]
fn edit_flight_as_keys_opens_keyframes() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    let dur = h.state().transport.duration();
    let clip = h
        .state()
        .timeline
        .parts_lane
        .clips
        .iter()
        .find(|c| c.piece == PIECE)
        .expect("a clip for the piece")
        .clone();
    h.state_mut().timeline.view.zoom_by(32.0, clip.start, dur);
    h.state_mut().timeline.view.reveal(clip.start, dur, true);
    h.run_steps(3);
    let parts = h.state().timeline.last_parts_rect.expect("parts rect");
    let view = h.state().timeline.view;
    let clip = h
        .state()
        .timeline
        .parts_lane
        .clips
        .iter()
        .find(|c| c.piece == PIECE)
        .unwrap()
        .clone();
    let at = clip.rect_in(parts, view.lead_inset, view.offset).center();

    h.event(egui::Event::PointerMoved(at));
    h.step();
    press(&mut h, at, egui::PointerButton::Secondary, true);
    press(&mut h, at, egui::PointerButton::Secondary, false);
    h.run_steps(2);
    h.get_by_label("Edit Flight as Keys").click();
    h.run_steps(2);
    wait_idle(&mut h);

    assert_eq!(h.state().transport.clock(), Clock::Keyframes);
    assert_eq!(h.state().session().selection(), vec![PIECE]);
    let scene = h.state().session().key_scene();
    let want = bm::keys::flight_keys_start(scene, clip.start);
    let fps = f64::from(scene.fps);
    let want = (want * fps).round() / fps;
    assert!(
        (h.state().transport.time() - want).abs() < 1e-6,
        "time {} want {want}",
        h.state().transport.time()
    );
}

#[test]
fn path_point_drag_is_one_undo_step() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    path_room(&mut h);
    path_open(&mut h);
    let dots = h.state().flights.dots.clone();
    assert!(dots.len() >= 2, "path dots {dots:?}");
    let (lo, hi) = (
        dots.iter().map(|d| d.0).min().unwrap(),
        dots.iter().map(|d| d.0).max().unwrap(),
    );
    let &(frame, at) = dots
        .iter()
        .find(|(f, p)| *f != lo && *f != hi && open_view(&h, *p))
        .expect("a middle dot in view");
    let before = object_keys(&h, PIECE);
    let depth = h.state().session().undo_depth();

    h.event(egui::Event::PointerMoved(at));
    h.step();
    press(&mut h, at, egui::PointerButton::Primary, true);
    for i in 1..=6 {
        h.event(egui::Event::PointerMoved(
            at + vec2(30.0 * i as f32 / 6.0, 0.0),
        ));
        h.step();
    }
    press(
        &mut h,
        at + vec2(30.0, 0.0),
        egui::PointerButton::Primary,
        false,
    );
    h.run_steps(2);

    assert_eq!(h.state().session().undo_depth(), depth + 1, "one undo step");
    assert_ne!(
        object_keys(&h, PIECE),
        before,
        "the key at frame {frame} moved"
    );
    assert_eq!(
        h.state().session().selection(),
        vec![PIECE],
        "the selection stays"
    );
}

#[test]
fn motion_check_after_edit_says_changed() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    bake(&mut h, PIECE);
    set_clock(&mut h, Clock::Keyframes);
    select(&mut h, &[PIECE]);
    let node = h.get_by_label("Check Motion");
    node.scroll_to_me();
    h.run_steps(40);
    let at = h.get_by_label("Check Motion").rect().center();
    h.event(egui::Event::PointerMoved(at));
    h.step();
    press(&mut h, at, egui::PointerButton::Primary, true);
    press(&mut h, at, egui::PointerButton::Primary, false);
    assert!(h.state().audit.busy(), "the check started");
    edit_something(&mut h);
    wait_idle(&mut h);
    let check = h.state().flights.check.as_ref().expect("a result");
    assert_eq!(
        check.text,
        "The animation changed while it was being checked."
    );
    assert!(check.warning);
}

#[test]
fn use_edited_flight_in_build() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    // Piece 33 has no baked flight, so it has no route to send.
    brickmotion::flights::use_edited_flight(h.state_mut(), 33);
    h.run_steps(2);
    assert_eq!(
        last_warning(&h),
        "Use two visible poses with movement and no scale change to send this flight to Build."
    );
    assert_eq!(h.state().transport.clock(), Clock::Build);
}

fn path_open(h: &mut Harness<'static, BrickMotionApp>) {
    bake(h, PIECE);
    set_clock(h, Clock::Keyframes);
    select(h, &[PIECE]);
    h.run_steps(2);
    path_in_view(h);
}

/// Brings the whole path into the open part of the view.
fn path_in_view(h: &mut Harness<'static, BrickMotionApp>) {
    use brickmotion::viewport::ViewOp;
    let vp = h.state().viewport.last_rect().unwrap();
    let room = egui::Rect::from_min_max(egui::pos2(340.0, 190.0), egui::pos2(1060.0, 560.0));
    for _ in 0..60 {
        let pts: Vec<Pos2> = h
            .state()
            .flights
            .samples
            .iter()
            .flatten()
            .map(|s| s.1)
            .collect();
        let r = egui::Rect::from_points(&pts);
        let off = room.center() - r.center();
        if room.contains_rect(r) && off.length() < 60.0 {
            return;
        }
        if r.width() > room.width() * 0.9 || r.height() > room.height() * 0.9 {
            let c = vp.center() - vp.min;
            h.state_mut()
                .viewport
                .queue(ViewOp::ZoomToward(0.85, f64::from(c.x), f64::from(c.y)));
        }
        h.state_mut()
            .viewport
            .queue(ViewOp::Pan(f64::from(off.x) * 0.5, f64::from(off.y) * 0.5));
        h.run_steps(2);
    }
    let pts: Vec<Pos2> = h
        .state()
        .flights
        .samples
        .iter()
        .flatten()
        .map(|s| s.1)
        .collect();
    panic!(
        "the path never came into view: {:?}",
        egui::Rect::from_points(&pts)
    );
}

/// Two clicks 20 ms apart (kittest's clock stands still unless set).
fn double_click(h: &mut Harness<'static, BrickMotionApp>, at: Pos2) {
    h.event(egui::Event::PointerMoved(at));
    h.step();
    let mut t = h.ctx.input(|i| i.time);
    for _ in 0..2 {
        for pressed in [true, false] {
            t += 0.02;
            h.input_mut().time = Some(t);
            press(h, at, egui::PointerButton::Primary, pressed);
        }
    }
}

/// A point in the open view, not under a floating panel.
fn open_view(h: &Harness<'static, BrickMotionApp>, p: Pos2) -> bool {
    h.ctx.layer_id_at(p) == Some(egui::LayerId::background())
}

fn click(h: &mut Harness<'static, BrickMotionApp>, at: Pos2) {
    h.event(egui::Event::PointerMoved(at));
    h.step();
    press(h, at, egui::PointerButton::Primary, true);
    press(h, at, egui::PointerButton::Primary, false);
}

#[test]
fn picked_path_point_deletes() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    path_room(&mut h);
    path_open(&mut h);
    let dots = h.state().flights.dots.clone();
    let (lo, hi) = (
        dots.iter().map(|d| d.0).min().unwrap(),
        dots.iter().map(|d| d.0).max().unwrap(),
    );
    let &(frame, at) = dots
        .iter()
        .find(|(f, p)| *f != lo && *f != hi && open_view(&h, *p))
        .expect("a middle dot in view");
    click(&mut h, at);
    h.run_steps(2);
    assert_eq!(h.state().flights.picked(), vec![frame]);
    let depth = h.state().session().undo_depth();
    for pressed in [true, false] {
        h.event(egui::Event::Key {
            key: egui::Key::Backspace,
            physical_key: None,
            pressed,
            repeat: false,
            modifiers: egui::Modifiers::NONE,
        });
    }
    h.run_steps(3);
    assert_eq!(h.state().session().undo_depth(), depth + 1);
    assert_eq!(h.state().flights.dots.len(), dots.len() - 1);
    assert_eq!(
        h.state().session().selection(),
        vec![PIECE],
        "the selection stays"
    );
}

#[test]
fn double_click_line_adds_point() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    path_room(&mut h);
    path_open(&mut h);
    // Every flight frame is keyed, so the line already has a key here: it becomes a point, and the
    // flight itself does not change.
    let dots = h.state().flights.dots.clone();
    let (lo, hi) = (
        dots.iter().map(|d| d.0).min().unwrap(),
        dots.iter().map(|d| d.0).max().unwrap(),
    );
    let &(frame, at) = h
        .state()
        .flights
        .samples
        .iter()
        .flatten()
        .find(|(f, p)| {
            *f > lo && *f < hi && open_view(&h, *p) && dots.iter().all(|d| d.1.distance(*p) > 12.0)
        })
        .expect("a stretch of line clear of the dots");
    let depth = h.state().session().undo_depth();
    double_click(&mut h, at);
    h.run_steps(3);
    assert_eq!(h.state().session().undo_depth(), depth);
    assert_eq!(h.state().flights.dots.len(), dots.len() + 1);
    let picked = h.state().flights.picked();
    assert!(
        picked.len() == 1 && (picked[0] - frame).abs() <= 1,
        "{picked:?} near {frame}"
    );
    assert_eq!(
        h.state().session().selection(),
        vec![PIECE],
        "the selection stays"
    );
}

/// Adds points along the open line until `n` dots can be clicked; returns them in frame order.
fn open_dots(h: &mut Harness<'static, BrickMotionApp>, n: usize) -> Vec<(i32, Pos2)> {
    for _ in 0..12 {
        let dots = h.state().flights.dots.clone();
        let hi = dots.iter().map(|d| d.0).max().unwrap();
        let ready: Vec<_> = dots
            .iter()
            .copied()
            .filter(|(f, p)| *f != hi && open_view(h, *p))
            .collect();
        if ready.len() >= n {
            return ready;
        }
        let lo = dots.iter().map(|d| d.0).min().unwrap();
        let at = h
            .state()
            .flights
            .samples
            .iter()
            .flatten()
            .find(|(f, p)| {
                *f > lo
                    && *f < hi
                    && open_view(h, *p)
                    && dots.iter().all(|d| d.1.distance(*p) > 20.0)
            })
            .expect("room for a point")
            .1;
        double_click(h, at);
        h.run_steps(3);
    }
    panic!("not enough dots in view");
}

fn click_with(h: &mut Harness<'static, BrickMotionApp>, at: Pos2, modifiers: egui::Modifiers) {
    h.event(egui::Event::PointerMoved(at));
    h.event_modifiers(egui::Event::PointerMoved(at), modifiers);
    h.step();
    for pressed in [true, false] {
        h.event(egui::Event::PointerButton {
            pos: at,
            button: egui::PointerButton::Primary,
            pressed,
            modifiers,
        });
        h.step();
    }
    h.event_modifiers(egui::Event::PointerMoved(at), egui::Modifiers::NONE);
    h.step();
}

fn drag(h: &mut Harness<'static, BrickMotionApp>, a: Pos2, b: Pos2) {
    h.event(egui::Event::PointerMoved(a));
    h.step();
    press(h, a, egui::PointerButton::Primary, true);
    for i in 1..=4 {
        h.event(egui::Event::PointerMoved(a + (b - a) * (i as f32 / 4.0)));
        h.step();
    }
    press(h, b, egui::PointerButton::Primary, false);
    h.run_steps(3);
}

fn position(h: &Harness<'static, BrickMotionApp>, frame: i32) -> [f64; 3] {
    use bm::keys::KeyChannel as C;
    [C::PositionX, C::PositionY, C::PositionZ].map(|c| {
        h.state()
            .session()
            .key_value(PIECE, c, f64::from(frame), false)
    })
}

fn moved(a: [f64; 3], b: [f64; 3]) -> f64 {
    (0..3).map(|i| (a[i] - b[i]).powi(2)).sum::<f64>().sqrt()
}

fn path_harness() -> Harness<'static, BrickMotionApp> {
    let mut h = planned();
    path_room(&mut h);
    path_open(&mut h);
    h
}

#[test]
fn a_dense_flight_shows_few_points() {
    if !bm::metal_available() {
        return;
    }
    let mut h = path_harness();
    let i = brickmotion::flight_path::info(h.state_mut()).expect("an open path");
    let keyed = object_keys(&h, PIECE)
        .iter()
        .filter(|k| k.channel == bm::keys::KeyChannel::PositionX)
        .count();
    println!("{} points over {keyed} keys", i.points);
    assert!(
        i.points >= 3 && i.points * 2 < keyed,
        "{} points over {keyed} keys",
        i.points
    );
}

#[test]
fn several_points_move_together_in_one_step() {
    if !bm::metal_available() {
        return;
    }
    let mut h = path_harness();
    let d = open_dots(&mut h, 2);
    let (a, b) = (d[d.len() - 2], d[d.len() - 1]);
    click(&mut h, a.1);
    click_with(&mut h, b.1, egui::Modifiers::SHIFT);
    assert_eq!(h.state().flights.picked(), vec![a.0, b.0]);
    let depth = h.state().session().undo_depth();
    let last = object_keys(&h, PIECE)
        .iter()
        .map(|k| k.frame)
        .max()
        .unwrap();
    let before = [position(&h, a.0), position(&h, b.0), position(&h, last)];
    drag(&mut h, b.1, b.1 + vec2(30.0, 25.0));
    let after = [position(&h, a.0), position(&h, b.0), position(&h, last)];
    assert_eq!(h.state().session().undo_depth(), depth + 1);
    assert!(moved(before[0], after[0]) > 0.1);
    for i in 0..3 {
        let (x, y) = (after[0][i] - before[0][i], after[1][i] - before[1][i]);
        assert!((x - y).abs() < 1e-3, "both moved alike");
    }
    assert_eq!(before[2], after[2], "the seat stays");
    // A drag keeps the pick, and a plain click on one of several picks just that one.
    assert_eq!(h.state().flights.picked(), vec![a.0, b.0]);
    let at = h
        .state()
        .flights
        .dots
        .iter()
        .find(|d| d.0 == a.0)
        .unwrap()
        .1;
    click(&mut h, at);
    assert_eq!(h.state().flights.picked(), vec![a.0]);
    assert!(run(h.state_mut(), "edit.undo"));
    h.run_steps(3);
    assert!(moved(before[0], position(&h, a.0)) < 1e-6);
}

#[test]
fn shift_click_takes_a_point_back_out() {
    if !bm::metal_available() {
        return;
    }
    let mut h = path_harness();
    let d = open_dots(&mut h, 2);
    click(&mut h, d[0].1);
    click_with(&mut h, d[1].1, egui::Modifiers::SHIFT);
    click_with(&mut h, d[0].1, egui::Modifiers::SHIFT);
    assert_eq!(h.state().flights.picked(), vec![d[1].0]);
    h.key_press(egui::Key::Escape);
    h.run_steps(2);
    assert!(h.state().flights.picked().is_empty());
    assert_eq!(
        h.state().session().selection(),
        vec![PIECE],
        "Esc leaves the part selected"
    );
}

#[test]
fn a_box_picks_points() {
    if !bm::metal_available() {
        return;
    }
    let mut h = path_harness();
    let d = open_dots(&mut h, 2);
    let r = egui::Rect::from_two_pos(d[0].1, d[1].1).expand(14.0);
    let corners = [
        (r.left_top(), r.right_bottom()),
        (r.right_bottom(), r.left_top()),
        (r.left_bottom(), r.right_top()),
        (r.right_top(), r.left_bottom()),
    ];
    let vp = h.state().viewport.last_rect().unwrap();
    let (a, b) = *corners
        .iter()
        .find(|(a, _)| {
            let empty = h
                .state_mut()
                .doc
                .viewport()
                .unwrap()
                .pick(f64::from(a.x - vp.left()), f64::from(a.y - vp.top()))
                .is_none();
            empty && open_view(&h, *a)
        })
        .expect("a corner on empty space");
    drag(&mut h, a, b);
    let picked = h.state().flights.picked();
    assert!(
        picked.contains(&d[0].0) && picked.contains(&d[1].0),
        "{picked:?}"
    );
    assert_eq!(h.state().session().selection(), vec![PIECE]);
}

#[test]
fn shape_tools_are_one_step_each_and_keep_the_seat() {
    if !bm::metal_available() {
        return;
    }
    use brickmotion::flight_path as path;
    use brickmotion::flight_points::Speed;
    let mut h = path_harness();
    // A bake leaves out keys that change nothing, so compare the frames and not the key count.
    let frames_of = |h: &Harness<'static, BrickMotionApp>| {
        object_keys(h, PIECE)
            .iter()
            .map(|k| k.frame)
            .collect::<std::collections::BTreeSet<_>>()
    };
    let frames = frames_of(&h);
    let (first, last) = (*frames.iter().min().unwrap(), *frames.iter().max().unwrap());
    let ends = [position(&h, first), position(&h, last)];
    let tools: [(&str, fn(&mut BrickMotionApp)); 4] = [
        ("even", |a| path::retime(a, Speed::Even)),
        ("ease", |a| path::retime(a, Speed::Ease)),
        ("soften", path::soften),
        ("straighten", path::straighten),
    ];
    for (name, tool) in tools {
        path::select_all(h.state_mut());
        let depth = h.state().session().undo_depth();
        tool(h.state_mut());
        assert_eq!(h.state().session().undo_depth(), depth + 1, "{name}");
        h.run_steps(2);
        assert!(
            moved(ends[0], position(&h, first)) < 1e-4 && moved(ends[1], position(&h, last)) < 1e-4,
            "{name} keeps the ends"
        );
        if name == "soften" {
            // Straights are filled in so they can bend; no key goes.
            assert!(frames_of(&h).is_superset(&frames));
        } else {
            assert_eq!(frames_of(&h), frames, "{name} keeps the frames");
        }
        assert!(run(h.state_mut(), "edit.undo"));
        h.run_steps(2);
    }
}

#[test]
fn even_speed_still_flies_in_build() {
    if !bm::metal_available() {
        return;
    }
    let mut h = path_harness();
    brickmotion::flight_path::retime(h.state_mut(), brickmotion::flight_points::Speed::Even);
    h.run_steps(2);
    brickmotion::flights::use_edited_flight(h.state_mut(), PIECE);
    h.run_steps(2);
    assert_eq!(h.state().transport.clock(), Clock::Build);
}

#[test]
fn the_panel_moves_the_pick_by_numbers() {
    if !bm::metal_available() {
        return;
    }
    let mut h = path_harness();
    let d = open_dots(&mut h, 2);
    click(&mut h, d[1].1);
    h.run_steps(2);
    assert!(h.query_by_label("Point X").is_some() && h.query_by_label("Select All").is_some());
    let before = position(&h, d[1].0);
    brickmotion::flight_path::nudge(h.state_mut(), bm::Vec3::new(2.0, 0.0, 0.0));
    h.run_steps(2);
    let after = position(&h, d[1].0);
    assert!((after[0] - before[0] - 2.0).abs() < 1e-4 && (after[1] - before[1]).abs() < 1e-4);
}

#[test]
fn an_arrow_moves_along_its_axis_only() {
    if !bm::metal_available() {
        return;
    }
    let mut h = path_harness();
    let d = open_dots(&mut h, 2);
    click(&mut h, d[1].1);
    h.run_steps(2);
    let rect = h.state().viewport.last_rect().unwrap();
    let k = {
        let (p, frame) = (
            h.state_mut()
                .doc
                .viewport()
                .unwrap()
                .flight_path(PIECE)
                .unwrap(),
            d[1].0,
        );
        p.keys.iter().find(|k| k.frame == frame).unwrap().at
    };
    let cam = h.state_mut().doc.viewport().unwrap().camera();
    let view = bm::Vec2::new(f64::from(rect.width()), f64::from(rect.height()));
    let shape = bm::gizmo::GizmoShape::new(
        &cam,
        view,
        k,
        bm::Mat3::IDENTITY,
        bm::gizmo::GizmoKind::Move,
    );
    let (a, b, _) = *shape
        .lines
        .iter()
        .find(|l| l.2 == bm::gizmo::Handle::Y)
        .unwrap();
    let on = |t: f64| {
        egui::pos2(
            rect.left() + (a.x + (b.x - a.x) * t) as f32,
            rect.top() + (a.y + (b.y - a.y) * t) as f32,
        )
    };
    let before = position(&h, d[1].0);
    drag(&mut h, on(0.85), on(1.6));
    let after = position(&h, d[1].0);
    assert!((after[1] - before[1]).abs() > 0.1, "moved up or down");
    assert!(
        (after[0] - before[0]).abs() < 1e-3 && (after[2] - before[2]).abs() < 1e-3,
        "and nowhere else"
    );
}

#[test]
fn check_motion_reports_and_shows_contacts() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    path_open(&mut h);
    brickmotion::flights::check_motion(h.state_mut());
    wait_idle(&mut h);
    let check = h.state().flights.check.clone().expect("a result");
    assert!(
        check.text.starts_with("No crossings found in ") || check.text.contains(" across "),
        "{}",
        check.text
    );
    assert!(check.text.ends_with('.'));
    if let Some(c) = check.contacts.first() {
        brickmotion::flights::show_contact(h.state_mut(), c);
        h.run_steps(2);
        let mut sel = h.state().session().selection();
        sel.sort_unstable();
        let mut want = vec![c.a, c.b];
        want.sort_unstable();
        assert_eq!(sel, want);
        let scene = h.state().session().key_scene();
        assert_eq!(h.state().transport.key_frame(&scene), c.first_frame);
    }
}

// ---- Task 11: Build Motion panel ----

use bm::motion::{MotionFields, MotionScope, effective_motion, flight_phases};
use brickmotion::chrome::motion_panel::{self, MotionTarget};
use egui_kittest::kittest::NodeT;

/// The helicopter in Animate, no plan needed.
fn animate() -> Harness<'static, BrickMotionApp> {
    let mut h = Harness::builder()
        .with_size([1440.0, 900.0])
        .build_eframe(|cc| {
            let mut app = BrickMotionApp::new_for_test_cc(cc, Some(HELI.into()));
            app.wait_loaded();
            app.dialogs_off();
            app.prefs.auto_plan = false;
            app
        });
    h.run_steps(3);
    h.state_mut().set_workspace(Workspace::Animate);
    h.run_steps(2);
    h
}

fn open_motion(h: &mut Harness<'static, BrickMotionApp>, scope: MotionScope, pieces: &[u32]) {
    motion_panel::open(
        h.state_mut(),
        MotionTarget {
            scope,
            step: 0,
            pieces: pieces.to_vec(),
        },
    );
    h.run_steps(3);
}

fn own(h: &Harness<'static, BrickMotionApp>, scope: MotionScope, pieces: &[u32]) -> MotionFields {
    h.state().session().motion_fields(scope, 0, pieces)
}

/// Scrolls a panel widget into view and returns its centre.
fn reveal(
    h: &mut Harness<'static, BrickMotionApp>,
    role: egui::accesskit::Role,
    label: &str,
) -> egui::Rect {
    h.get_by_role_and_label(role, label).scroll_to_me();
    h.run_steps(40);
    h.get_by_role_and_label(role, label).rect()
}

fn tap(h: &mut Harness<'static, BrickMotionApp>, at: Pos2) {
    click(h, at);
    h.run_steps(2);
}

#[test]
fn motion_slider_commits_once() {
    if !bm::metal_available() {
        return;
    }
    let mut h = animate();
    open_motion(&mut h, MotionScope::Project, &[]);
    let r = reveal(&mut h, egui::accesskit::Role::Slider, "Duration");
    let commits = h.state().motion.commits;
    let depth = h.state().session().undo_depth();
    let from = egui::pos2(r.left() + 10.0, r.center().y);
    h.event(egui::Event::PointerMoved(from));
    h.step();
    press(&mut h, from, egui::PointerButton::Primary, true);
    for i in 1..=10 {
        h.event(egui::Event::PointerMoved(
            from + vec2(r.width() * 0.6 * i as f32 / 10.0, 0.0),
        ));
        h.step();
    }
    assert_eq!(
        h.state().motion.commits,
        commits,
        "nothing commits while dragging"
    );
    let mid_shown = h
        .get_by_role_and_label(egui::accesskit::Role::Button, "Duration value")
        .accesskit_node()
        .value()
        .expect("Duration value readout present mid-drag");
    assert!(
        !mid_shown.starts_with("Inherit"),
        "active drag shows live value without Inherit prefix: {mid_shown}"
    );
    let mid_val: f64 = mid_shown
        .trim_end_matches('×')
        .parse()
        .expect("numeric duration readout");
    assert!(
        mid_val > 1.0,
        "Duration value must update live while dragging (still {mid_shown})"
    );
    press(
        &mut h,
        from + vec2(r.width() * 0.6, 0.0),
        egui::PointerButton::Primary,
        false,
    );
    h.run_steps(2);
    assert_eq!(
        h.state().motion.commits,
        commits + 1,
        "one set_motion_fields call"
    );
    assert_eq!(h.state().session().undo_depth(), depth + 1, "one undo step");
    assert!(own(&h, MotionScope::Project, &[]).time > 1.0);
}

#[test]
fn inherited_values_show() {
    if !bm::metal_available() {
        return;
    }
    let mut h = animate();
    let project = MotionFields {
        landing: 0.4,
        ..MotionFields::default()
    };
    assert!(
        h.state_mut()
            .doc
            .session()
            .set_motion_fields(MotionScope::Project, 0, &[], project)
            .refused
            .is_none()
    );
    open_motion(&mut h, MotionScope::Parts, &[PIECE]);
    reveal(&mut h, egui::accesskit::Role::Button, "Landing value");
    let shown = h
        .get_by_role_and_label(egui::accesskit::Role::Button, "Landing value")
        .accesskit_node()
        .value();
    assert_eq!(shown.as_deref(), Some("Inherit · 40%"));
    assert_eq!(
        own(&h, MotionScope::Parts, &[PIECE]).landing,
        -1.0,
        "its own field stays unset"
    );
}

#[test]
fn reset_to_inherited() {
    if !bm::metal_available() {
        return;
    }
    let mut h = animate();
    let parts = MotionFields {
        landing: 0.3,
        ..MotionFields::default()
    };
    assert!(
        h.state_mut()
            .doc
            .session()
            .set_motion_fields(MotionScope::Parts, 0, &[PIECE], parts)
            .refused
            .is_none()
    );
    open_motion(&mut h, MotionScope::Parts, &[PIECE]);
    let shown = h
        .get_by_role_and_label(egui::accesskit::Role::Button, "Landing value")
        .accesskit_node()
        .value();
    assert_eq!(shown.as_deref(), Some("30%"));
    let depth = h.state().session().undo_depth();
    let r = reveal(&mut h, egui::accesskit::Role::Button, "Reset landing");
    tap(&mut h, r.center());
    assert_eq!(own(&h, MotionScope::Parts, &[PIECE]).landing, -1.0);
    assert_eq!(h.state().session().undo_depth(), depth + 1);
}

#[test]
fn flight_timing_bar_matches_phases() {
    if !bm::metal_available() {
        return;
    }
    let mut h = animate();
    let project = MotionFields {
        time: 1.0,
        landing: 0.3,
        hover: 0.2,
        ease: 0,
    };
    assert!(
        h.state_mut()
            .doc
            .session()
            .set_motion_fields(MotionScope::Project, 0, &[], project)
            .refused
            .is_none()
    );
    open_motion(&mut h, MotionScope::Project, &[]);
    let p = flight_phases(effective_motion(
        h.state().session(),
        MotionScope::Project,
        0,
        project,
    ));
    let pct = |v: f64| format!("{}%", (v * 100.0).round() as i64);
    let want = format!(
        "Travel {}, hover {}, landing {}",
        pct(p.travel),
        pct(p.hover),
        pct(p.landing)
    );
    assert_eq!(want, "Travel 50%, hover 20%, landing 30%");
    let shown = h.get_by_label("Flight timing").accesskit_node().value();
    assert_eq!(shown.as_deref(), Some(want.as_str()));
}

#[test]
fn preset_sets_all_fields() {
    if !bm::metal_available() {
        return;
    }
    let mut h = animate();
    open_motion(&mut h, MotionScope::Project, &[]);
    let depth = h.state().session().undo_depth();
    let r = reveal(&mut h, egui::accesskit::Role::Button, "Precise Seating");
    tap(&mut h, r.center());
    assert_eq!(
        own(&h, MotionScope::Project, &[]),
        MotionFields {
            time: 1.4,
            landing: 0.45,
            hover: 0.12,
            ease: 2
        }
    );
    assert_eq!(h.state().session().undo_depth(), depth + 1, "one undo step");
    let r = reveal(&mut h, egui::accesskit::Role::Button, "Reset All");
    tap(&mut h, r.center());
    assert_eq!(own(&h, MotionScope::Project, &[]), MotionFields::default());
}

#[test]
fn clip_menu_opens_part_motion() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    let dur = h.state().transport.duration();
    let clip = h
        .state()
        .timeline
        .parts_lane
        .clips
        .iter()
        .find(|c| c.piece == PIECE)
        .expect("a clip")
        .clone();
    h.state_mut().timeline.view.zoom_by(32.0, clip.start, dur);
    h.state_mut().timeline.view.reveal(clip.start, dur, true);
    h.run_steps(3);
    let parts = h.state().timeline.last_parts_rect.expect("parts rect");
    let view = h.state().timeline.view;
    let clip = h
        .state()
        .timeline
        .parts_lane
        .clips
        .iter()
        .find(|c| c.piece == PIECE)
        .unwrap()
        .clone();
    let at = clip.rect_in(parts, view.lead_inset, view.offset).center();
    h.event(egui::Event::PointerMoved(at));
    h.step();
    press(&mut h, at, egui::PointerButton::Secondary, true);
    press(&mut h, at, egui::PointerButton::Secondary, false);
    h.run_steps(2);
    h.get_by_label("Motion…").click();
    h.run_steps(3);
    let target = h.state().motion.target.clone().expect("the panel opened");
    assert_eq!(target.scope, MotionScope::Parts);
    assert_eq!(target.pieces, vec![PIECE]);
    assert_eq!(target.step, clip.step as usize);
    assert!(h.query_by_label("Build Motion panel").is_some());
}

#[test]
fn step_menu_opens_step_motion() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    let at = h
        .query_all_by_label("Step 2")
        .next()
        .expect("Step 2 run")
        .rect()
        .center();
    h.event(egui::Event::PointerMoved(at));
    h.step();
    press(&mut h, at, egui::PointerButton::Secondary, true);
    press(&mut h, at, egui::PointerButton::Secondary, false);
    h.run_steps(2);
    h.get_by_label("Step Motion…").click();
    h.run_steps(3);
    let target = h.state().motion.target.clone().expect("the panel opened");
    assert_eq!((target.scope, target.step), (MotionScope::Step, 1));
}

// ---- Final review fixes ----

#[test]
fn build_workspace_leaves_the_keyframes_clock() {
    if !bm::metal_available() {
        return;
    }
    let mut h = animate();
    h.state_mut().keys.auto_key = true;
    set_clock(&mut h, Clock::Keyframes);
    assert!(
        h.state().viewport.auto_key.is_some(),
        "Auto Key on in Animate"
    );
    h.state_mut().set_workspace(Workspace::Build);
    h.run_steps(3);
    assert_eq!(h.state().transport.clock(), Clock::Build);
    assert!(
        h.state().viewport.auto_key.is_none(),
        "a drag in Build moves parts and writes no keys"
    );
}

#[test]
fn camera_key_selection_clears_on_clock_switch() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    {
        let app = h.state_mut();
        let vp = app.doc.viewport().expect("viewport");
        app.transport.seek(vp, 2.0);
    }
    h.run_steps(2);
    assert!(run(h.state_mut(), "video.camera_key"));
    h.run_steps(3);
    assert!(
        h.state().camera_selection.is_some(),
        "the new Build key is selected"
    );
    set_clock(&mut h, Clock::Keyframes);
    assert_eq!(
        h.state().camera_selection,
        None,
        "a Build key is not a Keyframes time"
    );
}

#[test]
fn dope_sheet_pick_takes_delete_from_path_point() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    path_room(&mut h);
    path_open(&mut h);
    let dots = h.state().flights.dots.clone();
    let (lo, hi) = (
        dots.iter().map(|d| d.0).min().unwrap(),
        dots.iter().map(|d| d.0).max().unwrap(),
    );
    let &(frame, at) = dots
        .iter()
        .find(|(f, p)| *f != lo && *f != hi && open_view(&h, *p))
        .expect("a middle dot in view");
    click(&mut h, at);
    h.run_steps(2);
    assert_eq!(h.state().flights.picked(), vec![frame]);
    // Now pick a different key in the dope sheet (baked keys sit a frame apart, so aim well clear).
    let target = dots
        .iter()
        .map(|d| d.0)
        .filter(|f| (*f - frame).abs() > 3)
        .find_map(|f| {
            h.query_by_label(&format!("Position X key at frame {f}"))
                .map(|n| n.rect().center())
        })
        .expect("a dope-sheet key on screen");
    click(&mut h, target);
    h.run_steps(2);
    let picks: Vec<_> = h.state().keys.picks.iter().copied().collect();
    assert_eq!(picks.len(), 1, "one dope-sheet key picked: {picks:?}");
    let other = picks[0];
    assert_ne!(other.1, frame);
    let dots_before = h.state().flights.dots.len();
    for pressed in [true, false] {
        h.event(egui::Event::Key {
            key: egui::Key::Backspace,
            physical_key: None,
            pressed,
            repeat: false,
            modifiers: egui::Modifiers::NONE,
        });
    }
    h.run_steps(3);
    let keys = object_keys(&h, PIECE);
    assert!(
        !keys
            .iter()
            .any(|k| k.channel == other.0 && k.frame == other.1),
        "the dope-sheet key went"
    );
    assert!(
        keys.iter()
            .any(|k| k.channel == bm::keys::KeyChannel::PositionX && k.frame == frame),
        "the path point stayed"
    );
    assert!(h.state().flights.dots.len() <= dots_before);
}

#[test]
fn build_motion_from_ribbon_uses_the_parts_step() {
    if !bm::metal_available() {
        return;
    }
    let mut h = animate();
    let (step, piece) = {
        let s = h.state().session();
        (1..s.steps().len())
            .find_map(|st| {
                s.step_items(st)
                    .into_iter()
                    .find(|i| !i.submodel && !i.pieces.is_empty())
                    .map(|i| (st, i.pieces[0]))
            })
            .expect("a loose part after step 1")
    };
    h.state_mut().edit.step = Some(0);
    select(&mut h, &[piece]);
    assert!(run(h.state_mut(), "motion.build"));
    h.run_steps(3);
    let t = h.state().motion.target.clone().expect("open");
    assert_eq!(t.scope, MotionScope::Parts);
    assert_eq!(
        t.step, step,
        "the step that holds the part, not the chosen step"
    );
}

#[test]
fn build_motion_closes_when_its_parts_go() {
    if !bm::metal_available() {
        return;
    }
    let mut h = animate();
    select(&mut h, &[33]);
    assert!(run(h.state_mut(), "motion.build"));
    h.run_steps(3);
    assert!(h.state().motion.target.is_some());
    assert!(h.state_mut().doc.session().remove(&[33]).refused.is_none());
    h.run_steps(3);
    assert!(
        h.state().motion.target.is_none(),
        "piece indices moved; the panel would edit other parts"
    );
}

#[test]
fn contact_click_keeps_the_keys_panel() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    path_open(&mut h);
    assert!(h.query_by_label("Keys panel").is_some());
    let first = h.state().session().key_scene().first;
    let contact = bm::motion::MotionContact {
        a: PIECE,
        b: 33,
        first_frame: first,
        last_frame: first,
        part: "a".into(),
        blocker: "b".into(),
    };
    h.state_mut().flights.check = Some(brickmotion::flights::CheckResult {
        text: "1 crossing.".into(),
        warning: true,
        contacts: vec![contact.clone()],
        key: brickmotion::flights::doc_key(h.state()),
    });
    brickmotion::flights::show_contact(h.state_mut(), &contact);
    h.run_steps(3);
    let mut sel = h.state().session().selection();
    sel.sort_unstable();
    assert_eq!(sel, vec![PIECE, 33], "both parts shown");
    assert!(
        h.query_by_label("Keys panel").is_some(),
        "the checked object's panel stays open"
    );
}

#[test]
fn stale_bake_confirm_is_dropped() {
    if !bm::metal_available() {
        return;
    }
    let mut h = planned();
    bake(&mut h, PIECE);
    assert!(run(h.state_mut(), "video.bake_flight"));
    h.run_steps(2);
    assert!(h.state().flights.confirm.is_some(), "confirm modal open");
    // Document changes while confirm dialog is up.
    edit_something(&mut h);
    let depth = h.state().session().undo_depth();
    h.get_by_label("Replace Keys").click();
    h.run_steps(2);
    wait_idle(&mut h);
    assert_eq!(
        h.state().session().undo_depth(),
        depth,
        "stale bake must not apply"
    );
    assert!(
        h.state()
            .flights
            .note
            .as_deref()
            .is_some_and(|n| n.contains("changed"))
    );
}

#[test]
fn smoothing_joins_the_keys_in_curves() {
    if !bm::metal_available() {
        return;
    }
    use bm::keys::{Interpolation, KeyChannel};
    let mut h = path_harness();
    let d = open_dots(&mut h, 2);
    click(&mut h, d[1].1);
    brickmotion::flight_path::soften(h.state_mut());
    h.run_steps(2);
    let keys = object_keys(&h, PIECE);
    let at = keys
        .iter()
        .find(|k| k.channel == KeyChannel::PositionX && k.frame == d[1].0)
        .unwrap();
    assert_eq!(at.interpolation, Interpolation::Smooth);
    // No corner is left: the flight's velocity changes gradually, with no jump like the old bend's.
    let sharpest = |f0: i32, f1: i32, h: &Harness<'static, BrickMotionApp>| {
        (f0 + 1..f1)
            .map(|f| {
                let (a, b, c) = (position(h, f - 1), position(h, f), position(h, f + 1));
                (0..3)
                    .map(|i| (a[i] - 2.0 * b[i] + c[i]).powi(2))
                    .sum::<f64>()
                    .sqrt()
            })
            .fold(0.0, f64::max)
    };
    let soft = sharpest(d[1].0 - 2, d[1].0 + 3, &h);
    assert!(run(h.state_mut(), "edit.undo"));
    h.run_steps(2);
    let hard = sharpest(d[1].0 - 2, d[1].0 + 3, &h);
    println!("sharpest change of velocity {hard:.2} -> {soft:.2}");
    assert!(soft < hard * 0.7, "{hard} -> {soft}");
}

#[test]
fn every_edit_leaves_the_rest_of_the_path_alone() {
    if !bm::metal_available() {
        return;
    }
    use brickmotion::flight_path as path;
    use brickmotion::flight_points::Speed;
    let mut h = path_harness();
    // Where it lands, long before the last key: a bake keys only the axes that still change there.
    let land = h.state().flights.dots.iter().map(|d| d.0).max().unwrap();
    let leave = h.state().flights.dots.iter().map(|d| d.0).min().unwrap();
    let d = open_dots(&mut h, 2);
    let edits: [(&str, fn(&mut BrickMotionApp)); 5] = [
        ("move", |a| path::nudge(a, bm::Vec3::new(3.0, 2.0, -4.0))),
        ("soften", path::soften),
        ("remove", path::delete_picked),
        ("even", |a| path::retime(a, Speed::Even)),
        ("straighten", path::straighten),
    ];
    let before = [
        position(&h, leave),
        position(&h, land),
        position(&h, land + 500),
    ];
    for (name, edit) in edits {
        for p in &d[1..] {
            let at = h
                .state()
                .flights
                .dots
                .iter()
                .find(|q| q.0 == p.0)
                .expect("its dot")
                .1;
            click(&mut h, at);
            h.run_steps(2);
            edit(h.state_mut());
            h.run_steps(2);
            let after = [
                position(&h, leave),
                position(&h, land),
                position(&h, land + 500),
            ];
            for i in 0..3 {
                assert!(
                    moved(before[i], after[i]) < 1e-3,
                    "{name} at {}: {:?} became {:?}",
                    p.0,
                    before[i],
                    after[i]
                );
            }
            assert!(run(h.state_mut(), "edit.undo"));
            h.run_steps(2);
        }
    }
}

#[test]
fn smoothing_keeps_the_seating_approach() {
    if !bm::metal_available() {
        return;
    }
    let mut h = path_harness();
    let dots = h.state().flights.dots.clone();
    let land = dots.iter().map(|d| d.0).max().unwrap();
    let before = position(&h, land - 1);
    brickmotion::flight_path::select_all(h.state_mut());
    brickmotion::flight_path::soften(h.state_mut());
    h.run_steps(2);
    assert!(
        moved(before, position(&h, land - 1)) < 1e-3,
        "it still comes straight onto its studs"
    );
}

#[test]
fn use_edited_flight_replays_in_build_and_preserves_keypoints_on_reopen() {
    if !bm::metal_available() {
        return;
    }
    let mut h = path_harness();
    // Double-click near the middle of the flight line to add a custom user keypoint, then bend it high upward.
    let initial_dots = open_dots(&mut h, 2);
    let all_dots = h.state().flights.dots.clone();
    let first_f = all_dots.iter().map(|d| d.0).min().unwrap();
    let last_f = all_dots.iter().map(|d| d.0).max().unwrap();
    let mid_f = (first_f + last_f) / 2;
    let &(extra_f, line_pos) = h
        .state()
        .flights
        .samples
        .iter()
        .flatten()
        .filter(|(f, p)| {
            *f > first_f + 1
                && *f + 1 < last_f
                && open_view(&h, *p)
                && initial_dots.iter().all(|d| d.1.distance(*p) > 12.0)
        })
        .min_by_key(|(f, _)| (*f - mid_f).abs())
        .expect("a stretch of line clear of existing dots");
    double_click(&mut h, line_pos);
    h.run_steps(3);
    let dots_before = h.state().flights.dots.clone();
    assert!(
        dots_before.iter().any(|d| d.0 == extra_f),
        "double-clicked keypoint {extra_f} should appear as a dot"
    );
    // Double-clicking picks the newly added point; nudge it 8 studs upward.
    brickmotion::flight_path::nudge(h.state_mut(), bm::Vec3::new(0.0, 8.0, 0.0));
    h.run_steps(3);

    let edited_path = h
        .state_mut()
        .doc
        .viewport()
        .unwrap()
        .flight_path(PIECE)
        .expect("edited path");
    let seat_y = edited_path.keys.last().unwrap().at.y;
    let edited_peak = edited_path
        .keys
        .iter()
        .map(|k| k.at.y - seat_y)
        .fold(0.0_f64, f64::min);
    let expected_dot_count = h.state().flights.dots.len();
    let expected_extra_frac = (extra_f - first_f) as f64 / (last_f - first_f) as f64;

    // Send edited flight to Build and wait for Build plan to complete.
    brickmotion::flights::use_edited_flight(h.state_mut(), PIECE);
    assert_eq!(h.state().transport.clock(), Clock::Build);
    let deadline = Instant::now() + Duration::from_secs(60);
    loop {
        h.step();
        let version = h.state().session().version();
        let tr = &h.state().transport;
        if tr.ready() && tr.version == Some(version) && !tr.state.stale {
            break;
        }
        assert!(Instant::now() < deadline, "plan never finished");
        std::thread::sleep(Duration::from_millis(10));
    }
    let saved_points = h.state().session().flight_points(PIECE);
    assert_eq!(
        saved_points.len(),
        expected_dot_count,
        "saved control points should match user dots: {saved_points:?}"
    );
    assert!(
        saved_points
            .iter()
            .any(|u| (*u - expected_extra_frac).abs() < 0.05),
        "added keypoint fraction {expected_extra_frac:.3} must be saved in {saved_points:?}"
    );

    // Reopen "Edit Flight as Keys" from Build: both the edited arc AND the user's keypoints must come back!
    let start = h
        .state()
        .transport
        .flights()
        .iter()
        .find(|f| f.piece == PIECE)
        .unwrap()
        .start;
    brickmotion::flights::edit_flight(h.state_mut(), PIECE, start);
    wait_idle(&mut h);
    h.run_steps(4);
    assert_eq!(h.state().transport.clock(), Clock::Keyframes);

    let reopened_path = h
        .state_mut()
        .doc
        .viewport()
        .unwrap()
        .flight_path(PIECE)
        .expect("reopened path");
    let reopened_seat_y = reopened_path.keys.last().unwrap().at.y;
    let reopened_peak = reopened_path
        .keys
        .iter()
        .map(|k| k.at.y - reopened_seat_y)
        .fold(0.0_f64, f64::min);
    assert!(
        (reopened_peak - edited_peak).abs() < 12.0,
        "reopened path must keep edited peak height: edited={edited_peak:.1}, reopened={reopened_peak:.1}"
    );

    let reopened_dots = h.state().flights.dots.clone();
    assert_eq!(
        reopened_dots.len(),
        expected_dot_count,
        "reopened flight must preserve user keypoints: before={dots_before:?}, after={reopened_dots:?}"
    );
    let r_first = reopened_dots.iter().map(|d| d.0).min().unwrap();
    let r_last = reopened_dots.iter().map(|d| d.0).max().unwrap();
    assert!(
        reopened_dots.iter().any(|d| {
            let frac = (d.0 - r_first) as f64 / (r_last - r_first).max(1) as f64;
            (frac - expected_extra_frac).abs() < 0.08
        }),
        "reopened dots must keep added keypoint near {expected_extra_frac:.3}: {reopened_dots:?}"
    );
}
