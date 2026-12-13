# Step pause controls

Approved by the owner 2026-12-12.

**Why.** The build video pauses between steps. The owner wants to control those pauses: turn them
all off, and select several and edit them together.

**Today.** One pause at a time can be dragged, deleted or set from a menu. "Hold at each step"
changes automatic pauses only and is disabled with a fixed video length. Pauses under 0.12 s are
not drawn, so a deleted one cannot be picked again. Pauses inside submodels are not in the lane.

**Design.**
- An on/off switch on the Pauses lane. Off removes every pause: automatic, hand-set, inside
  submodels, and with a fixed video length. Lengths are kept and return when it is switched on.
  Saved with the project, undoable, used by exports.
- While off, the lane says so and only the switch works; the step menu's and the
  step editor's pause controls are disabled, so
  a saved length is never changed unseen.
- Select: click, Shift-click range, Cmd-click toggle, drag across empty lane, Cmd+A once a pause
  is selected.
- Edit the selection: dragging one, or typing a length, gives all of them that length. Left/Right
  changes each by 0.1 s. Delete removes them. The menu also offers Automatic. Each is one undo.
- The planner may leave a step and come back to it, pausing each time. Those pauses choose the
  step when clicked. A chosen length is the most any of them, or a pause inside the step's
  submodels, may last; a longer length goes only to the pause at the step's end. (Added while
  building: without it, deleting every pause left some behind.)
- Zero-length pauses stay as thin clickable marks.

**Approaches.** (1) Project switch plus one batch command: chosen. (2) Switch off by writing zero
to every step: loses the lengths. (3) One command per step: fills the undo history.

**Not included.** Giving pauses inside a submodel their own lengths. They follow the switch, the
Build Settings slider, and at most the length chosen for the step that holds them.
