# World-space radiance caching and real-time GI structures (2019–2026)

Research date: 2026-12-09. Context: our renderer uses a SHARC-style hashed radiance cache (fixed cell size plus normal bin; the multi-LOD version was lost), quarter-res 1-spp diffuse GI rays and SVGF. Measured against Cycles on Sponza: bounce 0.93–0.97, leaks at thin rims, slow ±3% energy oscillation over a few hundred frames, darker bounce in a closed gallery.

Source note: about 20 searches and fetches were made. The NRC 2021 PDF and the Split Radiance Cascades PDF were too large to fetch (over 10 MB), so their internal numbers are not verified here. A number marked "(unverified, from memory)" is not sourced and must be checked before anyone relies on it.

## Q1. Which caching scheme gives the least bias and most stability for multi-bounce in interiors like Sponza, and at what cost?

### Takeaway
No surveyed production scheme is close to unbiased for interior multi-bounce. Every one trades bias (cell or probe quantization, feedback through last frame's lighting, intensity clamps) for stability. Two kinds of scheme put the cache only *behind* a real path segment, which keeps the bias at least one bounce away from the eye:
- path-space caches with early termination: SHARC, and NRC with self-training;
- surface-anchored caches with rank or vote anti-leak logic: kajiya's irradiance cache, GI-1.0's world cache.

These have the best bias-to-cost ratio on our kind of hardware. Probe volumes such as DDGI are the most stable but leak and look flat. Lumen and GI-1.0 both document weak indoor multi-bounce, because their feedback depends on lighting that is already cached or visible on screen.

### Cited findings
**GI-1.0 (AMD, arXiv 2310.19855, 2023): two-level cache**
- Structure: screen probes (8x8 octahedral, at most one per 8x8 tile) plus a world-space hashed cell cache. Cells are grouped into 8x8 tiles, and each cell has a decay counter that is reset on access. — [GI-1.0](https://ar5iv.labs.arxiv.org/html/2310.19855)
- Cell size grows with distance: the target projected size is 8 px, about the probe spacing. — [GI-1.0](https://ar5iv.labs.arxiv.org/html/2310.19855)
- Leak fix: quantization can merge a dark enclosed hit with a bright exterior hit. GI-1.0 therefore adds to the hash key the boolean result of "ray length < cell size". — [GI-1.0](https://ar5iv.labs.arxiv.org/html/2310.19855)
- Multi-bounce comes from temporal radiance feedback, which approximates infinite bounces. The paper's own limit: it "only really works when the contributing reflector is visible inside the previous frame". This hurts interiors where bounce light dominates. — [GI-1.0](https://ar5iv.labs.arxiv.org/html/2310.19855)
- Other biases: shadow-preserving and firefly-suppressing blend, one shadow ray per reservoir (darkening bias), and a clamp on light intensity in the light grid. — [GI-1.0](https://ar5iv.labs.arxiv.org/html/2310.19855)
- Cost at 1080p and ¼ spp (RX 6900 XT / RTX 3080): 1.9–3.4 ms total. Caching and sampling, 1.0–2.3 ms, is the largest part.
- Figure 1 gives 4.2 ms for Sponza on the RX 6900 XT, and the Archviz scene runs at 2.4 ms against Lumen's 2.6 ms (visual comparison only). — [GI-1.0](https://ar5iv.labs.arxiv.org/html/2310.19855)

**kajiya (Tomasz Stachowiak, Embark): screen-space ReSTIR GI plus world-space irradiance cache**
- 1080p frame in 8.4 ms on an RX 6800 XT. Indirect diffuse is about 2.3 ms and the irradiance cache about 0.55 ms. — [kajiya GI overview](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)
- Cache layout: 12 camera-aligned, sparsely allocated 32³ clipmaps, an indirection into a pool of up to 65,536 entries, L1 spherical harmonics, and a 4x4 octahedral reservoir per entry. Each entry gets 4 new candidate rays and 4 validation rays per frame. — [kajiya](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)
- Anti-leak mechanisms:
  1. **Voting:** query points become trace-origin candidates, so interiors stay dark.
  2. **Ranking:** an entry stores the lowest bounce index that touched it, so later bounces cannot override earlier ones.
  3. **Normal-offset lookups:** these reduce thin-surface leaks.
  
  Source: [kajiya](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)
- Multi-bounce: the cache feeds its own irradiance back into itself without double-buffering. The doc says the cache is "not temporally stable"; stochastic interpolation reduces the problem. Leaks and instability remain "with complex geometry below a certain scale". — [kajiya](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)
- ReSTIR validation lets radiance grow at most 10x per update. — [kajiya](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)

**Lumen (UE5)**
- Epic scalability targets about 8 ms for GI plus reflections at 1080p internal resolution, at 30 fps on consoles. — [Lumen technical details](https://dev.epicgames.com/documentation/en-us/unreal-engine/lumen-technical-details-in-unreal-engine); [Lumen performance guide](https://dev.epicgames.com/documentation/en-us/unreal-engine/lumen-performance-guide-for-unreal-engine)
- Software ray tracing needs walls at least 10 cm thick to avoid leaks. Leaks also appear in large cave-like spaces where trace distance is limited. — [Lumen technical details](https://dev.epicgames.com/documentation/en-us/unreal-engine/lumen-technical-details-in-unreal-engine)
- Temporal lag: indirect light pops in after fast camera moves, and lighting changes propagate slowly. Raising "Final Gather Lighting Update Speed" helps but costs more. — [Lumen technical details](https://dev.epicgames.com/documentation/en-us/unreal-engine/lumen-technical-details-in-unreal-engine)
- Surface cache: 12 cards per static mesh by default. Uncovered areas "will not bounce light". Splotchy multi-bounce indoors comes from low "Lumen Scene Lighting Quality". — [Lumen technical details](https://dev.epicgames.com/documentation/en-us/unreal-engine/lumen-technical-details-in-unreal-engine)
- Pipeline order: screen tracing runs first, then software or hardware ray tracing, with the surface cache as a texture-space final-gather domain. — [SIGGRAPH 2022 Advances, Wright et al.](https://advances.realtimerendering.com/s2022/SIGGRAPH2022-Advances-Lumen-Wright%20et%20al.pdf)

**DDGI / RTXGI probes (Majercik et al., JCGT 2019)**
- Visibility-aware interpolation with moment-based, Chebyshev (VSM-style) depth per probe, designed to resist leaking. — [NVIDIA research page](https://research.nvidia.com/publication/2019-05_dynamic-diffuse-global-illumination-ray-traced-irradiance-fields); [Morgan McGuire DDGI overview](https://morgan3d.github.io/articles/2019-04-01-ddgi/overview.html)
- The Chebyshev test is "very conservative… leaks" (NVIDIA GDC 2017 light-field-probe slides). — [McGuire GDC17](https://developer.download.nvidia.com/assets/gameworks/downloads/regular/GDC17/McGuire2017LightField-GDCSlides.pdf)
- GI-1.0 cites probe flatness and leaks as DDGI's weaknesses. GI-1.0 also states that screen probes "do not suffer from light and occlusion leaks" because they sit exactly on geometry. — [GI-1.0](https://ar5iv.labs.arxiv.org/html/2310.19855)

**Surfel GI (EA SEED GIBS, SIGGRAPH 2021 Advances, Halén and Brinck)**
- Hardware ray tracing plus a surfel discretization that caches and amortizes lighting over space and time.
- A grid acceleration structure keeps performance and memory predictable for environments of any size.
- Surfel radius is capped at the grid-cell size. Surfels are preallocated and recycled when no longer relevant.

Sources: [EA SEED](https://www.ea.com/seed/news/siggraph21-global-illumination-surfels); [slides](https://www.advances.realtimerendering.com/s2021/SIGGRAPH%20Advances%202021%20-%20Surfel%20GI.pdf)

**NRC (Müller, Rousselle, Novák, Keller, TOG 2021)**
- Online-trained radiance cache with no pretraining.
- Self-training, "reminiscent of radiosity", gives infinite bounces by iterating few-bounce updates.
- Reports "significant noise reduction at the cost of little induced bias".
- Updates plus queries cost about 2.6 ms at full HD. The research page does not name the GPU.

Source: [NVIDIA research](https://research.nvidia.com/publication/2021-06_real-time-neural-radiance-caching-path-tracing)

### Inferences
- **Our darker closed-gallery bounce** fits the failure that GI-1.0 and Lumen both document: feedback-based multi-bounce loses energy where the reflector is off-screen or the cache is coarse or immature. kajiya-style ranking or voting, or a GI-1.0-style "ray length < cell" hash bit, are cheap leak fixes to try.
- **The rim leaks** match the GI-1.0 case of dark and bright hits merged into one cell. The GI-1.0 bit and a kajiya-style normal offset are the two cheapest fixes.
- **Least bias for interior multi-bounce:** the evidence points to a path-space cache queried only after one or more real bounces, with a path-spread termination rule. That is SHARC with `SHARC_PROPAGATION_DEPTH` and the voxel-size check, or NRC. This beats probe or screen-feedback schemes because the cache error is attenuated by at least one BSDF bounce.
- **Cost bands seen on 2020–2022 desktop GPUs:** about 2–4 ms (GI-1.0, NRC, kajiya diffuse) and about 8 ms (Lumen GI plus reflections). An M1 Pro has roughly 1/4 to 1/6 of the ray-tracing and compute throughput of an RTX 3080. This ratio is my estimate, not sourced.

### Gaps
- No source gave a quantitative comparison against a path-traced reference (Cycles, PBRT) in Sponza-like interiors for SHARC, DDGI, GIBS or Lumen.
- No GIBS timings or memory figures were retrieved.
- No DDGI per-probe timings were retrieved; the original paper PDF was not read.

## Q2. What are SHARC's recommended parameters and known failure modes?

### Takeaway
The official guides give structural defaults (2^22 entries, 40 B per entry, about 4% of pixels as update paths, propagation depth 2, cone-spread and voxel-length gates). They give **no** numeric defaults for the LOD log base, sceneScale, accumulation-frame cap or stale-frame count; those values live in the sample code.

The documented failure modes are:
- hash collisions and overflow;
- performance loss from occupancy;
- artifacts when segments are shorter than a voxel;
- slow response with long accumulation;
- glossy misuse.

Leaking and flicker are not discussed.

### Cited findings
**Buffers and memory**
- Three buffers: hash entries (8 B), accumulation (16 B) and resolved (16 B), so 40 B per entry and about 160 MiB at 2^22. With SH directional encoding it is 64 B and about 256 MiB.
- Use power-of-two sizes. Raise the size for high depth complexity; lower sizes mean more collisions. Clear the buffers to 0 at load.

Source: [SHARC Integration.md](https://github.com/NVIDIA-RTX/SHARC/blob/main/docs/Integration.md); [RTXGI SharcGuide](https://github.com/NVIDIA-RTX/RTXGI/blob/main/Docs/SharcGuide.md)

**LOD and voxel size**
- The log base sets the size ratio between neighbouring levels and how levels are distributed by distance. It does not change the average voxel size.
- `sceneScale` sets the voxel size and is independent of screen resolution.
- `levelBias` adds finer levels near the camera or clamps the minimum voxel size.

Source: [Integration.md](https://github.com/NVIDIA-RTX/SHARC/blob/main/docs/Integration.md)

**Update pass**
- About 4% of paths: one random pixel per 5×5 block, at positions that change each frame.
- Each path segment is accumulated on its own: `SharcInit` runs per sample, and throughput and radiance reset to 1.0 after each submit.

Source: [Integration.md](https://github.com/NVIDIA-RTX/SHARC/blob/main/docs/Integration.md)

**Resolve pass**
- Per-entry compute pass that blends new data with resolved data.
- The maximum accumulated-frame input trades quality against response.
- `staleFrameNumMax` controls eviction and is floored by `SHARC_STALE_FRAME_NUM_MIN`. Small values hurt performance.

Source: [Integration.md](https://github.com/NVIDIA-RTX/SHARC/blob/main/docs/Integration.md)

**Query pass**
- Not used at the primary hit.
- Do not use the cache while the path segment is shorter than the voxel size (`GetVoxelSize()`).
- Glossy lobes may use the cache once `2·len·sqrt(0.5·a²/(1−a²))` exceeds the voxel size, where a = roughness².
- `SHARC_PROPAGATION_DEPTH` defaults to 2 when cache resampling is on.

Source: [Integration.md](https://github.com/NVIDIA-RTX/SHARC/blob/main/docs/Integration.md)

**Precision**
- Radiance is premultiplied by `SHARC_RADIANCE_SCALE` and stored as a 32-bit integer per component, accumulated with atomics.
- Debug helpers check for sample-count and radiance overflow.

Source: [SharcGuide](https://github.com/NVIDIA-RTX/RTXGI/blob/main/Docs/SharcGuide.md)

**Occupancy**
- About 10–20% occupied with a static camera; fast motion raises it. Fix with more entries or a lower stale threshold.

Source: [Integration.md](https://github.com/NVIDIA-RTX/SHARC/blob/main/docs/Integration.md)

**Responsive lighting** (`SHARC_ENABLE_RESPONSIVE_LIGHTING`)
- For fast-changing lights.
- The accumulation buffer must be cleared before every update pass.
- Adds overhead and reduces long-term accumulation.

Source: [Integration.md](https://github.com/NVIDIA-RTX/SHARC/blob/main/docs/Integration.md)

### Inferences
- **The slow ±3% oscillation** looks like an energy-feedback loop. Cache entries feed other entries (propagation), and each entry runs a capped moving average with stale eviction, so the system behaves like a damped iterative radiosity solve. Several features can push it into a slow limit cycle:
  - long accumulation caps;
  - eviction and re-seeding of entries in the closed gallery;
  - the integer radiance scale saturating or truncating at low energy;
  - a quarter-res update sampling pattern that is not stratified over time.
  
  Checks: log total cache energy per frame, sweep the accumulation cap and stale frames, and confirm that update pixels rotate over every block position.
- **Losing multi-LOD** removes the coarse levels that SHARC uses at distance. Distant queries then land in sparse fine cells that never mature (high variance, evicted before converged). That fits both the darker bounce and the instability. A GI-1.0-style projected-size rule (about 8 px) is a well-documented way to bring LOD back.
- **Normal binning** is not in the SHARC guides; the hash key in the reference code includes a normal. Our normal bins must also be consistent between the update and query passes; a mismatch causes energy bias.

### Gaps
- Numeric defaults (log base, sceneScale, accumulation frames, stale frames, radiance scale) were not in the docs read. Read `SharcCommon.h` and `HashGridCommon.h` in the SHARC repo to get them.
- No official SHARC millisecond timings were found.
- No official statement on SHARC light leaking or flicker was found.

## Q3. What does radiance cascades achieve in 3D (versus 2D), and is it a credible path to Cycles-level quality?

### Takeaway
Radiance Cascades (Sannikov) is solved and noiseless in **2D**. Holographic RC (2025) is "visually indistinguishable" from the 2D reference at 1.85 ms for 512² on an RTX 3080 Laptop GPU. In **3D** the shipped use (Path of Exile 2) is screen-space or 2.5D.

The first serious world-space 3D method is *Split Radiance Cascades* (Freeman, Sannikov, Pitt-Francis, arXiv 2607.20384, July 2026, revised October 2026). It is **diffuse-only**, stores probes in a sparse hashmap, and uses "ray splitting" from visible surfaces. That makes it structurally close to a hashed radiance cache with distance-banded intervals.

It is not yet a credible route to Cycles-level quality: no glossy, no published reference error numbers were found, and it is very recent.

### Cited findings
- **Holographic RC** (Freeman, Sannikov, Margel, arXiv 2505.02041, May 2025): single-shot, scene-agnostic 2D GI, noiseless with no stochastic ray tracing, "visually indistinguishable from the 2D reference". It takes 1.85 ms at 512² and 7.67 ms at 1024² on an RTX 3080 Laptop GPU. — [arXiv 2505.02041](https://arxiv.org/abs/2505.02041)
- **Split RC** (arXiv 2607.20384):
  - World-space probes in a sparse hashmap.
  - Ray splitting: rays are traced from visible surfaces and their contribution is assigned to cascades by hit distance.
  - Aim: "accurate real-time 3D diffuse GI".
  - Motivation: "leading implementations of RC either run in 2D or screenspace, due to the prohibitive costs of storing high-detail volumetric radiance information."
  
  Source: [arXiv abs](https://arxiv.org/abs/2607.20384); [GameDev.net](https://gamedev.net/news/4628-split-radiance-cascades-real-time-global-illumination-via-sparse-radiance-probes/)
- RC is used as Path of Exile 2's GI. — [Scribd copy of the RC paper](https://www.scribd.com/document/718626784/RadianceCascades); [80.lv](https://80.lv/articles/radiance-cascades-new-approach-to-calculating-global-illumination)
- World-space cascades can be queried anywhere; screen-space ones only on the G-buffer surface. — [community writeup via search](https://tlegoc.github.io/blogs/radiance-cascade/)
- Hobbyist and indie 3D implementations:
  - tmpvar `radiance-cascades-3d-grid`: dense world grids, C++/OpenGL, "rough/unoptimized". [GitHub](https://github.com/tmpvar/radiance-cascades-3d-grid)
  - Cody Bennett `three-rc`: 3D with screen-space probes plus a BVH in three.js. [GitHub](https://github.com/CodyJasonBennett/three-rc)
  - n1khy `radiance-cascades-wgsl`: WebGPU 2D/3D, "infinite-bounce". [GitHub](https://github.com/n1khy/radiance-cascades-wgsl)
  - Radiant engine v0.5.0: "experimental world-space 3D RC for diffuse mesh lighting". [GitHub](https://github.com/lestercorderomurillo/radiant-game-engine/releases/tag/v0.5.0)
  - A 2025 master's thesis gives a multi-parameter performance analysis of 3D RC. [DiVA](https://www.diva-portal.org/smash/get/diva2:2007296/FULLTEXT01.pdf)

### Inferences
- **2D versus 3D cost** (my understanding of the RC scaling argument, not re-verified from the PDF): in 2D, each cascade halves probe spacing per axis (4x fewer probes) and quadruples directions, so every cascade costs the same. In 3D, the spatial term falls 8x while directions rise 4x. Total memory is then dominated by cascade 0, which needs dense small-interval probes over the whole volume. This is why the 3D variants are screen-space or sparse-hashed.
- **Split RC versus our cache:** sparse hashed world-space probes fed by rays from visible surfaces is close to what our cache already does. The new part is assigning radiance to distance intervals (cascades), which gives correct near-field occlusion against far-field averaging. That idea, distance-banded or LOD-by-hit-distance storage, could be borrowed without adopting all of RC.
- **Cycles-level quality:**
  - RC is diffuse and irradiance-like, so glossy still needs path tracing.
  - The penumbra condition assumes the spatial resolution of each cascade suits its distance band; thin geometry below cascade-0 spacing still leaks in world space.
  - Treat it as a 2027-or-later research option, not a fix for current bias.

### Gaps
- Split RC timings, memory, scenes and reference error metrics: the PDF was too large to fetch, and the arXiv HTML returned 404.
- No published 3D RC comparison against Cycles or PBRT was found.
- No information was found on how Split RC handles thin walls.

## Q4. What do people on Twitter/X demonstrate (names, links, technique), and how much is marketing versus reproducible?

### Takeaway
The search tools did not surface Twitter/X posts directly. The reproducible community work sits on GitHub, YouTube and arXiv:
- Sannikov, Freeman and others for radiance cascades;
- tmpvar, Cody Bennett and n1khy for 3D RC demos;
- Tomasz Stachowiak's kajiya;
- AMD GI-1.0.

Open code with timings and documented failure modes (kajiya, GI-1.0, SHARC, Holographic RC) is reproducible. YouTube "without TAA, SSGI, DDGI" style videos give no reference comparisons and are closer to marketing.

### Cited findings
- YouTube demos claim real-time RC GI in 3D "without TAA, SSGI, DDGI…" and a "custom 3D architecture". Neither gives a reference comparison. — [YouTube 1](https://www.youtube.com/watch?v=-fBe0ZIu39Q); [YouTube 2](https://www.youtube.com/watch?v=TTI1QoHlCHE)
- kajiya publicly documents its own failure modes: the cache is "not temporally stable", leaks occur below a certain geometric scale, and micro-detail is eroded. This is honest, reproducible documentation. — [kajiya](https://github.com/EmbarkStudios/kajiya/blob/main/docs/gi-overview.md)
- GI-1.0 admits its UE5 comparison against Lumen used an incomplete plugin with approximated materials. — [GI-1.0](https://ar5iv.labs.arxiv.org/html/2310.19855)

### Inferences
- **Evidence ranking for planning:** (1) papers or SDKs with code and timings, (2) documented open-source engines (kajiya, Radiant), (3) video demos. Hobbyist "near-path-traced" demos usually show simple, open, sun-lit scenes. Closed interiors like the Sponza gallery are the stress test, and none of the demos found showed a reference error on one.

### Gaps
- Specific X threads (for example from Sannikov, Stachowiak, or the GI and graphics-programming Discords) could not be retrieved with these tools.
- No sourced list of Twitter/X demonstrators with links; this needs manual browsing.

## Q5. Is the NRC tiny MLP practical on an Apple M1 Pro (Metal hardware ray tracing, no tensor cores)?

### Takeaway
The NRC SDK officially targets D3D12 and Vulkan, with **training on Tensor Cores** and CUDA 13 runtime DLLs. It has no Metal path. No open-source Metal NRC was found.

Apple's Metal 4 tensor APIs (WWDC 2026) allow small in-shader networks. The fast "Neural Accelerator" matmul path is on A19/M5-class chips, so it is not available on M1 Pro. On M1 Pro an NRC would have to use simdgroup-matrix or plain fp16 ALU. It is likely several milliseconds at reduced query counts, which is plausible only as a quarter-res or secondary-vertex cache, not a drop-in.

### Cited findings
- NRC SDK (via RTXGI v2.0):
  - D3D12 and Vulkan; training "each frame on Tensor Cores"; ships CUDA 13 runtime DLLs; x64 and arm64 binaries.
  - Example at 1080p: training resolution 274×154 (about 2% of pixels), 8 bounces, 1 spp, about 192 MB total.
  - Paths terminate into the cache by a path-spread (ray-cone) threshold that controls the bias-versus-noise trade-off.
  - `selfTrainingAttenuation` is available.
  - Labelled experimental.
  
  Source: [NrcGuide](https://github.com/NVIDIA-RTX/RTXGI/blob/main/Docs/NrcGuide.md); [NRC repo](https://github.com/NVIDIA-RTX/NRC)
- NRC 2021: about 2.6 ms at full HD for updates plus queries, using fully fused networks. The paper says the method relies on matrix hardware and arithmetic rather than memory bandwidth. — [NVIDIA research](https://research.nvidia.com/publication/2021-06_real-time-neural-radiance-caching-path-tracing); [arXiv 2106.12372](https://arxiv.org/pdf/2106.12372)
- Metal 4 tooling: the ML command encoder runs pre-trained models, and an in-shader tensor API builds small networks inside shaders. It needs `-std=metal4.0`. — [WWDC26 session 359](https://developer.apple.com/videos/play/wwdc2026/359/)
- GPU "Neural Accelerators" are an A19/M5 feature; even the M4 Max predates them. — [Rigel arXiv 2606.12765](https://arxiv.org/pdf/2606.12765); [BaseRT arXiv 2607.19438](https://arxiv.org/pdf/2607.19438)

### Inferences
- **Paper details (unverified, from memory):** NRC's MLP is about 5–7 fully fused layers, 64 neurons wide, ReLU, with frequency and one-blob input encodings, trained on about 2^16 samples per frame.
- **M1 Pro cost estimate** (rough, my arithmetic):
  - About 2×64×64×6 ≈ 50 kFLOP per query.
  - Full 1080p queries (about 2 M) ≈ 100 GFLOP per frame. Quarter-res (about 0.5 M) ≈ 25 GFLOP.
  - Training (forward plus backward, about 3x, on about 65 k samples) ≈ 10 GFLOP.
  - The M1 Pro 16-core GPU peaks at about 5 TFLOP fp32 (about 10 fp16) and would reach perhaps 30–50% of that.
  - Result: about 5–15 ms at quarter-res. That exceeds our GI budget, so NRC is not practical on M1 Pro without heavy query reduction (for example, query only at secondary vertices of quarter-res rays).
- **simdgroup_matrix availability:** I believe M1 (Apple7) supports `simdgroup_matrix` 8×8 half or float in MSL 2.3+, which is the only matmul acceleration on M1. Not verified in this session.
- **Better fit for M1 Pro:** a well-tuned hashed cache (restored multi-LOD SHARC plus GI-1.0 or kajiya anti-leak tricks). Its cost is memory-bound and its reads are cheap. GI-1.0 and kajiya caches cost about 0.5–2 ms on desktop GPUs.

### Gaps
- No measured NRC-on-Metal or tiny-MLP-on-M1 timings exist in the sources found.
- No confirmation from Apple documentation of simdgroup_matrix throughput on M1 Pro.
- The NRC paper's exact architecture and timing breakdown could not be fetched (the PDF exceeded the size limit).
