# Booklet Solver Process, Stages 0 and 1: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Finish Stage 1 (side builds): lock the working code down with tests, flag side builds the solver couldn't work out, and prove it on booklets other than 40812.

**Architecture:** The Stage 1 solver code is already in the working folder, uncommitted. This plan fixes the scorer, puts the hand-built key and its tests in the repo, adds the missing tests and the missing flag, then measures other booklets.

**Tech Stack:** Python 3 (`python/.venv`), PyMuPDF, OpenCV, NumPy, pytest.

**Spec:** `docs/superpowers/specs/2026-12-12-booklet-solver-process-design.md`

## Where things stand (measured 2026-12-13)

A Codex session wrote most of Stage 1 on 2026-12-13 and stopped partway. It is uncommitted. A frozen copy of that code was measured against the solver before it (commit `fff8b3ae`):

| Test | Before | Now |
|---|---|---|
| 40812 from the PDF alone | 74 / 168 | **152 / 168**, 14 minutes |
| 40812, correct model before each step | 117 / 168 | **148 / 168** |
| Four benchmark sets, step by step | 325 / 384 | **327 / 384**, no step lower |
| Four benchmark sets from the PDF | not measured | not measured (Task 2) |
| Any other booklet with open-page side builds | not measured | not measured (Task 4) |

Evidence: `.cache/booklet-mpd/runs/40812-stage1-current/`.

**The older 40812 numbers were too generous.** The first scorer looked up part names ending in `.dat` as `.dat.dat`, found no shape, and so checked position but not rotation. Its 85 is 74 when rotation counts. The spec's 120 and 125 have the same fault. The four benchmark sets use plain names and are not affected.

| Spec item | State |
|---|---|
| Read open-page mini-steps, join tiles, remove the starburst | Done: `rawimages.step_pictures`, `open_subbuild`, `_remove_open_build_glow`. Two tests; edge cases untested |
| Same pictures for the solver and the benchmark | Done: `pipeline.run` and `dataset.cases` both call `step_pictures` |
| Unit solver picks the fewest parts that explain a mini-step | Done, open-page builds only. Untested |
| A part hidden by its own side build is not penalised | Done: `_hidden_backside_penalty(..., groups)`. Untested |
| Attach whole, copy for "2x" | Already worked once the unit is right. No pointer-line reading needed |
| Flag a side build that can't explain its pictures | **Missing** (Task 3) |
| 40812 key and scorers in the repo | **Partly**: `scripts/score_booklet_build.py` exists; key and step test do not (Task 1) |
| Start-to-finish baselines for the four sets | **Missing** (Task 2) |
| Separate models side by side (Stage 4) | Done: `write_flagged_mpd(models=...)`. 40812 gives two submodels, 0 overlaps |

The same session also added three things outside Stage 1: arrow seating (`arrow_placement.py`), print orientation (`print_orientation.py`) and rings on wires (`threaded_parts.py`). They are part of the measured numbers. This plan does not change them.

**Not in this plan.** Stages 2 and 3 get their own plans after Task 5. What is left on 40812 is mostly parts in the right place but turned wrong (9 of the 16 not right; 2 of those are round cones, whose turn may not be visible), and the full run scores no lower than the step-by-step test. So turning parts the right way is likely worth more than Stage 3's "going back". The plain-words step log goes with those plans.

## Global Constraints

- No set numbers, page numbers or part-specific positions in the solver. The answer key is used only for scoring.
- Nothing outside the Mac is called, and no model is trained.
- The four benchmark sets (40353, 41605, 40271, 41488) must not drop by more than 2 parts in total, the normal variation from time limits.
- Sets 40425 and 40377 are not run in this plan. They are run once, after all stages.
- Numbers for 40812 and 40640 are reported as "against the hand-built key".
- A 40812 run stays under 30 minutes.
- **One writer at a time.** Before starting, make sure no Codex or Claude session is editing `python/booklet_mpd`. Work in this folder, not a worktree: the code is uncommitted and the evidence is in `.cache/`, which git ignores.
- Python is `python/.venv/bin/python`. Run jobs over 2 minutes through `jw run`, one at a time, with nothing else heavy running.
- **Commit only if the owner has asked for commits.** The Stage 1 code must then be committed first, on its own, after the owner agrees. After that, stage only the files each task names. Never stash, reset or switch branches. End messages with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. A part whose shape can't be found counts as wrong, never as right, and is named in the report. (Task 1)
2. A side build the solver can't work out: its parts are still placed and the step is flagged. (Task 3)
3. Numbered pictures with no plain last page may be building on the main model, so they are not a side build. (Task 3)
4. White and light-blue parts beside the starburst are not erased with it. (Task 3)
5. A mini-step with no picture falls back to the old reading, not to a unit with a stage missing. (Task 3)

---

### Task 1: A scorer that checks rotation, and the 40812 key

**Files:**
- Create: `benchmarks/booklet-mpd/keys/40812.mpd`, `benchmarks/booklet-mpd/keys/40812.json`, `scripts/step_test_booklet.py`
- Modify: `python/booklet_mpd/score.py` (`_signature`), `scripts/score_booklet_build.py`
- Test: `python/tests/test_booklet_hand_key.py`

**Interfaces:**
- Produces:
  - `score._signature` accepts names with or without `.dat`; `exact_flags` never counts a part with no shape as right
  - `score_sections(library, predicted, reference, independent=False, by_step=False, aliases={}, free_turn=frozenset())`; each section gains `"exact_free_turn": int` and `"no_shape": list[str]`
  - `scripts/score_booklet_build.py` takes `--key 40812` in place of a reference path
  - `scripts/step_test_booklet.py PDF --key 40812 [--steps 13,14] [--out FILE.json]` prints `{"step", "exact", "of", "open", "seconds"}` per step and a total. Steps are 1 to 62; night cap step n is n + 31

- [ ] **Step 1: Add the key.** Copy `.cache/booklet-mpd/runs/40812-bagfix/40812-corrected.mpd` to `keys/40812.mpd`. Write `keys/40812.json`:

```json
{"set": "40812", "source": "built by hand from the booklet pages, 2026-12-12; not an official key",
 "independent_models": true,
 "free_turn": ["4367", "35485"],
 "aliases": {"4073": "6141", "28653": "3023b", "30068": "3062b"},
 "cameras": [
  {"from": 1, "to": 30, "yaw": 55.0, "pitch": 36.0, "scale": 1.092},
  {"from": 32, "to": 37, "yaw": 58.0, "pitch": 34.5, "scale": 1.109},
  {"from": 38, "to": 61, "yaw": 55.0, "pitch": 35.0, "scale": 1.101}]}
```

  `free_turn` is the flower and the two bow pieces, whose turn can't be read from the pages.

- [ ] **Step 2: Write the failing tests**

```python
def test_rotation_counts_with_and_without_dat(lib):
    for name in ("3020", "3020.dat"):
        assert exact_flags(lib, [(name, 4, turned_about_y(90))], [(name, 4, np.eye(4))]) == [False]
        assert exact_flags(lib, [(name, 4, turned_about_y(180))], [(name, 4, np.eye(4))]) == [True]

def test_part_without_a_shape_is_never_right(lib):
    ghost = [("nosuchpart", 4, np.eye(4))]
    assert exact_flags(lib, ghost, ghost) == [False]
    assert score_sections(lib, [ghost], [{"file": "a", "added": ghost}])[0]["no_shape"] == ["nosuchpart"]

def test_key_scores_itself(lib):
    assert totals(score_key(KEY, KEY)) == (168, 168)

def test_turned_flower_is_wrong_but_right_with_free_turn(lib):
    s = score_key(key_with_flower_turned(45), KEY)
    assert (s["exact"], s["exact_free_turn"]) == (167, 168)

def test_moved_flower_is_always_wrong(lib):
    assert score_key(key_with_flower_moved(20), KEY)["exact_free_turn"] == 167
```

- [ ] **Step 3: Run and see them fail:** `python/.venv/bin/python -m pytest -q python/tests/test_booklet_hand_key.py`

- [ ] **Step 4: Implement.** In `score_sections`, apply `aliases` to both sides. `exact_free_turn` also accepts a part in `free_turn` whose id and colour match and whose origin is within 0.5 LDU. Write `step_test_booklet.py` from `.cache/booklet-mpd/runs/40812-stage1-current/all.py`: plain part names, pictures from `step_pictures`, camera angles from the key with only the offset fitted (`fixed` and `shiftfit` in `over.py` beside it), no locked camera on steps 31 and 62.

- [ ] **Step 5: Run the tests** → 5 passed. Then `cd python && .venv/bin/python -m pytest -q tests -k "booklet or score"`. `test_classify_unknown_part_is_unsupported_not_a_crash` already failed before this work; report any other failure.

- [ ] **Step 6: Reproduce the measured numbers**

```bash
python/.venv/bin/python scripts/score_booklet_build.py .cache/booklet-mpd/runs/40812-stage1-current/40812.mpd --key 40812 --by-step
```

Expected: 152 / 168 exact. `exact_free_turn` should be the same or barely higher: the solver also puts the flower and the bow in the wrong place.

```bash
jw run -- python/.venv/bin/python scripts/step_test_booklet.py ~/Desktop/6603673.pdf --key 40812 --out .cache/booklet-mpd/runs/40812-stage1-current/steps.json
```

Expected: 148 / 168, within 3.

- [ ] **Step 7: Commit** (only if asked): `test: strict booklet scorer and the hand-built 40812 key`

---

### Task 2: Start-to-finish baselines on the four sets

**Files:**
- Create: `benchmarks/booklet-mpd/process-baseline.json`

- [ ] **Step 1: Make a copy of the old solver** in your scratch folder: `git archive fff8b3ae python scripts | tar -x -C "$SCRATCH/old"`, then link `public`, `.cache`, `benchmarks`, `native` and `data` from the repo into it.

- [ ] **Step 2: Run start to finish with the old copy, then with the working folder**

```bash
cd "$SCRATCH/old/python" && BOOKLET_SOLVER_TAG=process-before jw run -- /Users/mac/Projects/BrickMotion-Studio/python/.venv/bin/python ../scripts/solver_benchmark.py freerun --sets 40353 41605 40271 41488 --force
```

```bash
cd python && BOOKLET_SOLVER_TAG=process-stage1 jw run -- .venv/bin/python ../scripts/solver_benchmark.py freerun --sets 40353 41605 40271 41488 --force
```

- [ ] **Step 3: Write `process-baseline.json`:** for `before` and `stage1`, the commit or "uncommitted", the 40812 numbers from the table above, and for each set `teacher`, `teacher_rows` (`[index, exact, parts]`) and `freerun`. Step-by-step results are already in `bench-old/` and `bench/` under the evidence folder.

- [ ] **Step 4: Stop rule.** If the four sets together score more than 2 parts lower start to finish than before, stop and report which steps got worse. The arrow, print and ring code came in together with Stage 1, so find out which one caused it before changing anything. `BOOKLET_SOLVER_DIRECTED_ARROWS=0` switches off the arrow code.

- [ ] **Step 5: Commit** (only if asked): `test: record booklet solver baselines before and after stage 1`

---

### Task 3: Tests for the side-build code, and the missing flag

**Files:**
- Modify: `python/booklet_mpd/solver/step.py` (`_units`, `place_under`), `python/booklet_mpd/solver/pipeline.py` (`run`)
- Test: `python/tests/test_open_side_builds.py`

**Interfaces:**
- Consumes: `open_subbuild(doc, step, last)`, `step_pictures(doc, step, *, continuations=True)`, `_remove_open_build_glow(rgb)`, `_hidden_backside_penalty(lib, scorer, placed, vis_counts, groups=())`.
- Produces: after `solve()`, each side-build dict passed in has `"solved": bool`; a row gains `"side_builds_unsolved": int`.

- [ ] **Step 1: Write the tests for code that exists.** They should pass at once. If one fails, it has found a bug: fix it here. Build the PDFs with the `_png` helper style of `test_rawimages_composite.py`.

```python
def test_no_side_build_without_a_plain_last_page():
    assert open_sides(step_pictures(doc, NO_CONTINUATION)) == []
    assert open_sides(step_pictures(doc, LAST_PAGE_HAS_NUMBERS)) == []

def test_mini_step_without_a_picture_keeps_the_old_reading():
    assert open_sides(step_pictures(doc, NUMBER_2_HAS_NO_PICTURE)) == []

def test_glow_goes_and_parts_stay():
    out = _remove_open_build_glow(picture)      # pale rays, then white, blue and light-blue squares with dark outlines
    assert np.all(out[RAY] == PAGE)
    for square in (WHITE, BLUE, LIGHT_BLUE):
        assert np.array_equal(out[square], picture[square])

def test_part_hidden_by_its_own_unit_is_free():  # a 2x4 plate under a 2x4 brick
    assert penalty([plate, brick], groups=[[0, 1]]) == 0.0
    assert penalty([plate, brick], groups=[[0], [1]]) > 0.0

def test_unit_hidden_behind_the_model_still_costs():
    assert penalty([plate, brick], groups=[[0, 1]], base=[big_wall]) > 0.0

def test_hand_unit_is_built_from_drawn_mini_steps(lib, collider):
    unit = solve_unit(lib, spec_from_renders(HAND_STAGES, open=True), VIEW, candidate_fn, DELTAS, collider, 42.0)
    assert aligned(lib, unit["parts"], HAND)[1] == 6
```

  `HAND` is night cap step 26 from the key. Its mini-steps are drawn with the solver's own renderer: 3710 and 5841; then 78256; then 3069b; then 7126 twice. `.cache/booklet-mpd/runs/40812-stage1-experiment/tr.py` shows how `place_under` calls `solve_unit`.

  Add one test on the real booklet, skipped when its PDF or extract is missing: steps 12, 13, 14, 22, 23, 28, 45, 57 and 59 give 2, 2, 3, 2, 2, 2, 2, 4 and 4 stages, and no other step gives an open side build.

- [ ] **Step 2: Write the failing test for the flag**

```python
def test_unsolved_side_build_is_flagged(monkeypatch):
    monkeypatch.setattr(step, "solve_unit", lambda *a, **k: None)
    result = step.solve(lib, base, parts, rgb, pts, subbuilds=[side])
    assert side["solved"] is False
    assert len(result.placed) == len(parts)

def test_unsolved_side_build_reaches_the_review_list():
    out = run_with_unsolved_side_build_at(step=12)
    assert (12, "side build not solved from its pictures") in out.review
    assert out.rows[11]["side_builds_unsolved"] == 1
    assert max(out.confidences[11]) < confidence.threshold()
```

- [ ] **Step 3: Run and see these two fail** → `KeyError: 'solved'`

- [ ] **Step 4: Implement.** `_units` keeps the dict it read as `spec["source"]`. `place_under` sets `source["solved"]` to whether `solve_unit` returned a unit for the view that won. In `pipeline.run`, an unsolved side build adds the review entry and the row count, and caps that step's confidences just below `confidence.threshold()`, so the written file flags the step. Placement does not change.

- [ ] **Step 5: Run the tests,** plus `test_rawimages_composite.py`, `test_booklet_mpd_solver_subbuild.py`, `test_booklet_mpd_solver_pipeline.py` and `test_booklet_mpd_flagged_mpd.py` → all pass.

- [ ] **Step 6: Commit** (only if asked): `feat: flag side builds that were not solved`

---

### Task 4: Other booklets

All side-build tuning so far used 40812. This task shows whether it carries over.

**Files:**
- Create: `benchmarks/booklet-mpd/keys/40640.mpd`, `benchmarks/booklet-mpd/keys/40640.json`

- [ ] **Step 1: Add the 40640 key** (Nutcracker, hand-built, 205 parts) from `.cache/booklet-mpd/runs/40640/40640-corrected.mpd`, in Task 1's format. Its two chains have no connector data: list them under `"not_scored"` and leave them out of the total. The sections drawn alone (body, hat, head, spare head) are scored separately, using the step ranges in `score.py` beside it.

- [ ] **Step 2: Rescore the old run** (`.cache/booklet-mpd/runs/40640/40640.mpd`). It was reported as 50 / 203 with the faulty scorer, so expect 50 or less. That is the baseline.

- [ ] **Step 3: Run the current solver on it.** The old run took 1 h 42 min.

```bash
jw run -- scripts/solve-booklet ~/Desktop/6493756.pdf --out .cache/booklet-mpd/runs/40640-stage1/40640.mpd --report .cache/booklet-mpd/runs/40640-stage1/40640.json --checkpoint .cache/booklet-mpd/runs/40640-stage1/partial.mpd
```

- [ ] **Step 4: Score it and look at the side builds.** For each step with an open side build, record parts right, parts in the step and whether it was flagged. There is no expected number: nothing has been measured here yet.

- [ ] **Step 5: Do not tune on 40640.** Write down what fails. If a step fails because a side-build picture was read wrongly, add it to the report as a Stage 2 item.

- [ ] **Step 6: Commit** (only if asked): `test: add the hand-built 40640 key`

---

### Task 5: Report

**Files:**
- Create: `docs/diagnostics/booklet-solver-process-stage1.md`
- Modify: `docs/superpowers/specs/2026-12-12-booklet-solver-process-design.md`

- [ ] **Step 1: Run 40812 from the PDF once more** with the finished code. Expected: 152 / 168 within 3, under 30 minutes.
- [ ] **Step 2: Run the four sets step by step** (`solver_benchmark.py teacher`, as in Task 2). Expected: 327 / 384, within 2.
- [ ] **Step 3: Run the full test suite:** `cd python && jw run -- .venv/bin/python -m pytest -q`. Three failures predate this work: one in `test_booklet_mpd_baseline.py`, two in `test_studio_builder.py`. Report any other.
- [ ] **Step 4: Write the diagnostic:** before and after for every test above, and every part still wrong on 40812 and 40640, sorted into "wrong place", "right place, wrong turn" and "can't be known from the pages".
- [ ] **Step 5: Correct the spec:** strict numbers in place of 85, 120 and 125, Stage 1 and the side-by-side output marked done, and a note that attaching needed no pointer lines. Leave the targets alone; changing them is the owner's decision.
- [ ] **Step 6: Commit** (only if asked): `docs: measure booklet solver stage 1`
