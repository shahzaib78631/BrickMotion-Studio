# V9 / CANDELA — Deterministic Transport Closure

**A hypothesis for a live path tracer whose 1 spp frame is indistinguishable from a converged 64 spp frame — by *evaluating* light transport rather than *sampling* it, and reserving the one sample per pixel for the only thing that cannot be closed-form: the uncertainty.**

Status: hypothesis / research proposal. Not implemented, not verified. Read the risk register at the end before believing any of it.

---

## 0. The claim, stated precisely

"I want a 64 spp clean result on 1 spp" is true or false depending on what "result" means. Three readings:

| Reading | Verdict | Why |
|---|---|---|
| **Exact, unbiased 64 spp pixel values** from 1 sample | **Impossible.** | Information-theoretic. The estimator `F(X)` is a random variable; one draw cannot reproduce the mean of 64 draws of a genuine random variable. No amount of AI changes that, because the AI would need information that is not in the one sample. |
| **Perceptually + metrically clean** (indistinguishable from 64 spp under SSIM/FLIP/human panel) at 1 spp | **Possible, and achievable.** | Noise is variance. Variance can be moved from "sampling" to "closed form" *without* extra samples. This is the whole game. |
| **Certifiably within ε of ground truth** at 1 spp | **Possible for this scene class**, with a learned term that carries its own error bars. | Because the scene class is tiny: LEGO ABS, 4 fixed softboxes, a white dome, canonical glass. The prior per pixel is enormous. |

**CANDELA claims the second and third, never the first.** The target is: at 1 spp, every pixel is either *analytically exact* or *within a reported ε of the EyeSight reference*, and ε is small enough that FLIP < 2 everywhere.

---

## 1. Why the naive framing is wrong, and what replaces it

The current loss model at 1 spp is `pixel = truth + ε_noise`. Every denoiser (SVGF A-Trous, TAA, NeuralShade) tries to estimate `truth` from a noisy `pixel`, which is a *smoothing / hallucination* problem: it must trade bias against variance, and it has no idea how much it is lying.

CANDELA reframes it. Write the rendering equation in operator form over the surface radiance field `L`:

```
L = E + K L        ⇒        L = (I − K)⁻¹ E
```

where `E` is emitted/direct radiance and `K` is the transport operator (a kernel over surfaces × directions). Monte Carlo solves this by drawing random rows of `K` — one path is one random row. Noise is the variance of a random row.

**The pivot: split the operator.**

```
K = K_a + K_r           K_a closed-form / tabulated     K_r sampled
L = L_a + ΔL ,   L_a = (I − K_a)⁻¹ E   (solved exactly)
ΔL = (I − K_a)⁻¹ K_r L  (sampled)
```

`L_a` costs **zero samples**. Only `ΔL` is stochastic, and its magnitude is `O(‖K_r‖)`. Therefore:

```
Var(1 spp of CANDELA)  ≃  Var(MC of K_r)  ≃  ‖K_r‖² · Var(MC of K)
```

If `K_r` carries only 10–20% of the transported energy for this scene class, **absolute per-pixel error at 1 spp drops by one to two orders of magnitude without adding a single ray.** That is the mathematical content of "1 spp looks like 64 spp." You are not denoising — you are *reducing the integrand*, so the same one sample has far less to estimate.

This is not a trick. It is a preconditioned solve, and the preconditioner is the scene's own analytic structure — which, for LEGO under a fixed studio rig, is unusually strong.

---

## 2. The three enabling facts (why *this* renderer, *now*)

CANDELA only works because of properties this codebase already has. Without them it is just another denoiser.

1. **The scene is not arbitrary.** Geometry is axis-aligned bricks, beams, cylinders, cones — a finite primitive alphabet. Materials are quadratized *in the code already*: `rtptPackMeta` stores `metalQ ∈ 0..10`, `coatQ ∈ 0..20`, plus a piece id. So the effective material manifold is small and enumerable. A prior over a tiny manifold can be exact where a prior over "any BRDF" cannot.

2. **The lighting is analytic and fixed.** Four 45° disk lights + a white dome. `rtptDiskLight` (Lagarde projected solid angle) and `rtptDiskSpecAnalytical` already integrate the *direct* term in closed form. Direct lighting is a large fraction of total energy in studio product shots — so it can be moved entirely into `K_a`.

3. **A ground-truth oracle exists and is cheap enough to train against.** `path_trace.metal` is the brute-force reference. CANDELA's learned term is trained to reproduce the *residual of a physically-exact decomposition*, with the oracle as label — not to imitate an image.

AI is what makes this possible *now* rather than "someday": the learned piece is no longer "predict the picture" (unbounded, unverifiable). It is "predict a bounded residual and its own error bar over a tiny, enumerated feature space" — a much smaller, checkable function.

---

## 3. The architecture: five legs

Each leg removes one variance channel. They are independent enough to land separately and compose multiplicatively.

### Leg 1 — The Inverse Light Library (analytic pre-integration of `K_a`)

**Kills:** direct-lighting noise, soft-shadow noise, 1-bounce occlusion noise, 2nd-bounce noise.

Bake, once per material-index × normal-bin × occlusion-state, the closed-form reflected radiance for the full rig. This is a **radiosity solve, not a Monte Carlo cache**: `L_a = (I − K_a)⁻¹ E` for the diffuse + tabulated-specular sub-operator.

Key: `K_a` is *low-rank*. For a white dome + 4 disks, the incoming field at any surface point lives in a handful of spherical-harmonic bands. Precompute `E` in SH once, transport as an SH matrix (small), back to irradiance. No visibility rays for the dome (it is unoccluded in expectation over the cone — Leg 2 handles the rest).

*Hooks:* replaces the atomically-accumulated SHaRC (`RtptSharcAccum` / `RtptSharcResolved` in `rtpt.metal`) with a **deterministic solved cache**. The verification-key machinery stays; the *fill* becomes a solve. `rtptPackMeta`'s quantized `metalQ`/`coatQ` becomes the table's index space — the table is small precisely because the material space is quantized.

*Why it is not "just radiosity (1991)":* classic radiosity is diffuse-only and needs N² form factors for arbitrary meshes. Here the operator is over a *tiny SH basis of a fixed light rig*, so form factors are precomputable constants, and the glossy/coat lobes are added as analytic corrections (they already are, in `rtptDiskSpecAnalytical`). It is radiosity specialized to a rig, which makes it cheap and exact.

### Leg 2 — The Certainty Field (Rao–Blackwellize against visibility)

**Kills:** the residual noise that survives Leg 1, by spending the one sample only where it is actually informative.

The rigorous statement: for pixel `p`, the estimator is `F(X)`. If a subset of the integral is *analytically integrable given the visible state* `Y`, then

```
E[F | Y]   computed closed-form    (variance 0 there)
F − E[F | Y]   is what we sample
```

The visible state `Y` includes, per bounce, a **visibility cone certificate**: is the cone toward the light / dome open, partially occluded, or closed? LEGO models are small and structured: an exact BVH cone test is cheap. Where the cone is fully open, the integral over the light is analytic (`rtptDiskLight` already is). Where it is fully closed, the contribution is zero. **Noise only exists on the partial-occlusion manifold** — brick edges and soft-shadow penumbrae.

`rtptSampleDiskAboveHorizon` already conditions sampling on a horizon test; CANDELA generalizes that to a full three-state certificate and routes the single sample through it. The single ray is no longer "a random row of `K`" — it is "a sample of the residual off the closed-form manifold," which is a *much* smaller integrand by construction.

This is the part that makes the one sample *count as much as 64*: 63 of the 64 would have been spent re-measuring things the certificate already knows.

### Leg 3 — Certified Residual Network (the honest AI)

**Kills:** the remaining learned/approximated error, *and* makes it verifiable.

NeuralShade today predicts the image from G-buffers (`neuralShade.ts`, U-Net, JBU upsample, detail/spec/edge heads). CANDELA changes its job:

```
L̂(p) = L_a(p)  +  R_θ(features(p))          residual, small
ε(p) = σ_θ(features(p))                     second head: predicted |error|
```

Two consequences:

1. The network only ever corrects a **small, bounded** quantity (`R_θ` on top of an already-good analytic solution), so its failure mode is bounded by `‖R_θ‖`, not by "it invented a whole image."
2. The variance head `σ_θ` turns the denoiser from a smoother into a **certifier**: every pixel carries a confidence. Where `ε(p)` is large, CANDELA can *spend more samples there* (a legit adaptive-sampling budget) and report the rest as certified. This is how you get "certifiably within ε" (claim #3).

Training protocol: label = `path_trace.metal` oracle minus `L_a`. Because `L_a` already removes the bulk, the network sees a low-dynamic-range target — far easier to fit and far less prone to hallucination than fitting the full image (which is what it does now). Calibrate `σ_θ` against held-out oracle frames; reject the model if calibration is off (see risk register).

*Hooks:* extend the `FINAL_DETAIL` path in `neuralShade.ts` with a third output layer (variance) and a calibration loss; the `uGuide` feature maps already carry exactly the G-buffer channels this needs.

### Leg 4 — World-Space Commitment (accumulate in the world, not the screen)

**Kills:** disocclusion noise and TAA ghosting — the reason moving-camera 1 spp is worse than still 1 spp.

You already have the idea in `previewRadianceCache.ts`: a sparse world-space E/π cache. CANDELA makes it the *primary* accumulator instead of a preview hack.

A converged world-space radiance field is **invariant under camera motion**. So:
- The expensive signal (multi-bounce, specular tails) converges once, in world space, and *stays*.
- A pixel is a **resampling of an already-converged world field** — resampling is near-noise-free.
- Camera motion costs almost nothing because it does not invalidate the field; only *geometry* changes (brick moved/toggled) invalidate a localized region — which `rtptInMovedInfluence` / `rtptInMovedBox` already compute.

This is the ray-traced version of a light-field cache, done correctly: not "look up a noisy probe," but "look up a *solved* probe, and only fall back to sampling inside the probe's residual."

*Hooks:* promote `PreviewRadianceCache` from preview-only to the Leg-1 solved field; reuse its `dirty`/`mover`/`seat` AABB machinery (`rtpt.metal` uniforms `movedMin/Max`, `dirtyMin/Max`, `seatMin/Max`) for localized invalidation.

### Leg 5 — The Fresnel Atlas (deterministic caustics)

**Kills:** the worst 1 spp offender — glass.

Glass is the noise floor today even with the deterministic 16-bounce Fresnel path. But LEGO glass is not arbitrary: **a handful of canonical shapes, fixed IOR 1.49, Beer–Lambert absorption.** For a canonical pane, the refracted transfer is a static 4D table: `(incident direction bin, entry point bin) → exit radiance`. Precompute it once by tracing the oracle offline; at runtime, glass is a table lookup, not a random walk.

Real, sharp caustics at 1 spp — the thing that "should" need thousands of samples — become a cache hit, because the geometry that generates them is canonical and finite. `rtpt.metal`'s glass uniform block (`u.glass`: IOR, absorption per wall / per LDU) is already the complete parameter set of that table.

---

## 4. Why they compose into 1 spp

Not additive — multiplicative on variance, because each leg shrinks a *different factor* of `Var(F)`:

```
Var(CANDELA 1 spp)  ≈  ‖K_r‖²          (Leg 1: shrink the sampled operator)
                      ·  A_uncertain     (Leg 2: shrink the domain where noise exists)
                      ·  σ_θ²            (Leg 3: bounded residual, plus its own ε)
                      ·  (1 − worldHit)  (Leg 4: fraction of pixels answered by converged field)
                      ·  1               (Leg 5: glass removed from the stochastic loop)
```

Order-of-magnitude sketch for a studio LEGO shot (to be measured, not trusted): Leg 1 removes ~70–85% of transported energy from sampling; Leg 2 removes ~90% of the *remaining* domain except penumbrae; Leg 4 answers the majority of pixels from a converged field at rest. The product is the difference between "1 spp looks like noise" and "1 spp looks like 64 spp." **The number 64 is not magic — it is what the residual's magnitude implies.**

---

## 5. Falsification — how we would *disprove* CANDELA

A hypothesis that cannot fail is not a hypothesis. Before building, commit to these kill criteria, in your V8-register style:

| Gate | Test | Kill if |
|---|---|---|
| **C1 — Operator smallness** | Measure `‖K_r‖/‖K‖` energy per scene (oracle instrumentation). | Residual carries > 40% of energy → Leg 1 cannot pay for itself. |
| **C2 — Analytical exactness** | Compare `L_a` against oracle with `K_r = 0` on 50 frames. | `L_a` alone has FLIP > 4 or is visibly wrong (e.g. missing color bleed) → decomposition broken. |
| **C3 — Variance reduction** | 1 spp CANDELA vs 64 spp oracle, FLIP/SSIM, 50 frames, static + moving camera. | Does not beat 1 spp baseline by ≥ 2× FLIP reduction → the whole premise fails. |
| **C4 — Residual calibration** | Reliability diagram of `σ_θ` vs actual error on held-out sets. | `σ_θ` is miscalibrated (systematic under-confidence) → claim #3 (certified ε) is void. |
| **C5 — Generalization** | Train on N sets, test on unseen sets + unseen material families. | Learned residual degrades to noise on unseen sets → it is memorizing, not transporting; reject or restrict to per-scene bake. |
| **C6 — Determinism / temporal** | Moving camera + toggling bricks: no ghosting, no "boiling." | Any temporal artifact worse than current SVGF → Leg 4 not ready. |
| **C7 — Glass atlas validity** | Atlas glass vs oracle glass, caustic patterns, 20 canonical shapes. | Caustic error > perceptual threshold → Leg 5 restricted to diffuse-glass or dropped. |

**The single most dangerous assumption is C1.** If the residual operator is not small for these scenes, CANDELA collapses to "a nicer denoiser" and the 1 spp = 64 spp claim is dead. **Instrument `‖K_r‖` before writing a line of production code.**

---

## 6. What is genuinely fantasy here, and what is not

Being blunt, because a breakthrough that isn't honest about its limits isn't a breakthrough:

- **Not fantasy:** moving most transported energy into closed-form/tabulated terms for a small, fixed scene class; Rao–Blackwellizing against exact visibility; adaptive sampling driven by a certified uncertainty field; world-space accumulation stable under camera motion; canonical-geometry caustic atlases. These are all real techniques, individually proven in the literature, and *unusually well-matched to LEGO under a studio rig.*
- **Fantasy:** "the AI learns the physics so well that 1 sample suffices for *any* scene." It won't. Change the scene class (organic meshes, area lights of unknown shape, arbitrary BRDFs, participating media) and the small-`K_r` assumption evaporates; CANDELA would need an 8th, 9th, 10th leg, and the certifier would honestly report large `ε`. The honest framing is: **CANDELA is exact where the scene is canonical and certified-wrong where it is not — and it always says which.**
- **The "64×" is an appearance factor, not a compute-equivalence factor.** You are not getting 64 rays of information per pixel. You are spending one ray on a residual that is 64× smaller than the full integrand. Those are different claims; only the second one is true.

---

## 7. Suggested landing order (each stage independently shippable + verifiable)

1. **Instrument `‖K_r ‖`** (oracle-side energy accounting) → decide C1. *No product code.*
2. **Leg 1** analytic `K_a` for diffuse + existing disk specular; compare `L_a` (C2).
3. **Leg 4** world-space commitment on top of Leg 1 (C6).
4. **Leg 2** certainty-field splitting for the residual (C3).
5. **Leg 5** Fresnel atlas for glass (C7).
6. **Leg 3** certified residual network + variance head, last — because it is only as good as the residual it is handed (C4, C5).

The order is deliberately physics-first, AI-last. The network is the *cheap* part once the decomposition is exact; it is a *liability* if attempted before the residual is small and bounded.

---

## 8. One-sentence version

> **CANDELA: don't ask one sample to estimate the whole light transport — solve the part the scene's own canonical structure makes analytic, and spend the one sample only on the small, certified residual.**
