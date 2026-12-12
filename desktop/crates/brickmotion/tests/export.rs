// File exports (LDraw, Plan, a submodel's project or LDraw) and Copy Viewport Image.
use std::path::{Path, PathBuf};

use brickmotion::{BrickMotionApp, FileExport, run};
use egui_kittest::Harness;
use egui_kittest::kittest::Queryable;

const HELI: &str = concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../../../samples/helicopter/helicopter.mpd"
);
const SUB: &str = "helicopter - underside 1.ldr";

fn app() -> Harness<'static, BrickMotionApp> {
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
    h
}

fn temp(name: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("bm-export-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

fn finish(h: &mut Harness<'static, BrickMotionApp>, path: &Path) {
    h.state_mut().finish_export(path.to_path_buf());
    h.run_steps(2);
}

#[test]
fn export_ldraw_writes_mpd() {
    let mut h = app();
    assert!(run(h.state_mut(), "file.export_ldraw"));
    let req = h
        .state()
        .dialog_requests
        .last()
        .cloned()
        .expect("a save panel");
    assert_eq!(req.kind, "export");
    assert_eq!(req.suggested.as_deref(), Some("helicopter.mpd"));
    let file = temp("ldraw").join("out.mpd");
    finish(&mut h, &file);
    let text = std::fs::read_to_string(&file).unwrap();
    assert!(text.starts_with("0 FILE"));
    assert_eq!(text, h.state().session().mpd_bytes());
}

#[test]
fn export_plan_writes_json() {
    let mut h = app();
    assert!(run(h.state_mut(), "file.export_plan"));
    let req = h
        .state()
        .dialog_requests
        .last()
        .cloned()
        .expect("a save panel");
    assert!(
        req.suggested
            .as_deref()
            .is_some_and(|s| s.ends_with(".plan.json")),
        "{req:?}"
    );
    let file = temp("plan").join("out.plan.json");
    finish(&mut h, &file);
    let text = std::fs::read_to_string(&file).unwrap();
    assert!(text.contains("\"brickmotion-plan\""));
}

#[test]
fn row_menu_exports_submodel_project() {
    let mut h = app();
    let row = h.get_by_label("helicopter - underside 1.ldr").rect();
    h.event(egui::Event::PointerMoved(row.center()));
    h.step();
    h.event(egui::Event::PointerButton {
        pos: row.center(),
        button: egui::PointerButton::Secondary,
        pressed: true,
        modifiers: egui::Modifiers::NONE,
    });
    h.step();
    h.event(egui::Event::PointerButton {
        pos: row.center(),
        button: egui::PointerButton::Secondary,
        pressed: false,
        modifiers: egui::Modifiers::NONE,
    });
    h.run_steps(3);
    h.get_by_label("Export").hover();
    h.run_steps(3);
    assert!(
        h.query_by_label("LDraw…").is_some(),
        "the row menu offers LDraw"
    );
    h.get_by_label("Project…").click();
    h.run_steps(3);
    let req = h
        .state()
        .dialog_requests
        .last()
        .cloned()
        .expect("a save panel");
    assert_eq!(
        req.suggested.as_deref(),
        Some("helicopter - underside 1.brickmotion")
    );
    let file = temp("sub").join("sub.brickmotion");
    finish(&mut h, &file);
    let mut s = bm::Session::new();
    s.open(&file).expect("the submodel project opens");
    assert_eq!(s.piece_count(), 32);
}

#[test]
fn export_refused_after_document_changed() {
    let mut h = app();
    h.state_mut()
        .export_bytes(FileExport::SubmodelLdraw, Some(SUB));
    let generation = h.state().session().generation();
    assert!(run(h.state_mut(), "file.new"));
    h.run_steps(3);
    assert_ne!(h.state().session().generation(), generation);
    let file = temp("changed").join("sub.mpd");
    finish(&mut h, &file);
    assert!(!file.exists(), "nothing is written");
    let notice = h.state().notices.last().expect("an error notice");
    assert_eq!(
        notice.detail(),
        "The submodel changed before the export finished."
    );
}

#[test]
fn copy_viewport_puts_png_on_clipboard() {
    if !bm::metal_available() {
        return;
    }
    let mut h = app();
    h.run_steps(10);
    assert!(run(h.state_mut(), "edit.copy_viewport"));
    let (w, hgt, rgba) = h
        .state()
        .clipboard_image
        .clone()
        .expect("an image on the clipboard");
    assert!(w > 100 && hgt > 100);
    assert_eq!(rgba.len(), w * hgt * 4);
}

// ---- Export Movie (Task 8) ----

use bm::export::{
    MovieCamera, MovieDevice, MovieQuality, MovieSource, VideoTarget, movie_arguments,
    movie_summary,
};
use brickmotion::chrome::export_movie::{self, CameraPick};
use brickmotion::render_queue::{Helpers, RenderQueue};

/// Swaps the app's queue for one that runs `body` as both helpers.
fn script_queue(h: &mut Harness<'static, BrickMotionApp>, dir: &Path, body: &str) {
    use std::os::unix::fs::PermissionsExt;
    let script = dir.join("helper.sh");
    std::fs::write(&script, format!("#!/bin/sh\n{body}\n")).unwrap();
    std::fs::set_permissions(&script, std::fs::Permissions::from_mode(0o755)).unwrap();
    h.state_mut().queue = RenderQueue::load(
        dir.join("queue.json"),
        Helpers {
            still: script.clone(),
            movie: script,
        },
    );
}

fn settle_queue(h: &mut Harness<'static, BrickMotionApp>) {
    let start = std::time::Instant::now();
    while h.state_mut().queue.poll() {
        assert!(
            start.elapsed() < std::time::Duration::from_secs(30),
            "{:?}",
            h.state().queue.jobs()
        );
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    h.run_steps(2);
}

/// The helper writes its options (everything after `--out <file>`), one a line.
const ARGS: &str = "out=\"$4\"\nshift 4\nprintf '%s\\n' \"$@\" > \"$out\"";

fn click_label(h: &mut Harness<'static, BrickMotionApp>, label: &str) {
    h.get_by_label(label).scroll_to_me();
    h.run_steps(20);
    h.get_by_label(label).click();
    h.run_steps(3);
}

#[test]
fn export_movie_queues_build_job() {
    let mut h = app();
    let dir = temp("movie-build");
    script_queue(&mut h, &dir, ARGS);
    assert!(run(h.state_mut(), "output.export_movie"));
    h.run_steps(3);
    assert!(h.query_by_label("Export Video panel").is_some());
    {
        let m = &mut h.state_mut().movie;
        m.source = MovieSource::Build;
        m.quality = MovieQuality::High;
        m.fps = 24;
    }
    h.run_steps(2);
    let choice = export_movie::choice(h.state(), &[]);
    assert_eq!(choice.fps, 24);
    click_label(&mut h, "Continue…");
    let req = h
        .state()
        .dialog_requests
        .last()
        .cloned()
        .expect("a save panel");
    assert_eq!(req.kind, "movie");
    assert_eq!(req.suggested.as_deref(), Some("helicopter – Build.mp4"));
    let dest = dir.join("film.mp4");
    h.state_mut().finish_movie(dest.clone());
    h.run_steps(2);
    settle_queue(&mut h);
    let lines: Vec<String> = std::fs::read_to_string(&dest)
        .unwrap()
        .lines()
        .map(str::to_owned)
        .collect();
    // Recorded snap samples come from the support folder; the engine has no default for it.
    let mut expected = movie_arguments(&choice);
    expected.extend([
        "--recordings".to_owned(),
        brickmotion::support::snap_recordings()
            .display()
            .to_string(),
    ]);
    assert_eq!(lines, expected);
    assert_eq!(h.state().queue.jobs()[0].summary, movie_summary(&choice));
    assert!(
        h.query_by_label("Video Exported").is_some(),
        "the panel follows its job"
    );
}

#[test]
fn quality_menu_offers_the_h265_options() {
    let mut h = app();
    let dir = temp("movie-hevc");
    script_queue(&mut h, &dir, ARGS);
    assert!(run(h.state_mut(), "output.export_movie"));
    h.run_steps(3);
    for (title, codec) in [("High H.265", "hevc"), ("Master H.265", "hevc-master")] {
        click_label(&mut h, "Quality");
        click_label(&mut h, title);
        assert_eq!(h.state().movie.quality.title(), title);
        let args = movie_arguments(&export_movie::choice(h.state(), &[]));
        assert!(args.windows(2).any(|w| w == ["--codec", codec]), "{args:?}");
        assert!(!args.iter().any(|a| a == "--bitrate"));
    }
}

#[test]
fn android_offers_only_h264_and_is_remembered() {
    let mut h = app();
    let dir = temp("movie-android");
    script_queue(&mut h, &dir, ARGS);
    assert!(run(h.state_mut(), "output.export_movie"));
    h.run_steps(3);
    click_label(&mut h, "Quality");
    click_label(&mut h, "Master H.265");
    click_label(&mut h, "Plays On");
    click_label(&mut h, "Android");
    h.run_steps(2);
    // The H.265 quality it had does not play there: High takes its place, and H.265 is not offered.
    assert_eq!(h.state().movie.device, MovieDevice::Android);
    assert_eq!(h.state().movie.quality, MovieQuality::High);
    click_label(&mut h, "Quality");
    assert!(h.query_by_label("Master H.265").is_none());
    assert!(h.query_by_label("High H.265").is_none());
    let args = movie_arguments(&export_movie::choice(h.state(), &[]));
    assert!(!args.iter().any(|a| a == "--codec"), "{args:?}");
    h.state_mut().finish_movie(dir.join("a.mp4"));
    settle_queue(&mut h);
    assert_eq!(h.state().prefs.movie_device, "Android");
    // Opened again, the panel starts on Android.
    h.state_mut().movie.open = false;
    h.state_mut().movie.device = MovieDevice::Desktop;
    assert!(run(h.state_mut(), "output.export_movie"));
    h.run_steps(3);
    assert_eq!(h.state().movie.device, MovieDevice::Android);
}

#[test]
fn camera_choice_is_remembered() {
    if !bm::metal_available() {
        return;
    }
    let mut h = app();
    h.run_steps(5);
    let dir = temp("movie-camera");
    script_queue(&mut h, &dir, ARGS);
    assert!(run(h.state_mut(), "output.export_movie"));
    h.run_steps(3);
    assert!(h.state().movie.angles.present, "the viewport has an angle");
    h.state_mut().movie.camera = CameraPick::Viewport;
    h.state_mut().finish_movie(dir.join("a.mp4"));
    settle_queue(&mut h);
    assert_eq!(h.state().session().export_camera(), "buildView");
    // Opened again, the panel starts on the remembered camera.
    h.state_mut().movie.open = false;
    assert!(run(h.state_mut(), "output.export_movie"));
    h.run_steps(3);
    assert_eq!(h.state().movie.camera, CameraPick::Viewport);
}

#[test]
fn track_disabled_for_batch() {
    if !bm::metal_available() {
        return;
    }
    let mut h = app();
    h.run_steps(5);
    let view = h.state_mut().doc.viewport().unwrap().capture_scene_camera();
    let c = h.state_mut().doc.session().add_camera_key(
        bm::camera::CameraClock::Build,
        0.0,
        &view,
        30.0,
        10.0,
    );
    assert!(c.refused.is_none());
    assert!(run(h.state_mut(), "output.export_movie"));
    h.run_steps(3);
    h.state_mut().movie.source = MovieSource::Build;
    assert!(
        export_movie::allows_track(h.state()),
        "one video of a keyed build may use its track"
    );
    h.state_mut().movie.open = false;
    assert!(run(h.state_mut(), "file.export_submodels"));
    h.run_steps(3);
    assert!(
        !h.state().movie.targets.is_empty(),
        "submodel videos are a batch"
    );
    h.state_mut().movie.camera = CameraPick::Track;
    assert!(!export_movie::allows_track(h.state()));
    assert_eq!(
        export_movie::choice(h.state(), &[]).camera,
        MovieCamera::Director
    );
}

#[test]
fn batch_names_never_replace_files() {
    let mut h = app();
    let dir = temp("movie-batch");
    script_queue(&mut h, &dir, "printf x > \"$4\"");
    std::fs::write(dir.join("Wing L – Build.mp4"), "keep").unwrap();
    assert!(run(h.state_mut(), "file.export_submodels"));
    h.run_steps(3);
    h.state_mut().movie.source = MovieSource::Build;
    h.state_mut().movie.targets = vec![
        VideoTarget {
            title: "Wing/L".into(),
            path: vec![SUB.into()],
        },
        VideoTarget {
            title: "Wing:L".into(),
            path: vec![SUB.into()],
        },
    ];
    h.run_steps(2);
    click_label(&mut h, "Choose Folder…");
    assert_eq!(
        h.state().dialog_requests.last().map(|r| r.kind),
        Some("movie_folder")
    );
    h.state_mut().finish_movie(dir.clone());
    settle_queue(&mut h);
    let mut names: Vec<String> = h
        .state()
        .queue
        .jobs()
        .iter()
        .map(|j| {
            j.destination
                .file_name()
                .unwrap()
                .to_string_lossy()
                .into_owned()
        })
        .collect();
    names.sort();
    assert_eq!(names, ["Wing L – Build 2.mp4", "Wing L – Build 3.mp4"]);
    assert_eq!(
        std::fs::read_to_string(dir.join("Wing L – Build.mp4")).unwrap(),
        "keep"
    );
    assert!(
        h.query_by_label("Render Queue panel").is_some(),
        "a batch shows the queue"
    );
}

#[test]
fn queued_job_ignores_later_edits() {
    let mut h = app();
    let dir = temp("movie-snapshot");
    script_queue(&mut h, &dir, "sleep 0.3\ncp \"$2\" \"$4\"");
    let pieces = h.state().session().piece_count();
    assert!(run(h.state_mut(), "output.export_movie"));
    h.run_steps(3);
    let dest = dir.join("film.mp4");
    h.state_mut().finish_movie(dest.clone());
    assert!(run(h.state_mut(), "edit.select_all"));
    assert!(run(h.state_mut(), "edit.delete"));
    h.run_steps(2);
    assert_ne!(
        h.state().session().piece_count(),
        pieces,
        "the document changed"
    );
    settle_queue(&mut h);
    let copy = dir.join("queued.brickmotion");
    std::fs::rename(&dest, &copy).unwrap();
    let mut s = bm::Session::new();
    s.open(&copy).expect("the queued project opens");
    assert_eq!(
        s.piece_count(),
        pieces,
        "the job has the project as it was when queued"
    );
}

#[test]
fn include_in_exports_switch_sets_default() {
    let mut h = app();
    let was = h.state().session().snap_mix().enabled;
    h.state_mut().properties_page = brickmotion::chrome::properties::Page::SnapSound;
    h.run_steps(3);
    let r = h.get_by_role_and_label(egui::accesskit::Role::Switch, "Include in exports");
    r.scroll_to_me();
    h.run_steps(20);
    h.get_by_role_and_label(egui::accesskit::Role::Switch, "Include in exports")
        .click();
    h.run_steps(3);
    assert_eq!(h.state().session().snap_mix().enabled, !was);
    h.state_mut().properties_page = brickmotion::chrome::properties::Page::Inspector;
    assert!(run(h.state_mut(), "output.export_movie"));
    h.run_steps(3);
    assert_eq!(h.state().movie.include_snap_audio, !was);
}

#[test]
fn logo_copy_survives_source_delete() {
    let mut h = app();
    let dir = temp("logo");
    let src = dir.join("mark.png");
    image::RgbaImage::from_pixel(4, 4, image::Rgba([255, 0, 0, 255]))
        .save(&src)
        .unwrap();
    let copy = h.state_mut().choose_logo(&src).expect("the logo is copied");
    std::fs::remove_file(&src).unwrap();
    assert!(copy.exists());
    assert!(copy.starts_with(h.state().support.dir.join("Video Logos")));
    assert!(
        copy.file_name()
            .unwrap()
            .to_string_lossy()
            .starts_with("Logo-")
    );
    assert!(h.state().prefs.video_logo_enabled);
    let choice = export_movie::choice(h.state(), &[]);
    assert_eq!(choice.logo, copy.to_string_lossy());
    std::fs::write(dir.join("bad.png"), "not an image").unwrap();
    assert_eq!(
        h.state_mut().choose_logo(&dir.join("bad.png")),
        Err("The image could not be read. Choose a PNG, JPEG, HEIC or TIFF file.".to_owned())
    );
    assert_eq!(
        brickmotion::logo::current(&h.state().support, &h.state().prefs),
        Some(copy),
        "a failed choice keeps the logo"
    );
}

/// With a submodel open, one video films that submodel (the Build the timeline shows), not the
/// whole file.
#[test]
fn export_movie_films_the_open_submodel() {
    let mut h = app();
    let dir = temp("movie-focused");
    script_queue(&mut h, &dir, ARGS);
    let path = bm::export::submodel_video_targets(h.state().session(), None)
        .into_iter()
        .find(|t| t.path.last().map(String::as_str) == Some(SUB))
        .expect("the submodel")
        .path;
    h.state_mut().focus_submodel(&path);
    h.run_steps(2);
    assert_eq!(h.state().session().focus_path(), path);
    assert!(run(h.state_mut(), "output.export_movie"));
    h.run_steps(3);
    h.state_mut().movie.source = MovieSource::Build;
    h.run_steps(2);
    assert!(h.state().movie.targets.is_empty(), "one video, not a batch");
    assert_eq!(export_movie::movie_model(h.state()), path);
    click_label(&mut h, "Continue…");
    let req = h.state().dialog_requests.last().cloned().expect("a save panel");
    assert_eq!(
        req.suggested.as_deref(),
        Some("helicopter - underside 1 – Build.mp4"),
        "named after the submodel"
    );
    let dest = dir.join("film.mp4");
    h.state_mut().finish_movie(dest.clone());
    h.run_steps(2);
    settle_queue(&mut h);
    let lines: Vec<String> = std::fs::read_to_string(&dest)
        .unwrap()
        .lines()
        .map(str::to_owned)
        .collect();
    let mut expected = Vec::new();
    for model in &path {
        expected.extend(["--model".to_owned(), model.clone()]);
    }
    assert!(
        lines.windows(expected.len()).any(|w| w == expected.as_slice()),
        "the helper opens the submodel: {lines:?}"
    );
}

#[test]
fn row_menu_exports_submodel_video() {
    let mut h = app();
    let row = h.get_by_label(SUB).rect();
    h.event(egui::Event::PointerMoved(row.center()));
    h.step();
    h.event(egui::Event::PointerButton {
        pos: row.center(),
        button: egui::PointerButton::Secondary,
        pressed: true,
        modifiers: egui::Modifiers::NONE,
    });
    h.step();
    h.event(egui::Event::PointerButton {
        pos: row.center(),
        button: egui::PointerButton::Secondary,
        pressed: false,
        modifiers: egui::Modifiers::NONE,
    });
    h.run_steps(3);
    // The approved P3 row menu: Export › Video…, Project…, LDraw….
    h.get_by_label("Export").hover();
    h.run_steps(3);
    let items: Vec<String> = h
        .query_all_by_role(egui::accesskit::Role::Button)
        .filter_map(|n| {
            use egui_kittest::kittest::NodeT;
            n.accesskit_node().label()
        })
        .filter(|l| ["Video…", "Project…", "LDraw…"].contains(&l.as_str()))
        .collect();
    assert_eq!(
        items,
        ["Video…", "Project…", "LDraw…"],
        "the approved row menu"
    );
    h.get_by_label("Video…").click();
    h.run_steps(3);
    let m = &h.state().movie;
    assert!(m.open);
    assert_eq!(m.targets.len(), 1);
    assert_eq!(m.targets[0].title, "helicopter - underside 1");
    assert_eq!(m.targets[0].path.last().map(String::as_str), Some(SUB));
}

#[test]
#[ignore = "writes a screenshot for review"]
fn movie_screenshot() {
    let mut h = app();
    assert!(run(h.state_mut(), "output.export_movie"));
    h.run_steps(10);
    let image = h.render().expect("render");
    image
        .save(std::env::var("MOVIE_SHOT").unwrap_or("/tmp/movie.png".into()))
        .unwrap();
}

/// The Tracing row (Half / Full) of a Real-Time Path Traced project at 4K: MOVIE_PROJECT names the project.
#[test]
#[ignore = "writes a screenshot for review"]
fn movie_tracing_screenshot() {
    let project = std::env::var("MOVIE_PROJECT").unwrap_or(HELI.into());
    let mut h = Harness::builder()
        .with_size([1440.0, 900.0])
        .build_eframe(move |cc| {
            let mut app = BrickMotionApp::new_for_test_cc(cc, Some(project.into()));
            app.wait_loaded();
            app.dialogs_off();
            app.prefs.auto_plan = false;
            app
        });
    h.run_steps(3);
    assert!(run(h.state_mut(), "output.export_movie"));
    h.run_steps(3);
    h.state_mut().movie.resolution = bm::export::MovieResolution::Large;
    h.run_steps(10);
    if std::env::var("MOVIE_OPEN").is_ok() {
        h.get_by_label("Tracing").click();
        h.run_steps(5);
    }
    let image = h.render().expect("render");
    image
        .save(std::env::var("MOVIE_SHOT").unwrap_or("/tmp/movie.png".into()))
        .unwrap();
}

// ---- Export Still (Task 9) ----

use bm::export::{still_arguments, still_summary};
use brickmotion::chrome::export_still::{self, StillCamera};
use brickmotion::render_queue::{JobStatus, Operation};

#[test]
fn export_still_queues_bmexport() {
    let mut h = app();
    let dir = temp("still");
    script_queue(
        &mut h,
        &dir,
        "out=\"$4\"\nop=\"$1\"\nshift 4\n{ echo \"$op\"; printf '%s\\n' \"$@\"; } > \"$out\"",
    );
    assert!(run(h.state_mut(), "output.export_still"));
    h.run_steps(3);
    assert!(h.query_by_label("Export Still panel").is_some());
    h.state_mut().still.quality = bm::export::StillQuality::Draft;
    h.run_steps(2);
    click_label(&mut h, "Continue…");
    let req = h
        .state()
        .dialog_requests
        .last()
        .cloned()
        .expect("a save panel");
    assert_eq!(req.kind, "still");
    assert_eq!(req.suggested.as_deref(), Some("helicopter – Landscape.png"));
    let choice = export_still::choice(h.state());
    let dest = dir.join("cover.png");
    h.state_mut().finish_still(dest.clone());
    h.run_steps(3);
    assert!(
        h.query_by_label("Render Queue panel").is_some(),
        "queueing shows the queue"
    );
    assert!(h.query_by_label("Export Still panel").is_none());
    settle_queue(&mut h);
    let lines: Vec<String> = std::fs::read_to_string(&dest)
        .unwrap()
        .lines()
        .map(str::to_owned)
        .collect();
    assert_eq!(lines[0], "still", "bmexport's still command");
    assert_eq!(
        lines[1..],
        still_arguments(&choice, &h.state().session().render_look())[..]
    );
    assert_eq!(
        h.state().queue.jobs()[0].summary,
        still_summary(&choice, false)
    );
    let _ = Operation::Still;
}

/// With a submodel open, the still pictures that submodel on its own, not the whole file.
#[test]
fn export_still_pictures_the_open_submodel() {
    let mut h = app();
    let dir = temp("still-focused");
    // The helper copies the project it was given ($2) to the output.
    script_queue(&mut h, &dir, "cp \"$2\" \"$4\"");
    let path = bm::export::submodel_video_targets(h.state().session(), None)
        .into_iter()
        .find(|t| t.path.last().map(String::as_str) == Some(SUB))
        .expect("the submodel")
        .path;
    h.state_mut().focus_submodel(&path);
    h.run_steps(2);
    assert!(run(h.state_mut(), "output.export_still"));
    h.run_steps(3);
    click_label(&mut h, "Continue…");
    let req = h.state().dialog_requests.last().cloned().expect("a save panel");
    assert_eq!(
        req.suggested.as_deref(),
        Some("helicopter - underside 1 – Landscape.png"),
        "named after the submodel"
    );
    let dest = dir.join("cover.png");
    h.state_mut().finish_still(dest.clone());
    h.run_steps(3);
    settle_queue(&mut h);
    // Projects are compared without their savedAt time.
    let json = |b: &[u8]| {
        let mut v: serde_json::Value = serde_json::from_slice(b).unwrap();
        v.as_object_mut().unwrap().remove("savedAt");
        v
    };
    let sent = json(&std::fs::read(&dest).unwrap());
    let s = h.state().session();
    let sub = json(s.submodel_project_bytes(&s.focused()).as_bytes());
    assert_eq!(sent, sub, "the submodel on its own");
    assert_ne!(sent, json(&s.project_bytes()), "not the whole file");
}

#[test]
fn still_logo_stamps_before_move() {
    let mut h = app();
    let dir = temp("still-logo");
    let white = dir.join("white.png");
    image::RgbaImage::from_pixel(640, 360, image::Rgba([255, 255, 255, 255]))
        .save(&white)
        .unwrap();
    let mark = dir.join("mark.png");
    image::RgbaImage::from_pixel(64, 64, image::Rgba([255, 0, 0, 255]))
        .save(&mark)
        .unwrap();
    h.state_mut().choose_logo(&mark).unwrap();
    script_queue(&mut h, &dir, &format!("cp '{}' \"$4\"", white.display()));
    assert!(run(h.state_mut(), "output.export_still"));
    h.run_steps(3);
    assert!(h.state().still.show_logo, "a chosen logo starts on");
    let dest = dir.join("cover.png");
    h.state_mut().finish_still(dest.clone());
    settle_queue(&mut h);
    assert_eq!(h.state().queue.jobs()[0].status, JobStatus::Complete);
    assert!(h.state().queue.jobs()[0].summary.ends_with(" · Logo"));
    let out = image::open(&dest).unwrap().to_rgba8();
    assert_eq!(out.dimensions(), (640, 360));
    assert!(
        out.pixels().any(|p| p[0] > 200 && p[1] < 80 && p[2] < 80),
        "the logo is drawn over the still"
    );
}

#[test]
fn automatic_framing_drops_angles() {
    if !bm::metal_available() {
        return;
    }
    let mut h = app();
    h.run_steps(5);
    assert!(run(h.state_mut(), "output.export_still"));
    h.run_steps(3);
    assert_eq!(
        h.state().still.camera,
        StillCamera::Viewport,
        "the viewport's angle is the default"
    );
    let look = h.state().session().render_look();
    assert!(
        still_arguments(&export_still::choice(h.state()), &look)
            .iter()
            .any(|a| a == "--azimuth")
    );
    h.state_mut().still.camera = StillCamera::Automatic;
    let args = still_arguments(&export_still::choice(h.state()), &look);
    assert!(
        !args
            .iter()
            .any(|a| a == "--azimuth" || a == "--elevation" || a == "--fov"),
        "{args:?}"
    );
}

/// The real still helper: `bmexport still` path traces a Draft picture.
#[test]
fn still_helper_renders_a_png() {
    if std::env::var("BM_SLOW").as_deref() != Ok("1") {
        return;
    }
    let dir = temp("still-real");
    let helpers = Helpers::locate();
    assert!(
        helpers.still.exists(),
        "build bmexport first: {}",
        helpers.still.display()
    );
    let mut s = bm::Session::new();
    s.open(Path::new(HELI)).expect("the helicopter opens");
    let choice = bm::export::StillChoice {
        quality: bm::export::StillQuality::Draft,
        ..Default::default()
    };
    let mut args = still_arguments(&choice, &s.render_look());
    let at = args.iter().position(|a| a == "--size").unwrap();
    args[at + 1] = "192x108".into();
    let mut q = RenderQueue::load(dir.join("queue.json"), helpers);
    let dest = dir.join("still.png");
    let library = bm::ldraw_directory().unwrap_or_default();
    q.enqueue(
        s.project_bytes(),
        Operation::Still,
        args,
        &library,
        dest.clone(),
        "Still".into(),
        None,
    )
    .unwrap();
    let start = std::time::Instant::now();
    while q.poll() {
        assert!(start.elapsed() < std::time::Duration::from_secs(300));
        std::thread::sleep(std::time::Duration::from_millis(50));
    }
    assert_eq!(q.jobs()[0].status, JobStatus::Complete);
    assert_eq!(
        image::open(&dest).unwrap().to_rgba8().dimensions(),
        (192, 108)
    );
}

// ---- Record Viewport (Task 10) ----

fn step_at(h: &mut Harness<'static, BrickMotionApp>, time: f64) {
    h.input_mut().time = Some(time);
    h.step();
}

fn record_title(h: &Harness<'static, BrickMotionApp>) -> String {
    brickmotion::commands::title(brickmotion::find("view.record").unwrap(), &h.state().ctx())
}

#[test]
fn record_viewport_writes_frames() {
    if !bm::metal_available() {
        return;
    }
    let mut h = app();
    h.run_steps(5);
    step_at(&mut h, 100.0);
    assert!(run(h.state_mut(), "view.record"));
    for i in 1..=20 {
        step_at(&mut h, 100.0 + f64::from(i) / 30.0);
    }
    assert!(run(h.state_mut(), "view.record"), "the same command stops");
    let req = h
        .state()
        .dialog_requests
        .last()
        .cloned()
        .expect("a save panel");
    assert_eq!(req.kind, "recording");
    assert_eq!(req.suggested.as_deref(), Some("helicopter Viewport.mp4"));
    let dest = temp("record").join("take.mp4");
    h.state_mut().finish_recording(dest.clone());
    let frames = bm::recorder::frame_count(&dest).expect("a movie");
    assert!((18..=21).contains(&frames), "{frames} frames");
}

#[test]
fn record_title_toggles() {
    if !bm::metal_available() {
        return;
    }
    let mut h = app();
    h.run_steps(5);
    assert_eq!(record_title(&h), "Record Viewport");
    h.state_mut().set_workspace(brickmotion::Workspace::Animate);
    h.state_mut().ribbon_tab = "Output";
    h.run_steps(3);
    h.get_by_label("Record Viewport").click();
    h.run_steps(4);
    assert_eq!(record_title(&h), "Stop Recording Viewport");
    assert!(
        h.query_by_label("Stop recording").is_some(),
        "the recording chip"
    );
    h.get_by_label("Stop recording").click();
    h.run_steps(2);
    assert_eq!(record_title(&h), "Record Viewport");
    assert!(h.query_by_label("Stop recording").is_none());
    assert_eq!(
        h.state().dialog_requests.last().map(|r| r.kind),
        Some("recording")
    );
}

#[test]
fn record_fits_frames_after_resize() {
    if !bm::metal_available() {
        return;
    }
    let mut h = app();
    h.run_steps(5);
    step_at(&mut h, 10.0);
    assert!(run(h.state_mut(), "view.record"));
    let size = h.state().recording_size().expect("recording");
    for i in 1..=5 {
        step_at(&mut h, 10.0 + f64::from(i) / 30.0);
    }
    h.set_size(egui::vec2(1200.0, 860.0));
    for i in 6..=12 {
        step_at(&mut h, 10.0 + f64::from(i) / 30.0);
    }
    assert_eq!(
        h.state().recording_size(),
        Some(size),
        "the movie keeps its first size"
    );
    assert_ne!(
        (
            h.state().viewport_frame_size().0,
            h.state().viewport_frame_size().1
        ),
        size,
        "the view did change"
    );
    assert!(run(h.state_mut(), "view.record"));
    let dest = temp("record-resize").join("take.mp4");
    h.state_mut().finish_recording(dest.clone());
    assert!(bm::recorder::frame_count(&dest).is_some_and(|n| n >= 10));
}

/// The milestone's screenshots: `M6_SHOTS=<folder> cargo test --test export m6_screenshots -- --ignored`.
#[test]
#[ignore = "writes screenshots for review"]
fn m6_screenshots() {
    let out = PathBuf::from(std::env::var("M6_SHOTS").unwrap_or("/tmp".into()));
    let shot = |h: &mut Harness<'static, BrickMotionApp>, name: &str| {
        h.run_steps(10);
        h.render().expect("render").save(out.join(name)).unwrap();
    };
    let mut h = app();
    assert!(run(h.state_mut(), "view.look"));
    shot(&mut h, "m6-look.png");

    let mut h = app();
    assert!(run(h.state_mut(), "output.export_movie"));
    shot(&mut h, "m6-export-movie.png");

    let mut h = app();
    assert!(run(h.state_mut(), "output.export_still"));
    shot(&mut h, "m6-export-still.png");

    let mut h = app();
    let dir = temp("shots");
    script_queue(
        &mut h,
        &dir,
        "case \"$6\" in *Fail*) echo 'The scene could not be read.'; exit 1;; *Slow*) echo 'frame 37 120'; sleep 30;; esac\nprintf x > \"$4\"",
    );
    for name in [
        "Helicopter – Build.mp4",
        "Cover – Square.png",
        "Fail – Turntable.mp4",
    ] {
        let options = vec!["--name".into(), name.into()];
        h.state_mut()
            .queue
            .enqueue(
                vec![],
                Operation::Movie,
                options,
                Path::new("/lib"),
                dir.join(name),
                "1920 × 1080 · 30 fps · Standard".into(),
                None,
            )
            .unwrap();
    }
    settle_queue(&mut h);
    for name in ["Slow – Keyframes.mp4", "Waiting – Build.mp4"] {
        let options = vec!["--name".into(), name.into()];
        h.state_mut()
            .queue
            .enqueue(
                vec![],
                Operation::Movie,
                options,
                Path::new("/lib"),
                dir.join(name),
                "1080 × 1920 · 30 fps · High".into(),
                None,
            )
            .unwrap();
    }
    for _ in 0..50 {
        h.state_mut().queue.poll();
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    assert!(run(h.state_mut(), "output.render_queue"));
    shot(&mut h, "m6-queue.png");
    h.state_mut().queue.stop_for_quit();

    if bm::metal_available() {
        let mut h = app();
        h.run_steps(5);
        step_at(&mut h, 50.0);
        assert!(run(h.state_mut(), "view.record"));
        for i in 1..=40 {
            step_at(&mut h, 50.0 + f64::from(i) / 10.0);
        }
        shot(&mut h, "m6-recording.png");
        h.state_mut().discard_recording();
    }
}

#[test]
fn file_menu_opens_export_panels() {
    let mut h = app();
    assert!(run(h.state_mut(), "file.export_movie"));
    h.run_steps(3);
    assert!(h.state().movie.open && h.state().movie.targets.is_empty());
    assert!(
        run(h.state_mut(), "file.export_movie"),
        "the menu item never closes the panel"
    );
    assert!(h.state().movie.open);
    assert!(run(h.state_mut(), "file.export_still"));
    assert!(run(h.state_mut(), "file.export_still"));
    assert!(h.state().still.open, "the menu item never closes the panel");
}

/// The floating editors stack below the axis navigator in the top-right corner, never over it.
#[test]
fn floating_panels_clear_axis_navigator() {
    for (cmd, panel) in [
        ("output.export_movie", "Export Video panel"),
        ("output.export_still", "Export Still panel"),
        ("output.render_queue", "Render Queue panel"),
        ("view.look", "Look panel"),
    ] {
        let mut h = app();
        assert!(run(h.state_mut(), cmd), "{cmd}");
        h.run_steps(3);
        // The Top View disc's centre sits 11/64 of the 96-px navigator below its top.
        let top_view = h.get_by_label("Top View").rect();
        let navigator_bottom = top_view.center().y - 11.0 * 1.5 + 96.0;
        let rect = h.get_by_label(panel).rect();
        assert!(
            rect.top() >= navigator_bottom,
            "{panel} top {} overlaps the navigator (bottom {navigator_bottom})",
            rect.top()
        );
    }
}

/// The queue moves on while the window is hidden: eframe then calls only `App::logic`, never `ui`.
#[test]
fn queue_advances_without_drawing() {
    let mut h = app();
    let dir = temp("movie-hidden");
    script_queue(&mut h, &dir, "printf x > \"$4\"");
    assert!(run(h.state_mut(), "file.export_submodels"));
    h.run_steps(3);
    h.state_mut().movie.source = MovieSource::Build;
    h.state_mut().movie.targets = vec![
        VideoTarget {
            title: "One".into(),
            path: vec![SUB.into()],
        },
        VideoTarget {
            title: "Two".into(),
            path: vec![SUB.into()],
        },
    ];
    h.state_mut().finish_movie(dir.clone());
    let ctx = h.ctx.clone();
    let start = std::time::Instant::now();
    while !h
        .state()
        .queue
        .jobs()
        .iter()
        .all(|j| j.status == brickmotion::render_queue::JobStatus::Complete)
    {
        assert!(
            start.elapsed() < std::time::Duration::from_secs(30),
            "{:?}",
            h.state().queue.jobs()
        );
        h.state_mut().tick_background(&ctx);
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    assert_eq!(h.state().queue.jobs().len(), 2);
    assert!(
        h.state().queue.has_waker(),
        "the queue wakes the window instead of being polled"
    );
}

/// The queue outlives documents: with none open, Window › Render Queue still shows it.
#[test]
fn queue_panel_without_document() {
    let mut h = Harness::builder()
        .with_size([1440.0, 900.0])
        .build_eframe(|cc| {
            let mut app = BrickMotionApp::new_for_test_cc(cc, None);
            app.dialogs_off();
            app
        });
    h.run_steps(3);
    assert!(!h.state().has_document);
    assert!(run(h.state_mut(), "output.render_queue"));
    h.run_steps(3);
    assert!(h.query_by_label("Render Queue panel").is_some());
}

fn app_with(model: &Path) -> Harness<'static, BrickMotionApp> {
    let model = model.to_path_buf();
    let mut h = Harness::builder()
        .with_size([1440.0, 900.0])
        .build_eframe(move |cc| {
            let mut app = BrickMotionApp::new_for_test_cc(cc, Some(model.clone()));
            app.wait_loaded();
            app.dialogs_off();
            app.prefs.auto_plan = false;
            app
        });
    h.run_steps(3);
    h
}

/// Swift disables Export All Submodel Videos when there is no submodel to film.
#[test]
fn export_submodels_needs_a_submodel() {
    let dir = temp("no-submodels");
    let model = dir.join("flat.ldr");
    std::fs::write(
        &model,
        "0 Flat\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n1 1 0 -24 0 1 0 0 0 1 0 0 0 1 3001.dat\n",
    )
    .unwrap();
    let mut h = app_with(&model);
    assert!(
        !run(h.state_mut(), "file.export_submodels"),
        "disabled with no submodels"
    );
    h.run_steps(2);
    assert!(!h.state().movie.open);
}

/// The row menu films every selected submodel row when the clicked row is one of them (Swift).
#[test]
fn row_menu_exports_selected_submodels() {
    let dir = temp("two-submodels");
    let model = dir.join("pair.mpd");
    std::fs::write(
        &model,
        "0 FILE main.ldr\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 wing.ldr\n1 16 100 0 0 1 0 0 0 1 0 0 0 1 tail.ldr\n\
         0 FILE wing.ldr\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n\
         0 FILE tail.ldr\n1 1 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n",
    )
    .unwrap();
    let mut h = app_with(&model);
    h.get_by_label("wing.ldr").click();
    h.run_steps(2);
    let tail = h.get_by_label("tail.ldr").rect().center();
    let cmd = egui::Modifiers::COMMAND;
    h.get_by_label("tail.ldr").click_modifiers(cmd);
    h.run_steps(3);
    h.event(egui::Event::PointerMoved(tail));
    h.step();
    assert_eq!(h.state().session().selection_len(), 2, "both rows selected");
    h.event(egui::Event::PointerButton {
        pos: tail,
        button: egui::PointerButton::Secondary,
        pressed: true,
        modifiers: egui::Modifiers::NONE,
    });
    h.step();
    h.event(egui::Event::PointerButton {
        pos: tail,
        button: egui::PointerButton::Secondary,
        pressed: false,
        modifiers: egui::Modifiers::NONE,
    });
    h.run_steps(3);
    h.get_by_label("Export").hover();
    h.run_steps(3);
    h.get_by_label("Video…").click();
    h.run_steps(3);
    let mut titles: Vec<String> = h
        .state()
        .movie
        .targets
        .iter()
        .map(|t| t.title.clone())
        .collect();
    titles.sort();
    assert_eq!(titles, ["tail", "wing"]);
}

/// A logo copy that will not decode is tried once, not on every frame the panel is drawn.
#[test]
fn unreadable_logo_is_read_once() {
    let mut h = app();
    let dir = temp("logo-unreadable");
    let src = dir.join("mark.png");
    image::RgbaImage::from_pixel(4, 4, image::Rgba([255, 0, 0, 255]))
        .save(&src)
        .unwrap();
    let copy = h.state_mut().choose_logo(&src).unwrap();
    std::fs::write(&copy, "no longer an image").unwrap();
    assert!(run(h.state_mut(), "output.export_movie"));
    h.run_steps(10);
    assert_eq!(h.state().movie.logo_reads, 1);
}

/// Choosing a logo converts it off the UI thread; the panel picks the result up when it is ready.
#[test]
fn logo_converts_in_background() {
    let mut h = app();
    let dir = temp("logo-background");
    let src = dir.join("mark.png");
    image::RgbaImage::from_pixel(4, 4, image::Rgba([0, 0, 255, 255]))
        .save(&src)
        .unwrap();
    h.state_mut().start_logo(src.clone());
    assert!(
        h.state().logo_pending(),
        "the conversion runs on its own thread"
    );
    assert!(
        h.state().prefs.video_logo_file.is_empty(),
        "nothing changes until it is done"
    );
    let start = std::time::Instant::now();
    while h.state().logo_pending() {
        assert!(start.elapsed() < std::time::Duration::from_secs(20));
        h.run_steps(1);
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    let copy =
        brickmotion::logo::current(&h.state().support, &h.state().prefs).expect("the logo is set");
    assert!(copy.exists());
    assert!(h.state().prefs.video_logo_enabled);
    std::fs::write(dir.join("bad.png"), "not an image").unwrap();
    h.state_mut().start_logo(dir.join("bad.png"));
    while h.state().logo_pending() {
        h.run_steps(1);
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    assert_eq!(
        brickmotion::logo::current(&h.state().support, &h.state().prefs),
        Some(copy),
        "a failed choice keeps the logo"
    );
    match h.state().notices().last() {
        Some(brickmotion::Notice::Error { title, detail }) => {
            assert_eq!(title, "Couldn't use the logo");
            assert_eq!(
                detail,
                "The image could not be read. Choose a PNG, JPEG, HEIC or TIFF file."
            );
        }
        other => panic!("expected the logo's error notice, got {other:?}"),
    }
}

// A settings page in Properties used to hide every floating editor, so the export commands
// opened a panel nobody could see.
#[test]
fn export_panels_show_over_a_settings_page() {
    let mut h = app();
    for page in ["model.build_settings", "video.staging", "video.snap_sound"] {
        for (command, panel) in [
            ("output.export_movie", "Export Video panel"),
            ("output.export_still", "Export Still panel"),
            ("file.export_movie", "Export Video panel"),
            ("file.export_still", "Export Still panel"),
            ("file.export_submodels", "Export Video panel"),
            ("output.render_queue", "Render Queue panel"),
        ] {
            assert!(run(h.state_mut(), page));
            h.run_steps(3);
            assert!(run(h.state_mut(), command));
            h.run_steps(3);
            assert!(h.query_by_label(panel).is_some(), "{command} over {page}");
        }
    }
}

/// Opening one export after the other leaves the newest one room for its Continue button.
#[test]
fn export_panels_do_not_squeeze_each_other() {
    let mut h = app();
    for command in ["model.look", "file.export_movie", "file.export_still"] {
        assert!(run(h.state_mut(), command));
        h.run_steps(3);
    }
    let (panel, button) = (
        h.get_by_label("Export Still panel").rect(),
        h.get_by_label("Continue…").rect(),
    );
    assert!(
        panel.height() > 200.0 && panel.contains_rect(button),
        "{panel:?} {button:?}"
    );
}

// ---- The output frame ----

#[test]
fn the_output_frame_follows_the_shape_and_puts_the_view_back() {
    if !bm::metal_available() {
        return;
    }
    let mut h = app();
    h.run_steps(5);
    let camera = |h: &mut Harness<'static, BrickMotionApp>| {
        h.state_mut().doc.viewport().expect("a viewport").camera()
    };
    let before = camera(&mut h);
    for command in ["file.export_movie", "file.export_still"] {
        assert!(run(h.state_mut(), command));
        for (shape, aspect) in [
            (bm::export::FrameShape::ALL[0], 16.0 / 9.0),
            (bm::export::FrameShape::ALL[1], 9.0 / 16.0),
        ] {
            h.state_mut().movie.shape = shape;
            h.state_mut().still.shape = shape;
            h.run_steps(5);
            let r = h.state().output_frame.rect().expect("an output frame");
            assert!(
                (r.width() / r.height() - aspect).abs() < 0.01,
                "{command} {r:?}"
            );
        }
    }
    // `bmexport still` takes the turn in radians: degrees filmed the model from the top.
    let args = bm::export::still_arguments(
        &brickmotion::chrome::export_still::choice(h.state()),
        &h.state().session().render_look(),
    );
    let value = |n: &str| {
        args[args.iter().position(|a| a == n).expect(n) + 1]
            .parse::<f64>()
            .unwrap()
    };
    assert!(
        (value("--azimuth") - before.yaw).abs() < 1e-6
            && (value("--elevation") - before.pitch).abs() < 1e-6,
        "{args:?}"
    );
    assert!(
        (value("--fov") - before.vertical_fov.to_degrees()).abs() < 1e-6,
        "{args:?}"
    );
    // Opened over another filming panel, the still still takes the view's own angle of view.
    let a = brickmotion::chrome::export_still::choice(h.state()).angles;
    assert!(
        (a.fov_deg - before.vertical_fov.to_degrees()).abs() < 0.01,
        "{a:?}"
    );
    h.state_mut().still.open = false;
    h.run_steps(3);
    assert!(h.state().output_frame.rect().is_none());
    let after = camera(&mut h);
    assert!(
        (after.distance - before.distance).abs() < 1e-6
            && (after.vertical_fov - before.vertical_fov).abs() < 1e-9,
        "{before:?} {after:?}"
    );
}

/// Writes the view with its frame, and the exporter's own picture, to compare by eye and by number.
#[test]
#[ignore = "needs FRAME_DIR"]
fn output_frame_screenshots() {
    let dir = PathBuf::from(std::env::var("FRAME_DIR").unwrap());
    let model = std::env::var("FRAME_MODEL").unwrap_or(HELI.into());
    let mut h = Harness::builder()
        .with_size([1440.0, 900.0])
        .build_eframe(|cc| {
            let mut app = BrickMotionApp::new_for_test_cc(cc, Some(model.into()));
            app.wait_loaded();
            app.dialogs_off();
            app
        });
    h.run_steps(5);
    if let Ok(t) = std::env::var("FRAME_TIME") {
        let app = h.state_mut();
        app.workspace = brickmotion::Workspace::Animate;
        let vp = app.doc.viewport().unwrap();
        vp.request_plan();
        for _ in 0..600 {
            h.run_steps(1);
            std::thread::sleep(std::time::Duration::from_millis(20));
            if h.state().transport.ready() {
                break;
            }
        }
        assert!(run(h.state_mut(), "file.export_movie"));
        for &shape in &bm::export::FrameShape::ALL[..2] {
            h.state_mut().movie.shape = shape;
            h.run_steps(10);
            let app = h.state_mut();
            app.transport
                .seek(app.doc.viewport().unwrap(), t.parse().unwrap());
            for _ in 0..20 {
                h.run_steps(2);
                std::thread::sleep(std::time::Duration::from_millis(50));
            }
            println!(
                "{} {:?} {:?}",
                shape.title(),
                h.state().output_frame.rect(),
                h.state().movie.camera
            );
            h.render()
                .unwrap()
                .save(dir.join(format!("movie-{}.png", shape.title())))
                .unwrap();
        }
        return;
    }
    assert!(run(h.state_mut(), "file.export_still"));
    for &shape in bm::export::FrameShape::ALL {
        h.state_mut().still.shape = shape;
        h.run_steps(20);
        if std::env::var("FRAME_ZOOM").is_ok() {
            h.state_mut()
                .doc
                .viewport()
                .unwrap()
                .zoom_toward(0.6, 500.0, 300.0);
            h.run_steps(2);
            std::thread::sleep(std::time::Duration::from_millis(300));
            h.run_steps(10);
        }
        println!(
            "{} {:?} {:?}",
            shape.title(),
            h.state().output_frame.rect(),
            bm::export::still_arguments(
                &brickmotion::chrome::export_still::choice(h.state()),
                &h.state().session().render_look()
            )
        );
        h.render()
            .unwrap()
            .save(dir.join(format!("frame-{}.png", shape.title())))
            .unwrap();
    }
}

#[test]
fn zooming_the_output_frame_stays_and_is_what_the_movie_films() {
    if !bm::metal_available() {
        return;
    }
    use brickmotion::chrome::export_movie::{self, CameraPick};
    let mut h = app();
    h.run_steps(5);
    assert!(run(h.state_mut(), "file.export_movie"));
    h.state_mut().movie.camera = CameraPick::Viewport;
    h.run_steps(5);
    let camera = |h: &mut Harness<'static, BrickMotionApp>| {
        h.state_mut().doc.viewport().expect("a viewport").camera()
    };
    let fitted = camera(&mut h).distance;
    for _ in 0..2 {
        let vp = h.state_mut().doc.viewport().unwrap();
        vp.zoom_toward(0.7, 400.0, 400.0);
        let zoomed = camera(&mut h).distance;
        h.run_steps(2);
        std::thread::sleep(std::time::Duration::from_millis(300));
        h.run_steps(5);
        assert!(
            (camera(&mut h).distance - zoomed).abs() < zoomed * 1e-6,
            "{fitted} {zoomed} {}",
            camera(&mut h).distance
        );
        assert!((zoomed - fitted).abs() > fitted * 0.1);
    }
    let args = bm::export::movie_arguments(&export_movie::choice(h.state(), &[]));
    let view = &args[args.iter().position(|a| a == "--view").expect("--view") + 1];
    let d: f64 = view.rsplit(',').next().unwrap().parse().unwrap();
    assert!((d - camera(&mut h).distance).abs() < 1e-3 * d, "{view}");
    // Another shape is framed afresh.
    h.state_mut().movie.shape = bm::export::FrameShape::ALL[1];
    h.run_steps(5);
    assert!(!h.state().movie.angles.framed);
}

// ---- Settings pages over an open export ----

const SETTINGS_PAGES: [&str; 4] = [
    "model.build_settings",
    "video.staging",
    "video.snap_sound",
    "model.assembly_planes",
];

#[test]
fn a_settings_page_keeps_the_export_frame_and_settings() {
    if !bm::metal_available() {
        return;
    }
    for workspace in [
        brickmotion::Workspace::Build,
        brickmotion::Workspace::Animate,
    ] {
        for page in SETTINGS_PAGES {
            let mut h = app();
            h.state_mut().set_workspace(workspace);
            h.run_steps(3);
            assert!(run(h.state_mut(), "file.export_movie"));
            h.run_steps(3);
            {
                let m = &mut h.state_mut().movie;
                m.source = MovieSource::Turntable;
                m.shape = bm::export::FrameShape::Vertical;
                m.quality = MovieQuality::MasterHevc;
                m.fps = 60;
                m.camera = CameraPick::Viewport;
                m.include_snap_audio = false;
                m.angles.yaw_deg += 25.0;
            }
            h.run_steps(5);
            let before = export_movie::choice(h.state(), &[]);
            let frame = h.state().output_frame.rect().expect("a frame");
            assert!(run(h.state_mut(), page));
            h.run_steps(5);
            assert!(
                h.query_by_label("Back to Properties").is_some(),
                "{page} is shown"
            );
            assert!(
                h.query_by_label("Export Video panel").is_none(),
                "{page} has the right edge to itself"
            );
            assert_eq!(
                h.state().output_frame.rect(),
                Some(frame),
                "{page} keeps the frame"
            );
            h.get_by_label("Back to Properties").click();
            h.run_steps(5);
            assert!(
                h.query_by_label("Export Video panel").is_some(),
                "Back from {page} returns to the export"
            );
            assert_eq!(export_movie::choice(h.state(), &[]), before, "{page}");
        }
    }
}

#[test]
fn a_settings_page_keeps_the_still_export() {
    if !bm::metal_available() {
        return;
    }
    for page in SETTINGS_PAGES {
        let mut h = app();
        assert!(run(h.state_mut(), "file.export_still"));
        h.run_steps(3);
        h.state_mut().still.shape = bm::export::FrameShape::Square;
        h.state_mut().still.large = true;
        h.run_steps(5);
        let before = brickmotion::chrome::export_still::choice(h.state());
        assert!(run(h.state_mut(), page));
        h.run_steps(5);
        assert!(
            h.state().output_frame.rect().is_some(),
            "{page} keeps the frame"
        );
        // The export command brings the waiting panel back rather than closing or resetting it.
        assert!(run(h.state_mut(), "output.export_still"));
        h.run_steps(5);
        assert!(h.query_by_label("Export Still panel").is_some(), "{page}");
        assert_eq!(
            brickmotion::chrome::export_still::choice(h.state()),
            before,
            "{page}"
        );
    }
}

#[test]
fn look_steps_in_front_of_an_export_and_gives_it_back() {
    if !bm::metal_available() {
        return;
    }
    for look in ["look.renderer", "look.scene", "view.look"] {
        let mut h = app();
        assert!(run(h.state_mut(), "file.export_movie"));
        h.state_mut().movie.shape = bm::export::FrameShape::Square;
        h.state_mut().movie.fps = 50;
        h.run_steps(5);
        let before = export_movie::choice(h.state(), &[]);
        assert!(run(h.state_mut(), look));
        h.run_steps(5);
        assert!(
            h.query_by_label("Look panel").is_some()
                && h.query_by_label("Export Video panel").is_none(),
            "{look}"
        );
        assert!(
            h.state().output_frame.rect().is_some(),
            "{look} keeps the frame"
        );
        assert!(run(h.state_mut(), "output.export_movie"));
        h.run_steps(5);
        assert!(
            h.query_by_label("Export Video panel").is_some()
                && h.query_by_label("Look panel").is_none(),
            "{look}"
        );
        assert_eq!(export_movie::choice(h.state(), &[]), before, "{look}");
    }
}

#[test]
fn applying_staging_behind_an_export_keeps_its_settings() {
    if !bm::metal_available() {
        return;
    }
    let mut h = app();
    assert!(run(h.state_mut(), "file.export_movie"));
    h.state_mut().movie.camera = CameraPick::Viewport;
    h.state_mut().movie.shape = bm::export::FrameShape::Vertical;
    h.run_steps(5);
    let before = export_movie::choice(h.state(), &[]);
    assert!(run(h.state_mut(), "video.staging"));
    h.run_steps(3);
    let other = bm::settings::LAYOUTS
        .into_iter()
        .find(|id| *id != h.state().staging.draft.layout)
        .unwrap()
        .to_string();
    h.state_mut().staging.draft.layout = other.clone();
    h.run_steps(2);
    h.get_by_label("Apply").click();
    h.run_steps(3);
    let start = std::time::Instant::now();
    while start.elapsed() < std::time::Duration::from_secs(3) {
        h.step();
        std::thread::sleep(std::time::Duration::from_millis(20));
    }
    assert_eq!(h.state().session().staging_settings().layout, other);
    assert!(run(h.state_mut(), "output.export_movie"));
    h.run_steps(3);
    assert!(h.query_by_label("Export Video panel").is_some());
    assert_eq!(export_movie::choice(h.state(), &[]), before);
}

/// What Build Settings decides reaches the export that was waiting behind it.
#[test]
fn a_waiting_export_follows_the_planner() {
    let mut h = app();
    assert!(run(h.state_mut(), "file.export_movie"));
    h.run_steps(3);
    assert!(!export_movie::choice(h.state(), &[]).standard_preview);
    assert!(run(h.state_mut(), "model.build_settings"));
    h.run_steps(3);
    let mut b = h.state().session().build_settings();
    b.standard_planner = true;
    let _ = h.state().session().set_build_settings(&b);
    assert!(run(h.state_mut(), "output.export_movie"));
    h.run_steps(3);
    assert!(export_movie::choice(h.state(), &[]).standard_preview);
}

#[test]
fn file_menu_has_an_export_submenu_of_model_formats() {
    use brickmotion::menubar::{MenuEntry, item_title, menu_model};
    let file = menu_model()
        .into_iter()
        .find(|s| s.title == "File")
        .expect("a File menu");
    let export = file
        .items
        .iter()
        .find_map(|e| match e {
            MenuEntry::Submenu("Export", inner) => Some(*inner),
            _ => None,
        })
        .expect("File › Export");
    let shown: Vec<String> = export
        .iter()
        .filter_map(|e| match e {
            MenuEntry::Command(id) => {
                Some(item_title(brickmotion::find(id).unwrap().title, "Export"))
            }
            _ => None,
        })
        .collect();
    assert_eq!(
        shown,
        [
            "LDraw (.mpd)…",
            "LDraw Flattened (.ldr)…",
            "BrickLink Studio (.io)…",
            "Plan (.json)…",
        ]
    );
    // The formats are not also loose in File; the videos stay at the top level.
    for id in ["file.export_ldraw", "file.export_plan"] {
        assert!(!file.items.contains(&MenuEntry::Command(id)), "{id}");
    }
    assert!(
        file.items
            .contains(&MenuEntry::Command("file.export_movie"))
    );
    assert_eq!(
        brickmotion::find("file.export_ldraw").unwrap().keys,
        Some("⇧⌘E")
    );
}

fn export_to(
    h: &mut Harness<'static, BrickMotionApp>,
    command: &str,
    dir: &str,
    ext: &str,
) -> PathBuf {
    assert!(run(h.state_mut(), command));
    let req = h
        .state()
        .dialog_requests
        .last()
        .cloned()
        .expect("a save panel");
    assert_eq!(
        req.suggested.as_deref(),
        Some(format!("helicopter.{ext}").as_str())
    );
    let file = temp(dir).join(format!("out.{ext}"));
    finish(h, &file);
    file
}

#[test]
fn export_ldr_writes_one_flattened_file() {
    let mut h = app();
    let file = export_to(&mut h, "file.export_ldr", "ldr", "ldr");
    let text = std::fs::read_to_string(&file).unwrap();
    assert!(text.starts_with("0 FILE main.ldr"));
    let mut s = bm::Session::new();
    s.open(&file).expect("the LDR opens");
    assert_eq!(s.piece_count(), h.state().session().piece_count());
}

#[test]
fn export_studio_writes_an_io_that_opens() {
    let mut h = app();
    let file = export_to(&mut h, "file.export_studio", "io", "io");
    let bytes = std::fs::read(&file).unwrap();
    assert!(
        bytes.starts_with(b"PK\x03\x04"),
        "a ZIP, written byte for byte"
    );
    let mut s = bm::Session::new();
    s.open(&file).expect("the .io opens");
    assert_eq!(s.piece_count(), h.state().session().piece_count());
}
