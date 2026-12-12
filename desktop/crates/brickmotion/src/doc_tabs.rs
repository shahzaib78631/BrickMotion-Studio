//! Several files open at once, one tab each. The app's own fields always hold the shown tab;
//! the others wait here, and switching swaps the two sets (so the rest of the app only ever
//! sees `app.doc`). Each tab keeps its document, camera, undo, timeline and editors' state.
use std::path::{Path, PathBuf};

use super::{BrickMotionApp, Pending};
use crate::chrome;
use crate::document::DocState;
use crate::viewport::ViewportWidget;

/// Everything that belongs to one open file.
pub struct DocTab {
    pub(super) doc: bm::Document,
    pub(super) has_document: bool,
    pub(super) state: DocState,
    pub(super) viewport: ViewportWidget,
    pub(super) snap: Option<(super::SnapKey, std::rc::Rc<bm::Snapshot>)>,
    pub(super) seen_version: u64,
    pub(super) tree: chrome::tree::Tree,
    pub(super) steps: chrome::steps::StepsState,
    pub(super) parts: chrome::parts::PartsState,
    pub(super) transport: crate::transport::Transport,
    pub(super) timeline: chrome::timeline::TimelineState,
    pub(super) camera_selection: Option<(bm::camera::CameraClock, chrome::camera_lane::CameraPick)>,
    pub(super) director: bool,
    pub(super) keys: chrome::keys_track::KeysView,
    pub(super) flights: crate::flights::Flights,
    pub(super) motion: chrome::motion_panel::MotionPanel,
    pub(super) side_build: chrome::side_build_panel::SideBuildPanel,
    pub(super) joints: chrome::joints::JointsView,
    pub(super) checks: chrome::checks_panel::ChecksPanel,
    pub(super) loose: chrome::loose_panel::LoosePanel,
    pub(super) fits: chrome::fits_panel::FitsPanel,
    pub(super) last_refusal: Option<String>,
    pub(super) camera_synced: Option<(u64, u64)>,
    pub(super) properties_page: chrome::properties::Page,
    pub(super) camera_panel: chrome::camera_panel::CameraPanelState,
    pub(super) build_settings: chrome::build_settings::BuildSettingsState,
    pub(super) assembly_planes: chrome::assembly_planes::AssemblyPlanesState,
    pub(super) staging: chrome::staging::StagingState,
    pub(super) sound_page: chrome::sound::SoundPageState,
    pub(super) autosaver: crate::autosave::Autosaver,
    pub(super) autosave_error: Option<String>,
    pub(super) autosaving: Option<std::sync::mpsc::Receiver<crate::autosave::AutosaveDone>>,
}

impl DocTab {
    /// An empty tab (Home shows in it).
    pub fn blank(background: egui::Color32) -> DocTab {
        DocTab {
            doc: bm::Document::new(bm::Session::new()),
            has_document: false,
            state: DocState::default(),
            viewport: ViewportWidget::new(background),
            snap: None,
            seen_version: 0,
            tree: Default::default(),
            steps: Default::default(),
            parts: Default::default(),
            transport: Default::default(),
            timeline: Default::default(),
            camera_selection: None,
            director: false,
            keys: Default::default(),
            flights: Default::default(),
            motion: Default::default(),
            side_build: Default::default(),
            joints: Default::default(),
            checks: Default::default(),
            loose: Default::default(),
            fits: Default::default(),
            last_refusal: None,
            camera_synced: None,
            properties_page: chrome::properties::Page::Inspector,
            camera_panel: Default::default(),
            build_settings: Default::default(),
            assembly_planes: Default::default(),
            staging: Default::default(),
            sound_page: Default::default(),
            autosaver: Default::default(),
            autosave_error: None,
            autosaving: None,
        }
    }

    pub fn dirty(&self) -> bool {
        self.has_document && self.doc.session().dirty()
    }

    pub fn title(&self) -> String {
        title_of(&self.state, &self.doc, self.has_document)
    }

    /// The file this tab shows, as Save or Open knows it.
    fn is_file(&self, p: &Path) -> bool {
        self.has_document
            && (self.state.path.as_deref() == Some(p) || self.state.save_path() == Some(p))
    }
}

/// A tab's name: the project's, else the opened file's, else "Untitled"; "Home" when empty.
pub fn title_of(state: &DocState, doc: &bm::Document, has_document: bool) -> String {
    if !has_document {
        return "Home".into();
    }
    if let Some(p) = state.save_path() {
        return p
            .file_stem()
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_default();
    }
    if state.path.is_none() {
        return "Untitled".into();
    }
    let t = doc.session().title();
    if t.is_empty() { "Untitled".into() } else { t }
}

/// The open tabs. `slots[active]` holds a stand-in while its tab is out in the app's fields.
pub struct Tabs {
    pub(super) slots: Vec<DocTab>,
    pub(super) active: usize,
}

impl Tabs {
    pub fn new(background: egui::Color32) -> Tabs {
        Tabs {
            slots: vec![DocTab::blank(background)],
            active: 0,
        }
    }
}

/// What the title bar draws for one tab.
#[derive(Clone, Debug, PartialEq)]
pub struct TabInfo {
    pub title: String,
    pub edited: bool,
    pub active: bool,
    pub path: Option<PathBuf>,
}

macro_rules! swap_fields {
    ($app:expr, $tab:expr; $($f:ident),* $(,)?) => {
        $( std::mem::swap(&mut $app.$f, &mut $tab.$f); )*
    };
}

impl BrickMotionApp {
    /// Swaps the shown tab's state with `slots[i]`.
    fn exchange(&mut self, i: usize) {
        let tab = &mut self.tabs.slots[i];
        swap_fields!(self, tab;
            doc, has_document, state, viewport, snap, seen_version, tree, steps, parts,
            transport, timeline, camera_selection, director, keys, flights, motion, side_build,
            joints, checks, loose, fits, last_refusal, camera_synced, properties_page,
            camera_panel, build_settings, assembly_planes, staging, sound_page, autosaver,
            autosave_error, autosaving,
        );
    }

    /// The tabs as the title bar shows them, left to right.
    pub fn tab_infos(&self) -> Vec<TabInfo> {
        (0..self.tabs.slots.len())
            .map(|i| {
                if i == self.tabs.active {
                    TabInfo {
                        title: title_of(&self.state, &self.doc, self.has_document),
                        edited: self.dirty(),
                        active: true,
                        path: self.state.path.clone(),
                    }
                } else {
                    let t = &self.tabs.slots[i];
                    TabInfo {
                        title: t.title(),
                        edited: t.dirty(),
                        active: false,
                        path: t.state.path.clone(),
                    }
                }
            })
            .collect()
    }

    pub fn tab_count(&self) -> usize {
        self.tabs.slots.len()
    }

    pub fn active_tab(&self) -> usize {
        self.tabs.active
    }

    /// Shows tab `i`. Work tied to the old tab's document (playback, bakes, drags) stops.
    pub fn switch_tab(&mut self, i: usize) {
        if i == self.tabs.active || i >= self.tabs.slots.len() {
            return;
        }
        self.leave_tab();
        let from = self.tabs.active;
        self.exchange(from); // the shown tab goes home; the stand-in comes out
        self.exchange(i); // tab i comes out; the stand-in waits in its slot
        self.tabs.active = i;
        self.apply_viewport_prefs();
    }

    /// Stops what only makes sense for the shown document before it goes into the background.
    fn leave_tab(&mut self) {
        if self.recording() {
            self.stop_recording();
        }
        if self.transport.state.playing
            && let Some(vp) = self.doc.viewport()
        {
            self.transport.toggle(vp);
        }
        self.sound.reset();
        self.bake.cancel();
        self.audit.cancel();
        self.fit_job = Default::default();
        self.fit_key = None;
        self.pending_inventory = None;
        self.edit.placement = None;
        self.edit.step = None;
        self.timeline.drag = None;
        self.timeline.scrubbing = false;
        self.transform_gesture = None;
        self.naming = None;
    }

    /// Adds an empty tab after the shown one and shows it.
    pub fn new_tab(&mut self) {
        let at = self.tabs.active + 1;
        self.tabs.slots.insert(at, DocTab::blank(self.theme.bg1));
        // The stand-in moved right if the new tab went before it (it never does: at > active).
        self.switch_tab(at);
    }

    pub fn next_tab(&mut self, step: isize) {
        let n = self.tabs.slots.len() as isize;
        if n > 1 {
            let i = (self.tabs.active as isize + step).rem_euclid(n) as usize;
            self.switch_tab(i);
        }
    }

    /// The tab showing `path`, if one does.
    pub fn tab_with_file(&self, path: &Path) -> Option<usize> {
        (0..self.tabs.slots.len()).find(|&i| {
            if i == self.tabs.active {
                self.has_document
                    && (self.state.path.as_deref() == Some(path)
                        || self.state.save_path() == Some(path))
            } else {
                self.tabs.slots[i].is_file(path)
            }
        })
    }

    /// Makes the shown tab one that a new document can go into: an empty one is reused,
    /// otherwise a new tab opens beside it.
    pub(super) fn tab_for_new_document(&mut self) {
        if self.has_document {
            self.new_tab();
        }
    }

    /// Closes tab `i`, asking to save it first when it is edited.
    pub fn close_tab(&mut self, i: usize) {
        if i >= self.tabs.slots.len() {
            return;
        }
        self.switch_tab(i);
        self.request(Pending::CloseTab);
    }

    /// Closes the shown tab without asking. The last tab becomes an empty one.
    pub(super) fn close_tab_now(&mut self) {
        self.leave_tab();
        self.wait_autosaved();
        let closing = self.tabs.active;
        if self.tabs.slots.len() == 1 {
            let mut fresh = DocTab::blank(self.theme.bg1);
            std::mem::swap(&mut self.tabs.slots[0], &mut fresh); // fresh = old stand-in
            self.exchange(0); // the closing tab goes into the slot, the blank one comes out
            let old = std::mem::replace(&mut self.tabs.slots[0], fresh);
            crate::loader::retire(old.doc);
            self.apply_viewport_prefs();
            return;
        }
        let next = if closing + 1 < self.tabs.slots.len() {
            closing + 1
        } else {
            closing - 1
        };
        self.switch_tab(next);
        let old = self.tabs.slots.remove(closing);
        crate::loader::retire(old.doc);
        if closing < self.tabs.active {
            self.tabs.active -= 1;
        }
    }

    /// Quit goes through every edited tab, one "Save changes?" at a time.
    pub(super) fn continue_quit(&mut self) {
        if self.dirty() {
            // Answered "Don't Save": its edits go with the app.
            self.close_tab_now();
            if self.dirty() {
                // The tab shown in its place is edited too.
                self.confirm = Some(Pending::Quit);
                return;
            }
        }
        let waiting = (0..self.tabs.slots.len())
            .find(|&i| i != self.tabs.active && self.tabs.slots[i].dirty());
        match waiting {
            Some(i) => {
                self.switch_tab(i);
                self.confirm = Some(Pending::Quit);
            }
            None => self.quitting = true,
        }
    }

    /// Any tab has unsaved edits.
    pub fn any_dirty(&self) -> bool {
        self.dirty()
            || (0..self.tabs.slots.len())
                .any(|i| i != self.tabs.active && self.tabs.slots[i].dirty())
    }

    /// Autosaves the tabs in the background too, so a crash loses no tab's edits.
    pub(super) fn autosave_background_tabs(&mut self, now: std::time::Instant) {
        for i in 0..self.tabs.slots.len() {
            if i == self.tabs.active
                || !(self.tabs.slots[i].dirty() || self.tabs.slots[i].autosaving.is_some())
            {
                continue;
            }
            // Borrow the app's autosave path: show the tab's fields for the call, then put back.
            let a = self.tabs.active;
            self.exchange(a);
            self.exchange(i);
            self.autosave(now);
            self.exchange(i);
            self.exchange(a);
        }
    }
}
