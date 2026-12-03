//! Editing state (active tool, axes, collision, colour, step) and the keyboard/menu edits.
use crate::BrickMotionApp;
use crate::notices::Notice;

/// The active viewport tool.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Tool {
    #[default]
    Select,
    Move,
    Rotate,
    Scale,
}

/// Editing state owned by the app and lent to the viewport and chrome each frame.
/// What a plain viewport click selects when a piece sits inside a submodel.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum PickScope {
    /// Select the whole submodel instance in the focused model (individual pieces once inside
    /// that submodel, or when holding ⌥ Option). Matches web behaviour.
    #[default]
    Submodels,
    /// Always select the individual brick under the pointer (hold ⌥ Option for its submodel).
    Pieces,
}

#[derive(Debug)]
pub struct EditState {
    pub tool: Tool,
    pub pick_scope: PickScope,
    pub local_axes: bool,
    pub collision: bool,
    /// Smart Joints: engage articulated joint rotation rings & limits when a jointed piece is selected.
    pub smart_joints: bool,
    /// LDraw colour code for newly placed parts (default 71: Light Bluish Grey).
    pub colour: i32,
    /// Step chosen in the Steps tab (new parts go here, or into the last step when None).
    pub step: Option<usize>,
    /// Live library part placement or mouse piece drag following the pointer, when active.
    pub placement: Option<crate::placement::Placement>,
    /// True while an ⌥-modified shortcut (e.g. ⌥E / ⌥Q) is being dispatched.
    pub(crate) alt_held: bool,
}

impl Default for EditState {
    fn default() -> Self {
        Self {
            tool: Tool::Select,
            pick_scope: PickScope::Submodels,
            local_axes: false,
            collision: true,
            smart_joints: false,
            colour: 71,
            step: None,
            placement: None,
            alt_held: false,
        }
    }
}

/// What Select Same matches on.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Same {
    Part,
    Colour,
}

/// Adds to the selection every visible piece that shares a part (or a colour) with it.
pub fn select_same(s: &bm::Session, by: Same) {
    let chosen = s.selection();
    if chosen.is_empty() {
        return;
    }
    let key = |p: u32| match by {
        Same::Part => s.part_at(p).name,
        Same::Colour => s.part_color(p).to_string(),
    };
    let wanted: std::collections::HashSet<String> = chosen.iter().map(|&p| key(p)).collect();
    s.select_all();
    let all = s.selection();
    let same: Vec<u32> = all
        .into_iter()
        .filter(|&p| wanted.contains(&key(p)))
        .collect();
    s.select(&same, bm::SelectMode::Replace);
}

/// Runs one engine edit against the current selection and surfaces any refusal as a notice.
pub fn selection_edit(
    app: &mut BrickMotionApp,
    f: impl FnOnce(&bm::Session, &[u32]) -> bm::Changed,
) {
    let sel = app.doc.session().selection();
    let changed = f(app.doc.session(), &sel);
    app.edited(changed);
}

/// How the selection stands in the build frame shown.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Staged {
    /// Drawn where the model has it: edits apply as usual.
    Seated,
    /// One waiting part with its own floor spot.
    Waiting(u32),
    /// Off its seat with no spot of its own to edit.
    Fixed,
}

pub(crate) fn staged(app: &mut BrickMotionApp) -> Staged {
    // While the video plays, keys edit the model as before (the plan goes stale and is redone).
    if app.transport.state.playing {
        return Staged::Seated;
    }
    let sel = app.doc.session().selection();
    let Some(vp) = app.doc.viewport() else {
        return Staged::Seated;
    };
    if !sel.iter().any(|&p| vp.is_piece_unseated(p)) {
        return Staged::Seated;
    }
    match sel[..] {
        [p] if vp.can_move_waiting_part(p) => Staged::Waiting(p),
        _ => Staged::Fixed,
    }
}

/// What was asked of pieces drawn away from their seats.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum StagedAsk {
    Move,
    Raise,
    Turn,
    Tilt,
    Scale,
}

/// Says which rule stopped `ask` on `pieces`.
pub fn refuse_staged(app: &mut BrickMotionApp, pieces: &[u32], ask: StagedAsk) {
    use bm::WaitingBlock as Block;
    let block = app.doc.viewport().and_then(|vp| {
        pieces
            .iter()
            .find_map(|&p| vp.waiting_block(p).map(|b| (p, b)))
    });
    let s = app.doc.session();
    let name = |p: u32| s.part_at(p).name.trim_end_matches(".dat").to_owned();
    let (title, detail): (String, &str) = match block {
        Some((_, Block::Arranged)) => (
            "Parts can't be moved in this view".into(),
            "This arrangement is only for looking. Show the assembled model to edit.",
        ),
        _ if pieces.len() > 1 => (
            "Select one part".into(),
            "Parts on the floor are moved and turned one at a time.",
        ),
        Some((p, Block::OwnPath)) => (
            format!("{} has its own flight path", name(p)),
            "A part with a saved flight path can't be moved or turned on the floor.",
        ),
        Some((p, Block::Group)) => (
            format!("{} waits as part of a group", name(p)),
            "It flies in together with other parts, so it has no floor position of its own.",
        ),
        Some((p, Block::Flying)) => (
            format!("{} is already flying in", name(p)),
            "Go to a time before its flight, while it is still on the floor.",
        ),
        Some((p, Block::NotShown)) => (
            format!("{} isn't on the floor yet", name(p)),
            "Its turn to wait comes later in the video.",
        ),
        None if ask == StagedAsk::Raise => (
            "Waiting parts stay on the floor".into(),
            "They can be moved and turned, not raised or lowered.",
        ),
        None if ask == StagedAsk::Tilt => (
            "Waiting parts stay flat on the floor".into(),
            "They can only be turned around Y while waiting.",
        ),
        None if ask == StagedAsk::Scale => (
            "Waiting parts can't be scaled".into(),
            "Show the assembled model to scale a part.",
        ),
        None if ask == StagedAsk::Turn => (
            format!(
                "{} can't be turned on the floor",
                pieces.first().map_or_else(String::new, |&p| name(p))
            ),
            "It can still be moved.",
        ),
        None => (
            "The build plan is updating".into(),
            "Try again when it finishes.",
        ),
    };
    crate::notices::push(
        &mut app.notices,
        Notice::Warning {
            title,
            detail: detail.into(),
        },
    );
}

pub fn nudge(app: &mut BrickMotionApp, delta: bm::Vec3) {
    match staged(app) {
        Staged::Seated => {}
        // The floor is level: only x and z move a waiting part.
        Staged::Waiting(p) if delta.x != 0.0 || delta.z != 0.0 => {
            let c = app
                .doc
                .session()
                .shift_waiting_part(p, bm::Vec3::new(delta.x, 0.0, delta.z));
            app.edited(c);
            return;
        }
        _ => {
            let ask = if delta.y == 0.0 {
                StagedAsk::Move
            } else {
                StagedAsk::Raise
            };
            let sel = app.doc.session().selection();
            return refuse_staged(app, &sel, ask);
        }
    }
    selection_edit(app, |s, sel| s.translate(sel, delta, false));
}

pub fn nudge_along(app: &mut BrickMotionApp, arrow: bm::Arrow) {
    let cam = app.doc.viewport().map(|v| v.camera()).unwrap_or_default();
    let axis = bm::arrow_axis(&cam, arrow);
    nudge(
        app,
        bm::Vec3::new(axis.x * bm::STUD, 0.0, axis.z * bm::STUD),
    );
}

pub fn raise(app: &mut BrickMotionApp, brick: bool) {
    let step = if brick { bm::BRICK } else { bm::PLATE };
    // −y is up in LDraw coordinates.
    nudge(app, bm::Vec3::new(0.0, -step, 0.0));
}

pub fn lower(app: &mut BrickMotionApp, brick: bool) {
    let step = if brick { bm::BRICK } else { bm::PLATE };
    nudge(app, bm::Vec3::new(0.0, step, 0.0));
}

/// Turns the selection 90° around +y through its centre (−y is up, so +90° is clockwise from above).
pub fn turn(app: &mut BrickMotionApp, clockwise: bool) {
    let pivot = app
        .doc
        .viewport()
        .map(|v| v.selection_center())
        .unwrap_or_default();
    let deg = if clockwise { 90.0 } else { -90.0 };
    match staged(app) {
        Staged::Seated => {}
        Staged::Waiting(p)
            if app
                .doc
                .viewport()
                .is_some_and(|vp| vp.can_turn_waiting_part(p)) =>
        {
            let c = app.doc.session().turn_waiting_part(p, deg);
            app.edited(c);
            return;
        }
        _ => {
            let sel = app.doc.session().selection();
            return refuse_staged(app, &sel, StagedAsk::Turn);
        }
    }
    selection_edit(app, |s, sel| {
        s.rotate(sel, bm::Vec3::new(0.0, 1.0, 0.0), deg, pivot, false)
    });
}

pub fn clone(app: &mut BrickMotionApp) {
    selection_edit(app, |s, sel| s.duplicate(sel, bm::Vec3::ZERO));
}

pub fn duplicate(app: &mut BrickMotionApp) {
    selection_edit(app, |s, sel| {
        s.duplicate(sel, bm::Vec3::new(bm::STUD, 0.0, 0.0))
    });
}

/// Copies the selection's LDraw text; false when nothing was copied.
pub fn copy(app: &mut BrickMotionApp) -> bool {
    let sel = app.doc.session().selection();
    let text = app.doc.session().copy(&sel);
    if text.is_empty() {
        return false;
    }
    let written = if !app.dialogs_enabled() {
        if app.clipboard_fails {
            Err("The clipboard could not be written.".to_owned())
        } else {
            app.clipboard = text;
            Ok(())
        }
    } else {
        arboard::Clipboard::new()
            .and_then(|mut cb| cb.set_text(text))
            .map_err(|e| e.to_string())
    };
    match written {
        Ok(()) => true,
        Err(detail) => {
            crate::notices::push(
                &mut app.notices,
                Notice::Warning {
                    title: "Couldn't copy".into(),
                    detail,
                },
            );
            false
        }
    }
}

/// Removes the selection only once its copy is on the clipboard.
pub fn cut(app: &mut BrickMotionApp) {
    if copy(app) {
        selection_edit(app, |s, sel| s.remove(sel));
    }
}

pub fn paste(app: &mut BrickMotionApp) {
    let text = if !app.dialogs_enabled() {
        app.clipboard.clone()
    } else {
        match arboard::Clipboard::new().and_then(|mut cb| cb.get_text()) {
            Ok(t) => t,
            Err(e) => {
                crate::notices::push(
                    &mut app.notices,
                    Notice::Warning {
                        title: "Couldn't paste".into(),
                        detail: e.to_string(),
                    },
                );
                return;
            }
        }
    };
    let changed = app.doc.session().paste(&text, bm::Vec3::ZERO);
    app.edited(changed);
}
