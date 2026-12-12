# Moving-camera GI blotch reduction (cost-aware) — findings

**Scope:** read-only review of `native/render/shaders/rtpt_world.metal` (4208 L) and `native/render/src/metal/world_rtpt.mm` (2591 L) at current HEAD. No files under `native/` modified. No build run (baseline numbers taken from the task brief).

**Problem (from brief):** Sponza 1080p, moving camera, traced-HDR (flag 2048) sky light. Blotch = mean |blur13x13(frame - converged ref)| on 0..255 luma (lower better). Under uniform sky blotch is unchanged => blotches are visibility (sky-vs-wall) noise, not HDR importance. Current default (moving, `fullGi = stillFrames <= 1`): up to 2 adaptive diffuse GI rays/pixel (`BM_WR_ADAPTIVE_RAYS`, default 2) + 4 a-trous passes. ~12 ms total (GI ~1.5 ms/ray-set, Temporal ~0.65, Atrous ~2.7 for 4 passes, Direct ~2.3, TAAU ~1.3). Original quarter-res 1spp/4 passes: 9.36 ms, blotch 2.13/4.58 (slow/fast). Outside full-res 2x2-strata rewrite at ~same cost: 1.43/2.81 (the "free" reference).

**What failed (do not retry without new evidence):** longer diffuse history while moving (-8% only, history already 99% valid on slow pan); jittered SHaRC lookup at bounce hits (0); SHaRC as direct screen-pixel prior (worse, 2.49, cache too coarse); ReSTIR GI temporal+spatial (correlated blotches; +4 ms; best 1.39; with final vis too dark, without leaks); MetalFX denoiser (slower, worse).

**Reading guide:** "GI ray" below means the `wrTraceGi` diffuse bounce ray (the expensive one: HW RT traversal + `wrShadeBounceHit`). Line refs are to the current files noted above.

---

## Ranked ideas (by blotch-reduction per ms, best first)

| # | Idea | Est. ms (1080p) | Blotch (slow) | Ratio | Risk |
|---|---|---:|---:|---:|---|
| 1 | Spatiotemporal blue-noise / 4x4 strata sequence (replace per-pixel R2) | 0 | -0.10 to -0.25 | ∞ | Low |
| 2 | Make the 2nd adaptive ray use complementary strata (not RNG) | 0 | -0.05 to -0.15 | ∞ | Low |
| 3 | Anti-firefly / luma clamp on `diffuseOut` before temporal (moving) | 0 | -0.05 to -0.15 | ∞ | Low |
| 4 | Disocclusion seed: 3x3 spatial prefilter when `!validHistory` (moving) | +0.02 | -0.10 to -0.25 (fast-pan helps) | high | Low |
| 5 | Cheapen a-trous: drop pass 3 (step 8) on motion, keep 3 passes | -0.5 to -0.7 | +0.05 to +0.15 | (saves) | Low |
| 6 | Cheaper a-trous kernel: 5-tap (cross) for pass 2/3 instead of 3x3 | -0.4 to -0.7 | +0.02 to +0.08 | (saves) | Low |
| 7 | Variance-guided a-trous step schedule (skip wide pass when var low) | -0.2 to -0.6 | ~0 | (saves) | Med |
| 8 | Motion-aware variance estimate (keep spatial var, don't over-tighten sigma) | 0 | -0.05 to -0.10 | ∞ | Low |
| 9 | Temporal alpha by confidence (hLen/variance) instead of flat 0.10 floor | 0 | -0.05 to -0.12 | ∞ | Med |
| 10 | Half-res a-trous for diffuse (bilateral upsample), full-res edge-stop | -0.8 to -1.3 | +0.05 to +0.20 | (saves) | Med |
| 11 | ReBLUR-style diffusive history fix (1-frame spatial blur on disocclusion) | +0.05 | -0.10 to -0.20 (fast) | med | Med |
| 12 | Shorten bounce ray / cache-terminate secondary hit (ray-cost cut) | -0.1 to -0.4 | ~0 to +0.05 | (saves) | Med |
| 13 | 4x4 strata over 16 frames (explicit) + per-frame phase rotation | 0 | -0.10 to -0.30 | ∞ | Low |
| 14 | Use `wrR2` with per-block-per-frame Owen-scrambled index (rank-1 style) | 0 | -0.05 to -0.15 | ∞ | Low |
| 15 | Reduce adaptive-ray trigger (raise settled relVar / lower count on slow motion) | -0.5 to -1.5 | +0.10 to +0.40 | tradeoff | Low |

> Notes: blotch deltas are estimates relative to current default (slow 0.89 / fast 1.75) unless stated; they must be measured with `blotch_metric.py` on the slow/fast pan captures the brief specifies. "∞" = cost-neutral/negative and expected blotch down.

---

## 1. Spatiotemporal blue-noise / 4x4 strata sequence (cost-free)
**What.** Replace the per-pixel Cranley-Patterson R2 jitter (`wrR2`, `rtpt_world.metal:135-142`) used inside `wrMovingGiSample` (`rtpt_world.metal:1706-1714`) with a spatiotemporally blue-noise (STBN) sample index per (pixel, frame), keeping the existing 2x2 stratum/lane layout. Concretely: pick the within-stratum offset from a small tiled STBN texture or a hashed Owen-scrambled Sobol/LDS index whose low-discrepancy property holds over the 4-frame stratum cycle AND is blue over screen space.

**Why here.** Current `wrMovingGiSample` stratifies 4 hemisphere strata across a 2x2 block and cycles them in 4 frames (`stratum = (lane ^ scramble ^ frame) & 3`). That gives good per-block coverage (this was the big free win). But the *within-stratum* point is `wrR2(frame, pixel)` — a Weyl/R2 sequence shifted by a per-pixel hash. R2 is low-discrepancy over samples but the per-pixel hash is white in screen space, so neighbouring pixels' jitter correlates into low-freq clumps that the a-trous then smears into blotches. STBN (Wolfe et al.) makes the error blue in (x,y,frame) so the same a-trous removes it much more effectively; it is the standard drop-in for 1spp path tracers (NRD/ReBLUR sample guidance, UE/Lumen, Spatiotemporal Blue Noise textures).

**Exact place.** `wrMovingGiSample` (`rtpt_world.metal:1706-1714`): keep `lane/stratum` computation; replace `wrR2(frame, pixel)` with `stbn2(pixel, frame)` (a 128x128 blue-noise texture fetch or a Morton-scrambled hash). Also the fallback `wrR2(u.size.z * 4u, dst)` for the non-fullGi path (`rtpt_world.metal:1842`, 1900 area) can use the same. No host change unless using a texture (then bind a small RG8 texture).

**Expected ms change.** ~0 ms (one texture read or a few ALU ops replace a few ALU ops). No extra rays/bandwidth.

**Risk.** Low. Same stratification/coverage; only the noise spectrum changes. Must verify no structured pattern on slow pan (blue-noise tiles can reveal tiling if period too small — use 128x128 and scramble per frame).

**Minimal experiment.** Add `BM_WR_STBN=1` env to switch `wrMovingGiSample` to a 64x64 hashed blue-noise offset (no texture asset: use a precomputed uint constant array or PCG-hash-to-blue-noise approximation) while keeping 2x2 strata identical. Capture slow/fast pan, run `blotch_metric.py`. Compare blotch & mean (mean must stay within ~0.2).

**Prior art.** Wolfe et al., "Spatiotemporal Blue Noise Masks" (EA SEED / NVIDIA) https://developer.nvidia.com/blog/rendering-in-real-time-with-spatiotemporal-blue-noise-textures-part-1/ and part 2; https://eheitzresearch.wordpress.com/762-2/ (Heitz low-discrepancy + blue noise); EA GDC "Rendering Physically Correct and Visually Pleasant" notes on STBN for denoisers.

## 2. Complementary-strata 2nd adaptive ray (cost-free, better coverage)
**What.** When `nRays > 1` (`wrTraceGi`, `rtpt_world.metal:1832-1902`), make ray 1 sample the *opposite* stratum in the same 2x2 set instead of `fract(rGi + rng.next())` (current line 1843-1844). E.g. `stratum2 = stratum ^ 3u` (or ^1/^2) with its own within-stratum jitter, so the two rays together cover 2 of 4 strata deterministically per frame, per pixel.

**Why here.** The adaptive path fires 2 rays on noisy/unsettled pixels (the exact pixels that blotch). The 2nd ray currently uses a random offset (`rng.next()`), which can land near ray 0 and wastes the extra 1.5 ms of traversal. Complementary stratification guarantees the two samples are in different hemisphere quadrants, cutting variance of the visibility estimator (this is exactly the 2x2-strata insight extended to the multi-ray case). Because the pixel is already paying for 2 rays, making them stratified is free.

**Exact place.** `wrTraceGi` loop `rtpt_world.metal:1842-1858`: compute `rGi0 = wrMovingGiSample(gid,u.size.z)` for r==0; for r==1 compute `rGi = wrMovingGiSample(gid, u.size.z ^ 2u)` or directly flip the stratum bits (`stratum ^ 3u`) and re-jitter. Keep `nRays` logic unchanged.

**Expected ms change.** 0 ms (same ray count).

**Risk.** Low. Slightly more structured per-frame pattern but scramble (`ptHash` over block+frame) already decorrelates; verify no banding. Mean must not change (both are unbiased cosine samples).

**Minimal experiment.** Gate with `BM_WR_RAY1_COMPLEMENT=1`. Measure slow/fast blotch vs default (adaptive 2 rays). Expect blotch drop at identical ms.

**Prior art.** Stratified hemisphere sampling (Shirley/Chiu 97); per-pixel multi-sample stratification as in "Practical Hash-based Owen Scrambling" (Burley, JCGT 2020) https://jcgt.org/published/0009/04/01/; used in Falcor reference path tracer.

## 3. Luma/firefly clamp on moving GI sample before temporal (cost-free)
**What.** Clamp the per-pixel accumulated `diffuse` (and/or `visibleSky`) to a soft max *before* `diffuseOut.write` in `wrTraceGi` (`rtpt_world.metal:1888-1903`), e.g. `diffuse = min(diffuse, float3(kMaxGi));` with `kMaxGi` ~8-16 (linear) or a neighborhood-relative clamp. Currently there is a hard `min(diffuse, 65504)` only (inf guard) and `min(..., 8.0)` only inside bounce shading (`bounceRgb += Ls` clamped at 1853). The raw sky hit (`Ls = wrSampleSky(...)`, 1850) is NOT clamped before accumulation.

**Why here.** Blotches are visibility noise; a single "sun/bright-sky visible" ray that slips through on a mostly-occluded pixel creates a bright outlier that temporal (alpha floor 0.10) and a-trous (color sigma = INFINITY for tracedHdr, line 2566-2575) both spread rather than reject. A-trous has no luminance edge-stop in traced-HDR mode by design (to avoid darkening bias) — so outlier suppression must happen *before* the filter. Clamping the sky contribution (or the total) at a physically-plausible ceiling for the HDR exposure kills single-sample fireflies that become blotches, at zero cost.

**Exact place.** `wrTraceGi` `rtpt_world.metal:1849-1855` (clamp `Ls` when `!gh.hit` to e.g. `min(Ls, float3(16.0f))`) and/or `rtpt_world.metal:1889-1891` clamp `diffuse` to a soft max. Alternatively compute local-neighborhood max in temporal (costlier) — prefer the per-sample clamp.

**Expected ms change.** 0 ms.

**Risk.** Low-med. Too-tight clamp biases bright indirect (sunlit bounce) down; too-loose does nothing. Because this is traced-HDR with exposure 3 and the bounce is already clamped to 8 (`1853`), clamp sky to match (8-16) is consistent. Verify mean luma does not drop (> ~1%).

**Minimal experiment.** `BM_WR_GI_SKY_CLAMP=8` (env -> constant). Run slow/fast pan, compare blotch and mean. If mean drops, raise to 16.

**Prior art.** Firefly clamping in path tracers (PBRT "radiance clamping"); ReLAX/NRD specular/luminance outlier clamp before temporal (NVIDIA NRD docs) https://github.com/NVIDIA-RTX/NRD.

## 4. Disocclusion spatial seed (small cross bilateral) when history invalid (cost ~0)
**What.** In `wrSvgfTemporal` (`rtpt_world.metal:2741+`), when `!validHistory` for a diffuse pixel on a moving frame (`!still`), instead of seeding `dOut/kOut` from the raw 1-2spp sample alone (line ~2942 `dOut = dCur` / the initial `dOut=dCur` at 2937), blend in a small 3x3 geometry-aware average of `diffRaw/skyRaw` neighbours (same surface test as the existing 3x3 blocks use). This is the "disocclusion fix" / history-repair step.

**Why here.** Disocclusions (and the moving alpha floor 0.10) force pixels to lean on the current-frame sample; a 1-2spp visibility sample is a hard 0/1-ish sky bit => blotch. A cheap 3x3 bilateral (plane+normal, like the glass 3x3 already in the shader at 2816-2833) reduces variance of the seed by ~4-6x at negligible cost and gives the a-trous a much better starting point. NRD ReBLUR does a "pre-blur" / diffusive blur on disoccluded areas; this is the minimal inline form.

**Exact place.** `wrSvgfTemporal`, around the block that sets `dOut = dCur` when not valid / moving (`rtpt_world.metal:2925-2955`). Add: if `(!validHistory || hLen.x < 2.0f) && !still && (kind==1u||kind==3u)` gather 3x3 of `diffRaw` (and `skyRaw`) with `wrSameOpaqueSurface` / plane test (reuse `footprint`, `sigmaPlane`), compute mean, set `dCur/kCur` (or `dOut`) to that mean, and mark moments with higher variance. Reuse the existing 3x3 pattern used for glass moments (2816-2834) / floor (2930-2950).

**Expected ms change.** +0.02-0.05 ms (a few extra texture reads in the disocclusion branch only; disocclusions are a small fraction, but branch is per-pixel — still cheap vs a-trous).

**Risk.** Low. Only touches disoccluded/young-history pixels; validated pixels keep history. Over-blur across edges prevented by plane/normal test. Verify fast-pan blotch (the case that partly measures disocclusion).

**Minimal experiment.** Gate with `BM_WR_DISOCC_SEED=1`. Compare fast-pan blotch specifically; slow pan should be unchanged.

**Prior art.** NVIDIA ReBLUR (NRD) "diffuse/specular pre-blur" and disocclusion history fix https://github.com/NVIDIA-RTX/NRD/blob/master/Shaders/Include/REBLUR_Common_DiffuseSpatialFilter.hlsl; SVGF disocclusion handling (Schied et al. 2017) https://research.nvidia.com/publication/2017-07_spatiotemporal-variance-guided-filtering-real-time-reconstruction-path-traced.

## 5. Drop a-trous pass 3 (step 8) on motion (save ~0.6 ms)
**What.** Reduce moving a-trous extra passes from 3 to 2 (`steps 2,4` only), i.e. default `BM_WR_ATROUS_MOVING=2` instead of 3. Keep 4 passes when still.

**Why here.** Host `world_rtpt.mm:2197-2205` runs `atrousExtra = (stillFrames <= 1u) ? atrousMoving : 3` with default 3, so moving does step-1 (in `wrSvgfAtrous`) + steps 2,4,8 (3 extra in `wrSvgfAtrousDiff`). The step-8 pass expands footprint to ~17px radius but at that width the bilateral weights (`sigmaPlane` fixed, `sigmaWorld = 0.08*viewDist*step`) become dominated by distance/plane falloff and contribute little on Sponza's tight geometry, while still costing a full-res dispatch (~0.6-0.9 ms at 1080p per pass per profile). The big blotch win came from 1->4 passes overall (1.43->1.04) but the marginal of the 4th (step 8) is the smallest.

**Exact place.** `world_rtpt.mm:2197-2205` (`atrousMoving` default). Alternatively clamp to 2 when moving and keep env override.

**Expected ms change.** -0.5 to -0.8 ms.

**Risk.** Low. Slightly more residual low-freq blotch on large flat surfaces (Sponza floor/ceiling). Easy A/B with `BM_WR_ATROUS_MOVING=2`.

**Minimal experiment.** Run with `BM_WR_ATROUS_MOVING=2` vs 3 on slow/fast pan; record blotch and ms (BM_RTPT_PROFILE=1). Accept if blotch rises <0.08 for >0.5 ms saved.

**Prior art.** A-trous wavelet filter step schedule (Dammertz et al. 2010 "Edge-Avoiding A-Trous"); SVGF uses 5 iterations at 1,2,4,8,16 but real-time engines (Falcor SVGF, NRD) tune count by variance.

## 6. 5-tap cross kernel for wide a-trous passes (save ~0.4-0.7 ms)
**What.** In `wrSvgfAtrousDiff` (`rtpt_world.metal:3216+`), passes at step>=4 (passIdx 1,2 => steps 4,8) already use a 5-tap rotated cross for the diffuse/vis path (see lines ~3375-3399: "if (passIdx==0) {9-tap loop} else {5-tap cross/diag}"). The floor branch also uses 5-tap at step>2 (3312-3332). BUT passIdx==0 (step 2) still runs the full 3x3 (9 taps) for diffuse+vis+spec (3345-3415) — and does spec filtering too. For moving, switch step-2 diffuse/vis to 5-tap cross as well, or skip spec on step-2 when moving (spec is already handled).

**Why here.** 9 taps * (texture reads + edge-stop math) vs 5 taps is ~1.8x ALU/bandwidth per pass. On M1 TBDR (tile memory helps) but these are full-res RGBA16F/float reads; halving taps cuts the pass meaningfully. Cross+broad footprint is the classic a-trous trade (edge-avoiding a-trous paper).

**Exact place.** `wrSvgfAtrousDiff` `rtpt_world.metal:3345` branch: for moving (`u.size.w <= 1u` or an explicit mode bit), use the 5-tap path even for passIdx==0 (step 2) for the diffuse/vis accumulation (keep spec logic but maybe skip spec when moving since spec has its own temporal). Also `wrSvgfAtrous` first pass (3045-3215) is 3x3 — harder to shrink without quality loss on edges.

**Expected ms change.** -0.4 to -0.7 ms (one pass from 9->5 taps).

**Risk.** Med. Slight cross-shaped artifacts on very noisy frames; diagonal energy missed (mitigated because step-1 is full 3x3 and step-4 alternates cross/diag already per `passIdx&1u` at 3388). 

**Minimal experiment.** Force passIdx==0 to use 5-tap cross; compare blotch/ms.

**Prior art.** Dammertz et al. 2010; SVGF implementation (NVIDIA Falcor) uses 5-tap in wide passes; "A Fast Adaptive Sampling" variants.

## 7. Variance/settled-gated wide a-trous (save ~0.2-0.6 ms)
**What.** Skip step 4 and/or step 8 per-pixel (or per-tile) when `diffVar` is already low / `hLen` settled enough. Early-out: `if (diffVar < kVarEps && hLen.x > 4.0f) { diffOut.write(dCenter,gid); ... return; }`.

**Why here.** `wrSvgfAtrousDiff` already reads `momentsIn`/`hLenIn` and computes `diffVar` (`rtpt_world.metal:3340-3355`). Many pixels settle quickly (direct-lit areas); running step 4/8 on them wastes bandwidth and can over-blur. SVGF/A-SVGF gate filter radius on variance.

**Exact place.** `wrSvgfAtrousDiff` after `diffVar`/`hLen` load (`~3340-3365`): conditional early write-through for passes with `step >= 4`.

**Expected ms change.** -0.2 to -0.6 ms scene-dependent (Sponza has large smooth areas but also many occluded crevices).

**Risk.** Med. Per-pixel early return is cheap but causes divergence; better as a tile-level skip (but tiles are 8x8 fixed). Per-pixel is fine on M1 (SIMD divergence within threadgroup small for this pattern). Risk of leaving small blotches in "almost settled" pixels.

**Minimal experiment.** Add `BM_WR_ATROUS_SKIP_SETTLED=1` gating step>=4 when `diffVar < 0.002 && hLen.x > 6`. Measure ms and blotch.

**Prior art.** SVGF (Schied 2017) variance-guided kernel; A-SVGF (Schied 2018) adaptive iterations; Falcor SVGF `gIterations`.

## 8. Motion-aware variance (don't let moving variance collapse the sigma wrong) (cost-free)
**What.** When `!still` (moving), inflate/hold the variance used for diffuse filtering so sigma doesn't shrink in a misleading way. Currently `filterScaleD = (u.size.w > 1u) ? saturate(14.0f / stillF) : 1.0f;` (used in both atrous passes, e.g. 3118, 3336) — on moving (`size.w<=1`) this is 1.0, good. But `sigmaDiff = wrDiffuseFilterSigma(dLumC, diffVar, hLen.x, tracedHdr)` (`wrDiffuseFilterSigma` at 2557-2575) returns INFINITY for tracedHdr regardless of variance. That means for traced HDR there is *no luma edge stop at all* (intentional anti-darkening). The variance is also accumulated in temporal (`mOut.xy = mix(mPrev.xy, curDM, aD)` with aD>=0.10 moving). 

The actionable tweak: during motion, bias `moments`/variance toward the spatial variance estimate (the 3x3 one computed for glass at 2816-2834, and floor prefilter uses neighborhood) so the a-trous has a sane `diffVar` for *non-tracedHdr* paths and for any future luma gating; and for tracedHdr, use variance to modulate `sigmaWorld`/`sigmaPlane` width (wider when variance high) rather than luma sigma. Specifically in `wrSvgfAtrous`/`wrSvgfAtrousDiff`, scale footprint by `(1 + k*sqrt(diffVar))` when moving.

**Why here.** Moving pixels have hLen capped at 20 and alpha>=0.10, so moments lag. A blotch (high local variance) should widen spatial support; a stable area should not. This is the SVGF idea applied to the motion case.

**Exact place.** `wrSvgfAtrous` ~3160-3175 and `wrSvgfAtrousDiff` ~3355-3370: compute `sigmaWorld`/`sigmaPlane` with a variance factor when `u.size.w <= 1u`. E.g. `float varW = 1.0f + 2.0f * sqrt(diffVar + 1e-4f); sigmaWorld *= varW;` (clamped).

**Expected ms change.** 0 ms.

**Risk.** Med (can over-blur edges / increase bleeding if plane sigma widened too). Keep plane sigma fixed (it is geometric) and only widen `sigmaWorld` or kernel weight floor.

**Minimal experiment.** Widen only `sigmaDiff`-equivalent spatial radius factor on moving via env; confirm blotch down and no darkening (mean unchanged).

**Prior art.** SVGF (Schied 2017) variance-guided filter width; A-SVGF https://cg.ivd.kit.edu/publications/2018/adaptive_temporal_filtering/adaptive_temporal_filtering.pdf.

## 9. Confidence-based temporal alpha (cost-free)
**What.** Replace the moving floor `aD = max(1.0f / hLen.x, 0.10f)` (`rtpt_world.metal:2964-2968`) with an alpha that also considers variance/disocclusion confidence: keep 0.10 floor only when variance is high, but allow faster settling (lower alpha / higher hLen growth) when the new sample agrees with history. E.g. `float rel = abs(dLum - wrDiffuseFilterLuma(dPrev,tracedHdr)) / max(wrDiffuseFilterLuma(dPrev,tracedHdr),1e-3); float aD = clamp(mix(0.05, 0.25, rel), 1.0/hLen.x, 0.25);`

**Why here.** The brief notes "longer diffuse history while moving (-8% only; history is kept, 99% valid on slow pan)". So history is *valid* but alpha is clamped high (0.10) => it keeps 10% of noisy current sample even when stable. A confidence-aware alpha (small when consistent, large when changed) accumulates more on stable slow-pan pixels (exactly the measured case) without increasing lag on real changes. This is the "anti-lag / antilag alpha" used in NRD/ReBLUR.

**Exact place.** `wrSvgfTemporal` moving branch `rtpt_world.metal:2959-2975` (diffuse) and 2985-3025 (spec). 

**Expected ms change.** 0 ms.

**Risk.** Med. Can introduce ghosting/lag on lighting changes (but moving camera + static HDR = lighting changes only from parallax; reprojection handles geometry). Must check fast pan disocclusion (should not smear).

**Minimal experiment.** Log `aD` distribution; then try confidence alpha gated on `validHistory && hLen.x>2`. Measure slow-pan blotch (target the reported -8% ceiling to beat it).

**Prior art.** NRD ReLAX/REBLUR antilag and "responsiveness" https://github.com/NVIDIA-RTX/NRD; "Temporal Gradient-Domain Path Tracing" style history confidence; A-SVGF temporal accumulation factor.

## 10. Half-res diffuse a-trous (reconstruct at full res) (save ~0.8-1.3 ms)
**What.** Run the expensive diffuse a-trous passes at half resolution (or run step4/8 at half res) over a downsampled diff/hLen/moments+gPosId/norm guide, then bilateral-upsample to full res (like `wrUpsampleGi` does, but for filtered diffuse). Keep step 1 at full res for edge detail.

**Why here.** A-trous is 2.7 ms for 4 passes at 1080p. Diffuse GI is low-frequency by nature (cosine lobe). NRD ReBLUR runs spatial filtering in a checkerboard/half-res aware way; many engines blur diffuse at lower res. The upsampler already exists (`wrUpsampleGi`, 1904-1995) with plane/normal/depth weights — same pattern applies.

**Exact place.** New pass or modify `wrSvgfAtrousDiff` dispatch in `world_rtpt.mm:2235-2275` to dispatch half-res for p>=1, writing to half-res textures; add an upsample combine pass (or reuse `wrUpsampleGi` logic). Shader side add a `wrUpsampleDiff` kernel.

**Expected ms change.** -0.8 to -1.3 ms.

**Risk.** Med-high (more plumbing; risk of bleeding across thin geometry if upsample guide mismatches; half-res loses small occlusion). Needs careful bilateral weights.

**Minimal experiment.** Quick hack: dispatch step4/8 at half grid by halving `traceGrid` and adjusting reads (scale gid*2), output to full res with 2x2 write — crude but measures cost.

**Prior art.** ReBLUR hierarchical spatial filtering (NRD) https://github.com/NVIDIA-RTX/NRD; FidelityFX Brixelizer GI denoiser half-res; "Hybrid Rendering for Real-Time Ray Tracing" (Barré-Brisebois et al., EA SEED).

## 11. ReBLUR-style diffusive history fix (disocclusion blur) (+0.05 ms, helps fast pan)
**What.** When disocclusion detected (history invalid / hLen very small) and moving, run a small diffusive blur that pulls from nearby valid history / current filtered neighbors over a few iterations (or one wider tap) instead of keeping raw sample. NRD's "history fix" diffuses valid samples into disoccluded regions.

**Why here.** Fast-pan blotch (1.75) is partly disocclusion (per brief). Current code seeds disocclusion from SHaRC (only non-tracedHdr path, 2920-2931) or raw sample. In tracedHdr mode (our case) the SHaRC seed is disabled (`if (!tracedHdr && !validHistory ... )` line 2922) — so disocclusions get pure noisy raw sample. That is a big hole.

**Exact place.** `wrSvgfTemporal` `rtpt_world.metal:2920-2935`: in tracedHdr mode, when `!validHistory && !still`, do a 3x3/5x5 bilateral gather of `diffHistPrev` reprojected neighbours more permissively (or gather `diffRaw` spatially as in idea 4) to seed. Also consider a 1-pass "history fix" after temporal: for pixels with low hLen, blur diffHistOut with hLen-weighted bilateral.

**Expected ms change.** +0.03 to +0.08 ms.

**Risk.** Med (can blur across disocclusion boundaries; needs normal/plane test). 

**Minimal experiment.** Enable spatial diffRaw seed for tracedHdr disocclusions (remove `!tracedHdr` gate but keep geometric tests) — 1-line change, measure fast pan.

**Prior art.** NRD ReBLUR history fix https://github.com/NVIDIA-RTX/NRD; ReSTIR GI temporal reuse fallback.

## 12. Shorten GI ray / SHaRC-terminate on hit (save ~0.1-0.4 ms)
**What.** For the diffuse GI bounce, limit ray distance and/or terminate shading at the SHaRC hit by distance: if the hit is far and SHaRC has a confident value, use SHaRC directly without full `wrShadeBounceHit` (which does material eval + shadow ray + env). Also consider `tMax` cap proportional to scene scale.

**Why here.** `wrShadeBounceHit` (called at 1852-1853) shades the bounce hit fully (expensive: shadow rays/material). SHaRC already stores irradiance at hit locations (`wrSharcQuery` exists, and `wrShadeBounceHit` likely consults it). A confidence-based early-out ("if SHaRC cell has >=N samples, return cached radiance") avoids bounce shading cost on stable distant hits. Moving frames already update cache (`doCacheUpdate`).

**Exact place.** Inside `wrShadeBounceHit` (rtpt_world.metal ~1405+; not fully read here but called at 1852) — add early return when `sharcResolved` query confidence is high. Also `wrTraceGi` 1846: set a reasonable `tMax` (currently unlimited through `wrTraceGiCutout`).

**Expected ms change.** -0.1 to -0.4 ms (depends on hit rate / cache warmth).

**Risk.** Med. Can stale-light moving objects (but SHaRC decays; and we are in a static scene moving camera). May reduce bounce detail.

**Minimal experiment.** In `wrShadeBounceHit`, if SHaRC query returns valid with count/confidence above threshold, return it and skip shadow/material eval. Measure GI ms and blotch/mean.

**Prior art.** SHaRC (ReSTIR GI / NVIDIA SHARC) https://github.com/NVIDIA-RTX/SHARC; "World-space spatiotemporal reservoir reuse" cache termination.

## 13. 4x4 strata across 16 frames (explicit extension) (cost-free)
**What.** Extend the 2x2/4-strata scheme to 4x4/16 strata: `lane = (pixel.x & 3) | ((pixel.y & 3) << 2); stratum = (lane ^ scramble ^ frame) & 15;` and map stratum to a 4x4 subcell. Cycle completes in 16 frames instead of 4.

**Why here.** Current 2x2 covers the hemisphere in 4 frames per 2x2 block — good. But neighbouring 2x2 blocks share the same 4-frame cycle structure (only scrambled), so low-freq correlation persists across blocks. A 4x4 makes each pixel's stratum unique over a larger spatial tile and 16-frame period, reducing structured low-freq noise that survives temporal blend. Same cost.

**Exact place.** `wrMovingGiSample` `rtpt_world.metal:1706-1714`.

**Expected ms change.** 0 ms.

**Risk.** Low-med. Longer cycle (16 frames) means a given pixel waits longer to revisit a stratum — but with temporal accumulation (hLen up to 20) this is fine. Verify on slow pan.

**Minimal experiment.** Change mask/shift to 4x4; compare blotch.

**Prior art.** Interleaved Gradient Noise / stratified sampling; Heitz "A Low-Discrepancy Sampler that Distributes Monte Carlo Errors as a Blue Noise in Screen Space" (2019) https://eheitzresearch.wordpress.com/762-2/.

## 14. Owen-scrambled rank-1 / Sobol per-pixel (cost-free)
**What.** Replace `wrR2(frame, pixel)` with an Owen-scrambled Sobol 2D sample (or rank-1 lattice with Owen scramble) indexed by `(frame, pixelHash)`. Gives better low-discrepancy progression over the frame sequence than R2-with-white-hash.

**Why here.** `wrR2` (`rtpt_world.metal:135-142`) is Cranley-Patterson rotated R2 — decent 1D/2D LD but the hash scramble is white per pixel. Owen scrambling preserves LD properties while blue-noising the error across pixels (Burley). This is the mathematically principled version of idea 1.

**Exact place.** `wrR2` or a new `wrLdSample(pixel,frame)` used by `wrMovingGiSample` and other sampling sites.

**Expected ms change.** 0 to +0.01 ms (a few more ALU for Owen scramble).

**Risk.** Low. Pure sampling replacement.

**Minimal experiment.** Implement hash-based Owen scramble (Burley 2020) for 2 dims; A/B.

**Prior art.** Burley "Practical Hash-based Owen Scrambling", JCGT 2020 https://jcgt.org/published/0009/04/01/; Heitz & Belcour 2019.

## 15. Tune adaptive-ray trigger to save ms (tradeoff)
**What.** Lower adaptive ray cost: default `kWrAdaptiveGiRays` is 2 (and brief shows 2). Make the "2 rays" case rarer by tightening the condition: e.g. only fire 2 rays when `hLen < 4` (not 6) or `relVar > 1.0` (not 0.5), or make the half case `nRays = 1` more often. Alternatively cap to 1 ray but pair with idea 1/4 to recover blotch.

**Why here.** Extra ray is the dominant cost (+~1.5 ms). The table shows adaptive 2 rays + 4 passes gives 0.89 but costs ~12 ms vs 10.6 for 1 ray + 4 passes (0.15 blotch for +1.4 ms = 0.11 blotch/ms) — marginal. If ideas 1-4 recover ~0.1-0.2 blotch for free, you can drop back to 1 ray and net win.

**Exact place.** `wrTraceGi` `rtpt_world.metal:1826-1841` (adaptive decision) and host constant `BM_WR_ADAPTIVE_RAYS`.

**Expected ms change.** -1.0 to -1.5 ms when dropping to 1 ray.

**Risk.** Low to tune; blotch rises if used alone. Best as part of combined plan.

**Minimal experiment.** `BM_WR_ADAPTIVE_RAYS=1` with/without idea 1.

**Prior art.** EA GIBS adaptive sampling heuristic; SVGF-driven adaptive sampling.

---

## Code pointers (exact)

- **GI sampling:** `wrMovingGiSample` `rtpt_world.metal:1706-1714` (2x2 strata, scramble, `wrR2`). Used by `wrTraceGi` at 1842 and 1900.
- **GI trace:** `wrTraceGi` kernel `rtpt_world.metal:1736-1915`. Full-res moving path: `fullGi = u.size.w <= 1u` (also host 2013). Adaptive rays 1826-1841 (`kWrAdaptiveGiRays` define 1758-1766, default 2). Ray loop 1842-1887; sky clamp missing (1850) but bounce clamped 1853. Writes `diffuseOut/skyOut` 1889-1914.
- **RNG / LD:** `wrR2` 135-142 (Cranley-Patterson + R2 Weyl), `wrGiCheckerPhase` 1700-1703.
- **Temporal:** `wrSvgfTemporal` 2741-3005+. History validation/reprojection 2856-2895 (`wrPrevTraceUv` 642, `wrSameHistorySurface` 661). Disocclusion seed (non-tracedHdr SHaRC only) 2920-2931. Floor prefilter 2933-2955. Moving alpha floor `max(1/hLen, 0.10)`, cap 20 at 2964-2969. Variance/moments 2942-2958, 2972-2975.
- **A-trous pass 1:** `wrSvgfAtrous` 3045-3215 (step 1, 3x3, joint diff+spec+vis; spec 3x3 denoise for glass/rough). `filterScaleD` 3118.
- **A-trous passes 2-4:** `wrSvgfAtrousDiff` 3216-3460. step from `u.params.y & 0xFFFF` (3226). `filterScaleD` 3336. 3x3 for step<=2 (passIdx==0 path 3345-3435) and 5-tap cross/diag for step>2 (3387-3415). Floor 3283-3333.
- **Filter sigma:** `wrDiffuseFilterLuma/Sigma` 2551-2575 — **tracedHdr returns INFINITY sigma (no luma edge-stop)**.
- **Host dispatch:** moving/fullGi decision 2013; a-trous moving count 2197-2205 (`BM_WR_ATROUS_MOVING` default 3); pass loop 2235-2275. GI dispatch 2020-2055.
- **Upsample (quarter-res only):** `wrUpsampleGi` 1904-1995 (not used when fullGi).
- **Bounce shading:** `wrShadeBounceHit` 1405 (definition; shading bounce hit, consults SHaRC) used at 1852.

---

## Top-3 recommended plan

### Plan A (cost-free, lowest risk) — target: ~0.75 slow / ~1.55 fast at ~12 ms
1. **Idea 2 (complementary 2nd ray)** — 1-line change in `wrTraceGi` ray loop (1843-1844). Zero risk, free stratification of the ray you already pay for.
2. **Idea 1/13 (better strata/STBN within-stratum jitter)** — replace `wrR2` use in `wrMovingGiSample` with hashed Owen-scrambled / blue-noise offset (keep 2x2 strata). Zero cost.
3. **Idea 3 (sky firefly clamp)** — clamp `Ls` on sky hit in `wrTraceGi` (1850) to 16.0. Zero cost, prevents outliers a-trous can't reject (sigma=INFINITY).

*Verify after each with the slow/fast pan captures + `blotch_metric.py`; confirm mean luma drift < 1%.*

### Plan B (cost-negative, keep blotch ~same) — target: ~10.8-11.2 ms at blotch <=0.95
1. Ship Plan A first (free blotch win).
2. **Idea 5** drop to `BM_WR_ATROUS_MOVING=2` (step 8 removed) — saves ~0.6 ms; accept small blotch rise.
3. **Idea 6** make step-2 (passIdx==0 in diff) use 5-tap cross for diff/vis when moving — saves ~0.4 ms.

### Plan C (bigger cut, moderate work) — target: ~10.5 ms at blotch <=0.9
Plan B + **Idea 4/11** disocclusion spatial seed in tracedHdr (fix the `!tracedHdr` SHaRC-seed gate at 2922 for moving disocclusions by seeding from 3x3 diffRaw) to recover fast-pan blotch lost by cheaper filtering; + **Idea 9** confidence alpha to beat the "-8% history didn't help" result on slow pan.

**Measurement protocol (per experiment):**
```sh
cd /Users/mac/Projects/BrickMotion-Studio/native/build
BM_RTPT_PROFILE=1 BM_WR_ATROUS_MOVING=3 \
  render/bmshot "/Volumes/Shahzaib SS/BrickMotion-test-models/khronos-bench/Sponza/Sponza.gltf" \
  --out /Users/mac/Projects/BrickMotion-Studio/research_notes/Moving\ blotch\ cost/shot.png \
  --size 960x540 --eye -6,1.6,0 --target 12,4,0 --fov 65 \
  --hdr /Users/mac/Projects/BrickMotion-Studio/public/hdri/venice_sunset_1k.hdr \
  --exposure 3 --bench 2400
# then score with research_notes/Moving blotch cost/blotch_metric.py against refs in the scratchpad rec/
```
Capture both slow and fast pan; report mean luma to guard against darkening/bias.

**Overall note:** the single biggest lever remains sample quality per ray (ideas 1-3 are free) because the traced-HDR a-trous intentionally has no luma edge-stop (`sigmaDiff=INFINITY`), so it cannot reject bright outliers — it can only spread them. Fixing outliers at the source (sampling + clamp) gives blotch reduction that filtering cannot.
