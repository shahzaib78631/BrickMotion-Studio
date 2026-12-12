# Brief: LEGO instruction booklet → 3D model (state as of 2026-12-11)

You are being asked to review this project and propose next steps. Please read it all before answering. The numbers are measured results, not targets.

## 1. Goal

**Input:** an official LEGO instruction booklet, as a PDF.

**Output:** an LDraw MPD file that rebuilds the model step by step: every part with its ID, colour and exact 3D pose, in the booklet's step order.

Everything comes from the booklet alone. The answer key is used only for scoring.

## 2. What exists publicly (checked 2026-12-11)

No published system has been evaluated on real LEGO booklets.

| Work | What it does | Relevance |
|---|---|---|
| MEPNet (ECCV 2022, github Relento/lego_release) | Manual image + current shape → new-part 2D keypoints/masks → 3D pose | Synthetic manuals only, 72 brick types. We have its checkpoint and eval data. |
| Brick-Composer (arXiv 2606.05445) | Qwen3-VL-8B fine-tuned to write poses as text tokens | Clean 6-view simulator renders, not booklets. 68% part selection, **14% fully correct steps**. |
| JARVIS (arXiv 2610.27618) | Off-the-shelf LLM agents write robot code from manuals | No pose model and no training. |
| LEGO Co-builder (arXiv 2507.05515) | VLM answers questions about assembly state | Produces no 3D output. |

Our conclusion: copying the "fine-tune a VLM to output poses" approach would currently score below our own solver.

## 3. Data we have

- **167 real booklets paired with answer keys.** Each pairs an official PDF with the matching LDraw OMR model, aligned by step groups (`audit.json`). Of these:
  - 85 are usable after alignment.
  - Each set is in a train, validation or test split, and contaminated sets are excluded.
  - About 43 train booklets give clean per-part training groups.
- **Benchmark booklets**, never trained on: 40353, 41605, 40271, 41488 (mostly BrickHeadz), plus 40904 (Gingerbread Lantern) for free runs.
- **1,471 LDraw OMR set models** with LEGO's own step order, which we use for synthetic data.
- **BrickNet**: 67k models plus a typed connector catalogue (14.6k parts).
- **MEPNet** eval data and checkpoint.
- **Hardware:**
  - Apple M1 Pro with 16 GB RAM (PyTorch on MPS).
  - Kaggle T4 for larger training runs.
  - Data lives on an external 238 GB drive.

## 4. How the solver works today (`python/booklet_mpd`)

It is a classical inverse-graphics pipeline: candidate generation, then render-and-compare scoring, then search. It is not end-to-end learned.

1. **Extract** (`instructions_pdf/extract.py`). This parses the vector PDF:
   - step numbers (by font size), callout boxes, "Nx" counts;
   - sub-build panels, continuation pages and the main step picture.
2. **Read the parts** (`solver/parts.py`). Each callout part picture is matched to the printed parts list at the back (shape mask plus colour), with count constraints. Element IDs become LDraw part and colour via cached Rebrickable inventories.
   - Accuracy: 93.0% train and 87.0% validation recall; 99.7% on Sagrada book 1.
3. **Register the camera** (`solver/register.py`). The model built so far is rendered as colour labels and slid over the picture's colour classes. This search covers scale (booklet scale prior 0.815 pt/LDU), yaw, pitch and pixel offset.
4. **Generate candidates** (`solver/candidates.py`). Every pose where a new part can connect to the model:
   - studs, anti-studs and tubes come from the BrickNet connectors;
   - Technic pins and axles come from LDCad snaps;
   - collisions are checked with an exact mesh oracle (`collide.py`).
   - The true pose is among the candidates for 89.6% of parts.
5. **Score and place** (`solver/place.py`). Each candidate is rendered into the scene. Its score (the "gain") is:
   - colour evidence: changed pixels that match the part's colour, minus pixels it steals from parts already explained or draws off the picture;
   - plus edge evidence: LDraw edge lines compared with the picture's ink.
   - Candidates are also tried floating along their approach axis, because booklets sometimes draw new parts above their spot.
   - A step's parts are placed together by beam search with deduplication.
   - A completed-model scorer (`scorer.py`, colour in CIELAB plus two-way edge matching) reranks the top beam states.
6. **Sub-builds** (`solver/subbuild.py`). Each panel is solved as its own small model, then attached as one unit.
7. **Confidence** (`solver/confidence.py`). A logistic combiner flags uncertain parts. The MPD is marked INCOMPLETE from the first step the solver gives up on.
8. **Experimental extras**, not the core path: `exact_place.py`, `global_opt.py`, a structural prior net and DINOv2 vision priors. Their benefit is unproven.

## 5. Current results

**Teacher-forced** (the true model before each step and the true new part IDs are given). Score is parts placed exactly, on the four benchmark sets:

| Set | Correct |
|---|---|
| 40353 | 103/123 |
| 41605 | 61/89 |
| 40271 | 43/79 |
| 41488 | 60/77 |
| **Total** | **267/368 (72.6%)** |

The hand-made gain alone picks the true pose first for 54% of parts across all real booklets, and 71.6% on the four benchmark sets.

**Free run on 40904** (61 min, 24 steps):
- Parts reading: 121/126 correct.
- Steps 1–6 match the booklet. Step 7 is the first wrong one: a white-on-white stack was placed as scattered parts.
- The final model is a jumble.
- We confirmed the true stack was among the candidates. The scorer ranked it below the scattered layout (silhouette IoU 0.937 vs 0.938), so this is a scoring problem, not a search problem.

## 6. Known failure modes

- **Same-colour stacks** (white on white, black on black): the silhouette barely changes, and edge ink is the only evidence.
- **Errors compound in free runs**: one wrong step corrupts every later registration.
- **Hard drawings**: sub-models drawn alone with no base, exploded drawings with arrows, hidden faces, depth ambiguity along the view ray.
- **Missing poses**: half-pin 4274 is off the 10-LDU slide grid; unconnected flush plates have no candidate.
- **Speed**: about 1–5 minutes per step.

## 7. Learned components already tried, all trained on about 32–43 real booklets

| Model | Result |
|---|---|
| `comparator.pt`: small CNN, picture crop + candidate render (7×64×64), softmax over a part's candidates | Not adopted |
| Layout comparator v2 (whole-step NPR render) | Blend weight auto-chosen as 0.0: no gain over the hand scorer on dev |
| DINOv2 spatial render-and-compare head | Not adopted |
| `partsnet` learned part matcher | +8 of 4,893 parts; switched off |
| CoordNet: camera flow net on about 10k synthetic OMR steps | Good on synthetic. Fails on real BrickHeadz pages (style gap: under 1% of pages confident), so a line-fit camera replaced it. Its new-part placement head was unusable on real pages. |

## 8. Experiment running now (2026-12-11)

**Hypothesis:** the learned scorers failed for lack of data, not lack of architecture. Synthetic booklet-style steps can supply hundreds of thousands of training groups.

**Generator** (`scripts/synth_comparator.py`). It draws random OMR build steps, with every booklet set excluded:
- booklet scale (about 1.1 px/LDU, about 130×200 px pictures), booklet palette and saturated colours;
- pale-blue or white paper, thin lines, JPEG compression;
- the camera chosen to show the new parts.

Each step then goes through exactly the real pipeline: registration, candidates, gain, patches.

**Validity check.** We re-drew real booklet steps with our renderer and compared the hand scorer's top-1 on both:

| Renderer state | 40273 (real: 0.79) | 40335 (real: 0.57) |
|---|---|---|
| Before fixes | 0.45 | 0.39 |
| After palette, saturation and camera fixes | 0.56–0.59 | 0.45–0.56 |

A style gap remains on 40273. Real pictures also show exploded parts with arrows, which our renders don't.

**Three arms**, all scored on the four held-out benchmark booklets (348 parts, ±3 points of noise). Each is scored standalone and blended with the gain, with the blend weight chosen on real validation booklets:
- **A:** synthetic data only.
- **B:** real train booklets only.
- **C:** synthetic pretraining, then real fine-tuning.

If C beats B, we scale up synthetic data. The final bar is the full teacher-forced benchmark above 267/368, then free-run 40904.

## 9. What we want from you

1. Is a learned candidate reranker the right lever, given that the true pose is in the candidate set 89.6% of the time?
2. How would you close the synthetic-to-booklet style gap? Options include domain randomisation, CycleGAN-style translation, and features that ignore style (edges or depth only).
3. How should we handle error compounding in free runs? Options include global consistency across steps and checking against later pictures.
4. Would a VLM fine-tune (Brick-Composer recipe on Kaggle T4, e.g. Qwen3-VL-2B/4B LoRA) add anything as a reranker, rather than as a pose generator?
5. Is there any work we missed that has been evaluated on real official booklets?

Constraints:
- The answer key may only be used for training and scoring, never at inference.
- No scraping of forum or Eurobricks content.
- Compute is limited to one M1 Pro plus Kaggle T4.
