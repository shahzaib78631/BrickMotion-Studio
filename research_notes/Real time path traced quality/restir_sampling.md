# ReSTIR-family resampling for real-time path tracing (2020–2026), and its fit for a Metal / M1 Pro renderer

Research date: 2026-12-09. About 22 tool calls. Several primary PDFs could not be fetched: ReSTIR PT Enhanced and GRIS were over the 10 MB fetch limit, and the EG digital library returned 403 for the ReSTIR GI PDF. Numbers that could not be checked against a primary source are kept out of "Cited Findings". They appear only under Inferences (marked "prior knowledge, unverified") or Gaps.

Timeline of the family, with dates checked where a source is cited:
- ReSTIR DI (Bitterli et al., SIGGRAPH 2020): direct light from many lights.
- ReSTIR GI (Ouyang et al., HPG 2021, CGF 40(8)): screen-space reuse of one-bounce-reconnected indirect paths — [NVIDIA](https://research.nvidia.com/publication/2021-06_restir-gi-path-resampling-real-time-path-tracing)
- GRIS / ReSTIR PT (Lin et al., SIGGRAPH 2022): general shift mappings, full paths — [Utah GRIS](https://graphics.cs.utah.edu/research/projects/gris)
- A Gentle Introduction to ReSTIR (SIGGRAPH 2023 course; Wyman, Kettunen, Lin, Bitterli, Yuksel, Jarosz, Kozlowski, De Francesco). Includes a Cyberpunk 2077 integration talk by Pawel Kozlowski. Notes updated 4 Mar 2024 — [course page](https://intro-to-restir.cwyman.org/)
- Area ReSTIR (Zhang et al., SIGGRAPH 2024): reuse over the pixel area and lens, for DOF and antialiasing — [Utah PDF](https://graphics.cs.utah.edu/research/projects/area-restir/AreaReSTIR-SIGGRAPH2024.pdf)
- Reservoir Splatting (Liu, Lin, Kettunen, Wyman, Ramamoorthi; SIGGRAPH 2025, Aug 2025) — [NVIDIA](https://research.nvidia.com/labs/rtr/publication/liu2025splatting)
- ReSTIR BDPT (ACM TOG 2025) and ReSTIR PG / path guiding (SIGGRAPH Asia 2025) — [search summary of NVIDIA pages](https://research.nvidia.com/labs/rtr/publication/zeng2025restirpg/zeng2025restirpg_paper.pdf)
- ReSTIR PT Enhanced (Lin, Kettunen, Wyman; I3D 2026 / PACMCGIT, May 2026, Best Paper) — [NVIDIA](https://research.nvidia.com/labs/rtr/publication/lin2026restirptenhanced/)
- Multi-Layer Reservoir Splatting (Hong et al., 2026): disocclusion — [NVIDIA](https://research.nvidia.com/labs/rtr/publication/hong2026multilayer/)

## Q1. Which ReSTIR variant would give us traced rough reflections and diffuse GI at real-time cost, and what does it cost?

### Takeaway
The best fit for our pipeline is a ReSTIR GI–style reservoir pass at half or quarter resolution. Run it on the diffuse rays we already trace, and add a separate VNDF-traced rough-reflection pass with temporal-only reservoir reuse. This is the kajiya design: about 2.3 ms for diffuse plus 2.2 ms for reflections at 1080p on an RX 6800 XT. It is the closest published hobbyist analogue to our setup, and it keeps our SHARC-style cache for later bounces. Full ReSTIR PT (GRIS, and the 2026 "Enhanced" version) handles glossy transport properly through hybrid shifts, but it is designed around RTX-class GPUs and DLSS-RR. Treat it as a later step, not the first one.

### Cited Findings
**ReSTIR GI (2021)**
- Resamples multi-bounce indirect paths with screen-space spatiotemporal reuse, so good paths are shared across pixels and frames. At 1 spp it reports MSE improvements of 9.3x to 166x over plain path tracing in the test scenes — [NVIDIA ReSTIR GI page](https://research.nvidia.com/publication/2021-06_restir-gi-path-resampling-real-time-path-tracing)
- A later NVIDIA paper describes ReSTIR GI as aimed at diffuse and mid-glossy surfaces. It notes that specular handling depends on simple roughness and distance thresholds to decide the reuse strategy — [ReSTIR PT Enhanced PDF, via search excerpt](https://research.nvidia.com/labs/rtr/publication/lin2026restirptenhanced/lin2026restirptenhanced.pdf)

**ReSTIR PT / GRIS (2022)**
- Shift-map reuse of full paths. The Jacobian determinant |∂T/∂X| of the shift mapping appears in the resampling weights, and reconnection is chosen by roughness and distance criteria — [search excerpt citing GRIS / ReSTIR PT](https://graphics.cs.utah.edu/research/projects/gris/sig22_GRIS.pdf)

**ReSTIR PT Enhanced (May 2026)**
- 2–3x faster than ReSTIR PT, with lower visual and numerical error and better robustness — [NVIDIA project page](https://research.nvidia.com/labs/rtr/publication/lin2026restirptenhanced/)
- Changes:
  - reciprocal neighbor selection, which halves spatial-reuse cost
  - footprint-based reconnection criteria, which make shifts more robust
  - duplication maps, which reduce spatiotemporal correlation
  - DI and GI unified into one set of reservoirs
  - existing denoisers for colour noise and disocclusion noise
- Code link: none on the project page — [same](https://research.nvidia.com/labs/rtr/publication/lin2026restirptenhanced/)
- The original ReSTIR PT problems it targets are spatiotemporal correlation, variance near disocclusions, and colour noise — [search summary of paper](https://research.nvidia.com/labs/rtr/publication/lin2026restirptenhanced/lin2026restirptenhanced.pdf)

**Reservoir Splatting (Aug 2025)**
- Forward-projects the primary hits of last frame's paths into the current frame, instead of back-projecting. Splatted and back-projected candidates are MIS-combined, so every pixel gets at least one historical path.
- Fixes temporal reuse failures under camera motion and with sub-pixel geometry. Adds motion blur through multi-time splatting, and DOF without special shift maps.
- Better than Area ReSTIR at up to 10% lower cost.
- [NVIDIA project page](https://research.nvidia.com/labs/rtr/publication/liu2025splatting)

**Multi-Layer Reservoir Splatting (2026)**
- Adds several screen-space layers and splats between them to fix disocclusion — [NVIDIA](https://research.nvidia.com/labs/rtr/publication/hong2026multilayer/)

**ReSTIR BDPT and ReSTIR PG (2025)**
- ReSTIR BDPT targets caustics and hard-to-reach lights, which unidirectional ReSTIR PT handles poorly.
- ReSTIR PG learns guiding distributions from resampled paths to seed better initial candidates in the next frame.
- [NVIDIA ReSTIR PG paper](https://research.nvidia.com/labs/rtr/publication/zeng2025restirpg/zeng2025restirpg_paper.pdf)

**Cost reference: kajiya (Tomasz Stachowiak / Embark, Vulkan), the most concrete public budget found**
- Total frame: 8.4 ms at 1920x1080 on a Radeon RX 6800 XT — [kajiya gi-overview.md](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)
- Indirect diffuse, about 2.3 ms:
  - half-res tracing, one ray per 2x2 tile per frame with a rotating pixel, hemispherical sampling
  - hits visible to the camera reuse the previous frame's irradiance
  - half-res reservoirs, temporal reuse plus permutation sampling, then two spatial passes with 8 and 5 samples
  - full-res resolve from 4 reservoirs, weighted by normal, depth and SSAO
  - [same](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)
- Rough reflections, about 2.2 ms:
  - half-res, blue-noise VNDF sampling; invalid VNDF directions are retried a few times
  - energy is fixed at the end with a preintegrated term, plus a saturation tweak for metals
  - above a roughness threshold no reflection ray is traced; the diffuse GI rays are reused instead
  - temporal reservoir resampling with M clamped to 8, no spatial reuse for reflections
  - 8-sample half-res resolve, then reprojection with a colour bounding-box clamp, then TAA
  - [same](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)
- Irradiance cache, about 0.55 ms:
  - 12 camera-aligned sparse 32³ clip maps, up to 65,536 entries
  - 4 rays plus 4 validation rays per entry per frame; L1 SH storage
  - [same](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)

**Shipped-game resolution reference**
- Indiana Jones and the Great Circle at 4K with DLSS-RR Performance traces paths at 1080p internally — [NVIDIA dev blog, SER](https://developer.nvidia.com/blog/path-tracing-optimization-in-indiana-jones-shader-execution-reordering-and-live-state-reductions/)
- SER saved 24% of TraceMain time on an RTX 5080 — [same](https://developer.nvidia.com/blog/path-tracing-optimization-in-indiana-jones-shader-execution-reordering-and-live-state-reductions/)
- Opacity micromaps cut alpha-tested vegetation in TraceMain from 7.90 to 3.58 ms — [NVIDIA OMM blog](https://developer.nvidia.com/blog/path-tracing-optimizations-in-indiana-jones-opacity-micromaps-and-compaction-of-dynamic-blass)

### Inferences
- **Our rough-reflection energy problem (0.66–0.87 of the reference).** It comes from the prefiltered environment plus specular occlusion, not from noise. Kajiya shows a workable cheap route: trace VNDF reflection rays at half res up to a roughness cutoff and reuse the diffuse GI ray above it. That route still depends on a preintegrated energy term, so it does not fix energy by itself. Most of the gain comes from traced visibility and real radiance replacing the prefiltered environment. Our SHARC cache would give radiance at the reflection hit, just as kajiya's irradiance cache does.
- **First ReSTIR step for us.** ReSTIR GI with a 1-bounce reconnection is the natural first step: our quarter-res checkerboard 1-spp diffuse rays are already "initial candidates". Adding reservoirs costs:
  - one reservoir per traced pixel (sample point, normal, radiance, W, M)
  - one temporal pass and one or two spatial passes
  - optionally a visibility ray in the final spatial pass
  - Extra rays per pixel are small (0–1 visibility rays). The main costs are bandwidth and the spatial gathers. On an M1 Pro (about 200 GB/s, about 5 TFLOPS FP32) the bandwidth-bound passes probably cost something like 2–4x kajiya's 6800 XT timings. That is an estimate; we have no measured Apple data.
- **Glossy reuse with ReSTIR GI.** Reconnecting at the first secondary hit works for diffuse and mid-rough lobes but breaks down for low roughness. Use ReSTIR GI for diffuse plus rough-glossy (say α ≳ 0.3), trace low roughness directly with temporal-only reservoirs, and keep mirror-like surfaces on our existing smooth-reflection path.
- **ReSTIR PT / Enhanced.** Hybrid reconnection plus random replay handles glossy chains properly. But it needs per-path random replay (re-tracing prefix paths) and larger reservoirs, and its published results assume RTX GPUs plus DLSS-RR. The 2–3x speedup in "Enhanced" makes it more attractive. Prior knowledge, unverified this session: the original ReSTIR PT reported tens of ms at 1080p on an RTX 3090-class GPU.
- **Reservoir Splatting.** It matters mainly when sub-pixel geometry has its own motion. Our LEGO models have thin rims and studs under orbiting cameras, which is a back-projection failure case. Treat it as a phase-2 option.

### Gaps
- Could not get ms, resolution or GPU figures from the ReSTIR GI, GRIS/ReSTIR PT or ReSTIR PT Enhanced PDFs (fetch limits or 403). Per-pass timings and bytes per reservoir for those papers remain unverified.
- No published ReSTIR timings on Apple Silicon or Metal found.

## Q2. Which biases do ReSTIR methods introduce, and how do shipped implementations control them?

### Takeaway
The main sources of bias are:
- biased (1/M) normalisation, which darkens near geometric and lighting discontinuities
- missing or approximated shift Jacobians
- reused samples whose visibility was never retested
- stale temporal samples when lighting changes
- correlation artifacts ("boiling", blotches) that denoisers then amplify

Production systems handle these with:
- M-caps on history
- periodic validation rays
- boiling filters
- normal and depth rejection of neighbours
- decorrelation such as permutation sampling, duplication maps and DLSS-RR decorrelation modes
- cheaper partially biased MIS where speed matters
NVIDIA's own SDK states that its ReSTIR PT spatial pass has some bias.

### Cited Findings
**Biased vs unbiased ReSTIR (NVIDIA)**
- NVIDIA's original ReSTIR write-up: the unbiased mode can be switched to a biased one that cuts noise further, at the cost of some over-darkening near geometric discontinuities — [NVIDIA ReSTIR PDF](https://developer.download.nvidia.com/devblogs/ReSTIR.pdf)

**RTXDI SDK history** (versions in changelog order; the changelog has no dates) — [RTXDI ChangeLog](https://raw.githubusercontent.com/NVIDIA-RTX/RTXDI/main/ChangeLog.md)
- 1.2: temporal resampling skips visibility rays for most pixels (`enableVisibilityShortcut`) and adds permutation sampling to temporal resampling.
- 1.3: MIS with BRDF rays.
- 2.0: ReSTIR GI; fixes bias seen with BRDF MIS rays.
- 2.1: separates GI boiling-filter and bias-correction settings from DI.
- 3.0: ReSTIR PT.
- 3.1: decorrelation features for DLSS-RR, and compatibility-guided spatial neighbour selection in Ultra mode.
- 3.2: fixes too-large DI reservoir weights caused by ray-traced bias correction combined with the visibility shortcut, and adds a DI temporal fallback modelled on ReSTIR GI's.
- The RTXDI README says ReSTIR PT's spatial pass has some bias — [search summary of RTXDI GitHub](https://raw.githubusercontent.com/NVIDIA-RTX/RTXDI/main/ChangeLog.md)

**ReSTIR PT Enhanced**
- Names spatiotemporal correlation, disocclusion variance and colour noise as robustness problems in ReSTIR PT. Fixes them with duplication maps (decorrelation), footprint-based reconnection, and denoising — [NVIDIA](https://research.nvidia.com/labs/rtr/publication/lin2026restirptenhanced/)

**kajiya (shipped-quality hobby renderer)**
- Uses the biased ReSTIR variant on purpose. Temporal weights use luminance only; spatial weights use luminance × BRDF.
- Clamps M (about 10 for GI, 8 for reflections).
- Re-traces stored GI samples every third frame. Reflection samples are validated every frame at quarter res, and a changed sample invalidates its 2x2 neighbours.
- Caps radiance growth per validation at 10x to avoid fireflies.
- A final short screen-space march (up to 6 taps) restores micro-shadowing that spatial reuse loses.
- Does not discuss Jacobian or darkening compensation.
- [kajiya gi-overview.md](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)
- Leaks: kajiya's irradiance cache stores the lowest bounce index that touched each entry and rejects votes from later bounces, which stops outside-to-inside leaks. Normal-offset lookups reduce leaks through thin tables but do not remove them — [same](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)
- Known problems: noise from small bright emitters (fix: treat them as explicit lights), noisy disocclusions, and the cache's blocky look showing up in reflections — [same](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)

**Cyberpunk 2077**
- GDC 2024 talk: ReSTIR GI, radiance caching and DLSS Ray Reconstruction improved image quality at "near-zero performance cost". This was key to dropping the "Technology Preview" label in the Ultimate Edition — [NVIDIA On-Demand GDC24](https://www.nvidia.cn/on-demand/session/gdc24-gdc1002)
- The SIGGRAPH 2023 ReSTIR course has a Cyberpunk integration section (Pawel Kozlowski) covering game-integration problems and corner cases — [course page](https://intro-to-restir.cwyman.org/)

### Inferences
- **Our three measured problems map onto ReSTIR risks.**
  - *Rim leakage after upsampling and blur.* ReSTIR spatial reuse adds a similar risk unless neighbours are rejected by normal, depth and material, and visibility is re-checked (kajiya's 4-reservoir resolve uses normal, depth and SSAO weights).
  - *Darkening.* The biased 1/M variant darkens at the same kind of edges where our SVGF luminance edge-stopping already darkens. If we adopt ReSTIR, use pairwise or defensive MIS, or at least the "biased with ray-traced visibility" mode (RTXDI's bias-correction modes), at geometric edges. Retune SVGF too: with ReSTIR input, luminance edge-stopping can be relaxed, because the variance is lower.
  - *Energy loss.* ReSTIR does not create energy. Reflections are only correct in energy if the target function and the final shading use the full BRDF. Kajiya still uses a preintegrated energy term.
- **Which validation rays to keep.** Periodic validation rays, an M-cap of about 8–20, and a boiling filter are cheap and well proven.
- **Shading-dependent reuse.** Prior knowledge, unverified this session: Cyberpunk's PT uses ReSTIR DI for direct light, ReSTIR GI for indirect, SHaRC as the radiance cache and DLSS-RR as the denoiser. This matches our SHARC-like cache plus ReSTIR GI direction. Alan Wake 2 and Indiana Jones are also believed to use RTXDI-style ReSTIR DI plus a GI cache, but this could not be confirmed.

### Gaps
- Could not get Cyberpunk, Alan Wake 2 or Indiana Jones per-pass ms or their exact ReSTIR configurations; only talk titles and abstracts were found. The GDC 2024 talks "RT: Overdrive in Cyberpunk 2077 Ultimate Edition" ([NVIDIA On-Demand](https://www.nvidia.cn/on-demand/session/gdc24-gdc1002)) and "Alan Wake 2: A Deep Dive into Path Tracing Technology" (Sjöholm, NVIDIA, and Kandar, Remedy; [GDC schedule](https://schedule.gdconf.com/session/alan-wake-2-a-deep-dive-into-path-tracing-technology-presented-by-nvidia/903204)) are the primary sources to watch.
- No source confirmed that Indiana Jones uses ReSTIR. DSOGaming called Alan Wake 2's PT "Path Tracing Lite" ([DSOGaming](https://www.dsogaming.com/news/alan-wake-2-is-not-using-full-path-tracing-effects)), which suggests a limited path budget.
- Portal RTX / RTX Remix: NVIDIA describes ReSTIR GI in Remix as per-pixel correct multi-bounce indirect light ([NVIDIA RTX Remix announcement](https://www.nvidia.com/en-sg/geforce/news/rtx-remix-announcement/)). Remix 1.5 release notes (June 2026) mention NRC emissive-boost fixes and NEE Cache flicker fixes ([rtx-remix releases](https://github.com/NVIDIAGameWorks/RTX-Remix/releases)). The `restir_gi` sources in dxvk-remix were not inspected.

## Q3. Are there open-source implementations, and any Metal/Apple ports?

### Takeaway
There are good open references for HLSL/Vulkan/D3D12: RTXDI (DI, GI and, since 3.0, PT), RTXPT, dxvk-remix and kajiya, plus Falcor, which is believed to hold the ReSTIR PT research code. No public Metal or Apple Silicon ReSTIR implementation was found. A Metal port would mean hand-porting RTXDI's portable resampling functions or kajiya's shaders.

### Cited Findings
- **RTXDI** (NVIDIA-RTX/RTXDI on GitHub): 2.0 added ReSTIR GI resampling functions, 3.0 added ReSTIR PT functions and a Full Sample integration, and 3.1 added DLSS-RR decorrelation — [ChangeLog](https://raw.githubusercontent.com/NVIDIA-RTX/RTXDI/main/ChangeLog.md)
- **RTXPT** (NVIDIA-RTX/RTXPT) integrates RTXDI for ReSTIR DI and ReSTIR GI, now with a fused DI+GI apply pass — [ecosyste.ms summary of RTXPT](https://awesome.ecosyste.ms/projects/github.com%2FNVIDIA-RTX%2FRTXPT)
- **dxvk-remix**, the RTX Remix runtime, is open source on GitHub as a DXVK fork — [dxvk-remix](https://github.com/nvidiagameworks/dxvk-remix)
- **kajiya** (EmbarkStudios, Rust/Vulkan): ReSTIR GI-style diffuse, reservoir reflections and an irradiance cache, with documented budgets. It is not used in games — [gi-overview.md](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md); [HotHardware](https://hothardware.com/news/kajiya-renderer-real-time-path-tracing)
- **ReSTIR PT Enhanced**: no code link on the project page — [NVIDIA](https://research.nvidia.com/labs/rtr/publication/lin2026restirptenhanced/)
- **Metal**: a search for Metal/Apple ReSTIR found only Apple's generic "Accelerating ray tracing using Metal" sample and unrelated Swift ports. No ReSTIR port found — [Apple Metal sample library](https://developer.apple.com/documentation/metal/metal-sample-code-library.md)

### Inferences
- **Porting RTXDI.** RTXDI's resampling code is written as header-style HLSL/Slang functions with few API dependencies, so porting the reservoir maths to MSL is mostly mechanical. Its sample apps depend on D3D12/Vulkan and NVRHI.
- **Porting kajiya.** Kajiya's pipeline (half-res, rotating 2x2 ray, temporal plus 2 spatial passes, validation every 3rd frame) is the closest architectural match to our quarter-res checkerboard GI and SHARC cache. It is the easiest to copy pass by pass.
- **Apple Silicon practicality.**
  - Missing on Apple Silicon:
    - tensor cores, so no DLSS-RR equivalent (MetalFX has a temporal upscaler; its denoised-upscaling variant needs newer OS and hardware, unverified)
    - Shader Execution Reordering (prior knowledge)
  - A good fit:
    - ReSTIR's per-pixel reservoir passes are compute and bandwidth work that suits Metal compute
    - unified memory helps with history buffers
  - ReSTIR GI at half or quarter res plus temporal-only reflection reservoirs is realistic on an M1 Pro.
  - ReSTIR PT with random-replay shifts (re-tracing paths) is probably too costly without SER and with about one tenth of an RTX 4090's RT throughput. That is an estimate, not measured.
- **Reservoir memory.** At quarter res (960x540 at 1080p), a 32–48 B GI reservoir (position, normal, radiance as fp16, W, M) costs about 16–25 MB per buffer. With current plus history, that is roughly 50 MB, which is fine on unified memory. These are estimates from typical reservoir layouts, not from a source.

### Gaps
- Falcor's ReSTIR PT sample location and licence were not checked this session.
- No Apple GPU ReSTIR benchmarks or Metal community ports (Twitter/X, forums) were found; the search returned only Apple's generic samples.
