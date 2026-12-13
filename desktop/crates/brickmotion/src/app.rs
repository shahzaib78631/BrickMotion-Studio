use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::autosave::Autosaver;
use crate::chrome;
use crate::chrome::naming::{NameFor, Naming};
use crate::commands::{Ctx, run, tabs};
use crate::document::{DocState, PROJECT_EXTENSION, save_to, with_project_extension};
use crate::loader::{Loader, OPEN_EXTENSIONS};
use crate::notices::Notice;
use crate::support::{Prefs, Recents, Support};
use crate::theme::{Theme, apply};
use crate::viewport::{ViewOp, ViewportWidget};

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Workspace {
    #[default]
    Build,
    Animate,
}

impl Workspace {
    pub fn name(self) -> &'static str {
        match self {
            Workspace::Build => "Build",
            Workspace::Animate => "Animate",
        }
    }

    pub fn other(self) -> Workspace {
        match self {
            Workspace::Build => Workspace::Animate,
            Workspace::Animate => Workspace::Build,
        }
    }
}

/// What a cached snapshot was made for: (generation, version, selection).
type SnapKey = (u64, u64, Vec<u32>);

#[path = "doc_tabs.rs"]
mod doc_tabs;
pub use doc_tabs::TabInfo;

/// A file dialog a test asked for instead of opening a panel (see `dialogs_off`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DialogRequest {
    /// "open" or "save_as".
    pub kind: &'static str,
    pub suggested: Option<String>,
}

/// Something that would close or replace the current document, held while the person is asked
/// whether to save it.
pub enum Pending {
    Open(PathBuf),
    New,
    Quit,
    /// Close the shown tab.
    CloseTab,
    /// A load that finished after the document was edited.
    Adopt(Box<(PathBuf, bm::Document, bm::OpenInfo)>),
}

/// The answer to "Save changes?".
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Answer {
    Save,
    DontSave,
    Cancel,
}

/// Fit Together's job key: generation, version and the two pieces (target, moving).
type FitKey = (u64, u64, [u32; 2]);

pub struct BrickMotionApp {
    pub workspace: Workspace,
    pub ribbon_tab: &'static str,
    pub theme: Theme,
    pub doc: bm::Document,
    pub viewport: ViewportWidget,
    pub loader: Loader,
    /// Shown bottom right, newest last, until dismissed.
    pub notices: Vec<Notice>,
    /// Models, Steps, Parts or Library.
    pub browser_tab: usize,
    pub filter: String,
    pub curves: bool,
    /// Command ids the chrome asked for this frame; run after the frame is laid out.
    pub requested: Vec<&'static str>,
    /// A document was opened or made (an empty launch has none).
    pub has_document: bool,
    /// A text field had keyboard focus last frame.
    pub text_focus: bool,
    /// What Properties shows, and the (generation, version, selection) it was made for.
    snap: Option<(SnapKey, std::rc::Rc<bm::Snapshot>)>,
    /// The library's colours, read once.
    colors: Option<std::rc::Rc<Vec<bm::ColorInfo>>>,
    /// The Browser's model tree.
    pub tree: chrome::tree::Tree,
    /// Floating Browser layout (position offset, size, collapsed).
    pub browser: chrome::browser::BrowserState,
    /// Floating Properties layout (hidden, collapsed, offset, width).
    pub properties: chrome::properties::PropertiesState,
    /// The command palette.
    pub palette: crate::palette::Palette,
    /// Tests: file dialogs are recorded here instead of shown.
    pub dialog_requests: Vec<DialogRequest>,
    dialogs: bool,
    seen_version: u64,
    /// The file behind the document.
    pub state: DocState,
    pub support: Support,
    pub prefs: Prefs,
    /// This frame's division of the window (Settings › Interface layout); set by `chrome::central`.
    pub regions: Option<chrome::layout::Regions>,
    /// Which Studio columns the rails have open.
    pub studio: chrome::studio::StudioState,
    pub recents: Recents,
    /// Waiting for an answer to "Save changes?".
    pub confirm: Option<Pending>,
    /// The naming sheet (Make Submodel, New Submodel, Group…), while open.
    pub naming: Option<crate::chrome::naming::Naming>,
    /// Help › Keyboard Shortcuts is showing.
    pub shortcuts_open: bool,
    /// The group Keyboard Shortcuts shows (an index into its pills).
    pub shortcuts_tab: usize,
    /// BrickMotion › Settings… (⌘,).
    pub settings: chrome::preferences::SettingsWindow,
    /// BrickMotion › About BrickMotion.
    pub about_open: bool,
    /// The person agreed to replace this document as it stood; a load arriving while it is
    /// unchanged takes its place without asking again.
    replace_ok: Option<ReplaceOk>,
    /// Quit was confirmed: the next frame closes the window.
    quitting: bool,
    /// The window was closed while "Save changes?" was up for something else: quit once answered.
    quit_after: bool,
    autosaver: Autosaver,
    /// The native menu bar, once installed (never in tests).
    pub menubar: Option<crate::menubar::MenuBar>,
    /// What the menu bar was last updated for.
    menu_shown: Option<MenuKey>,
    /// The last autosave failure shown, so a repeating one warns once.
    autosave_error: Option<String>,
    /// The autosave writing on its own thread, if one is.
    autosaving: Option<std::sync::mpsc::Receiver<crate::autosave::AutosaveDone>>,
    /// The command-line file, opened on the first frame (see `start_startup`).
    startup: Option<PathBuf>,
    /// Editing state: active tool, axes, collision, colour and chosen step.
    pub edit: crate::edit::EditState,
    /// Recent/frequent parts and recent colours in history.toml.
    pub history: crate::history::History,
    /// Colour swatches popover state.
    pub swatches: chrome::swatches::Swatches,
    /// Off-thread part preview renderer and texture cache.
    pub previews: crate::previews::Previews,
    /// The Browser's Library tab cache and category state.
    pub library: chrome::library::LibraryState,
    /// The Browser's Steps tab cache and step editor popover.
    pub steps: chrome::steps::StepsState,
    /// The Browser's Parts tab summary cache.
    pub parts: chrome::parts::PartsState,
    /// Replace Part modal sheet.
    pub replace: chrome::replace::ReplaceSheet,
    /// Focus the Browser's filter field next frame (e.g. after pressing P).
    pub(crate) focus_filter: bool,
    /// In-memory clipboard used when dialogs are off (headless tests).
    pub(crate) clipboard: String,
    /// Test seam: the in-memory clipboard refuses writes, as a failing pasteboard would.
    #[doc(hidden)]
    pub clipboard_fails: bool,
    /// Copy Viewport Image with dialogs off: (width, height, RGBA).
    #[doc(hidden)]
    pub clipboard_image: Option<(usize, usize, Vec<u8>)>,
    /// A file export waiting for its save panel.
    pub(crate) pending_export: Option<crate::export_files::PendingExport>,
    /// A parts inventory preparing on its own thread.
    pub(crate) pending_inventory: Option<crate::inventory::PendingInventory>,
    /// Build playback transport, planner status, and cached timeline/lanes.
    pub transport: crate::transport::Transport,
    /// The camera key or move shown in the Camera panel, with its clock.
    pub camera_selection: Option<(
        bm::camera::CameraClock,
        crate::chrome::camera_lane::CameraPick,
    )>,
    /// Follow Camera: the viewport plays the Camera track.
    pub director: bool,
    /// Whether the Auto-Direct menu under the ribbon button is open.
    pub director_popup: bool,
    /// The floating editors' places and the Camera panel.
    pub panels: chrome::float_panel::Panels,
    pub camera_panel: chrome::camera_panel::CameraPanelState,
    /// The Keys track's objects and picks, Auto Key and Group.
    pub keys: chrome::keys_track::KeysView,
    /// Flight bakes on the `bm-anim` worker, for the document they were made from.
    pub bake: crate::workers::Job<crate::flights::DocKey, crate::flights::Baked>,
    /// Check Motion on the `bm-anim` worker.
    pub audit: crate::workers::Job<crate::flights::DocKey, bm::motion::MotionReport>,
    /// The bake note, the rebake confirm, the check result and the flight path.
    pub flights: crate::flights::Flights,
    /// The Build Motion panel.
    pub motion: chrome::motion_panel::MotionPanel,
    /// The Side Build panel: one Side builds lane group's own settings.
    pub side_build: chrome::side_build_panel::SideBuildPanel,
    pub look: chrome::look_panel::LookPanel,
    /// Exports run one at a time by helper processes.
    pub queue: crate::render_queue::RenderQueue,
    pub queue_panel: chrome::queue_panel::QueuePanel,
    pub movie: chrome::export_movie::MoviePanel,
    pub still: chrome::export_still::StillPanel,
    pub output_frame: crate::output_frame::OutputFrame,
    /// Model Checks floating panel and last refused edit.
    pub checks: chrome::checks_panel::ChecksPanel,
    pub loose: chrome::loose_panel::LoosePanel,
    pub fits: chrome::fits_panel::FitsPanel,
    pub last_refusal: Option<String>,
    /// View › Record Viewport.
    pub recording: crate::recording::RecordingState,
    /// (generation, version) → how many submodels can be filmed; read by `ctx` every frame.
    submodel_count: std::cell::Cell<Option<((u64, u64), usize)>>,
    /// The window's context, for threads that wake it (kept by `tick_background`).
    window: Option<egui::Context>,
    /// `input.time` of the last frame (commands run between frames use it).
    now: f64,
    /// The file Show in Finder revealed while dialogs are off (tests read it).
    pub revealed: Option<PathBuf>,
    /// Joint markers, the open joint and its card.
    pub joints: chrome::joints::JointsView,
    pub(crate) camera_synced: Option<(u64, u64)>,
    /// Build timeline zoom, scroll, track disclosure and drag state.
    pub timeline: chrome::timeline::TimelineState,
    /// Active page in the right-hand Properties panel.
    pub properties_page: chrome::properties::Page,
    /// The axis and pivot of an open Transform scrub.
    pub(crate) transform_gesture: Option<chrome::transform::Gesture>,
    /// Home's sample pictures.
    pub(crate) thumbnails: crate::thumbnails::Thumbnails,
    /// Fit Together's search, keyed by (generation, version, [target, moving]).
    fit_job: crate::workers::Job<FitKey, Vec<bm::Pose>>,
    fit_key: Option<FitKey>,
    /// Draft state for the Build Settings page.
    pub build_settings: chrome::build_settings::BuildSettingsState,
    /// UI and viewport floor-marker state for the Assembly Planes page.
    pub assembly_planes: chrome::assembly_planes::AssemblyPlanesState,
    /// Draft state for the Build Staging page.
    pub staging: chrome::staging::StagingState,
    /// Draft state for the Snap Sound page.
    pub sound_page: chrome::sound::SoundPageState,
    /// Live transport snap-sound playback and sample preview player.
    pub sound: crate::sound::SnapSound,
    /// The open files; the shown one lives in the fields above.
    pub(crate) tabs: doc_tabs::Tabs,
}

impl BrickMotionApp {
    pub fn new(cc: &eframe::CreationContext, path: Option<PathBuf>) -> Self {
        Self::new_with_support(cc, path, Support::user())
    }

    /// As `new`, with the support folder given (tests use a temp folder).
    pub fn new_with_support(
        cc: &eframe::CreationContext,
        path: Option<PathBuf>,
        support: Support,
    ) -> Self {
        egui_extras::install_image_loaders(&cc.egui_ctx);
        let mut app = Self::with_path(path, support);
        app.apply_theme(&cc.egui_ctx);
        app
    }

    fn with_path(path: Option<PathBuf>, support: Support) -> Self {
        let theme = Theme::DARK;
        let prefs = Prefs::load(&support);
        let edit = crate::edit::EditState {
            pick_scope: if prefs.pick_pieces {
                crate::edit::PickScope::Pieces
            } else {
                crate::edit::PickScope::Submodels
            },
            collision: prefs.collision,
            smart_joints: prefs.smart_joints,
            local_axes: prefs.local_axes,
            ..Default::default()
        };
        let recents = Recents::load(&support);
        let history = crate::history::History::load(&support);
        let queue = crate::render_queue::RenderQueue::load(
            support.file("render-queue.json"),
            crate::render_queue::Helpers::locate(),
        );
        let mut app = BrickMotionApp {
            workspace: Workspace::Build,
            ribbon_tab: tabs(Workspace::Build)[0],
            theme,
            doc: bm::Document::new(bm::Session::new()),
            viewport: ViewportWidget::new(theme.bg1),
            loader: Loader::default(),
            notices: Vec::new(),
            browser_tab: 0,
            filter: String::new(),
            curves: false,
            requested: Vec::new(),
            has_document: false,
            text_focus: false,
            palette: Default::default(),
            tree: Default::default(),
            browser: Default::default(),
            properties: Default::default(),
            snap: None,
            colors: None,
            dialog_requests: Vec::new(),
            dialogs: true,
            seen_version: 0,
            state: DocState::default(),
            support,
            prefs,
            regions: None,
            studio: Default::default(),
            recents,
            confirm: None,
            naming: None,
            shortcuts_open: false,
            shortcuts_tab: 0,
            settings: Default::default(),
            about_open: false,
            replace_ok: None,
            quitting: false,
            quit_after: false,
            menu_shown: None,
            autosaver: Autosaver::default(),
            menubar: None,
            autosave_error: None,
            autosaving: None,
            startup: None,
            edit,
            history,
            swatches: chrome::swatches::Swatches::default(),
            previews: crate::previews::Previews::default(),
            library: chrome::library::LibraryState::default(),
            steps: chrome::steps::StepsState::default(),
            parts: chrome::parts::PartsState::default(),
            replace: chrome::replace::ReplaceSheet::default(),
            focus_filter: false,
            clipboard: String::new(),
            clipboard_fails: false,
            clipboard_image: None,
            pending_export: None,
            pending_inventory: None,
            transport: crate::transport::Transport::default(),
            camera_selection: None,
            director: false,
            director_popup: false,
            panels: Default::default(),
            camera_panel: Default::default(),
            keys: Default::default(),
            bake: Default::default(),
            audit: Default::default(),
            flights: Default::default(),
            joints: Default::default(),
            motion: Default::default(),
            side_build: Default::default(),
            look: Default::default(),
            queue,
            queue_panel: Default::default(),
            movie: Default::default(),
            still: Default::default(),
            output_frame: Default::default(),
            checks: Default::default(),
            loose: Default::default(),
            fits: Default::default(),
            last_refusal: None,
            recording: Default::default(),
            submodel_count: Default::default(),
            window: None,
            now: 0.0,
            revealed: None,
            camera_synced: None,
            timeline: chrome::timeline::TimelineState::default(),
            properties_page: chrome::properties::Page::Inspector,
            transform_gesture: None,
            thumbnails: Default::default(),
            fit_job: Default::default(),
            fit_key: None,
            build_settings: chrome::build_settings::BuildSettingsState::default(),
            assembly_planes: chrome::assembly_planes::AssemblyPlanesState::default(),
            staging: chrome::staging::StagingState::default(),
            sound_page: chrome::sound::SoundPageState::default(),
            sound: crate::sound::SnapSound::default(),
            tabs: doc_tabs::Tabs::new(theme.bg1),
        };
        // Opened once the first frame knows the view's size, so the worker can draw it warm.
        app.startup = path.map(|p| std::path::absolute(&p).unwrap_or(p));
        app
    }

    pub fn set_workspace(&mut self, w: Workspace) {
        if self.workspace != w {
            self.workspace = w;
            self.ribbon_tab = tabs(w)[0];
            // Keyframes (and Auto Key with it) live in Animate; Build edits parts, not keys.
            if w != Workspace::Animate
                && self.transport.clock() == crate::transport::Clock::Keyframes
                && let Some(vp) = self.doc.viewport()
            {
                self.transport.set_clock(vp, crate::transport::Clock::Build);
            }
            if w == Workspace::Animate
                && self.has_document
                && self.prefs.auto_plan
                && self.piece_count() > 0
                && (self.transport.state.plan == bm::playback::PlanState::Idle
                    || self.transport.state.stale)
                && let Some(vp) = self.doc.viewport()
            {
                self.transport.plan(vp);
            }
        }
    }

    /// The viewport shows the floor as the video opens: every part waiting, paused at 0:00.
    pub fn staged_shown(&self) -> bool {
        let t = &self.transport;
        t.clock() == crate::transport::Clock::Build
            && !t.state.at_rest
            && !t.state.playing
            && t.state.seconds < 0.05
    }

    /// Shows a settings page in Properties. An open export waits behind it with its frame and
    /// settings: Back, Close or the export's own command brings it forward again.
    fn show_page(&mut self, page: chrome::properties::Page) {
        self.close_editors_but_exports();
        self.properties.hidden = false;
        self.properties.collapsed = false;
        self.properties_page = page;
    }

    /// Whether an open export is behind a settings page or Look.
    pub(crate) fn export_waits(&self) -> bool {
        self.properties_page.is_settings() || self.look.open
    }

    /// Brings an export that waits behind a settings page or Look forward again.
    pub(crate) fn show_waiting_export(&mut self, kind: chrome::float_panel::PanelKind) {
        self.look.open = false;
        self.properties_page = chrome::properties::Page::Inspector;
        self.panels.unfold(kind);
    }

    /// Closes right-hand floating editors so another one can take the edge cleanly.
    pub fn close_floating_editors(&mut self) {
        self.close_editors_but_exports();
        self.movie.open = false;
        self.still.open = false;
    }

    fn close_editors_but_exports(&mut self) {
        self.look.open = false;
        self.checks.open = false;
        self.loose.open = false;
        self.fits.open = false;
        self.queue_panel.open = false;
        self.panels.camera = false;
        self.panels.camera_focus = None;
        self.camera_selection = None;
        self.motion.target = None;
        self.joints.open = None;
    }

    /// Fit Together: seats the second selected piece on a free connector of the first, found on a
    /// worker (the Swift app's flow). The answer is dropped if the model changed meanwhile.
    pub(crate) fn start_fit_together(&mut self) {
        let sel = self.doc.session().selection();
        let [target, moving] = sel[..] else { return };
        if self.fit_job.busy() {
            return;
        }
        let s = self.doc.session();
        let key = (s.generation(), s.version(), [target, moving]);
        let Some(mut inspection) = bm::motion::Inspection::capture(s) else {
            return;
        };
        let wake = self.ctx_handle();
        if self.fit_job.start(key, move || {
            let fits = inspection.fits(moving, target);
            if let Some(ctx) = wake {
                ctx.request_repaint();
            }
            fits
        }) {
            self.fit_key = Some(key);
        }
    }

    fn poll_fit_together(&mut self) {
        let Some(key) = self.fit_key else { return };
        let s = self.doc.session();
        let now = (s.generation(), s.version(), key.2);
        let still = s.selection() == key.2;
        match self.fit_job.poll(&now) {
            None => {}
            Some(Err(_)) => self.fit_key = None,
            Some(Ok(fits)) => {
                self.fit_key = None;
                if !still {
                    return;
                }
                let [_, moving] = key.2;
                let c = match fits.first() {
                    Some(&pose) => s.place_moved(&[moving], moving, pose, key.0, key.1),
                    None => bm::Changed {
                        structure: false,
                        version: s.version(),
                        refused: Some(
                            "No clear connector placement was found for these pieces.".into(),
                        ),
                    },
                };
                self.edited(c);
            }
        }
    }

    #[doc(hidden)]
    pub fn home_thumbnails_ready(&self) -> usize {
        let b = self.theme.bg2;
        self.thumbnails.ready_count([b.r(), b.g(), b.b()])
    }

    #[doc(hidden)]
    pub fn fit_together_busy(&self) -> bool {
        self.fit_job.busy()
    }

    /// The tree row menu's Play Its Build: opens the submodel and plays its build from the start.
    pub fn play_submodel_build(&mut self, path: &[String]) {
        self.focus_submodel(path);
        self.set_workspace(Workspace::Animate);
        if let Some(vp) = self.doc.viewport() {
            vp.play_range(0.0, 0.0);
            self.transport.state = vp.playback_state();
        }
    }

    /// The tree row menu's Lay Out Its Parts: opens the submodel and lays every part flat on the
    /// floor, seen square from the top.
    pub fn lay_out_submodel(&mut self, path: &[String]) {
        self.focus_submodel(path);
        if let Some(vp) = self.doc.viewport() {
            self.transport
                .arrange(vp, None, bm::playback::AssemblyPreview::LaidOut);
            vp.set_orthographic(true);
            vp.view(bm::ViewPreset::Top);
        } else {
            self.transport.step_preview = Some(bm::playback::AssemblyPreview::LaidOut);
        }
    }

    /// Focuses the viewport on a submodel path (empty returns to the main model), matching web's submodel view.
    pub fn focus_submodel(&mut self, path: &[String]) {
        self.cancel_placement();
        let c = self.doc.session().focus(path);
        let ok = c.refused.is_none();
        self.edited(c);
        if ok {
            self.edit.step = None;
            self.transport.focused_step = None;
            self.transport.step_preview = None;
            self.snap = None;
            let has_pieces = self.piece_count() > 0;
            if let Some(vp) = self.doc.viewport() {
                vp.show_rest();
                vp.fit_all();
                if self.workspace == Workspace::Animate && self.prefs.auto_plan && has_pieces {
                    self.transport.plan(vp);
                }
            }
        }
    }

    pub fn apply_viewport_prefs(&mut self) {
        let auto_plan = self.prefs.auto_plan;
        if let Some(vp) = self.doc.viewport() {
            vp.set_preferences(bm::playback::ViewportPreferences {
                auto_plan,
                ..Default::default()
            });
        }
    }

    /// The saved project's name, else the opened file's, else "Untitled".
    pub fn title(&self) -> String {
        if let Some(p) = self.state.save_path() {
            return p
                .file_stem()
                .map(|s| s.to_string_lossy().into_owned())
                .unwrap_or_default();
        }
        if self.state.path.is_none() {
            return "Untitled".into();
        }
        let t = self.doc.session().title();
        if t.is_empty() { "Untitled".into() } else { t }
    }

    fn dirty(&self) -> bool {
        self.has_document && self.doc.session().dirty()
    }

    /// Does `next` now, or first asks to save an edited document.
    pub fn request(&mut self, next: Pending) {
        if self.dirty() {
            self.confirm = Some(next);
        } else {
            self.perform(next);
        }
    }

    fn perform(&mut self, next: Pending) {
        match next {
            Pending::Open(p) => self.loader.start_warm(p, self.viewport.warm()),
            Pending::New => {
                self.tab_for_new_document();
                self.new_document_now();
            }
            Pending::Quit => self.continue_quit(),
            Pending::CloseTab => self.close_tab_now(),
            Pending::Adopt(loaded) => {
                let (path, doc, info) = *loaded;
                self.adopt(path, doc, info);
            }
        }
    }

    /// The person's answer to "Save changes?".
    pub fn answer_confirm(&mut self, a: Answer) {
        let Some(next) = self.confirm.take() else {
            return;
        };
        // The window was closed while this was asked: once the edits are dealt with, quit.
        let next = if std::mem::take(&mut self.quit_after) && a != Answer::Cancel {
            Pending::Quit
        } else {
            next
        };
        match a {
            Answer::Cancel => {}
            Answer::DontSave => {
                self.replace_ok = Some(ReplaceOk::of(self.doc.session()));
                self.perform(next);
            }
            Answer::Save => {
                self.save();
                if self.doc.session().dirty() {
                    // The save failed or was cancelled: keep asking.
                    self.confirm = Some(next);
                } else {
                    self.replace_ok = Some(ReplaceOk::of(self.doc.session()));
                    self.perform(next);
                }
            }
        }
    }

    /// Takes a loaded document as the current one.
    fn adopt(&mut self, path: PathBuf, doc: bm::Document, info: bm::OpenInfo) {
        self.edit.placement = None;
        self.edit.step = None;
        self.transport.reset();
        self.timeline.drag = None;
        self.timeline.scrubbing = false;
        self.timeline.view.fit();
        self.timeline.parts_lane.clear();
        self.properties_page = chrome::properties::Page::Inspector;
        self.build_settings.reset();
        self.assembly_planes.reset();
        self.staging.reset();
        self.sound_page.reset();
        self.sound.reset();
        self.camera_panel.reset();
        self.bake.cancel();
        self.audit.cancel();
        self.flights.reset();
        self.motion = Default::default();
        self.joints.reset();
        self.checks.reset();
        self.loose.reset();
        self.fits.reset();
        self.pending_inventory = None;
        self.last_refusal = None;
        // The old document (and its renderer) goes, off this thread; the widget sets the new one up.
        crate::loader::retire(std::mem::replace(&mut self.doc, doc));
        self.viewport.reset();
        self.apply_viewport_prefs();
        self.has_document = true;
        self.replace_ok = None;
        self.state = DocState {
            imported: self.doc.session().imported(),
            path: Some(path.clone()),
        };
        if let Some(n) = Notice::from_warnings(&info.warnings) {
            crate::notices::push(&mut self.notices, n);
        }
        self.remember(path);
    }

    /// Puts a file at the top of Open Recent.
    fn remember(&mut self, path: PathBuf) {
        self.recents.add(path);
        let _ = self.recents.save(&self.support);
    }

    /// Saves in place, or asks where when the document has no project file yet.
    pub fn save(&mut self) {
        let Some(path) = self.state.save_path().map(Path::to_path_buf) else {
            self.save_as();
            return;
        };
        self.write(path);
    }

    /// Saves to `path` (given the project extension) and makes it the document's file.
    pub fn save_as_path(&mut self, path: PathBuf) {
        let path = std::path::absolute(&path).unwrap_or(path);
        self.write(with_project_extension(path));
    }

    fn write(&mut self, path: PathBuf) {
        // An autosave still writing older bytes must land first, not over this save.
        self.wait_autosaved();
        match save_to(self.doc.session(), &path) {
            Ok(()) => {
                self.state = DocState {
                    path: Some(path.clone()),
                    imported: false,
                };
                self.remember(path);
            }
            Err(e) => {
                let name = path
                    .file_name()
                    .map(|n| n.to_string_lossy().into_owned())
                    .unwrap_or_default();
                crate::notices::push(
                    &mut self.notices,
                    Notice::Error {
                        title: format!("Couldn't save {name}"),
                        detail: e,
                    },
                );
            }
        }
    }

    /// Autosaves when due (see `autosave`). A failure is a warning, once per distinct message.
    pub fn autosave(&mut self, now: std::time::Instant) {
        if !self.has_document {
            return;
        }
        if let Some(rx) = &self.autosaving {
            match rx.try_recv() {
                Ok(done) => self.autosaved(done),
                Err(std::sync::mpsc::TryRecvError::Empty) => return, // one at a time
                Err(std::sync::mpsc::TryRecvError::Disconnected) => self.autosaving = None,
            }
        }
        let Some(job) = self.autosaver.tick(
            now,
            chrono::Local::now(),
            self.doc.session(),
            &self.state,
            &self.prefs,
            &self.support,
        ) else {
            return;
        };
        let (tx, rx) = std::sync::mpsc::channel();
        let spawned = std::thread::Builder::new()
            .name("bm-autosave".into())
            .spawn(move || {
                let _ = tx.send(job.run());
            });
        match spawned {
            Ok(_) => self.autosaving = Some(rx),
            Err(e) => self.autosaved(crate::autosave::AutosaveDone::failed(format!(
                "could not start writing: {e}"
            ))),
        }
    }

    /// Takes a finished autosave: marks the document saved if it still matches, warns once on failure.
    fn autosaved(&mut self, done: crate::autosave::AutosaveDone) {
        self.autosaving = None;
        done.finish(self.doc.session());
        match done.result {
            Ok(_) => self.autosave_error = None,
            Err(e) if self.autosave_error.as_ref() != Some(&e) => {
                crate::notices::push(
                    &mut self.notices,
                    Notice::Warning {
                        title: "Couldn't autosave".into(),
                        detail: e.clone(),
                    },
                );
                self.autosave_error = Some(e);
            }
            Err(_) => {}
        }
    }

    /// Blocks until the autosave in flight (if any) has finished and been taken.
    #[doc(hidden)]
    pub fn wait_autosaved(&mut self) {
        if let Some(done) = self.autosaving.take().and_then(|rx| rx.recv().ok()) {
            self.autosaved(done);
        }
    }

    /// The name Save As suggests.
    fn suggested_name(&self) -> String {
        format!("{}.{PROJECT_EXTENSION}", self.title())
    }

    pub fn piece_count(&self) -> usize {
        self.doc.session().piece_count()
    }

    /// Starts opening `path` in the background; it arrives in a tab of its own (or the empty
    /// tab shown). A file already open just has its tab shown.
    pub fn open(&mut self, path: PathBuf) {
        // Recents and Save As keep the path, so it must not depend on the working folder.
        let path = std::path::absolute(&path).unwrap_or(path);
        if let Some(i) = self.tab_with_file(&path) {
            self.switch_tab(i);
            return;
        }
        self.perform(Pending::Open(path));
    }

    /// True while Home stands in for the editor: no document, and none on its way.
    /// The Render Queue outlives documents, so while it is open the (empty) editor shows it.
    pub fn shows_home(&self) -> bool {
        !self.has_document && self.opening().is_none() && !chrome::queue_panel::is_open(self)
    }

    /// The file being opened, if any.
    pub fn opening(&self) -> Option<&Path> {
        self.loader.loading().or(self.startup.as_deref())
    }

    /// Starts the command-line open, once the view's size is known (or right away when asked).
    fn start_startup(&mut self) {
        if let Some(p) = self.startup.take() {
            self.loader.start_warm(p, self.viewport.warm());
        }
    }

    /// Whether the latest open knew the view's size.
    #[doc(hidden)]
    pub fn opened_warm(&self) -> bool {
        self.loader.started_warm()
    }

    /// The panes' view of the document, made again only when the document, its version or the
    /// selection changes.
    pub fn snapshot(&mut self) -> std::rc::Rc<bm::Snapshot> {
        let s = self.doc.session();
        let key = (s.generation(), s.version(), s.selection());
        match &self.snap {
            Some((k, snap)) if *k == key => snap.clone(),
            _ => {
                let snap = std::rc::Rc::new(s.snapshot());
                self.snap = Some((key, snap.clone()));
                snap
            }
        }
    }

    /// The library's colours.
    pub fn colors(&mut self) -> std::rc::Rc<Vec<bm::ColorInfo>> {
        if self.colors.as_ref().is_none_or(|c| c.is_empty()) {
            self.colors = Some(std::rc::Rc::new(self.doc.session().colors()));
        }
        self.colors.clone().unwrap_or_default()
    }

    /// What commands are enabled from, now.
    pub fn ctx(&self) -> Ctx {
        let s = self.doc.session();
        Ctx {
            has_document: self.has_document,
            pieces: s.piece_count(),
            selected: s.selection_len(),
            can_undo: s.can_undo(),
            can_redo: s.can_redo(),
            undo_name: s.undo_name(),
            redo_name: s.redo_name(),
            text_focus: self.text_focus,
            local_axes: self.edit.local_axes,
            collision: self.edit.collision,
            tool: self.edit.tool,
            step: self.edit.step.or(self.transport.focused_step),
            steps: if self.has_document {
                s.steps().len()
            } else {
                0
            },
            workspace: self.workspace,
            playing: self.transport.state.playing || self.transport.state.waiting_to_play,
            joints: self.joints.show,
            smart_joints: self.edit.smart_joints,
            recording: self.recording(),
            submodels: self.submodel_count(),
            orthographic: self.doc.camera().is_some_and(|c| c.orthographic),
            timeline_minimized: self.timeline.minimized,
        }
    }

    fn submodel_count(&self) -> usize {
        if !self.has_document {
            return 0;
        }
        let s = self.doc.session();
        let key = (s.generation(), s.version());
        match self.submodel_count.get() {
            Some((k, n)) if k == key => n,
            _ => {
                let n = bm::export::submodel_video_targets(s, None).len();
                self.submodel_count.set(Some((key, n)));
                n
            }
        }
    }

    /// Everything the menu bar's titles, enabled states and Open Recent depend on.
    #[doc(hidden)]
    pub fn menu_key(&self) -> MenuKey {
        let s = self.doc.session();
        MenuKey {
            generation: s.generation(),
            version: s.version(),
            selected: s.selection_len(),
            text_focus: self.text_focus,
            has_document: self.has_document,
            recents: self.recents.0.clone(),
        }
    }

    /// Does what command `id` does; `commands::run` has already checked it is enabled.
    pub(crate) fn execute(&mut self, id: &str) -> bool {
        if id == "edit.select_all" && chrome::pauses::select_all(self) {
            return true;
        }
        let s = self.doc.session();
        match id {
            "file.open" | "model.import" => self.open_dialog(),
            "file.new" => self.new_document(),
            "app.quit" => self.request(Pending::Quit),
            "file.new_tab" => self.new_tab(),
            "file.close_tab" => self.close_tab(self.active_tab()),
            "window.next_tab" => self.next_tab(1),
            "window.previous_tab" => self.next_tab(-1),
            "file.save" => self.save(),
            "file.save_as" => self.save_as(),
            "edit.undo" => {
                let c = s.undo();
                self.edited(c);
            }
            "edit.redo" => {
                let c = s.redo();
                self.edited(c);
            }
            "edit.delete" => {
                let sel = s.selection();
                let c = s.remove(&sel);
                self.edited(c);
            }
            "edit.select_all" => s.select_all(),
            "edit.select_none" => s.select_none(),
            "edit.select_same_part" => crate::edit::select_same(s, crate::edit::Same::Part),
            "edit.select_same_colour" => crate::edit::select_same(s, crate::edit::Same::Colour),
            "edit.hide" => {
                let sel = s.selection();
                s.hide(&sel);
                s.select_none();
                self.snap = None;
            }
            "edit.show_all" => {
                s.show_all();
                self.snap = None;
            }
            "view.fit" | "view.home" => self.viewport.queue(ViewOp::Fit),
            "view.frame_selection" => self.viewport.queue(ViewOp::FrameSelection),
            "view.front" => self.viewport.queue(ViewOp::Preset(bm::ViewPreset::Front)),
            "view.back" => self.viewport.queue(ViewOp::Preset(bm::ViewPreset::Back)),
            "view.left" => self.viewport.queue(ViewOp::Preset(bm::ViewPreset::Left)),
            "view.right" => self.viewport.queue(ViewOp::Preset(bm::ViewPreset::Right)),
            "view.top" => self.viewport.queue(ViewOp::Preset(bm::ViewPreset::Top)),
            "view.bottom" => self.viewport.queue(ViewOp::Preset(bm::ViewPreset::Bottom)),
            "view.timeline" => {
                let on = !self.timeline.minimized;
                self.timeline.set_minimized(on);
                if on {
                    self.keys.picks.clear();
                    self.keys.row_picks.clear();
                }
            }
            "view.orthographic" => {
                if let Some(vp) = self.doc.viewport() {
                    let on = vp.camera().orthographic;
                    vp.set_orthographic(!on);
                }
            }
            "view.palette" => self.palette.show_palette(),
            "tool.select" => {
                self.edit.tool = crate::edit::Tool::Select;
                self.viewport.nav_mode = None;
            }
            "model.add_part" => {
                self.browser.collapsed = false;
                self.browser_tab = 3;
                self.focus_filter = true;
            }
            "model.move" => {
                self.viewport.nav_mode = None;
                self.edit.tool = if self.edit.tool == crate::edit::Tool::Move {
                    crate::edit::Tool::Select
                } else {
                    crate::edit::Tool::Move
                };
            }
            "model.rotate_tool" => {
                self.viewport.nav_mode = None;
                self.edit.tool = if self.edit.tool == crate::edit::Tool::Rotate {
                    crate::edit::Tool::Select
                } else {
                    crate::edit::Tool::Rotate
                };
            }
            "model.fit_together" => self.start_fit_together(),
            "model.scale_tool" => {
                self.viewport.nav_mode = None;
                self.edit.tool = if self.edit.tool == crate::edit::Tool::Scale {
                    crate::edit::Tool::Select
                } else {
                    crate::edit::Tool::Scale
                };
            }
            "model.rotate" => crate::edit::turn(self, true),
            "model.rotate_back" => crate::edit::turn(self, false),
            "model.recolour" => self.swatches.open(chrome::swatches::Target::Selection),
            "model.replace" => self.replace.show_sheet(),
            "edit.clone" => crate::edit::clone(self),
            "model.duplicate" => crate::edit::duplicate(self),
            "model.make_submodel" => {
                let sel = s.selection();
                let name = s.free_submodel_name("Submodel");
                self.naming = Some(Naming::new(NameFor::MakeSubmodel, name, sel));
            }
            "model.extract" => {
                if let Some(&piece) = s.selection().first() {
                    let c = s.extract(piece);
                    self.edited(c);
                }
            }
            "model.make_unique" => {
                if let Some(&piece) = s.selection().first() {
                    let c = s.make_unique(piece);
                    self.edited(c);
                }
            }
            "model.new_submodel" => {
                let name = s.free_submodel_name("Submodel");
                self.naming = Some(Naming::new(NameFor::NewSubmodel, name, Vec::new()));
            }
            "model.group" => {
                let sel = s.selection();
                let name =
                    s.groups_of(&sel).into_iter().next().unwrap_or_else(|| {
                        crate::chrome::naming::free_group_name(&s.group_names())
                    });
                self.naming = Some(Naming::new(NameFor::Group, name, sel));
            }
            "help.shortcuts" => self.shortcuts_open = true,
            "app.settings" => self.settings.open = true,
            "app.about" => self.about_open = true,
            "help.guide" => crate::help::open_guide(&self.support),
            "model.ungroup" => {
                let sel = s.selection();
                let c = s.set_group(&sel, "");
                self.edited(c);
            }
            "edit.raise" => crate::edit::raise(self, self.edit.alt_held),
            "edit.lower" => crate::edit::lower(self, self.edit.alt_held),
            "edit.nudge_left" => crate::edit::nudge_along(self, bm::Arrow::Left),
            "edit.nudge_right" => crate::edit::nudge_along(self, bm::Arrow::Right),
            "edit.nudge_up" => crate::edit::nudge_along(self, bm::Arrow::Up),
            "edit.nudge_down" => crate::edit::nudge_along(self, bm::Arrow::Down),
            "edit.copy" => {
                crate::edit::copy(self);
            }
            "edit.cut" => crate::edit::cut(self),
            "edit.paste" => crate::edit::paste(self),
            "view.local_axes" => self.edit.local_axes = !self.edit.local_axes,
            "edit.smart_joints" => {
                self.edit.smart_joints = !self.edit.smart_joints;
                if !self.edit.smart_joints && !self.joints.show {
                    self.joints.open = None;
                }
            }
            "edit.collision" => self.edit.collision = !self.edit.collision,
            "step.edit" => {
                if let Some(i) = self.edit.step {
                    self.steps.open_editor(i, self.doc.session());
                }
            }
            "step.insert_before" => {
                if let Some(i) = self.edit.step {
                    let c = s.insert_step(i);
                    self.edited(c);
                }
            }
            "step.insert_after" => {
                if let Some(i) = self.edit.step {
                    let c = s.insert_step(i + 1);
                    if c.refused.is_none() {
                        self.edit.step = Some(i + 1);
                    }
                    self.edited(c);
                }
            }
            "step.split" => {
                if let Some(i) = self.edit.step {
                    let sel = s.selection();
                    let c = s.split_step(i, &sel);
                    self.edited(c);
                }
            }
            "step.merge" => {
                if let Some(i) = self.edit.step {
                    let c = s.merge_steps(i);
                    self.edited(c);
                }
            }
            "model.to_step" => {
                if let Some(i) = self.edit.step {
                    let sel = s.selection();
                    let c = s.move_to_step(&sel, i);
                    self.edited(c);
                }
            }
            "step.move_up" => {
                if let Some(i) = self.edit.step.filter(|&i| i > 0) {
                    let c = s.move_step(i, i - 1);
                    if c.refused.is_none() {
                        self.edit.step = Some(i - 1);
                    }
                    self.edited(c);
                }
            }
            "step.move_down" => {
                if let Some(i) = self.edit.step {
                    let c = s.move_step(i, i + 1);
                    if c.refused.is_none() {
                        self.edit.step = Some(i + 1);
                    }
                    self.edited(c);
                }
            }
            "step.delete" => {
                if let Some(i) = self.edit.step {
                    let c = s.delete_step(i);
                    if c.refused.is_none() {
                        let count = self.doc.session().steps().len();
                        self.edit.step = (count > 0).then(|| i.min(count - 1));
                    }
                    self.edited(c);
                }
            }
            "step.play" | "step.play_to_end" => {
                self.cancel_placement();
                let through_end = id == "step.play_to_end";
                if let Some(step) = self.transport.focused_step.or(self.edit.step) {
                    let (session, vp) = self.doc.parts();
                    if let Some(vp) = vp {
                        self.transport.play_step(vp, session, step, through_end);
                    }
                }
            }
            "step.appearance_assembled"
            | "step.appearance_separated"
            | "step.appearance_laid_out"
            | "step.appearance_exploded" => {
                let mode = match id {
                    "step.appearance_assembled" => bm::playback::AssemblyPreview::Assembled,
                    "step.appearance_separated" => bm::playback::AssemblyPreview::Separated,
                    "step.appearance_laid_out" => bm::playback::AssemblyPreview::LaidOut,
                    _ => bm::playback::AssemblyPreview::Exploded,
                };
                if let Some(step) = self.transport.focused_step.or(self.edit.step) {
                    if let Some(vp) = self.doc.viewport() {
                        self.transport.arrange(vp, Some(step), mode);
                    } else {
                        self.transport.focused_step = Some(step);
                        self.transport.step_preview = Some(mode);
                    }
                }
            }
            "step.show_all" => {
                self.transport.step_preview = None;
                if let Some(vp) = self.doc.viewport() {
                    vp.show_rest();
                    self.transport.state = vp.playback_state();
                }
            }
            "video.camera_key" => {
                self.ribbon_tab = "Camera";
                chrome::camera_lane::add_key_from_view(self);
            }
            "video.auto_direct" => {
                self.ribbon_tab = "Camera";
                self.director_popup = !self.director_popup;
            }
            "video.add_key" => {
                self.ribbon_tab = "Keyframes";
                chrome::keys_panel::insert_key(self);
            }
            "video.bake_flight" => crate::flights::bake(self, false),
            "video.group" => {
                self.keys.group_rows = !self.keys.group_rows;
                self.keys.row_picks.clear();
            }
            "file.export_ldraw" => self.export_bytes(crate::FileExport::Ldraw, None),
            "file.export_plan" => self.export_bytes(crate::FileExport::Plan, None),
            "file.export_ldr" => self.export_bytes(crate::FileExport::Ldr, None),
            "file.export_studio" => self.export_bytes(crate::FileExport::StudioIo, None),
            "edit.copy_viewport" => self.copy_viewport_image(),
            "model.look" | "view.look" | "look.renderer" | "look.scene" => {
                use chrome::look_panel::Section;
                let section = match id {
                    "look.renderer" => Section::Renderer,
                    "look.scene" => Section::Scene,
                    _ => Section::All,
                };
                if !self.look.open {
                    self.properties_page = chrome::properties::Page::Inspector;
                }
                chrome::look_panel::toggle(self, section);
            }
            "inspect.model_checks" => {
                if !self.checks.open {
                    self.properties_page = chrome::properties::Page::Inspector;
                }
                chrome::checks_panel::toggle(self);
            }
            "model.seat_loose" => {
                if !self.loose.open {
                    self.properties_page = chrome::properties::Page::Inspector;
                }
                chrome::loose_panel::toggle(self);
            }
            "model.what_fits" => {
                if !self.fits.open {
                    self.properties_page = chrome::properties::Page::Inspector;
                }
                chrome::fits_panel::toggle(self);
            }
            "model.inventory" | "file.import_inventory" => self.open_inventory_dialog(),
            "output.render_queue" => chrome::queue_panel::toggle(self),
            "output.export_still" | "file.export_still"
                if self.still.open && self.export_waits() =>
            {
                self.show_waiting_export(chrome::float_panel::PanelKind::Still);
            }
            "output.export_movie" | "file.export_movie"
                if self.movie.open && self.movie.targets.is_empty() && self.export_waits() =>
            {
                self.show_waiting_export(chrome::float_panel::PanelKind::Movie);
            }
            "output.export_still" => chrome::export_still::toggle(self),
            "file.export_movie" => chrome::export_movie::open(self, Vec::new()),
            "file.export_still" => {
                if !self.still.open {
                    chrome::export_still::toggle(self);
                }
            }
            "view.record" => self.toggle_recording(self.now),
            "output.export_movie" => {
                if self.movie.open && self.movie.targets.is_empty() {
                    self.movie.open = false;
                } else {
                    chrome::export_movie::open(self, Vec::new());
                }
            }
            "file.export_submodels" => {
                let targets = bm::export::submodel_video_targets(self.doc.session(), None);
                chrome::export_movie::open(self, targets);
            }
            "motion.build" => {
                self.ribbon_tab = "Motion";
                if chrome::motion_panel::is_open(self) {
                    self.motion.target = None;
                } else {
                    chrome::motion_panel::open_for_selection(self);
                }
            }
            "view.joints" => {
                self.joints.show = !self.joints.show;
                if !self.joints.show {
                    self.joints.markers.clear();
                }
            }
            "object.arrival_direction" => chrome::joints::direction_from_view(self),
            "video.scene_cameras" | "video.export_camera" => {
                use chrome::float_panel::{CameraFocus, PanelKind};
                self.ribbon_tab = "Camera";
                let focus = if id == "video.export_camera" {
                    CameraFocus::Export
                } else {
                    CameraFocus::Scene
                };
                if self.panels.camera && self.panels.camera_focus == Some(focus) {
                    self.panels.camera = false;
                    self.panels.camera_focus = None;
                } else {
                    self.panels.camera = true;
                    self.panels.camera_focus = Some(focus);
                    self.panels.unfold(PanelKind::Camera);
                }
            }
            "video.follow" => {
                let on = !self.director;
                chrome::camera_lane::set_director(self, on);
            }
            "transport.play" => {
                self.cancel_placement();
                if let Some(vp) = self.doc.viewport() {
                    self.transport.toggle(vp);
                }
            }
            "transport.start" | "transport.end"
                if self.transport.clock() == crate::transport::Clock::Keyframes => {}
            "transport.prev_step" | "transport.next_step"
                if self.transport.clock() == crate::transport::Clock::Keyframes =>
            {
                // On the Keyframes clock ⇧← / ⇧→ go to the previous or next key.
                let scene = self.transport.key_scene;
                let now = self.transport.key_frame(&scene);
                // The chosen objects' keys, or every object's when none is chosen.
                let objects = self.keys.frames_for_travel();
                let after = id == "transport.next_step";
                if let Some(frame) = bm::keys::adjacent_key_frame(&objects, now, after)
                    && let Some(vp) = self.doc.viewport()
                {
                    let seconds = f64::from(frame - scene.first) / f64::from(scene.fps.max(1));
                    self.transport.seek_scene(vp, seconds);
                }
            }
            "transport.start" => {
                if let Some(vp) = self.doc.viewport() {
                    self.transport.seek(vp, 0.0);
                }
            }
            "transport.end" => {
                let dur = self.transport.duration();
                if let Some(vp) = self.doc.viewport() {
                    self.transport.seek(vp, dur);
                }
            }
            "transport.prev_step" => {
                if let Some(vp) = self.doc.viewport() {
                    self.transport.travel(vp, false);
                }
            }
            "transport.next_step" => {
                if let Some(vp) = self.doc.viewport() {
                    self.transport.travel(vp, true);
                }
            }
            "video.plan_build" => {
                if let Some(vp) = self.doc.viewport() {
                    self.transport.plan(vp);
                }
            }
            "video.regenerate" => {
                if let Some(vp) = self.doc.viewport() {
                    self.transport.regenerate(vp, false);
                }
            }
            "video.standard_preview" => {
                if let Some(vp) = self.doc.viewport() {
                    self.transport.regenerate(vp, true);
                }
            }
            "video.order" => {
                let changed = {
                    let (session, vp) = self.doc.parts();
                    vp.and_then(|vp| self.transport.regenerate_steps(session, vp))
                };
                if let Some(c) = changed {
                    self.edited(c);
                }
            }
            "model.build_settings" => {
                self.show_page(chrome::properties::Page::BuildSettings);
            }
            "model.assembly_planes" | "video.assembly_planes" => {
                self.show_page(chrome::properties::Page::AssemblyPlanes);
            }
            "video.flights" => {
                self.show_page(chrome::properties::Page::BuildSettings);
                self.build_settings.scroll_to_flights = true;
            }
            "view.staged_parts" => {
                self.cancel_placement();
                let shown = self.staged_shown();
                let (session, vp) = self.doc.parts();
                if let Some(vp) = vp {
                    if shown {
                        self.transport.rest(vp);
                    } else {
                        self.transport.set_clock(vp, crate::transport::Clock::Build);
                        self.transport.focused_step = None;
                        self.transport.step_preview = None;
                        self.transport.preview_staging(session, vp);
                    }
                }
            }
            "video.staging" => {
                self.show_page(chrome::properties::Page::Staging);
            }
            "video.straighten" => {
                let c = s.put_back_waiting_parts();
                self.edited(c);
                self.staging.straighten = false;
            }
            "video.snap_sound" => {
                self.show_page(chrome::properties::Page::SnapSound);
            }
            _ => return false,
        }
        true
    }

    /// After an edit: a refusal becomes a notice.
    /// Closes the naming sheet: `confirm` makes the submodel or group with the typed name. An
    /// empty name keeps the sheet open.
    /// Resolves the theme preference ("system" follows the Mac), applies it to `ctx`, and gives the
    /// viewport the matching background.
    pub fn apply_theme(&mut self, ctx: &egui::Context) {
        let system_dark = ctx.system_theme().is_none_or(|t| t == egui::Theme::Dark);
        self.theme = crate::theme::resolve(&self.prefs.theme, system_dark);
        apply(ctx, &self.theme);
        self.viewport.set_background(self.viewport_background());
    }

    /// What the viewport draws behind the model, from the Viewport › Background preference.
    pub fn viewport_background(&self) -> egui::Color32 {
        match self.prefs.viewport_background.as_str() {
            "studio" => crate::theme::STUDIO_BACKGROUND,
            "black" => crate::theme::BLACK_BACKGROUND,
            _ => self.theme.bg1,
        }
    }

    /// Chooses a theme by id and keeps it.
    pub fn set_theme(&mut self, ctx: &egui::Context, id: &str) {
        self.prefs.theme = id.to_owned();
        self.apply_theme(ctx);
        let _ = self.prefs.save(&self.support);
    }

    /// Keeps the building defaults when they change anywhere in the app, and follows the Mac's
    /// appearance while the theme is Match System.
    fn sync_prefs(&mut self, ctx: &egui::Context) {
        let e = &self.edit;
        let pick_pieces = e.pick_scope == crate::edit::PickScope::Pieces;
        let p = &self.prefs;
        if (p.pick_pieces, p.collision, p.smart_joints, p.local_axes)
            != (pick_pieces, e.collision, e.smart_joints, e.local_axes)
        {
            self.prefs.pick_pieces = pick_pieces;
            self.prefs.collision = self.edit.collision;
            self.prefs.smart_joints = self.edit.smart_joints;
            self.prefs.local_axes = self.edit.local_axes;
            let _ = self.prefs.save(&self.support);
        }
        if self.prefs.theme == crate::theme::MATCH_SYSTEM {
            let system_dark = ctx.system_theme().is_none_or(|t| t == egui::Theme::Dark);
            if system_dark != self.theme.dark {
                self.apply_theme(ctx);
            }
        }
    }

    pub fn finish_naming(&mut self, confirm: bool) {
        let Some(n) = self.naming.take() else { return };
        if !confirm {
            return;
        }
        let name = n.text.trim().to_owned();
        if name.is_empty() {
            self.naming = Some(n);
            return;
        }
        let s = self.doc.session();
        let c = match n.kind {
            NameFor::MakeSubmodel => s.make_submodel(&n.pieces, &name),
            NameFor::NewSubmodel => s.new_submodel(&name),
            NameFor::Group => s.set_group(&n.pieces, &name),
            NameFor::Rename(ref from) => {
                if *from == name {
                    return;
                }
                s.rename_submodel(from, &name)
            }
        };
        self.edited(c);
    }

    pub(crate) fn edited(&mut self, c: bm::Changed) {
        if let Some(why) = c.refused {
            self.last_refusal = Some(why.clone());
            crate::notices::push(
                &mut self.notices,
                Notice::Warning {
                    title: "Couldn't edit".into(),
                    detail: why,
                },
            );
        }
    }

    /// Renders and plays one snap sample preview on a worker thread (no plan needed).
    pub fn play_snap_sample(&mut self, example: bm::settings::SnapExample) {
        let mix = self.doc.session().snap_mix();
        let recordings = crate::support::snap_recordings();
        self.sound.request_sample(mix, example, recordings);
    }

    pub(crate) fn dialogs_enabled(&self) -> bool {
        self.dialogs
    }

    /// Starts placing a library part in the viewport with a live snapping preview.
    pub fn begin_placement(&mut self, part: bm::library::PartMatch) {
        let step = self.edit.step;
        self.begin_placement_at(part, step, None);
    }

    /// Starts placing a library part with the ghost starting at `at` (viewport pixels from the top
    /// left) when given, else the viewport centre.
    pub fn begin_placement_from(&mut self, part: bm::library::PartMatch, at: Option<bm::Vec2>) {
        let step = self.edit.step;
        self.begin_placement_with_point(part, step, None, at);
    }

    /// Starts placing a library part targeting a specific `(step, before)` arrival slot.
    pub fn begin_placement_at(
        &mut self,
        part: bm::library::PartMatch,
        step: Option<usize>,
        before: Option<usize>,
    ) {
        self.begin_placement_with_point(part, step, before, None);
    }

    fn begin_placement_with_point(
        &mut self,
        part: bm::library::PartMatch,
        step: Option<usize>,
        before: Option<usize>,
        at: Option<bm::Vec2>,
    ) {
        if !self.has_document {
            return;
        }
        let at = at.unwrap_or_else(|| {
            self.viewport
                .last_rect
                .map(|r| bm::Vec2::new((r.width() * 0.5) as f64, (r.height() * 0.5) as f64))
                .unwrap_or_else(|| bm::Vec2::new(320.0, 240.0))
        });
        let colour = self.edit.colour;
        let collision = self.edit.collision;
        let p = {
            let (session, vp) = self.doc.parts();
            let Some(vp) = vp else { return };
            crate::placement::Placement::begin_at(
                part, colour, collision, step, before, session, vp, at,
            )
        };
        self.edit.placement = Some(p);
    }

    /// Pastes `text` hanging on the pointer (where it last was over the view, else the view's
    /// centre): it follows with snapping and a click drops it.
    pub fn paste_at_pointer(&mut self, text: &str) {
        self.cancel_placement();
        let rect = self.viewport.last_rect;
        let view = rect
            .map(|r| bm::Vec2::new(r.width() as f64, r.height() as f64))
            .unwrap_or_else(|| bm::Vec2::new(640.0, 480.0));
        let at = self
            .viewport
            .last_pointer
            .unwrap_or_else(|| bm::Vec2::new(view.x * 0.5, view.y * 0.5));
        let collision = self.edit.collision;
        let started = {
            let (session, vp) = self.doc.parts();
            match vp {
                Some(vp) => {
                    crate::placement::Placement::begin_paste(text, collision, session, vp, at, view)
                }
                None => Err(session.paste(text, bm::Vec3::ZERO)),
            }
        };
        match started {
            Ok((changed, placement)) => {
                self.edited(changed);
                self.edit.placement = placement;
            }
            Err(changed) => self.edited(changed),
        }
    }

    /// Cancels any live placement and clears its viewport preview.
    pub fn cancel_placement(&mut self) {
        let Some(placement) = self.edit.placement.take() else {
            return;
        };
        if let Some(vp) = self.doc.viewport() {
            vp.clear_placement_preview();
        }
        // A paste still on the pointer is taken back out, while nothing else has changed since.
        if placement.is_paste()
            && !placement.stale(self.doc.session())
            && let Some(changed) = placement.cancel_paste(self.doc.session())
        {
            self.edited(changed);
        }
    }

    fn poll_placement(&mut self, ctx: &egui::Context) {
        if self
            .edit
            .placement
            .as_ref()
            .is_some_and(|p| p.stale(self.doc.session()))
        {
            self.cancel_placement();
            return;
        }
        let outcome = {
            let Some(p) = self.edit.placement.as_mut() else {
                return;
            };
            let (session, vp) = self.doc.parts();
            let Some(vp) = vp else { return };
            p.poll(vp, session)
        };
        match outcome {
            Some(crate::placement::Placed::Done) => {
                if let Some(p) = self.edit.placement.take()
                    && !p.is_moving()
                {
                    self.history
                        .record_part(&p.part.name, &p.part.description, &p.part.category);
                    let _ = self.history.save(&self.support);
                }
                if let Some(vp) = self.doc.viewport() {
                    vp.clear_placement_preview();
                }
                ctx.request_repaint();
            }
            Some(crate::placement::Placed::Refused(why)) => {
                let moving = self.edit.placement.as_ref().is_some_and(|p| p.is_moving());
                if moving {
                    self.cancel_placement();
                }
                self.last_refusal = Some(why.clone());
                let title = if moving {
                    "Couldn't move piece"
                } else {
                    "Couldn't place part"
                };
                crate::notices::push(
                    &mut self.notices,
                    Notice::Warning {
                        title: title.into(),
                        detail: why,
                    },
                );
            }
            Some(crate::placement::Placed::Cancelled) => {
                self.cancel_placement();
                ctx.request_repaint();
            }
            None => {
                ctx.request_repaint_after(Duration::from_millis(30));
            }
        }
    }

    /// An untitled, empty project, in a new tab unless the shown one is empty.
    pub fn new_document(&mut self) {
        self.perform(Pending::New);
    }

    fn new_document_now(&mut self) {
        self.edit.placement = None;
        self.edit.step = None;
        self.transport.reset();
        self.timeline.drag = None;
        self.timeline.scrubbing = false;
        self.timeline.view.fit();
        self.timeline.parts_lane.clear();
        self.properties_page = chrome::properties::Page::Inspector;
        self.build_settings.reset();
        self.assembly_planes.reset();
        self.staging.reset();
        self.sound_page.reset();
        self.sound.reset();
        self.camera_panel.reset();
        self.bake.cancel();
        self.audit.cancel();
        self.flights.reset();
        self.motion = Default::default();
        self.joints.reset();
        self.checks.reset();
        self.loose.reset();
        self.fits.reset();
        self.pending_inventory = None;
        self.last_refusal = None;
        let mut s = bm::Session::new();
        match s.new_blank() {
            Ok(_) => {
                crate::loader::retire(std::mem::replace(&mut self.doc, bm::Document::new(s)));
                self.viewport.reset();
                self.apply_viewport_prefs();
                self.has_document = true;
                self.state = DocState::default();
            }
            Err(e) => crate::notices::push(&mut self.notices, Notice::open_failed(&e)),
        }
    }

    /// Asks where to save, suggesting `<title>.brickmotion` beside the document's file.
    pub fn save_as(&mut self) {
        let suggested = self.suggested_name();
        if !self.dialogs {
            self.dialog_requests.push(DialogRequest {
                kind: "save_as",
                suggested: Some(suggested),
            });
            return;
        }
        let mut dialog = rfd::FileDialog::new()
            .add_filter("BrickMotion project", &[PROJECT_EXTENSION])
            .set_file_name(&suggested);
        if let Some(dir) = self.state.path.as_deref().and_then(Path::parent) {
            dialog = dialog.set_directory(dir);
        }
        if let Some(p) = dialog.save_file() {
            self.save_as_path(p);
        }
    }

    /// Puts the menu bar up. The window's app only: tests must not change the process's menus.
    pub fn install_menu(&mut self, ctx: &egui::Context) {
        self.menubar = Some(crate::menubar::MenuBar::install(ctx));
    }

    /// Tests: file dialogs are recorded in `dialog_requests` instead of shown.
    #[doc(hidden)]
    pub fn dialogs_off(&mut self) {
        self.dialogs = false;
    }

    /// Model › Import Model Into…: picks a model file and adds it into submodel `into`
    /// ("" is the open model), as one undo step.
    pub fn import_model_dialog(&mut self, into: String) {
        if !self.dialogs {
            self.dialog_requests.push(DialogRequest {
                kind: "import_into",
                suggested: Some(into),
            });
            return;
        }
        let picked = rfd::FileDialog::new()
            .set_title("Import Model Into")
            .add_filter("LDraw and BrickMotion models", &OPEN_EXTENSIONS)
            .pick_file();
        if let Some(p) = picked {
            self.import_model_file(&p, &into);
        }
    }

    /// Reads `path` and adds it into submodel `into`; a notice says why when it cannot.
    pub fn import_model_file(&mut self, path: &Path, into: &str) {
        match bm::ModelImport::read(path) {
            Ok(file) => {
                let s = self.doc.session();
                let c = s.import_model(&file, into, s.generation());
                self.edited(c);
            }
            Err(why) => crate::notices::push(
                &mut self.notices,
                Notice::Warning {
                    title: "Couldn't import the model".into(),
                    detail: why,
                },
            ),
        }
    }

    fn open_dialog(&mut self) {
        if !self.dialogs {
            self.dialog_requests.push(DialogRequest {
                kind: "open",
                suggested: None,
            });
            return;
        }
        let picked = rfd::FileDialog::new()
            .add_filter("BrickMotion and LDraw models", &OPEN_EXTENSIONS)
            .pick_file();
        if let Some(p) = picked {
            self.open(p);
        }
    }

    /// Takes a finished load: the new document on success, a notice either way it needs one.
    fn poll_loader(&mut self) {
        let path = self.loader.loading().map(Path::to_path_buf);
        match self.loader.poll() {
            Some(Ok((doc, info))) => {
                let path = path.expect("a finished load had a path");
                if let Some(i) = self.tab_with_file(&path) {
                    // Opened twice while it loaded: the tab it already has is enough.
                    crate::loader::retire(doc);
                    self.switch_tab(i);
                } else {
                    self.tab_for_new_document();
                    self.adopt(path, doc, info);
                }
            }
            Some(Err(e)) => crate::notices::push(&mut self.notices, Notice::open_failed(&e)),
            None => {}
        }
    }

    fn run_requested(&mut self) {
        for id in std::mem::take(&mut self.requested) {
            run(self, id);
        }
    }

    /// As `new`, with its own temp support folder: tests never touch the person's preferences.
    #[doc(hidden)]
    pub fn new_for_test_cc(cc: &eframe::CreationContext, path: Option<PathBuf>) -> Self {
        Self::new_with_support(cc, path, test_support())
    }

    /// A window-less app with its own temp support folder.
    #[doc(hidden)]
    pub fn new_for_test(path: Option<PathBuf>) -> Self {
        Self::with_path(path, test_support())
    }

    /// Blocks until the pending open (if any) has finished and been taken.
    #[doc(hidden)]
    pub fn wait_loaded(&mut self) {
        self.start_startup();
        while self.loader.loading().is_some() {
            self.poll_loader();
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    #[doc(hidden)]
    pub fn session(&self) -> &bm::Session {
        self.doc.session()
    }

    /// Whether the app is closing.
    #[doc(hidden)]
    pub fn quitting(&self) -> bool {
        self.quitting
    }

    #[doc(hidden)]
    pub fn notices(&self) -> &[Notice] {
        &self.notices
    }

    #[doc(hidden)]
    pub fn last_auto_key_change(&self) -> Option<bm::Vec3> {
        self.viewport.last_auto_change
    }

    #[doc(hidden)]
    pub fn gizmo_lines(&self) -> usize {
        self.viewport
            .gizmo
            .as_ref()
            .map(|g| g.lines.len())
            .unwrap_or(0)
    }

    #[doc(hidden)]
    pub fn gizmo_line(&self, i: usize) -> Option<(bm::Vec2, bm::Vec2, bm::gizmo::Handle)> {
        self.viewport.gizmo.as_ref()?.lines.get(i).copied()
    }

    #[doc(hidden)]
    pub fn scale_gizmo_hit(&self, p: bm::Vec2) -> bm::gizmo::Handle {
        self.viewport
            .gizmo
            .as_ref()
            .map_or(bm::gizmo::Handle::None, |g| crate::gizmo::scale_hit(g, p))
    }

    /// The Scale chip's text while a scale drag is under way.
    #[doc(hidden)]
    pub fn scale_readout(&self) -> Option<String> {
        self.viewport.scale_readout()
    }

    #[doc(hidden)]
    pub fn gizmo_ring(&self, handle: bm::gizmo::Handle) -> Option<Vec<bm::Vec2>> {
        self.viewport
            .gizmo
            .as_ref()?
            .rings
            .iter()
            .find(|(_, h)| *h == handle)
            .map(|(pts, _)| pts.clone())
    }

    /// Work that must go on whether or not the window is drawn: the Render Queue's progress and
    /// its next job. The queue's waker brings the next call when there is news.
    pub fn tick_background(&mut self, ctx: &egui::Context) {
        if self.window.is_none() {
            self.window = Some(ctx.clone());
        }
        if !self.queue.has_waker() {
            // The render thread wakes the window with its news; nothing polls while it works.
            let ctx = ctx.clone();
            self.queue
                .set_waker(std::sync::Arc::new(move || ctx.request_repaint()));
        }
        self.queue.poll();
        self.poll_logo();
        self.poll_inventory();
    }

    /// The window's context once the app has run a frame (None in window-less tests).
    pub(crate) fn ctx_handle(&self) -> Option<egui::Context> {
        self.window.clone()
    }

    #[doc(hidden)]
    pub fn viewport_rect(&self) -> Option<egui::Rect> {
        self.viewport.last_rect
    }
}

impl BrickMotionApp {
    /// Closing the window with unsaved changes asks first.
    fn guard_close(&mut self, ctx: &egui::Context) {
        if self.quitting {
            self.wait_autosaved(); // its backup is the newest copy of an edited document
            ctx.send_viewport_cmd(egui::ViewportCommand::Close);
            return;
        }
        if ctx.input(|i| i.viewport().close_requested()) && self.any_dirty() {
            ctx.send_viewport_cmd(egui::ViewportCommand::CancelClose);
            match self.confirm {
                None => self.request(Pending::Quit),
                Some(Pending::Quit) => {}
                // Already asking about something else: the same answer then quits.
                Some(_) => self.quit_after = true,
            }
        }
    }
}

/// See [`BrickMotionApp::menu_key`].
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct MenuKey {
    generation: u64,
    version: u64,
    selected: usize,
    text_focus: bool,
    has_document: bool,
    recents: Vec<PathBuf>,
}

/// Which document, at which version, the person agreed to replace.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ReplaceOk {
    generation: u64,
    version: u64,
}

impl ReplaceOk {
    pub fn of(s: &bm::Session) -> ReplaceOk {
        ReplaceOk {
            generation: s.generation(),
            version: s.version(),
        }
    }

    /// True while `s` is that same document, unchanged.
    pub fn covers(&self, s: &bm::Session) -> bool {
        *self == ReplaceOk::of(s)
    }
}

/// A fresh support folder under the temp folder, one per test app.
fn test_support() -> Support {
    use std::sync::atomic::{AtomicUsize, Ordering};
    static N: AtomicUsize = AtomicUsize::new(0);
    let n = N.fetch_add(1, Ordering::Relaxed);
    Support::at(std::env::temp_dir().join(format!("bm-test-support-{}-{n}", std::process::id())))
}

impl eframe::App for BrickMotionApp {
    /// Runs before every `ui`, and alone while the window is minimized or covered.
    fn logic(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        self.tick_background(ctx);
    }

    fn on_exit(&mut self) {
        self.queue.stop_for_quit();
        self.discard_recording();
    }

    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        self.previews.frame_begin(ui.ctx());
        self.poll_loader();
        if self.has_document {
            let changed = {
                let (session, vp) = self.doc.parts();
                vp.is_some_and(|vp| self.transport.update(session, vp))
            };
            if let Some(c) = self.transport.take_changed() {
                self.edited(c);
            }
            let audio_notice = {
                let recordings = crate::support::snap_recordings();
                let (session, vp) = self.doc.parts();
                self.sound.follow(
                    session,
                    vp,
                    &self.transport,
                    self.prefs.play_snap_sounds,
                    !self.curves,
                    &recordings,
                )
            };
            if let Some(n) = audio_notice {
                crate::notices::push(&mut self.notices, n);
            }
            if changed {
                ui.ctx().request_repaint();
            }
        }
        if let Some(n) = self.sound.poll_preview() {
            crate::notices::push(&mut self.notices, n);
        }
        if self.sound.preview_pending() {
            ui.ctx().request_repaint_after(Duration::from_millis(30));
        }
        if self.loader.loading().is_some() {
            ui.ctx().request_repaint_after(Duration::from_millis(50));
        }
        self.guard_close(ui.ctx());
        crate::menubar::poll(self);
        if self
            .edit
            .placement
            .as_ref()
            .is_some_and(|p| p.stale(self.doc.session()))
        {
            self.cancel_placement();
        }
        if self.has_document {
            self.steps.sync(self.doc.session());
            self.edit.step = self.steps.clamp(self.edit.step);
        }
        self.text_focus = ui.ctx().egui_wants_keyboard_input();
        if self.has_document {
            self.keys.sync(self.doc.session());
            crate::flights::poll(self, ui.ctx());
            chrome::joints::sync(self, ui.ctx());
            chrome::checks_panel::sync(self, ui.ctx());
            chrome::loose_panel::sync(self, ui.ctx());
            chrome::fits_panel::sync(self, ui.ctx());
            self.poll_fit_together();
            crate::flight_path::keyboard(self, ui.ctx());
            crate::group_path::keyboard(self, ui.ctx());
            chrome::keys_track::delete_key(self, ui.ctx());
            chrome::pauses::sync(self, ui.ctx());
            chrome::pauses::keyboard(self, ui.ctx());
        }
        chrome::camera_panel::escape(self, ui.ctx());
        crate::shortcuts::handle(self, ui.ctx());
        if self.has_document {
            chrome::camera_lane::sync(self);
        }
        chrome::titlebar::show(ui, self);
        if self.shows_home() {
            chrome::home::show(ui, self);
        } else {
            chrome::central(ui, self);
        }
        self.start_startup();
        crate::palette::show(ui, self);
        chrome::swatches::show(ui, self);
        chrome::steps::show_editor(ui, self);
        chrome::replace::show(ui, self);
        crate::flights::show_confirm(ui, self);
        chrome::confirm::show(ui, self);
        chrome::naming::show(ui, self);
        chrome::preferences::show(ui, self);
        chrome::about::show(ui, self);
        self.sync_prefs(ui.ctx());
        self.run_requested();
        self.poll_placement(ui.ctx());
        self.previews.frame_end();
        self.autosave(std::time::Instant::now());
        self.autosave_background_tabs(std::time::Instant::now());
        if self.autosaving.is_some() || self.inventory_pending() {
            ui.ctx().request_repaint_after(Duration::from_millis(50)); // to take its result
        }
        if self.quitting {
            ui.ctx().request_repaint();
        }
        if self.menubar.is_some() {
            // Titles and enabled states follow only these; most frames change none of them.
            let key = self.menu_key();
            if self.menu_shown.as_ref() != Some(&key) {
                let ctx = self.ctx();
                if let Some(m) = self.menubar.as_mut() {
                    m.sync(&ctx, &self.recents);
                }
                self.menu_shown = Some(key);
            }
        }
        if self.transport.state.playing || self.transport.state.waiting_to_play {
            ui.ctx().request_repaint();
        } else if self.transport.busy() {
            ui.ctx().request_repaint_after(Duration::from_millis(50));
        } else if self.has_document {
            ui.ctx().request_repaint_after(Duration::from_millis(250));
        }
        if self.any_dirty() {
            // An idle window still autosaves.
            ui.ctx()
                .request_repaint_after(Duration::from_secs(self.prefs.autosave_seconds.max(1)));
        }
        if self.doc.session().version() != self.seen_version {
            // An edit, undo or redo: the engine's viewport catches up by itself, it only needs a frame.
            self.seen_version = self.doc.session().version();
            ui.ctx().request_repaint();
        }
        // After the viewport drew: its picture is this frame's.
        self.now = ui.input(|i| i.time);
        self.tick_recording(self.now);
        if self.recording() {
            ui.ctx().request_repaint_after(Duration::from_secs_f64(
                1.0 / crate::recording::FRAMES_PER_SECOND,
            ));
        }
    }
}
