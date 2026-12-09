# Brick AI, fresh start: the surface-fit + sub-assembly hypothesis

Date: 2026-12-09 · Status: draft, awaiting owner approval · Phase: groundwork and proof only (no model training)

## 1. Why this exists

Every brick AI we have built has failed the same way: the output is blocky, toy-like or unrecognisable. The owner wants to start from zero with a new hypothesis. The first goal is **small models that look like real builds** (tens of pieces, many different purposeful parts, no 1x1 or plate stacking). They want the hypothesis **proven before anything is built**.

### What failed, and the root cause of each

| Attempt | What it did | Result | Root cause |
|---|---|---|---|
| Shape models v1/v2 + brickify (`python/shape`, `src/generate`) | Text → voxel shape → fill the volume with bricks | Recognisable blobs that look blocky | It filled the **volume** with rectangular cells, so every slope became a staircase |
| Countach packer, car8 engine (`python/brickgen`, `gen/car8`) | Hand recipes, about 20 part types | "Childish", holes | Too few parts, no knowledge of how builders make features |
| Brick Lab (`python/lab`), a copy of BrickNet's method | Caption → next part over connector joints, CLIP-guided search | 6/20 vehicles recognisable | Words don't say **where** anything goes, and CLIP could be gamed |

Reference builds of real MOCs look different: about 80 different parts per car, 24–32% of pieces sideways or upside down, and features made by small recurring groups of parts (a headlight is a 1x1 round plate on a bracket, not a yellow brick).

## 2. The hypothesis

> **A small model looks like a real build when (1) its visible surface is made of parts and sub-assemblies whose outer faces match the target surface, and (2) its distinctive features are made by sub-assemblies that real builders use. The inside is only a hidden core that holds the surface up.**

Two claims, each testable without training anything:

- **H-surface:** choose parts by how well their *outer faces* fit the target surface, in any of the 24 orientations (slope on slope, curve on curve, tile on flat), and never by filling grid cells.
- **H-subassembly:** the unit of building is the **unit**: a single part or a mined sub-assembly of 2–8 rigidly joined parts. Real small models are mostly made of a few thousand recurring units, and those units carry the "real build" look and the details a low-poly shape can't show (lights, grilles, wheels, cockpits).

**What is new compared with everything before:**
- the target is a **surface**, not a volume or a caption;
- the unit is a **sub-assembly learned from real builds**, not a hand recipe and not a single brick;
- **fit is measured on geometry**, not by CLIP.

## 3. Input and success (owner's answer, 2026-12-09)

- **Input:** a low-poly model, or an image. For this phase the input is a **low-poly mesh with coloured faces**. Image → mesh is a later phase.
- **Success:** a blind contact sheet that mixes real models, our builds and baselines, judged by the owner's eye. CLIP and other learned scorers are never used to choose results; at most they are reported.

## 4. Goals, non-goals, anti-goals

**Goals (this phase):** prove or kill the hypothesis with the four experiments below, each with a pass number set in advance.

**Non-goals:**
- training a neural network;
- text prompts or captions;
- image input;
- UI in the app;
- large models (over ~120 pieces).

**Anti-goals (a failure even if the numbers pass):**
- staircase or voxel look;
- 1x1 or plate confetti;
- holes visible from any angle;
- builds that copy a training model (remix in disguise);
- numbers that pass while the sheet looks wrong.

## 5. Constraints

- **No reuse of the old AI code:** `python/lab`, `python/shape`, `src/generate`, `src/ai`, `gen/car8`, `python/brickgen`. Plain tools may be reused: the LDraw part library, `python/bricknet/decode.py` (reading BrickNet graphs and their true joints), and an offline renderer for contact sheets.
- **Hardware:** M1 Pro, 16 GB, about 25 GB free disk. Search must run on CPU in minutes per model.
- **Data:**
  - BrickNet sft: 67k models with real joint graphs, median 17 pieces, and many of them are fragments rather than whole objects.
  - OMR: 1,471 sets, CC BY, keep attribution.
  - Downloaded MOCs are **internal only** (owner decision 2026-12-06).
  - BrickNet's licence for shipping is unknown, so it is used for research only.
- **New code lives in `python/brickfit/`** (my call), with its own tests. Outputs go to `BrickMotion-Data/brickfit/`.

## 6. Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| A. Surface fit with single parts | No training needed and directly fixes the "fill the volume" cause, but has no notion of features or builder habits | Kept as the geometric half |
| B. Mined sub-assemblies alone | Captures builder knowledge, but has no way to aim at a target shape | Kept as the vocabulary half |
| C. Learn shape → parts from auto-made pairs | Pairs are free (any real model → its low-poly), but this is learning before we know the representation can work | **Later phase**, only if this one passes |
| D. Run BrickNet's released 0.6B model | Cheap, but caption-conditioned, and Brick Lab was its near twin and failed | Baseline column on the sheet only, if it is easy to run |

**Owner's pick (2026-12-09):** A revised to include sub-assemblies (A + B). This document is that design.

## 7. Key definitions

- **Unit:** a single part or a sub-assembly, plus four things:
  - its rigid internal poses;
  - its **external connectors** (the free connectors on its outside);
  - its **surface signature**: the outer faces that are visible once it is mounted, each with area, normal and curvature class (flat, slope angle, curved, round), in all 24 orientations;
  - a **role tag** where one is known (e.g. "light", "wheel", "glass"), from part categories and colours.
- **Target:** a low-poly triangle mesh with a colour per face. Colour regions double as feature hints: transparent faces = glass, small bright regions at the front or back = lights, black discs = wheels.
- **Fit score:** for sampled points on the target surface,
  - the distance to the build's visible surface;
  - the **normal agreement** at the nearest build face, which penalises staircases;
  - the colour match;
  - **plus** a penalty for build surface poking outside the target;
  - **plus** a penalty for exposed holes.
- **Core:** hidden parts whose only job is connecting the units, with free choice of parts and colours.

## 8. The proof: five experiments, in order, each with a kill rule

All sheets are rendered the same way: six views, the same lighting and a neutral background. Column order is shuffled and the owner judges without labels.

### E0: data ceiling and the bar (about 1 day)
- **Steps:**
  - Render 40 random BrickNet sft models in size bands (10–20, 20–40, 40–80, 80–120 pieces) and 20 small OMR sets.
  - The owner marks each "meets my bar" or not, and "whole object" or "fragment".
- **Output:** the **good set**, meaning models in the band that pass; it becomes the held-out reconstruction targets and defines the size band.
- **Kill rule:** if fewer than 5 of 60 pass, the data can't teach this bar at this size, so we stop and pick a bigger band or another source before going on.

### E1: sub-assembly vocabulary (2–3 days)
*Amended 2026-12-09, before any E1 result. The first version's coverage passed trivially: stacked plate pairs alone would cover 60% of a voxel fill.*

- **Mining:**
  - Source: BrickNet sft only, using its **true joint graphs**. OMR has no joint graph, so it is not mined.
  - Excluded: the 41 E0 good-set models (`good_set.json`); exact duplicate builds, counted once; and any row of 8+ parts whose part multiset is at least 80% contained in a held-out model, or contains one.
  - What is mined: connected subgraphs of 2–8 parts, made canonical by part + relative pose, with colour ignored.
    - Symmetric parts are folded: a part turned by one of its own symmetries is the same move.
    - Pairs joined only by hinge or ball joints are not edges.
  - Kept: units that occur in at least 20 different models.
- **Vocabulary order:** units ranked by support × size. "Top N" means the first N.
- **Measure:** each good-set model is tiled with **non-overlapping** unit instances found by pose matching. Larger units go first, then higher support.
  - **Coverage** is the share of the model's parts inside tiles of **3 or more parts**.
  - Also reported: the curves for tiles of 2+, 3+ and 4+ parts, at vocabulary sizes of 500, 1,000, 2,000 and 5,000, and the share of coverage from stock assemblies (minifig, wheel + tyre) and from basic-only units (made only of plain bricks and plates).
  - A contact sheet of the top 100 units of 3+ parts for the owner: do they read as builder "moves"?
- **Pass:** coverage (3+ tiles, top 2,000) of at least 60%, **and** the owner agrees that most of the top 100 look like purposeful moves.
- **Kill rule:** coverage under 35%.
- **Matcher check, before reporting:** on BrickNet mining models, the pose matcher must find the same instances the graph miner counted.

### E2: is the fit score meaningful? (2 days)
- **Steps:**
  - For every good-set model, make its low-poly target:
    - voxelise at half-stud resolution;
    - smooth, run marching cubes, then decimate to 200–400 triangles;
    - take face colours from the nearest part's colour.
  - Then score the **real model** against its own target, and score **brickify-style fills** of the same target. A plain volume fill is written fresh in brickfit, not reused.
- **Pass:**
  - real models score clearly better than fills on at least 90% of targets;
  - the score's ranking agrees with the owner's E0 marks on at least 75% of pairs.
- **Kill rule:** if the score can't separate real from blocky, it gets redesigned before E3. Searching with a bad score would only repeat the CLIP mistake.
- **Leak guard:** decimation must be coarse enough that the target no longer shows individual part edges. To check, compare the target with a fill: there should be no stud bumps and no plate lines.

### E3: self-reconstruction, the main proof (about 1 week)
- **Search:** given only the target mesh, a search builds the model.
  - **Stage 1, features:** place role-tagged units at feature-hint regions (wheels, glass, lights).
  - **Stage 2, surface cover:** greedy-then-refine (beam search plus local swaps) of units that maximise the fit score. Every unit must join an existing connector, nothing may overlap, and the build must stay one connected piece.
  - **Stage 3, core:** fill in hidden parts until every unit is held.
- **Sheet:** 30 good-set targets in shuffled columns:
  - the original;
  - our rebuild;
  - the volume fill;
  - the **nearest training model**, found by part-set and shape distance;
  - optionally BrickNet-0.6B from the target's caption.
- **Pass:**
  - **at least 20 of 30** rebuilds are marked "looks like a real build" and are recognisable as the target without labels;
  - none of those 20 shares more than 50% of its parts and poses with a single training model (the memorisation check);
  - median distinct parts per rebuild is at least 60% of the original's, so there is no confetti.
- **Kill rule:** fewer than 12 of 30 rejects the hypothesis. Between 12 and 19, the failures are studied (score, vocabulary or search?) and E3 is repeated once.

### E4: novel targets (2–3 days, only after E3 passes)
- **Targets:** 10 low-poly meshes **not** made from LEGO models, for example car, duck, plane, house, boat. They are supplied by the owner, or downloaded as CC0 with the owner's OK.
- **Pass:** at least 6 of 10 are recognisable and look like real builds on the blind sheet.
- **If it passes:** that is the go signal for the learning phase (approach C) and for image → mesh input.

## 9. What success at the end of this phase looks like

A short report with the five sheets and their numbers, and one sentence: **"the hypothesis holds"** or **"it fails at E_n because ___"**. A failure is a valid result. It is not tuned away.

## 10. Calls made by the designer (owner please check)

1. The input for the proof is a **coloured low-poly mesh**; image input waits.
2. **Feature hints come from face colours**, so no labelling tool is needed. If the owner's real low-poly models carry no meaningful colours, E4 needs another hint source.
3. **Sub-assemblies are colour-blind and rigid only**: 2–8 parts, occurring in at least 20 models. Hinged or Technic mechanisms are out of scope.
4. **BrickNet's own joint graph** is the connection truth for mining. The search uses our connector data, which is checked on E3 originals first; if it can't re-join the good set, that is fixed before E3.
5. **Pass numbers** (5/60, 60%, 90%/75%, 20/30, 6/10) are set now, before any results.
6. The code lives in `python/brickfit/` and outputs in `BrickMotion-Data/brickfit/`. Nothing goes into the app in this phase.

## 11. Left to the builder

- The fit-score weights, tuned on E2 only and frozen before E3.
- The beam width and the search budget, kept under 10 min per model on CPU.
- The renderer used for sheets, as long as all columns use the same one.
- The data structures for units and surface signatures.
- Mining cost control: connected-subgraph enumeration explodes on 100-piece models; cap growth per seed part and dedupe by canonical key as you go (must finish overnight on the M1 Pro).
