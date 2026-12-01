# V11 / CHORUS — Light Transport Is Low-Rank (In Any Scene)

**A hypothesis that removes the crutch both earlier proposals leaned on. CANDELA assumed a canonical scene (bricks, quantized materials, four fixed lights). CHRONOS assumed a known trajectory. CHORUS assumes neither — it assumes only a property that holds for *all* light transport: the operator is numerically low-rank. Discover it on the fly, and one sample informs the whole frame.**

Status: hypothesis / research proposal. Not implemented, not verified. Read the risk register before believing any of it.

Third in the series. `V9_CANDELA` reframed *space*, `V10_CHRONOS` reframed *time*; both were specializations. **CHORUS is the generalization: it must work on an arbitrary `.glb`, an outdoor scan, a product shot, a character — anything the world path can load.** If it only works on bricks, it has failed.

---

## 0. The claim, stated precisely

| Reading | Verdict | Why |
|---|---|---|
| **Exact 64 spp pixel values from 1 sample, any scene** | **Impossible.** | Same information-theoretic wall as V9. One draw cannot produce the mean of 64. |
| **Perceptually/​metrically clean frame at ~1 spp on an *unseen* arbitrary PBR scene** | **Possible, and this is the target.** | Not because the scene is special, but because the *transport operator* is compressible — a property of light transport in general, not of bricks. |
| **Scene-agnostic, never-training, universally free** | **No.** | A prior must come from somewhere. CHORUS's prior is (a) the low-rank structure, discovered per frame, and (b) a learned basis initializer trained across *heterogeneous* scenes. Both degrade honestly where transport is high-rank. |

CHORUS's reframe of "1 spp = 64 spp" — the general one:

> **One sample is not one path's contribution to one pixel. It is one probe of a field that is vastly lower-dimensional than the image. Sample the *basis*, not the pixels, and each sample pays for every pixel it explains.**

V9 shrank the integrand by assuming the scene was canonical. CHORUS shrinks it by **measuring, per frame, how much of the scene's transport is explainable by a few basis functions — in any scene.** The bricks were never the point; low-rankness is.

---

## 1. The property that has no scene assumption

The rendering equation `L = (I − K)⁻¹ E` defines a transport operator `T` mapping a surface/world source distribution to a receiver distribution. Monte Carlo resolves it by drawing random rows.

**Established, scene-independent fact:** for real scenes, the light-transport matrix `T` (sources → receivers at finite resolution) is **numerically low-rank**. Its singular values decay fast; effective rank grows slowly with resolution, not with geometric complexity. This underlies a whole family of techniques — matrix row/column sampling, low-rank light transport, hierarchical radiosity's compression, precomputed radiance transfer. It is not a LEGO property. It is a property of how light couples emissive regions to receiver regions in *any* scene with partial occlusion and smooth BRDFs.

So write `T = U Σ Vᵀ` with a small `r`. Then the frame's `N` pixel values are determined by roughly `r·k` coefficients, **not** by `N` independent integrals. The sample budget needed to identify `r·k` unknowns is far below the `N · 64` a brute-force frame needs. **Sample efficiency scales by ~`N/r`** — typically one to two orders of magnitude.

That is the whole thesis, and it is bricks-free by construction. The engineering is: how do you get `U Σ Vᵀ` **online, per frame, without offline scene precompute** — because the moment you require precompute, you are back to canonical scenes.

That is where "possible *now*" lives: the *classical* math for this (randomized range finding, Nyström, incremental SVD) is cheap and exact; the *learned* piece is only needed to **initialize** the basis fast enough for frame one, because a cold randomized SVD from scratch takes more than a frame. A network that predicts the basis coefficients from G-buffers is the kick-starter, not the solver.

---

## 2. Five legs — each scene-agnostic

The structural parallel to CANDELA is deliberate: each CANDELA leg that relied on canonicality is replaced by a leg that relies on a general property instead.

### Leg 0 — Analytic direct light for arbitrary emitters (generalizes the LEGO disk lights)

**Kills:** direct-lighting variance, in *any* scene.

CANDELA got analytic direct light from four fixed disks. The general answer already exists in graphics and needs no special scene: **Linearly Transformed Cosines (LTC)** integrate *any polygonal area light* against *any* GGX lobe in closed form. For arbitrary emitters and any PBR surface, direct light is analytic given visibility. HDRI/sky is handled as an environment in SH (order 2–5 for diffuse, plus a glossy prefilter) — `rtpt_world.metal` already has Nishita sky and SHaRC; this makes its *direct* term closed-form.

No canonicality. A kitchen, a car, an outdoor scene — the direct term is a bounded integral regardless.

*Hooks:* `WrMaterialGpu` already carries the full PBR set (`rtpt_world.metal:43`); LTC needs only roughness + the light geometry, both available.

### Leg 1 — Online low-rank factorization of the transport (discover, don't assume)

**Kills:** the "every pixel needs its own convergence" assumption.

Use the samples the frame is **already drawing** to build the low-rank factors incrementally: each new path adds a row/column observation; a randomized range finder + Nyström completion updates `U, Σ, V`. The completion then predicts radiance at pixels *that were never directly sampled* — because their transport is spanned by the basis.

This is compressed sensing for light transport, run per frame. The only assumption is low rank; the assumption is **tested each frame** (see gate R1), and the reported rank *is* the honest measure of how much compression was available.

*Hooks:* this is a genuine upgrade of the SHaRC accumulators in `rtpt_world.metal` (`kWrSharcCap`, the atomic accumulation structs). SHaRC caches *irradiance probes*; CHORUS caches *the operator's low-rank factors* — a stronger object, still a bounded GPU-resident structure.

### Leg 2 — The high-rank residual is geometrically sparse (generalizes the certainty field)

**Kills:** the noise that low-rank *cannot* explain.

`T` is only *approximately* low-rank. The residual concentrates exactly where light transport is discontinuous:

- depth/normal discontinuities (silhouettes, occluder edges) — in **every** scene, readable from any G-buffer;
- caustics from transmissive geometry;
- grazing-angle specular chains;
- thin occluders and high-frequency normal maps;
- participating media / volumetric scattering.

None of these require knowing the scene is bricks. They are **geometric and observable**, detected from the same `WrMaterialGpu` / normal / depth / transmission data every scene provides. The sample budget concentrates there; everywhere else the low-rank reconstruction is trusted. This is CANDELA's certainty field without the canonical-scene precondition — the "certain" region is now defined by *rank deficiency*, not by *material quantization*.

### Leg 3 — Learned basis initializer, across heterogeneous scenes (the honest AI)

**Kills:** the cold-start cost of Leg 1 — getting a usable basis on frame one.

A network predicts the **low-rank basis coefficients** (not the image) from the scene's G-buffers and material parameters. Training set is deliberately **heterogeneous**: `models/*.glb`, `*.obj`, HDRI-lit outdoor scenes, product shots, characters — not one family. Its job:

1. predict basis coefficients to a *bounded residual* in a single forward pass, so Leg 1 starts warm;
2. predict a **confidence** per region, so sampling is routed where the basis is weak.

Two honesty properties carried over from CANDELA's Leg 3: the network only ever predicts a **small, bounded** quantity (coefficients of a low-rank model, not an image), and it must be **calibrated** — its confidence is checked against held-out oracle error. Because the training set is cross-scene, gate R3 asks whether it generalizes or memorizes.

*Hooks:* `neuralShade.ts` is the right home; the `uGuide`/G-buffer feature maps already exist. The change is the *target*: coefficients + confidence, not pixels.

### Leg 4 — Multi-scale basis (coarse-to-fine without a trajectory)

**Kills:** the cost of a full-resolution low-rank solve.

Low rank is *especially* true at coarse scale. Solve the basis at 1/8 resolution first (cheap, most of the energy), upsample coefficients, refine at 1/2, then full. This is coarse-to-fine transport and it needs **no** knowledge of the camera path — unlike CHRONOS, which needed a known trajectory. It works while scrubbing anywhere, in any scene.

---

## 3. Why it composes into "1 spp ≈ 64 spp — anywhere"

```
Var(CHORUS 1 spp)  ≈  Var(residual of rank-r approximation)     (Leg 1: bulk explained by basis)
                      · A_highRank                                (Leg 2: noise only on sparse edges/caustics)
                      · σ_θ²                                      (Leg 3: bounded, calibrated init)
                      × coarse-to-fine cancellation               (Leg 4)
                      − analytic direct-light variance            (Leg 0: closed form, any emitter)
```

The difference from V9 is *where the free information comes from*:

| | CANDELA (V9) | CHORUS (V11) |
|---|---|---|
| Free information source | **canonical scene** (brick alphabet, quantized materials, fixed rig) | **low-rankness of the transport operator** (any scene) |
| Analytic direct light | four fixed disks | LTC / SH environment — any emitter |
| Certainty region | material-identifiable | rank-deficiency + geometric discontinuity |
| Learned term target | residual image | low-rank basis coefficients + confidence |
| Generalizes to | LEGO-class scenes | arbitrary PBR scenes (`.glb`/`.obj`, outdoor, character) |

CHORUS is CANDELA with the canonicality assumption *replaced by a compressions assumption that is testable per frame.* That is strictly harder and strictly more general.

---

## 4. Falsification — how we would *disprove* CHORUS, on diverse scenes

| Gate | Test | Kill if |
|---|---|---|
| **R1 — Low rank is real** | Measure effective rank `r(N)` of `T` on 20 diverse scenes (foliage, outdoor scan, glass product, character, kitchen). | `r` grows ~linearly with `N` (rank ≈ N) on common scenes → low-rank thesis dead; CHORUS is only CANDELA in disguise. |
| **R2 — Residual sparsity** | Fraction of frame/path-space energy outside the rank-r reconstruction; map its support. | Residual is dense (caustic-heavy, volumetric, dense foliage) → Leg 2 pays nothing; honest per-frame sample count balloons. |
| **R3 — Cross-scene generalization** | Train basis initializer on scene family A, test on unseen families B (outdoor, character, glass). | Basis predictions collapse on unseen families → it memorized; restrict to per-scene, or reject. |
| **R4 — Calibration** | Reliability diagram of predicted confidence vs measured residual across scenes. | Under-confidence systematic → certified-ε claim void (same failure mode as CANDELA C4). |
| **R5 — Beats naive on diverse scenes** | 1 spp CHORUS vs 1 spp baseline vs 64 spp oracle, FLIP/SSIM, ≥ 2× FLIP reduction threshold, on all scene families. | Wins only on LEGO-like scenes → no better than V9; drop the generality claim. |
| **R6 — No trajectory crutch** | Free-camera scrub + moving objects, no known path; temporal stability. | Boiling/ghosting without a known trajectory → Leg 4 (or missing CHRONOS) is doing hidden work; be honest about the dependency. |
| **R7 — LTC correctness** | LTC direct vs brute-force area-light direct, arbitrary polygonal lights. | Analytic direct diverges from oracle beyond tolerance → Leg 0 broken (then direct must stay sampled). |

**The most dangerous assumption is R1.** Everything rests on `T` being low-rank for *general* scenes, not just structured ones. Dense foliage, participating media, and caustic-heavy glass are exactly the regimes where rank blows up — and those are real scenes. **Measure `r(N)` on the hardest scenes you intend to support before writing a line of production code.** If R1 fails, CHORUS reduces to V9 (bricks), and the answer to "we don't want to limit it to bricks" is: *then you pay samples where rank is high, and the system must say so.*

Second-most dangerous is **R2**: if the residual is spatially dense (a caustic-lit room, a volumetric fog, a forest), Leg 2's "sparse edges" premise fails and the whole efficiency story collapses to "adaptive sampling with a rank prior" — useful, but not 64×.

---

## 5. What is genuinely fantasy here

- **Not fantasy:** low-rank light-transport is a real, measured property of real scenes; LTC analytic direct light for arbitrary emitters is shipped in production engines; randomized SVD / Nyström online factorization is standard numerics; rank-deficiency-driven adaptive sampling is a legitimate, checkable idea; cross-scene learned priors over PBR parameters are increasingly viable because the *format* (glTF metallic-roughness-clearcoat-transmission) is universal even when the *content* is not.
- **Fantasy:** "general ⇒ free everywhere." It is not. CHORUS is general over the *scene class*, but **not uniform over the frame**: it is nearly free where transport is low-rank (most diffuse surfaces, most studio/product/archviz/character shots) and expensive where it is high-rank (dense foliage, fog, hard caustics, thin-film iridescence). The honest claim: **"clean at ~1 spp wherever transport is compressible, with a per-pixel, calibrated statement of where it is not."**
- **The real boundary:** the more a scene *resembles a light field over smooth surfaces*, the better CHORUS does; the more it *resembles a scattering medium or a caustic maze*, the worse. That boundary is physical, not a failure of the method, and the calibration output should draw it explicitly.

---

## 6. Landing order (physics-first, generality enforced from day one)

1. **R1, measure rank** on your hardest target scenes (foliage, outdoor, glass, character, volumetric). *No product code.* Decide if the thesis survives generality.
2. **Leg 0, LTC direct** — general analytic direct light. Verify R7. Ships alone, any scene.
3. **Leg 1, online low-rank solve** on existing samples; report rank. Verify R1/R2 on real frames.
4. **Leg 4, multi-scale basis** — coarse-to-fine, no trajectory needed. Verify R6.
5. **Leg 2, rank-deficiency residual routing** — concentrate samples on the measured high-rank support. Verify R5.
6. **Leg 3, cross-scene basis initializer + calibration** — last, because it is only as good as the low-rank model it warms up. Verify R3/R4.

Deliberately AI-last again: the classical low-rank machinery is exact and checkable; the network is a speed-up on top of it, not the source of truth. If the AI term is wrong, the classical solve still converges — just slower — and the calibration honestly says so.

---

## 7. One-sentence version

> **CHORUS: don't canonicalize the scene — measure, per frame and in any scene, that light transport is a low-rank operator, sample its basis instead of its pixels, integrate direct light analytically for arbitrary emitters, and spend the one sample only on the sparse high-rank residual — while reporting, per pixel, exactly how much of the frame was compressible and how much was not.**

---

## 8. Series at a glance

| | V9 CANDELA | V10 CHRONOS | **V11 CHORUS** |
|---|---|---|---|
| Axis | space | time | **operator structure** |
| Free information | canonical scene | known trajectory | **low-rank transport (any scene)** |
| "1 spp = 64 spp" means | residual 64× smaller | 64 spp paid once, replayed | **pixels spanned by a small basis** |
| Assumes | bricks / fixed rig | deterministic timeline | **only that `T` is compressible** |
| Fails at | non-canonical scenes | free exploration | **high-rank transport (foliage, fog, caustics)** |
| Generality | LEGO class | authored clips | **arbitrary PBR scenes** |
| First experiment | `‖Kᵣ‖/‖K‖` per scene | event sparsity | **effective rank `r(N)` on hardest scenes** |
