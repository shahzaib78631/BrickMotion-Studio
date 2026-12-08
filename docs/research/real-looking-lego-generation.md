# What Makes Generated LEGO Read as Real (Not Blocky)

Research notes for the BrickMotion BrickGen rebuild work. The short version: the current
generator fills the blueprint volume with a **structural lattice and no skin**. Every source
below agrees that realistic brick builds are a **stable core plus a closed, tiled exterior
shell**, and that surface closure — not voxel coverage — is what separates a model from a blob.

## Literature

### BrickGPT — Generating Physically Stable and Buildable Brick Structures from Text (ICCV 2025 Best Paper)
Pun, Deng, Liu, Ramanan, Liu, Zhu. [arXiv:2505.05469](https://arxiv.org/abs/2505.05469)

- Autoregressive LLM that predicts the **next brick** as a token, trained on **StableText2Brick**:
  47,000+ physically stable structures over 28,000 unique 3D objects, with captions.
- Key inference mechanism: an **efficient validity check + physics-aware rollback**. Infeasible
  token predictions are pruned using physics laws and assembly constraints *during* decoding,
  not fixed afterwards.
- Adds a **text-based brick texturing** pass for colour/texture, separate from structure.
- Produces designs that humans and robot arms can actually assemble.

Takeaways for us: our reference-conditioned model has the right shape (autoregressive bricks +
stability rollback), but the data scale is ~150× smaller and there is no separate texturing/skin
stage. BrickGPT's own results imply that stability rollback alone is not what makes a model look
good — the **stable, surface-rich training distribution** is.

### StableLego — Stability Analysis of Block Stacking Assembly
[arXiv:2402.10711](https://arxiv.org/abs/2402.10711)

- Models the knob/cavity friction fit and analyses stability of block stacks.
- Uses centre-of-mass and support-hull/margin reasoning to decide whether an assembly stands.

Takeaway: our native `stability.cpp` margin/tipping check is the right primitive; it should be a
**sampling term** (as implemented) and, more importantly, a property of the training data.

### SM-GA — Split-and-Merge Genetic Algorithm for LEGO brick sculpture
[IEEE 8419684](https://ieeexplore.ieee.org/document/8419684)

- Converts a voxel model into a brick layout with **minimal brick count**, always maintaining
  **stability and connectivity** between layouts.

Takeaway: larger bricks/plates are the natural output of a stable, low-part-count solution.
Prioritising larger elements is a stated design goal, not an accident.

### The LEGO Construction Problem (DTU)
[PhD thesis](https://backend.orbit.dtu.dk/ws/portalfiles/portal/236623063/PhD_Thesis_Torkil_Kollsker.pdf)

- Jointly decides brick placement and force distribution; the two are mutually dependent.
- Constructive heuristics and MILP for structural integrity.

Takeaway: placement scoring should include a structural/force term, not only geometric fit.

### Automated Conversion of 3D Mesh Car Models into LEGO Brick Sets (WSCG 2025)
[paper](http://wscg.zcu.cz/WSCG2025/papers/D03.pdf)

- Voxelisation + heuristic component mapping + optimisation for connectivity and key features.
- **Prioritises larger LEGO elements** to improve stability and reduce part count.

Takeaway: for cars specifically, the successful classical pipeline also favours large elements and
feature preservation over per-voxel filler.

### Image2Lego / ColouredVoxels2Lego
[arXiv:2108.08477](https://arxiv.org/pdf/2108.08477)

- Voxels → 1×1 bricks → iterative merging into larger bricks.

Takeaway: a **second merge/skin pass** is the standard way to turn a voxel fill into something
that looks built by a human.

### Seamless SNOT — LEGO Techniques for Smooth Surfaces
[BrickNerd](https://bricknerd.com/home/seamless-snot-lego-techniques-for-smooth-surfaces-5-20-24)

- Smooth MOCs avoid exposed studs by covering surfaces with tiles and slopes.
- Techniques: seamless SNOT, half-plate offsets, hiding structure behind a tiled skin.

Takeaway: "blocky" is literally *uncovered studs and exposed seams*. A surface-closure objective
and a skin pass are the direct fixes.

## What actually separates a real build from a blocky one

1. **Shell + core, not a lattice.** A load-bearing core (bricks/plates, staggered) plus a
   separate smooth skin (tiles/slopes) on every exposed face.
2. **Surface closure.** No bare studs on the visible shell; edges chamfered with curved/cheese
   slopes; every exterior cell is either a tile or a slope.
3. **Bond/stagger.** Seams are offset (running bond), not continuous one-stud ridges. Real builds
   break long seams with plates in alternating directions.
4. **Sculpted vocabulary in quantity.** A small set of tiles, curved slopes, wedge plates and SNOT
   brackets used repeatedly — not 1×1 filler. Our rebuild uses 28 distinct parts; the human
   reference uses 68.
5. **Silhouette/proportion.** A closed, tapered volume with fender crowns, a low roof and a long
   hood. A voxel blueprint captures occupancy but not surface continuity.
6. **Physics.** Centre of mass inside the support hull; the build must stand and be buildable.
7. **Data.** Human, physically stable, surface-rich examples at scale. BrickGPT's 47k stable
   structures vs our 298 MOCs is the gap that matters most.

## What this means for BrickMotion

### Immediate (implemented)
- Part-size prior at sampling (`--size-prior`): 1×1 filler 78 → 21 parts in the LS400 rebuild.
- Learned semantic-zone part vocabulary (`brickgen.zone_prior`, `--zone-prior`): per-zone part
  distributions mined from 342 human cars (headlights → `98138`/`6141`, flanks → `85984`/`15068`,
  wings → `15712`/`48336`).
- Surface-closure term (`--surface`): sculpted parts are rewarded on blueprint surface voxels and
  penalised inside.
- Stability-aware decoding (`--stability`): single-stud cantilevers and overhangs are penalised,
  with a periodic native `unsupported` rollback.
- Reference-conditioned length + grounding + hard stand trim.

Measured effect on the LS400 rebuild: distinct parts 33 → 28, blueprint IoU 0.603 → 0.636,
stability margin −226 → −180, but coverage 0.799 → 0.712. It is still a chassis: the terms
re-rank placements, they do not create a skin.

### Next: the two changes the literature says matter

**A. Shell-first two-stage generation.**
1. Generate the **structural core** with stability constraints (current model, size prior).
2. Run a **skin pass** over the core's exposed faces: enumerate boundary faces, place tiles /
   slopes / curved slopes from the sculpted vocabulary, enforcing seam stagger and closure.
   This is the Image2Lego/SM-GA merge pass applied to our native connector solver.

**B. A large, stable, surface-rich car dataset (distillation flywheel).**
Use the native builder + skin pass to synthesise **10k+ verified 8-wide cars**, caption them, and
fine-tune BrickGen. This mirrors StableText2Brick (47k) at car scale and directly fixes the
298-example data ceiling. The certified `moc_architect`/`vehicle_builder` output already gives us
the generator for this dataset.

**C. Bond/stagger scoring.**
Penalise candidates that extend a straight seam; reward half-stud offsets and alternating
orientation. This is the difference between a lattice and masonry.

**D. Evaluation beyond IoU.**
Track surface-closure ratio (fraction of exposed studs covered), seam-stagger index, distinct
part count, part-size distribution and stability margin — not just blueprint coverage.

### Longer term
- Physics/force-aware placement (DTU) instead of a margin heuristic.
- A dedicated texturing/skin head (BrickGPT) trained separately from structure.
- Retrieval of human subassemblies by zone (our motif atlas) as a skin vocabulary source.

## Learned graft and repair (current work)

Hand-written seam rules are not the goal. The learned version is being built as a
candidate-ranking policy over native-legal placements:

- `python/car8/seam_dataset.py` cuts human cars at planes, removes the parts bridging the
  cut, enumerates every native-legal candidate, and labels a candidate positive when adding
  it reconnects the halves with `overlaps=0`. Cross-car module pairs are mined the same way.
- `python/brickgen/seam_ranker.py` trains a small model (part + colour embeddings + pose/context
  features) to score graft candidates. On a 3-car pilot: 3,024 candidates, 84 positives,
  **validation AUC 0.997**.
- `python/car8/learned_graft.py` uses the ranker to greedily add candidates that reduce the
  native group count.

What the pilot exposed: **arbitrary cuts are the wrong seam**. Removing every cross-plane
part destroys internal structure (a cut LS400 leaves 26 groups, not 2), so no single
surface plate can reconnect it. The right training seams are the **Studio submodels** the
native loader already reports in `path`:

| Submodel (LS400 V3) | Parts |
| --- | --- |
| front bumper | 36 |
| trunk | 17 |
| roof | 17 |
| engine | 16 |
| rear seats | 13 |
| hood | 13 |
| wheel_complete | 12 |

These are natural, human-authored modules with small, learnable interfaces. The next model is a
**submodel graft/repair policy**:

1. **Mine module detachments.** For each of the 342 cars, detach each submodel, enumerate the
   rigid mount transforms for its interface parts on the remaining body, and label a transform
   positive when the whole module attaches with `overlaps=0` and the native group count drops.
2. **Train a conditional graph transformer** over the body parts + module parts + candidate
   transform, conditioned on the target palette/style. Output: a score and a discrete action
   (accept / remove conflicting body part / add connector plate / shift by one plate).
3. **Learn repair as a policy**, not a rule: the native verifier (overlaps, groups, stands,
   margin) is the reward; collect successful repair trajectories and fine-tune with DPO.
4. **Feature adoption**: condition on the donor module's palette and the target's, so recolouring
   and trim/non-trim role selection are learned preferences rather than fixed mappings.

This keeps every part human-authored, makes the interface search native-certified, and puts the
"intelligence" in the learned policy — exactly the graft-and-repair behaviour the system needs.

### First submodel graft pilot: front bumper

Built and trained end-to-end:

- `python/car8/bumper_dataset.py` — detaches the `front bumper` submodel from 120 MOCs, finds
  the part with the real cross-edges to the body, enumerates native mount poses on the body,
  rigidly moves the whole module to each pose, and labels a pose when the module attaches
  without adding overlaps or disconnected groups. Same-car and cross-car pairs.
  Result: **375 examples, 44 positives**.
- `python/brickgen/bumper_ranker.py` — part/colour embeddings + pose/context MLP.
  Result: **val AUC 0.931, accuracy 0.88**.
- `python/car8/learned_bumper_graft.py` — the model ranks native mount transforms for the
  donor's mount part; the native engine verifies the whole module.

Learned graft result (Volvo bumper → LS400 body):

| | before | after |
| --- | --- | --- |
| parts | 333 | 345 |
| overlaps | 2 | **2 (no new)** |
| groups | 2 | **2 (no new)** |
| stands | false | false (7 unsupported) |

So the model learned to *attach* a real human bumper with no new collisions or disconnections.
It did **not** learn a visually integrated fit: the bumper sits low/forward with an interface
gap, protruding end caps and a slightly mismatched tone. Connectivity is necessary but not
sufficient.

### What the bumper pilot says to train next

The reward must include **fit and style**, not only native validity:

1. **Fit reward.** Interface gap/penetration between the module and body bboxes, silhouette
   continuity across the seam, and vertical alignment of the module's top edge with the body's
   front edge. Add these as features and as a reward term.
2. **Repair head.** Predict a small discrete repair: add a connector plate, shift the module by
   one plate, or trim one body part. Train on the original human attachment as the positive and
   perturbed placements as negatives.
3. **Multi-mount consensus.** One mount part over-constrains the pose; use the top 3-4 mount
   parts and score the consensus transform.
4. **Style/model critic.** Rank with a learned palette/silhouette critic (or CLIP/CarCritic
   reward) and fine-tune with DPO on accepted grafts. This is where "adopt features without
   issues" becomes a learned preference instead of a colour-map rule.

Then scale the same recipe to hood, roof, trunk and wheel modules.

### Fit reward and repair head (added)

- The miner now also computes a geometric **fit score** per placement (interface gap, top-edge
  delta, width delta, front overhang, centre offset) and the **best one-plate/one-stud repair**
  among 9 shifts; both are stored as training targets.
- The ranker is multi-head: validity (BCE), fit (regression) and repair shift (9-way).
  Result: **valid AUC 0.971, fit MAE 0.032, shift accuracy 0.71**.
- Inference applies the predicted repair first, with the unshifted transform as a native-verified
  fallback.

Graft result is still not seamless: the bumper attaches (345 parts, no new overlaps/groups) but
sits low/forward with a visible gap. The diagnosis is not a ranking failure:

- The **best available native mount candidate has fit ≈ 0.00** for the Volvo bumper on the LS400
  body. The candidate poses themselves are wrong for this body, so no ranking or ±1-plate repair
  can fix it.
- The donor module's width/curvature differs from the target's front; the needed change is a
  **module adaptation** (trim/replace/add parts), not a rigid placement.

### Next: learned module adaptation

The repair head proves the local-edit idea; the action space must grow from "shift" to "edit":

1. **Adaptation actions**: remove a module part, replace it with a larger/smaller variant, add an
   end cap or connector plate, or stretch/shorten the module by one stud.
2. **Training pairs**: donor module + target body; label an edit sequence when the adapted module
   attaches with native validity **and** improves the fit score. The native verifier plus the
   measured fit are the reward; the model learns which edits generalise.
3. **Policy, not ranking**: train an autoregressive edit policy over the module's parts
   (graph transformer conditioned on the target interface + palette), then fine-tune with DPO on
   accepted adaptations.
4. **Style critic**: add a silhouette/palette critic so "adopt features" includes looking native,
   not just fitting.

This is the step that turns a donor bumper into a bumper *for this car* instead of a bumper
bolted onto it.

## Sources

- [BrickGPT — Generating Physically Stable and Buildable Brick Structures from Text](https://arxiv.org/abs/2505.05469)
- [StableLego — Stability Analysis of Block Stacking Assembly](https://arxiv.org/abs/2402.10711)
- [Split-and-Merge-Based Genetic Algorithm (SM-GA) for LEGO Brick Layout](https://ieeexplore.ieee.org/document/8419684)
- [Mathematical Models and Algorithms for Optimisation of the LEGO Construction Problem (DTU)](https://backend.orbit.dtu.dk/ws/portalfiles/portal/236623063/PhD_Thesis_Torkil_Kollsker.pdf)
- [Automated Conversion of 3D Mesh Car Models into LEGO Brick Sets (WSCG 2025)](http://wscg.zcu.cz/WSCG2025/papers/D03.pdf)
- [Image2Lego: Customized LEGO Set Generation from Images](https://arxiv.org/pdf/2108.08477)
- [Seamless SNOT: LEGO Techniques for Smooth Surfaces (BrickNerd)](https://bricknerd.com/home/seamless-snot-lego-techniques-for-smooth-surfaces-5-20-24)
- [StableText2Brick dataset (Hugging Face)](https://huggingface.co/datasets/AvaLovelace/StableText2Brick)
