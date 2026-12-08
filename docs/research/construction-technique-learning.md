# Learning construction techniques from LEGO builds

BrickMotion now learns connected subassemblies as well as individual mating pairs. The new atlas records each example's part IDs, poses, native joint graph, external attachment parts, source model, and authored step numbers. It keeps the distinction between a corpus sighting and a design that passed assembly checks in a new context.

## Training coverage

The training slice contains 2,183 models, including 1,799 OMR models, 53 general MOCs, and 331 car MOCs. The training manifest inherits the Lexus exclusion from the part-use model and explicitly omits OMR set families `21325-1` and `10297-1`. The current run indexed 35,624 library titles and found 219,714 distinct connected patches. Label counts overlap because a patch can contain a curve, wedge and sideways mount.

| Technique | Distinct connected patches |
| --- | ---: |
| Slopes | 64,065 |
| Angles | 38,063 |
| Sideways construction | 36,278 |
| Curves | 35,039 |
| Offsets | 27,888 |
| Roofs | 12,739 |
| Arches | 10,695 |
| Wedges | 5,018 |
| Cheese slopes | 25,931 |
| Slotted grilles | 13,818 |

Labels come from the part metadata, observed pose geometry, submodel names, and building context. For example, a non-orthogonal assembly transition is measured from transforms. A roof label is a retrieval cue and may include a patch of supporting construction. Source notes provide 16 additional examples and describe design choices such as half-stud roof offsets, hinged curvature, and sideways wall skins. They remain separate from the CAD observations and do not supply untested connector poses. [Technique notes and sources](../../python/knowledge/construction-techniques.json)

```sh
export PYTHONPATH=python
python/.venv/bin/python -m brickgen technique-atlas train --holdout 21325-1 --holdout 10297-1
python/.venv/bin/python -m brickgen technique-atlas report
python/.venv/bin/python -m brickgen technique-atlas query roof --size 80 43 60
```

## Search by exact parts and structural role

The metadata catalog includes all 2,237 readable `.ldr`, `.mpd`, and `.io` models in the local OMR, MOC, and cars corpus. It holds 1,138,311 placements and 1,471,969 native joints. Reserved models and duplicate designs stay searchable, with `training` marking their eligibility for motif mining. The source file `omr/models/6360-1/6360-1.mpd` yielded no placements. The 19 legacy `.lxf` files require format conversion before indexing.

Each interface points to two exact placement indices and part IDs. Its 4×4 matrices give the two placements in the flattened model and the member in the carrier's local frame. Translations and contact locations use LDraw units. The native joint includes its kind, source, contact zones, and release data. Joint and contact coordinates are in the model frame, and release directions follow the two endpoints in `native_edge`.

`sideways-mount` describes the local up axes of two mated parts at approximately 90°. `direction-change-carrier` requires the carrier to have another observed, aligned mate. These roles are inferred from geometry and adjacency. Exact form tags such as `slotted-grille` and `cheese-slope` come from curated LDraw IDs. A part's form and its role can be combined when searching for construction, so a sideways slope and the same part placed upright produce different matches.

```sh
python/.venv/bin/python -m brickgen technique-atlas part 2412b
python/.venv/bin/python -m brickgen technique-atlas interfaces --part 54200 --role sideways-mount
python/.venv/bin/python -m brickgen technique-atlas query slotted-grille --part 2412b --carrier 4070 --role direction-change-carrier --location boundary --limit 1
python/.venv/bin/python -m brickgen technique-atlas model MOC/cars8/MOC-283448_Linse_Lexus_LS400_8w_MOD_V1.io --part 2412b
```

`interfaces` reports how often a carrier, member, role, and joint kind occur together across the catalog. `query` uses those filters on joints in learned motifs. Add `--location boundary` to find a connection that crosses from the patch to an external carrier, or `--location internal` to find how two parts in the patch connect. Exact tags and geometry help retrieve candidate construction. They describe evidence from the source model and each new placement still needs native validation.

## Use the techniques in the builder

`technique-compose` matches the learned boundary part to a part in the current construction. It transforms the whole patch into the host's frame, tries combinations from different source models, and rejects candidates that collide, disconnect, tip, or fail assembly replay. Optional target views rank actual LDraw surfaces. On requested sloped regions, the scorer checks the direction each visible face points in. A staircase can have a similar outline while scoring zero on the intended tilted plane.

Save a specification like this and pass it to `python/.venv/bin/python -m brickgen technique-compose --spec feature.json --out .cache/brickgen/feature`. With `--base`, it grafts onto an existing model. With no base, it starts from a learned attachment part.

```json
{
  "stages": [
    {"topic": "curve", "size": [60, 32, 48]},
    {"topic": "curve", "size": [50, 24, 50]}
  ]
}
```

For a continuous roof face, use `{"pitched_panel":{"length_studs":4,"pitch":45,"color":72}}` as the specification. The compiler queries observed angled uses of handle `48336` and ranks candidates seen in the angle corpus. It seats the clip, supports a plane with a plate, and places a pair of flush tiles. The fixture accepts runs of two to four studs and pitches of 45°, 60°, and 75°. `region-search --technique snot` or another family also uses the learned vocabulary to prioritize candidate parts. Geometry and certification still determine acceptance.

## Verification

- Four small two-stage compositions passed native zero-overlap, connectivity, standing, and complete assembly replay checks. They joined distinct source examples for curved pieces, angled wedges, slopes with sideways trim, and roof construction.
- Six-piece continuous roof panels passed all six native assembly moves at 45°, 60°, and 75°, with tested runs of two, three, and four studs. Native validation rejected the shallower clipped poses tried in this fixture.
- Of three hand-defined gable profiles with a sloped-surface acceptance threshold, one yielded a certifiable local patch. Its mean silhouette and depth fit was 0.625 and its mean matching sloped-surface coverage was 0.352. These scores describe local geometric similarity. Exact whole-roof reconstruction and intersections such as valleys or dormers remain open.
- The atlas is generated locally under `.cache/brickgen`. The source CAD corpus is used in place, and the composer preserves provenance in each result. The tests check patch connectivity, attachment frame transforms, and the difference between a stepped surface and an actual tilted surface.
