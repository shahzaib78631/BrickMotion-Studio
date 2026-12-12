# Real-time / interactive path tracing on Apple Silicon with Metal ray tracing (2021–2026)

Scope note: M1 Pro is the target machine. Key fact up front: **M1/M2-family GPUs (Apple GPU families 7/8) have no fixed-function ray-traversal hardware**; Metal RT on them runs traversal on the shader cores. Hardware traversal arrived with M3 / A17 Pro (Apple family 9). Every number below is tagged with its chip.

## Q1. What ray budget is realistic on M1 Pro with Metal RT, and what dominates cost?

### Takeaway
No public source gives an M1/M1 Pro Metal rays-per-second figure; I searched specifically and found none. The indirect evidence says M1/M2 Metal RT is software BVH traversal on shader cores. Blender keeps MetalRT off by default there because its own compute BVH traversal is as fast or faster. That makes ray cost on M1 Pro ALU-, latency- and occupancy-bound, and divergence-sensitive, so the budget is a small fraction of a ray per pixel at 1080p. Budget growth has to come from cutting cost per ray (opaque geometry, short rays, coherence, small payloads, occupancy) or from tracing fewer rays and leaning on denoising and upscaling. More raw rays are not available.

### Cited Findings
- **Blender Cycles, M1/M2:** "for the M1 and M2 processors MetalRT is no longer an experimental feature… However it is off by default, as Cycles' own intersection code still has better performance when there is no hardware ray-tracing" — [Blender devtalk, Cycles Apple Metal device feedback](https://devtalk.blender.org/t/cycles-apple-metal-device-feedback/21868?page=22). Earlier note in the same thread: off by default "as it tended to decrease performance" — [devtalk p.10](https://devtalk.blender.org/t/cycles-apple-metal-device-feedback/21868?page=10).
- **Blender PR #120299** "Properly default to Metal-RT off unless GPU is a M3 or newer". PR #114296 "Apple M3 tuning including hardware raytracing" made MetalRT the Auto default on M3+ for path tracing and BVH builds — [PR 120299](https://projects.blender.org/blender/blender/pulls/120299), [PR 114296](https://projects.blender.org/blender/blender/pulls/114296). (The PR pages returned 403 to my fetcher; titles and summaries come from search snippets.)
- **One M1 Max data point** (anecdotal, user on battery), Junk Shop scene: GPU 26:50 vs GPU+MetalRT 24:42, so MetalRT was about 8% faster there. MetalRT vs Cycles' own BVH on M1-class is roughly a wash, and scene-dependent — [devtalk p.10](https://devtalk.blender.org/t/cycles-apple-metal-device-feedback/21868?page=10).
- **Forum opinion (no numbers):** ray queries in Metal are "slow on an M1. Slow enough to not be able to be realtime" — via search snippet of [MacRumors Apple silicon & RT thread](https://forums.macrumors.com/threads/apple-silicon-and-ray-tracing-performance.2408769/page-2). Low quality, anecdotal.
- **Forum relative figure (not rays/s):** in a GPU RT benchmark, one poster said an RX 6700 XT is about 3x faster than M1 Pro at RT (at 168 W) and an RTX 3060 Ti about 5x faster at similar power. The underlying numbers were not published — [MacRumors thread](https://forums.macrumors.com/threads/apple-silicon-and-ray-tracing-performance.2408769/page-2). Treat as rough.
- **Apple's own framing:** apps "typically intersect millions of rays with the scene every frame". No per-chip throughput is given in any WWDC session I checked — [WWDC22 10105](https://developer.apple.com/videos/play/wwdc2022/10105/).
- **M1 (Apple 7) GPU microarchitecture**, per Philip Turner's reverse-engineering — [metal-benchmarks](https://github.com/philipturner/metal-benchmarks):
  - ~208 KB register file per core, 384–3072 threads per core, ~60 KB threadgroup memory per core, 8 KB L1 data cache, 32-wide SIMD, 128 ALUs per core.
  - ALU utilisation maxes out at 24 SIMDs per core.
  - FP16 dual-dispatch needs 2 SIMDs. At low occupancy and ILP=1, FFMA32 takes 11.3 cycles vs FFMA16 3.9.
  - The ray-box intersection hardware is described as "hidden in plain sight" inside a general-purpose instruction, i.e. there is no traversal unit.
- **Pre-M3 occupancy is set by peak register usage:** "Without dynamic memory allocation, the maximum register usage in SIMD group dictates the occupancy." The talk's example: a register-heavy shader runs only about 4 SIMDgroups per core — [Apple tech talk 111375, Explore GPU advancements in M3 and A17 Pro](https://developer.apple.com/videos/play/tech-talks/111375/). This is the M1 Pro situation: one heavy branch in a ray kernel (e.g. glass or rough-gloss shading) caps occupancy for the whole kernel.
- **Pre-M3 traversal divergence:** each thread waits for the slowest traversal in its SIMDgroup, and different intersection-function types execute one after another — [tech talk 111375](https://developer.apple.com/videos/play/tech-talks/111375/). M3's fixed-function traversal and reorder stage exist specifically to remove this, which implies it is a dominant cost on M1/M2.

### Inferences
- **Divergence is the main cost.** On M1 Pro, incoherent secondary rays (rough reflections, diffuse GI) pay twice: software traversal plus SIMD divergence. Your +35% for roughness < 0.5 reflections fits this. Glossy lobes are less coherent than mirror rays but still traverse deep.
- **Your measured budget.** A quarter-resolution 1-spp diffuse GI pass at 1080p is about 0.52 M rays/frame (0.25 rpp). With shadow/NEE rays per GI hit it is roughly 1–1.5 M. With nothing published, your own measured timing is the best available calibration: time a ray-only pass (no shading) in `bmshot`, then divide by ray count to get ns/ray per ray type.
- **Planning range.** On M1 Pro, plan for roughly 0.25–1 traced ray per pixel per frame at 1080p30 for incoherent rays, and about half that at 60 fps. This is an extrapolation from your 23–36 ms and the lack of hardware traversal, not a sourced number. Cheap coherent rays (short AO, shadow rays with `accept_any_intersection`) can exceed that.
- **Hardware matters more than API choice.** Moving the same code to M3/M4/M5 should give a bigger jump in ray budget than any API-level change on M1 Pro. See the Blender 2x anecdote and the Apple 45% M5 claim below.

### Gaps
- No published Mrays/s for M1/M1 Pro/M1 Max Metal RT (primary, secondary, shadow) exists in sources I could reach. MacRumors and Blender PR pages returned 403. The MacRumors threads "m3-specific-tuning-for-hardware-raytracing" and "3d-rendering-on-apple-silicon" may hold user microbenchmarks.
- No quantified cost for alpha-tested / non-opaque geometry or intersection-function calls on M1 (vs opaque), beyond qualitative statements.
- No head-to-head intersector vs intersection_query timing on M1.
- No Blender Open Data median for M1 Pro or M3 Pro was retrievable; only M1 Max ~1,079 and M1 Ultra ~1,805 (via a Japanese report, [gazlog](https://gazlog.jp/entry/m5-ultra-mac-blender-score/)).

## Q2. Does Cyberpunk 2077's Mac port offer path tracing on M1-class chips? Techniques, upscaler, frame rates

### Takeaway
No. CD PROJEKT RED states **ray tracing on Mac is available only on M3 and newer chips with at least 16 GB RAM**, and path tracing sits under the Ray Tracing settings, so M1/M2 (including M1 Pro) get rasterised lighting only. Even on M3 Ultra and M4 Max, path tracing is playable only with MetalFX upscaling (Performance/Auto/DRS) and usually frame generation. A shipped AAA path tracer therefore needs hardware RT plus about 4x upscaling plus frame generation on Apple GPUs.

### Cited Findings
- **Official support page:** "Ray Tracing is available on M3 and newer chips and requires at least 16 GB of RAM." It is off in the default "For this Mac" preset. Recommended: M3 Pro 18 GB, RT Medium, 1800x1125 or 1080p with MetalFX DRS for 30 fps; M3 Max 36 GB for 60 fps — [CDPR support](https://support.cdprojektred.com/en/cyberpunk/mac/sp-technical/issue/2897/ray-tracing-on-mac).
- **System requirements:**
  - Minimum: M1 16 GB for about 30 fps at 900p internal.
  - Recommended 1080p60: M3 Pro 18 GB.
  - 1440p "High Fidelity": M2 Ultra / M3 Max.
  - "Very High Fidelity": M3 Ultra / M4 Max.
  - "MetalFX DRS will be required to hit the said FPS targets" — [Notebookcheck](https://www.notebookcheck.net/Cyberpunk-2077-Mac-system-requirements-confirm-lofty-hardware-demands-and-limited-ray-tracing-functionality.1059464.0.html).
- **M1/M2 and RT:** M1/M2 Macs don't support ray tracing in the game — [Tom's Guide benchmarks](https://www.tomsguide.com/gaming/we-benchmarked-cyberpunk-2077-on-mac-heres-how-well-it-runs-on-m1-m4-macs-vs-windows), [Tom's Hardware](https://www.tomshardware.com/software/macos/cyberpunk-2077-system-requirements-revealed-for-apple-silicon-macs-m3-pro-recommended-for-1080p-60-fps-gameplay) (search snippets).
- **Path tracing on Mac:** confirmed in the port at announcement — [TweakTown](https://www.tweaktown.com/news/101415/cyberpunk-2077-is-coming-to-mac-will-run-natively-on-apple-silicon-with-path-tracing/index.html), [TechSpot](https://www.techspot.com/news/105386-cyberpunk-2077-comes-apple-silicon-next-year-path.html) ("with path tracing and frame generation").
- **Measured frame rates:**
  - **M3 Ultra (80-core GPU), 1440p, max settings + path tracing, MetalFX Auto, frame generation on:** 50.64 fps average. The author estimates roughly half without frame generation — [Wccftech](https://wccftech.com/m3-ultra-running-cyberpunk-2077-ultimate-edition-maximum-settings-path-tracing/amp/).
  - **Mac Studio (TechRadar, chip per article, M3 Ultra-class), 4K RT + path tracing:** 20.74 fps; with MetalFX Performance, 38.61 fps — [TechRadar](https://www.techradar.com/computing/macs/i-played-cyberpunk-2077-on-an-usd8-000-mac-studio-and-while-it-doesnt-compete-with-my-rtx-5090-mac-gaming-is-no-longer-a-joke).
  - **Ray tracing (not path tracing), 1600p, MetalFX Performance:** M3 Ultra 62.13 fps, M4 Max (MBP 16) 57.52 fps. RT off roughly doubles fps — [TweakTown](https://www.tweaktown.com/news/106804/cyberpunk-2077-runs-at-1600p-61fps-on-macbook-pro-16-with-apple-m4-max-chip-and-ray-tracing/images/applenews-v4.png).
  - **M3 Max (40-core), 4K MetalFX Quality:** "runs a bit of path tracing", value questionable. FSR 3.1 frame generation felt jittery.
  - **M4 base (10-core GPU):** RT "technically supported" but brings performance "to a near halt".
  - **M1 Max (32-core):** 1080p High + MetalFX DRS, 60–90 fps indoors, >40 in combat, no RT — [Notebookcheck / Andrew Tsai tests](https://www.notebookcheck.net/Cyberpunk-2077-tested-on-M1-Air-M1-Max-M3-Max-and-M4-MacBook-Pro-Here-s-how-well-it-runs-on-each.1061925.0.html).
- **Technique:** MetalFX temporal upscaling with dynamic resolution (DRS), plus FSR 3.1 frame generation in the 2025 launch build (see above). I found no Digital Foundry technical breakdown of the Mac PT implementation.

### Inferences
- **Even CDPR's PT on M3 Ultra needs heavy upscaling.** Internal resolution at 1440p MetalFX Auto/Performance is about 720p–960p, at roughly 25 fps before frame generation. A 60-core-plus hardware-RT GPU path-traces only about 0.7–1 MPix internal at 25 fps. Applying that to M1 Pro (16 GPU cores, no RT hardware) points to a quarter-res-or-lower, 1-spp GI design like yours being the right regime. Full PT at 1080p on M1 Pro is not realistic at interactive rates.
- **What shipping titles do on M1.** CDPR chose to gate RT entirely to M3+, which suggests they did not find acceptable RT cost on M1/M2 for their workload.

### Gaps
- No Digital Foundry analysis of the Mac port's PT (sample counts, ReSTIR use, denoiser) was found.
- No PT numbers for M3 Pro / M4 Pro / M5.
- TechRadar's chip is presumably M3 Ultra; the article title says "$8,000 Mac Studio", so it is unverified in my fetch.

## Q3. Which Apple-specific optimisations give the biggest wins for ray-traced passes?

### Takeaway
Apple's quantified wins come from Metal itself:
- per-primitive data (10–16% in alpha-tested scenes);
- faster and parallel AS builds (2.3x and 2.8x);
- refit (+38%).

For M3+, use the `intersector` not `intersection_query` (queries disable the hardware reorder stage), one intersection function per routine, minimal payloads, and FP16. For M1 Pro specifically (no hardware RT, static register allocation), the biggest levers are:
- occupancy and register pressure: split heavy shading branches out of the trace kernel;
- opaque geometry everywhere possible, because every non-opaque or custom candidate returns to shader code;
- `accept_any_intersection` for shadow and visibility rays;
- short `max_distance`;
- keeping hybrid data in tile memory or avoiding round-trips;
- tracing fewer rays and leaning on denoising and upscaling (MetalFX denoised upscaler on Metal 4).

### Cited Findings
**Apple WWDC22 "Maximize your Metal ray tracing performance" (10105)** — [link](https://developer.apple.com/videos/play/wwdc2022/10105/)
- **Per-primitive data** (`[[primitive_data]]`) turns alpha-test intersection functions from a chain of dependent loads (instance → UV → material index → material) into one load: "10% to 16% performance improvement" in Apple's test app. Keep the struct small. It is also readable from intersection results and query candidates/commits, so it can be used for shading.
- **AS builds:** "up to 2.3 times faster on Apple Silicon"; refit "up to 38% faster"; parallel builds "up to 2.8 times faster". Use the same encoder and rotate a small pool of scratch buffers, since builds sharing a scratch buffer serialise.
- **Per-frame policy:** build primitive AS at load, refit deforming meshes, rebuild the instance AS every frame (cheap, a few thousand instances).
- **Instances cost:** "There is a cost for transforming the ray and then switching from the instance to the primitive acceleration structure. This occurs more often with overlapping instances." Merge small static meshes into one primitive AS with per-geometry transforms; it builds faster and is "faster to intersect".
- **Compressed vertex formats** (half, normalized int, e.g. `uint1010102Normalized`) and per-geometry transform matrices save memory and bandwidth.
- **Heaps:** allocate primitive AS from a heap and call `useHeap:` once instead of thousands of `useResource:` calls ("small performance improvement").
- **Intersection function stack depth:** keep it at 1 (default). Visible functions add depth; overflow is UB. Shader Profiler now gives per-line cost inside intersection functions.

**Apple tech talk "Explore GPU advancements in M3 and A17 Pro" (111375)** — [link](https://developer.apple.com/videos/play/tech-talks/111375/)
- M3 (family 9) adds a fixed-function traversal block plus a reorder stage that regroups intersection-function calls from rays across SIMDgroups into coherent SIMDgroups.
- **Best practices:**
  1. "Use the intersector API, not intersection queries, when possible": queries "increase the amount of ray trace scratch memory that must be read and written" and "disable the reorder stage".
  2. Write one intersection function per logical routine, not an uber-function.
  3. Minimise ray payload size, which decreases latency and potentially increases occupancy.
- **Dynamic caching (M3+):** registers, threadgroup, tile, stack and buffer memory share one on-chip cache allocated dynamically, so peak register use in one branch (their example: `shadeGlass`) no longer caps occupancy. Pre-M3 (M1/M2), it does.
- **FP16:** "execute[s] at peak throughput", uses fewer registers and less bandwidth; Apple recommends FP16 "wherever possible". M3 can co-issue FP32/FP16/INT for "up to 2x ALU performance" vs prior Apple GPUs.
- **Profiling:** RT scratch performance counters in Xcode show ray-data traffic through on-chip memory.

**Apple WWDC21 "Enhance your app with Metal ray tracing" (10149)** — [link](https://developer.apple.com/videos/play/wwdc2021/10149/)
- With `intersection_query`, control returns to the shader "each time the ray intersects a custom primitive or a nonopaque triangle". Opaque triangles do not return.
- Custom handling "could have a performance impact, depending on the use case". Multiple query objects need more memory.
- Apple's own advice: "we would recommend comparing the performance of both solutions" (intersector vs query). It gives no blanket rule for pre-M3.
- **Ray tracing from render (fragment and tile) pipelines** avoids writing G-buffer data out and reading results back "possibly several times".
- `extended_limits` has "a potential performance trade-off". Use it only if needed.
- **Motion:** instance motion is cheaper than primitive motion.

**Apple WWDC21 "Explore hybrid rendering with Metal ray tracing" (10150)** — [link](https://developer.apple.com/videos/play/wwdc2021/10150/)
- The raster G-buffer plays the role of primary rays.
- Shadows use `accept_any_intersection(true)` with short ranges (0.01–1.0 for local lights).
- AO uses `max_distance = 0.5`.
- Rough reflections: "tracing multiple rays in a cone and filtering".
- On Apple GPUs, ray tracing from tile shaders in a single render pass keeps intermediates in tile memory (less bandwidth and memory, cooler device).

**Apple WWDC23 "Your guide to Metal ray tracing" (10128)** — [link](https://developer.apple.com/videos/play/wwdc2023/10128/)
- Request only the intersector tags you need (`triangle_data`, `curve_data`, etc.).
- Set the `assume_*` geometry and curve hints on the intersector "for the best performance".
- Compaction is "especially valuable for primitive acceleration structures".
- Split static and dynamic AS. 3-level instancing cuts build time with "only minor impact on trace time".
- The AS viewer's "AABB traversals" heat map shows expensive regions.

**Metal 4 (WWDC25 "Go further with Metal 4 games", 211)** — [link](https://developer.apple.com/videos/play/wwdc2025/211/), [What's new in Metal](https://developer.apple.com/metal/whats-new/)
- **Intersection function buffers:** a DX-SBT-like layout with per-instance and per-geometry offsets, geometry multiplier = ray types, and base id = ray type. All threads in a SIMD must use the same IFB values.
- **New AS build flags** to prefer fast intersection or minimise AS memory, set per build.
- **MetalFX denoised upscaler** (`newTemporalDenoisedScalerWithDevice`):
  - Inputs: color, depth, motion, plus noise-free world-space normals (signed format), diffuse albedo, specular albedo (incl. Fresnel), linear roughness.
  - Optional: specular hit distance, denoise-strength mask, transparency overlay.
  - It replaces separate trace-denoise-composite passes and per-scene tuning. Apple's guidance is to "reduce your game's ray budget with denoised upscaler".
  - Pitfalls: correlated RNG, metals' colour belongs in specular albedo, normals must be world space.
  - No perf numbers given.
- **MetalFX frame interpolation** is new for all Apple platforms in 2025 ([Engadget](https://www.engadget.com/gaming/metal-4-for-macos-tahoe-26-introduces-new-gaming-features-like-frame-interpolation-183247623.html)).
- Metal 4 runs on M1 and later (search snippet from [Apple What's new](https://developer.apple.com/metal/whats-new/)). Whether the denoised upscaler is fast enough on M1 Pro is not stated.

**Philip Turner, Apple GPU microarchitecture (M1/M2)** — [metal-benchmarks](https://github.com/philipturner/metal-benchmarks)
- ALU utilisation saturates at 24 SIMDs per core.
- FP16 needs dual-dispatch from 2 SIMDs to reach full rate.
- Author's paraphrase of Apple's attitude: "Apple would rather you spill to device memory than create chances to decrease ALU utilization".
- Transcendentals are slow: RSQRT32 has ~9-cycle latency; sin is 9 per core-cycle vs FMA 256. Integer 64-bit add is emulated (4 cycles), and IMULHI ~9.8 cycles. Relevant for PCG/hash RNG and hashed radiance cache keys: prefer 32-bit hashes.
- Only 32-bit atomics on pointers. M2 added non-returning UInt64 min/max; M1 lacks it. This matters for hashed-cache insertion on M1 Pro.

**Hardware generation deltas**
- **M3:** first hardware RT (traversal unit plus reorder) — [tech talk 111375](https://developer.apple.com/videos/play/tech-talks/111375/).
- **Blender:** users and Geekerwan reported ~2x Cycles speedup from MetalRT on M3 (anecdotal). A commenter contrasted it with OptiX's ~3x over CUDA. Octane claimed 2x–12x in heavily instanced scenes (search snippets of [MacRumors 3D rendering thread](https://forums.macrumors.com/threads/3d-rendering-on-apple-silicon-cpu-gpu.2269416/page-87), unverified).
- **Anecdote:** code written for M1 saw "huge" gains on M3 Max with no changes ([MacRumors M3 tuning thread](https://forums.macrumors.com/threads/m3-specific-tuning-for-hardware-raytracing.2421278), search snippet).
- **M5** (Oct 2025):
  - "third-generation ray tracing engine", "up to 45 percent graphics uplift in apps using ray tracing" vs M4;
  - a Neural Accelerator per GPU core, ">4x peak GPU compute" for AI vs M4 — [Apple Newsroom](https://www.apple.com/newsroom/2025/10/apple-unleashes-m5-the-next-big-leap-in-ai-performance-for-apple-silicon/).
- **Blender Open Data (Metal):**
  - M4 Max avg ~5,208 — [9to5Mac](https://9to5mac.com/2024/11/17/m4-max-blender-benchmark);
  - M5 Max ~8,113, M3 Ultra ~7,234, M5 Ultra (80-core) ~15,350 on Blender 5.2, ~4% behind RTX 5090;
  - M1 Max ~1,079, M1 Ultra ~1,805 — [gazlog](https://gazlog.jp/entry/m5-ultra-mac-blender-score/), [Notebookcheck](https://www.notebookcheck.net/M5-Ultra-vs-RTX-5090-80-core-M5-Ultra-GPU-crushes-RTX-5080-trails-5090-by-less-than-5.1404951.0.html).
  - So M1 Max → M4 Max is about 4.8x and M1 Max → M5 Max about 7.5x in offline path tracing. M1 Pro (16-core) is roughly half an M1 Max.

**Hobbyist / indie Metal path tracers**
- **ThreeRT** (meshy-dev): Rust/wgpu with hardware ray queries on Metal. Claims 60 fps in production scenes with a moving camera "on a laptop"; chip unspecified, unverified — [README](https://raw.githubusercontent.com/meshy-dev/ThreeRT/main/README.md).
- **Brown CS2240 Metal path tracer:** "significantly faster" on M1 than Intel Macs, no numbers — [GitHub](https://github.com/j-f1/brown-cs2240-final).
- **ShaderMetal** (Minecraft hybrid Metal RT lighting): reports remaining noise and frame-time spikes — [GitHub](https://github.com/LingXiFox/ShaderMetal).
- **Others:** NuoModelViewer (Metal RT viewer, [GitHub](https://www.Github.com/middlefeng/NuoModelViewer)), Clive2 ([GitHub](https://github.com/pmclaugh/Clive2)).
- None publish M1 Pro rays/s or real-time PT frame times.

### Inferences (ranked for an M1 Pro hybrid renderer like ours)
1. **Occupancy via register pressure.** This is pre-M3 specific and likely the largest lever. Move expensive shading (glass, rough-gloss BRDF eval, cache lookups) out of the trace kernel. Wavefront-lite works: trace kernel writes a compact hit record, then per-material shade kernels run. Alternatively keep the megakernel but make heavy branches non-inlined or rare. Apple's own `shadeGlass` example is exactly this problem. On M3+ dynamic caching weakens the argument, so a megakernel becomes more attractive there. Use the Xcode occupancy/limiter counters to confirm.
2. **Mark everything opaque that can be.** Route alpha-tested geometry through a separate geometry/instance with a ray mask, so most rays (GI, rough reflections) skip it or treat it as opaque. Use per-primitive data for the alpha test (10–16%).
3. **Visibility rays:** `accept_any_intersection(true)` plus a tight `max_distance` for shadow/NEE/AO rays. Short GI rays with a radiance-cache fallback (hit the hash cache beyond N metres) cut traversal depth.
4. **FP16 payloads and math, small payloads.** Hash and RNG in 32-bit; avoid 64-bit integer ops (emulated on M1).
5. **Reduce rays, not ms/ray.** Rough reflections (< 0.5 roughness) at quarter or half res with the cache as the fallback for roughness above ~0.3, which is the "cone + filter" approach Apple suggests. Adopt the MetalFX denoised upscaler on Metal 4 if its M1 Pro cost is acceptable; this needs measuring.
6. **Fewer, merged instances.** Brick models have many small instances; overlapping instances add transform/switch cost per Apple. Merge static parts into fewer primitive AS. Compact AS, and use the fast-intersection build flag on Metal 4.
7. **On M3+:** prefer `intersector` over `intersection_query`, and split intersection functions. On M1 Pro the choice is empirical (Apple says benchmark both). There is no reorder hardware to lose, but queries still return to shader code for every non-opaque candidate.

### Gaps
- No quantified M1 numbers for any-hit / alpha-tested cost, `intersection_query` vs `intersector`, or megakernel vs wavefront on Apple GPUs.
- No public Apple guidance specific to wavefront path tracing; Blender Cycles' Metal backend is wavefront-style but its tuning notes are in PRs I could not fetch (403).
- Not reached: Unreal Engine Mac hardware-RT/Lumen numbers, Redshift on Mac numbers, and Octane primary sources.
- Not reached: Twitter/X posts by Mac graphics developers. The fetch tooling cannot access X.
- No M1 Pro cost figure for the MetalFX denoised upscaler.
