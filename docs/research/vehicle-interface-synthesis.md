# LEGO synthesis from visible features and assembly access

7 December 2026 · BrickMotion research and GT experiments

## Research direction

Generate the structure behind a defining visual feature from both sides. Work inward from the surfaces, edges and openings that give the model its character. Work outward from the attachment points and loads it must support. Join the two searches through real parts and connections, with assembly access constraining the result while the structure can still change.

An eight-wide GT intake illustrates the idea. The brief specifies the opening, its edge, and how far back the grille should sit. The chassis supplies legal mounting points. The solver needs to discover a particular sideways-facing grille carrier, maintain the beam above it, and leave enough space for neighboring parts to go in. A moulding that performs two jobs can improve the design even if a nearby shell part is a closer geometric match in isolation. The choice of support can also decide whether there is enough room to use the better-looking shell part.

The most promising variable is **space that must stay empty at a specific stage**. Some empty space belongs to the finished design, like an air intake or wheel sweep. Other space is a temporary insertion corridor for a bracket, axle, dashboard, or preassembled module. Two designs with the same exterior and a similar final part graph can require different sequences because of that temporary space. A signed distance field can measure surface proximity and clearance in either case. The feature definition and planner supply the obligation to preserve it.

## Where this extends current work

Car8 selects authored features, and its span solver handles offsets along one axis. The SNOT router in the mesh pipeline can use real bracket paths to connect an existing skin to a chassis. Forge can probe native connectors and replay parts transactionally. The proposed method gives the search control over the shell part, its hidden support, and their interface with the neighboring structure. It asks which complete connection patterns are reachable, and lets a witnessed insertion failure change that local design. [Car8 span solver](../../native/core/src/gen/car8/span.cpp) · [SNOT router](../../python/brickgen/snot_router.py) · [Forge SDK](../../python/forge/brick_sdk.py)

Related work establishes several pieces of this approach. Vivid LEGO Architectural Sculptures preserves visual features such as planarity and repetition. Computational LEGO Technic Design optimizes parts and connections against a shape sketch and structural and mechanical requirements. BrickNet represents assembly through typed part connections. Assemble Them All searches assembly motion from a finished model. Fabrication-aware Design with Intersecting Planar Pieces couples geometry and assembly constraints for sheet parts. The hypothesis specific to BrickMotion is that generating **local, multi-connection LEGO subassemblies** and revising them from observed blocking moves can preserve styled features that our authored motifs and skin repair miss. This is a proposal for the project. Its performance and breadth are open research questions. [Vivid LEGO Architectural Sculptures](https://onlinelibrary.wiley.com/doi/10.1111/cgf.13603) · [Computational LEGO Technic Design](https://arxiv.org/abs/2007.02245) · [BrickNet](https://arxiv.org/abs/2604.22984) · [Assemble Them All](https://assembly.csail.mit.edu/) · [Fabrication-aware Design](https://doi.org/10.1111/cgf.12051)

## GT experiments

### Generate alternatives for a lower grille carrier from part connectors

I froze the grille tiles, platform, nose beam, and other GT modules. For each half of the center grille, a carrier had to mate to two platform studs and present two upwards-facing studs for the beam and two forwards-facing studs for the grille. The probe derived poses from real connector offsets for 20 catalogued black parts in the 24 orthogonal orientations. It enumerated one- or two-piece carriers per half, directly mounted to the platform, and applied the same carrier construction on both halves. The search sampled 252 grille tile origins at 2 LDraw unit increments in height and depth, with the tile width, pitch, and orientation fixed. The bounds and the palette are explicit choices for this feasibility experiment. [Probe](../../python/car8/interface_probe.py)

The connector stage found 380 directly anchored poses. It proposed 200 complete contact bundles across three tile origins. The native build rejected 181 at their first reported geometry clash and 17 at a connector already occupied. The other two passed the full Car8 checks and completed the assembly certificate.

| Carrier across the lower grille | Grille position | Vehicle parts | Certified moves |
| --- | --- | ---: | ---: |
| Two `99780` brackets | Stock | 216 | 222/222 |
| Four `36840` brackets | Stock | 218 | 224/224 |

The stock reconstruction reproduced every part, colour and pose of the saved GT. The alternate solved the same external and structural attachments using narrower individual brackets, with the grille tiles and beam in the same positions. Every displaced grille position was either unreachable by this connector search or failed in the native vehicle context. This demonstrates a small amount of subassembly discovery under a fixed exterior. Surface improvement and discovery beyond directly anchored carriers remain to be tested.

### Change one hidden plate and replay assembly

I held the exterior and all other part poses constant in a GT with beltline brackets. I varied only the dashboard base, keeping its fixtures in the same positions. Each of the four completed layouts passed final connectivity, collision, wheel keep-out and stability checks. Each contained 216 parts.

| Dashboard base | Certified moves | Reported blocking part |
| --- | ---: | --- |
| `3710`, four studs | 222/222 | None |
| `78329`, five studs, extended left | 216/217 | Plate blocked the left `36841` bracket |
| `78329`, five studs, extended right | 216/217 | Plate blocked the right `36841` bracket |
| `3666`, six studs | 216/217 | `36841` bracket blocked the dashboard plate |

The two five-stud cases give a useful search rule for this planner and layout. Free the occupied side corridor or change which parts are assembled together and when. The witness identifies where to act. Other assembly sequences remain possible. The overall CLI verdict was `PASS` for all four, so a generator should read the certificate explicitly. Both studies use the local simulator, part catalogue and planner. Human buildability, clutch strength, and builder preference still require direct validation.

## How I would implement the search

1. **Specify the feature in a local frame.** Store visible edges, dominant surfaces and intended openings with explicit tolerances. Attach requirements for the adjacent structure, reversible decisions such as how many mounts can move, and swept volumes for nearby moving objects. A GT intake might require a continuous lip and a measurable black recess. A suspension needs tyre sweep, pivot axes, shock mounting and access for the axle.
2. **Search from the feature and the structure.** Query visible part surfaces and edges around the target. Expose their hidden connectors and derive poses by mating from those and from the chassis anchors. Join small subassemblies where their connector frames agree. Keep alternatives when contact positions or assembly approaches differ. A grille carrier can satisfy a chassis, beam, and shell interface in one search, even when those features are defined by separate modules.
3. **Solve the shared choices together.** Assign candidates to cover required interfaces and exclude incompatible overlaps, occupied sockets and inventory overuse. Use a bounded search starting with the most constrained interface. A two-hop search and transfer cache can expand the visible offsets available beyond the directly mounted parts in the probe. Key the cache on local connector frames, orientation limits, colour and inventory, and revalidate surrounding geometry and approach space on reuse. Deliberate gaps, moving volumes, and structural boundaries remain constraints during composition.
4. **Use assembly failures to open a local redesign.** Replay survivors through the exact native checks, then try feasible orders and groupings with the planner. An insertion witness names the blocked and blocking parts. Reopen just enough nearby choices to change that corridor, starting with insertion order and grouping, then part selection and hidden anchor position. Record a failure against the actual pose, surrounding parts and attempted approach or sequence. That preserves reuse where the same part pair has another valid path. If the search budget ends, expose the tight constraint and the best certified option, plus its distance from the target.
5. **Compare the surviving designs at equal scale.** Evaluate the feature in front, side and three-quarter views, report recess, edge and seam measurements, and use `bmshot` for matched images. For an appearance claim, ask builders to compare anonymized alternatives. Track physical handling, part availability and assembly instructions separately from geometric accuracy.

The same representation can describe an open staircase and its landing, a truss with a deliberately empty bay, or an interior with removable panels. Each needs visible edges, structural interfaces and temporary access. The target geometry and motion checks change by domain.

## Next falsifiable test

Request a lower GT intake recessed by an additional 4 LDraw units, with the lamp signature and splitter edge pinned. Allow the beam and the carriers to change behind those boundaries. Search from the requested grille depth and from the nose structure, including two-hop sideways connections and one change to the neighboring support. Compare the result with the existing authored-motif path and with a search that holds the shell fixed and repairs attachments afterward. Fix the brief, platform, palette and run budget. A win requires a certified candidate at a previously unreachable depth, while meeting the neighboring contours and all structural constraints. Keep an overconstrained brief to test whether the solver identifies the constraint that makes the brief infeasible. Then apply the same engine to a wheel-arch-and-door junction and a small stair landing before expanding it across full cars. Follow up any visual improvement with a matched-view review and a physical build.

## Reproduce the carrier sweep

Run from the repository root with the captured GT module folder and the current local native binary.

```sh
PYTHONPATH=python python/.venv/bin/python -m car8.interface_probe \
  --modules .cache/car8/gt-beltline-v2/modules \
  --out .cache/car8/interface-research/reproduced
```

The run writes `result.json` and verification logs per candidate. The dashboard control is the thin-underhang beltline GT, which differs from the later wide-underhang build. The captured logs and MPDs for the four plate variations are under `.cache/car8/interface-research/dash-*`.
