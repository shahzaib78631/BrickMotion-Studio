# Real-time denoising and reconstruction for path tracing (2017–2026), with a focus on bias, energy and Apple M1 Pro

Scope: SVGF/A-SVGF, NVIDIA NRD (ReBLUR/ReLAX/SIGMA), DLSS Ray Reconstruction, AMD FSR Ray Regeneration, MetalFX temporal and denoised scalers, Open Image Denoise (OIDN) on Metal, and consistent or progressive denoising. Our context: SVGF-style temporal plus à-trous filtering on quarter-res 1-spp GI. A luminance edge-stopping term darkens the image progressively, from 0.95 to 0.81 of Cycles over 512 frames. Thin rims leak light.

Measurements in this file were taken in this session on the owner's machine: Apple M1 Pro, macOS 26.6.2 (build 25G83). They are marked **[measured locally]**. Scratch programs: `/private/tmp/claude-501/s/512721033686/scratchpad/mfx.swift`, `mfxt.swift` and `oidnt.c`.

---

## Q1. How do modern denoisers stay unbiased and energy-preserving, and how should a renderer fade denoising out as samples accumulate so the result converges?

### Takeaway
No production real-time denoiser claims to be unbiased. They limit energy loss in three ways:
- They demodulate the signal and drive edge-stopping from noise-free guide buffers (normals, depth, roughness, albedo, hit distance) rather than from the noisy value.
- They keep anti-firefly and clamping out of the accumulated signal, or apply them only when history is confident.
- They let history confidence or length, not the pixel's luminance, decide how much to trust history.

Convergence to the reference has to be designed in separately:
- Accumulate the raw, unclamped, never-filtered radiance in its own buffer.
- Treat the denoiser as a display-only estimate.
- Blend toward the accumulated buffer, with a weight that goes to 1 as the sample count grows. This is "progressive denoising" (Firmino, Frisvad and Jensen, EG 2022), and it is provably asymptotically unbiased.

### Cited Findings

**SVGF (Schied et al., HPG 2017)**
- SVGF's luminance edge-stopping weight re-normalizes the luminance difference by the local standard deviation of luminance, using a spatially prefiltered variance estimate, so it adapts as the variance shrinks over iterations — [SVGF preprint](https://cg.ivd.kit.edu/publications/2017/svgf/svgf_preprint.pdf).
- The SVGF authors state that their settings favour temporal stability, which can add spatial bias — [SVGF preprint](https://cg.ivd.kit.edu/publications/2017/svgf/svgf_preprint.pdf).
- Detail taken from the paper but not re-verified line by line in this session:
  - The weight has the form `w_l = exp(-|l_p - l_q| / (σ_l·sqrt(g3x3(Var(l_p))) + ε))` with σ_l = 4.
  - SVGF writes the output of the first à-trous iteration back as the colour history for the next frame.

  Feeding filtered output back as history means any filter bias compounds frame over frame — [SVGF preprint](https://cg.ivd.kit.edu/publications/2017/svgf/svgf_preprint.pdf).

**Darkening from firefly suppression**
- Denoisers that suppress fireflies by trusting dark samples over bright ones darken the result, because the bright tail carries real energy. Once a lone bright sample reaches the denoiser, the only options left are to clamp it or down-weight it, and both lose energy — [ben3d.ca: How games denoise reflections](https://ben3d.ca/blog/how-games-denoise-reflections). This is a secondary blog source.
- The Ray Tracing Gems "Deferred Hybrid Path Tracing" chapter notes an asymmetry. A sparse filter without SVGF-style variance-based edge-stopping lets the final TAA step darken fireflies, while in SVGF the TAA clamp window tends to brighten instead — [Ray Tracing Gems ch. 26](https://link.springer.com/content/pdf/10.1007/978-1-4842-4427-2_26.pdf).
- One open-source renderer's fix log records two defects in relative-error firefly checks:
  - A luminance floor let fireflies through.
  - Compressed-luminance edge stopping is a known defect, listed but not fixed in that PR.

  [solstrale-rust PR #36](https://github.com/DanielPettersson/solstrale-rust/pull/36).
- Scalar-luminance edge stopping alone lets adjacent coloured bounces of similar brightness bleed together — [FFXIV-Lightwarden issue #35](https://github.com/hbyunjoe/FFXIV-Lightwarden/issues/35).

**NVIDIA NRD (ReBLUR, ReLAX, SIGMA)**
- **Demodulation and split.** Diffuse and specular must be split at the primary hit. Diffuse is divided by albedo before denoising and multiplied back after. Specular is divided by the preintegrated BRDF term. The `NRD_MaterialFactors` helper computes these factors — [NRD README](https://github.com/NVIDIA-RTX/NRD).
- **Anti-firefly.** Enabled with `enableAntifirefly`. It "will only work if the 'background' signal is confident", meaning it acts relative to accumulated history, not on raw single frames. Overhead is +0–2% for ReBLUR and +7–10% for ReLAX — [NRD README](https://github.com/NVIDIA-RTX/NRD).
- **History is controlled by confidence, not by colour.**
  - The confidence input runs from 0 (history reset) to 1 (full confidence).
  - ReBLUR applies `historyLength *= lerp(confidence, 1, 1/(1+historyLength))`.
  - ReLAX applies `historyLength = min(historyLength, maxAccumulatedFrameNum * confidence)`.

  [NRD README](https://github.com/NVIDIA-RTX/NRD).
- **Anti-lag.** "Antilag parameters need to be carefully tuned. Initial integration should be done with disabled antilag." For quarter-res ReBLUR, the README suggests raising `sigmaScale` in the antilag settings — [NRD README](https://github.com/NVIDIA-RTX/NRD).
- **HDR range.**
  - ReLAX tracks second moments, so its HDR input should sit in a "sane range [0; 250]".
  - ReBLUR "supports wider HDR ranges, because it doesn't track second moments".

  Implication: variance-tracking (SVGF-like) filters are sensitive to the bright tail — [NRD README](https://github.com/NVIDIA-RTX/NRD).
- **REFERENCE mode.** NRD ships a `REFERENCE` "denoiser", which is a plain accumulator. It "can be used to estimate temporal signal quality" (60 MB at 1440p) — [NRD README](https://github.com/NVIDIA-RTX/NRD).
- The NRD README does not discuss bias, energy loss or luminance edge-stopping explicitly — [NRD README](https://github.com/NVIDIA-RTX/NRD).

**Ratio estimator (Heitz, Hill and McGuire, I3D 2018)**
- Shadowed direct lighting is written as the product of analytic, noise-free unshadowed lighting and a stochastic, illumination-weighted shadow ratio. The product stays exact.
- Only the ratio term is denoised, so aggressive denoising blurs only shadows and leaves texture and shading detail intact. This is the "denoise a ratio, multiply back a noise-free term" pattern that demodulation generalizes.

[NVIDIA Research page](https://research.nvidia.com/publication/2018-05_Combining-Analytic-Direct); [PDF](https://research.nvidia.com/sites/default/files/pubs/2018-05_Combining-Analytic-Direct/I3D2018_combining.pdf).

**Progressive and consistent denoising (converging to the reference)**
- **Firmino, Frisvad and Jensen, "Progressive Denoising of Monte Carlo Rendered Images", EG 2022.**
  - As the sample count increases, denoising gives diminishing improvement. Eventually the raw render has less error than its denoised version.
  - They estimate the error of the denoised image with Stein's unbiased risk estimate (SURE).
  - A network predicts a per-pixel mixing weight between the noisy and denoised images. The mix is asymptotically unbiased.
  - Between 10^5 and 10^6 spp, the method converges more slowly than the raw MC image, but it is still better than the denoised image alone.

  [Paper PDF](https://cseweb.ucsd.edu/~henrik/papers/progressive_denoising.pdf).
- **Neural kernel regression for consistent MC denoising (2024).** As the sampling rate increases, the blending coefficient of the unbiased image converges to 1. The paper contrasts this with pure network denoisers, which are inconsistent and do not converge to ground truth — [ResearchGate](https://www.researchgate.net/publication/385967699_Neural_Kernel_Regression_for_Consistent_Monte_Carlo_Denoising). Seen as a search snippet only; full text not fetched.
- **Related work.** James–Stein-style combination of unbiased and denoised estimates, and per-pixel blend-weight prediction for volumetric path tracing, which reported 5–8x lower sampling rates while converging to ground truth — [ResearchGate: Neural denoising for medical volumetric path tracing](https://www.researchgate.net/publication/350340234_Neural_Denoising_for_Path_Tracing_of_Medical_Volumetric_Data). Snippet only.
- **Denoising-aware adaptive sampling** from the same UCSD group — [DAAS PDF](http://graphics.ucsd.edu/~henrik/papers/daas.pdf). Not read in detail.

### Inferences

**Why our image darkens (0.95 → 0.81 over 512 frames)**
- The luminance weight is a function of the noisy sample itself. Weights correlated with sample value break mean preservation: bright-tail samples are systematically down-weighted, which biases the result downward.
- With SVGF's feedback (first à-trous output written back as history), the bias compounds every frame instead of averaging out. This matches a monotone drift rather than a constant offset.
- At quarter-res 1 spp, the per-pixel variance is high, so the luminance term rejects more often.

**Fixes, roughly in order of impact for export**
1. **Separate the accumulators.** Keep a raw, unclamped, unfiltered running mean in fp32, plus sample count and optionally a second moment. Never write filtered output back into it. Export reads from this buffer. The live view may keep its SVGF-style feedback history.
2. **Display = lerp(denoised, raw_mean, w).** Choose w from the per-pixel standard error of the raw mean versus an estimate of denoiser error. Simple options:
   - Fade the filter strength with N. For example, shrink σ_l, the à-trous step count or the kernel radius as N grows, so the filter tends to the identity.
   - Or use w = 1 − exp(−N/N0).
   - Or switch per pixel to the raw mean once its relative standard error is below about 1–2%.

   Firmino et al. do this per pixel with SURE. A fixed schedule is cheaper but still consistent if w → 1.
3. **Remove the noisy-value dependence from edge-stopping.** Options:
   - Drive weights only from guides (normal, depth or plane distance, roughness, demodulated albedo, hit distance), which are independent of the noise.
   - Or compute the luminance term from the temporally accumulated (low-variance) luminance of the centre and the tap, rather than the current 1-spp value.
   - Or apply the luminance term only to the variance estimate, not the colour.
4. **Keep firefly clamping out of export.**
   - If needed for the live view, clamp only relative to confident history, as NRD does.
   - Better: compensate. Track the clamped-away energy and redistribute it, or skip clamping once N is large.
   - Clamping always loses energy in the bright tail, which is exactly where caustics and specular energy live.
5. **Use a conservation check as a regression gate.** Compare tile-mean luminance before and after the filter. A mean-preserving filter should keep it within the noise. This catches darkening early.

### Gaps
- No source gave a quantified energy-loss figure for SVGF's luminance weight. The darkening evidence in the literature is qualitative; our 0.95 → 0.81 measurement is the best number available.
- The SVGF formula constant and the "first iteration feeds history" detail come from the paper (URL above). The PDF was not re-fetched in this session to quote it verbatim.
- A-SVGF (Schied, Peters and Dachsbacher, HPG 2018, "Gradient Estimation for Real-Time Adaptive Temporal Filtering") uses temporal gradients from re-shaded forward-projected samples to adapt the history weight, cutting ghosting and lag. It was not fetched in this session, and I found no A-SVGF-specific statement on energy bias.
- I found no public documentation on how DLSS-RR or the MetalFX denoiser behave as N → ∞ for a static camera, that is, whether they converge to the accumulated mean. Treat them as display-only.

---

## Q2. What is the best denoiser we can actually run on M1 Pro today?

### Takeaway
**MetalFX's `MTLFXTemporalDenoisedScaler` runs on this M1 Pro under macOS 26.6.2**, even though Apple's feature-set table lists "MetalFX denoised upscaling" under Apple9 (M3 and later). `supportsDevice` and `supportsMetal4FX` both return true here, and the supported scale range is 1.0–3.0. Measured GPU cost on zero-filled inputs [measured locally]:
- About 4.4 ms for 960×540 → 1080p.
- About 13.8 ms for native 1080p (1.0 scale).
- About 18.7 ms for 1080p → 4K.

OIDN 2.4.1 on the Metal device also runs on M1 Pro. It is far too slow for live use (about 64 ms at 1080p in fast mode) but suitable for export frames. DLSS-RR, FSR Ray Regeneration and NRD's official SDK are not available on Mac. NRD's algorithms are open source and could be ported.

Recommended setup:
- **Live view:** MetalFX denoised scaler, or our own fixed SVGF.
- **Export:** our raw accumulation, optionally finished with a final OIDN pass or a lerp toward the raw mean.

### Cited Findings

**MetalFX denoised scaler: API and OS availability**
- Apple's documentation (JSON doc API) lists `MTLFXTemporalDenoisedScaler` and its descriptor as available on iOS/iPadOS 18.0, Mac Catalyst 18.0, **macOS 26.0** and tvOS 27.2 — [Apple docs: MTLFXTemporalDenoisedScaler](https://developer.apple.com/documentation/metalfx/mtlfxtemporaldenoisedscaler); [descriptor](https://developer.apple.com/documentation/metalfx/mtlfxtemporaldenoisedscalerdescriptor). Platform data came from `developer.apple.com/tutorials/data/documentation/metalfx/*.json`.
- Descriptor members, from the same Apple documentation:
  - Texture formats: `colorTextureFormat`, `depthTextureFormat`, `motionTextureFormat`, `diffuseAlbedoTextureFormat`, `specularAlbedoTextureFormat`, `normalTextureFormat`, `roughnessTextureFormat`, and optional `specularHitDistanceTextureFormat`, `denoiseStrengthMaskTextureFormat`, `transparencyOverlayTextureFormat` and `reactiveMaskTextureFormat`.
  - `isAutoExposureEnabled`.
  - `supportsDevice(_:)` and `supportsMetal4FX(_:)` ("supports denosing scaling compatible on Metal 4").
  - `supportedInputContentMin/MaxScale(device:)`.
  - `makeTemporalDenoisedScaler(device:)` and `makeTemporalDenoisedScaler(device:compiler:)`.

**Hardware support: documentation versus runtime**
- Apple's Metal feature-set table lists "MetalFX denoised upscaling" as Apple9 and temporal upscaling as Apple7 — [Apple Metal feature set tables](https://developer.apple.com/metal/feature-sets) (as summarized by search; the table itself was not fetched).
- Community reports conflict with that table:
  - One project reports that on "an M1 Pro (Apple7) on macOS 27", `MTLFXTemporalDenoisedScalerDescriptor`'s `supportsDevice:` and `supportsMetal4FX:` "both return 1" — [mullion PR #319](https://github.com/dttdrv/mullion/pull/319).
  - Another project reports the same on M1 Max — [AlchemyFork issue #73](https://github.com/levdarkheart-lgtm/AlchemyFork/issues/73) (search snippet).
- **[measured locally] on this machine** (Apple M1 Pro, macOS 26.6.2):

  | Query | Result |
  |---|---|
  | `supportsFamily` Apple7 | true |
  | `supportsFamily` Apple8 / Apple9 / Apple10 | false |
  | `supportsFamily` Metal3 / Metal4 | true |
  | Temporal scaler `supportsDevice` | true |
  | Spatial scaler `supportsDevice` | true |
  | Frame interpolator `supportsDevice` | true |
  | `MTLFXTemporalDenoisedScalerDescriptor.supportsDevice` | true |
  | `supportsMetal4FX` | true |
  | Input content scale range | 1.0–3.0 |

  `makeTemporalDenoisedScaler(device:)` succeeded. So on macOS 26 the denoiser runs on M1-generation GPUs despite the Apple9 table entry. Apps should gate on `supportsDevice` at runtime, as also advised by [metalfx_wgpu](https://github.com/mate-h/metalfx_wgpu).
- **[measured locally] GPU time per encode** on M1 Pro: `gpuEndTime − gpuStartTime`, median of 30 frames after 10 warm-up frames. Formats: RGBA16F colour, albedo and normal; R16F roughness and hit distance; D32F depth; RG16F motion. Inputs were zero-filled, so content-dependent cost may differ.

  | Input → output | Specular hit distance | Median GPU time |
  |---|---|---|
  | 960×540 → 1920×1080 | off | 4.46 ms |
  | 960×540 → 1920×1080 | on | 4.41 ms |
  | 1280×720 → 1920×1080 | on | 9.80 ms (min 6.40) |
  | 1920×1080 → 1920×1080 | on | 13.77 ms |
  | 1280×720 → 2560×1440 | on | 8.04 ms |
  | 1920×1080 → 3840×2160 | on | 18.65 ms |

- Blender has a WIP PR, "MetalFX Viewport Denoising on Apple Silicon", for Cycles. It notes that `MTLFXTemporalDenoisedScaler` accepts only MTLTextures — [Blender PR #160045](https://projects.blender.org/blender/blender/pulls/160045). The page returned 403 to the fetcher; this detail comes from a search snippet.
- WWDC26 session 359, "Build real-time neural rendering pipelines with Metal", presents MetalFX Denoising as "optimized for Apple silicon" and designed "for the low latency demands of a live viewport". Redshift Live is shown at interactive rates. The session lists no GPU support list and no timings — [WWDC26 session 359](https://developer.apple.com/videos/play/wwdc2026/359/).

**OIDN on Metal**
- OIDN v2.2.0 "Added Metal device for Apple silicon GPUs (requires macOS Ventura or newer)" — [OIDN CHANGELOG](https://github.com/RenderKit/oidn/blob/master/CHANGELOG.md).
- Later releases: v2.3.0 added a *fast* quality mode (about 1.5–2x faster, RT filter, no prefiltering) and a much better but about 2x slower *high* mode for HDR with prefiltered or `cleanAux` inputs. v2.5.0 fixed corrupted output on M5 Pro/Max. The changelog lists no temporal mode — [OIDN CHANGELOG](https://github.com/RenderKit/oidn/blob/master/CHANGELOG.md).
- **[measured locally]** OIDN 2.4.1 (the build bundled with `/Applications/Blender.app`), Metal device, RT filter, HDR, colour + albedo + normal, minimum of 10 runs:

  | Quality mode | Resolution | Clean aux | Noisy aux |
  |---|---|---|---|
  | fast | 1080p | 64.4 ms | 64.3 ms |
  | fast | 960×540 | 17.0 ms | — |
  | balanced | 1080p | 117.0 ms | 117.0 ms |
  | balanced | 4K | 475 ms | — |
  | high | 1080p | 252.9 ms | 115.3 ms |

  With noisy aux, *high* falls back to the cheaper network. Conclusion: OIDN is a per-frame finishing pass for exports (about 0.1–0.5 s per frame), not a live denoiser on M1 Pro.
- OIDN is a single-frame, non-temporal denoiser, so on its own it gives no temporal stability for movie frames — [OIDN CHANGELOG](https://github.com/RenderKit/oidn/blob/master/CHANGELOG.md) (no temporal feature listed).

**Not available on Mac**
- **DLSS-RR** requires an NVIDIA RTX GPU, Windows 10 1709+ or Linux, and driver 580+ for DLSS 4.5 RR — [DLSS-RR Integration Guide](https://github.com/NVIDIA/DLSS/blob/main/doc/DLSS-RR%20Integration%20Guide.pdf).
- **FSR Ray Regeneration** requires a Radeon RX 9000 series GPU, DX12 Shader Model 6.6 and Windows 11 — [GPUOpen FSR Ray Regeneration](https://gpuopen.com/amd-fsr-rayregeneration/).
- **NRD** is HLSL/NRI-based (D3D12/Vulkan) — [NRD README](https://github.com/NVIDIA-RTX/NRD). I found no official Metal backend; a port would mean translating shaders.

**Cost references on other hardware, for comparison**
- **NRD on an RTX 4080 at 1440p native:** ReBLUR diffuse+specular 2.55 ms (3.40 SH), ReLAX diffuse+specular 3.25 ms (4.80 SH), SIGMA shadow 0.40 ms. Memory: ReBLUR 262.56 MB working set and 157.5 MB persistent — [NRD README](https://github.com/NVIDIA-RTX/NRD).
- **DLSS-RR in Performance mode** (input is half the output pixel count), presets Default/F:

  | GPU | 1080p | 1440p | 4K |
  |---|---|---|---|
  | RTX 4090 | 0.77 ms | 1.24 ms | 2.64 ms |
  | RTX 3060 | 5.83 ms | 10.27 ms | 22.92 ms |
  | RTX 5090 | 0.72 ms | 1.06 ms | 2.12 ms |

  Memory is 154 MB at 1080p and 579 MB at 4K — [DLSS-RR Integration Guide](https://github.com/NVIDIA/DLSS/blob/main/doc/DLSS-RR%20Integration%20Guide.pdf).
- **FSR Ray Regeneration on an RX 9070 XT,** all four signals:

  | Resolution | Time |
  |---|---|
  | 960×540 | 0.99 ms |
  | 1080p | 3.74 ms |
  | 1440p | 7.15 ms |

  Indirect specular alone takes 0.71 / 2.57 / 5.27 ms at the same resolutions — [GPUOpen FSR Ray Regeneration](https://gpuopen.com/amd-fsr-rayregeneration/).

### Inferences
- **For the live view on M1 Pro, the MetalFX denoised scaler is the strongest off-the-shelf option.**
  - Our quarter-res GI (2x per axis) falls inside its 1.0–3.0 scale range.
  - At 960×540 → 1080p it costs about 4.4 ms, comparable to or cheaper than our own temporal plus à-trous chain.
  - It denoises and upscales the *whole* noisy frame in one pass. That means the full image must go in at reduced resolution; it does not cover GI alone composited over a full-res direct pass. Using it on just the GI buffer would mean feeding it the GI-only signal with its own guides.
- **It is a black-box neural temporal filter.** There is no documented convergence guarantee, so for export it should not be the final word. Use it for display, and blend toward the raw accumulation as N grows (Q1).
- **For export frames,** the cleanest pipeline that converges to Cycles is: raw fp32 accumulation at full resolution with N spp, then optionally OIDN *balanced* with clean albedo and normal on the final frame when N is still low (about 117 ms per 1080p frame), then lerp toward raw as N grows. Cycles itself uses OIDN on Metal for final-render denoising, so OIDN output is a like-for-like comparison with what Cycles users see.
- **Do not rely on the Apple9 feature-table entry.** It understates support. Gate on `supportsDevice` and keep our own filter as a fallback for older OSes: the API needs macOS 26.0 or later.

### Gaps
- Timings were measured with zero-filled inputs. Real content and history state may cost more; the 720p case shows variance (min 6.4 ms, median 9.8 ms). Re-measure inside the renderer.
- Image quality and bias of the MetalFX denoiser against a reference were not tested. No public source gives MetalFX denoiser quality or timing numbers on any chip.
- I could not determine whether M1 support on macOS 26 is intentional and permanent, or whether a different code path makes it slower than on M3+ (for example, no hardware ray tracing or a different ML path). Apple's table and runtime disagree.
- DLSS-RR's transformer-model cost and quality were not separately broken out beyond the preset tables above. The guide's changelog mentions "Update VRAM + Speed for Transformer Model".

---

## Q3. Which inputs and practices matter most for rough reflections (hit-distance-guided blur, specular/diffuse split, anti-firefly)?

### Takeaway
Every modern denoiser converges on the same guide set:
- Noise-free world-space normals in a signed format.
- Linear roughness.
- Depth.
- Dejittered motion vectors.
- Diffuse albedo.
- A **specular albedo** that includes Fresnel (preintegrated BRDF / EnvBRDF).
- **Specular hit distance** measured from the primary surface.

Diffuse and specular are split at the primary hit and demodulated by their respective albedos. Hit distance controls how wide the specular blur may be and how reflections are reprojected. Noisy guide buffers are the most common integration failure: they cause grain and ghosting.

### Cited Findings

**MetalFX denoised scaler (WWDC25 session 211, "Go further with Metal 4 games")**
- **Required:** colour, motion and depth, plus noise-free normals (world space), diffuse albedo, linear roughness, and specular albedo, which "should include a [Fresnel] component" — [WWDC25 session 211](https://developer.apple.com/videos/play/wwdc2025/211/).
- **Optional:** specular hit distance ("ray length from the pixel primary visibility point to secondary bounce point"), a denoiser strength mask, and a transparency overlay — [WWDC25 session 211](https://developer.apple.com/videos/play/wwdc2025/211/).
- **Normals** "should be in world space … use a texture datatype that has a sign bit, otherwise the quality can be suboptimal" — [WWDC25 session 211](https://developer.apple.com/videos/play/wwdc2025/211/).
- **Metals** carry their colour in specular albedo, so their diffuse albedo should be darker — [WWDC25 session 211](https://developer.apple.com/videos/play/wwdc2025/211/).
- **Noisy input** is "the most typical integration issue". The fix is NEE, importance sampling and light selection. Avoid "random number generators that are too correlated" spatially or temporally — [WWDC25 session 211](https://developer.apple.com/videos/play/wwdc2025/211/).
- **Placement:** after main rendering, before post-processing. Colour is linear. Do not use more than 2x scaling if it is not needed — [WWDC25 session 211](https://developer.apple.com/videos/play/wwdc2025/211/).
- **WWDC26 session 359 additions:**
  - "Among all the inputs, the diffuse albedo is the strongest signal for denoising."
  - MetalFX expects *dejittered* motion vectors; otherwise edges shimmer.
  - For mirrors, store the *reflected* surface's albedo, normal and roughness ("primary surface replacement").
  - For glass, blend guide properties by Fresnel.
  - The strength mask runs from 0 (no denoise) to 1.

  [WWDC26 session 359](https://developer.apple.com/videos/play/wwdc2026/359/).

**DLSS-RR**
- **Inputs:** noisy colour; diffuse albedo (sky default 0.5); specular albedo from the `EnvBRDFApprox2` polynomial (Ray Tracing Gems ch. 32), with sky default 0; shading normals (RGB16F recommended; world space if RR computes specular motion); linear roughness; depth; motion vectors. For reflections, either specular motion vectors or specular hit distance plus world-to-view and view-to-clip matrices — [DLSS-RR Integration Guide](https://github.com/NVIDIA/DLSS/blob/main/doc/DLSS-RR%20Integration%20Guide.pdf).
- **Hit distance:** "World Space distance between the Specular Ray Origin and Hit Point. Specular Ray Origin must be on the Primary Surface". Sky uses FP16_MAX — [DLSS-RR Integration Guide](https://github.com/NVIDIA/DLSS/blob/main/doc/DLSS-RR%20Integration%20Guide.pdf).
- **Noisy guides:** "Noise in the guide buffers confuses RR and results in grainy or ghosting output." For glossy refraction, constant albedo, normal and roughness can be better — [DLSS-RR Integration Guide](https://github.com/NVIDIA/DLSS/blob/main/doc/DLSS-RR%20Integration%20Guide.pdf).
- **Correlated samples:** RR assumes independent samples. Screen-space resampling introduces correlations it cannot tell from detail. The guide's remedy: randomly drop pixels and divide survivors by their probability "to maintain average radiance", which is an explicitly unbiased trick — [DLSS-RR Integration Guide](https://github.com/NVIDIA/DLSS/blob/main/doc/DLSS-RR%20Integration%20Guide.pdf).
- **Jitter:** use "many more jitter positions (at least 32)" — [DLSS-RR Integration Guide](https://github.com/NVIDIA/DLSS/blob/main/doc/DLSS-RR%20Integration%20Guide.pdf).

**NRD (ReBLUR and ReLAX)**
- **Hit distance:** must be in-lobe `hitT`, with first-bounce distance as the baseline. ReBLUR needs it normalized with `REBLUR_FrontEnd_GetNormHitDist`. ReLAX uses hit distance only in its pre-pass and for specular tracking — [NRD README](https://github.com/NVIDIA-RTX/NRD).
- **Sampling:** VNDF (v3) for specular and cosine-weighted for diffuse hit distances. Blue noise is "a must" for ReBLUR occlusion denoisers and SIGMA — [NRD README](https://github.com/NVIDIA-RTX/NRD).
- **Ray budget:** specular at 1 rpp full-res is best; 0.5 rpp checkerboard is "stable". Diffuse can run at 0.5 rpp or at 0.25 rpp with half- or quarter-res denoising — [NRD README](https://github.com/NVIDIA-RTX/NRD).
- **Lobe selection:** for stochastic diffuse/specular selection, clamp probabilities to [1/4, 3/4] (exact 0 or 1 allowed, as for metals) and use Bayer dithering — [NRD README](https://github.com/NVIDIA-RTX/NRD).
- **Pre-pass:** "needed more for specular and less for diffuse" — [NRD README](https://github.com/NVIDIA-RTX/NRD).

**FSR Ray Regeneration**
- Denoises separate signals: direct diffuse, direct specular, indirect diffuse, indirect specular, AO, specular occlusion and dominant-light visibility. Denoising is decoupled from upscaling — [GPUOpen](https://gpuopen.com/amd-fsr-rayregeneration/). The guide-buffer list was not on the page.

### Inferences

**Rough reflections in our renderer (LEGO plastic is mostly low to medium roughness)**
1. Split GI into diffuse and specular at the primary hit.
2. Demodulate diffuse by full-res albedo, and specular by the preintegrated EnvBRDF specular albedo. Remodulate at full res after upsampling. This alone removes most texture blur and much of the rim leakage, because high-frequency albedo detail never goes through the quarter-res filter.
3. Use specular hit distance to set the spatial kernel radius. The footprint of a glossy lobe on screen scales with roughness × hitT / viewZ: short hits mean sharp contact reflections and a small kernel. Also use it for virtual-motion (parallax-correct) reprojection of specular history. Without it, rough reflections either over-blur near contacts or ghost under camera motion.

**Thin rims leaking light from quarter-res upsampling**
- Upsample with a joint bilateral or "nearest-depth" scheme: pick the low-res taps whose depth, normal and plane distance match the full-res pixel, and reject the others, renormalizing.
- Do the remodulation by full-res albedo after the upsample.
- The MetalFX denoised scaler effectively does this internally from full-res-consistent guides, but its inputs are at input resolution.

**Anti-firefly**
- Prefer path-space fixes (path regularization, clamping only indirect contributions above a bounce, MIS) over screen-space luminance rejection.
- If screen-space clamping stays, follow NRD: clamp only against confident history, never on raw single samples.
- Disable it, or compensate for it, in export mode.

**Guide hygiene matters as much as the filter**
- Guides should be noise-free: primary-hit only, not stochastic.
- Use dejittered motion vectors and decorrelated, preferably blue-noise, random numbers.

### Gaps
- No source quantified how much hit-distance guidance improves rough-reflection error. Claims are qualitative or come from vendor guidance.
- AMD's exact guide-buffer inputs for Ray Regeneration were not published on the page fetched.
- I did not find a source on how MetalFX uses specular hit distance internally (reprojection versus blur radius). Turning it on made no measurable cost difference (4.46 ms versus 4.41 ms at 540p → 1080p, measured locally).
