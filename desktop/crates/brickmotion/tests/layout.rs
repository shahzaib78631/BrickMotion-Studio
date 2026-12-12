// Settings › Appearance › Interface layout: Default (floating cards) and Studio (docked columns).
use brickmotion::{BrickMotionApp, run};
use egui::accesskit::Role;
use egui_kittest::Harness;
use egui_kittest::kittest::Queryable;

const HELI: &str = concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../../../samples/helicopter/helicopter.mpd"
);

fn heli(layout: &str) -> Harness<'static, BrickMotionApp> {
    let layout = layout.to_owned();
    let mut h = Harness::builder()
        .with_size([1440.0, 900.0])
        .build_eframe(move |cc| {
            let mut app = BrickMotionApp::new_for_test_cc(cc, Some(HELI.into()));
            app.dialogs_off();
            app.prefs.interface_layout = layout.clone();
            app.wait_loaded();
            app
        });
    h.run_steps(4);
    h
}

#[test]
fn settings_switches_the_layout_and_keeps_it() {
    let mut h = heli("default");
    assert!(!h.state().regions.unwrap().docked());
    run(h.state_mut(), "app.settings");
    h.run_steps(3);
    h.state_mut().settings.section = 1;
    h.run_steps(2);
    assert!(h.query_by_label("Interface layout").is_some());
    // "Studio" is also a viewport background; the layout row comes first.
    h.query_all_by_role_and_label(Role::RadioButton, "Studio")
        .next()
        .unwrap()
        .click();
    h.run_steps(3);
    assert_eq!(h.state().prefs.interface_layout, "studio");
    assert!(h.state().regions.unwrap().docked());
}

#[test]
fn studio_docks_browser_and_properties_outside_the_viewport() {
    let mut h = heli("studio");
    h.run_steps(2);
    let r = h.state().regions.unwrap();
    let (left, right) = (r.left.unwrap(), r.right.unwrap());
    assert!(left.right() <= r.view.left() && r.view.right() <= right.left());
    // Animate adds the timeline under all three.
    h.get_by_role_and_label(Role::Button, "Animate").click();
    h.run_steps(4);
    let r2 = h.state().regions.unwrap();
    assert!(r2.view.bottom() < r.view.bottom());
}

/// Writes desktop/docs/layout-{default,studio}-{build,animate}.png when BM_SCREENSHOTS is set.
#[test]
fn layout_screenshots() {
    if std::env::var_os("BM_SCREENSHOTS").is_none() {
        return;
    }
    let docs = concat!(env!("CARGO_MANIFEST_DIR"), "/../../docs");
    let mut h = heli("studio");
    run(h.state_mut(), "app.settings");
    h.state_mut().settings.section = 1;
    h.run_steps(6);
    h.render()
        .unwrap()
        .save(format!("{docs}/layout-settings.png"))
        .unwrap();
    let mut h = heli("studio");
    h.get_by_role_and_label(Role::Tab, "Models").click(); // hide the Browser
    h.get_by_role_and_label(Role::Button, "Look Panel").click();
    h.run_steps(8);
    h.render()
        .unwrap()
        .save(format!("{docs}/layout-studio-look.png"))
        .unwrap();
    for layout in ["default", "studio"] {
        let mut h = heli(layout);
        h.run_steps(6);
        h.render()
            .unwrap()
            .save(format!("{docs}/layout-{layout}-build.png"))
            .unwrap();
        h.get_by_role_and_label(Role::Button, "Animate").click();
        h.run_steps(8);
        h.render()
            .unwrap()
            .save(format!("{docs}/layout-{layout}-animate.png"))
            .unwrap();
    }
}

#[test]
fn left_rail_picks_the_browser_tab_and_hides_it() {
    let mut h = heli("studio");
    h.get_by_role_and_label(Role::Tab, "Steps").click();
    h.run_steps(3);
    assert_eq!(h.state().browser_tab, 1);
    assert!(h.state().regions.unwrap().left.is_some());
    // The active tab again hides the column, and the viewport takes its room.
    let before = h.state().regions.unwrap().view.width();
    h.get_by_role_and_label(Role::Tab, "Steps").click();
    h.run_steps(3);
    let r = h.state().regions.unwrap();
    assert!(r.left.is_none());
    assert!(r.view.width() > before);
    // Any tab brings it back.
    h.get_by_role_and_label(Role::Tab, "Models").click();
    h.run_steps(3);
    assert_eq!(h.state().browser_tab, 0);
    assert!(h.state().regions.unwrap().left.is_some());
}

#[test]
fn right_rail_opens_editors_and_properties_takes_back_the_column() {
    let mut h = heli("studio");
    h.get_by_role_and_label(Role::Button, "Look Panel").click();
    h.run_steps(3);
    assert!(brickmotion::chrome::look_panel::is_open(h.state()));
    h.get_by_role_and_label(Role::Button, "Properties Panel")
        .click();
    h.run_steps(3);
    assert!(!brickmotion::chrome::look_panel::is_open(h.state()));
    assert!(h.state().regions.unwrap().right.is_some());
    // Properties again hides the column.
    h.get_by_role_and_label(Role::Button, "Properties Panel")
        .click();
    h.run_steps(3);
    assert!(h.state().regions.unwrap().right.is_none());
    // An editor opened from anywhere brings it back.
    assert!(run(h.state_mut(), "view.look"));
    h.run_steps(3);
    assert!(h.state().regions.unwrap().right.is_some());
}

#[test]
fn animate_shows_the_tool_strip() {
    let mut h = heli("studio");
    assert!(h.state().regions.unwrap().strip.is_none());
    h.get_by_role_and_label(Role::Button, "Animate").click();
    h.run_steps(4);
    assert!(h.state().regions.unwrap().strip.is_some());
    assert!(
        h.query_by_role_and_label(Role::Button, "Camera Key")
            .is_some()
    );
}
