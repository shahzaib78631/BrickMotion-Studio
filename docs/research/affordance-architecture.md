# BrickMotion affordance architecture

An affordance is a measurable change produced by a specific action in a specific assembly. A bracket may expose a sideways mounting point, create visible cladding at a target depth, or do both. The search needs the part, pose, surrounding geometry and constraints to tell which effects actually occur.

## What the proposal needed to fix

| Issue | Architecture decision |
| --- | --- |
| A per-part atlas treats a contextual result as a property of the part. | Keep intrinsic geometry and connector data in the existing catalog. Store affordance evidence as an action applied to a versioned context, with the resulting measurements and checks. Index the evidence by the requested effect and required interface. |
| Global area and bounding-box deltas rewarded oversized parts. The earlier `Phi` implementation used nearby triangle centroids as an exposure proxy. | Define each request in an explicit coordinate frame, window, tolerance and unit. Measure the relevant visible feature against the original context. Apply envelope and other preservation constraints independently. Allow several measured effects to coexist. |
| Connection, collision, stability and insertability were collapsed into physical validity. | Record connector and mesh evidence, static support and insertion checks individually. Keep missing evidence distinguishable from failed checks. Require the relevant checks before making a buildability claim. |
| The ranker scored part pairs independently of pose. The compiler could return the first collision-free candidate even when it missed the requested effect. | Enumerate with the existing native connector and collision engine. Measure each pose and return a bounded no-match result when no checked candidate satisfies the target. Learned scores can order verification work once a benchmark shows a benefit. |
| The historical held-out score excluded test parts only in the candidate role and used test rows for checkpoint selection. A majority comparator cannot measure whether search improves. | Isolate test identities in both roles, select checkpoints on a separate validation split, and publish label support. For design search, compare against baselines on the same pool, allowed connectors and pose budget. Hold out part families and source models as the evaluation grows. |
| Experimental success, novelty and aesthetics were treated as interchangeable targets. | Measure equivalence against a declared reference and preserve its named constraints. Define novelty against a named corpus and canonical equivalence rules. Evaluate design judgment through blind comparisons after mechanical and geometric checks pass. |

## Components and contracts

1. **Catalog and engine.** Reuse BrickMotion's LDraw meshes, connector metadata and `libbmcore` placement, collision and static checks. Store the part ID and pose that can be replayed. Track which library and kernel revision supplied each result when saving a shared evidence corpus. Geometry metadata can be incomplete, especially for specialised connectors and moving parts.
2. **Request and context.** The first typed request identifies a view, plane depth, projected window, minimum visible area, sampling resolution and optional XYZ growth bounds. The context is a connected LDraw model or a centred seed part. Future requests can reference a measured interface, require the same terminal connections after substitution, or limit the inventory by part, colour and quantity.
3. **Candidate search and measurement.** Enumerate native mates within a per-part budget. For each materialised pose, compare a depth-buffer sample of the added part with the fixed context. Find the largest four-connected patch at one depth within the target tolerance. Reject candidates that exceed an allowed bound on either end of an axis. The measured area is a projected sample in LDU². The depth buffer treats geometry as opaque. Growth bounds describe the assembly's envelope. Preserving a view-specific silhouette requires its own measurement.
4. **Evidence and export.** Check the serialized poses in the native world, record the measured patch and static check, and export distinct matching part choices as LDraw. A versioned JSON report includes the search budget, parts that reached the cap, starting poses and connector-only results. The original one-part mode records insertion as unchecked. The two-part mode checks each added part in order against the fixed context and earlier additions.
5. **Reusable evidence and learning.** For multi-step experiments, preserve ordered actions, an input-context reference, anchor connector frames, before/after measurements and the exact verifier configuration. Store rejection reasons and distinguish covered from unsearched regions of the candidate space. Canonicalize variants by documented geometric equivalence and preserve source lineage before building an index. The current label model is a separate exploratory comparison. It now sees actual placements and uses a held-out identity test.

## Pilot

The compiler evaluated 486 native proposals per request against a ten-part pool and the same `3023` plate context. All five exports passed the native standing, collision and connectivity checks. An independent `bm plan` run completed both moves on each export with zero flagged moves.

| Request | Best matching addition | Sampled patch | Distinct exports | Connector-only top pick |
| --- | --- | ---: | ---: | --- |
| Top-facing plane at −16 LDU, with zero lateral growth | `3069b` tile | 800 LDU² | 3 | Missed target |
| Front-facing plane at −20 LDU, within the side envelope | `99780` bracket | 232 LDU² | 2 | Missed target |
| Front-facing plane at −100 LDU within a 12 LDU depth growth bound | None in the search budget | — | 0 | Missed target |

The connector baseline orders proposals by native mate count and grip, then chooses the first one that passes the requested static checks. These fixtures exercise the contract. They provide a starting point for a benchmark across contexts, search budgets and longer compositions.

The exploratory label experiment collected 1,175 placements across 47 parts. On 411 test placements involving ten held-out identities, the pose-conditioned model scored **0.410 macro-F1**, compared with **0.293** for the nearest shape-and-pose example and **0.087** for the most frequent training label pattern. The macro scores cover the five labels with test support. This experiment measures the repeatability of heuristic labels. Verified target success under a fixed search budget is the next learning gate. [Historical prototype results](affordance-results.md)

### Reproduce the deck case

Run this from the repo root with the local LDraw library, native bridge and Python environment available.

```sh
mkdir -p output/affordance-example
cat > output/affordance-example/target.json <<'JSON'
{
  "view": "top",
  "depth_ldu": -16,
  "window_ldu": [-20, 20, -10, 10],
  "min_area_ldu2": 120,
  "max_growth_ldu": [0, 12, 0],
  "require_standing": true
}
JSON
PYTHONPATH=python python/.venv/bin/python -m brickgen affordance-compile \
  --host 3023 --parts 3023 3069b 3024 99207 99780 4070 87087 3004 3958 2431 \
  --target output/affordance-example/target.json --out output/affordance-example/report.json
```

Use `--context existing.ldr` or `--context existing.mpd` for an existing assembly. The built-in orthographic views are `front`, `rear`, `right`, `left` and `top`. The window is `[u0, u1, v0, v1]` in LDU. The top view uses X for `u`, Z for `v` and Y for depth, with smaller depth nearer the viewer. The front view uses X, Y and Z respectively. The synthetic host is centred in X/Z with the bottom at Y=0. Model paths in the report are relative to its directory.

### Reproduce the exploratory learning run

```sh
PYTHONPATH=python python/.venv/bin/python -m brickgen.affordance_experiments \
  --out output/affordance-example/learning --max-cand 3 --max-experiments 1200
PYTHONPATH=python python/.venv/bin/python -m brickgen.affordance_net \
  --data output/affordance-example/learning/experiments.npz \
  --out output/affordance-example/learning/model.pt --epochs 20
```

## Two-part validation

`affordance-compile --max-additions 2` checks the allowed one-part poses first. For a two-part composition it expands native mates on the first added part and measures the combined visible patch against the original context. The surface-guided strategy prioritizes prefixes with outward-facing free connectors near the target. The connector-only strategy orders prefixes by mate count and grip. Both rank children by connectors, share the first-pose search and use the same per-part and second-pose limits. The report includes generated and evaluated pose counts so the result can be interpreted as a comparison under a fixed evaluation budget.

For each proposed addition, the native planner searches for a route from its seat to open air with the original context and earlier additions fixed. The insertion witness reverses that route and records its offsets, connector neighbors and the number of fixed parts. The second part must remain connected to the first in the native graph. A statically valid proposal can be rejected with the failed step and blocker. The planner uses its supported translational paths and a fixed floor. This checker is scoped to CAD geometry and connector release constraints.

The four authored fixtures use a common cap of 512 evaluated second poses per strategy. The two transfer contexts are held out from the initial fixture and ranking design. Neither uses a reference model during the search.

| Fixture | Surface-guided first verified pose | Connector-only first verified pose | Result |
| --- | ---: | ---: | --- |
| Bracket and tile | 3 | 125 | `99780` then `3069b` created an 800 LDU² panel. The single-part scan found zero static matches. |
| Covered mount | — | — | Two static matches failed insertion at step one because of the `3710` roof. Both strategies exhausted the available second poses. |
| Recessed edge | 149 | — | `99207` then `3069b` created an 800 LDU² panel. |
| Raised side | 17 | — | `99780` then `3070b` created a 400 LDU² panel. |

The three exported assemblies also completed a separate `bm plan --order forward` replay with every move certified. Run the benchmark from the repo root.

```sh
PYTHONPATH=python python/.venv/bin/python -m brickgen.affordance_benchmark \
  --out output/affordance-two-part
```

## Development gates

1. **Validate neighbourhood edits.** Extend the checked two-action search to bounded three-action search. Test matched substitutions on real examples with named terminals and known working alternatives. Include unreachable targets, blocked insertion paths, differing depths and nearly matching envelopes.
2. **Benchmark search efficiency.** Lock a suite with held-out families, motifs and source models. Compare connector-only ranking, simple geometric heuristics, measured search and a learned ranker on identical candidate sets. Report verified success at fixed work budgets, first-match rank, latency, coverage by family and failure reasons. Introduce learned ranking when it saves verification work at comparable success and coverage.
3. **Compose feature requests.** Represent shared terminal constraints and clearance explicitly. Keep multiple verified alternatives at subassembly boundaries. Replay the chosen assembly, then assess recognizability, proportions, part economy and preferred constructions with human side-by-side judgments.

## Research boundaries

- BrickNet provides assembly graphs and connector semantics. BrickFlow studies inventory-conditioned reconstruction and can inform proposal generation. BrickMotion measures requested design effects using its own geometry and verification tools. [BrickNet](https://kulits.github.io/BrickNet/) · [BrickFlow](https://kulits.github.io/BrickFlow/)
- DailyBrick is a precedent for executable assembly operations. BrickWright's reported validity is specific to its framework and 512-prompt evaluation. Use those results to inform how checks are defined and reported. [DailyBrick](https://arxiv.org/abs/2611.22132) · [BrickWright](https://arxiv.org/abs/2610.31651)
- BrickBench measures alignment, validity and design at the whole-model level. Apply it when the system can compose meaningful designs. ShapeAssembly offers a precedent for executable shape programs, while MEPNet focuses on reconstruction from manuals. [BrickBench](https://brickben.ch/) · [ShapeAssembly](https://rkjones4.github.io/shapeAssembly.html) · [MEPNet](https://cs.stanford.edu/~rcwang/projects/lego_manual/)
