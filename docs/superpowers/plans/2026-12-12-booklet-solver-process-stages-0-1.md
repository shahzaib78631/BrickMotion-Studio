# Booklet Solver Process, Stages 0 and 1: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Our solver reads side builds drawn as numbered mini-steps on the open page, builds them and attaches them by itself, and repo tests prove it.

**Architecture:** One shared function reads a step's pictures for both the solver and the benchmark. A new reader turns open-page mini-steps into the "stages" input the existing staged unit solver already takes. Two small changes to how units are built and scored fix the steps that still fail with the right pictures.

**Tech Stack:** Python 3 (`python/.venv`), PyMuPDF, OpenCV, NumPy, pytest.

**Spec:** `docs/superpowers/specs/2026-12-12-booklet-solver-process-design.md`

## Scope

This plan covers Stage 0 (tests and baselines), Stage 1 (side builds) and one independent item from Stage 4 (separate models written side by side).

Stages 2 and 3 get their own plans once Task 7 has measured this one. The spec sizes Stage 3 only after re-measuring, and top hat step 1 has no known cause yet. The plain-words step log (Stage 4) goes with Stage 3, whose decisions it has to explain.

## What was tested before writing this plan

Tested on a throwaway copy of the solver. Code, results and per-step scores are in `.cache/booklet-mpd/runs/40812-stage1-experiment/` (`experiment.patch` holds the tested edits behind `T_*` switches).

| Change | Six failing side-build steps (35 parts) | Four benchmark sets |
|---|---|---|
| Today | 7 | 325 / 384 |
| Right pictures supplied | 21 | not affected: none of these booklets has continuation pages |
| + hidden-part rule, all unit parts exempt | 24 | **316: rejected** |
| + hidden-part rule, polish only | 35, with the fewest-parts rule | **loses parts on 3 sets: rejected** |
| + hidden-part rule, own-unit only, + fewest-parts rule | **35** | **325, same on every step** |

The three side-build steps that were already right (top hat 12 and 22, night cap 14) stay right: 11 / 11.

The mini-step pictures in these tests were cut out by a script with hand-set picture boxes. Finding the boxes automatically (Task 4) and a full run from the PDF (Task 7) are not tested yet.

Two things differ from the spec:

- **Attaching is not the weak spot.** Given the right unit, `place_units` ranks the true position first on all three steps that still failed. So this plan has **no task for reading the black pointer lines**. The lines are readable (thin image strips ending about 12 pt left of the unit); they are kept as an idea for Stage 2 if attachment fails elsewhere.
- **"Every mini-step adds at least one part" was tried as a hard rule and made night cap 26 worse.** It is not used. Preferring fewer parts works.

## Global Constraints

- No set numbers, page numbers or part-specific positions in the solver. The answer key is used only for scoring.
- Nothing outside the Mac is called, and no model is trained.
- The four benchmark sets (40353, 41605, 40271, 41488) must not score lower than Task 2's baseline after any task.
- Sets 40425 and 40377 are not run in this plan. They are run once, after all stages. Do not open their results.
- Numbers for 40812 are always reported as "against the hand-built key".
- A 40812 run stays under 30 minutes (about 13 today).
- The unit solver works against a time limit, so run the benchmark with 4 workers and nothing else heavy running.
- Run every command from the repo root. Python is `python/.venv/bin/python`. Run jobs over 2 minutes through `jw run`.

### Committing in this folder

The working tree holds many uncommitted changes that belong to other work, some in the same files as this plan. **Commit only if the owner has asked for commits.** If so, for each task:

1. Before editing, copy each file you will change to `$SCRATCH/before/<same path>`, where `SCRATCH` is your session scratch folder.
2. After the tests pass, build a patch of only your own edits and stage it:

```bash
diff -u --label "a/$F" --label "b/$F" "$SCRATCH/before/$F" "$F" > "$SCRATCH/own.patch"
```

   Then run `git apply --cached --recount "$SCRATCH/own.patch"`.
3. If it does not apply to the index, stop and ask the owner. Never `git add` a file that already had changes; new files may be added whole.
4. End commit messages with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

Never stash, reset or switch branches.

## Review Focus

1. A step with mini-step numbers whose last page also has numbers, or that has no continuation page: the numbered pictures may be building on the main model, so today's behaviour must stay. (Task 4)
2. Light-blue or white parts next to the starburst: they must not be erased with it. (Task 4)
3. A side build the solver can't work out: its parts are still placed and the step is flagged, never silently marked good. (Task 4)
4. A mini-step whose picture can't be found: fall back to today's behaviour, not a unit with a stage missing. (Task 4)
5. A booklet with one model: the output file must not change. (Task 8)

## File Structure

| File | Responsibility |
|---|---|
| `benchmarks/booklet-mpd/keys/40812.mpd`, `40812.json` (new) | The hand-built key, its cameras and the parts whose turn is unknown |
| `python/booklet_mpd/solver/handkey.py` (new) | Load the key, score a run, run the step-by-step test |
| `scripts/score_hand_key.py` (new) | Command line for the above |
| `python/booklet_mpd/rawimages.py` | Reading pictures: gains `last_continuation`, `clean_glow`, `open_stages`, `step_pictures` |
| `python/booklet_mpd/solver/pipeline.py`, `dataset.py` | Use `step_pictures` |
| `python/booklet_mpd/solver/exact_place.py`, `step.py` | Own-unit hidden-part rule, unit-solved flag |
| `python/booklet_mpd/solver/subbuild.py` | Fewest-parts preference |
| `python/booklet_mpd/flagged_mpd.py` | Separate models side by side |

---

### Task 1: The 40812 key and its two tests

**Files:**
- Create: `benchmarks/booklet-mpd/keys/40812.mpd`, `benchmarks/booklet-mpd/keys/40812.json`, `python/booklet_mpd/solver/handkey.py`, `scripts/score_hand_key.py`
- Test: `python/tests/test_booklet_handkey.py`

**Interfaces:**
- Produces:
  - `load_key(set_number: str) -> HandKey` with `models: list[list[list[tuple[str, int, np.ndarray]]]]` (model → step → parts), `names: list[str]`, `cameras: list[dict]`, `free_turn: set[str]`
  - `score_run(lib, mpd: Path, key: HandKey) -> dict` → `{"exact": int, "parts": int, "models": [{"name", "exact", "parts", "steps": [[exact, of], ...]}]}`
  - `same_spot(lib, placed, truth, free_turn) -> list[bool]`
  - `step_test(lib, collider, pdf: Path, key: HandKey, steps: list[int] | None = None) -> list[dict]` → rows `{"step", "exact", "of", "exact_any_turn", "status", "seconds"}`; `step` is 1–62 through both models

- [ ] **Step 1: Export the key.** Write `40812.mpd` from lists `A` and `B` in `.cache/booklet-mpd/runs/40812-bagfix/build.py`: two `0 FILE` blocks, `40812-tophat.ldr` then `40812-nightcap.ldr`, with a `0 STEP` after each of the 31 steps. Write matrices with 6 decimals. Write `40812.json`:

```json
{"set": "40812", "source": "built by hand from the booklet pages, 2026-12-12; not an official key",
 "free_turn": ["4367.dat", "35485.dat"],
 "aliases": {"4073.dat": "6141.dat", "28653.dat": "3023b.dat", "30068.dat": "3062b.dat"},
 "cameras": [
  {"model": 0, "from": 1, "to": 30, "yaw": 55.0, "pitch": 36.0, "scale": 1.092},
  {"model": 1, "from": 1, "to": 6, "yaw": 58.0, "pitch": 34.5, "scale": 1.109},
  {"model": 1, "from": 7, "to": 30, "yaw": 55.0, "pitch": 35.0, "scale": 1.101}]}
```

  `free_turn` holds the flower and the bow pieces, whose turn can't be read from the pages.

- [ ] **Step 2: Write the failing tests**

```python
def test_key_has_both_models_and_every_part():
    key = load_key("40812")
    assert [len(m) for m in key.models] == [31, 31]
    assert [sum(map(len, m)) for m in key.models] == [88, 80]

def test_key_scores_itself_fully(lib):
    s = score_run(lib, KEYS / "40812.mpd", load_key("40812"))
    assert (s["exact"], s["parts"]) == (168, 168)

def test_old_single_model_output_is_split_by_the_keys_step_counts(lib, tmp_path):
    # all 62 steps in one FILE block, as the solver writes today
    s = score_run(lib, one_file_copy(tmp_path), load_key("40812"))
    assert s["exact"] == 168

def test_free_turn_accepts_a_turned_flower_but_not_a_moved_one(lib):
    truth = [("4367.dat", 4, pose(0, 0, 0))]
    assert same_spot(lib, [("4367.dat", 4, turned_about_y(45))], truth, {"4367.dat"}) == [True]
    assert same_spot(lib, [("4367.dat", 4, pose(20, 0, 0))], truth, {"4367.dat"}) == [False]
    assert same_spot(lib, [("4367.dat", 4, turned_about_y(45))], truth, set()) == [False]
```

- [ ] **Step 3: Run and see them fail:** `python/.venv/bin/python -m pytest -q python/tests/test_booklet_handkey.py` → `ModuleNotFoundError: booklet_mpd.solver.handkey`

- [ ] **Step 4: Implement `handkey.py`.** Parse with `mepnet.parse_mpd`, apply `aliases`, align each model with `evaluate.aligned` and compare with `score.exact_flags`. `same_spot` is `exact_flags`, except that a part in `free_turn` also passes when its origin is within 0.5 LDU and its y axis is within 1° of the truth. `step_test` gives the true model before each step, with the camera locked: copy the loop in `.cache/booklet-mpd/runs/40812-bagfix/tf.py` (arm `lock`), taking yaw, pitch and scale from `cameras` and fitting only the offset with `shiftfit` from `over.py` beside it. Read pictures exactly as `tf.py` does; Task 3 changes that.

- [ ] **Step 5: Implement `scripts/score_hand_key.py`** with `run MPD` (prints `score_run`) and `steps PDF [--steps 13,14] [--out FILE.json]` (prints rows and totals).

- [ ] **Step 6: Run the tests** → 4 passed.

- [ ] **Step 7: Check both commands reproduce the known numbers**

```bash
python/.venv/bin/python scripts/score_hand_key.py run .cache/booklet-mpd/runs/40812-bagfix/40812.mpd
```

Expected: 85 / 168 (top hat 47 / 88, night cap 38 / 80).

```bash
jw run -- python/.venv/bin/python scripts/score_hand_key.py steps ~/Desktop/6603673.pdf --out .cache/booklet-mpd/runs/40812-bagfix/steps-before.json
```

Expected: 125 / 168 exact, within 2 (time limits). `exact_any_turn` may be higher; record both.

- [ ] **Step 8: Commit** (only if asked): `test: add the hand-built 40812 key and its scorers`

---

### Task 2: Baselines

**Files:**
- Create: `benchmarks/booklet-mpd/process-baseline.json`

**Interfaces:**
- Produces: `{"40812": {"run": 85, "steps": 125, "steps_any_turn": n}, "sets": {"40353": {"teacher": n, "teacher_rows": [[index, exact, parts], ...], "freerun": n}, ...}, "commit": "...", "date": "..."}`. Task 7 compares against it.

- [ ] **Step 1: Run both modes on today's solver, one after the other**

```bash
cd python && BOOKLET_SOLVER_TAG=process-before jw run -- .venv/bin/python ../scripts/solver_benchmark.py teacher --sets 40353 41605 40271 41488 --force
```

```bash
cd python && BOOKLET_SOLVER_TAG=process-before jw run -- .venv/bin/python ../scripts/solver_benchmark.py freerun --sets 40353 41605 40271 41488 --force
```

Expected for `teacher`: 40353 118 / 132, 41605 65 / 89, 40271 81 / 86, 41488 61 / 77, total 325 / 384. An earlier run recorded 327, so up to 2 parts either way is normal.

- [ ] **Step 2: Write `process-baseline.json`** from `.cache/booklet-mpd/solver/process-before/` and Task 1's two results.

- [ ] **Step 3: Commit** (only if asked): `test: record booklet solver baselines before the side-build work`

---

### Task 3: One function reads a step's pictures

Today `pipeline.run` uses a step's continuation pages and `dataset.cases` ignores them.

**Files:**
- Modify: `python/booklet_mpd/rawimages.py`, `python/booklet_mpd/solver/pipeline.py:51-59,237-250`, `python/booklet_mpd/solver/dataset.py:150-154`, `python/booklet_mpd/solver/handkey.py`
- Test: `python/tests/test_step_pictures.py`

**Interfaces:**
- Produces, in `rawimages.py`:
  - `last_continuation(step: dict) -> dict | None` (moved from `pipeline._last_continuation`, with the `BOOKLET_SOLVER_CONTINUATIONS` switch)
  - `step_pictures(doc, step: dict) -> tuple[np.ndarray | None, float | None, list[dict]]`: main picture, its points per pixel, the side-build dicts

- [ ] **Step 1: Write the failing tests** on a synthetic PDF, using the `_png` helper style of `test_rawimages_composite.py`

```python
def test_main_picture_is_the_last_continuation_page():
    rgb, pts, subs = step_pictures(doc, step_with_continuation)
    assert dominant_colour(rgb) == LAST_PAGE_COLOUR

def test_step_without_continuations_reads_its_own_page():
    rgb, pts, subs = step_pictures(doc, {"page": 1, "pictureBox": BOX})
    assert dominant_colour(rgb) == FIRST_PAGE_COLOUR

def test_step_without_a_picture():
    assert step_pictures(doc, {"page": 1}) == (None, None, [])
```

- [ ] **Step 2: Run and see them fail** → `ImportError: cannot import name 'step_pictures'`

- [ ] **Step 3: Implement both functions** by moving the existing logic from `pipeline.run`, without changing what it does. Call `step_pictures` from `pipeline.run`, `dataset.cases` and `handkey.step_test`.

- [ ] **Step 4: Run the new tests and the existing reader tests**

```bash
python/.venv/bin/python -m pytest -q python/tests/test_step_pictures.py python/tests/test_rawimages_composite.py python/tests/test_booklet_mpd_rawimages.py python/tests/test_booklet_mpd_solver_subbuild.py python/tests/test_booklet_mpd_solver_pipeline.py
```

Expected: all pass.

- [ ] **Step 5: Check the benchmark cases are unchanged.** For all four sets, `cases(s)` must give the same `rgb` bytes, `pts_per_px` and number of `subbuilds` as before the change. Save the hashes before editing and compare after. Expected: no differences.

- [ ] **Step 6: Commit** (only if asked): `refactor: read step pictures in one place`

---

### Task 4: Read mini-steps drawn on the open page

**Files:**
- Modify: `python/booklet_mpd/rawimages.py`, `python/booklet_mpd/solver/step.py` (`_units`, `place_under`), `python/booklet_mpd/solver/pipeline.py`
- Test: `python/tests/test_open_stages.py`

**Interfaces:**
- Consumes: `last_continuation`, `step_pictures` (Task 3).
- Produces:
  - `clean_glow(rgb: np.ndarray) -> np.ndarray`
  - `open_stages(doc, step: dict) -> dict | None`, in the shape `subbuild_images` returns: `rgb`, `pts_per_px`, `count`, `panel` (`[0, 0, 0, 0]`), `substeps`, `stages` (`[{"step", "rgb", "pts_per_px"}]`), plus `"open": True`
  - After `solve()`, each side-build dict passed in has `"solved": bool`

- [ ] **Step 1: Write the failing tests**

```python
def test_reads_numbered_pictures_across_pages():
    sub = open_stages(doc, STEP)            # 1 and 2 on page 1, 3 on page 2, model on page 3
    assert [s["step"] for s in sub["stages"]] == [1, 2, 3]
    assert sub["count"] == 2 and sub["open"] is True
    assert np.array_equal(sub["rgb"], sub["stages"][-1]["rgb"])

def test_last_picture_cut_into_tiles_is_whole():
    assert share(sub["stages"][-1]["rgb"], PART_COLOUR) > 0.2      # 40 tiles, as in test_rawimages_composite

def test_numbers_are_not_in_the_picture():
    assert share(sub["stages"][0]["rgb"], BLACK) == 0

def test_not_a_side_build_without_a_plain_last_page():
    assert open_stages(doc, {**STEP, "continuations": []}) is None
    assert open_stages(doc, LAST_PAGE_HAS_NUMBERS) is None

def test_missing_picture_for_a_number_gives_none():
    assert open_stages(doc, NUMBER_2_HAS_NO_PICTURE) is None

def test_open_stages_replace_the_faded_preview_box():
    _rgb, _pts, subs = step_pictures(doc, STEP_WITH_WHITE_PREVIEW_BOX)
    assert len(subs) == 1 and subs[0]["open"]

def test_glow_goes_and_parts_stay():
    out = clean_glow(picture)               # page colour, pale rays, outlined white, blue and light-blue squares
    assert np.all(out[RAY] == PAGE)
    for square in (WHITE, BLUE, LIGHT_BLUE):
        assert np.array_equal(out[square], picture[square])

def test_unsolved_side_build_is_reported(monkeypatch):
    monkeypatch.setattr(step, "solve_unit", lambda *a, **k: None)
    result = step.solve(lib, base, parts, rgb, pts, subbuilds=[sub])
    assert sub["solved"] is False and len(result.placed) == len(parts)
```

  Add one test on the real booklet, skipped when `~/Desktop/6603673.pdf` or its extract is missing: the steps at index 11, 12, 13, 21, 22, 27, 44, 56 and 58 give 2, 2, 3, 2, 2, 2, 2, 4 and 4 stages, indexes 12 and 27 have `count == 2`, and no other step gives an open side build.

- [ ] **Step 2: Run and see them fail** → `ImportError: cannot import name 'open_stages'`

- [ ] **Step 3: Implement `clean_glow`.** Mark pixels with `b - r > 12`, `b > 195` and `g > 150`. Label them with 4-connected components. Set every component that touches the image border to the page colour (the median border pixel). Anything closed off by a part's dark outline is left alone.

- [ ] **Step 4: Implement `open_stages`.**
  - Return `None` unless `last_continuation(step)` has a picture and no `substeps`, and the step has at least 2 `substeps`.
  - Pages are the step's page and every continuation except the last. Mini-step numbers are digits sized within `SUBSTEP`, outside every filled panel.
  - A number's picture is every embedded image (`xref > 0`) outside the panels with its left edge at or right of the number, its right edge at most 12 pt past the next number on that page (or the page edge), and its top no more than 40 pt above the number. Composite their joint box, grown by 6 pt, with `_composite` at the main picture's `pts_per_px`, then apply `clean_glow`.
  - `count` is the step's `repeat`, or 1.
  - Return `None` if any number has no picture.

- [ ] **Step 5: Use it.** In `step_pictures`, return `[open_stages(...)]` when it finds something, otherwise `subbuild_images(...)` as today.

- [ ] **Step 6: Report unsolved side builds.** `_units` keeps the dict it read as `spec["source"]`. `place_under` sets `spec["source"]["solved"]` to whether `solve_unit` returned a unit. After the step is solved, `pipeline.run` adds `(si + 1, "side build not solved from its pictures")` to `out.review` for any side build with `"open"` and `solved` false.

- [ ] **Step 7: Run the tests** → all pass, plus Task 3's command.

- [ ] **Step 8: Measure the side-build steps**

```bash
jw run -- python/.venv/bin/python scripts/score_hand_key.py steps ~/Desktop/6603673.pdf --steps 12,13,14,22,23,28,45,57,59
```

Expected: steps 12, 13, 14, 22, 28 and 45 fully right (31 / 31). Steps 23, 57 and 59 still wrong; Tasks 5 and 6 fix them.

- [ ] **Step 9: Commit** (only if asked): `feat: read side builds drawn as open-page mini-steps`

---

### Task 5: Don't penalise a part hidden by its own side build

Scoring takes points off a part that is mostly hidden. On top hat 23 that turns a right answer (3 / 3) into 1 / 3 during polishing, because the middle plate is covered by its own unit. Only parts hidden by the *rest* of the model should lose points.

**Files:**
- Modify: `python/booklet_mpd/solver/exact_place.py:530,1484-1494`, `python/booklet_mpd/solver/step.py:993`
- Test: `python/tests/test_hidden_part_penalty.py`

**Interfaces:**
- Produces: `_hidden_backside_penalty(lib, scorer, placed, vis_counts, groups=None) -> float`, where `groups` is `State.groups` (lists of indexes into `placed`).

- [ ] **Step 1: Write the failing tests** with a small real scene: `ModelScorer` over a blank picture, a 2x4 plate covered by a 2x4 brick

```python
def test_part_covered_by_its_own_unit_is_free():
    assert penalty(placed=[plate, brick], groups=[[0, 1]]) == 0.0

def test_same_parts_loose_are_still_penalised():
    assert penalty(placed=[plate, brick], groups=None) > 0.0
    assert penalty(placed=[plate, brick], groups=[[0], [1]]) > 0.0

def test_unit_hidden_behind_the_model_is_still_penalised():
    assert penalty(base=[big_wall], placed=[plate, brick], groups=[[0, 1]]) > 0.0
```

- [ ] **Step 2: Run and see them fail** → `TypeError: ... unexpected keyword argument 'groups'`

- [ ] **Step 3: Implement.** For each group of two or more parts, render the group alone (`render(lib, group_parts, scorer.view, scorer.shape)`) and count each part's visible pixels. Use the smaller of that count and the sprite's pixel count as `tot`. Everything else stays as it is. Pass `state.groups` from `exact_polish`'s `eval_layout` (both returns) and `st.groups` from `step.evaluate`. Leave the other callers alone.

- [ ] **Step 4: Run the tests** → 3 passed, plus `python/tests/test_booklet_mpd_polish.py` and `python/tests/test_arrow_outline_checks.py`.

- [ ] **Step 5: Measure step 23** with Task 4's command and `--steps 23`. Expected: 3 / 3.

- [ ] **Step 6: Run the four sets** with Task 2's `teacher` command and `BOOKLET_SOLVER_TAG=process-hidden`. Expected: no set below its baseline. Simply exempting all unit parts lost 9 parts (41605 step 12, 40271 step 10, 41488 step 10), so look at those three steps first if a set drops.

- [ ] **Step 7: Commit** (only if asked): `fix: only penalise unit parts hidden by the rest of the model`

---

### Task 6: Read each mini-step as the fewest parts that explain it

Mini-step 1 of night cap 26 shows two parts; the solver puts three to five in it, and every later mini-step starts from a wrong base.

**Files:**
- Modify: `python/booklet_mpd/solver/subbuild.py` (`_solve_unit_staged`)
- Test: `python/tests/test_staged_fewest_parts.py`

**Interfaces:**
- Produces module constants `STAGE_PART_COST = 0.12`, `STAGE_KEEP = 6`, `STAGE_BEAM = 16`.

- [ ] **Step 1: Write the failing test.** Render the mini-step pictures from a known unit with the solver's own renderer, so it needs no booklet. Use the night cap hand: 3710 and 5841; then 78256; then 3069b; then 7126 twice, poses from the key's night cap step 26.

```python
def test_hand_unit_is_built_from_its_mini_steps(lib, collider):
    unit = solve_unit(lib, spec_from_renders(HAND_STAGES), VIEW, candidate_fn, DELTAS, collider, time_budget=14.0)
    assert aligned(lib, unit["parts"], HAND)[1] == 6
```

- [ ] **Step 2: Run it.** It should fail with fewer than 6. If it already passes on clean renders, keep it as a guard and use Step 5's measurement as the failing check.

- [ ] **Step 3: Implement.**
  - `_stage_rank`: subtract `STAGE_PART_COST * (len(ps) - len(parts_in))`.
  - Stage 0 beams: subtract `STAGE_PART_COST * (len(p_g) - 1)` from the score.
  - Later beams: subtract `STAGE_PART_COST * (len(p_g) - len(p_b))` from the running score.
  - `_grow_on_stage` returns up to `STAGE_KEEP` results (was 3).
  - Both `_dedupe_beams` calls use `limit=STAGE_BEAM` (was 8).

- [ ] **Step 4: Run the test** → passes, plus `python/tests/test_booklet_mpd_solver_subbuild.py`.

- [ ] **Step 5: Measure the side-build steps** with Task 4's command. Expected: 46 / 46. Costs from 0.08 to 0.20 all gave this result, so a miss means a wiring mistake, not a value to tune.

- [ ] **Step 6: Run the four sets** with `BOOKLET_SOLVER_TAG=process-fewest`. Expected: 325 / 384 and no set below its baseline.

- [ ] **Step 7: Commit** (only if asked): `feat: prefer the fewest parts that explain a mini-step`

---

### Task 7: Measure Stage 1

**Files:**
- Create: `docs/diagnostics/booklet-solver-process-stage1.md`
- Modify: `docs/superpowers/specs/2026-12-12-booklet-solver-process-design.md` (the "Now" column, and the Stage 1 note on attaching)

- [ ] **Step 1: Step-by-step test on all 62 steps.** Expected: about 153 / 168 (125 + 28).

- [ ] **Step 2: Full run from the PDF**

```bash
jw run -- scripts/solve-booklet ~/Desktop/6603673.pdf --out .cache/booklet-mpd/runs/40812-stage1/40812.mpd --report .cache/booklet-mpd/runs/40812-stage1/40812.json
```

  Score it with `score_hand_key.py run`. The baseline is 85. This has not been tried with the changes, so there is no expected number. Check it takes under 30 minutes.

- [ ] **Step 3: Four sets,** `teacher` and `freerun`, with `BOOKLET_SOLVER_TAG=process-stage1`. Compare per step with `process-baseline.json`.

- [ ] **Step 4: Full test suite:** `cd python && jw run -- .venv/bin/python -m pytest -q`. Compare failures with a run on the untouched code; report any new one.

- [ ] **Step 5: Write the diagnostic:** the before and after table, every 40812 step still wrong with the first wrong part, and how many parts are lost to carried-forward errors (the step-by-step score minus the full-run score). Those last two decide the plans for Stages 2 and 3.

- [ ] **Step 6: Stop rule.** If any benchmark set is below its baseline by more than 2 parts, or 40812's full run is below 85, do not call Stage 1 done. Report it to the owner with the steps that got worse.

- [ ] **Step 7: Commit** (only if asked): `docs: measure booklet solver stage 1`

---

### Task 8: Write separate models side by side

Today both snowmen are written at the same spot, one inside the other.

**Files:**
- Modify: `python/booklet_mpd/flagged_mpd.py`, `python/booklet_mpd/solver/pipeline.py` (`FreeRun`, `run`, `write`), `python/booklet_mpd/solve.py:109`, `python/booklet_mpd/solver/bench.py:276`
- Test: `python/tests/test_booklet_mpd_flagged_mpd.py`

**Interfaces:**
- Produces:
  - `FreeRun.assembly_of: list[int]`: per step, the id of the assembly it ended up in after all merges
  - `write_flagged_mpd(..., models: list[tuple[list[int], float]] | None = None)`: per separate model, its step indexes (0-based) and its shift along x
  - `pipeline.write(run_result, path, name, threshold, lib=None)`

- [ ] **Step 1: Write the failing tests**

```python
def test_two_models_are_submodels_side_by_side(tmp_path):
    write_flagged_mpd(path, "out", GROUPS, CONFS, 0.5, models=[([0], 0.0), ([1], 200.0)])
    files = parse_mpd(path.read_text())
    assert list(files) == ["out.ldr", "out-1.ldr", "out-2.ldr"]
    assert [ref for step in files["out.ldr"] for ref, _c, _m in step] == ["out-1.ldr", "out-2.ldr"]
    assert files["out.ldr"][-1][0][2][0, 3] == 200.0
    assert "0 // BRICKMOTION STEP_FLAGGED 1" in path.read_text()      # booklet step numbers are kept

def test_one_model_file_is_unchanged(tmp_path):
    write_flagged_mpd(a, "r", GROUPS, CONFS, 0.5)
    write_flagged_mpd(b, "r", GROUPS, CONFS, 0.5, models=[([0, 1], 0.0)])
    assert a.read_bytes() == b.read_bytes()
```

- [ ] **Step 2: Run and see them fail** → `TypeError: ... unexpected keyword argument 'models'`

- [ ] **Step 3: Implement.** With two or more models, the first file holds one reference per model, each followed by `0 STEP`; each model then gets its own `0 FILE` … `0 NOFILE` block with the flags it has today. `INCOMPLETE` stays in the first file. `pipeline.write` groups steps by `assembly_of`, skips assemblies with no parts, and places each model 40 LDU past the previous one's right edge, with widths from `place._world_aabb`. Without `lib`, it writes as today.

- [ ] **Step 4: Run the tests** → all pass, plus `test_booklet_mpd_solver_pipeline.py` and `test_booklet_handkey.py`.

- [ ] **Step 5: Check a real file.** Solve 40812 again, then:

```bash
native/build-app/tools/bm/bm overlaps .cache/booklet-mpd/runs/40812-stage1/40812.mpd
```

  Expected: no overlap between a part of one model and a part of the other. `score_hand_key.py run` gives the same score as in Task 7. Render it with `bmshot` (angles in radians) and look: two snowmen next to each other.

- [ ] **Step 6: Commit** (only if asked): `feat: write separate booklet models side by side`
