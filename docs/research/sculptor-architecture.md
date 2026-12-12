# SculptorAI first implementation

The first experiment tested whether an anchored, buildable LEGO patch can reproduce useful local facial geometry. SculptorAI now also assembles named regions into a complete digital bust from an aligned mesh and verifies the result. A regional project supplies anatomical targets and either a generated or an authored LDraw scaffold.

## Full bust workflow

`brickgen sculptor` crops an aligned mesh with explicit anatomical bounds, proposes support anchors from native connector frames, and searches through competing patches on the same live assembly. Its bounded beam retains options across regions and applies material and piece-count limits during search. Annotated landmarks influence local candidate ranking. The completed model is scored again in four views and against every required region, then both serialized models are reloaded and checked. The native planner supplies the final assembly certificate and ordered instructions. Revisions lock the existing scaffold and unedited region poses, then recheck the combined model. [Run the original bust sample](../../samples/sculptor/README.md)

The workflow accepts an existing 3D reference with region annotations. Automatic facial reconstruction, physical load testing and preference-based likeness evaluation remain separate research tasks.

## Architecture decisions

| Proposal | BrickMotion implementation |
| --- | --- |
| Eight collaborating engines with their own models | Use an aligned reference mesh, a surface request and a shared construction state. Keep alignment, search, measurement and verification independently testable. Derive geometry and connector facts from BrickMotion's existing LDraw and native engine. |
| Surface contracts combine geometry, interfaces and assembly operations | Use two records. The request specifies reference geometry, views, fit thresholds, the fixed anchor, allowed parts and envelope. The result supplies exact placements, verified mates, insertion offsets, measured errors and checks for each prefix. Keep landmarks and uncertainty attached to the reference when those inputs become available. |
| Candidate patches fit anatomy and can redesign the internal skeleton | First establish performance against an explicit support. For a later supported edit, declare which interfaces and neighbours must survive, which mounts can move and in which order the proposed replacement can be installed. Reverify the combined assembly after edits. |
| Exact collision geometry makes an assembly buildable | Record the native connection, overlap, static standing and path checks independently. The local route checker verifies one translational insertion against fixed geometry. Load-bearing strength, tolerances and the completed bust require their own evidence. |
| One global objective combines geometry, aesthetics and mechanics | Use physical and interface checks as gates. Compare depth, silhouette and missed area with the same views and scale. Add landmark error and controlled human comparisons once real annotated targets and alternatives exist. Keep scores inspectable by region and view. |
| Start with model training or a large precomputed atlas | Use deterministic, bounded native mate search and record checked alternatives. Measure where the search spends its budget before evaluating a learned proposer. Typed constraints and pre-filtered candidates have precedent in recent work. [BrickNet](https://kulits.github.io/BrickNet/) · [BriConstrain](https://nadmag.github.io/BriConstrain/) |

## First runnable slice

`sculptor-patch` takes a pre-aligned, cropped OBJ, STL or GLB mesh, a fixed LDraw assembly, a zero-based anchor index and an allowed part pool. It compares one attached part with two dependent attachments. It renders actual LDraw triangles in the selected orthographic views, penalizes missed coverage, depth error and geometry extending past the evaluation frame, and clips proposals to a requested assembly envelope. Both categories use the same mesh, views, allowed parts, and geometric metric. Each exported pose is checked against the selected anchor and earlier additions, including its route into the fixed context. The report retains per-view scores and native checks, and the LDraw export records the addition order.

The included synthetic nose ridge and cheek contour exercise the interface and measurement pipeline. The two cases use a single shared anchor and the same eight-part pool, front and top views, and fixed envelope. The fit metric is normalized to 0–1. It reports mesh agreement for these crops, with likeness reserved for an evaluation using human references.

| Synthetic crop | Best checked one-part fit | Best checked two-part fit | Best pair |
| --- | ---: | ---: | --- |
| Nose ridge | 0.069 | 0.236 | `99780` and `3069b` |
| Cheek contour | 0.157 | 0.249 | `4070` and `3069b` |

Run the nose case from the repo root. Substitute `samples/sculptor/cheek-contour.obj` and a separate output directory for the cheek case.

```sh
PYTHONPATH=python python/.venv/bin/python -m brickgen sculptor-patch \
  --mesh samples/sculptor/nose-ridge.obj --context samples/sculptor/plate-anchor.ldr \
  --anchor 0 --parts 99780 4070 3069b 54200 11477 15068 3023 3024 \
  --views front top --max-growth 0 24 18 --extension-budget 1024 \
  --out output/sculptor-patch/nose-ridge/report.json
```

## Research gate

1. Freeze aligned nose, cheek and nose-to-cheek crops from several appropriately licensed head meshes. Divide by source subject or mesh family before adjusting weights. Include at least one side or oblique measurement and retain scale, region annotations and landmark anchors with the target. A parametric model can supply those inputs when appropriately licensed. [FLAME](https://flame.is.tue.mpg.de/index.html)
2. Run the one-part and multi-part searches with matched geometry, candidate inventory and declared search budgets. Add a conventional sculpture baseline and count pieces and checks as well as fit. BrickLink Studio documents a sculpture import mode for OBJ and STL that can provide an external comparison. [BrickLink Studio sculpture import](https://studiohelp.bricklink.com/hc/en-us/articles/6508264220183-Sculpture)
3. Compare verified coverage and depth or landmark errors by region and view, with insertion outcomes recorded separately. Test whether a local patch replacement preserves adjacent geometry and fixed mounts. When transferring from isolated patches to an assembled face, add compatible seams, common support and a complete insertion sequence before a physical build trial.
