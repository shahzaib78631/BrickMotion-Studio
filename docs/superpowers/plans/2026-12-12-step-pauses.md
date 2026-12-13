# Step Pause Controls Implementation Plan

**Goal:** Switch all step pauses off and on, and select several pauses and edit them together.

**Architecture:** A project setting (`settings.native.build.pausesOff`) reaches both planners through
`plan::Style::stepPauses`. One batch command writes many steps' pauses as one undo. The desktop
timeline keeps a set of selected steps and edits through the batch command.

**Spec:** `docs/superpowers/specs/2026-12-12-step-pauses-design.md`

Executed in one session by the author. Nothing is committed: the owner has not asked for a commit
and the working tree holds other unfinished work.

## Global Constraints

- Lengths are 0–10 s, one decimal. Negative means Automatic.
- Each group edit is one undo entry. The switch is undoable and keeps every saved length.
- A project that never used the switch saves no new field.

## Review Focus

- Pauses off with a fixed video length: no pauses, and the build still fills its length.
- Building a submodel's steps with pauses off: no pause between its inner steps.
- Delete after selecting a pause and then clicking a piece in the viewport: deletes the piece, not the pause.
- Steps deleted or reordered while pauses are selected: the selection is cleared, never moved to other steps.
- Restore Defaults or a pace preset in Build Settings while pauses are off: they stay off.

## Task 1: Engine

**Files:** `native/core/include/bm/plan/timeline.h`, `native/core/src/plan/timeline.cpp`,
`native/core/src/plan/legacy/timeline.cpp`, `native/app/bmapp/include/bmapp/{types,session}.h`,
`native/app/bmapp/src/{commands.cpp,commands.h,session.cpp,animation_authoring.cpp}`;
tests `structure_test.cpp`, `render_settings_test.cpp`.

**Produces:** `bool plan::Style::stepPauses = true`; `bool BuildSettings::pausesOff = false`;
`Changed Session::setStepPauses(const std::vector<std::pair<size_t, double>>& pauses)`.

- [ ] Tests: a batch over two steps is one undo and restores both; an out-of-range step changes
  nothing; `pausesOff` drops automatic and chosen holds in both planners, with and without
  `targetSeconds`, keeps `pauseAfter` in the file, and switching on restores the duration.
- [ ] Implement. With `stepPauses` false, both planners use no pause total and no pause.
  `animationAuthoring` sends no holds. `setStepPause` calls the batch.
- [ ] Run the bmapp tests.

## Task 2: Bridge

**Files:** `desktop/bmffi/{include/bmffi.h,src/steps.cpp,src/settings.cpp}`,
`desktop/crates/bm-sys/src/lib.rs`, `desktop/crates/bm/src/{session,settings}.rs`.

**Produces:** `bool pauses_off` last in `BmBuildSettings`; `BuildSettings::pauses_off`;
`Session::set_step_pauses(&self, pauses: &[(usize, f64)]) -> Changed`.

- [ ] Implement; the bm-sys layout and symbol tests pass.

## Task 3: Pauses lane

**Files:** `desktop/crates/brickmotion/src/chrome/{timeline,build_settings}.rs`, a new
`chrome/pauses.rs` for the lane, its selection and its keys; tests `tests/pauses.rs`.

- [ ] Tests: Shift-click range then Delete is one undo; Cmd-click toggles; dragging one of a
  selection gives all its length; marquee selects; Cmd+A extends; arrows change each by 0.1 s;
  typed length applies to all; a zero pause can be clicked; the switch removes and restores every
  gap; a viewport click clears the selection; a structure change clears it.
- [ ] Implement. Restore Defaults keeps `pauses_off`; "Hold at each step" is disabled while off.
- [ ] Run the desktop tests, then check the lane in the running app.
