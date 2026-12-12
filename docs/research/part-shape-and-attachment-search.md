# Part search by shape and attachment

BrickMotion can take an outline and optional surface depth from several views, find LEGO parts that could create the feature, and return poses that mate with a supplied assembly. Part names never enter the shape score. The native engine enumerates compatible connector placements and filters collisions in context. The Python search compares the visible silhouette and depth of the placed LDraw mesh. A learned usage prior supplies additional candidates and makes small adjustments to the order of otherwise close fits.

## Build the local index and train the usage model

Run from the repository root with the same LDraw library and Python environment used by BrickGen. `--holdout` accepts a Studio or LDraw reference. Add distinctive title fragments for related models to `--exclude-title`. The training importer reads placements and connector graphs. It does not use Studio instructions embedded in the archive.

```sh
export PYTHONPATH=python
lexus='../BrickMotion-Data/MOC/cars8/MOC-283448_Linse_Lexus_LS400_8w_MOD_V1.io'
python/.venv/bin/python -m brickgen part-catalog
python/.venv/bin/python -m brickgen part-knowledge train \
  --holdout "$lexus" --exclude-title LS400 --exclude-title 283448
python/.venv/bin/python -m brickgen part-knowledge report
python/.venv/bin/python -m brickgen part-knowledge explain 4070
python/.venv/bin/python -m brickgen part-knowledge explain 79741
```

The local run indexed geometry for 35,617 entries, of which 25,129 have native connector metadata. Decorated variants and aliases are available through explicit part lists. The default broad search prioritizes base elements so printed variants of a common tile leave room for different shapes.

Training used 1,801 OMR models, 53 general MOCs and 331 car MOCs. Across 1,119,360 placements, the model observed 8,080 part IDs and learned 167,971 directed part-pair and orientation patterns. The trainer collapses placement duplicates and filters the Lexus by file, title fragments and near-identical inventories. It records skipped imports and the counts by source. Catalogue coverage and corpus observation coverage measure different things. An indexed part that never appeared in a build can still win on geometry and attachment.

`explain` provides source counts, example models, relative poses and observed colours. The learned orientation describes a candidate’s local axis relative to the host part. A perpendicular or inverted pair is evidence about geometry. A builder’s named technique requires context. The labelled web examples cover such uses as sideways walls, recessed headlight bricks, jumper offsets and forks as trim. They supply attributed examples and part lookup. Only CAD mates contribute to the fitted usage probabilities. [Technique evidence](../../python/knowledge/part-techniques.json)

## Query the search

Use an LDraw or Studio context with the new feature absent and a JSON query. `hosts` names the zero-based part indices in the native flattened import where the new part may attach. Each mask row uses `#` for target surface and `.` for empty space. `origin` is the centre of the first cell in the orthographic view plane, in LDraw units. Depth, when provided, is a scalar plane distance or an image with the same dimensions. Smaller depth means closer to the camera. The view names and axes are defined in the search source. [View definitions](../../python/brickgen/part_search.py)

```json
{
  "hosts": [0],
  "views": [
    {"view": "front", "origin": [-4, -2], "cell": 2,
     "mask": [".....", ".###.", ".###.", "....."], "depth": 0}
  ]
}
```

```sh
PYTHONPATH=python python/.venv/bin/python -m brickgen part-search \
  --model context.ldr --query feature.json --domain cars
```

Omit `allowed_parts` to search the catalogue. Supply it when limiting the build to a known inventory. Use `--geometry-only` to run without the corpus prior or `--parts` and `--poses` to adjust the search budgets. Results include the part ID, native pose, host, attachment family, mate count, per-view fit, and empirical usage score. The search evaluates a single incoming part at a time. Its collision filter checks that placement against the context. A separate assembly plan is required to verify the order and access.

## Benchmarks

For the trim test, a manually drawn two-view target described a long stem and a wider ribbed tip with a clip as the host. Geometry and attachment search ranked fork `79741` first. The selected clip and fork produced a single connected two-piece assembly with both insertion moves certified. This fixture tests unfamiliar part use in a new context. LEGO's BMW example documents where the same part appeared in a commercial build. [Designer interview](https://www.bmw-m.com/en/topics/magazine-article-pool/lego-speed-champions-bmw-m3-e30-behind-the-scenes.html) · [BrickLink set inventory](https://v2.bricklink.com/en-us/catalog/set/77263-1/inventory)

The Lexus test removes nine placements together and reconstructs the gaps one at a time. The retained model supplies known anchor indices, and the masks and depths come from the removed geometry. Search receives no desired part ID. Reference colours are applied after selection for the local preview. The report includes exact part ID rank, the best geometry-only candidate from the same pool, and the imported and output model checks.

```sh
export PYTHONPATH=python
lexus='../BrickMotion-Data/MOC/cars8/MOC-283448_Linse_Lexus_LS400_8w_MOD_V1.io'
python/.venv/bin/python -m brickgen part-benchmark "$lexus" \
  --mask 106 217 279 298 310 312 322 332 339 --out .cache/brickgen/lexus-ls400
```

The learned search placed the original part ID first in all nine cases. The `--geometry-only` run recovered eight of nine with the same 700-part budget per gap. It omitted a sideways bracket that the observed attachment history brought into the shortlist. The geometry score also placed the original ID first in all nine when evaluated on the learned candidate pool, so this test found a retrieval benefit. The Lexus preview imports at 364 pieces and has the same seven overlap findings as the source under the native check. The checker certified 361 of 371 planned moves for the preview and 363 of 373 for the original. These results measure local reconstruction from geometry and known anchors. A full vehicle generator would also need to infer target features and anchors from outside views, search over hidden multi-part supports, and resolve the outstanding physical and assembly findings.

## Rebuild an entire feature and infer its hidden mounts

`region-search` takes one exterior depth view, a cropped silhouette, and the surrounding CAD model. It infers nearby free studs, proposes a carrier, and searches for mounts that connect the carrier and the retained car. A retry can join two independently anchored parts using native connector frames and collision checks. The search compares the merged depth of the mounts, carrier and skin against the target and verifies the result in isolation and in the full car. This version handles roughly planar features with one carrier, up to two pieces per mount, and one caller-selected colour.

```sh
export PYTHONPATH=python
lexus='../BrickMotion-Data/MOC/cars8/MOC-283448_Linse_Lexus_LS400_8w_MOD_V1.io'
python/.venv/bin/python -m brickgen region-search --reference "$lexus" \
  --mask 329 330 331 332 333 334 --view left --window -51 51 -62 -32 \
  --out .cache/brickgen/lexus-grille-verified --color 0
```

This removes the six-piece centre grille, including both hidden brackets and the carrier. The generator receives the 358 retained placements and a depth target made from the visible difference between the reference and the retained model. The mask indices identify what to remove during the benchmark. The original placements, part IDs, and connection graph of the missing region are withheld from the solver. `context.ldr` and `target.json` can also be used directly with `--context` and `--target` for an identical search without opening the reference.

The selected six-piece result recovered the grille tile and corner treatments and used two narrower `36841` brackets in place of the original `99781` pair. It inferred a 4-by-4 chassis plate as the attachment point and scored about 1.0 on the specified view. The standalone module had zero overlaps and all seven moves certified, including the anchor. Reverse planning in the full car found one trapped bracket. Forward planning certified all six new pieces by grouping the brackets with the chassis plate before attaching the grille. The full car still has seven pre-existing overlap findings and other unresolved moves.

The report identifies the selected rank, each candidate's fit, separate local and in-context certificates, and which generated pieces had blocked moves. A candidate must pass the native checks and the `--minimum-fit` threshold, which defaults to 0.85. This allows the solver to report an unresolved request even when it can construct a nearby shape.

## Recess diagnostic and repair

An edited target moves the grille four LDraw units inward. With the surrounding car frozen, the solver finds an exterior that matches the target but no collision-free way to mount it within the search budget. The blocked-interface report identifies which retained parts collide with sampled candidate mounts. In this case the repeated blockers are a `2431` tile and its two `99780` brackets.

`--repair-hidden` ranks small groups of these blockers and retries with the highest-ranked groups. A release candidate must preserve the exterior in five orthographic depth and colour views at two LDraw units per pixel. It must also preserve connectivity and stability relative to the retained context, avoid increasing overlaps, and certify the generated pieces in a full-context assembly replay. The operation writes a new preview and keeps the input file intact. `--release` supplies explicit indices when the surrounding parts have already been identified. `--direct-only` runs the one-piece mount baseline.

```sh
PYTHONPATH=python python/.venv/bin/python -m brickgen region-search \
  --context .cache/brickgen/lexus-grille-verified/context.ldr \
  --target revised-grille-target.json --repair-hidden --color 0 \
  --carriers 1 --supports 160 --results 3 --out .cache/brickgen/lexus-recess-final
```

To make the revised target, add `4` to the depth of the `#` pixels in the stock `target.json`. The automatic search inferred the same three blockers and found two mounts made from half pins (`4274`) and offset plates (`18677`). The output moves the visible grille by a median 4.000 LDraw units across 1,600 sampled pixels. The released pieces account for zero changed exterior pixels in the five checked views. All nine local moves and all eight synthesized pieces in the full-car forward replay passed their certificates. Two synthesized pieces were blocked in reverse order.

The unmodified Lexus has seven separate overlap findings. A diagnostic search replaced two interior slopes and two disconnected lower-bumper wedges. With the recessed grille installed, the combined preview has zero reported overlaps, one connected group and passes the native standing check. The bumper substitutes have low shape-fit scores and whole-car assembly replay still reports 11 unresolved moves even in the best measured ordering. It remains a diagnostic preview.
