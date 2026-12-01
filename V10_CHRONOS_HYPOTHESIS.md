# V10 / CHRONOS — The Clip Is Compiled, Not Rendered

**A hypothesis that inverts the problem: a film clip is a known, deterministic trajectory through a 4D radiance field. Stop computing 1 spp per frame and hoping the denoiser cleans it — compile the whole clip's transport once, ahead of time, and make playback a decompression that costs roughly one sample per pixel.**

Status: hypothesis / research proposal. Not implemented, not verified. Read the risk register at the end before believing any of it.

Companion to `V9_CANDELA_HYPOTHESIS.md`. CANDELA makes *one frame* cheap to compute; CHRONOS makes *the frame already computed*. They compose; neither replaces the other.

---

## 0. The claim, stated precisely

| Reading | Verdict | Why |
|---|---|---|
| **60 fps, clean 64 spp appearance, live, for an arbitrary camera on a model the system has never seen** | **Impossible.** | You would need the transport before you know the trajectory. Real-time path tracing of unseen scenes is the unsolved problem; no caching changes that. |
| **A finished clip plays back at 64 spp appearance for ~1 spp cost, because it was compiled ahead of time from a *known* trajectory** | **Possible, and it is the honest product claim.** | A deterministic timeline is not a sequence of independent frames. It is a curve through a scene the renderer can pre-solve. Offline films bake; nobody bakes with an *event-sourced, delta-invalidated, plan-aware* field. That is the new thing. |
| **Scrubbing to an arbitrary frame never compiled** | **Needs a render.** | CHRONOS can *predict* and prefetch frames the playhead will visit, because it knows the playhead's path. It cannot conjure a frame whose trajectory was never taken. |

CHRONOS claims the second. Its reframe of "1 spp = 64 spp" is sharper than CANDELA's:

> **You are not getting 64 rays of information per pixel per frame. You are paying for 64 spp *once, offline, over the clip*, and amortizing it across every frame the viewer sees — because the frames are not independent and the future is already known.**

That is the entire thesis. The rest is engineering.

---

## 1. The insight games cannot have: the future is on disk

A game renderer is *causal*: it only knows the current frame and must guess the next. That is why real-time graphics leans so hard on temporal denoisers — it has no choice.

**A BrickMotion clip is not causal.** Before frame one is drawn, the system already holds:

1. **The assembly plan** — every piece's final matrix, every insertion axis, every corridor, every step order, certified (`schema.AssemblyPlan`, `search.py`, `certify.py`).
2. **The motion curves** — insertions are straight axis legs with known `INSERT_SPEED`, known hover offset, known `MARGIN` (`choreo.py:37–40,171–185`). Camera parameters are named analytic curves (`curves.ts`, `presets.ts`, `sample.ts`).
3. **The camera path** — lerped lens/focus/azimuth/elevation with closed-form easing (`sample.ts:134–156`).

This is not a limitation to work around. It is **information that a game does not have and that your renderer is currently throwing away.** CHRONOS spends it.

The consequence people miss: **because motion is analytic, temporal reprojection is exact.** The G-buffer carries `prevDelta` (`RtptGbufVertOut` in `rtpt.metal`) — a *computed* motion vector. But the plan knows the exact matrix of every piece at every frame. So motion vectors are not an *estimate* prone to ghosting; they are a *closed-form fact*. CHRONOS's TAA has **zero reprojection error by construction.** Ghosting, the classic temporal-denoising failure, is structurally absent. That alone is worth the read.

---

## 2. The four legs

Same discipline as CANDELA: each leg removes a distinct error/time term, land independently, verify independently.

### Leg 1 — Analytic Shutter (exact motion blur at one render, today)

**Kills:** the subframe multiplier.

`motionBlur.ts` is honest about the cost: `subframeCount` returns `ceil(movedPx·shutter/3)` renders per frame, averaged with `accumulateWeights`. A whip pan costs N renders. That is Monte Carlo in time.

But a brick's motion is a **straight swept volume** — literally the object `certify.py` certifies. Its silhouette across the shutter is a **sweep of a convex-ish projection**, analytically integrable per pixel: coverage `= |∪_{t∈shutter} proj(t)|`, weighted by the exposure curve, computable in closed form for a straight linear (or known-ease) trajectory. Rasterize the *swept* primitive instead of N poses.

Result: **exact motion blur, N = 1 render, for any shutter, any speed.** A whip pan that costs 32 renders today costs one — and is *more* correct, because it is the true time integral rather than a 32-term quadrature of it.

This is the leg to build *first*. It needs no AI, no cache, no field. It is pure analytic geometry over data `choreo.py` already produces.

*Hooks:* replace `subframeCount`/`accumulateWeights` accumulation in `motionBlur.ts` with swept-coverage shading; the swept extent is already computed as `swept_corridor` / `swept_boxes` (`geometry.py:22`).

### Leg 2 — Event-Sourced Radiance (the clip as a delta stream)

**Kills:** redundant global recomputation.

The scene is *piecewise static in time*. Between plan events (a brick lands at tₖ), **the geometry does not change.** Therefore the light transport does not change, except for the *influence region* of the event — the shadow cone and bounce neighborhood the moving brick disturbs.

You already have exactly this region: `rtptInMovedInfluence` and `rtptInMovedBox` (`rtpt.metal:142–170`), plus the `movedMin/Max`, `dirtyMin/Max`, `seatMin/Max` AABB uniforms. CHRONOS's contribution is to make them **the temporal invalidation contract of the whole clip**, not just of the viewport's last frame.

Encode the clip as a stream: `event(tₖ, piece, region) → invalidate region`. Everything outside is bit-identical to the previous frame. A 500-brick build is ~500 sparse invalidation events, not 500×N full frames of work. The work is `Σ region_area(events)`, which for a structured build is a small fraction of `frames × full_frame`.

### Leg 3 — The Transport Compiler (bake the clip's field, once)

**Kills:** per-frame sampling cost during playback.

An offline pass walks the timeline and builds a sparse **time-indexed radiance field** — CANDELA's world-space commitment (Leg 4 there) *extended along time*. Because Leg 2 says the field is piecewise-constant between events, it compresses: store a keyframe field at each event boundary, plus per-event deltas for the influence regions. Playback reconstructs any frame by `field(last_boundary) + Σ deltas(events ≤ t)`.

This is the point where "AI becomes possible now" is *true and bounded*: the field is huge, but a **learned compressor conditioned on plan-state** can store the deltas — predicting frame N from frame N−1 plus the known event delta. The network's job is not to invent light; it is to predict a **small inter-event residual**, exactly the bounded-residual pattern that made CANDELA's Leg 3 honest. Verified against the `path_trace.metal` oracle per event boundary.

### Leg 4 — The Speculative Playhead (never render a frame twice)

**Kills:** wasted work on the part the viewer never sees.

The playhead moves deterministically: playback at known fps, or scrubbing along a tracked path. CHRONOS prefetches precisely the frames the playhead will visit and *no others*. Rendering work is proportional to *watched* frames, not to clip length. This is the "speculative execution" idea applied to a render queue: the branch predictor is the playhead's own known future.

---

## 3. Why they compose into "playback = ~1 spp"

```
cost(playback frame)  ≈  decompress(field)            (Leg 3 lookup, ~free)
                         + Σ events since last key     (Leg 2, sparse)
                         + swept-shutter coverage      (Leg 1, N=1)
                         − work never done             (Leg 4 prunes)
```

The "1 spp" is not a per-frame sampling budget any more. It is the **amortized** budget: the expensive 64 spp was paid once, offline, over the clip, and is now being *read*. The viewer sees 64 spp quality at a playback cost near one sample because the information is not being recomputed — it is being decompressed from a structure the known future allowed you to build.

CANDELA ∩ CHRONOS: CANDELA shrinks what the compiler must integrate per frame (fewer samples to build the field); CHRONOS removes the need to integrate that frame again every time it is shown. **CANDELA makes frames cheap to make; CHRONOS makes them free to re-show.** A film is re-shown far more than it is made.

---

## 4. Falsification — how we would *disprove* CHRONOS

| Gate | Test | Kill if |
|---|---|---|
| **T1 — Swept-shutter exactness** | One whip-pan clip: swept-coverage 1 render vs 32-subframe oracle, FLIP + per-pixel diff. | Swept silhouette differs perceptibly (non-trivial ease, rotation, or occlusion changes *during* the sweep) → Leg 1 only valid for translation-only, not general motion. |
| **T2 — Sparsity of events** | Measure `Σ region_area / (frames · full_frame)` on 10 real builds. | Events touch most of the frame → Leg 2 pays nothing; the clip is effectively one big event. |
| **T3 — Field compressibility** | Delta-encode the 4D field; measure bytes-per-frame vs naive bake. | No compression over "bake every frame" → Leg 3 is just offline rendering with a marketing name. |
| **T4 — Delta-predictor calibration** | Reliability of the learned inter-event residual vs oracle, held-out clips. | Residual hallucinates on unseen builds (C5-style memorization) → restriction to per-clip bake, or reject. |
| **T5 — Playback fidelity** | Full clip playback vs full per-frame 64 spp oracle, whole-timeline FLIP/perceptual panel. | Any temporal artifact (boil, ghost, pop at event boundaries) → Leg 3/4 not ready. |
| **T6 — Exact reprojection** | Compare plan-derived motion vectors against G-buffer `prevDelta`. | They disagree (e.g. plan doesn't capture authored animation) → the "zero ghosting by construction" claim is false, and Legs 2–3 lose their anchor. |

**The single most dangerous assumption is T2.** If events are not sparse — if every brick landing perturbs a large fraction of the image (it does for shadows, somewhat) — then Leg 2's payoff shrinks and CHRONOS degrades to "bake every frame," which is just an offline renderer. **Measure event sparsity on real builds before designing the field.**

The second-most dangerous is **T1's generality.** Straight insertions are translation-only and swept-shutter is exact. But `choreo.py` ease curves and any authored rotation mean the sweep is *not* a straight line, and occlusion can change mid-sweep. Leg 1 may be exact only for the linear-translation subset — which is most insertions, but not all. Scope it honestly.

---

## 5. What is genuinely fantasy here

- **Not fantasy:** swept-silhouette motion blur for straight analytic motion (real, classic, and directly applicable to `choreo.py`'s corridors); event-sourced invalidation (you already have the AABBs); exact temporal reprojection from a known plan (a genuine structural advantage games lack); amortizing an offline bake across playback (that is what film does).
- **Fantasy:** "any clip, any camera, any model, live at 60 fps clean." If the user scrubs somewhere never compiled, CHRONOS *predicts and prefetches* but cannot substitute for a render. The honest claim is **"the clip is compiled, not rendered — playback is decompression."** The moment the trajectory is unknown (free camera exploration of a new model), CHRONOS has nothing to amortize and you are back to CANDELA's per-frame problem.
- **The cost is front-loaded and visible.** A 64 spp-clean clip must be *built* at 64 spp-equivalent cost somewhere. CHRONOS moves that cost from "every time it plays" to "once, offline, before it plays." For a preview scrubbed by an artist thousands of times, that trade is enormous. For a one-off frame, it is negative. **CHRONOS is a product decision about *repetition*, not a free lunch.**

---

## 6. Landing order (physics-first, cache-second, AI-last)

1. **Leg 1, swept shutter** — no AI, no cache. Replace `subframeCount` accumulation with swept coverage on translation-only insertions. Verify T1. *This ships alone and is already a win.*
2. **T6, exact reprojection audit** — prove plan-derived motion vectors match `prevDelta`. Cheap, decides whether Legs 2–3 have their anchor.
3. **T2, event sparsity measurement** — *no product code.* Decide if Leg 2 exists.
4. **Leg 2, event-sourced invalidation** — extend the dirty/seat AABB contract to the whole timeline. Verify T2/T5.
5. **Leg 3, transport compiler + learned delta** — build the time-indexed field, add the bounded inter-event residual predictor. Verify T3/T4.
6. **Leg 4, speculative playhead** — prefetch along the tracked playhead. Pure optimization, last.

---

## 7. One-sentence version

> **CHRONOS: the timeline is not frames to be rendered, it is a known curve through a scene — so sweep the shutter analytically, invalidate only what each brick's landing disturbs, compile the clip's transport once, and make playback the decompression of a converged field rather than the sampling of a noisy one.**

---

## 8. Appendix — CANDELA × CHRONOS at a glance

| | CANDELA (V9) | CHRONOS (V10) |
|---|---|---|
| Axis | **space** (light transport) | **time** (trajectory) |
| Reframe | split the operator, sample only the residual | compile the clip, decompress playback |
| "1 spp" means | one ray on a residual 64× smaller | 64 spp paid once, amortized over replays |
| Kills | sampling variance | redundant recomputation + subframes |
| Fails when | scene class stops being canonical (`‖Kᵣ‖` large) | trajectory stops being known (free exploration) |
| First experiment | instrument `‖Kᵣ‖/‖K‖` | swept-shutter vs 32-subframe oracle |
| Shared ground | world-space committed field | world-space committed field, now with a t axis |
