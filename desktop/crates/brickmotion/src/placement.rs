//! Live snapping placement controller: follows the pointer, turns, cycles grips, and commits.
use bm::library::PartMatch;
use bm::placement::{PlacementInput, PlacementPreview, PlacementState};
use bm::{Session, Vec2, Viewport};

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Placed {
    Done,
    Refused(String),
    Cancelled,
}

#[derive(Debug)]
pub struct Placement {
    pub part: PartMatch,
    input: PlacementInput,
    at: Vec2,
    request: u64,
    generation: u64,
    version: u64,
    step: Option<usize>,
    before: Option<usize>,
    awaiting: bool,
    pub state: PlacementState,
    pub reason: String,
    pub grip_count: u32,
    auto_grip: u32,
    /// A paste following the pointer: its pieces are already in the model (one undo step) at
    /// the copied spot; a click puts them where the preview is.
    paste: Option<PasteSource>,
}

#[derive(Debug, Clone)]
struct PasteSource {
    text: String,
    /// The anchor's world pose as pasted.
    original: bm::Pose,
}

/// `a * b` for row-major rotations.
fn mul(a: &bm::Mat3, b: &bm::Mat3) -> bm::Mat3 {
    let mut m = [0.0; 9];
    for r in 0..3 {
        for c in 0..3 {
            m[r * 3 + c] = (0..3).map(|k| a.m[r * 3 + k] * b.m[k * 3 + c]).sum();
        }
    }
    bm::Mat3 { m }
}

fn apply(a: &bm::Mat3, v: bm::Vec3) -> bm::Vec3 {
    bm::Vec3::new(
        a.m[0] * v.x + a.m[1] * v.y + a.m[2] * v.z,
        a.m[3] * v.x + a.m[4] * v.y + a.m[5] * v.z,
        a.m[6] * v.x + a.m[7] * v.y + a.m[8] * v.z,
    )
}

/// The world transform that takes the anchor from `from` to `to`.
fn transform_between(from: &bm::Pose, to: &bm::Pose) -> bm::Pose {
    let f = &from.rotation.m;
    // A piece's rotation can carry a mirror or scale, so invert in full, not by transpose.
    let det = f[0] * (f[4] * f[8] - f[5] * f[7]) - f[1] * (f[3] * f[8] - f[5] * f[6])
        + f[2] * (f[3] * f[7] - f[4] * f[6]);
    let inv = bm::Mat3 {
        m: [
            (f[4] * f[8] - f[5] * f[7]) / det,
            (f[2] * f[7] - f[1] * f[8]) / det,
            (f[1] * f[5] - f[2] * f[4]) / det,
            (f[5] * f[6] - f[3] * f[8]) / det,
            (f[0] * f[8] - f[2] * f[6]) / det,
            (f[2] * f[3] - f[0] * f[5]) / det,
            (f[3] * f[7] - f[4] * f[6]) / det,
            (f[1] * f[6] - f[0] * f[7]) / det,
            (f[0] * f[4] - f[1] * f[3]) / det,
        ],
    };
    let rotation = mul(&to.rotation, &inv);
    let turned = apply(&rotation, from.position);
    bm::Pose {
        rotation,
        position: bm::Vec3::new(
            to.position.x - turned.x,
            to.position.y - turned.y,
            to.position.z - turned.z,
        ),
    }
}

impl Placement {
    pub fn begin(
        part: PartMatch,
        colour: i32,
        collision: bool,
        step: Option<usize>,
        session: &Session,
        vp: &mut Viewport,
        at: Vec2,
    ) -> Placement {
        Self::begin_at(part, colour, collision, step, None, session, vp, at)
    }

    #[allow(clippy::too_many_arguments)]
    pub fn begin_at(
        part: PartMatch,
        colour: i32,
        collision: bool,
        step: Option<usize>,
        before: Option<usize>,
        session: &Session,
        vp: &mut Viewport,
        at: Vec2,
    ) -> Placement {
        vp.show_rest();
        let input = PlacementInput {
            part: part.name.clone(),
            color: colour,
            collision,
            ..Default::default()
        };
        let request = vp.preview_part(&input, at);
        Placement {
            part,
            input,
            at,
            request,
            generation: session.generation(),
            version: session.version(),
            step,
            before,
            awaiting: false,
            state: PlacementState::Preparing,
            reason: String::new(),
            grip_count: 0,
            auto_grip: 0,
            paste: None,
        }
    }

    /// Starts dragging an existing piece (or multi-piece selection) with live stud/connector snapping.
    #[allow(clippy::too_many_arguments)]
    pub fn begin_move(
        piece: u32,
        selection: Vec<u32>,
        grab: Vec2,
        at: Vec2,
        free: bool,
        collision: bool,
        session: &Session,
        vp: &mut Viewport,
    ) -> Option<Placement> {
        let part = session.part_at(piece);
        if part.name.is_empty() {
            return None;
        }
        let color = session.part_color(piece);
        vp.show_rest();
        let input = PlacementInput {
            part: part.name.clone(),
            color,
            snap: !free,
            collision,
            anchor: Some(piece),
            grab,
            selection,
            ..Default::default()
        };
        let request = vp.preview_part(&input, at);
        if request == 0 {
            return None;
        }
        Some(Placement {
            part,
            input,
            at,
            request,
            generation: session.generation(),
            version: session.version(),
            step: None,
            before: None,
            awaiting: false,
            state: PlacementState::Preparing,
            reason: String::new(),
            grip_count: 0,
            auto_grip: 0,
            paste: None,
        })
    }

    /// Pastes `text` where it was copied, then hangs the pasted pieces on the pointer at `at`:
    /// they follow it with snapping and a click drops them. The paste and the drop are one
    /// undo step; cancelling takes the paste away again. `Err` carries a refused paste.
    pub fn begin_paste(
        text: &str,
        collision: bool,
        session: &Session,
        vp: &mut Viewport,
        at: Vec2,
        view: Vec2,
    ) -> Result<(bm::Changed, Option<Placement>), bm::Changed> {
        let changed = session.paste(text, bm::Vec3::ZERO);
        if changed.refused.is_some() {
            return Err(changed);
        }
        let pieces = session.selection();
        let Some(&anchor) = pieces.first() else {
            return Ok((changed, None));
        };
        let original = session.pose_of(anchor);
        // Held at the anchor's origin, so the paste lands under the pointer.
        let grab = bm::gizmo::project(&vp.camera(), view, original.position).unwrap_or(at);
        let mut placement =
            Self::begin_move(anchor, pieces, grab, at, false, collision, session, vp);
        if let Some(p) = placement.as_mut() {
            p.paste = Some(PasteSource {
                text: text.to_owned(),
                original,
            });
        }
        // `None`: it could not follow the pointer, so the paste stays where it was copied.
        Ok((changed, placement))
    }

    /// True for a paste that follows the pointer until a click drops it.
    pub fn is_paste(&self) -> bool {
        self.paste.is_some()
    }

    /// Takes a following paste back out of the model (Esc).
    pub fn cancel_paste(&self, session: &Session) -> Option<bm::Changed> {
        self.paste.as_ref().map(|_| session.undo())
    }

    /// True when moving existing pieces in the model rather than inserting a new library part.
    pub fn is_moving(&self) -> bool {
        self.input.anchor.is_some()
    }

    pub fn pointer(&mut self, vp: &mut Viewport, at: Vec2, free: bool) {
        // After a click the clicked pose is the one placed (Swift: `awaitingCommit`).
        if self.awaiting {
            return;
        }
        let snap = !free;
        if (at.x - self.at.x).abs() <= 0.25
            && (at.y - self.at.y).abs() <= 0.25
            && self.input.snap == snap
        {
            return;
        }
        self.at = at;
        self.input.snap = snap;
        self.request = vp.preview_part(&self.input, at);
    }

    pub fn turn(&mut self, vp: &mut Viewport) {
        if self.awaiting {
            return;
        }
        self.input.turns = (self.input.turns + 1) % 4;
        self.request = vp.preview_part(&self.input, self.at);
    }

    pub fn cycle_grip(&mut self, vp: &mut Viewport, back: bool) {
        if self.grip_count <= 1 || self.awaiting {
            return;
        }
        let base = if self.input.grip < 0 {
            self.auto_grip
        } else {
            self.input.grip as u32
        };
        let next = if back {
            (base + self.grip_count - 1) % self.grip_count
        } else {
            (base + 1) % self.grip_count
        };
        self.input.grip = next as i32;
        self.request = vp.preview_part(&self.input, self.at);
    }

    pub fn set_colour(&mut self, vp: &mut Viewport, colour: i32) {
        if !self.awaiting && self.input.color != colour {
            self.input.color = colour;
            self.request = vp.preview_part(&self.input, self.at);
        }
    }

    /// Follows the K toggle while placing.
    pub fn set_collision(&mut self, vp: &mut Viewport, on: bool) {
        if !self.awaiting && self.input.collision != on {
            self.input.collision = on;
            self.request = vp.preview_part(&self.input, self.at);
        }
    }

    pub fn accept(&mut self) {
        self.awaiting = true;
    }

    /// True if the model changed under this live placement.
    pub fn stale(&self, session: &Session) -> bool {
        session.generation() != self.generation || session.version() != self.version
    }

    pub fn poll(&mut self, vp: &Viewport, session: &Session) -> Option<Placed> {
        self.poll_with(vp.placement_preview(), session)
    }

    /// Applies one engine preview snapshot; commits when `awaiting` matches this request.
    pub fn poll_with(&mut self, preview: PlacementPreview, session: &Session) -> Option<Placed> {
        self.state = preview.state;
        self.reason = preview.reason;
        self.grip_count = preview.grip_count;
        if preview.state == PlacementState::Snapped {
            self.auto_grip = preview.grip;
        }
        if self.awaiting && preview.request == self.request {
            self.awaiting = false;
            if preview.state.is_placeable() {
                let c = if let Some(paste) = self.paste.take() {
                    // Swap the following paste for one at the dropped pose: one undo step.
                    let undone = session.undo();
                    if let Some(why) = undone.refused {
                        self.reason = why.clone();
                        return Some(Placed::Refused(why));
                    }
                    session.paste_posed(
                        &paste.text,
                        transform_between(&paste.original, &preview.pose),
                    )
                } else if let Some(anchor) = self.input.anchor {
                    session.place_moved(
                        &self.input.selection,
                        anchor,
                        preview.pose,
                        preview.generation,
                        preview.version,
                    )
                } else {
                    session.place_part(
                        &self.input.part,
                        self.input.color,
                        &preview.pose,
                        self.step,
                        self.before,
                        preview.generation,
                        preview.version,
                    )
                };
                return match c.refused {
                    None => Some(Placed::Done),
                    Some(why) => {
                        self.state = PlacementState::Unavailable;
                        self.reason = why.clone();
                        Some(Placed::Refused(why))
                    }
                };
            } else if self.is_paste() {
                // A click on a blocked spot keeps the paste on the pointer.
                return None;
            } else if self.is_moving() {
                return if self.reason.is_empty() {
                    Some(Placed::Cancelled)
                } else {
                    Some(Placed::Refused(self.reason.clone()))
                };
            }
        }
        None
    }

    pub fn state_word(&self) -> &'static str {
        match self.state {
            PlacementState::Snapped => "Snapped",
            PlacementState::Free => "Free",
            PlacementState::Reference => "Reference",
            PlacementState::Blocked => "Blocked",
            PlacementState::Preparing => "Preparing",
            PlacementState::Unavailable => "Unavailable",
            PlacementState::Inactive => "Placing",
        }
    }

    pub fn status_text(&self) -> String {
        if !self.reason.is_empty()
            && matches!(
                self.state,
                PlacementState::Blocked | PlacementState::Unavailable
            )
        {
            format!("{}: {}", self.state_word(), self.reason)
        } else {
            self.state_word().to_owned()
        }
    }

    #[doc(hidden)]
    pub fn turns(&self) -> i32 {
        self.input.turns
    }

    #[doc(hidden)]
    pub fn request(&self) -> u64 {
        self.request
    }

    #[doc(hidden)]
    pub fn collision(&self) -> bool {
        self.input.collision
    }

    #[doc(hidden)]
    pub fn awaiting(&self) -> bool {
        self.awaiting
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::Path;

    const HELI: &str = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../../samples/helicopter/helicopter.mpd"
    );

    #[test]
    fn return_does_nothing_unless_placeable() {
        let mut s = Session::new();
        s.open(Path::new(HELI)).unwrap();
        let n = s.piece_count();
        let part = PartMatch {
            name: "3001.dat".into(),
            description: "Brick 2 x 4".into(),
            category: "Brick".into(),
        };
        let mut p = Placement {
            part,
            input: PlacementInput {
                part: "3001.dat".into(),
                color: 4,
                ..Default::default()
            },
            at: Vec2::new(100.0, 100.0),
            request: 7,
            generation: s.generation(),
            version: s.version(),
            step: None,
            before: None,
            awaiting: false,
            state: PlacementState::Preparing,
            reason: String::new(),
            grip_count: 0,
            auto_grip: 0,
            paste: None,
        };

        for state in [PlacementState::Blocked, PlacementState::Unavailable] {
            p.accept();
            let preview = PlacementPreview {
                state,
                request: 7,
                generation: s.generation(),
                version: s.version(),
                reason: "Collides".into(),
                ..Default::default()
            };
            assert_eq!(p.poll_with(preview, &s), None);
            assert!(
                !p.awaiting(),
                "awaiting should be cleared after non-placeable answer"
            );
            assert_eq!(s.piece_count(), n);
        }
    }
}
