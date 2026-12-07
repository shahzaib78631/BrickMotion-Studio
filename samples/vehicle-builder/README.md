# BrickMotion Vehicle Builder

The generator compiles a vehicle brief into a rolling platform and a set of body features. It generates real LEGO part arrangements for each feature, searches compatible combinations, and exports a vehicle after native verification. The two example briefs use the same solver with different bodywork and lighting.

## Run

From the repository root, use the project Python environment, the native `bm` binary, and the local LDraw library.

```sh
PYTHONPATH=python python/.venv/bin/python -m vehicle_builder \
  samples/vehicle-builder/coupe.json --out .cache/vehicles/coupe

PYTHONPATH=python python/.venv/bin/python -m vehicle_builder \
  samples/vehicle-builder/roadster.json --out .cache/vehicles/roadster
```

Use a new output directory for each run. `--bm` and `--ldraw` select alternate local paths. A successful run exports `vehicle.mpd`, `parts.xml`, `assembly-plan.json`, `vehicle.car8`, and `verification.txt`. Every completed run writes `report.json` with proposal counts, attempted designs, measured feature values and witnesses for failures. A failed search exits with status 1. An invalid brief or inaccessible output directory exits with status 2.

## Vehicle brief

Version 1 fields are `name`, `platform`, `palette`, and either `design` or `features`. Palette values are LDraw colour codes. `part_limits` optionally caps quantities by LDraw part ID, across all colours and including the chassis. For example, `"part_limits": {"99207": 0, "99780": 0}` asks the solver to find alternatives to these brackets. `max_candidates` defaults to 24 native trials. `wheel_volumes` defaults to four.

The `design` compiler supports the eight-wide `speed_champ` platform and independent design choices.

| Field | Choices |
| --- | --- |
| `cabin` | `canopy`, `open` |
| `hood` | `solid`, `stripe` |
| `deck` | `solid`, `split` |
| `intake` | `ribbed`, `flat` |
| `taillights` | `bar`, `segments` |

The feature interface supports custom local geometry and other chassis supplied by the native engine. A feature graph is an ordered list with unique lowercase `name` values. Poses use LDraw units with negative Y up and negative Z forward. Rotations are right-handed row-major matrices. The earlier features supply supports for the later ones.

| `kind` | Fields besides `kind` and `name` |
| --- | --- |
| `fixed` | `pieces` contains `part`, `colour` palette role, `at` world position and optional `rotation` for each known component such as a seat or windscreen. |
| `panel` | `first` is the first supporting stud in world coordinates. `size` gives the number of studs in local X and Z. Supply `colour`, `finish` (`tile` or `plate`), and an optional `rotation` for the surface. |
| `fascia` | `first` is the leftmost stud of the chassis row, `width` is the number of studs and `direction` is `-1` forward or `1` rearward. Supply allowed visible `surface` part IDs, `colour`, `carrier_colour`, and the tile-origin `target` and allowed `tolerance` as `[y, z]` pairs. |

## Architecture

```mermaid
flowchart LR
    A[Brief] --> B[Coachwork compiler or custom feature graph]
    B --> C[Panel coverage and fascia connector search]
    D[Native part catalogue] --> C
    C --> E[Ranked combination search]
    E --> F[Native chassis, placement and assembly verification]
    F -->|Placement witness| E
    F -->|Certified| G[MPD, parts list, plan and report]
```

The compiler emits mechanical interfaces and feature requirements. It provides fixed seats, arches, glazing and some structural mounts. Panel synthesis covers a requested footprint with legal tiles or plates in valid orientations. Fascia synthesis enumerates carriers using the native connector frames, then covers all outward studs required by the visible strip. Each solver retains alternatives. The orchestrator searches their combinations by target error, part count and unused outward-facing fascia studs, subject to the candidate budget and part limits. When native placement fails at a known feature, it skips retrying the identical placement prefix with later features changed.

The native build starts with a chassis spine and installs the generated feature layers. Verification checks connections, overlap, pivots, wheel keep-outs, cockpit parts, stability, and colours. Export requires a separate complete assembly certificate with zero strict playback crossings. Reports preserve planner witnesses for later search improvements.

The first compiler has fixed chassis hardpoints and a small palette of construction techniques. The fascia solver explores directly mounted carriers, and larger bodies still need a compiler for their platforms. The ranking measures construction cost and supported feature targets. Expert styling, physical clutch strength, alternate insertion paths and multi-stage support synthesis are the next capabilities to validate.
