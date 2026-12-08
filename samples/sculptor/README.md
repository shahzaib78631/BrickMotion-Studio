# SculptorAI

SculptorAI compiles an aligned head or bust mesh and named anatomical regions into a connected LEGO assembly. The original Museum Study fixture includes a plinth, neck, head, nose, eyes, cheeks, jaw, mouth, ears and crown. Its proportions and small scale make it a stylized engineering fixture.

## Build the sample

```sh
PYTHONPATH=python python/.venv/bin/python -m brickgen sculptor \
  --project samples/sculptor/museum-bust.json --out output/sculptor-bust \
  --beam-width 3 --pose-budget 72 --extension-budget 192
```

Use the workspace LDraw and LDCad libraries, Python environment, and native `bm` build. Open `output/sculptor-bust/report.json` for the result and paths to the editable MPD, stepped LDraw file, preview, material CSV, HTML instructions, and native assembly plan. The compiler publishes these outputs after all required regions, the static recheck on both serialized models, and whole-model planning pass.

## Define a project

Use [the sample project](museum-bust.json) as a starting point. Resolve mesh and support paths relative to the project JSON. Mesh input supports OBJ, STL, and GLB. `coordinates` is `ldraw` or `y-up`. Both use negative Z forward. Set `height_ldu` to scale the mesh and align its bottom at Y=0. `bounds_ldu`, `anchor_at_ldu`, and `landmarks_ldu` always refer to coordinates after alignment.

| Field | Meaning |
| --- | --- |
| `mesh` | Reference geometry for the bust. |
| `scaffold` | Ordered courses from the plinth up. Choose `plate`, `brick`, `front-mount`, or `side-mount` for supported stud-grid rectangles. Omitting both `scaffold` and `support` drafts a centered frame from the aligned mesh. |
| `support` | Path to a custom LDraw support assembly. This takes the place of generated courses. |
| `regions` | Named geometric crops with views, waiting mounts, allowed parts, colour and fit thresholds. Use `required: false` for optional details. A region allows up to three dependent placements. |
| `landmarks_ldu` | Optional anatomical points. Nearby pixels carry extra weight during local search. The report shows each landmark's final frontal depth error. |
| `inventory` | Optional list of `{ "part": "3069b", "color": 19, "quantity": 8 }` entries. Limits include scaffold parts. |
| `max_pieces` | Limit on the total piece count. |

Each region's `min_fit` is the threshold for its candidate patch. `final_min_fit` checks the region again against the assembled exterior, including occlusion by other patches. Use `max_growth_ldu` in a region to bound its incremental growth around the current assembly, in X, Y, and Z. Increase `--anchor-limit`, `--pose-budget`, `--extension-budget`, or `--beam-width` to expand a constrained search.

## Revise a region

Edit the region's geometry or part list in your project file, then reference its prior built report. The scaffold and all other region poses stay fixed. The compiler replays those placements against the edited feature and checks the finished model again.

```sh
PYTHONPATH=python python/.venv/bin/python -m brickgen sculptor \
  --project samples/sculptor/museum-bust.json --out output/sculptor-revision \
  --revise-from output/sculptor-bust/report.json --revise left-eye
```

The report distinguishes geometric fit, verified insertion, native standing, and the final assembly certificate. Its measurements describe geometry and virtual assembly. Physical strength and human likeness need separate evaluation. [Architecture and research gates](../../docs/research/sculptor-architecture.md)
