# Smooth letters by self-training (first test of a learned brick builder)

Date: 2026-12-10 · Status: draft, awaiting owner approval · Follows: the surface-fit spec (2026-12-09), whose E1 failed

## 1. Why this exists

The owner wants an AI that **learns** to build smooth surfaces and many different shapes from LEGO. They do not want a hard-coded path (hand recipes, rules like "a quarter circle goes here"), and they do not want anything blocky (volume fills, staircased curves).

Every earlier attempt was either hand-written (car8, the Countach packer, brickify) or copied real models too literally (Brick Lab, E1 sub-assemblies). E1 showed that exact builder assemblies don't carry over to new shapes, and our real data has very few smooth curved outlines to learn from.

**The owner's first test is smooth letters (2026-12-10):**
- **Stage A: flat sign letters.** The letter lies flat with a smooth tiled top. The outline follows the glyph's curves using quarter-circle tiles, macaroni tiles, round-corner pieces and wedge plates, like a LEGO-store sign.
- **Stage B: standing block letters.** The letter stands up, a few studs thick, with curves made sideways. It comes after A passes.
- Puffy 3D letters (rounded in every direction) are a later test and out of scope.

**Faceted big curves are fine (owner, 2026-12-10).**
- The biggest curved flat part is the 4×4 round-corner tile (27507, 4-stud radius). The outside of an O or C at 16 studs curves with a 7–8 stud radius.
- So a big curve may be a polygon of straight wedge segments joined by curved pieces, the way real builders do it.
- What is never acceptable is a **right-angle step** on a curve.

**The owner's chosen method (2026-12-10): self-training.**
- The AI practises on unlimited generated shapes and is scored only on geometry.
- A search finds good builds, and a network learns from the best ones.
- The improved network makes the next search better.

This is the AlphaZero / expert-iteration pattern. Nothing tells it which part to use where.

## 2. Goals, non-goals, anti-goals

**Goals (this spec):**
- Build the Stage A self-training loop.
- Prove, on a blind sheet with a pass bar set now, that it builds smooth flat letters in fonts it has never seen.
- Prove that it beats a no-learning optimiser and a blocky control.

**Non-goals:**
- Stage B and puffy letters. B gets its own short spec once A passes; §9 sketches it.
- Text or image prompts.
- App UI.
- Lowercase letters, digits and punctuation in the test. They may still appear in training.
- Half-stud offsets (jumper plates) and sideways building in Stage A.

**Anti-goals (a failure even if the numbers pass):**
- staircase edges where the glyph is curved;
- exposed studs on the letter face (it is a tiled sign);
- 1x1 confetti, i.e. a curve faked by many tiny squares;
- holes, or the base layer poking out past the letter's edge;
- any hand rule that maps a shape feature to a part (the only hand-made inputs are listed in §5);
- a score that rises while the sheet looks worse.

## 3. The problem, precisely (Stage A)

- **Target:** a 2D glyph outline, with holes (A, B, O, P, Q, R, D), from a font file. It is scaled so the cap height is H studs, where H is random in 10–24 for training and fixed at 16 for the test. 1 stud = 20 LDU.
- **Build:** two plate-height layers on the stud grid, with 4 rotations per part (0/90/180/270°) and positions on whole-stud grid cells.
  - **Top layer (the look):** studless flat pieces, such as tiles, quarter-circle and round tiles, curved (macaroni) tiles, and wedge tiles if available.
  - **Base layer (the hold):** plates, such as rectangular, wedge, round-corner and quarter-round plates.
- **Legal build (hard rules, not scored):**
  - no overlap within a layer;
  - every top piece sits on at least one base stud;
  - the whole build is one connected piece through stud joins (a top piece bridging two base pieces joins them);
  - every part is in the vocabulary (§5).

## 4. Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| 1. Learn from real builders: train on tiled top layers cut from BrickNet/OMR | Real taste, but smooth outlines are rare in that data, so it would likely learn stepped edges. E1 showed exact copying doesn't generalise. | Not the teacher. It may come back later as a light preference. |
| **2. Self-training on generated shapes with a geometry score** | Unlimited data, improves with compute, and carries over to B and C by changing targets and parts. Taste only arrives through the score, so the score must be checked by eye. | **Owner's pick** |
| 3. Optimiser only (packing/annealing per letter, no network) | Quickest good results, but it isn't trained, is the "fixed path" the owner rejects, and doesn't grow to B/C | Kept as the **baseline to beat** on the sheet |

## 5. What is fixed by hand (the only hand-made inputs)

1. **Part vocabulary filter.** This is a rule over the LDraw catalogue, not a hand list. A part qualifies if:
   - its LDraw title starts with Plate, Tile or Wing. LDraw titles flat wedge plates "Wing" (for example 41769a, 24299), and wedge and curved tiles are "Tile … Corner/Round/Wedge". Thicker wings drop out on the height test;
   - it has single plate height (8 LDU) with a flat top and bottom;
   - it is no larger than 8×8 studs;
   - it is not printed or stickered;
   - it is used in at least 20 BrickNet/OMR models, so it is a real, available part;
   - it exists in `public/ldraw` with stud positions we can read.

   Each part's top-view footprint polygon and its stud/antistud positions are **computed from the geometry**. Mirror twins are found automatically. Expected vocabulary: about 30–60 parts.
2. **The grid:** whole studs and 4 rotations.
3. **The geometry score** (§6), with weights frozen before the test (§8).

Nothing else is hand-made: there is no shape → part table, no corner rules, no templates.

## 6. The score (the AI's reward)

Measured on the top-view silhouette of the visible build against the glyph, at 8 px per stud:

- **Fit:** intersection-over-union of the build's silhouette and the glyph.
- **Outline distance:** the mean two-sided distance between the build outline and the glyph outline, in LDU.
- **Smoothness:** the agreement of outline direction (tangent) between the build and the glyph, sampled along the glyph outline. This is the term that punishes staircases. A stepped edge on a curve has tangents at 0° and 90° where the glyph turns smoothly.
- **Overhang:** build area outside the glyph, counted for both layers so the base can't poke out.
- **Gaps:** glyph area not covered by the top layer (exposed studs or holes).
- **Holding:** a small bonus for top pieces held by 2+ studs over 1 stud.
- **Pieces:** a small cost per piece, so large pieces are preferred and confetti is discouraged.

Illegal builds (§3) score as failures; they are not partially credited.

## 7. The learning loop

- **Targets for practice:**
  - Glyphs from the training fonts: capitals, lowercase and digits from macOS system fonts, roughly 250 files. There is a **font-level split**: 10 test fonts are never seen in training, including at least 3 serif and 3 sans.
  - **Random smooth blobs**, closed Bézier shapes with random holes, so the AI learns curves rather than memorising letters.
  - Sizes: random 10–24 studs tall.
- **Network:** a small fully convolutional policy/value network running on the M1 Pro GPU (MPS, torch 2.15 is already in `python/.venv`).
  - Input: the glyph's signed-distance raster, the current build raster per layer (occupancy, exposed studs), and which layer is being placed.
  - Output: logits per (part × rotation) channel at each grid cell, i.e. "put this part, turned this way, here", plus a value estimating the final score.
- **Episode:** place the top layer piece by piece, then the base layer, then score.
- **Search:** a guided search (MCTS or beam with the network's priors and value) with a small budget per move.
- **Learning:** the best builds found become training targets: the policy imitates their moves, and the value learns their final scores. Repeat.
- **Iteration 0:** the network is untrained, so the first search runs with uniform priors.
- **Compute budget:** overnight cycles on the M1 Pro. Each cycle is one round of searching a batch of targets plus training. Keep total data on disk under 5 GB (23 GB free).
- **Progress tracked per cycle:**
  - mean score on a fixed validation set of held-out training-font glyphs and blobs;
  - the share of moves where the **network alone (no search)** matches the searched move. This shows it is learning, not just searching.
  - a small contact sheet saved each cycle.

## 8. The test and its pass bar (set now, before any result)

### Calibration of the score (before the test, about half a day of the owner's time)

1. The optimiser builds 30 training-font glyphs at a few score settings, plus 10 stepped fills, for 40 builds in all.
2. The owner marks each build "good sign letter" or not on a blind sheet.
3. The weights are chosen so the score ranks the marked-good builds above the rest: at least 85% of good/bad pairs in the right order, **counted among the 30 optimiser builds alone**. The stepped fills are reported separately, since they are easy pairs.
   - The starting weights are each term normalised to the same spread over random legal builds.
   - The 30 optimiser builds span a range of weight settings and search budgets, so their quality genuinely varies.
4. The weights are then **frozen**.
5. If no weights reach 85%, the score is missing something: stop and fix the score before training.

### The test sheet

- 52 targets: A–Z in 2 held-out fonts, one serif and one sans, at 16 studs tall.
- **Choosing the fonts (my call, done before any training):**
  1. Take the 10 held-out fonts and keep only those whose thinnest stroke across A–Z is at least 1.5 studs at 16 studs tall. Hairline serifs such as Didot or Bodoni can't be built on a whole-stud grid.
  2. Draw one serif and one sans with seed 20261210.
  3. The next serif and sans drawn are kept as **reserve fonts** for a retest.
  4. The fonts are named in the run log before cycle 0.
- Three blind, shuffled columns per target, rendered the same way (top view plus a low 3/4 view, using the E0 renderer `bmshot`):
  - **AI:** the network plus a small search, at 1/10 of the optimiser's compute. Compute is **wall-clock time on the same M1 Pro, building only; training time is not counted**. The AI gets at most 1 minute per letter and the optimiser 10 minutes, so about 9 hours for the sheet;
  - **Optimiser:** approach 3, the same score, a large search, no network;
  - **Stepped:** the plain rectangular plates and tiles that best cover the glyph on the grid (the blocky control).
- The owner marks every build yes or no for "smooth, reads as the letter, looks like a real LEGO sign".

### Pass (all must hold)

- At least **40 of the 52** AI builds are marked yes.
- AI builds are marked yes **at least as often** as the optimiser's.
- Stepped builds are marked yes **no more than 5 of 52** times. This proves the bar actually measures smoothness.
- 100% of AI builds are legal (§3) with no exposed studs.
- Lowercase is not judged.

### Kill and study

- Fewer than **26 of 52** stops Stage A. Then study whether the cause is the score, the vocabulary or the learning, and report.
- Between 26 and 39, one round of study and one retest is allowed; the bar stays the same.
  - The study may retrain the AI, change the search, or change the parts list (by changing the filter rule, never by hand-picking parts).
  - The score weights stay frozen. They may change only through a fresh calibration on newly made training-font builds, with a new owner-marked sheet.
  - The retest uses the 2 **reserve fonts**, so it stays blind.

## 9. Stage B outline (its own spec after A passes)

- Standing letters, 2–4 studs thick, facing the viewer.
- My proposed path:
  - Reuse A's learned layer builder on the letter's **front face**, built sideways (studs pointing at the viewer) and mounted on brackets.
  - Learn the thickness and side surfaces with curved slopes, arches and macaroni bricks turned sideways.
  - Add a stand.
- New parts and a side-surface term in the score are needed.
- Its pass bar is set in its own spec before any result.

## 10. Constraints

- **No reuse of the old AI code:** `python/lab`, `python/shape`, `src/generate`, `src/ai`, `gen/car8`, `python/brickgen`.
- **Plain tools are fine:** the LDraw library, `python/brickfit/ldraw.py`, `bmshot` and the E0 sheet code.
- **New code** goes in `python/brickfit/letters/` with its own tests. Outputs go to `BrickMotion-Data/brickfit/letters/`.
- **Fonts:** macOS system fonts, internal research use only. Reading outlines needs `fontTools`, which must be added to `python/.venv`.
- **Hardware:** M1 Pro, 16 GB, MPS. A test build (AI column) must take under 1 minute per letter.

## 11. Calls made by the designer (owner please check)

1. Stage A uses **two layers** (a tile top over a plate base) on **whole-stud positions**, with no jumpers and no sideways pieces.
2. The test uses **capitals at 16 studs tall** in **2 held-out fonts** (serif + sans), for 52 letters.
3. The pass numbers (40/52 AI, AI ≥ optimiser, stepped ≤ 5/52, kill < 26) and the score check (85% pair agreement) are set now.
4. **Random blobs** are in the training mix, so it learns curves, not letters.
5. The AI column gets **1/10 of the optimiser's compute**, so a win shows learning, not just a longer search.
6. **Colour** is single-colour (one top colour, one base colour) for Stage A.
7. **Test fonts** are drawn at random before training from held-out fonts whose strokes are at least 1.5 studs wide; 2 reserve fonts are kept for a retest.
8. **Calibration** must reach 85% among the optimiser builds alone; the stepped fills don't count toward it.
9. **Compute** is building wall-clock (1 min AI vs 10 min optimiser per letter); training time is not counted.
10. **Retest rules:** the study may retrain and change the search or the filter rule; the weights change only via a fresh calibration; the retest uses the reserve fonts.
11. The parts filter includes LDraw's **"Wing"-titled flat wedge plates**.

## 12. Left to the builder

- The network architecture and size, the search type (MCTS vs guided beam) and its budget.
- How the optimiser baseline searches (annealing, beam or integer programming), as long as it uses the frozen score and gets 10× the AI's compute.
- Whether a pre-pass supplies the base layer, or the network places it, as long as the base isn't hand-ruled per shape.
- The cycle schedule, batch sizes and the stopping point for training.
- The data structures and the raster resolution, at no less than 8 px per stud for scoring.
