// Groups joined before they go in: the Side builds lane, the per-group choice, and its default.
use std::time::{Duration, Instant};

use bm::motion::{MotionFields, SideBuildSettings};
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
                custom: false,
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
                custom: false,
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

fn settle(h: &mut Harness<'static, BrickMotionApp>, g: &LaneSubmodel, s: SideBuildSettings) {
    h.state()
        .session()
        .set_side_build(&g.pieces, g.from_file, s);
    planned(h);
    h.run_steps(2);
}

#[test]
fn a_planner_group_is_built_where_it_is_placed_and_moves_in_at_its_own_pace() {
    let mut h = harness(HELI);
    let g = groups(&h)
        .into_iter()
        .find(|g| !g.from_file && g.depth == 0 && g.joined == JoinMode::Side && g.attach.is_some())
        .expect("a planner group joined at the side");
    let depth = h.state().session().undo_depth();
    let spot_now = |h: &mut Harness<'static, BrickMotionApp>| {
        h.state_mut()
            .doc
            .viewport()
            .unwrap()
            .side_build_spot(&g.pieces)
    };
    let (x0, z0) = spot_now(&mut h).expect("built on a floor of its own");
    let half = |v: f64| (v * 2.0).round() / 2.0; // spots are saved to the half stud
    let move_in = |h: &Harness<'static, BrickMotionApp>| {
        let now = group(h, &g.pieces).expect("still on the lane");
        now.end - now.attach.unwrap()
    };
    let before = move_in(&h);

    // A spot: it is built there, whole.
    let placed = SideBuildSettings {
        spot: Some((half(x0) - 30.0, half(z0) + 12.0, 90.0)),
        ..SideBuildSettings::default()
    };
    settle(&mut h, &g, placed);
    assert_eq!(h.state().session().side_build(&g.pieces, false), placed);
    let (x, z) = spot_now(&mut h).expect("still built beside the model");
    assert!(
        (x - (half(x0) - 30.0)).abs() < 0.6 && (z - (half(z0) + 12.0)).abs() < 0.6,
        "{x} {z}"
    );
    assert_eq!(h.state().session().undo_depth(), depth + 1, "one undo step");

    // Its own pace: twice as long into the model, its parts' own flights as they were.
    let slow = SideBuildSettings {
        motion: MotionFields {
            time: 2.0,
            ..MotionFields::default()
        },
        ..placed
    };
    settle(&mut h, &g, slow);
    let after = move_in(&h);
    assert!(after > before * 1.6, "{before} -> {after}");
    assert_eq!(h.state().session().undo_depth(), depth + 2);

    // Automatic again keeps the settings; undo puts back what was.
    choose(&mut h, &g, JoinMode::Model);
    choose(&mut h, &g, JoinMode::Automatic);
    assert_eq!(h.state().session().side_build(&g.pieces, false), slow);
    for _ in 0..4 {
        h.state().session().undo();
    }
    planned(&mut h);
    assert_eq!(
        h.state().session().side_build(&g.pieces, false),
        SideBuildSettings::default()
    );
    let (x, z) = spot_now(&mut h).unwrap();
    assert!((x - x0).abs() < 0.6 && (z - z0).abs() < 0.6);
}

#[test]
fn a_group_joined_at_the_model_keeps_its_distance_and_its_settings_are_saved() {
    let mut h = harness(HELI);
    let g = groups(&h)
        .into_iter()
        .find(|g| !g.from_file && g.depth == 0)
        .unwrap();
    choose(&mut h, &g, JoinMode::Model);
    let near = group(&h, &g.pieces).unwrap();
    let far = SideBuildSettings {
        front: 12.0,
        motion: MotionFields {
            ease: 3,
            ..MotionFields::default()
        },
        ..SideBuildSettings::default()
    };
    settle(&mut h, &g, far);
    let now = group(&h, &g.pieces).unwrap();
    assert!(
        now.joined == JoinMode::Model || now.reason.contains("no clear room"),
        "{now:?}"
    );
    assert!(
        near.joined != JoinMode::Model || now.joined == JoinMode::Model,
        "a set distance is a nearest one, not a reason to give up: {near:?} {now:?}"
    );

    let path = std::env::temp_dir().join(format!(
        "bm-side-build-settings-{}.brickmotion",
        std::process::id()
    ));
    h.state_mut().save_as_path(path.clone());
    h.run_steps(2);
    drop(h);
    let h = harness(path.to_str().unwrap());
    assert_eq!(h.state().session().side_build(&g.pieces, false), far);
}

#[test]
fn the_bar_menu_opens_the_side_build_panel() {
    let mut h = harness(HELI);
    let g = groups(&h)
        .into_iter()
        .find(|g| !g.from_file && g.depth == 0)
        .unwrap();
    brickmotion::chrome::side_build_panel::open(h.state_mut(), &g);
    h.run_steps(3);
    assert!(brickmotion::chrome::side_build_panel::is_open(h.state()));
    h.get_by_label("Join");
    if std::env::var("SIDE_BUILDS_OUT").is_ok() {
        let out = std::path::PathBuf::from(std::env::var("SIDE_BUILDS_OUT").unwrap());
        h.set_size(egui::vec2(1440.0, 1400.0));
        let placed = SideBuildSettings {
            spot: Some((40.0, 0.0, 90.0)),
            motion: MotionFields {
                time: 1.5,
                ..MotionFields::default()
            },
            ..SideBuildSettings::default()
        };
        settle(&mut h, &g, placed);
        h.run_steps(3);
        h.render()
            .unwrap()
            .save(out.join("side_build_panel.png"))
            .unwrap();
        choose(&mut h, &g, JoinMode::Model);
        h.run_steps(3);
        h.render()
            .unwrap()
            .save(out.join("side_build_panel_model.png"))
            .unwrap();
    }
}

fn nearest(route: &[bm::Vec3], at: bm::Vec3) -> f64 {
    route
        .iter()
        .map(|p| ((p.x - at.x).powi(2) + (p.y - at.y).powi(2) + (p.z - at.z).powi(2)).sqrt())
        .fold(f64::INFINITY, f64::min)
}

#[test]
fn a_side_builds_way_home_is_drawn_through_its_points() {
    use brickmotion::group_path;
    let mut h = harness(HELI);
    let g = groups(&h)
        .into_iter()
        .find(|g| !g.from_file && g.depth == 0 && g.joined == JoinMode::Side && g.attach.is_some())
        .expect("a planner group joined at the side");
    brickmotion::chrome::side_build_panel::open(h.state_mut(), &g);
    h.state_mut().side_build.way.on = true;
    h.run_steps(3);
    let depth = h.state().session().undo_depth();

    // The planner's way: from where it is built to its seat, not drawn.
    let planner = group_path::way(h.state_mut(), &g.pieces, false).expect("it flies home");
    assert!(!planner.drawn);
    assert!(planner.line.len() >= 2);

    // A point well above the planner's way: it now flies through it.
    let mid = planner.line[planner.line.len() / 2];
    let up = bm::Vec3::new(mid.x + 40.0, mid.y - 160.0, mid.z);
    assert!(
        nearest(&planner.line, up) > 60.0,
        "the point is off the old way"
    );
    group_path::commit(h.state_mut(), &g.pieces, false, planner.seat, &[up]);
    planned(&mut h);
    h.run_steps(2);
    assert_eq!(h.state().session().undo_depth(), depth + 1, "one undo step");
    let drawn = group_path::way(h.state_mut(), &g.pieces, false).unwrap();
    assert!(drawn.drawn && drawn.mids.len() == 1);
    assert!(
        nearest(&drawn.line, up) < 8.0,
        "flies through the point: {}",
        nearest(&drawn.line, up)
    );
    assert!(
        nearest(&[drawn.start], planner.start) < 1.0,
        "built where it was"
    );
    assert!(
        nearest(&[drawn.seat], planner.seat) < 1.0,
        "seated where it was"
    );
    let still = group(&h, &g.pieces).expect("still on the lane");
    assert_eq!(still.joined, JoinMode::Side);

    // Saved with the project.
    let path = std::env::temp_dir().join(format!(
        "bm-side-build-way-{}.brickmotion",
        std::process::id()
    ));
    h.state_mut().save_as_path(path.clone());
    h.run_steps(2);
    let kept = h.state().session().side_build_path(&g.pieces, false);
    assert_eq!(kept.len(), 1);

    if let Ok(out) = std::env::var("SIDE_BUILDS_OUT") {
        let out = std::path::PathBuf::from(out);
        h.set_size(egui::vec2(1440.0, 1100.0));
        h.run_steps(4);
        h.render()
            .unwrap()
            .save(out.join("side_build_way.png"))
            .unwrap();
    }

    // Undo: the planner's way again.
    h.state().session().undo();
    planned(&mut h);
    assert!(
        h.state()
            .session()
            .side_build_path(&g.pieces, false)
            .is_empty()
    );
    let back = group_path::way(h.state_mut(), &g.pieces, false).unwrap();
    assert!(nearest(&back.line, up) > 60.0);

    drop(h);
    let h = harness(path.to_str().unwrap());
    let reread = h.state().session().side_build_path(&g.pieces, false);
    assert_eq!(reread, kept);
}

#[test]
fn submodels_in_bottom_up_have_full_side_build_settings() {
    use brickmotion::group_path;
    let mut h = harness(HELI);
    let mut bs = h.state().session().build_settings();
    bs.order = bm::settings::BuildOrder::BottomUp;
    assert_eq!(h.state().session().set_build_settings(&bs).refused, None);
    planned(&mut h);
    h.run_steps(3);

    // File submodels built in place appear on the Submodels lane, adjustable, with real non-zero item id.
    let sub = h
        .state()
        .transport
        .lanes
        .as_ref()
        .unwrap()
        .submodels
        .iter()
        .find(|g| g.from_file && !g.scheduled && g.depth == 0 && g.pieces.len() >= 2)
        .expect("a file submodel built in place in Bottom-Up")
        .clone();
    assert!(
        sub.adjustable,
        "submodel on Submodels lane must be adjustable"
    );
    assert_ne!(
        sub.item, 0,
        "file submodel must have its own item id, not Main Model 0"
    );
    assert_eq!(sub.choice, JoinMode::Automatic);

    // Open the Submodel Settings panel from the Submodels lane bar's context menu.
    show(&mut h, &sub);
    let label = format!("{} Built in place", sub.name);
    h.get_all_by_label(&label).next().unwrap().click_secondary();
    h.run_steps(4);
    h.get_by_label("Submodel Settings…").click();
    h.run_steps(3);
    assert!(brickmotion::chrome::side_build_panel::is_open(h.state()));

    // Switch to At the Side: moves to Side builds lane, keeps its real item id, and supports Placed spot + Way.
    choose(&mut h, &sub, JoinMode::Side);
    h.run_steps(3);
    let at_side = group(&h, &sub.pieces).expect("submodel now scheduled on Side builds");
    assert!(at_side.from_file && at_side.scheduled);
    assert_eq!(at_side.joined, JoinMode::Side);
    assert_eq!(
        at_side.item, sub.item,
        "scheduled file submodel must preserve its item id"
    );

    // Placing the submodel's spot must NOT touch Main Model (item == 0).
    let spot = bm::settings::AssemblySpot {
        x: 24.0,
        z: -12.0,
        angle: 90.0,
    };
    assert_eq!(
        h.state()
            .session()
            .set_assembly_spot(at_side.item, Some(spot), false)
            .refused,
        None
    );
    planned(&mut h);
    let planes = h.state_mut().doc.viewport().unwrap().assembly_planes();
    let main_row = planes.rows.iter().find(|r| r.main).unwrap();
    let sub_row = planes.rows.iter().find(|r| r.item == at_side.item).unwrap();
    assert!(
        !main_row.placed,
        "placing a submodel must not place Main Model"
    );
    assert!(sub_row.placed);
    assert!((sub_row.spot.x - 24.0).abs() < 0.6);

    // Custom Way into the model works for file submodels too.
    h.state_mut().side_build.way.on = true;
    h.run_steps(2);
    let planner =
        group_path::way(h.state_mut(), &at_side.pieces, true).expect("submodel flies home");
    let mid = planner.line[planner.line.len() / 2];
    let up = bm::Vec3::new(mid.x, mid.y - 120.0, mid.z);
    group_path::commit(h.state_mut(), &at_side.pieces, true, planner.seat, &[up]);
    planned(&mut h);
    let drawn = group_path::way(h.state_mut(), &at_side.pieces, true).unwrap();
    assert!(drawn.drawn && nearest(&drawn.line, up) < 10.0);

    // Switch to At the Model and set Distance.
    choose(&mut h, &at_side, JoinMode::Model);
    let at_model = group(&h, &sub.pieces).expect("submodel joined at model");
    assert_eq!(at_model.joined, JoinMode::Model);
    settle(
        &mut h,
        &at_model,
        SideBuildSettings {
            front: 8.0,
            ..SideBuildSettings::default()
        },
    );
    assert!((h.state().session().side_build(&sub.pieces, true).front - 8.0).abs() < 0.6);

    // Switch back to Automatic: built in place again on Submodels lane.
    choose(&mut h, &at_model, JoinMode::Automatic);
    assert!(group(&h, &sub.pieces).is_none());
    let back = h
        .state()
        .transport
        .lanes
        .as_ref()
        .unwrap()
        .submodels
        .iter()
        .find(|g| g.from_file && !g.scheduled && g.pieces == sub.pieces);
    assert!(
        back.is_some(),
        "returning to Automatic restores built-in-place submodel"
    );
}

#[test]
fn create_custom_side_build_and_remove_side_builds() {
    use brickmotion::chrome::side_builds::{self, JoinAction};
    let mut h = harness(HELI);

    // Pick 2 local pieces that are not currently part of a scheduled non-file side build.
    let existing: std::collections::HashSet<u32> =
        groups(&h).into_iter().flat_map(|g| g.pieces).collect();
    let local_pair: Vec<u32> = (0..h.state().session().piece_count() as u32)
        .filter(|&p| brickmotion::flights::is_local(h.state_mut(), p) && !existing.contains(&p))
        .take(2)
        .collect();
    assert_eq!(
        local_pair.len(),
        2,
        "need two local pieces not in a side build"
    );

    // Create a custom side build from those 2 pieces.
    let depth0 = h.state().session().undo_depth();
    side_builds::apply(
        h.state_mut(),
        JoinAction::Create {
            pieces: local_pair.clone(),
            mode: JoinMode::Side,
        },
    );
    planned(&mut h);
    assert_eq!(h.state().session().undo_depth(), depth0 + 1);
    let created = group(&h, &local_pair).expect("custom side build appears on Side builds lane");
    assert!(created.custom && !created.from_file && created.adjustable);
    assert_eq!(created.joined, JoinMode::Side);

    // Switch it to At the Model.
    choose(&mut h, &created, JoinMode::Model);
    assert_eq!(group(&h, &local_pair).unwrap().joined, JoinMode::Model);

    // Remove the custom side build: disappears from the lane; Undo restores it.
    side_builds::apply(
        h.state_mut(),
        JoinAction::Remove {
            pieces: local_pair.clone(),
            from_file: false,
        },
    );
    planned(&mut h);
    assert!(
        group(&h, &local_pair).is_none(),
        "removed custom side build is gone"
    );
    h.state().session().undo();
    planned(&mut h);
    assert!(
        group(&h, &local_pair).is_some(),
        "undo restores custom side build"
    );

    // Remove a planner-made side build: disappears completely (not left as OneByOne), Undo restores it.
    let planner_g = groups(&h)
        .into_iter()
        .find(|g| !g.from_file && !g.custom)
        .expect("a planner-made side build");
    side_builds::apply(
        h.state_mut(),
        JoinAction::Remove {
            pieces: planner_g.pieces.clone(),
            from_file: false,
        },
    );
    planned(&mut h);
    assert!(
        group(&h, &planner_g.pieces).is_none(),
        "removed planner side build disappears from Side builds lane"
    );
    h.state().session().undo();
    planned(&mut h);
    assert!(
        group(&h, &planner_g.pieces).is_some(),
        "undo restores removed planner side build"
    );
}

#[test]
#[ignore = "needs a project"]
fn verify_project_end_to_end() {
    use brickmotion::chrome::side_builds::{self, JoinAction};
    use brickmotion::transport::Clock;
    let project = std::env::var("SIDE_BUILDS_PROJECT").unwrap();
    let mut h = harness(&project);

    // 1. Verify 87079 + 3032 (set to At the Model) actually joins At the Model.
    let roof = groups(&h)
        .into_iter()
        .find(|g| g.name == "87079 + 3032")
        .expect("87079 + 3032 group");
    println!(
        "roof group: {:?} choice={:?} joined={:?} reason={}",
        roof.name, roof.choice, roof.joined, roof.reason
    );
    assert_eq!(roof.joined, JoinMode::Model);

    // 2. Verify any existing baked flight track can be sent to Build and reopened preserving its edited arc.
    let baked_piece = (0..h.state().session().piece_count() as u32)
        .find(|&p| h.state().session().has_editable_flight_keys(p));
    if let Some(piece) = baked_piece {
        let (span, route, peak_before) = {
            let vp = h.state_mut().doc.viewport().unwrap();
            let span = vp.edited_flight_span(piece);
            let route = vp.edited_flight_route(piece);
            let before_path = vp.flight_path(piece).expect("before path");
            let before_seat_y = before_path.keys.last().unwrap().at.y;
            let peak_before = before_path
                .keys
                .iter()
                .map(|k| k.at.y - before_seat_y)
                .fold(0.0_f64, f64::min);
            (span, route, peak_before)
        };
        println!(
            "baked piece {piece}: span={span:?} route_len={} peak_before={peak_before:.1}",
            route.len()
        );
        assert!(span.is_some());
        assert!(route.len() >= 3);
        brickmotion::flights::use_edited_flight(h.state_mut(), piece);
        planned(&mut h);
        assert_eq!(h.state().transport.clock(), Clock::Build);
        let saved_pts = h.state().session().flight_points(piece);
        println!("saved flightPoints for piece {piece}: {saved_pts:?}");
        assert!(saved_pts.len() >= 2);
        // Reopen flight as keys and verify edited arc is preserved.
        let fl_start = h
            .state()
            .transport
            .flights()
            .iter()
            .find(|f| f.piece == piece)
            .unwrap()
            .start;
        brickmotion::flights::edit_flight(h.state_mut(), piece, fl_start);
        let deadline = Instant::now() + Duration::from_secs(30);
        while h.state().bake.busy() {
            h.step();
            assert!(Instant::now() < deadline);
            std::thread::sleep(Duration::from_millis(10));
        }
        h.run_steps(4);
        assert_eq!(h.state().transport.clock(), Clock::Keyframes);
        let reopened = h
            .state_mut()
            .doc
            .viewport()
            .unwrap()
            .flight_path(piece)
            .unwrap();
        let seat_y = reopened.keys.last().unwrap().at.y;
        let peak_after = reopened
            .keys
            .iter()
            .map(|k| k.at.y - seat_y)
            .fold(0.0_f64, f64::min);
        println!(
            "piece {piece}: peak_before={peak_before:.1}, peak_after={peak_after:.1}, dots={}",
            h.state().flights.dots.len()
        );
        assert!(
            (peak_after - peak_before).abs() < 15.0,
            "reopened flight must preserve edited height: before={peak_before}, after={peak_after}"
        );
        // Switch back to Build for the remaining checks.
        let app = h.state_mut();
        if let Some(vp) = app.doc.viewport() {
            app.transport.set_clock(vp, Clock::Build);
        }
    }

    // 3. Verify removing 87079 + 3032 works cleanly.
    side_builds::apply(
        h.state_mut(),
        JoinAction::Remove {
            pieces: roof.pieces.clone(),
            from_file: false,
        },
    );
    planned(&mut h);
    assert!(group(&h, &roof.pieces).is_none(), "removed roof side build");

    // 4. Verify a file submodel in Bottom-Up mode can be switched to At the Side.
    let sub = h
        .state()
        .transport
        .lanes
        .as_ref()
        .unwrap()
        .submodels
        .iter()
        .find(|g| g.from_file && !g.scheduled && g.pieces.len() >= 2)
        .expect("a file submodel in Bottom-Up")
        .clone();
    println!(
        "submodel: {} item={} pieces={}",
        sub.name,
        sub.item,
        sub.pieces.len()
    );
    assert!(sub.adjustable && sub.item != 0);
    choose(&mut h, &sub, JoinMode::Side);
    let moved = group(&h, &sub.pieces).expect("submodel moved to Side builds");
    assert_eq!(moved.joined, JoinMode::Side);
    assert_eq!(moved.item, sub.item);
}
