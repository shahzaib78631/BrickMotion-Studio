# Brief: a new way to *make* 3D machines (for outside review)

You are one of several AI reviewers. Do not write code or edit files. Think hard, then answer in prose.

## Background

A developer ("the author") showed **Pocket Factory**, his custom 3D system. In his words: "Both are part of
Pocket Factory, my custom SDF-based system, but they approach 3D modeling and rendering differently.
Everything runs in real time, without ray tracing." It has two engines (A and B). His showcase stills:

- **Engine A, control valve**: DN80-ish globe valve between two flanged pipe spools on two steel supports,
  a teal diaphragm actuator with "FV-2207" stencilled on it, yoke, stem with coupling, a smart positioner
  box with an LCD reading 47.3, stainless instrument tubing, a junction box, worn galvanised base plates
  with rusty bolts, a red tag on the body.
- **Engine B, dosing skid**: chemical tank (translucent yellowish, level marks, DANGER label), two dosing
  pumps with orange/white heads and green ring LEDs, purple PVC pipework with valves, a sight glass
  (calibration column), a pressure gauge, a back panel with a control box (red/yellow isolator,
  "CP-301 DOSING PANEL"), a bund tray, a concrete plinth with stains.
- **Engine A, compressor cutaway**: green reciprocating compressor "K-4101" on a concrete plinth,
  flywheel, crankcase, a section cut showing crosshead, piston rod, piston with rings, valves in the
  cylinder head, a grey receiver vessel, red cap, tubing, a hose with a ball valve, an oil stain.

His importer takes "JSON or SDF-tool HTML", so the models are most likely written as SDF code
(probably partly with an LLM). His viewer has camera/DOF, tone curve, output format, quality toggles
and a keyframe/video timeline.

Our side (BrickMotion Studio): a Metal path tracer (hardware ray tracing, textured PBR meshes, GI, DOF,
video export), a LEGO build planner that animates assembly, a film "director" for cameras, physical sound
synthesis, a prompt-to-model generator, and access to a parametric CAD tool.

## The owner's goal

Out-do the author in every possible way, starting with **the making** (how a model gets created), not the
rendering. And do it **not with any existing technique** (not plain meshes, CAD B-rep, SDF/CSG, voxels,
point clouds, Gaussian splats, NeRFs as-is) but by our own research and invention.

## Current proposal (from Claude) to critique

Describe a machine the way an engineer thinks, in four layers; geometry is derived, never stored:

1. **Intent**: what the machine is and does ("DN80 globe valve, PN40, between two spools on two supports,
   400 cm² diaphragm actuator, positioner left").
2. **Engineering**: standards fill in the rest (flange bolt counts/circles from EN/ASME tables; a flanged
   joint implies 2 flanges + gasket + bolts + nuts; supports placed at sensible spacing).
3. **Making**: each part's shape follows from how it would be manufactured: cast (draft, fillets), machined
   (crisp faces), welded (seams), bolted, painted (edges, masked areas).
4. **Life**: age, setting and incidents ("12 years outdoors, leaky packing") place rust at bolt heads,
   streaks below flanges, wear where hands touch, for reasons rather than at random.

Making the valve: ~10–15 lines of intent (typed or spoken) produce it; edits are one sentence
("make the line DN100" updates flanges, bolts, gaskets, supports; "age it 5 more years"). We would write our
own geometry kernel that builds shape from making steps, feeding the path tracer.

Benchmark: rebuild his three models; win on lines written, one-sentence edits that propagate, detail and
wear placed correctly, judged side by side with his stills.

## What we want from you

1. **Holes**: where does this proposal break, over-promise, or secretly reduce to an existing technique?
   Be blunt.
2. **Truly new ideas**: propose 2–3 alternative or complementary *making* paradigms that are genuinely
   novel (not a rename of CSG/SDF/B-rep/procedural modeling/LLM-writes-code). For each: the core idea in
   one paragraph, why it could beat hand-written SDF code, and the biggest risk.
3. **The geometry kernel**: if geometry is derived from making steps, what representation should the
   kernel use internally, and what would be new about it? How does it give crisp machined edges, smooth
   castings, threads, welds and thin sheet metal at real-time edit speed?
4. **Proof plan**: the smallest experiment (a week or two) that would show whether the idea is better than
   the author's approach, and the exact measurements to take.
5. **Your verdict**: which direction you would bet on and why, in five sentences or fewer.
