//! Every command, the state each needs, and the one dispatcher the ribbon, palette, shortcuts and
//! menu bar all call. The ribbon rows come from final-locked.html's ribbon and hover-card copy.
use egui::{Key, Modifiers};

use crate::{BrickMotionApp, Icon, Workspace};

/// When a command can run.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum When {
    Always,
    /// A document is open (a new one counts).
    Document,
    /// The document has pieces.
    Pieces,
    /// The document has more than one piece.
    SeveralPieces,
    /// Two or more pieces selected.
    SeveralSelected,
    /// Exactly two pieces selected.
    TwoSelected,
    /// Something is selected.
    Selection,
    /// Exactly one piece is selected.
    OnePiece,
    /// A step is chosen in the Steps tab.
    Step,
    /// A step is chosen and at least one piece is selected.
    StepSelection,
    /// A step with a following step is chosen (can merge with next or move down).
    StepHasNext,
    /// A step after the first is chosen (can move up).
    StepHasPrev,
    CanUndo,
    CanRedo,
    /// Document open and Animate workspace active.
    Animate,
    /// The model has a submodel to film on its own.
    Submodels,
}

/// The native menu a command sits in.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Menu {
    App,
    File,
    Edit,
    View,
    Window,
    Model,
    Steps,
    Help,
    None,
}

#[derive(Clone, Copy, Debug)]
pub struct Command {
    pub id: &'static str,
    pub title: &'static str,
    pub icon: Icon,
    /// Written as the menus show it: "⇧⌘Z", "F", "⌫", "Esc". Always parses.
    pub keys: Option<&'static str>,
    pub tip: &'static str,
    pub workspace: Workspace,
    /// "" for commands that are not on the ribbon.
    pub tab: &'static str,
    pub group: &'static str,
    pub when: When,
    pub menu: Menu,
}

/// The state commands are enabled from, built once per frame.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Ctx {
    pub has_document: bool,
    pub pieces: usize,
    pub selected: usize,
    pub can_undo: bool,
    pub can_redo: bool,
    pub undo_name: String,
    pub redo_name: String,
    /// A text field has keyboard focus: single keys belong to it.
    pub text_focus: bool,
    pub local_axes: bool,
    pub collision: bool,
    pub tool: crate::edit::Tool,
    pub step: Option<usize>,
    pub steps: usize,
    pub workspace: Workspace,
    pub playing: bool,
    /// View › Joint Markers is on.
    pub joints: bool,
    /// Smart Joints constraint mode is on.
    pub smart_joints: bool,
    /// View › Record Viewport is recording.
    pub recording: bool,
    /// Submodels that can be filmed on their own.
    pub submodels: usize,
    pub orthographic: bool,
    /// The timeline shows only its header.
    pub timeline_minimized: bool,
}

/// A key with its modifiers.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Shortcut {
    pub key: Key,
    pub mods: Modifiers,
}

impl Shortcut {
    /// "⇧⌘Z", "⌥⌘G", "⌘K", "F", "⌫", "Esc".
    pub fn parse(s: &str) -> Option<Shortcut> {
        let mut mods = Modifiers::NONE;
        let mut rest = s;
        loop {
            let mut chars = rest.chars();
            match chars.next() {
                Some('⇧') => mods.shift = true,
                // `command` alone: egui matches it to ⌘ on a Mac (and Ctrl elsewhere).
                Some('⌘') => mods.command = true,
                Some('⌥') => mods.alt = true,
                Some('⌃') => mods.ctrl = true,
                _ => break,
            }
            rest = chars.as_str();
        }
        let key = match rest {
            "⌫" => Key::Backspace,
            "Esc" => Key::Escape,
            "←" => Key::ArrowLeft,
            "→" => Key::ArrowRight,
            "↑" => Key::ArrowUp,
            "↓" => Key::ArrowDown,
            "" => return None,
            k => Key::from_name(k)?,
        };
        Some(Shortcut { key, mods })
    }

    /// The shortcut as menus show it.
    pub fn label(&self) -> String {
        let mut out = String::new();
        if self.mods.ctrl {
            out.push('⌃');
        }
        if self.mods.alt {
            out.push('⌥');
        }
        if self.mods.shift {
            out.push('⇧');
        }
        if self.mods.command {
            out.push('⌘');
        }
        out.push_str(match self.key {
            Key::Backspace => "⌫",
            Key::Escape => "Esc",
            Key::ArrowLeft => "←",
            Key::ArrowRight => "→",
            Key::ArrowUp => "↑",
            Key::ArrowDown => "↓",
            Key::Comma => ",",
            k => k.name(),
        });
        out
    }

    /// How many modifiers it holds; more specific shortcuts are matched first.
    pub fn specificity(&self) -> usize {
        [self.mods.shift, self.mods.command, self.mods.alt, self.mods.ctrl].iter().filter(|b| **b).count()
    }
}

pub fn enabled(c: &Command, ctx: &Ctx) -> bool {
    match c.when {
        When::Always => true,
        When::Document => ctx.has_document,
        When::Pieces => ctx.pieces > 0,
        When::SeveralPieces => ctx.pieces > 1,
        When::SeveralSelected => ctx.selected > 1,
        When::TwoSelected => ctx.selected == 2,
        When::Selection => ctx.selected > 0,
        When::OnePiece => ctx.selected == 1,
        When::Step => ctx.has_document && ctx.step.is_some_and(|i| i < ctx.steps),
        When::StepSelection => ctx.has_document && ctx.step.is_some_and(|i| i < ctx.steps) && ctx.selected > 0,
        When::StepHasNext => ctx.has_document && ctx.step.is_some_and(|i| i + 1 < ctx.steps),
        When::StepHasPrev => ctx.has_document && ctx.step.is_some_and(|i| i > 0 && i < ctx.steps),
        When::CanUndo => ctx.can_undo,
        When::CanRedo => ctx.can_redo,
        When::Animate => ctx.has_document && ctx.workspace == Workspace::Animate,
        When::Submodels => ctx.has_document && ctx.submodels > 0,
    }
}

/// Why a command is disabled, for the palette; None when it is enabled.
pub fn why_disabled(c: &Command, ctx: &Ctx) -> Option<&'static str> {
    if enabled(c, ctx) {
        return None;
    }
    Some(match c.when {
        When::Document => "Needs a document",
        When::Pieces => "Needs a model with pieces",
        When::SeveralPieces => "Needs at least two pieces",
        When::SeveralSelected => "Select two or more pieces",
        When::TwoSelected => "Select two pieces",
        When::Selection => "Needs a selection",
        When::OnePiece => "Select one piece first",
        When::Step => "Choose a step first",
        When::StepSelection => {
            if ctx.step.is_none_or(|i| i >= ctx.steps) { "Choose a step first" } else { "Needs a selection" }
        }
        When::StepHasNext => "Needs a following step",
        When::StepHasPrev => "Already the first step",
        When::CanUndo => "Nothing to undo",
        When::CanRedo => "Nothing to redo",
        When::Animate => "Switch to Animate first",
        When::Submodels => "Needs a model with submodels",
        _ => "Coming soon",
    })
}

/// The command's title now: "Undo Delete" names the edit undo would take back.
pub fn title(c: &Command, ctx: &Ctx) -> String {
    let named = |base: &str, name: &str| if name.is_empty() { base.to_owned() } else { format!("{base} {name}") };
    match c.id {
        "edit.undo" => named("Undo", &ctx.undo_name),
        "edit.redo" => named("Redo", &ctx.redo_name),
        "view.local_axes" => if ctx.local_axes { "Local Axes" } else { "World Axes" }.to_owned(),
        "edit.collision" => if ctx.collision { "Collision Checks On" } else { "Collision Checks Off" }.to_owned(),
        "transport.play" => if ctx.playing { "Pause" } else { "Play" }.to_owned(),
        "view.joints" => if ctx.joints { "Hide Joint Markers" } else { "Show Joint Markers" }.to_owned(),
        "edit.smart_joints" => if ctx.smart_joints { "Smart Joints On" } else { "Smart Joints Off" }.to_owned(),
        "view.orthographic" => if ctx.orthographic { "Orthographic" } else { "Perspective" }.to_owned(),
        "view.timeline" => if ctx.timeline_minimized { "Expand Timeline" } else { "Minimize Timeline" }.to_owned(),
        "view.record" => if ctx.recording { "Stop Recording Viewport" } else { "Record Viewport" }.to_owned(),
        _ => c.title.to_owned(),
    }
}

/// The only way a command runs. False for an unknown or disabled id.
pub fn run(app: &mut BrickMotionApp, id: &str) -> bool {
    let Some(c) = find(id) else { return false };
    // Nothing runs behind "Save changes?".
    if app.confirm.is_some() || !enabled(c, &app.ctx()) {
        return false;
    }
    app.execute(c.id)
}

pub fn registry() -> &'static [Command] {
    REGISTRY
}

pub fn find(id: &str) -> Option<&'static Command> {
    REGISTRY.iter().find(|c| c.id == id)
}

/// The ribbon tabs of each workspace, in order.
pub fn tabs(w: Workspace) -> &'static [&'static str] {
    match w {
        Workspace::Build => &["Model", "Parts", "Steps", "Inspect", "Suggest", "View", "Look", "Settings"],
        Workspace::Animate => &["Build Video", "Keyframes", "Camera", "Motion", "Sound", "Output", "Look", "Settings"],
    }
}

/// Tabs that hold the same tools in both workspaces, whichever one a command names.
const SHARED_TABS: [&str; 2] = ["Look", "Settings"];

/// The commands on a ribbon tab, in order.
pub fn ribbon(w: Workspace, tab: &str) -> impl Iterator<Item = &'static Command> {
    REGISTRY.iter().filter(move |c| c.tab == tab && (c.workspace == w || SHARED_TABS.contains(&tab)))
}

static REGISTRY: &[Command] = &[
    Command { id: "model.add_part", title: "Add Part", icon: Icon::Plus, keys: Some("P"), tip: "Pick a part from the library and place it on the studs under the pointer.", workspace: Workspace::Build, tab: "Parts", group: "Insert", when: When::Document, menu: Menu::Model },
    Command { id: "model.inventory", title: "Inventory", icon: Icon::Inventory, keys: None, tip: "Import a Rebrickable CSV or Studio parts-bin file as pieces.", workspace: Workspace::Build, tab: "Parts", group: "Insert", when: When::Document, menu: Menu::None },
    Command { id: "model.replace", title: "Replace", icon: Icon::Replace, keys: None, tip: "Swap the part, keeping position and colour.", workspace: Workspace::Build, tab: "Parts", group: "Change", when: When::Selection, menu: Menu::Model },
    Command { id: "model.recolour", title: "Recolour", icon: Icon::Paint, keys: None, tip: "Apply a colour to every selected piece.", workspace: Workspace::Build, tab: "Parts", group: "Change", when: When::Selection, menu: Menu::Model },
    Command { id: "step.edit", title: "Edit Step…", icon: Icon::Step, keys: None, tip: "Edit the chosen step's title, notes, pause and build order.", workspace: Workspace::Build, tab: "Steps", group: "Step", when: When::Step, menu: Menu::Steps },
    Command { id: "step.insert_before", title: "Insert Step Before", icon: Icon::Plus, keys: None, tip: "Insert an empty build step before the chosen step.", workspace: Workspace::Build, tab: "Steps", group: "Step", when: When::Step, menu: Menu::Steps },
    Command { id: "step.insert_after", title: "Insert Step After", icon: Icon::Plus, keys: None, tip: "Insert an empty build step after the chosen step.", workspace: Workspace::Build, tab: "Steps", group: "Step", when: When::Step, menu: Menu::Steps },
    Command { id: "step.delete", title: "Delete Step", icon: Icon::Close, keys: None, tip: "Delete the chosen step, moving its pieces to a neighbour.", workspace: Workspace::Build, tab: "Steps", group: "Step", when: When::Step, menu: Menu::Steps },
    Command { id: "step.split", title: "Split at Selection", icon: Icon::Razor, keys: None, tip: "Split the selected pieces of this step into a new step after it.", workspace: Workspace::Build, tab: "Steps", group: "Order", when: When::StepSelection, menu: Menu::Steps },
    Command { id: "step.merge", title: "Merge with Next", icon: Icon::Group, keys: None, tip: "Merge the next build step into the chosen step.", workspace: Workspace::Build, tab: "Steps", group: "Order", when: When::StepHasNext, menu: Menu::Steps },
    Command { id: "step.move_up", title: "Move Step Up", icon: Icon::Up, keys: None, tip: "Move the chosen step earlier in the build order.", workspace: Workspace::Build, tab: "Steps", group: "Order", when: When::StepHasPrev, menu: Menu::Steps },
    Command { id: "step.move_down", title: "Move Step Down", icon: Icon::Down, keys: None, tip: "Move the chosen step later in the build order.", workspace: Workspace::Build, tab: "Steps", group: "Order", when: When::StepHasNext, menu: Menu::Steps },
    Command { id: "step.play", title: "Play Step", icon: Icon::Play, keys: None, tip: "Play only the chosen build step.", workspace: Workspace::Build, tab: "Steps", group: "Show", when: When::Step, menu: Menu::Steps },
    Command { id: "step.show_all", title: "Show All Steps", icon: Icon::Eye, keys: None, tip: "Show all steps of the model together.", workspace: Workspace::Build, tab: "Steps", group: "Show", when: When::Document, menu: Menu::Steps },
    Command { id: "view.fit", title: "Fit All", icon: Icon::Fit, keys: Some("F"), tip: "Frame the whole model.", workspace: Workspace::Build, tab: "View", group: "Camera", when: When::Always, menu: Menu::View },
    Command { id: "view.frame_selection", title: "Frame Selection", icon: Icon::LookAt, keys: Some("⌘F"), tip: "Frame the selected pieces.", workspace: Workspace::Build, tab: "View", group: "Camera", when: When::Selection, menu: Menu::View },
    Command { id: "view.home", title: "Home View", icon: Icon::Home, keys: Some("H"), tip: "Return to the starting view.", workspace: Workspace::Build, tab: "View", group: "Camera", when: When::Always, menu: Menu::View },
    Command { id: "view.front", title: "Front", icon: Icon::ViewFront, keys: None, tip: "Look at the model from the front.", workspace: Workspace::Build, tab: "View", group: "Views", when: When::Document, menu: Menu::View },
    Command { id: "view.back", title: "Back", icon: Icon::ViewBack, keys: None, tip: "Look at the model from the back.", workspace: Workspace::Build, tab: "View", group: "Views", when: When::Document, menu: Menu::View },
    Command { id: "view.left", title: "Left", icon: Icon::ViewLeft, keys: None, tip: "Look at the model from the left.", workspace: Workspace::Build, tab: "View", group: "Views", when: When::Document, menu: Menu::View },
    Command { id: "view.right", title: "Right", icon: Icon::ViewRight, keys: None, tip: "Look at the model from the right.", workspace: Workspace::Build, tab: "View", group: "Views", when: When::Document, menu: Menu::View },
    Command { id: "view.top", title: "Top", icon: Icon::ViewTop, keys: None, tip: "Look at the model from the top.", workspace: Workspace::Build, tab: "View", group: "Views", when: When::Document, menu: Menu::View },
    Command { id: "view.bottom", title: "Bottom", icon: Icon::ViewBottom, keys: None, tip: "Look at the model from the bottom.", workspace: Workspace::Build, tab: "View", group: "Views", when: When::Document, menu: Menu::View },
    Command { id: "view.staged_parts", title: "Staged Parts", icon: Icon::Stage, keys: None, tip: "Show the parts waiting on the floor at 0:00, to move and turn them; run again for the assembled model.", workspace: Workspace::Build, tab: "View", group: "Staging", when: When::Pieces, menu: Menu::View },
    Command { id: "view.orthographic", title: "Orthographic", icon: Icon::Ortho, keys: None, tip: "Switch between perspective and orthographic projection.", workspace: Workspace::Build, tab: "View", group: "Projection", when: When::Document, menu: Menu::View },
    Command { id: "model.look", title: "Look", icon: Icon::Sun, keys: None, tip: "Open Look: the scene, shading and detail every video is drawn with.", workspace: Workspace::Build, tab: "", group: "View", when: When::Document, menu: Menu::None },
    Command { id: "model.import", title: "Import", icon: Icon::Import, keys: None, tip: "Open an LDraw or BrickMotion model.", workspace: Workspace::Build, tab: "Model", group: "Insert", when: When::Always, menu: Menu::None },
    Command { id: "model.move", title: "Move", icon: Icon::Move, keys: Some("M"), tip: "Drag the selection along the arrows; it snaps to studs and holes.", workspace: Workspace::Build, tab: "Model", group: "Modify", when: When::Document, menu: Menu::None },
    Command { id: "model.rotate", title: "Turn", icon: Icon::Rotate, keys: Some("R"), tip: "Turn the selection 90° clockwise around its centre.", workspace: Workspace::Build, tab: "Model", group: "Modify", when: When::Selection, menu: Menu::Edit },
    Command { id: "model.duplicate", title: "Duplicate", icon: Icon::Copy, keys: Some("⌘D"), tip: "Copy the selection and offset the copy by one stud.", workspace: Workspace::Build, tab: "Model", group: "Modify", when: When::Selection, menu: Menu::Edit },
    Command { id: "model.make_submodel", title: "Make Submodel", icon: Icon::Group, keys: Some("⌥⌘G"), tip: "Turn the selected pieces into a submodel used once, in their place.", workspace: Workspace::Build, tab: "Model", group: "Arrange", when: When::SeveralSelected, menu: Menu::Model },
    Command { id: "model.fit_together", title: "Fit Together", icon: Icon::Magnet, keys: None, tip: "Seat the second piece you chose on a free connector of the first.", workspace: Workspace::Build, tab: "Model", group: "Arrange", when: When::TwoSelected, menu: Menu::Model },
    Command { id: "model.extract", title: "Extract", icon: Icon::Extract, keys: None, tip: "Replace the selected submodel with its own pieces.", workspace: Workspace::Build, tab: "Model", group: "Arrange", when: When::Selection, menu: Menu::Model },
    Command { id: "model.to_step", title: "To Step", icon: Icon::Step, keys: None, tip: "Gather the selected pieces into the chosen build step.", workspace: Workspace::Build, tab: "Model", group: "Arrange", when: When::StepSelection, menu: Menu::Steps },
    Command { id: "inspect.model_checks", title: "Model Checks", icon: Icon::Checks, keys: None, tip: "Check the model for overlaps, unsupported parts, tipping groups and missing definitions.", workspace: Workspace::Build, tab: "Inspect", group: "Checks", when: When::Document, menu: Menu::Model },
    Command { id: "model.seat_loose", title: "Seat Loose", icon: Icon::Seat, keys: None, tip: "Find pieces placed a little off their connectors and seat them in one undo step.", workspace: Workspace::Build, tab: "Inspect", group: "Checks", when: When::SeveralPieces, menu: Menu::Model },
    Command { id: "model.what_fits", title: "What Fits", icon: Icon::Search, keys: None, tip: "Show what BrickNet builders attach here and parts that fit a free connection.", workspace: Workspace::Build, tab: "Suggest", group: "Compatible", when: When::OnePiece, menu: Menu::Model },
    Command { id: "model.build_settings", title: "Build Settings", icon: Icon::Sliders, keys: None, tip: "Open Build Settings to adjust pacing, build order and flight paths.", workspace: Workspace::Build, tab: "Settings", group: "Project", when: When::Document, menu: Menu::Model },
    Command { id: "model.assembly_planes", title: "Assembly Planes", icon: Icon::Target, keys: None, tip: "Place floor build locations and facing angles for the main model and submodels.", workspace: Workspace::Build, tab: "Model", group: "Configure", when: When::Document, menu: Menu::Model },
    Command { id: "video.plan_build", title: "Plan Build", icon: Icon::Plan, keys: None, tip: "Work out the build order and flights for the video.", workspace: Workspace::Animate, tab: "Build Video", group: "Plan", when: When::Pieces, menu: Menu::None },
    Command { id: "video.regenerate", title: "Rebuild", icon: Icon::Regen, keys: None, tip: "Discard the current plan and plan the build again.", workspace: Workspace::Animate, tab: "Build Video", group: "Plan", when: When::Pieces, menu: Menu::None },
    Command { id: "video.order", title: "Regenerate Build Steps", icon: Icon::Step, keys: None, tip: "Reorder the model's steps to follow the planned build order.", workspace: Workspace::Animate, tab: "Build Video", group: "Plan", when: When::Pieces, menu: Menu::None },
    Command { id: "video.staging", title: "Staging", icon: Icon::Stage, keys: None, tip: "Open Build Staging to arrange waiting parts on the floor.", workspace: Workspace::Animate, tab: "Look", group: "Staging", when: When::Document, menu: Menu::None },
    Command { id: "video.assembly_planes", title: "Assembly Planes", icon: Icon::Target, keys: None, tip: "Place floor build locations and facing angles for the main model and submodels.", workspace: Workspace::Animate, tab: "Build Video", group: "Configure", when: When::Document, menu: Menu::None },
    Command { id: "video.straighten", title: "Straighten", icon: Icon::Rotate, keys: None, tip: "Put back waiting parts that were moved or turned by hand.", workspace: Workspace::Animate, tab: "Look", group: "Staging", when: When::Pieces, menu: Menu::None },
    Command { id: "look.renderer", title: "Renderer", icon: Icon::Layers, keys: None, tip: "Choose the shading, path tracing and detail every video is drawn with.", workspace: Workspace::Animate, tab: "Look", group: "Render", when: When::Document, menu: Menu::None },
    Command { id: "look.scene", title: "Scene", icon: Icon::Sun, keys: None, tip: "Choose the backdrop and light every video is drawn in.", workspace: Workspace::Animate, tab: "Look", group: "Render", when: When::Document, menu: Menu::None },
    Command { id: "video.flights", title: "Flights", icon: Icon::Fly, keys: None, tip: "Open Build Settings at the flight path options.", workspace: Workspace::Animate, tab: "Build Video", group: "Configure", when: When::Document, menu: Menu::None },
    Command { id: "video.add_key", title: "Insert Key", icon: Icon::Keys, keys: None, tip: "Key the chosen object's property at the playhead, with the value it has there.", workspace: Workspace::Animate, tab: "Keyframes", group: "Keys", when: When::Document, menu: Menu::None },
    Command { id: "video.bake_flight", title: "Bake Flight", icon: Icon::Fly, keys: None, tip: "Bake the chosen parts' planned flights into keys you can edit on the Keyframes clock.", workspace: Workspace::Animate, tab: "Build Video", group: "Keys", when: When::Document, menu: Menu::None },
    Command { id: "video.group", title: "Group", icon: Icon::Group, keys: None, tip: "Picking a key frame on one Keys row picks it on every row, so the rows move together.", workspace: Workspace::Animate, tab: "Keyframes", group: "Keys", when: When::Document, menu: Menu::None },
    Command { id: "video.camera_key", title: "Camera Key", icon: Icon::Cam, keys: None, tip: "Add a camera key from the view at the playhead (or update the key there).", workspace: Workspace::Animate, tab: "Camera", group: "Track", when: When::Pieces, menu: Menu::None },
    Command { id: "video.auto_direct", title: "Auto-Direct", icon: Icon::Wand, keys: None, tip: "Auto-Direct: write a camera track from the build, with keys and moves you can then change", workspace: Workspace::Animate, tab: "Camera", group: "Track", when: When::Pieces, menu: Menu::None },
    Command { id: "video.follow", title: "Follow Camera", icon: Icon::Target, keys: None, tip: "Play the Camera track in the viewport.", workspace: Workspace::Animate, tab: "Camera", group: "Track", when: When::Document, menu: Menu::None },
    Command { id: "motion.build", title: "Build Motion", icon: Icon::Fly, keys: None, tip: "Open Build Motion: flight duration, landing, hover and easing for the project, a step or the selected parts.", workspace: Workspace::Animate, tab: "Motion", group: "Motion", when: When::Document, menu: Menu::None },
    Command { id: "view.joints", title: "Joint Markers", icon: Icon::Rotate, keys: None, tip: "Show a marker at every joint that moves; click one to turn or detach it.", workspace: Workspace::Animate, tab: "Motion", group: "Joints", when: When::Document, menu: Menu::View },
    Command { id: "object.arrival_direction", title: "Insert Direction", icon: Icon::Down, keys: None, tip: "Make the selected parts arrive along the axis nearest the current view.", workspace: Workspace::Animate, tab: "Motion", group: "Joints", when: When::Selection, menu: Menu::None },
    Command { id: "video.scene_cameras", title: "Scene Cameras", icon: Icon::Vid, keys: None, tip: "Open the Camera panel: save views as cameras and look through them.", workspace: Workspace::Animate, tab: "Camera", group: "Views", when: When::Document, menu: Menu::None },
    Command { id: "video.export_camera", title: "Export Camera", icon: Icon::Cam, keys: None, tip: "Open the Camera panel at the camera a video records.", workspace: Workspace::Animate, tab: "Camera", group: "Views", when: When::Document, menu: Menu::None },
    Command { id: "video.snap_sound", title: "Snap Sound", icon: Icon::Wave, keys: None, tip: "Open Snap Sound settings to shape, mix and preview brick snap audio.", workspace: Workspace::Animate, tab: "Sound", group: "Snaps", when: When::Document, menu: Menu::None },
    Command { id: "output.export_movie", title: "Export Movie", icon: Icon::Vid, keys: None, tip: "Render a video of the build, the keyframes or a turntable with the current look.", workspace: Workspace::Animate, tab: "Output", group: "Output", when: When::Pieces, menu: Menu::None },
    Command { id: "output.export_still", title: "Export Still", icon: Icon::Cam, keys: None, tip: "Path trace a picture of the model in a video frame shape.", workspace: Workspace::Animate, tab: "Output", group: "Output", when: When::Pieces, menu: Menu::None },
    Command { id: "output.render_queue", title: "Render Queue", icon: Icon::Queue, keys: None, tip: "Show the exports waiting, rendering and finished.", workspace: Workspace::Animate, tab: "Output", group: "Output", when: When::Always, menu: Menu::Window },
    Command { id: "view.look", title: "Look…", icon: Icon::Sun, keys: None, tip: "Open Look: the scene, shading and detail every video is drawn with.", workspace: Workspace::Animate, tab: "", group: "View", when: When::Document, menu: Menu::View },
    Command { id: "file.export_ldraw", title: "Export LDraw…", icon: Icon::Up, keys: Some("⇧⌘E"), tip: "Export the model as an LDraw MPD, with its submodels and steps.", workspace: Workspace::Build, tab: "", group: "File", when: When::Document, menu: Menu::File },
    Command { id: "file.export_movie", title: "Export Movie…", icon: Icon::Vid, keys: None, tip: "Render a video of the build, the keyframes or a turntable with the current look.", workspace: Workspace::Build, tab: "", group: "File", when: When::Pieces, menu: Menu::File },
    Command { id: "file.export_still", title: "Export Still…", icon: Icon::Cam, keys: None, tip: "Path trace a picture of the model in a video frame shape.", workspace: Workspace::Build, tab: "", group: "File", when: When::Pieces, menu: Menu::File },
    Command { id: "file.export_submodels", title: "Export All Submodel Videos…", icon: Icon::Vid, keys: None, tip: "Export a video of every submodel into one folder.", workspace: Workspace::Build, tab: "", group: "File", when: When::Submodels, menu: Menu::File },
    Command { id: "file.export_plan", title: "Export Plan…", icon: Icon::File, keys: None, tip: "Export the build plan as JSON.", workspace: Workspace::Build, tab: "", group: "File", when: When::Document, menu: Menu::File },
    Command { id: "edit.copy_viewport", title: "Copy Viewport Image", icon: Icon::Copy, keys: None, tip: "Copy what the viewport shows as an image.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Document, menu: Menu::Edit },
    Command { id: "file.open", title: "Open…", icon: Icon::File, keys: Some("⌘O"), tip: "Open a BrickMotion project or an LDraw model.", workspace: Workspace::Build, tab: "", group: "File", when: When::Always, menu: Menu::File },
    Command { id: "file.import_inventory", title: "Import Parts Inventory…", icon: Icon::Inventory, keys: None, tip: "Import a Rebrickable CSV or Studio parts-bin file as pieces.", workspace: Workspace::Build, tab: "", group: "File", when: When::Document, menu: Menu::File },
    Command { id: "app.about", title: "About BrickMotion", icon: Icon::Help, keys: None, tip: "Versions of the app, engine and renderer.", workspace: Workspace::Build, tab: "", group: "App", when: When::Always, menu: Menu::App },
    Command { id: "app.settings", title: "Settings…", icon: Icon::Gear, keys: Some("⌘,"), tip: "Theme, building defaults, autosave and more.", workspace: Workspace::Build, tab: "Settings", group: "App", when: When::Always, menu: Menu::App },
    Command { id: "app.quit", title: "Quit BrickMotion", icon: Icon::Close, keys: Some("⌘Q"), tip: "Quit, asking to save an edited document first.", workspace: Workspace::Build, tab: "", group: "App", when: When::Always, menu: Menu::App },
    Command { id: "file.new", title: "New", icon: Icon::Plus, keys: Some("⌘N"), tip: "Start an empty project.", workspace: Workspace::Build, tab: "", group: "File", when: When::Always, menu: Menu::File },
    Command { id: "file.save", title: "Save", icon: Icon::Down, keys: Some("⌘S"), tip: "Save the project as a .brickmotion file.", workspace: Workspace::Build, tab: "", group: "File", when: When::Document, menu: Menu::File },
    Command { id: "file.save_as", title: "Save As…", icon: Icon::Down, keys: Some("⇧⌘S"), tip: "Save the project under a new name.", workspace: Workspace::Build, tab: "", group: "File", when: When::Document, menu: Menu::File },
    Command { id: "edit.undo", title: "Undo", icon: Icon::Undo, keys: Some("⌘Z"), tip: "Undo the last edit.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::CanUndo, menu: Menu::Edit },
    Command { id: "edit.redo", title: "Redo", icon: Icon::Redo, keys: Some("⇧⌘Z"), tip: "Redo the edit you undid.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::CanRedo, menu: Menu::Edit },
    Command { id: "edit.delete", title: "Delete", icon: Icon::Close, keys: Some("⌫"), tip: "Delete the selected pieces.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Selection, menu: Menu::Edit },
    Command { id: "edit.select_same_part", title: "Select Same Part", icon: Icon::Cursor, keys: None, tip: "Add every piece of the selected parts' shapes, in any colour.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Selection, menu: Menu::Edit },
    Command { id: "edit.select_same_colour", title: "Select Same Colour", icon: Icon::Paint, keys: None, tip: "Add every piece in the selected pieces' colours.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Selection, menu: Menu::Edit },
    Command { id: "edit.select_all", title: "Select All", icon: Icon::Cursor, keys: Some("⌘A"), tip: "Select every piece that is not hidden.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Pieces, menu: Menu::Edit },
    Command { id: "edit.select_none", title: "Select None", icon: Icon::Cursor, keys: Some("Esc"), tip: "Clear the selection.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Selection, menu: Menu::Edit },
    Command { id: "edit.hide", title: "Hide Selection", icon: Icon::EyeOff, keys: None, tip: "Hide the selected pieces until Show All.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Selection, menu: Menu::Edit },
    Command { id: "edit.show_all", title: "Show All", icon: Icon::Eye, keys: None, tip: "Show every hidden piece.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Pieces, menu: Menu::Edit },
    Command { id: "view.timeline", title: "Minimize Timeline", icon: Icon::Down, keys: Some("T"), tip: "Fold the timeline down to its playback bar, or bring it back.", workspace: Workspace::Animate, tab: "", group: "View", when: When::Animate, menu: Menu::View },
    Command { id: "view.record", title: "Record Viewport", icon: Icon::Vid, keys: Some("⌥⇧⌘R"), tip: "Record what the viewport shows as a movie.", workspace: Workspace::Animate, tab: "Output", group: "View", when: When::Document, menu: Menu::View },
    Command { id: "view.palette", title: "Command Palette…", icon: Icon::Search, keys: Some("⌘K"), tip: "Find any command by name.", workspace: Workspace::Build, tab: "", group: "View", when: When::Always, menu: Menu::Help },
    Command { id: "tool.select", title: "Select Tool", icon: Icon::Cursor, keys: Some("V"), tip: "Pick pieces in the viewport.", workspace: Workspace::Build, tab: "", group: "Tools", when: When::Document, menu: Menu::None },
    Command { id: "model.scale_tool", title: "Scale Tool", icon: Icon::Scale, keys: Some("S"), tip: "Stretch the selection with the square handles, or evenly with the centre disc. Scaled parts no longer fit real ones.", workspace: Workspace::Build, tab: "", group: "Tools", when: When::Document, menu: Menu::None },
    Command { id: "model.rotate_tool", title: "Rotate Tool", icon: Icon::Rotate, keys: None, tip: "Turn the selection interactively with the rotate rings.", workspace: Workspace::Build, tab: "", group: "Tools", when: When::Document, menu: Menu::None },
    Command { id: "model.rotate_back", title: "Turn Back", icon: Icon::Rotate, keys: Some("⇧R"), tip: "Turn the selection 90° anticlockwise around its centre.", workspace: Workspace::Build, tab: "", group: "Modify", when: When::Selection, menu: Menu::Edit },
    Command { id: "edit.clone", title: "Clone", icon: Icon::Copy, keys: Some("C"), tip: "Duplicate the selection in place.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Selection, menu: Menu::Edit },
    Command { id: "edit.raise", title: "Raise", icon: Icon::Up, keys: Some("E"), tip: "Raise the selection by one plate (hold ⌥ for one brick).", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Selection, menu: Menu::Edit },
    Command { id: "edit.lower", title: "Lower", icon: Icon::Down, keys: Some("Q"), tip: "Lower the selection by one plate (hold ⌥ for one brick).", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Selection, menu: Menu::Edit },
    Command { id: "edit.nudge_left", title: "Nudge Left", icon: Icon::Move, keys: Some("←"), tip: "Move the selection one stud left along the view.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Selection, menu: Menu::None },
    Command { id: "edit.nudge_right", title: "Nudge Right", icon: Icon::Move, keys: Some("→"), tip: "Move the selection one stud right along the view.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Selection, menu: Menu::None },
    Command { id: "edit.nudge_up", title: "Nudge Forward", icon: Icon::Move, keys: Some("↑"), tip: "Move the selection one stud away from the view.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Selection, menu: Menu::None },
    Command { id: "edit.nudge_down", title: "Nudge Back", icon: Icon::Move, keys: Some("↓"), tip: "Move the selection one stud toward the view.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Selection, menu: Menu::None },
    Command { id: "edit.copy", title: "Copy", icon: Icon::Copy, keys: Some("⌘C"), tip: "Copy the selected pieces to the clipboard.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Selection, menu: Menu::Edit },
    Command { id: "edit.cut", title: "Cut", icon: Icon::Razor, keys: Some("⌘X"), tip: "Copy the selected pieces to the clipboard and delete them.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Selection, menu: Menu::Edit },
    Command { id: "edit.paste", title: "Paste", icon: Icon::Plus, keys: Some("⌘V"), tip: "Paste pieces from the clipboard.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Document, menu: Menu::Edit },
    Command { id: "view.local_axes", title: "Local Axes", icon: Icon::Target, keys: Some("L"), tip: "Switch the gizmo between local and world axes.", workspace: Workspace::Build, tab: "", group: "View", when: When::Document, menu: Menu::None },
    Command { id: "edit.smart_joints", title: "Smart Joints", icon: Icon::Rotate, keys: Some("J"), tip: "Rotate jointed parts about their real hinge, ball or slide axis with live collision limits.", workspace: Workspace::Build, tab: "Model", group: "Joints", when: When::Document, menu: Menu::Model },
    Command { id: "edit.collision", title: "Collision Checks", icon: Icon::Magnet, keys: Some("K"), tip: "Turn collision checks on or off while placing parts.", workspace: Workspace::Build, tab: "", group: "Edit", when: When::Document, menu: Menu::Model },
    Command { id: "step.play_to_end", title: "Play to End", icon: Icon::Play, keys: None, tip: "Play from the chosen build step to the end of the build.", workspace: Workspace::Build, tab: "", group: "Steps", when: When::Step, menu: Menu::Steps },
    Command { id: "step.appearance_assembled", title: "Assembled through This Step", icon: Icon::Eye, keys: None, tip: "Show the model assembled through the chosen step.", workspace: Workspace::Build, tab: "", group: "Steps", when: When::Step, menu: Menu::Steps },
    Command { id: "step.appearance_separated", title: "Separated from Earlier Steps", icon: Icon::Eye, keys: None, tip: "Lift the chosen step's parts clear of earlier steps.", workspace: Workspace::Build, tab: "", group: "Steps", when: When::Step, menu: Menu::Steps },
    Command { id: "step.appearance_laid_out", title: "Lay Out These Parts", icon: Icon::Stage, keys: None, tip: "Lay out the chosen step's parts on the floor beside the model.", workspace: Workspace::Build, tab: "", group: "Steps", when: When::Step, menu: Menu::Steps },
    Command { id: "step.appearance_exploded", title: "Explode This Step", icon: Icon::Extract, keys: None, tip: "Spread the chosen step's parts outward to inspect them.", workspace: Workspace::Build, tab: "", group: "Steps", when: When::Step, menu: Menu::Steps },
    Command { id: "video.standard_preview", title: "Try Standard Preview", icon: Icon::Plan, keys: None, tip: "Plan quickly in authored step order without checking flight paths.", workspace: Workspace::Animate, tab: "", group: "Plan", when: When::Pieces, menu: Menu::None },
    Command { id: "transport.play", title: "Play", icon: Icon::Play, keys: Some("Space"), tip: "Play or pause the planned build.", workspace: Workspace::Animate, tab: "", group: "Playback", when: When::Document, menu: Menu::None },
    Command { id: "transport.start", title: "Jump to Start", icon: Icon::Prev, keys: Some("Home"), tip: "Seek to the start of the build.", workspace: Workspace::Animate, tab: "", group: "Playback", when: When::Document, menu: Menu::None },
    Command { id: "transport.end", title: "Jump to End", icon: Icon::Next, keys: Some("End"), tip: "Seek to the end of the build.", workspace: Workspace::Animate, tab: "", group: "Playback", when: When::Document, menu: Menu::None },
    Command { id: "transport.prev_step", title: "Previous Step", icon: Icon::Prev, keys: Some("⇧←"), tip: "Jump to the previous build step on the timeline.", workspace: Workspace::Animate, tab: "", group: "Playback", when: When::Animate, menu: Menu::None },
    Command { id: "transport.next_step", title: "Next Step", icon: Icon::Next, keys: Some("⇧→"), tip: "Jump to the next build step on the timeline.", workspace: Workspace::Animate, tab: "", group: "Playback", when: When::Animate, menu: Menu::None },
    Command { id: "model.new_submodel", title: "New Submodel", icon: Icon::Plus, keys: None, tip: "Add an empty submodel to this project.", workspace: Workspace::Build, tab: "", group: "Model", when: When::Document, menu: Menu::Model },
    Command { id: "model.make_unique", title: "Make Unique", icon: Icon::Copy, keys: None, tip: "Give this use of a submodel its own copy, so edits change only it.", workspace: Workspace::Build, tab: "", group: "Model", when: When::Selection, menu: Menu::Model },
    Command { id: "model.ungroup", title: "Remove from Group", icon: Icon::Group, keys: None, tip: "Take the selected pieces out of their group.", workspace: Workspace::Build, tab: "", group: "Model", when: When::Selection, menu: Menu::Model },
    Command { id: "model.group", title: "Group…", icon: Icon::Group, keys: None, tip: "Name a group for the selected pieces, so you can select them together.", workspace: Workspace::Build, tab: "", group: "Model", when: When::Selection, menu: Menu::Model },
    Command { id: "help.guide", title: "BrickMotion Help", icon: Icon::Help, keys: None, tip: "A short guide to building, animating and exporting, in your browser.", workspace: Workspace::Build, tab: "", group: "Help", when: When::Always, menu: Menu::Help },
    Command { id: "help.shortcuts", title: "Keyboard Shortcuts", icon: Icon::Search, keys: None, tip: "List every command and its keyboard shortcut.", workspace: Workspace::Build, tab: "", group: "Help", when: When::Always, menu: Menu::Help },
];
