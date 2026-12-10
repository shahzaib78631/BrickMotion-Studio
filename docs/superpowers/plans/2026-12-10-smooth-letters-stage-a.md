# Smooth Letters Stage A Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A self-training loop that learns to build smooth flat LEGO sign letters (a tile top over a plate base), and a blind test that proves or kills it.

**Architecture:** Each target is a raster at 8 px per stud. A build is a list of grid placements in two layers. A fixed geometry score is the reward. A single annealing search takes a pluggable proposal distribution: uniform for the optimiser baseline and cycle 0, the network's heatmap afterwards. Each cycle, the best searched builds teach a small policy/value CNN, and that network drives the next cycle's proposals.

**Tech Stack:** Python 3 in `python/.venv`, numpy, scipy.ndimage, Pillow, torch 2.15 (MPS), fontTools (new), pytest; `native/build/render/bmshot` for sheets.

**Spec:** `docs/superpowers/specs/2026-12-10-smooth-letters-self-training-design.md`

**Search type (planner's call under spec §12):** annealing with network proposals, not MCTS or beam. The value head is trained and used as the annealer's tie-break and early-stop signal (stop a run when the predicted final score is 0.5 sd below the best so far after half the budget), and is reported in the metrics.

## Global Constraints

- New code only in `python/brickfit/letters/`. Tests go in `python/tests/brickfit/letters/`, run from `python/` with `.venv/bin/python -m pytest`.
- Outputs go to `/Users/mac/Projects/BrickMotion-Data/brickfit/letters/`. Keep the total on disk under 5 GB.
- Never import from `python/lab`, `python/shape`, `src/generate`, `src/ai`, `gen/car8` or `python/brickgen`. `brickfit.ldraw` and `bmshot` are allowed.
- 1 stud = 20 LDU. Score raster: 8 px per stud. Network canvas: 32×32 studs (256×256 px).
- Whole-stud positions and 4 rotations (0/90/180/270°). No jumpers, no sideways pieces. Two layers: `top` (studless) and `base` (studded plates).
- **No hand rule may map a shape feature to a part.** The only hand inputs are the vocabulary filter rule, the grid, and the frozen score.
- Vocabulary filter: the LDraw title starts with Plate, Tile or Wing; plate height of 8 LDU; flat top and bottom; ≤ 8×8 studs; not Pattern or Sticker; used in ≥ 20 BrickNet/OMR models.
- Training cap height: random 10–24 studs. Test: 16 studs.
- Test fonts: drawn with seed 20261210 from held-out fonts whose thinnest A–Z stroke is ≥ 1.5 studs. Draw 1 serif and 1 sans for the test, then 1 serif and 1 sans as reserve. Log them before cycle 0.
- Calibration must reach ≥ 85% pair agreement among the 30 optimiser builds only. Weights are frozen after that.
- Compute is building wall-clock on the M1 Pro: AI 60 s per letter, optimiser 600 s per letter. Training time is not counted.
- Pass: AI yes ≥ 40/52, AI yes ≥ optimiser yes, stepped yes ≤ 5/52, and 100% of AI builds legal with no exposed studs. Kill: < 26. Study: 26–39, with one retest on the reserve fonts.

## Review Focus

1. **Glyphs with holes (O, B, A, R, P, Q, D):** the counter must stay empty. A build that tiles over the hole must score worse. Test in Task 4.
2. **Glyphs made of several pieces (i, j, ä, %, "):** one connected build is impossible, so the target maker must skip them, not hand them to the search. Test in Task 1.
3. **Strokes thinner than a stud in training fonts:** the search must return a legal build or `None`, never raise, and never put a base piece outside the glyph to "hold" a thin stroke without paying overhang. Test in Task 5.
4. **Faces with no outlines** (Apple Color Emoji, Braille, symbol fonts, `.ttc` collections): the font scan skips any face lacking A–Z outlines and reads every face inside a `.ttc`. Test in Task 1.
5. **Wide letters (W, M) in wide fonts at 24 studs:** the target must fit the 32×32 canvas. Scale it down to fit, and record the actual cap height. Test in Task 1.

---

### Task 1: Fonts, glyph targets and blobs, plus the test-font draw

**Files:**
- Create: `python/brickfit/letters/__init__.py`, `fonts.py`, `target.py`, `blobs.py`
- Test: `python/tests/brickfit/letters/__init__.py`, `test_fonts.py`, `test_target.py`
- Modify: `python/pyproject.toml` (add `fonttools>=4.50`)

**Interfaces:**
- Produces:
  - `Face(path: str, index: int, family: str, style: str, serif: bool | None)`
  - `scan_faces(dirs: list[Path] = FONT_DIRS) -> list[Face]`, where FONT_DIRS = /System/Library/Fonts, /System/Library/Fonts/Supplemental, /Library/Fonts
  - `split_families(faces, n_test=10, n_val_frac=0.05, seed=20261210) -> dict[str, list[Face]]` with keys `train`, `val`, `heldout`. It splits **by family**, and `heldout` has ≥ 3 serif and ≥ 3 sans families.
  - `glyph_polygons(face: Face, ch: str) -> list[np.ndarray]`: closed contours in font units, with curves flattened.
  - `min_stroke_studs(face: Face, cap_studs: float = 16) -> float`
  - `choose_test_fonts(heldout: list[Face], seed=20261210) -> dict[str, Face]` with keys `test_serif`, `test_sans`, `reserve_serif`, `reserve_sans`
  - `Target(name: str, mask: np.ndarray[bool] (256,256), sdf: np.ndarray[float32] (256,256), cap_studs: float)`. The SDF is in px, negative inside.
  - `target_from_glyph(face, ch, cap_studs) -> Target | None` returns None when there are several components or the glyph is empty.
  - `target_from_blob(rng: np.random.Generator) -> Target`
  - `cell_mask(t: Target) -> np.ndarray[bool] (32,32)`: a cell is set where ≥ 50% of it is covered.
  - CLI `python -m brickfit.letters.fonts --out <DATA>/fonts.json` writes the split and the four chosen fonts, with a timestamp.

- [ ] **Step 1: Write failing tests** in `test_fonts.py` and `test_target.py`:
  - `test_scan_skips_outline_less_faces`: no face from "Apple Color Emoji" or "Apple Braille"; at least one face with `index > 0` from a `.ttc`.
  - `test_split_is_by_family`: no family name appears in two splits; `heldout` has ≥ 3 with `serif is True` and ≥ 3 with `serif is False`.
  - `test_choose_test_fonts_respects_stroke_floor`: every chosen face has `min_stroke_studs ≥ 1.5`; serif/sans as named; deterministic for the same seed.
  - `test_target_O_has_hole`: for "O" in Helvetica at 16 studs, the mask centre pixel is False, and the mask has exactly 1 component and 1 hole (`scipy.ndimage.label` on the mask and on its inverse).
  - `test_multi_component_glyph_skipped`: `target_from_glyph(face, "i", 16) is None`.
  - `test_wide_W_fits_canvas`: for "W" at 24 studs in the widest training face, the mask touches no canvas edge, and `cap_studs ≤ 24` is the actual height used.
  - `test_blob_is_one_component_and_deterministic`.

- [ ] **Step 2: Run them to verify they fail.** Run `cd python && .venv/bin/python -m pytest tests/brickfit/letters -q`. Expected: ImportError.
- [ ] **Step 3: Add fonttools** (`uv add fonttools` or `.venv/bin/pip install 'fonttools>=4.50'`, and update pyproject). Implement the files.
  - Serif/sans: read the OS/2 panose (`bFamilyType == 2`; `bSerifStyle` 11–13 means sans, 2–10 means serif). Otherwise use the family name ("Sans" → sans, "Serif" → serif), otherwise `None`. `None` faces are never test fonts.
  - Glyphs: use the fontTools `RecordingPen`, flattening curves into 8 segments each.
  - Rasterising: draw with Pillow `ImageDraw.polygon` at 4× supersampling, using even-odd fill for holes, then downsample. Centre the glyph in the canvas.
  - SDF: `distance_transform_edt` inside minus outside.
  - Stroke width: 2 × the 5th percentile of the EDT at ridge pixels (where the local 3×3 maximum equals the EDT value), over A–Z.
  - Blobs: a closed Catmull-Rom curve through 6–12 random points around a centre, with radius noise; a 0–2 hole circle with probability 0.4; size 8–24 studs.
- [ ] **Step 4: Run the tests to verify they pass.** Same command. Expected: all pass.
- [ ] **Step 5: Run the CLI once.** Run `.venv/bin/python -m brickfit.letters.fonts --out /Users/mac/Projects/BrickMotion-Data/brickfit/letters/fonts.json`. Expected: the four chosen fonts are printed. This is the logged test-font draw; it never runs again.
- [ ] **Step 6: Commit** with `git add python/brickfit/letters python/tests/brickfit/letters python/pyproject.toml python/uv.lock && git commit -m "feat(letters): font split, glyph/blob targets, test-font draw"`.

### Task 2: Parts vocabulary from LDraw geometry

**Files:**
- Create: `python/brickfit/letters/parts.py`
- Test: `python/tests/brickfit/letters/test_parts.py`

**Interfaces:**
- Consumes: `brickfit.ldraw` (`_lib_file`, `_type1`, `part_vertices`).
- Produces:
  - `Part(id: str, title: str, layer: str ('top'|'base'), fp: list[np.ndarray[bool]]` (one px footprint per rotation r = 0..3, each cropped to the cell bbox), `cells: list[np.ndarray[bool]]` (cells covered ≥ 50%, per rotation), `studs: list[list[tuple[int,int]]]` (stud cells per rotation, relative to the bbox min cell), `rect: bool` (the footprint fills its bbox), `mirror: str | None)`.
  - `build_vocab(min_uses=20) -> dict[str, Part]`
  - `load_vocab(path) / save_vocab(vocab, path)` for `<DATA>/vocab.json`.
  - Rotation r turns the part by r × 90° about LDraw −Y.
  - `R_LDRAW[r]` is the 3×3 matrix used by both the footprint and the LDraw export.

- [ ] **Step 1: Write failing tests:**
  - `test_known_parts_footprints`, checked on single parts without the usage filter (`part_from_ldraw(id)`):
    - 3024: 1 cell, 1 stud, base.
    - 3023: 1×2 cells, 2 studs.
    - 3070b: 1 cell, 0 studs, top, rect.
    - 25269: top, not rect, footprint area / (64 px²) within 0.785 ± 0.03.
    - 27925: area within π·4/4 ± 0.1 studs².
    - 2420: 3 cells, 3 studs.
    - 41769a: base, not rect.
  - `test_rotation_quarter_turns`: 3023 r = 1 is 2×1. 25269's footprint at r = 0..3 gives 4 distinct arrays whose union over a 2×2 arrangement is a disc.
  - `test_mirror_twins`: 41769a ↔ 41770a, 43722a ↔ 43723a.
  - `test_filter_rule`: no vocab part has "Pattern" or "Sticker" in the title; all have a body 8 LDU tall (vertex y-span with stud primitives excluded, so studded plates count too); 3069b, 3020 and 25269 are in the vocab; 3001 (a brick) is not.
- [ ] **Step 2: Run them to verify they fail.**
- [ ] **Step 3: Implement.**
  - Footprint: project the part's triangles (type 3/4 expanded recursively) onto XZ, and rasterise them at 8 px/stud with Pillow.
  - Studs: expand type-1 references recursively with the accumulated transform. Count each reference to a file matching `^stud(\d+[a-z]?)?\.dat$`, but not `stud3*` or `stud4*` (those are underside primitives), whose position is at y ∈ [−0.5, 0.5] with its local +Y mapped to world +Y. Also expand `stug-*` group primitives into their studs.
  - Usage counts: scan `BrickMotion-Data/bricknet/models/*.ldr` and `BrickMotion-Data/omr/models/**` once with `brickfit.ldraw.read_model`, caching the result to `<DATA>/part_uses.json`.
  - Layer: `top` when it has 0 studs and a title starting with Tile, otherwise `base`.
- [ ] **Step 4: Run the tests to verify they pass.**
- [ ] **Step 5: Run `build_vocab` and save it.** Print the count and the IDs. Expected: 30–60 parts.
  - Assert that the facet and curve tiles are present: 35787, 27263, 22385, 25269, 27925, 27507, 24246 and 1748. A 2026-12-10 check found 91–1,712 uses each. 5091/5092 are expected to drop out, since they appear in only 1 model.
  - If the count or a missing part breaks the expectation, report it rather than editing the rule silently.
- [ ] **Step 6: Commit** with message `feat(letters): parts vocabulary from LDraw geometry`.

### Task 3: Build model, legality and LDraw export

**Files:**
- Create: `python/brickfit/letters/build.py`
- Test: `python/tests/brickfit/letters/test_build.py`

**Interfaces:**
- Consumes: `Part`, `R_LDRAW`.
- Produces:
  - `Placement(part: str, rot: int, i: int, j: int, layer: str)`, frozen. `(i, j)` is the row/column of the rotated bbox's min cell on the 32×32 grid.
  - `Build(placements: tuple[Placement, ...])` with:
    - `add`, `remove` and `replace`, each returning a new Build;
    - `px_masks(vocab) -> (top: bool[256,256], base: bool[256,256])`;
    - `exposed_studs(vocab) -> bool[32,32]`: base studs not covered by any top piece.
  - `fits(build, p, vocab) -> bool`: in bounds and no px overlap with the same layer.
  - `legality(build, vocab) -> Legality(ok: bool, overlaps: int, unheld: int, components: int)`.
    - A top piece is held by base studs lying in its covered cells.
    - Components come from union-find over joins, where a join is a top piece and a base piece sharing a stud cell.
  - `to_ldr(build, vocab, top_colour=4, base_colour=0) -> str`.
    - Base pieces go at y = 0 and top pieces at y = −8.
    - x = 20·(j + w/2) − 320 and z = 20·(i + h/2) − 320, adjusted by the part's own origin offset (from Task 2), so a footprint lands exactly on its cells.

- [ ] **Step 1: Write failing tests:**
  - `test_overlap_rejected`: two 3070b on the same cell → `fits` False.
  - `test_tile_on_plate_is_legal`: 3070b over 3024 at the same cell → ok, 1 component, 0 unheld.
  - `test_unheld_tile`: 3070b alone → unheld = 1, not ok.
  - `test_bridge_joins_two_plates`: 3069b (1×2 tile) over two 3024 → 1 component. Without the tile → 2 components.
  - `test_exposed_studs`: 3023 with one 3070b → exactly 1 exposed stud.
  - `test_ldr_roundtrip_footprint`: write a 3-piece build with `to_ldr`, read it with `brickfit.ldraw.read_model`, re-project the part footprints, and check they match `px_masks` (IoU ≥ 0.98).
- [ ] **Step 2: Run them to verify they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests to verify they pass.**
- [ ] **Step 5: Commit** with message `feat(letters): build model, legality, LDraw export`.

### Task 4: The geometry score

**Files:**
- Create: `python/brickfit/letters/score.py`
- Test: `python/tests/brickfit/letters/test_score.py`

**Interfaces:**
- Consumes: `Target`, `Build`, `legality`, `exposed_studs`.
- Produces:
  - `TERMS = ('fit', 'outline', 'smooth', 'overhang', 'gaps', 'hold', 'pieces')`
  - `SIGN = {'fit': +1, 'outline': -1, 'smooth': +1, 'overhang': -1, 'gaps': -1, 'hold': +1, 'pieces': -1}`
  - `terms(build, target, vocab) -> dict[str, float]` (raw values):
    - `fit` = IoU of the top silhouette with the glyph mask;
    - `outline` = mean two-sided boundary distance in LDU (2.5 LDU per px);
    - `smooth` = 1 − mean |sin Δθ| between the glyph SDF gradient and the build-mask gradient (Gaussian σ = 1.5 px), sampled at glyph boundary pixels;
    - `overhang` = the area of (top ∪ base) outside the glyph ÷ the glyph area;
    - `gaps` = (the glyph area not covered by top + exposed studs × 64 px²) ÷ the glyph area;
    - `hold` = the share of top pieces held by 2+ studs;
    - `pieces` = the piece count ÷ (glyph area in studs²).
  - `Weights(w: dict[str, float], mu: dict[str, float], sd: dict[str, float], frozen: bool, agreement: float | None)`, saved as `<DATA>/weights.json`.
  - `score(build, target, vocab, W) -> ScoreResult(total: float, terms: dict, legal: bool)`, where total = Σ SIGN·w·(t − mu)/sd if legal, else `-inf`.
  - `search_score(...)`: the same, but illegal builds get a soft penalty instead: −5·(unheld + (components − 1) + overlaps) on top of the total. It is used only inside the search.

- [ ] **Step 1: Write failing tests** (using `Weights.default()`: all w = 1, mu = 0, sd = 1):
  - `test_perfect_square`: a 2×2-stud square target built from 3068b over 3022 → fit ≥ 0.99, outline ≤ 1, overhang = 0, gaps = 0.
  - `test_staircase_less_smooth_than_facets`: for a disc of radius 8 studs, compare (a) a cell-staircase mask with (b) a 16-gon mask, both turned into the same raster via a fake build. `smooth` is higher for (b) by ≥ 0.1. Use `terms_from_masks(top, base, target)`, which is exposed for this test.
  - `test_hole_must_stay_empty` (Review Focus 1): for "O", the same build plus a tile filling the counter has a higher `overhang` and a lower total.
  - `test_exposed_studs_count_as_gaps`.
  - `test_illegal_is_minus_inf_but_search_score_finite`.
- [ ] **Step 2: Run them to verify they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests to verify they pass.**
- [ ] **Step 5: Commit** with message `feat(letters): geometry score`.

### Task 5: The annealing search (optimiser, stepped control and AI refinement)

**Files:**
- Create: `python/brickfit/letters/search.py`
- Test: `python/tests/brickfit/letters/test_search.py`

**Interfaces:**
- Consumes: Tasks 2–4.
- Produces:
  - `class Proposal(Protocol): def sample(self, build, target, rng) -> Placement`
  - `UniformProposal(vocab, parts: set[str] | None = None)`: a uniform part, rotation and layer, and a uniform cell within the glyph's cell mask dilated by 1 cell.
  - `anneal(target, vocab, W, budget_s: float, proposal: Proposal | None = None, seed: int = 0, init: Build | None = None, parts: set[str] | None = None, max_iters: int | None = None) -> Build | None`.
    - Moves: add (from the proposal), remove, replace (same cell, new part/rotation), shift ±1 cell.
    - It uses `search_score` and geometric cooling over the budget.
    - It returns the best **legal** build seen, or None.
    - It stops at `budget_s` wall-clock.
  - `optimiser_build(target, vocab, W, seed) = anneal(..., budget_s=600)`
  - `stepped_build(target, vocab, W, seed)`: `anneal` on a target rebuilt from `cell_mask(target)`, with `parts = {rect parts}`, `budget_s=60`.

- [ ] **Step 1: Write failing tests** (with budgets of a few seconds):
  - `test_square_solved`: a 4×4 square → legal, fit ≥ 0.98, 0 exposed studs.
  - `test_beats_stepped_on_disc`: for a disc of radius 6 studs, 20 s each, the optimiser's `smooth` exceeds the stepped build's.
  - `test_deterministic`: the same seed and `max_iters` give the same build.
  - `test_budget_respected`: `budget_s=2` returns within 2.5 s.
  - `test_thin_stroke_no_crash` (Review Focus 3): a 0.5-stud-wide bar target → returns a Build or None without raising. If it returns a Build, it is legal and its overhang is counted.
- [ ] **Step 2: Run them to verify they fail.**
- [ ] **Step 3: Implement.** Keep `search_score` incremental where it is cheap. Profile one 600 s run on a "S" target and record the iterations per second in the commit message.
- [ ] **Step 4: Run the tests to verify they pass.**
- [ ] **Step 5: Feasibility gate (STOP if it fails).** Run `optimiser_build` on "S" and "O" in a training font at 16 studs (600 s each), and `stepped_build` on both.
  - Record the iterations per second, whether each build is legal, its exposed studs and its terms, and render all four with the Task 6 `render_build`. If that isn't written yet, write a quick bmshot top view.
  - Pass: both optimiser builds are legal with 0 exposed studs, they look faceted rather than stepped, and they beat stepped on `smooth`.
  - If it fails, fix the search (moves, cooling, initialising from a seeded cover) before any owner marking. Report the result with the renders.
- [ ] **Step 6: Commit** with message `feat(letters): annealing search, optimiser and stepped control`.

### Task 6: Renders, blind marking pages and score calibration (owner gate)

**Files:**
- Create: `python/brickfit/letters/sheet.py`, `calibrate.py`
- Test: `python/tests/brickfit/letters/test_calibrate.py`

**Interfaces:**
- Consumes: Tasks 1–5; `bmshot` invoked like `brickfit.e0.render_sheet`.
- Produces:
  - `render_build(build, vocab, out_png) -> bool`: two views side by side, a top view (elevation 1.55) and a low 3/4 view (azimuth 0.6, elevation 0.35), with `--lights-fixed`, at 480×360 each.
  - `write_marking_page(items: list[dict(id, png)], out_html, question: str)`: shuffled, unlabeled, yes/no per item. "Export" downloads `marks.json` `{id: bool}`, the same pattern as E0's page.
  - `norm_stats(vocab, n=200, seed) -> (mu, sd)`: from 2 s anneals with Dirichlet-random weights on random training glyphs and blobs.
  - `fit_weights(rows: list[(terms: dict, good: bool)], mu, sd) -> (w, agreement)`: non-negative weights (logistic regression on pairwise differences of the z-scored signed terms, then clipped to ≥ 0 and refit). Agreement = the share of good/bad pairs ranked correctly, **among the optimiser rows only**.
  - CLI `python -m brickfit.letters.calibrate make --out <DATA>/calibration`:
    - 30 optimiser builds of seeded training-font capitals;
    - 6 Dirichlet weight vectors × budgets {10, 60, 300} s, choosing 30 of the 54 combinations by seed;
    - 10 stepped builds;
    - it writes the renders, `rows.jsonl` and `mark.html`.
  - CLI `python -m brickfit.letters.calibrate fit --marks marks.json`:
    - writes `weights.json` with `frozen: true` if agreement ≥ 0.85;
    - otherwise it writes nothing, prints the failed agreement, and exits 1.

- [ ] **Step 1: Write failing tests:**
  - `test_fit_weights_recovers_ranking`: synthetic rows whose goodness is driven by `smooth` → agreement ≥ 0.95, and `w['smooth']` is the largest weight.
  - `test_agreement_excludes_stepped`: adding 10 bad stepped rows doesn't change the reported agreement.
  - `test_fit_refuses_below_bar`: random labels → exit code 1 and no `weights.json` written.
  - `test_marking_page_is_blind`: the HTML contains no part names, build kinds or file names other than opaque IDs.
- [ ] **Step 2: Run them to verify they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests to verify they pass.**
- [ ] **Step 5: Run `calibrate make`.** Open `mark.html` and send it to the owner with SendUserFile.
- [ ] **Step 6: STOP — the owner gate.** Wait for the owner's `marks.json`, then run `calibrate fit`. If it is below 0.85, stop and report which kinds of builds the score mis-ranks. Don't continue to Task 7.
- [ ] **Step 7: Commit** the code, and record the frozen weights' agreement in the commit message.

### Task 7: The network, training examples and the network-driven proposal

**Files:**
- Create: `python/brickfit/letters/net.py`, `data.py`
- Test: `python/tests/brickfit/letters/test_net.py`

**Interfaces:**
- Consumes: Tasks 1–5.
- Produces:
  - `ACTIONS: list[tuple[str, int, str]]`: (part, rotation, layer) for every vocab part and 4 rotations; A = len(ACTIONS).
  - `encode(build, target, vocab, layer: str) -> torch.Tensor[5,256,256]`: the SDF ÷ 32, the top px, the base px, the exposed-stud px, and a layer flag.
  - `LetterNet(A)`: a fully convolutional net with input 256² and a stride-8 stem down to 32².
    - `forward(x) -> (logits [B, A, 32, 32], stop [B], value [B])`
    - Logits are indexed at the bbox min cell.
  - `examples(build, target, vocab, total: float, rng, k=8) -> list[(x, heat [A,32,32] bool, layer, value)]`. Each example removes a random subset of the final build (all of the base when sampling the top layer). `heat` marks the removed placements of that layer.
  - `train(net, buffer, epochs, lr=1e-3, device='mps') -> dict` (losses):
    - BCE on the heat over legal cells;
    - BCE on stop ("is the layer complete");
    - MSE on the value.
  - `NetProposal(net, temperature=1.0)` implements `Proposal`. It samples from softmax(logits) masked by `fits`, and caches one forward pass per build state.
  - `greedy(net, target, vocab, max_pieces=400) -> Build`: the top layer first, then the base. Each step takes the best legal logit, and the layer stops when sigmoid(stop) > 0.5.

- [ ] **Step 1: Write failing tests:**
  - `test_shapes`: forward on a batch of 2 gives the documented shapes.
  - `test_overfits_one_build`: 200 steps on the examples of a single searched 4×4-square build → `greedy` reproduces that build (same placement set).
  - `test_net_proposal_only_legal`: 100 samples all pass `fits`.
- [ ] **Step 2: Run them to verify they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests to verify they pass.**
- [ ] **Step 5: Commit** with message `feat(letters): policy/value net, examples, net proposal`.

### Task 8: The self-training loop

**Files:**
- Create: `python/brickfit/letters/loop.py`
- Test: `python/tests/brickfit/letters/test_loop.py`

**Interfaces:**
- Consumes: Tasks 1–7; it requires `fonts.json` and a frozen `weights.json` with agreement ≥ 0.85. Without them it refuses to start.
- Produces:
  - `ai_build(net, target, vocab, W, seed, budget_s=60) -> Build | None`: `greedy`, then `anneal(init=greedy build, proposal=NetProposal)` for the remaining time.
  - CLI `python -m brickfit.letters.loop --out <DATA>/cycles --cycles N [--resume]`. Each cycle:
    1. Makes 256 targets: 70% train-split capitals, lowercase and digits (Task 1 skips multi-component glyphs), and 30% blobs.
    2. Searches each target with 20 s of `anneal`, using an 8-process pool. Workers run `NetProposal` on **CPU** (`torch.set_num_threads(1)`), loading `net.pt` once per worker. MPS is used only for training in the main process. Cycle 0 uses `UniformProposal`; later cycles use `ai_build`-style greedy init + `NetProposal`.
    3. Keeps the legal results in a replay buffer of the last 3 cycles.
    4. Trains.
    5. Saves `cycles/NNN/{net.pt, metrics.json, preview.png}`.
  - `metrics.json` holds:
    - the validation mean frozen-score of `greedy` alone and of `ai_build` at 20 s, over a fixed set of 64 val-split glyphs and blobs;
    - **net-alone agreement**: the share of greedy placements present in the searched build of the same target;
    - the share of builds that are legal.
  - `preview.png` is a fast raster preview (not bmshot) of 16 val builds.

- [ ] **Step 1: Write failing tests:**
  - `test_refuses_without_frozen_weights`.
  - `test_tiny_cycle_end_to_end`: 2 cycles, 4 targets, 1 s searches, 1 epoch, CPU → the files exist and the metrics keys are present.
  - `test_never_uses_test_fonts`: across the targets of a cycle, no face family equals a held-out family.
- [ ] **Step 2: Run them to verify they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests to verify they pass.**
- [ ] **Step 5: Commit**, then start the real run in the background through `jw run` (the jobwatch skill), with `::progress` lines per target.
- [ ] **Step 6: Watch the run.** Report the val score and net-alone agreement for each cycle. Stop training when the `ai_build` val score has not improved for 3 cycles. Send the last `preview.png` to the owner.

### Task 9: The test sheet and verdict

**Files:**
- Create: `python/brickfit/letters/testsheet.py`
- Test: `python/tests/brickfit/letters/test_verdict.py`

**Interfaces:**
- Consumes: everything above; the `test_serif` / `test_sans` fonts from `fonts.json` (or the `reserve_*` fonts with `--reserve`).
- Produces:
  - CLI `python -m brickfit.letters.testsheet make --net <cycles/NNN/net.pt> --out <DATA>/test [--reserve]`.
    - For the 52 targets (A–Z × 2 fonts at 16 studs) it builds three columns: AI (`ai_build`, 60 s), optimiser (600 s) and stepped (60 s). It runs 4 builds in parallel, and every build is single-process.
    - It renders them, writes `mark.html` (156 shuffled blind items) and `key.json`.
    - It also records per build: whether it is legal, its exposed-stud count and its wall time.
  - `verdict(marks: dict[str,bool], key: dict, legal: dict) -> dict` with:
    - `ai_yes`, `opt_yes`, `step_yes`;
    - `all_ai_legal`;
    - `outcome ∈ {'pass', 'study', 'kill'}`.

    Pass needs all four bars. Kill is when `ai_yes < 26`; anything else is study.
  - CLI `... testsheet verdict --marks marks.json` writes `verdict.md` with the numbers, the outcome, and the letters the AI failed.

- [ ] **Step 1: Write failing tests:**
  - `test_pass`: ai 40, opt 40, step 5, all legal → pass.
  - `test_ai_below_optimiser_is_study`: ai 45, opt 46 → study.
  - `test_stepped_too_liked_is_study`: step 6 → study, and the verdict names the bar that failed.
  - `test_kill`: ai 25 → kill.
  - `test_illegal_ai_blocks_pass`.
- [ ] **Step 2: Run them to verify they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests to verify they pass.**
- [ ] **Step 5: Commit**, run `make` with the best cycle's net, and send `mark.html` to the owner.
- [ ] **Step 6: STOP — the owner marks.** Then run `verdict`, save `verdict.md` in `<DATA>/test/` (not the repo), and report the outcome in one sentence: "Stage A passes" or "it fails because ___". A failure is reported, not tuned away.
