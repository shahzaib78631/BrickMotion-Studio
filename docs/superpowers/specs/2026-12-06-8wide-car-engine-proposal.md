# Proposal (from owner, 2026-12-06): v1 Parametric Modular 8-Wide Speed Champions Car MOC Engine

Outside proposal pasted by the owner, kept verbatim in substance for review.

## 1. Overview
Deterministic compiled core kernel (Rust/C++, native + WASM) + thin TS shell with a 3D viewport. No LLM in the geometry loop; full rebuild + validation + instance emission < 50 ms.

| Layer | Responsibility | Target |
|---|---|---|
| 1 Part kernel & asset DB | LDU math, ~120-part catalog, typed connectors, conservative collision proxies, BrickLink colour matrix | <20 ms load |
| 2 Spine-and-Rail contract | parametric 8-wide chassis, SNOT rail stations, wheel-well keep-outs | <2 ms |
| 3 SNOT synthesis | connector-mating builder API, 5:2 span solver, coupled modules Front/CabinMid/Rear | <15 ms |
| 4 Verification | 5 gates: collision, connectivity, rotational DOF/pivot-lock, static equilibrium LP, sub-assembly reverse disassembly | <25 ms |
| 5 Exporters | hierarchical .mpd, BrickLink XML, steps, GPU instance buffers | <5 ms |

## 2. Layer 1
- LDraw coordinates (-Y up, +X right, -Z front), integer LDU (stud 20, brick 24, plate 8, bracket 4, jumper 10). f64 only in hinge/clip sub-trees.
- Curated ~120 parts: Structural ~25, SNOT & offset ~25, Surfacing ~55, Anchors ~15 (wheels, mudguards, windscreens).
- PartDefinition: part_id, bricklink_id, mass, valid_color_ids, connectors (typed ports with LDU origin, normal, up, clutch torque, free-rotation flag), collision_prims (authored OBB/cylinder/wedge with 0.3–0.5 LDU inset, exempt_on_connectors), mirror_part_id.

## 3. Layer 2
CarSpec θ: archetype (mid_engine_supercar | front_engine_gt | boxy_rally_hatch); wheelbase 10–14 studs, overhangs 2–4 / 2–5, beltline 4–6 plates, ride height 1–2 plates; wheel set, mudguard style (molded_arch | brick_built_box_flare), greenhouse (canopy 65633 | 65735 | brick_built_angled); front/cabin/rear module ids, wing; tuning (nose rake, headlight mode, taillight mode, diffuser 0–2); palette (primary, secondary, trim, interior, headlight/taillight lens).

Datum (0,0,0) = centre of floor underside. Rail stations: FrontBulkheadRail, FrontFenderDeck_L/R, SideSillRail_L/R, CockpitDeck, RearBulkheadRail, RearDeckRail, each with an LDU zone and mating normal, consumed by one coupled module.
Keep-outs: 4 tyre swept cylinders (+2 LDU), minifig cockpit envelope.
Coupled modules: FrontAssembly (to A-pillar plane), CabinMidAssembly (doors, sills, greenhouse, roof), RearAssembly (from C-pillar plane).

## 4. Layer 3
- Builder API with zero raw world coordinates: attach_to_rail, mate(port, part, port, colour slot, rot), with_mirror_x.
- solve_snot_stack(target_ldu, allowed): minimal stack of 8/4/10-LDU steps with zero residual, else compile error.
- Order: chassis+axles → anchors → coupled modules in sub-assembly scopes → cross-seam stitching plates/tiles → colour existence resolution (hidden parts may swap to neutral colours; visible missing colour → error or curated substitution).

## 5. Layer 4 gates
1. Authored-primitive collision (BVH + SAT), mated-pair ignore mask, keep-out check.
2. Connectivity: one component; ≥2 independent engagements per sub-assembly interface (min cut).
3. Rotational DOF / pivot-lock: all incoming edges coaxial + free rotation → test ±2° rotation collides on both sides, else UnconstrainedPivotError (unless tagged articulated).
4. Static equilibrium LP under 2g down + 1g lateral/longitudinal with clutch limits (~1.5–2 N per stud).
5. Sub-assembly reverse disassembly → buildability + step order.

## 6. Layer 5 + v2 seam
Exporters: .mpd with submodels (main, chassis, front, cabin, rear) and STEPs from gate 5; BrickLink XML; GPU instance stream.
v2: VLM/segmentation of photos → fit θ by silhouette/mask IoU (Stage A), then beam search / SA over local SNOT idioms in Front/Rear (Stage B), pruned by the gates.

## 7. Milestones
1. Kernel + validator proof: transcribe 5 official 8-wide Speed Champions sets; 0 false-positive collisions, 100% pass; synthetic broken cases fail with diagnostics. No generator module before this passes.
2. Spine-and-Rail + Mid-Engine Supercar (2 front, 2 cabin, 2 rear modules); every wheelbase 10–14 × overhang 2–4 combo <50 ms, passes all gates, exports to Studio, buildable in plastic.
3. Full v1: Front-engine GT/JDM + boxy rally, 6–8 variants per zone; fuzz 1,000 random specs ≥98% zero-error, 100% colour legality.
4. v2 real-car reconstruction.
