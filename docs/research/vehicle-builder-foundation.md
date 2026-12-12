# BrickMotion Studio vehicle builder foundation

7 December 2026 · Repository audit, research review, and proposed first milestone

## Decision

Build on the existing `bmcore` assembly kernel. The generator should choose the combination of buildable subassemblies that best realizes the defining lines of each car. Solve the windscreen, roofline, door shoulder, wheel arches, and front and rear faces as a coupled design. Engineer their hidden mounts, verify the assembly sequence, and rank the surviving designs in matched views. Each construction technique should be small enough to replace, like a sideways-built intake with two accessible mounts, a particular visible contour, and a verified set of part-colour combinations.

Start with original eight-stud-wide street cars on Car8’s existing Speed Champions platform. Use the existing wheelbase and wheel kit for the first experiment so the comparison isolates bodywork. The work should demonstrate an original, brief-specific exterior that a builder can assemble from the exported parts list and instructions. The wider vehicle architecture can generalize after that experiment establishes which tradeoffs matter.

## What the current systems establish

| Existing path | What to keep | Where quality is constrained |
| --- | --- | --- |
| Car8 recipes and `bm car8` | Real wheel and chassis systems, typed attachment, mirrored parts, recipe data, fast rejection, and MPD export. | A legal front, cabin, and rear can meet mechanically while their visible lines disagree. The existing `craft` gate checks specific cockpit rules and reports SNOT and half-stud percentages. It passes the mesh supercar with an empty cockpit. [Car8 gate implementation](../../native/core/src/gen/car8/gates.cpp) · [Recipe implementation](../../native/core/src/gen/car8/recipe.cpp) |
| CarForge-Net and CarCritic-Net | Brief interpretation, a fast choice of starting platform and modules, and baseline candidates. | The decoder picks existing front, cabin, and rear modules. Training uses a random sample split, so reported accuracy leaves family-level generalization unmeasured. The critic’s target derives from SNOT and, for synthetic builds, piece count. Those metrics measure different things from expert craftsmanship. [Decoder](../../python/car8/neural_designer.py#L175) · [Split](../../python/car8/train_carforge.py#L254) · [Synthetic labels](../../python/car8/neural_dataset.py#L526) · [MOC labels](../../python/car8/neural_dataset.py#L590) |
| Forge and the DNA/SDF car pipeline | A transactional C++ assembly service, geometry diagnostics, motif mining, support routing, standardized rendering, and two useful comparison baselines. | The Forge critic’s repair function mainly caps exposed studs. The DNA pipeline’s decision rule rewards surface error, family count, slab usage, and curvature, with no requirement to certify all moves. A low surface error can still yield a solid, stepped windshield area. [Orchestrator](../../python/forge/orchestrator.py#L587) · [DNA pipeline](../../python/brickgen/car_pipeline.py#L835) · [Forge SDK](../../python/forge/brick_sdk.py#L266) |

### Reproduced checks

I ran the existing local `bm` binary against three checked-in MPDs and generated a fresh Car8 GT. All four returned `PASS`. All had one connected component, zero reported overlaps, and four wheel keep-out volumes. Their assembly results differed.

| Model | Parts | Assembly moves certified | Visual observation |
| --- | ---: | ---: | --- |
| Car8 slice 1, 8-wide | 88 | 93/93 | Real wheels, glass and curved arches establish the stance. The flat door panel and open rear flank interrupt the shoulder line. [Comparison render](../diagnostics/car8/slice1-compare.png) |
| Fresh Car8 GT, 8-wide | 216 | 226/226 | Build and repository colour checks ran. The saved fleet sheet shows the GT-style deep squared bumper and similar front-edge treatments repeated across some styles. That sheet is a prior render. The fresh MPD render was blocked by unavailable Metal. [Saved fleet sheet](../diagnostics/car8/fleet-showcase.png) |
| Forge Apex Fastback, 16-wide | 496 | 532/536 | A coherent roof profile and actual glazing survive. The glazing transitions and layered bumpers read as separate components from several views. [Render sheet](../diagnostics/car8/forge_v2/forge_v2_apex_fastback_sheet.png) |
| Forge mesh supercar, 16-wide | 783 | 819/823 | The silhouette reads as a low sports car, while the stepped hood and solid, tiled cabin lose defining surfaces. The cutaway exposes a solid interior. [Render sheet](../diagnostics/car8/forge/forge_mesh_supercar_sheet.png) |

These are diagnostic examples across two scales. The baseline for a head-to-head quality comparison is the current eight-wide GT or equivalent per brief. The two Forge checks establish four unresolved moves each under this planner. They leave open whether a human can find a different sequence. In the implementation, certification and stability are soft checks, and Forge’s SDK defaults certification to off. The wheel check infers volumes from detected tyres and samples intersections with mesh vertices while exempting nearby arches. A four-volume pass is useful evidence about this check. Rolling clearance and passenger space need their own evidence. The current colour table combines model sightings with manually supplied pairs. Treat that table as a candidate prior and track production evidence for the exported bill of materials. [Gate severity](../../native/core/src/gen/car8/gates.cpp#L325) · [Wheel volumes](../../native/core/src/gen/car8/keepout.cpp#L47) · [Forge verification defaults](../../python/forge/brick_sdk.py#L846) · [Colour table source](../../python/car8/colour_table.py#L154)

## What the research supports

| Primary source | Transfer to BrickMotion | Question the vehicle prototype must answer |
| --- | --- | --- |
| **Legolization**, SIGGRAPH Asia 2015 | Evaluate shape and structure explicitly. Its force-based model motivates testing vulnerable joints and load paths beyond a ground-support margin. | Which simplified estimates predict whether a low-slung car’s door skins, bumper, or wing survives ordinary handling? [Paper](https://www.cs.columbia.edu/~yonghao/siga15/luo-Legolization.pdf) |
| **LEGO Sketch Art**, SIGGRAPH Asia 2023 | Fit the important contour before filling the rest. Apply that order to the car’s roofline, arch outline and shoulder, using parts or motifs with compatible support. | How much visual gain survives coupling the contours across multiple views of one 3D assembly? [Presentation and method](https://asia.siggraph.org/2023/index.html%3Fpost_type%3Dpage%26p%3D14494%26id%3Dpapers_105%26sess%3Dsess169.html) |
| **BrickGPT**, CVPR 2025 | Validate during generation and roll back failed moves. Its small palette makes it a useful example of physically constrained search with limited exterior expressiveness. | What should one backtracking step replace when an arch, sill and intake share supports? [Paper](https://arxiv.org/abs/2505.05469) |
| **LegoACE**, SIGGRAPH Asia 2025 | Multi-view surface normals and training on partially built assemblies improve geometric fidelity. The paper’s broader experimental vocabulary includes wheel parts. | Can the same conditioning improve search over Car8’s existing part palette and verified mounts? [Paper](https://doi.org/10.1145/3757377.3763881) |
| **BrickNet**, CVPR 2026 | Use a typed connector graph and relative placements. Large, human-designed CAD corpora also offer a source of mechanisms to study. | Can small extracted techniques transfer across wheel kits and body sections after passing our checks? [Paper](https://arxiv.org/abs/2604.22984) · [Project examples](https://kulits.github.io/BrickNet/) |
| **BrickWright**, 2026 preprint | A model performs better with an assembly API and specific validator feedback. Its feasibility metric focuses on real parts, intersections and connectivity. | How much quality comes from giving the model freedom to propose legal candidate graphs versus simply selecting better motifs? [Paper and demos](https://avalovelace1.github.io/brickwright/) |
| **BrickBench**, 2026 preprint | Evaluate validity, alignment, and design independently. Its authors report that leading agents still fall short of human design despite satisfying many verifiable requirements. | Will experienced builders prefer our assemblies for vehicle-specific reasons in blinded, matched-scale comparisons? [Paper](https://arxiv.org/abs/2610.12452) · [Benchmark](https://brickben.ch/) |
| **Assemble Them All**, SIGGRAPH Asia 2022 | Search for accessible assembly sequences using disassembly. Keep explicit precedence and clearance where modules join. | Where do legal final poses trap clips, tiles, or glazing during real insertion? [Project and paper](https://assembly.csail.mit.edu/) |

Use official builds as technique references and calibration cases. The GR Supra provides a coupe reference, the Porsche 963 a low prototype racer, and the Mustang Dark Horse a long-hood shape. Inspect wheel-to-body proportions, the front edge of the glazing, and how the construction changes direction around the arches. Use independent MOCs with recorded source permissions for evaluation and any retained training material. [GR Supra instructions](https://www.lego.com/en-us/service/building-instructions/76901) · [Porsche 963 instructions](https://www.lego.com/en-us/service/building-instructions/76916) · [Mustang Dark Horse instructions](https://www.lego.com/en-us/service/building-instructions/76920)

### LegoACE follow-up

- **What the paper demonstrates.** LegoACE conditions a transformer on text or multi-view surface normal maps and predicts a sequence of positions, rotations, and part IDs. On its multi-view ablation, training with renders of partial assemblies reduced Chamfer distance from 13.23 to 10.32. Preference optimization using geometric similarity reduced it further to 7.96. In a separate study of 35 participants, LegoACE received 87% preference against BrickGPT on text-conditioned samples. The 82% connectivity rate applies to an unconditional micro-building experiment with manually inspected samples. These experiments measure geometric fit, preference against a basic-brick baseline, and small-model connectivity. Wheel motion, legal part-colour pairs, and vehicle assembly sequences remain open. [Paper, §§3.3 and 4](https://doi.org/10.1145/3757377.3763881)
- **What can be used from the release.** The paper describes 9,314 types in LegoVerse and shows a car with wheel elements. The released model card documents 28 part types and 20 rotation classes. The linked list includes the `11477` curved slope used in the GT door. Car8’s tyre, rim, mudguard and canopy fall outside that list. The inference script takes its ranges from dataset-specific dictionaries, and the checkpoint bundles omit the dictionaries needed to reproduce the intended mapping. The tokenizer assigns a fixed output colour, and the decoding mask checks position, rotation and part token ranges. A legal mate, collision-free pose or order of assembly still requires verification. This is a paper and code review. Checkpoint capabilities beyond the documented release remain unverified. [Model card](https://huggingface.co/VAST-AI/LegoACE) · [Part list](https://github.com/VAST-AI-Research/LegoACE/blob/main/utils/brick_ids.py) · [Tokenizer](https://github.com/VAST-AI-Research/LegoACE/blob/main/model/tokenizer.py) · [Mask](https://github.com/VAST-AI-Research/LegoACE/blob/main/model/logitsprocessor.py) · [Checkpoint files](https://huggingface.co/VAST-AI/LegoACE/tree/main/mv)
- **What to test in BrickMotion.** For the same set of front-quarter candidates, compare the current contour and landmark ranking with a ranking that also uses aligned front, side, top and three-quarter normal maps. Render the installed chassis and completed zones as partial assembly context. Score the target zone and preserve the same wheel kit, inventory, attachment constraints and candidate budget in both variants. Track the top-ranked feasible result’s silhouette and crease error, then compare builder preference blind. If the extra views improve both, train a lightweight proposer or ranker over Car8 techniques using full and partial assemblies. Use geometry as one training signal and add builder judgments of features and transitions. The paper’s preference labels come from Chamfer distance, so their improvement supports closer shape reconstruction. [Paper, §3.3.3 and Table 3](https://doi.org/10.1145/3757377.3763881)

## Architecture

```mermaid
flowchart TD
    A[Brief, optional reference views and inventory] --> B[Vehicle design spec]
    B --> C[Platform and feature geometry]
    C --> D[Enumerate compatible construction techniques by zone]
    E[Part catalogue and technique library] --> D
    D --> F[Search across zones and hidden mounts]
    F --> G[Replay, collision, motion and assembly checks]
    G -->|Local fault| F
    G -->|Verified candidate| H[Matched views and design ranking]
    H -->|Specific visual defect| F
    H --> I[MPD, parts list, build steps and run report]
```

### 1. Represent design intent before issuing placements

Extend Forge’s existing blueprint with a versioned vehicle spec. Record width and wheel kit, axle positions, overhangs, floor and roof heights, wheel-arch curves, side shoulder, windscreen rake, side-window polygon, and the positions and roles of lamps, grilles and intakes. Each feature has a required or preferred status and a tolerance. Keep body width and total wheel-to-wheel width explicit. A reference image supplies measurements or suggestions with uncertainty. At a single viewpoint, hidden visual decisions remain parameters the controller can vary.

Plan in chassis-relative LDraw units and keep the current Car8 frame (up −Y, forward −Z). Fit the wheel stance, arch envelope and available transparent windscreen before locking the roof and shoulder. Represent crisp creases as intentional boundaries. Mark glass, apertures, wheel wells and cockpit space explicitly so a shape solver can tell a hole from a missing panel. The SDF or surface mesh remains useful for sampling clearance, projected contours and visible deficits. [Car8 frame and anchors](../../native/tools/bm/cmd_car8.cpp#L84) · [LDraw specification](https://library.ldraw.org/documentation/ldraw-file-format/ldraw-file-format-specification)

### 2. Build a catalogue of evidence-backed parts and techniques

Store a canonical part and variant ID, handed partner, connector frames and limits, collision proxy, visible surface samples, part roles, and part-colour evidence. Start with the existing LDraw assets, connector data, and Car8 catalogue. Record whether a part-colour pair is explicitly backed by an element mapping or inventory, has only been seen in CAD, or is unknown. Keep optional market availability and user-owned quantity separate from the existence of a moulding. Substitute hidden colours only if they remain hidden across the review views and the user’s constraints permit the change. Visible substitutions should trigger a palette or part decision. [LDCad shadow library](https://www.melkert.net/LDCad/tech/shadowLib) · [BrickLink known and official colours](https://www.bricklink.com/help.asp?helpID=145) · [BrickLink element mapping](https://www.bricklink.com/v3/api.page?page=get-item-number)

Turn the existing motif miner and the best sections of `.car8` recipes into a bounded library of **attachable techniques**. Each entry carries its internal mate graph, anchor and support options, allowed orientations and mirror mapping, exposed surfaces, intentional seams or voids, insertion approaches, and inventory requirements. Attach a source and transformation record. Normalize to the local attachment frame. Index by role plus geometry, for example “recessed side intake with a continuous upper edge, enough space behind it for a bracket, and a shallow flank taper.” Exterior choices include wedge plates, curves, panels, inverted slopes and sideways-built SNOT surfaces. Hidden choices include adapters, reinforcement and colour-neutral supports.

For the first data pass, hand-author or curate a few alternatives per feature. Mine higher volumes after confirming that retrieved patterns can replay on other cars. Deduplicate by local connector graph and surface signatures, and split evaluation by builder, vehicle family and source lineage. Recolours, mirrored copies and variants of the same source stay on one side of a split. Store scored region comparisons, plus rejected candidates and their exact reasons, for later learning. [Existing part usage atlas](../../python/forge/part_usage_atlas.py) · [Existing motif miner](../../python/forge/motif_miner.py)

### 3. Solve the visible shell and its supports together

1. **Enumerate.** For each zone, retrieve candidates by role, fit their anchored connector frames, and derive poses from mates. Include alternate support stacks, mirrored transforms and permitted mouldings. Reject conflicts with immutable wheel, cockpit and platform constraints early. Cache tested candidates by platform revision, target zone, palette and catalogue revision.
2. **Compose.** Begin with a small deterministic beam search over coupled choices. A beam state carries chosen techniques, occupied ports, inventory, pending supports and insertion constraints. Expand the choices with the fewest feasible options first. Preserve several distinct surface treatments so a locally plausible roof or arch cannot force a single outcome. For a bounded dense region, compare with CP-SAT using binary technique variables, one compatible choice per required feature, pairwise conflicts, shared port capacity, seam compatibility and inventory limits. Use exact mating and collision verification on selected sets. A rejected combination yields a local conflict for the next search pass. [CP-SAT documentation](https://developers.google.com/optimization/cp/cp_solver)
3. **Verify and repair.** Use Forge checkpoints and rollback around multi-part placements. Check seam attachment and motion, then validate assembly access. A lost wheel clearance can invalidate the arch and its mount. A discontinuous shoulder can reopen sill, arch and fascia choices while retaining the verified platform. Every failed attempt records affected parts, zones, a witness view or geometry, and the best verified candidate so far.
4. **Rank.** Among verified models, minimize landmark and silhouette error in orthographic views and score feature continuity and feature legibility. Evaluate unintended visible seams, false apertures, over-thick edges and exposed structural elements where the brief calls for finished bodywork. Normalize measurements by stud pitch or wheel diameter. Let designed seams and studs contribute to the chosen style. Keep the individual scores in the run report. A vision model can suggest a localized defect or rerank close candidates after calibration against builder judgments.

Consider a low GT with a recessed intake behind the front arch. A search candidate includes the arch’s trailing edge, the first section of door skin, the black inset, and the bracket that sets its depth. Their shared constraints are an uninterrupted shoulder, a real recess visible in three-quarter view, positive tyre clearance, structurally sound mounts, and an insertion sequence that leaves the bracket accessible. An alternative can trade a specialized curved part for two wedges with a matching outline. Accept or reject the entire feature against those conditions. A standalone tile, or a whole-car module swap, gives the search less control over this specific problem.

### 4. Define what the exported result certifies

Keep one native source of truth for part geometry, joints, overlap queries and planner certification. Add a vehicle-level acceptance report above it. The report records pass, fail, or unchecked for each required item, and the engine publishes a buildable output only after all required checks pass. Diagnostic MPDs can still represent intermediate candidates. A timed-out or unsupported check returns the unresolved region and reason. Scope tolerances to the exact known joint or geometry case and expose their use in the report.

| Required evidence for the eight-wide prototype | Verification |
| --- | --- |
| Correct moulds and colours | Resolve every BOM lot to a canonical part and recorded colour evidence. Check quantity constraints when the brief supplies inventory. |
| Vehicle geometry and motion | Check width, ground clearance, wheel count, wheel axes and clearances for all specified positions. Use actual tyre and wheel geometry or a conservative swept bound, including the interior of arches. Reserve cockpit volume when specified. |
| Legal, supported construction | Verify connector engagement, conflicts, and duplicate parts. Check body panels and chassis ties for planned support and unintended freedom. Use static support and local reinforcement as digital evidence. Validate physical handling with a built sample. |
| Assembly and export | Replay the assembly plan and require a complete digital certificate. Attach detailed failing move IDs. Round-trip the exported MPD and compare part IDs, poses, colours and submodel membership. Reconcile its parts list with the BOM. |

Use a staged candidate budget so expensive planning and rendering run only on survivors. Record the spec, seed, catalogue and motif revisions, kernel revision, budgets, shortlisted alternatives, and stage timings. This makes a failed car reproducible and makes it possible to compare solver changes on the same brief.

Calibrate with small failing controls in addition to good cars. Include a glass piece with a correct silhouette but a trapped insertion path, a tyre that contacts the inside of a fender, a front panel that pivots on an unintended single attachment, and a visible moulding with only a CAD colour sighting. Build a small sample in physical LEGO and record the first instruction step that needs intervention, any visible panel movement when lifted at the chassis, and whether all wheels rotate freely by hand and during a straight roll. Those observations can guide changes to clearances and support checks.

## An experiment that can decide whether to proceed

**First deliverable — one redesigned front quarter on the existing GT.** Freeze the current chassis, wheelbase, palette, wheel kit, cabin and rear. Target the fender-to-door shoulder, headlights and recessed intake together. Start from a measured side silhouette, a front mask and a short design brief. Author at least three visibly different connector-compatible treatments with alternate supports, then have the solver choose and assemble one. Generate variants by changing feature targets such as intake depth or lamp position. Demonstrate the changes in the relevant geometry while reusing the frozen assemblies. This is a concrete test of the search representation, catalogue and handoff to instructions.

**Comparisons.** Retain the unmodified GT and a manually selected legal motif baseline. Compare them with geometry-guided synthesis and then the full paired search with support verification. Evaluate both a finished neutral render and a cutaway. Show exact side, front and rear views and matched front and rear three-quarter views using the same scale, lens, lighting, and colours. Use tighter detail views to explain close calls. Preserve revisions and rerun on fixed seeds.

**Expansion test.** After the region experiment works, freeze 12 unseen, original briefs across prototype racer, modern GT and classic coupe, four per family. Include both text and orthographic reference briefs, plus at least one case with a constrained palette. Use three independent experienced builders for blind, randomized pairwise judgments against the strongest comparable current baseline. Ask about stance and silhouette, readable vehicle features, continuity across zones, and credibility of part choices. Record preferences, ties and where the eye goes wrong. Separately log geometry errors, verified yield, assembly failures, candidate counts, and runtime. Track missing candidates against all 12 briefs. A suggested pilot bar is a verified result on at least 10 of 12, a majority preference for the new result on at least 9 of 12, and at least one physical build from the generated BOM and steps with freely rolling wheels and no improvised changes. Treat that small pilot as an engineering decision point.

**What to learn from failure.** Low retrieval coverage means expand the techniques or anchor interfaces for that feature. Frequent clashes between individually valid zones point to a missing joint constraint or shared seam. Low digital yield with visually strong mockups points to support or insertion planning. High digital yield with weak builder preference points to the design spec, candidate geometry, or the ranking signals. Train a learned proposal or critic only after the benchmark can distinguish those causes and the optional learned component can beat its deterministic baseline on held-out families.

### Runnable GT front-quarter prototype

The prototype builds the Cartesian product of three lamp treatments, two intake depths and two shoulder shapes using connector-mated Car8 recipes. It measures the geometry from the assembled LDraw triangles and ranks only candidates that pass colour, connectivity, overlap, wheel keep-out, standing stability, and complete assembly checks. The chassis, wheels, and rear are compared to the stock GT by part, colour, and transform. The edited recipe slots sit inside the GT's front and cabin modules.

Run from the repository root using the existing Python environment and native `bm` binary. Distances are in LDraw units (20 LDU per stud). Use a new output directory for each run.

```sh
PYTHONPATH=python python/.venv/bin/python -m car8.front_quarter \
  --out .cache/car8/gt-blade

PYTHONPATH=python python/.venv/bin/python -m car8.front_quarter \
  --out .cache/car8/gt-projector \
  --lamp-width 20 --lamp-height 18 --intake-depth 0 --shoulder-inset 0
```

The run exports the stock and selected MPDs, the BrickLink parts list, the selected module recipes, a separately checked assembly plan, a matched four-view `bmshot` sheet, and a JSON report of all candidates. Pass `--reference` with a chassis-aligned GT-format MPD to get both an outline-based choice and a choice that also scores depth and normal differences. Use `--skip-shots` to generate the build artifacts on a host without Metal access. The same matched cameras can render existing exports with `python/.venv/bin/python python/car8/render_sheet.py selected.mpd --against baseline.mpd --out comparison.png`.

On the first sweep, all 12 combinations passed the digital checks. The default brief selected a 212-piece design with blade lamps, a backed recess, and a chamfered shoulder. It measured 10 LDU in visible lamp height and 8 LDU of intake depth, versus 20 LDU and 0 LDU on the stock GT. The alternate brief selected 216 pieces with round projector lamps and the stock intake and shoulder. The reference-ranking smoke test used the generated blade variant as a known target. The visual review identified a narrow gap under the side beltline.

For the new treatments, catalog listings confirm the clear plate, black intake backing, and dark-blue handed shoulder tiles. [Plate 3022](https://www.bricklink.com/v2/catalog/catalogitem.page?P=3022&ccName=302226) · [Black tile 33909](https://www.bricklink.com/catalogItemIn.asp?P=33909&colorID=11&in=A) · [Left wedge 5091](https://www.bricklink.com/v2/catalog/catalogitem.page?P=5091) · [Right wedge 5092](https://www.bricklink.com/v2/catalog/catalogitem.page?P=5092)

### Beltline repair and build trial

Inward-facing brackets now back the seam below the door shoulder. A narrower dashboard gives the builder a clear insertion path. In the measured strip on each side, `y = −24..−20` and `z = −60..40` LDU, the stock GT had 355 unoccluded rays out of 400 per side. The updated candidates back all 800 sampled rays near the outer body. The full 12-combination sweep passed. The selected blade-light GT has 216 pieces, all 222 moves certified, and zero crossings during the separate playback check. The isolated trial packet contains the MPD, BrickLink XML, native assembly plan, comparison views, and a sheet for logging the physical build. A separate anonymous comparison and worksheet are ready for independent builder review.

### Independent reference ranking

I compared the repaired candidate pool with four existing CAD designs from the local `cars8` corpus. Each reference was rigidly aligned at its `65634` chassis, with a half-turn when required to point the nose toward −Z. Wheelbases and body proportions were preserved. One ranking used silhouette mismatch across the four standard views. The other added depth and surface normals. I measured both winners in a lower left three-quarter view withheld from those rankings. The reported score is the sum of outline mismatch, normalized depth error, and normal error in that held-out view. Lower values are closer.

| Local reference | Outline winner | Surface winner | Held-out score, outline → surface |
| --- | --- | --- | ---: |
| Audi R8, MOC-224735 | Projector, stock intake | Blade, stock intake | 0.982410 → 0.981751 |
| Aston Martin DB9, MOC-257523 | Projector, stock intake | Projector, recessed intake | 0.996541 → 0.981837 |
| Nissan 350Z, MOC-91372 | Projector, stock intake | Same | 1.024122 → 1.024122 |
| Mustang GT350R, MOC-206640 | Blade, stock intake | Same | 0.961783 → 0.961783 |

Depth and normals changed two decisions and slightly improved the combined error on those two references. The measured silhouettes alone were slightly worse on both. Four examples support keeping this as an experimental ranking option. Physical assembly and a blind preference result remain open. The restricted set of GT bodywork treatments still limits how closely the solver can approach the different human designs.

The benchmark accepts Studio `.io` or LDraw files. Give each file with the direction its nose faces in the local chassis frame. The report stores numerical comparisons and the names of the original sources.

```sh
cars=../BrickMotion-Data/MOC/cars8
PYTHONPATH=python python/.venv/bin/python -m car8.quarter_benchmark \
  --front-negative "$cars/MOC-224735_Linse_Audi_R8_8wide_MOD.io" \
  --front-negative "$cars/MOC-257523_Linse_Aston_Martin_DB9_8wide_V1.io" \
  --front-negative "$cars/MOC-91372_Alex_Qwerty_350z.io" \
  --front-positive "$cars/MOC-206640_Linse_Ford_Mustang_GT350R_8w_V1.io" \
  --out .cache/car8/quarter-benchmark.json
```

## Reproduce the audit

Run from the repository root with the existing native build and LDraw library.

```sh
export BM_LDRAW_DIR=public/ldraw
bm=native/build/tools/bm/bm
diag=docs/diagnostics/car8
"$bm" car8 check "$diag/slice1-car.mpd" --keepouts
"$bm" car8 check "$diag/forge_v2/forge_v2_apex_fastback.mpd" --keepouts
"$bm" car8 check "$diag/forge/forge_mesh_supercar.mpd" --keepouts
audit_dir=$(mktemp -d)
"$bm" car8 build --preset gt --out "$audit_dir/current-gt.mpd" --check-colours --certify
```

The audit used checked-in renders and the local native build with the workspace at revision `ec4f9cfb`. All 41 non-fleet Car8 cases in the existing test binary passed (255 assertions). The broader run was stopped during the 100-combination fleet test. Physical construction and builder preference remain to be validated. The architecture and acceptance thresholds above are proposals for implementation and testing.
