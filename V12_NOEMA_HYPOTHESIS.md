# V12 / NOEMA — Render the Percept, Not the Photons

**The unbounded hypothesis. V9, V10, V11 all accepted the same unexamined premise: the goal is a photometric image, and success is low error against a 64-spp photometric reference. NOEMA rejects the premise. The thing that must be correct is not radiance — it is *the percept*. And the percept is a wildly lossier, lower-dimensional, slower object than radiance. Rendering into that loss is not cheating; it is the only target that was ever real.**

Status: hypothesis / research proposal. Not implemented, not verified. This one is deliberately unbounded — read section 6 before believing any of it.

Fourth in the series. `V9 CANDELA` fought variance in *space*. `V10 CHRONOS` fought it in *time*. `V11 CHORUS` fought it in *operator structure*. All three optimize a pixel-error norm against a photometric oracle. **NOEMA asks a different question: why is a photometric oracle the target at all?**

---

## 0. The four escalations — each one is a strictly weaker requirement

The hypothesis is best understood as a ladder. Each rung removes an assumption the previous three never questioned.

| Rung | Assumption dropped | New target | Where the free information lives |
|---|---|---|---|
| **0 (all prior work)** | — | photometric image ≈ 64 spp | nowhere; you pay for every photon |
| **1** | "pixel error matters equally" | **quantized output** | the display: 8-bit sRGB, ~1/255 steps |
| **2** | "the eye sees the frame" | **the human visual system** | CSF, chroma acuity, saccades, temporal integration |
| **3** | "correctness is photometric similarity" | **the percept / the noema** | metamerism: many radiance fields → one percept |
| **4** | "the renderer computes light" | **the inverse problem** | solve for the stimulus that produces the target percept |

Everything below is the engineering of rungs 1–4, and they compose. Rung 1 alone is a large, provable, zero-AI win you can ship this week. Rung 4 is the science fiction. Both are in the same document because they are the same idea carried to its conclusion.

---

## 1. Rung 1 — The display is already a 64× "denoiser" (grounded, provable)

Your pipeline terminates in `MTLPixelFormatBGRA8Unorm_sRGB` (`pipelines.mm:108–109`, `renderer.mm:409`, `frame.mm:104`, `world_rtpt.mm:1239`). **8 bits, sRGB-encoded.** Two facts follow, and they are not opinions:

**(a) Below the quantization step, the sample budget is provably wasted.** sRGB encoding is roughly perceptual: near midtone, one 8-bit LSB ≈ a relative luminance step of ~0.5–1%. Monte Carlo noise whose standard deviation is below the output's quantization step is **not representable in the final image.** It is discarded by the format. Standard 1 spp noise is enormously *above* this in dark regions and wet-specular highlights (that's what we see), but in a large fraction of a studio/product frame — matte midtones, flat faces, diffuse fill — 1 spp noise already sits *within a few LSBs*. **Those pixels are already "64 spp" after quantize.** Nobody measures this, because everyone compares in float.

**(b) The correct error metric is the one the format consumes, not L2 in float.** If you define convergence as "the displayed 8-bit value is stable," the required sample count collapses wherever the estimate is already within half an LSB. This is not a denoiser; it is a **stopping rule that knows the output's floor.** Call it *format-aware convergence*: stop sampling a pixel the moment its 8-bit sRGB value is determined (probability > 99% that the true value quantizes to the same code, estimated from the running variance). You get a per-pixel, provable certificate that **more samples cannot change what is displayed.**

This is the honest core of "1 spp = 64 spp": *in the output the user actually sees, there is a large region where they are already identical.* Measure that region. It is free.

**The escalation that rung 1 enables:** stop rendering in linear float and resolving to 8-bit at the end. **Render directly in the format's error space** — accumulate in a representation whose precision matches what the display can consume, and let the accumulation *terminate* per pixel at the quantization boundary. The eye and the display are done; the tracer keeps going out of habit.

---

## 2. Rung 2 — The observer is a filter, and filters are free information

The human visual system is not a photometer. It is a cascade of lossy, adaptive filters, and each one is a budget you can spend:

**(a) Contrast Sensitivity Function.** Luminance sensitivity collapses above ~30–60 cycles/degree and below ~0.5 cyc/deg. High-frequency luminance noise — exactly the kind an SVGF A-Trous pass struggles with — is *below the threshold of visibility at normal viewing distance* while still being prominent in a 1:1 pixel-diff. The correct sample allocation weights error by **CSF(f)**, not by pixel count. Noise you can move to invisible frequencies is noise you do not have to remove. (`rtptBlueNoise` already pushes error into high frequencies to be filtered; NOEMA pushes it into frequencies *the eye cannot see*, which is stronger.)

**(b) Chromatic acuity.** The eye resolves chroma at a fraction of luminance acuity. Chroma noise is nearly free to leave. Render luminance to high fidelity, chroma to low — which is *already* what `NeuralShade`'s `achroma` and `uGreyScale` debug paths hint at. Formalize it: the chroma channels are a coarse low-rank field (CHORUS's Leg 1 applied to color), and they need almost no samples.

**(c) Saccadic suppression and fixational drift.** During a saccade the visual system is effectively blind for ~30–50 ms. In a moving-camera clip, the frames *during* the saccade-equivalent (fast camera whip between fixations) can be rendered at a tiny fraction of the fidelity of the frames the eye actually fixates. This is not motion blur — it is *perceptual* LOD, keyed to where attention is and when it is suppressed. CHRONOS knew the camera path; **NOEMA knows the *viewer's* path.**

**(d) Temporal integration.** The eye integrates over ~50–150 ms. Per-frame noise below the temporal integration threshold is *averaged by the observer's own retina* — a free temporal denoiser running at the display's refresh rate. Design the temporal noise to be **zero-mean over the integration window** (which `rtptBlueNoise`'s frame-offset already gestures at) and let the eye do the TAA. You are not rendering frames; you are rendering **a stochastic process whose time-average is the percept.**

Rung 2's claim: **the frame is not the unit of perception. The viewed sequence, through the observer's filters, is.** Optimize that. The sample budget per *percept* is far below the budget per *frame*.

---

## 3. Rung 3 — Metamerism: the percept is invariant in a huge nullspace

This is where it stops being engineering and becomes the actual idea.

The map from radiance field to percept is **many-to-one**. Vastly different radiance distributions produce identical (or indistinguishable) percepts. The set of radiance fields that produce a given percept is a fiber — a subspace. Everything orthogonal to the percept is the **nullspace of the observer**, and **any error confined to the nullspace is free. Zero cost. Invisible by definition.**

So restate the whole problem:

> Not *"estimate `L` accurately"* but *"land anywhere in the fiber of `P(L)` that the observer cannot tell apart — choose the cheapest point in that fiber."*

Formally: let `P` be the perceptual operator (a learned, calibrated model of the visual system's discrimination — think of it as a very sophisticated JND metric, e.g. FLIP generalized to a full spatio-temporal-chromatic discrimination model). The renderer's target is a point `L̂` with `P(L̂) ≈ P(L_true)`. Monte Carlo error `ε` is **acceptable iff `P(L + ε) = P(L)`** — i.e. `ε ∈ ker(∇P)`. Noise in the nullspace of `∇P` is *not error.* It is free variation.

This reframes all denoising: a denoiser's job is not to remove `ε`; it is to **project `ε` into `ker(∇P)`** — to convert photometric error into perceptual nothing. Standard denoisers minimize `‖ε‖₂`; NOEMA minimizes `‖P(L) − P(L̂)‖`, which can be *zero while `‖ε‖₂` is large.* There exist frames with enormous L2 error and perfect perceived accuracy. Those frames cost almost nothing to render. **Find them.**

Concrete nullspace directions you already have the machinery for:
- **Spatial frequency:** error pushed above the CSF cutoff (`rtptBlueNoise` domain).
- **Chroma:** error placed in a mild chroma shift below discrimination (`achroma` domain).
- **Temporal:** zero-mean error over the integration window (frame-offset domain).
- **Adaptive masking:** error placed in regions of high local contrast — where the eye's masking raises its threshold dramatically. **Loud neighborhoods hide noise.** A noisy pixel next to a sharp brick edge is *invisible*; the same noise on a flat wall is obvious. The certainty field of CHORUS becomes a *masking field*: render sloppily exactly where the scene is visually busy.
- **Gaze-contingent:** error placed where the viewer is not looking (needs rung 2(c) gaze prediction).

Rung 3 is the thesis, stated plainly:

> **The percept is low-dimensional and the observer discards almost everything we compute. Stop computing what is discarded. Aim error into the nullspace, and "64 spp fidelity" becomes a statement about `P(L)`, not about `L` — and is reachable at a fraction of the samples.**

---

## 4. Rung 4 — Inversion: solve for the stimulus, not the light

The final escalation. If the target is `P(L)` and `P` is many-to-one, then the *forward* problem (compute `L`) is the wrong problem. Solve the **inverse**: given the percept you want, find the cheapest stimulus that produces it.

Three increasingly wild instantiations:

**(a) Perceptual-gradient rendering.** Instead of estimating `L` and denoising, directly estimate the *perceptual coordinates* the eye is sensitive to — luminance gradients, low-frequency chroma, edges — and render *those* to high fidelity, filling the rest with anything (including a cheap caricature). You are solving a far smaller system: `dim(percept) ≪ dim(image)`.

**(b) The single sample as a designed probe.** All prior work treats 1 spp as *a random draw* and asks how to clean it. NOEMA asks: **if you get exactly one ray per pixel, what should that ray be?** Not random — *chosen to maximize expected information about the perceptual quantity at that pixel.* A single well-aimed probe (a ray bundle aligned to the dominant light / the visual gradient / the material's specular peak) can carry far more perceptual information than a random one, because the perceptual metric weights some directions far more than others. This is optimal experimental design applied to path tracing: **the sample is a measurement, and measurements should be designed, not stumbled upon.**

**(c) Generative perceptual completion.** The most extreme: a network that, conditioned on the one designed probe + G-buffers, *generates the percept* directly — not a denoised image, but a sample from the distribution of images that produce the correct percept. Because there are many, the generator has enormous freedom, and freedom is cheap. The only hard constraint: `P(generated) = P(truth)`, verified by the same discriminator model. This is **adversarial rendering**: train a generator and a perceptual discriminator; the generator's goal is not to match pixels but to *fool the calibrated observer model*, which is the actual definition of "looks right." (This is GAN-style rendering, but with the discriminator being an explicit, auditable JND model rather than a black box — which is what makes it *verifiable* rather than hallucination.)

---

## 5. The architecture — "noema transport"

A single pipeline that instantiates all rungs:

```
1. DESIGN    one probe per pixel, aimed by the perceptual metric + G-buffers
2. ESTIMATE  radiance from probes into perceptual coordinates (not float RGB)
3. PROJECT   residual error into ker(∇P): push it to invisible frequencies/chroma/time/masked regions
4. CERTIFY   the calibrated observer model P: assert P(estimate) = P(truth) within JND
5. TERMINATE per region at the perceptual boundary, not at a sample count
6. INVOKE    where certification fails, escalate (more probes / inversion / generative completion)
```

The output is not "an image that is close to 64 spp." It is **an image carrying a certificate: every region is provably within one JND of the reference percept, at the lowest sample cost that achieves it.** The sample count becomes an *output* of the certificate, not an input to the loop. "1 spp" is then not a budget you impose — it is what the certificate *returns* for regions that are perceptually cheap.

---

## 6. Falsification — and why this one is dangerous

This is the most dangerous hypothesis in the series, because it can *look* successful while being wrong. The failure mode is not "noisy" — it is **confidently wrong in a way the metric blessed.** So the gates are stricter than before:

| Gate | Test | Kill if |
|---|---|---|
| **N1 — Quantization headroom** | Measure, per pixel, the sample count at which 8-bit sRGB output is determined (>99%). Histogram it over real frames. | Headroom is negligible (<2× overall) → rung 1 is a curiosity, not a win. |
| **N2 — Perceptual metric validity** | Calibrate `P` against human panel studies (or a trusted proxy like FLIP/HDR-VDP-3) on 200 frames spanning scenes. | `P` disagrees with human judgment on >5% of pairs → every downstream claim is void; you are optimizing the wrong oracle. |
| **N3 — Nullspace exploitation is invisible** | Take frames with large L2 error but `P`-certified; show them to humans blind. | Humans see the L2 error anyway → your nullspace model is wrong and you are just producing artifacts with a certificate. |
| **N4 — Cross-scene + cross-content** | Repeat N3 on characters, foliage, glass, outdoor, UI-overlaid frames (text! edges!). | Fails on text / thin geometry / high-contrast UI → perceptual priors are content-specific; scope honestly. |
| **N5 — Anti-gaming** | Adversarial audit: find inputs where the certificate passes but a human fails it. Report the exploit rate. | Exploit rate > 1% → `P` is not a certifier, it is a target to be gamed (the classic GAN/perceptual-loss failure). |
| **N6 — Temporal percept** | Viewed *sequence* (not frames) judged by humans; detect boiling, shimmer, subliminal flicker. | Any temporal artifact the CSF/T-integration model missed → rung 2(d) model is wrong. |
| **N7 — Generality** | Does it work on non-canonical content (which is the whole point)? | Only works on studio product shots → NOEMA collapses to a niche; be honest. |

**N2 and N5 are the load-bearing gates.** Everything reduces to: *do you have a perceptual metric you can trust, and can you prevent the renderer from gaming it?* If `P` is a black-box neural net (as most perceptual losses are), it *will* be gamed, and 1 spp will "beat" 64 spp on the metric while looking subtly, uncannily wrong. The only defense is an **auditable, conservative, calibrated** observer model — conservative meaning it *over*-estimates error, so its certificate is a *sufficient* condition for correctness, never merely necessary. **A certificate you can trust must be pessimistically biased.** That is the single most important design constraint in the entire hypothesis.

---

## 7. What is genuinely fantasy here — be honest

Rung by rung:

- **Rung 1 (quantization headroom): not fantasy at all.** It is a measurement you can run today, and it is almost certainly a real, sizable win. **Do this first regardless of everything else.** It requires no AI, no new model, no risk.
- **Rung 2 (CSF / chroma / temporal / masking): real, established, and underused.** Perceptual metrics, foveated rendering, and temporal noise shaping are all shipped techniques. The novelty is applying *all* of them as a unified sample-allocation budget in a path tracer. Low risk, real payoff.
- **Rung 3 (nullspace projection): the interesting middle.** Mathematically clean (`ker(∇P)` is a real object), practically hard because `∇P` is local and content-dependent, and *dangerous* because "invisible error" and "artifact" are separated by a thin, gameable line. This is where the hypothesis lives or dies.
- **Rung 4 (inversion / design / generative completion): this is the science fiction, and say so.** Designing the single probe optimally is real optimal-experimental-design but expensive per pixel; generative perceptual completion is a GAN with a certifier, and GANs game their discriminators. It *might* produce stunning 1 spp results on constrained content; it will *also* produce confident hallucinations that pass the metric and fail the human. The honest framing: **rung 4 is a research bet whose payoff is enormous and whose failure mode is "beautifully wrong."**

The deepest fantasy, named: the dream that **"looks right" is a well-defined, checkable, universal predicate.** It is not — it is observer-, content-, display-, and task-dependent. NOEMA does not dissolve that; it *exploits* it and, critically, **exposes it as a certificate with an auditable observer model.** The moment the certificate is trusted beyond its calibration, the whole thing is a hallucination machine with good PR.

---

## 8. Landing order (cheapest, safest, most provable first)

1. **N1 — measure quantization headroom.** One afternoon. *No product code.* This alone tells you how much of "1 spp = 64 spp" is literally already true in 8-bit.
2. **Rung 1 — format-aware convergence + render-in-output-space.** Provable, zero AI, ships alone.
3. **N2 — build and validate `P` (conservative, auditable).** Everything else is downstream of a metric you can trust. If you cannot build a trustworthy `P`, **stop** — rungs 3–4 are unbuildable.
4. **Rung 2 — CSF/chroma/temporal/masking-weighted allocation.** Real, established, big win.
5. **N5 — adversarial audit of `P` before trusting any certificate.** Mandatory gate, not optional.
6. **Rung 3 — nullspace projection of residuals.** The real research bet.
7. **Rung 4 — designed probes / generative completion.** Only if 1–6 all hold and `P` survives adversarial audit.

Physics-and-perception first, generation last. A renderer that generates the percept before it can *certify* the percept is a renderer that lies beautifully.

---

## 9. One-sentence version

> **NOEMA: the frame is not the target and 64 spp was never the truth — the percept is, it is vastly lower-dimensional than radiance, the display and the eye already discard most of what we compute, so aim the error into the observer's nullspace, certify every region against a conservative, auditable model of seeing, and let the sample count fall out of the certificate instead of dictating it.**

---

## 10. The whole series, at a glance

| | V9 CANDELA | V10 CHRONOS | V11 CHORUS | **V12 NOEMA** |
|---|---|---|---|---|
| Axis | space | time | operator structure | **the observer** |
| Target | photometric image | photometric clip | photometric image | **the percept** |
| Free info | canonical scene | known trajectory | low-rank transport | **the observer's own loss** |
| "1 spp = 64 spp" means | residual 64× smaller | 64 paid once, replayed | basis spans the pixels | **error in the nullspace is free** |
| Assumes | bricks / fixed rig | deterministic timeline | `T` compressible | **a trustworthy model of seeing** |
| Fails at | non-canonical scenes | free exploration | high-rank transport | **a gamed or wrong observer model** |
| Danger | modest | modest | modest | **confidently, beautifully wrong** |
| First experiment | `‖Kᵣ‖/‖K‖` | event sparsity | effective rank `r(N)` | **quantization headroom (N1)** |

The four are not rivals. They are four independent *axes* of free information — scene structure, trajectory, operator rank, and observer loss. They multiply. A future renderer that is clean at 1 spp could be all four at once: **canonical where it can assume structure, compiled where it knows the future, low-rank where the transport is compressible, and perceptually nullspace-aimed where the observer will not look.** Each one is a different answer to the same question — *what does the renderer already know that it is failing to use?* — and the honest answer is: almost everything.
