# Separate the accumulator, then trace the gloss

The research notes turned up no published comparison between a real-time renderer and a path-traced reference in a closed interior like the Sponza gallery. The surveyed systems are SHARC, NRC, GI-1.0, kajiya, Lumen, DDGI, surfel GI, ReSTIR GI/PT, and the Cyberpunk and Indiana Jones path tracers. All of them trade bias for stability through world caches, feedback multi-bounce, capped reservoirs and clamps, then hide what noise is left behind a neural or SVGF-family denoiser. Our two use cases therefore need different answers. **The export path can converge to Cycles, but only if its accumulated signal is kept free of filtering, clamping, upsampling and prefiltered approximations.** In practice that means a raw full-resolution fp32 accumulator, a denoiser used only for display and faded out as samples grow, and traced rough reflections in place of the prefiltered environment, whose 0.66–0.87 energy deficit no number of frames can remove. **The live viewport cannot converge, so it should aim for stable, mean-preserving plausibility.** Measured on this machine, MetalFX's denoised upscaler runs on the M1 Pro under macOS 26.6.2 and costs **about 4.4 ms for 960×540 → 1080p** on zero-filled inputs. OIDN 2.4.1 on Metal costs **64–117 ms per 1080p frame**, which makes it an export finisher only. One premise matters for every decision below: the M1 Pro has **no fixed-function ray traversal**, so new effects must be paid for with fewer or cheaper rays, not more.

## The industry converges on caches and denoisers, not on the reference

The surveyed systems share one design and differ mainly in where they put the bias.

**GI-1.0** (AMD, 2023) pairs 8×8 screen probes with a hashed world cache whose cells grow with distance to about 8 px projected. It costs **1.9–3.4 ms at 1080p** on an RX 6900 XT or RTX 3080. The paper concedes that its feedback multi-bounce works well only when the bouncing surface was visible on screen the previous frame. It also lists one shadow ray per reservoir (a darkening bias) and a light-intensity clamp among its approximations ([GI-1.0](https://ar5iv.labs.arxiv.org/html/2310.19855)).

**kajiya** combines screen-space ReSTIR GI with a clip-mapped irradiance cache and renders a 1080p frame in **8.4 ms on an RX 6800 XT**: about 2.3 ms for indirect diffuse, 2.2 ms for reflections and 0.55 ms for the cache. Its own documentation admits the cache is temporally unstable and leaks below a certain geometric scale ([kajiya](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)).

**Lumen** budgets about 8 ms for GI plus reflections at 1080p on consoles. Its documented failures are leaks through walls thinner than 10 cm, lag after fast camera moves, and no bounce from surfaces that its mesh cards do not cover ([Lumen technical details](https://dev.epicgames.com/documentation/en-us/unreal-engine/lumen-technical-details-in-unreal-engine)).

**Probe and surfel schemes** are stable but coarse. The Chebyshev visibility test that DDGI builds on was described by its authors, in NVIDIA's 2017 light-field-probe slides, as conservative and still leaky ([McGuire GDC17](https://developer.download.nvidia.com/assets/gameworks/downloads/regular/GDC17/McGuire2017LightField-GDCSlides.pdf)). EA SEED's surfel GI amortizes hardware-traced lighting over surfels capped at grid-cell size, which keeps cost predictable but quantizes lighting to that cell ([EA SEED](https://www.ea.com/seed/news/siggraph21-global-illumination-surfels)).

**The Neural Radiance Cache** reports large noise reduction for little added bias, at about 2.6 ms at full HD on an unnamed GPU ([NVIDIA research](https://research.nvidia.com/publication/2021-06_real-time-neural-radiance-caching-path-tracing)).

The least-biased family puts the cache **behind at least one real path segment**, so a BSDF bounce attenuates the cache error before it reaches the eye. Attenuation is not removal, though: some cache bias always remains. SHARC follows this pattern. It never queries at the primary hit and refuses the cache while a segment is shorter than a voxel. A ray-spread rule, `2·len·sqrt(0.5·a²/(1−a²))` above the voxel size, decides when a glossy lobe may terminate into the cache ([SHARC Integration.md](https://github.com/NVIDIA-RTX/SHARC/blob/main/docs/Integration.md)). NRC terminates by path spread in the same way ([NrcGuide](https://github.com/NVIDIA-RTX/RTXGI/blob/main/Docs/NrcGuide.md)). Our cache already belongs to this family, which is the right base.

ReSTIR adds variance reduction on top, and it is the one family with reference error figures. ReSTIR GI reports **9.3× to 166× lower MSE than plain path tracing at 1 spp** ([NVIDIA ReSTIR GI](https://research.nvidia.com/publication/2021-06_restir-gi-path-resampling-real-time-path-tracing)). ReSTIR PT Enhanced (May 2026) is 2–3× faster than ReSTIR PT with lower error, but its project page links no code ([NVIDIA](https://research.nvidia.com/labs/rtr/publication/lin2026restirptenhanced/)). ReSTIR has unbiased modes, but the faster biased 1/M mode over-darkens near geometric discontinuities ([NVIDIA ReSTIR PDF](https://developer.download.nvidia.com/devblogs/ReSTIR.pdf)). According to a search summary of NVIDIA's RTXDI README, which we have not read directly, the SDK's own ReSTIR PT spatial pass carries some bias ([RTXDI](https://raw.githubusercontent.com/NVIDIA-RTX/RTXDI/main/ChangeLog.md)). Reservoir Splatting (2025) forward-projects last frame's paths to fix temporal reuse under camera motion and for sub-pixel geometry ([NVIDIA](https://research.nvidia.com/labs/rtr/publication/liu2025splatting)).

Shipped games finish with heavy reconstruction. Cyberpunk credits ReSTIR GI, radiance caching and DLSS Ray Reconstruction for its image-quality gains at almost no performance cost ([NVIDIA GDC24](https://www.nvidia.cn/on-demand/session/gdc24-gdc1002)). Indiana Jones traces at 1080p internally for 4K output ([NVIDIA dev blog](https://developer.nvidia.com/blog/path-tracing-optimization-in-indiana-jones-shader-execution-reordering-and-live-state-reductions/)).

Radiance cascades match the reference only in 2D, where Holographic RC is reported as visually indistinguishable from it ([Holographic RC](https://arxiv.org/abs/2505.02041)). The first serious world-space 3D variant, Split RC (July 2026), handles diffuse light only and has no reference error we could retrieve ([arXiv 2607.20384](https://arxiv.org/abs/2607.20384)).

The practical target therefore splits in two: **converge when time is free (export), and preserve the mean when it is not (live view)**.

## An M1 Pro pays for every incoherent ray in shader time

M1-family GPUs (Apple7/8) have no traversal unit. Fixed-function traversal arrived with M3, together with a reorder stage that regroups divergent rays ([Apple tech talk 111375](https://developer.apple.com/videos/play/tech-talks/111375/)). Blender keeps MetalRT **off by default on M1/M2** because Cycles' own BVH code is faster without hardware ray tracing ([Blender devtalk](https://devtalk.blender.org/t/cycles-apple-metal-device-feedback/21868?page=22)). CD PROJEKT RED restricts all ray tracing in the Mac port, path tracing included, to M3 and newer chips ([CDPR support](https://support.cdprojektred.com/en/cyberpunk/mac/sp-technical/issue/2897/ray-tracing-on-mac)). Even an M3 Ultra reaches only **50.6 fps at 1440p path traced with MetalFX Auto and frame generation**, and roughly half that without frame generation ([Wccftech](https://wccftech.com/m3-ultra-running-cyberpunk-2077-ultimate-edition-maximum-settings-path-tracing/amp/)).

No public source gives an M1 Pro rays-per-second figure. Our 23–36 ms Sponza frames are the only calibration, and they put us at roughly **0.25–1 incoherent ray per pixel per frame at 1080p30**. That range is an extrapolation, not a measurement; a ray-only timing pass in `bmshot` should replace it.

Before M3, each SIMD-group waits for its slowest traversal. Register allocation is also static, so peak register use in any branch sets occupancy for the whole kernel. Apple illustrates this with a glass-shading branch, and separately shows a register-heavy shader held to about 4 SIMD-groups per core ([tech talk 111375](https://developer.apple.com/videos/play/tech-talks/111375/)). Our **+35%** for tracing dielectric reflections up to roughness 0.5 fits both costs, but that is consistent with the mechanism, not a diagnosis.

Apple's quantified Metal wins are modest but real ([WWDC22 10105](https://developer.apple.com/videos/play/wwdc2022/10105/)):
- per-primitive data for alpha tests gave **10–16%** in Apple's tests;
- refit is up to 38% faster, and parallel acceleration-structure builds up to 2.8× faster;
- overlapping instances add a transform-and-switch cost to every ray.

Non-opaque triangles also return control to the shader on every candidate hit ([WWDC21 10149](https://developer.apple.com/videos/play/wwdc2021/10149/)), which matters for our alpha-tested foliage. Every new traced effect therefore has to be funded by restructuring kernels and masking geometry first.

## Our three measured biases have three different root causes

### The SVGF darkening was a mean-preservation failure, not noise

The darkening from 0.95 to 0.81 over 512 frames has a clear mechanism. SVGF's luminance weight depends on the noisy sample itself, so bright-tail samples are systematically down-weighted. SVGF also writes the first à-trous output back as history, so the bias compounds every frame into a monotone drift ([SVGF preprint](https://cg.ivd.kit.edu/publications/2017/svgf/svgf_preprint.pdf)).

NRD avoids this in three ways ([NRD README](https://github.com/NVIDIA-RTX/NRD)):
- it drives edge-stopping from noise-free guides (normals, depth, roughness, albedo, hit distance);
- it clamps fireflies only against history that is already confident;
- it lets a confidence input, not pixel colour, shorten history.

NRD's ReLAX tracks second moments, as SVGF does, and asks for HDR input capped at about 250. ReBLUR tolerates wider HDR precisely because it does not track them (same source). That matches our finding that the luminance term breaks in HDR.

Removing the edge-stop fixed the symptom. The structural fix is to keep every filter out of the convergent signal. Progressive denoising blends noisy and denoised images per pixel, with a weight that moves to the raw image as samples grow, and the result is asymptotically unbiased ([Firmino et al., EG 2022](https://cseweb.ucsd.edu/~henrik/papers/progressive_denoising.pdf)). NRD ships the simplest version of this as its `REFERENCE` accumulator ([NRD README](https://github.com/NVIDIA-RTX/NRD)).

### The rough-reflection deficit is estimator bias, so accumulation cannot fix it

The 0.66–0.87 of Cycles comes from approximation, not noise. A prefiltered environment probe with specular occlusion cannot know what a reflected ray would hit. In an interior, most of a rough lobe's energy comes from nearby lit geometry, not the sky.

kajiya replaces the probe in **2.2 ms on an RX 6800 XT** ([kajiya](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)):
- half-resolution blue-noise VNDF rays;
- the diffuse GI ray reused above a roughness cutoff;
- temporal reservoirs with M clamped to 8 and no spatial reuse;
- radiance at the hit read from its cache.

It still applies a preintegrated energy term at the end, so most of its gain comes from traced visibility and real radiance, not from the reservoirs.

Every modern denoiser also wants two specular guides: a specular hit distance measured from the primary surface, and a specular albedo that includes Fresnel. They set the reflection blur radius and drive reflection reprojection ([DLSS-RR Integration Guide](https://github.com/NVIDIA/DLSS/blob/main/doc/DLSS-RR%20Integration%20Guide.pdf); [WWDC25 211](https://developer.apple.com/videos/play/wwdc2025/211/)). NRD rates checkerboarded specular at 0.5 ray per pixel as stable, and diffuse as workable at 0.25 ray per pixel with quarter-resolution denoising ([NRD README](https://github.com/NVIDIA-RTX/NRD)). That supports tracing reflections at half resolution rather than at full rate in the live view.

### The cache dip and dark gallery are maturity and leak problems we must diagnose ourselves

The ±3% dip at frames 200–384 and the gallery's 0.92 have candidate causes in the literature, but no diagnosis.

The leading hypothesis is the switch from multi-LOD to a fixed cell size, which removed the coarse distant levels SHARC relies on ([SHARC Integration.md](https://github.com/NVIDIA-RTX/SHARC/blob/main/docs/Integration.md)). Distant queries in the closed gallery now land in sparse fine cells that can be evicted before they mature, which fits both symptoms. Two alternatives also fit:
- SHARC stores radiance as scaled 32-bit integers accumulated with atomics, so the scale can truncate low energy.
- Its capped moving average with stale-frame eviction behaves like a damped iterative solve, which can settle into a slow oscillation ([SharcGuide](https://github.com/NVIDIA-RTX/RTXGI/blob/main/Docs/SharcGuide.md)).

The rim leaks match a case GI-1.0 documents: a dark enclosed hit and a bright exterior hit merge into one cell. GI-1.0 fixes it by adding a "ray length < cell size" bit to the hash key ([GI-1.0](https://ar5iv.labs.arxiv.org/html/2310.19855)). kajiya adds normal-offset lookups, plus a lowest-bounce rank that stops light leaking from outside to inside ([kajiya](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)).

The upsampling leak is a separate issue with a standard fix ([NRD README](https://github.com/NVIDIA-RTX/NRD)):
1. Demodulate diffuse by albedo and specular by preintegrated EnvBRDF.
2. Upsample with taps matched on depth, normal and plane distance.
3. Remodulate at full resolution, so high-frequency albedo never passes through the low-resolution filter.

## Measured denoiser costs on this M1 Pro set the live/export split

All figures in this section were **measured on this machine** (M1 Pro, macOS 26.6.2, build 25G83).

A search summary of Apple's feature-set table lists MetalFX denoised upscaling under Apple9 (M3 and later); we did not fetch the table itself ([Apple feature sets](https://developer.apple.com/metal/feature-sets)). On this M1 Pro, however:
- `MTLFXTemporalDenoisedScalerDescriptor.supportsDevice` and `supportsMetal4FX` both return true;
- the supported scale range is 1.0–3.0;
- creating the scaler succeeds.

A community project reports the same on another M1 Pro ([mullion PR #319](https://github.com/dttdrv/mullion/pull/319)). The API requires macOS 26.0 ([Apple docs](https://developer.apple.com/documentation/metalfx/mtlfxtemporaldenoisedscaler)), so the renderer must check `supportsDevice` at runtime and keep its own filter as a fallback.

| Measured on this M1 Pro | GPU time |
|---|---|
| MetalFX denoised scaler, 960×540 → 1920×1080 (median of 30) | **4.41–4.46 ms** |
| MetalFX denoised scaler, 1280×720 → 1920×1080 (median of 30) | 9.80 ms (min 6.40) |
| MetalFX denoised scaler, 1920×1080 → 1920×1080 (median of 30) | 13.77 ms |
| MetalFX denoised scaler, 1920×1080 → 3840×2160 (median of 30) | 18.65 ms |
| OIDN 2.4.1 Metal, fast, 1080p (min of 10) | 64.4 ms |
| OIDN 2.4.1 Metal, fast, 960×540 (min of 10) | 17.0 ms |
| OIDN 2.4.1 Metal, balanced, 1080p (min of 10) | **117.0 ms** |
| OIDN 2.4.1 Metal, high, 1080p, clean aux (min of 10) | 252.9 ms |
| OIDN 2.4.1 Metal, balanced, 4K (min of 10) | 475 ms |

Three caveats bound these numbers. First, the MetalFX timings used **zero-filled inputs**, so real content and history state may cost more; the 720p case already varies between 6.4 and 9.8 ms. Turning on specular hit distance made no measurable difference to cost. Second, **neither the image quality nor the bias of the MetalFX denoiser was tested**, and no public source says whether it converges to the accumulated mean under a static camera, so it must be treated as display-only. Third, its design does not match our pipeline. MetalFX denoises and upscales the *whole* noisy frame from input resolution. It expects these guides ([WWDC25 211](https://developer.apple.com/videos/play/wwdc2025/211/); [WWDC26 359](https://developer.apple.com/videos/play/wwdc2026/359/)):
- noise-free world-space normals in a signed format;
- diffuse albedo;
- specular albedo including Fresnel;
- linear roughness;
- depth;
- dejittered motion vectors.

It is not built to clean a quarter-resolution GI buffer under a full-resolution raster direct pass. Using it means either rendering the combined frame at 960×540 and letting MetalFX upscale it, or feeding it a GI-only signal with its own guides. Both are experiments, not drop-ins.

OIDN is single-frame, with no temporal mode ([OIDN CHANGELOG](https://github.com/RenderKit/oidn/blob/master/CHANGELOG.md)). At 0.1–0.25 s per 1080p frame it belongs in the export path, applied to low-sample frames and faded out as samples accumulate.

Three other denoisers are not available to us:
- DLSS Ray Reconstruction needs an NVIDIA RTX GPU on Windows or Linux ([DLSS-RR guide](https://github.com/NVIDIA/DLSS/blob/main/doc/DLSS-RR%20Integration%20Guide.pdf)).
- FSR Ray Regeneration needs a Radeon RX 9000 series GPU on Windows 11 ([GPUOpen](https://gpuopen.com/amd-fsr-rayregeneration/)).
- NRD has no Metal backend, although its algorithms are open source and could be ported ([NRD README](https://github.com/NVIDIA-RTX/NRD)).

## The ranked plan, ordered by evidence and by which measured bias it removes

The ranking weighs three things: how directly an action removes one of our *measured* biases, how strong its evidence is, and its cost on this machine. Cost labels say whether a figure was **measured here**, **published on other hardware**, or is an **estimate**.

Items 1–3 change no ray budget and should land first. Items 4 and 5 are the only route to closing the reflection deficit, and they go together: 4 pays for 5.

Exit criteria for export are export-mode gallery and nave scores approaching 1.0 against Cycles 1024 spp, and the share of 8×8 blocks within 25% rising from today's 84–93% toward 100%. For the live view, the tile-mean gate in item 2 must hold at every frame count.

| Rank | Action | Targets (our measured bias) | Mode | Evidence | Cost on M1 Pro |
|---|---|---|---|---|---|
| 1 | **Raw convergent accumulator.** Keep an fp32 running mean plus sample count at **full resolution**. Rotate the checkerboard so every full-resolution pixel receives its own GI samples; nothing is upsampled, blurred, clamped or written back into this buffer. Display `lerp(denoised, raw, w)` with w → 1 as N grows, using `1 − exp(−N/N0)` or switching per pixel once relative standard error drops below about 1–2%. | Darkening drift (0.95 → 0.81); upsample rim leak and filter bias baked into export | Export (the display blend also helps live) | Progressive denoising is asymptotically unbiased ([Firmino 2022](https://cseweb.ucsd.edu/~henrik/papers/progressive_denoising.pdf)); NRD `REFERENCE` ([NRD](https://github.com/NVIDIA-RTX/NRD)) | Estimate: memory only (tens of MB), negligible time |
| 2 | **Mean-conservation gate, guide-only filtering, demodulation.** Add a regression test that compares tile-mean luminance before and after every filter pass, reported alongside the 8×8-block metric. Drive à-trous weights only from normal, depth or plane distance, roughness and albedo. Split diffuse and specular at the primary hit and demodulate them. Upsample with a depth- and normal-matched joint bilateral, then remodulate at full resolution. | Rim leaks after upsample and blur; texture blur; catches the next 0.81-style regression | Both | NRD demodulation and confidence-driven history ([NRD](https://github.com/NVIDIA-RTX/NRD)); SVGF feedback bias ([SVGF](https://cg.ivd.kit.edu/publications/2017/svgf/svgf_preprint.pdf)) | Estimate: under 1 ms |
| 3 | **Instrument the cache, then fix it.** Log total cache energy per frame from frame 0 to 512. Sweep the accumulation cap and stale-frame count. Check that update pixels rotate over every block position and that the integer radiance scale is not truncating. Then restore distance-based cell size (GI-1.0's ~8 px projected), add the ray-length-vs-cell hash bit and normal-offset lookups, and terminate into the cache only after a segment longer than one voxel. | ±3% dip at frames 200–384; gallery 0.92; rim leaks | Live. In export, terminate into the cache only after several real bounces, and test an all-traced export path to measure what bias the cache leaves | SHARC rules ([Integration.md](https://github.com/NVIDIA-RTX/SHARC/blob/main/docs/Integration.md)); GI-1.0 bit and LOD ([GI-1.0](https://ar5iv.labs.arxiv.org/html/2310.19855)); kajiya rank and offset ([kajiya](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)) | Published: 0.55–2.3 ms for caches on desktop GPUs; ours is already paid for. All-traced export cost unmeasured |
| 4 | **Cut cost per ray before adding rays.** Move heavy shading (glass, rough gloss, cache lookups) out of the trace kernel into per-material shade kernels to raise occupancy. Mark everything opaque except foliage, and put foliage behind a ray mask so GI and reflection rays can skip it or treat it as opaque. Use per-primitive data for the alpha test, `accept_any_intersection` with a short `max_distance` for visibility rays, fewer merged static instances, compacted acceleration structures, and 32-bit hashes (64-bit integer ops are emulated on M1). | Recovers budget for the +35% reflection cost | Both | Pre-M3 occupancy set by peak registers ([tech talk 111375](https://developer.apple.com/videos/play/tech-talks/111375/)); per-primitive data 10–16%, instance cost ([WWDC22 10105](https://developer.apple.com/videos/play/wwdc2022/10105/)); M1 integer costs ([metal-benchmarks](https://github.com/philipturner/metal-benchmarks)) | Published on Apple GPUs: 10–16% on the alpha path. Occupancy gain unknown; measure with Xcode counters |
| 5 | **Trace rough reflections, kajiya style.** In the live view, trace half-resolution blue-noise VNDF rays for dielectrics and metals up to a roughness cutoff of about 0.3–0.5, and reuse the diffuse GI ray above it. Read radiance at the hit from the cache once the SHARC ray-spread rule allows it. Use temporal-only reservoirs with M ≤ 8 and validation rays, and output specular hit distance as a guide. In export, trace every lobe at full rate with no cutoff. | Rough-reflection energy 0.66–0.87 | Live: half resolution with cutoff. Export: full | kajiya 2.2 ms on RX 6800 XT ([kajiya](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)); NRD ray-budget guidance ([NRD](https://github.com/NVIDIA-RTX/NRD)) | Measured here: full-rate tracing below roughness 0.5 cost +35%. Estimate: half resolution after item 4 should cost well below that |
| 6 | **MetalFX denoised-scaler experiment for the live view.** Render the combined frame at 960×540 with full guides. Compare against our fixed SVGF on gallery and nave scores and on the item 2 gate. Use it for display only, blended as in item 1. | Live-view noise and lag; could replace the SVGF chain | Live | Measured here: runs on this M1 Pro; guide set from [WWDC25 211](https://developer.apple.com/videos/play/wwdc2025/211/) | Measured here: 4.4 ms on zero inputs. Quality and bias untested; our own SVGF cost not yet measured for comparison |
| 7 | **ReSTIR GI on the existing quarter-resolution diffuse rays.** Add one reservoir per traced pixel, a temporal pass, and one or two spatial passes with normal and depth rejection. Cap M at about 10, re-trace samples every third frame, and use pairwise or defensive MIS at edges rather than biased 1/M. | Live-view GI noise, so filtering can be weaker and less biased | Live | 9.3–166× MSE at 1 spp ([ReSTIR GI](https://research.nvidia.com/publication/2021-06_restir-gi-path-resampling-real-time-path-tracing)); kajiya 2.3 ms ([kajiya](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)); 1/M darkening ([NVIDIA](https://developer.download.nvidia.com/devblogs/ReSTIR.pdf)) | Estimate: 2–4× kajiya's cost, about 5–9 ms. No Apple measurements exist |
| 8 | **OIDN as a low-sample export finisher.** Run balanced quality with clean albedo and normal on frames whose sample count is still low, faded out as in item 1. | Residual noise in short exports | Export | OIDN Metal device ([CHANGELOG](https://github.com/RenderKit/oidn/blob/master/CHANGELOG.md)) | Measured here: 117 ms per 1080p frame |

### Deferred or rejected options

**NRC** has no Metal SDK; it trains on Tensor Cores ([NrcGuide](https://github.com/NVIDIA-RTX/RTXGI/blob/main/Docs/NrcGuide.md)). Apple's fast in-shader matrix hardware, the GPU Neural Accelerators, is an A19/M5 feature ([Rigel](https://arxiv.org/pdf/2606.12765)). Our rough estimate of 5–15 ms at quarter resolution on M1 Pro exceeds the GI budget.

**3D radiance cascades** handle diffuse light only, are five months old, and have no published reference error ([Split RC](https://arxiv.org/abs/2607.20384)). Only their distance-banded storage idea is worth borrowing into item 3.

**ReSTIR PT and its Enhanced version** need path prefixes re-traced during reuse and larger reservoirs. They are published against RTX hardware with DLSS-RR, and the Enhanced version has no public code ([NVIDIA](https://research.nvidia.com/labs/rtr/publication/lin2026restirptenhanced/)).

**Reservoir Splatting** targets exactly our case of thin rims and studs under an orbiting camera ([NVIDIA](https://research.nvidia.com/labs/rtr/publication/liu2025splatting)). It only becomes relevant once item 7 exists.

### Live-view budget

The live-view frame budget is the binding constraint. At 23–36 ms today, items 5–7 together will not fit at 30 fps unless item 4 recovers time and item 6 replaces the current denoise chain rather than adding to it. Measure the current SVGF chain's cost before making that call.

## Conclusion

Matching Cycles will not come from a better real-time denoiser. None of the systems surveyed publishes convergence in an interior like ours. It comes from keeping everything biased out of the export signal: a full-resolution accumulator nothing filters, rough lobes that are traced rather than prefiltered, and a cache that is either pushed several bounces deep or measured against an all-traced run. With those in place, an export gallery score below 1.0 is a traceable defect rather than a quality ceiling. The live view needs a different standard, mean preservation per tile, and the conservation gate makes that standard testable on every commit.

The hardware finding matters as much as the algorithms. On M1 Pro, ray cost is shader cost, so the cheapest frame-time wins come from restructuring kernels for occupancy and opacity, not from adopting new techniques. Apple's denoised upscaler runs on this machine, contrary to Apple's own table, so a neural live-view denoiser is available at about 4–5 ms, provided its untested bias holds up. On hardware traversal, the same code gains more ray budget from an M3-or-later GPU than from any API-level change on M1 Pro. As a rough guide to the gap, Blender's Open Data puts M4 Max at about 4.8× M1 Max in offline path tracing ([9to5Mac](https://9to5mac.com/2024/11/17/m4-max-blender-benchmark); [gazlog](https://gazlog.jp/entry/m5-ultra-mac-blender-score/)). That figure measures speed, not bias, and it mixes in core count and chip generation.
