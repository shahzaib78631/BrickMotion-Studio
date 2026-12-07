# Car8 slice 1: the first mate-built 8-wide car

Date: 2026-12-06. Status: **waiting for the owner's review of the look** before sliders, more
modules or archetypes (plan Task 7).

![our car (top) beside 76897 (bottom), azimuth 35, 145, 270](slice1-compare.png)

Top row: the generated mid-engine supercar (`wedge_a` / `canopy_a` / `deck_a`). Bottom row:
76897's car (OMR, dup-free), turned to face the same way. Same camera for both: `bmshot --eye`
at 620 LDU, 230 above, looking at (0, -20, 0); azimuth from the front, toward +X.

The car itself: [slice1-car.mpd](slice1-car.mpd). It has 5 submodels: the main model plus
chassis, front_assembly, cabin_mid and rear_assembly, with a STEP per recipe line.

## How it is built

- **Chassis (spine):** the Speed Champions kit as 76897 uses it: 65634 base, two 65635 axle
  plates, four 18974 mudguards, wheels (3749 pin, 66727 rim, 18977 tyre, 18978a face). That is 23
  pieces, placed in C++ (`spine.cpp`).
- **Modules are data:** `native/data/car8/modules/*.car8` are recipes that `runRecipe` executes.
  Each line mates one part's connector onto a free connector of a piece already placed. Nothing
  can float, and every mate is checked as it is made. A `mirror { }` block places the other side
  with the twin part.

| module | lines | what it holds |
| --- | --- | --- |
| `wedge_a` (front) | 13 | a 4x6 platform overhanging the base; a low nose plate tied into the mudguards' front ears; two 2x4 curved slopes for the hood between proud fenders; curved fender tops; trans-clear cheese headlights; a black intake tile |
| `canopy_a` (cabin) | 11 | a cowl riser; the 65633 canopy; a firewall bulkhead; two seats; SNOT side sills (a 2x6 plate on the base's side studs) with a trim tile and a 2x6 door tile hanging from the sill |
| `deck_a` (rear) | 26 | a diffuser platform; a 6x8 engine deck on the firewall, risers and rear mudguards; curved buttresses and haunches; engine glass; four grille vents; trans-red tail-light bricks; a wing on two stands |

## Gates (strict mode, `bm car8 build --certify`)

```
built      88 pieces, 352 mates in 89 ms
connected  hard PASS faults 0   suppressed 0   1 groups, main 88 pieces
overlaps   hard PASS faults 0   suppressed 0   0 overlaps (0 duplicates)
pivots     hard PASS faults 0   suppressed 4   14 freedoms, 10 held by a flush stop
keepout    hard PASS faults 0   suppressed 0   0 volumes
stability  soft PASS faults 0   suppressed 0   stands yes, margin 84.2 LDU, 137 g
certify    soft PASS faults 0   suppressed 0   93 of 93 moves certified
verdict    PASS
```

The 4 suppressed pivots are the 4 wheels, which turn as they should. For comparison, 76897's car
in `--real` mode has 246 pieces and passes with 1 suppressed group and 3 suppressed overlaps
(see baseline.md).

## Tests (`[car8]`: 26 cases, 174 assertions, all pass)

New in `car8_car_test.cpp`:
- The default car, written as an MPD and read back, has the same piece count and passes every
  hard gate, with nothing suppressed on connected and overlaps.
- The MPD has its submodels in order (chassis first) and has steps.
- Each module holds onto the rest by at least 2 engagements.
- The front–cabin and cabin–rear seams are each tied by a mate.
- The car is mirror-symmetric across X = 0: every piece has its twin at −x. This test caught the
  wing sitting 20 LDU off centre.
- Studs showing on top: at most 14 (the plan's 10%). The check passes, but it is generous: a stud
  counts as hidden when any other piece's bounding box lies above it. The canopy's box and the
  deck's overhang therefore "hide" the mudguard-ear studs that do show in the side render. The
  control case, the bare spine, shows at least 16, so the check can fail.
- A missing module is named in the error, and a recipe's `@x y z` is read in the car's space.

## Weak spots I can see myself

- An open flank behind each rear arch (z 140–180, under the deck): the tail-lamp bricks and riser
  stack show from the side.
- A few studs show on the mudguard ears where the door and deck meet the arches.
- A slot between the canopy's sides and the door tops.
- The tail lamps are plain 1x2 bricks, and the wing stands on 1x1 bricks, not clips.

## What the owner should look at

- The proportions: a low nose; fenders that stand proud of a hood sitting between them; a canopy
  peaking behind the cabin; a long engine deck; a wing at roof height.
- Whether it reads as a real MOC rather than blocky. It has curved slopes, a SNOT tiled door and
  sill, real glass, headlights, tail lights and vents. It has fewer details than 76897 (88 pieces
  against 246).

## Not done yet, or done differently from the plan

- **Modules are recipe files, not C++ `modules_*.cpp`.** `buildCar(Builder&, CarSpec,
  modulesDir, Spine&, error)` runs them. Adding a variant means writing a new `.car8` file, with
  no rebuild.
- **Width:** the body is 8 wide (±80). The wheels are placed as 76897 places them, measured from
  its file: rim 10 LDU out from the pin, tyre 6 beyond that, face cap 10 beyond the tyre. They
  stand 10 LDU out each side, so the car measures 180 across. The plan's "≤ 160 including wheels"
  cannot hold with this kit, so the test checks ≤ 180. The car is 360 long (18 studs) and 112
  tall.
- **The builder does not refuse a clashing mate.** Plan Review Focus 1 asked for that. While I
  wrote the recipes, several lines that clashed were accepted, and only the overlaps gate caught
  them. The gate runs on every build, so no clash ships, but the error comes after the build,
  not at the line that caused it.
- **Not built yet** (plan Tasks 2 and 4, and details from Task 6):
  - tyre keep-out volumes
  - span solver
  - colour-legality table
  - 99780 bracket nose
  - 4070 + 98138 headlights
  - steering wheel (one side only, which would break the symmetry test)
  - spoiler on clips
- **Interior is barely visible:** the seats sit under a trans-black canopy.
