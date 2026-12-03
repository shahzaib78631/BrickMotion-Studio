// Groups joined before they go in: the Side builds lane, the per-group choice, and its default.
use std::time::{Duration, Instant};

use bm::timeline::{JoinMode, LaneSubmodel};
use brickmotion::{BrickMotionApp, Workspace};
use egui_kittest::Harness;
use egui_kittest::kittest::Queryable;

const HELI: &str = concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../../../samples/helicopter/helicopter.mpd"
);

fn harness(model: &str) -> Harness<'static, BrickMotionApp> {
    let mut h = Harness::builder()
        .with_size([1440.0, 900.0])
        .wgpu()
        .build_eframe(|cc| {
            let mut app = BrickMotionApp::new_for_test_cc(cc, Some(model.into()));
            app.wait_loaded();
            app.dialogs_off();
            app.set_workspace(Workspace::Animate);
            app
        });
    planned(&mut h);
    h.run_steps(3);
    h
}

fn planned(h: &mut Harness<'static, BrickMotionApp>) {
    let deadline = Instant::now() + Duration::from_secs(90);
    loop {
        h.step();
        let version = h.state().session().version();
        let tr = &h.state().transport;
        if tr.ready() && tr.version == Some(version) && !tr.state.stale {
            return;
        }
        assert!(
            Instant::now() < deadline,
            "plan never became ready (state={:?})",
            tr.state
        );
        std::thread::sleep(Duration::from_millis(10));
    }
}

fn groups(h: &Harness<'static, BrickMotionApp>) -> Vec<LaneSubmodel> {
    h.state()
        .transport
        .lanes
        .as_ref()
        .unwrap()
        .submodels
        .iter()
        .filter(|g| g.scheduled)
        .cloned()
        .collect()
}

fn group(h: &Harness<'static, BrickMotionApp>, pieces: &[u32]) -> Option<LaneSubmodel> {
    groups(h).into_iter().find(|g| g.pieces == pieces)
}

fn choose(h: &mut Harness<'static, BrickMotionApp>, g: &LaneSubmodel, mode: JoinMode) {
    h.state().session().set_join(&g.pieces, g.from_file, mode);
    planned(h);
}

/// Zooms the timeline in on a group.
fn show(h: &mut Harness<'static, BrickMotionApp>, g: &LaneSubmodel) {
    let dur = h.state().transport.timeline.as_ref().unwrap().duration;
    let view = &mut h.state_mut().timeline.view;
    view.zoom_by(12.0, g.start, dur);
    view.reveal((g.start + g.end) / 2.0, dur, true);
    h.run_steps(4);
}

#[test]
fn every_group_says_where_and_why_it_is_joined() {
    let h = harness(HELI);
    let all = groups(&h);
    assert!(!all.is_empty());
    for g in &all {
        assert!(
            g.adjustable && !g.reason.is_empty() && !g.name.is_empty(),
            "{g:?}"
        );
        assert_eq!(
            (g.choice, g.joined),
            (JoinMode::Automatic, JoinMode::Side),
            "{g:?}"
        );
    }
    h.get_by_label("Side builds");
}

#[test]
fn a_group_is_joined_where_it_is_told_and_undo_puts_it_back() {
    // A submodel of two bricks on a base, used twice: each use has a choice of its own.
    let file = std::env::temp_dir().join(format!("bm-side-builds-{}.mpd", std::process::id()));
    std::fs::write(
        &file,
        "0 FILE main.ldr\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n1 4 80 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n1 4 40 24 0 1 0 0 0 1 0 0 0 1 3001.dat\n0 STEP\n\
         1 16 0 -24 0 1 0 0 0 1 0 0 0 1 tower.ldr\n1 16 80 -24 0 1 0 0 0 1 0 0 0 1 tower.ldr\n0 STEP\n\
         0 FILE tower.ldr\n1 1 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n1 14 0 -24 0 1 0 0 0 1 0 0 0 1 3001.dat\n0 STEP\n",
    )
    .unwrap();
    for (from_file, model) in [(true, file.to_str().unwrap()), (false, HELI)] {
        let mut h = harness(model);
        let before = groups(&h);
        let g = before
            .iter()
            .find(|g| g.from_file == from_file && g.depth == 0)
            .unwrap()
            .clone();
        let depth = h.state().session().undo_depth();
        choose(&mut h, &g, JoinMode::Model);
        let now = group(&h, &g.pieces).unwrap();
        assert_eq!(now.choice, JoinMode::Model, "{now:?}");
        for other in groups(&h).iter().filter(|o| o.pieces != g.pieces) {
            assert_eq!(
                other.joined,
                JoinMode::Side,
                "only the group asked for moves: {other:?}"
            );
        }
        assert!(
            now.joined == JoinMode::Model || now.reason.contains("no clear room"),
            "{now:?}"
        );
        assert_eq!(h.state().session().undo_depth(), depth + 1, "one undo step");

        choose(&mut h, &g, JoinMode::OneByOne);
        let now = group(&h, &g.pieces).expect("still on the lane, so it can be joined again");
        assert_eq!(
            (now.choice, now.joined),
            (JoinMode::OneByOne, JoinMode::OneByOne),
            "{now:?}"
        );
        let flights = h.state().transport.flights().to_vec();
        for p in &g.pieces {
            let f = flights.iter().find(|f| f.piece == *p).unwrap();
            assert!(f.end > f.start, "{p} flies in: it never pops into place");
        }

        choose(&mut h, &g, JoinMode::Automatic);
        let now = group(&h, &g.pieces).unwrap();
        assert_eq!(
            (now.choice, now.joined),
            (JoinMode::Automatic, JoinMode::Side),
            "{now:?}"
        );

        for _ in 0..3 {
            h.state().session().undo();
        }
        planned(&mut h);
        assert_eq!(group(&h, &g.pieces).unwrap().joined, JoinMode::Side);
        assert_eq!(groups(&h).len(), before.len());
    }
}

#[test]
fn the_default_moves_groups_and_a_groups_own_choice_wins() {
    let mut h = harness(HELI);
    let mut settings = h.state().session().build_settings();
    settings.join_at_model = true;
    h.state().session().set_build_settings(&settings);
    planned(&mut h);
    let all = groups(&h);
    assert!(all.iter().any(|g| g.joined == JoinMode::Model));
    for g in &all {
        assert!(
            g.joined == JoinMode::Model || g.reason.contains("no clear room"),
            "{g:?}"
        );
    }
    let g = all
        .iter()
        .find(|g| g.joined == JoinMode::Model && g.depth == 0)
        .unwrap()
        .clone();
    choose(&mut h, &g, JoinMode::Side);
    assert_eq!(group(&h, &g.pieces).unwrap().joined, JoinMode::Side);
    assert!(h.state().session().build_settings().join_at_model);
}

#[test]
fn a_choice_is_saved_with_the_project() {
    let mut h = harness(HELI);
    let g = groups(&h).into_iter().find(|g| !g.from_file).unwrap();
    choose(&mut h, &g, JoinMode::Model);
    let path =
        std::env::temp_dir().join(format!("bm-side-builds-{}.brickmotion", std::process::id()));
    h.state_mut().save_as_path(path.clone());
    h.run_steps(2);
    drop(h);
    let h = harness(path.to_str().unwrap());
    let again = groups(&h)
        .into_iter()
        .find(|s| !s.from_file && s.choice == JoinMode::Model);
    assert!(again.is_some_and(|s| s.pieces.len() == g.pieces.len()));
}

#[test]
fn the_bar_selects_its_pieces_and_its_menu_sets_the_choice() {
    let mut h = harness(HELI);
    let g = groups(&h).into_iter().find(|g| !g.from_file).unwrap();
    let label = format!("{} Joined at the side", g.name);
    show(&mut h, &g);
    h.get_all_by_label(&label).next().unwrap().click();
    h.run_steps(3);
    let mut got = h.state().session().selection();
    got.sort_unstable();
    assert_eq!(got, g.pieces);
    h.get_all_by_label(&label).next().unwrap().click_secondary();
    h.run_steps(4);
    h.get_by_label("At the Model").click();
    h.run_steps(2);
    planned(&mut h);
    assert_eq!(group(&h, &g.pieces).unwrap().choice, JoinMode::Model);
}

#[test]
fn overlapping_side_builds_render_in_separate_non_overlapping_rows() {
    let mut h = harness(HELI);
    let dur = h.state().transport.timeline.as_ref().unwrap().duration;
    let first = h.state().transport.flights().first().unwrap().piece;
    {
        let lanes = std::rc::Rc::get_mut(h.state_mut().transport.lanes.as_mut().unwrap()).unwrap();
        lanes.submodels = vec![
            LaneSubmodel {
                item: 0,
                scheduled: true,
                flight: 0,
                depth: 0,
                start: dur * 0.1,
                attach: Some(dur * 0.55),
                end: dur * 0.6,
                name: "step 46.ldr".into(),
                path: vec!["step 46.ldr".into()],
                pieces: vec![first],
                reason: "Built one by one".into(),
                from_file: true,
                adjustable: true,
                needed: false,
                choice: JoinMode::OneByOne,
                joined: JoinMode::OneByOne,
            },
            LaneSubmodel {
                item: 0,
                scheduled: true,
                flight: 0,
                depth: 0,
                start: dur * 0.3,
                attach: Some(dur * 0.75),
                end: dur * 0.8,
                name: "step 47.ldr".into(),
                path: vec!["step 47.ldr".into()],
                pieces: vec![first],
                reason: "Joined at the model".into(),
                from_file: true,
                adjustable: true,
                needed: false,
                choice: JoinMode::Model,
                joined: JoinMode::Model,
            },
        ];
    }
    h.run_steps(4);
    let r1 = h.get_by_label("step 46.ldr Built one by one").rect();
    let r2 = h.get_by_label("step 47.ldr Joined at the model").rect();
    assert!(
        !r1.intersects(r2),
        "overlapping side-build bars must not collide: r1={r1:?}, r2={r2:?}"
    );
    assert!(
        r2.top() >= r1.bottom(),
        "second overlapping bar should stack cleanly below the first: r1={r1:?}, r2={r2:?}"
    );
}

/// SIDE_BUILDS_PROJECT=<project> SIDE_BUILDS_OUT=<dir>: every planner-made group taken apart.
#[test]
#[ignore = "needs a project"]
fn one_by_one_on_a_project() {
    let mut h = harness(&std::env::var("SIDE_BUILDS_PROJECT").unwrap());
    let asked: Vec<_> = groups(&h).into_iter().filter(|g| !g.from_file).collect();
    for g in &asked {
        choose(&mut h, g, JoinMode::OneByOne);
    }
    let now = groups(&h);
    let flights = h.state().transport.flights().to_vec();
    for g in &now {
        println!("{} {:?} {}", g.name, g.joined, g.reason);
    }
    for g in &asked {
        assert_eq!(
            group(&h, &g.pieces).expect("still listed").joined,
            JoinMode::OneByOne
        );
        for p in &g.pieces {
            let f = flights.iter().find(|f| f.piece == *p).unwrap();
            assert!(f.end > f.start, "{p} flies");
            println!(
                "  {} {:.2}-{:.2} {} {}",
                f.name, f.start, f.end, f.flag, f.blocker
            );
            assert!(
                !now.iter()
                    .any(|o| o.joined != JoinMode::OneByOne && o.pieces.contains(p)),
                "{p} is in no other side build"
            );
        }
    }
    let g = asked[0].clone();
    show(&mut h, &g);
    let out = std::path::PathBuf::from(std::env::var("SIDE_BUILDS_OUT").unwrap());
    h.render().unwrap().save(out.join("apart.png")).unwrap();
}

/// SIDE_BUILDS_PROJECT=<project> SIDE_BUILDS_OUT=<dir>: pictures of the lane, its menu and the settings.
#[test]
#[ignore = "writes pictures"]
fn pictures() {
    let project = std::env::var("SIDE_BUILDS_PROJECT").unwrap();
    let out = std::path::PathBuf::from(std::env::var("SIDE_BUILDS_OUT").unwrap());
    let mut h = harness(&project);
    let all = groups(&h);
    for g in &all {
        println!(
            "{} {:?} {:.1}-{:?}-{:.1}: {}",
            g.name, g.joined, g.start, g.attach, g.end, g.reason
        );
    }
    let g = all.iter().find(|g| !g.from_file).unwrap().clone();
    let label = format!("{} Joined at the side", g.name);
    show(&mut h, &g);
    h.get_all_by_label(&label).next().unwrap().click_secondary();
    h.run_steps(8);
    h.render().unwrap().save(out.join("menu.png")).unwrap();
}
