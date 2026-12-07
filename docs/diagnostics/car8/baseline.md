# Car8 gate calibration baseline (2026-12-06)

`bm car8 check <file> --real` over the six local OMR Speed Champions files. Allowlist: `native/data/car8/allow.json`, where every entry has a reason. Entries under `realSet` apply only with `--real`. A generated car is checked strict: no real-set exceptions, pivots hard, and no "second model in the file" rule.

| Set | Width | Pieces | connected | overlaps | pivots (soft in --real) | stability | certify | Verdict |
|---|---|---|---|---|---|---|---|---|
| 76897 Audi quattro (dup-free) | 8 | 258 | PASS (1 suppressed: 11090 clip) | PASS (3 suppressed) | 12 left, 28 flush-stopped, 21 allowed | no (11090/25893 unsupported) | 262/271 | **PASS** |
| 75895 Porsche 911 Turbo | 6 | 176 | PASS | PASS | 4 left, 30 flush-stopped | yes | 177/181 | **PASS** |
| 75870 Corvette Z06 | 6 | 380 | 2 faults (16-pc + 2-pc loose groups) | PASS | 5 | yes | 397/401 | FAIL |
| 75878 Bugatti Chiron | 6 | 197 | 4 faults (cone+plate spares) | 1 (64727/98834) | 6 | yes | 200/203 | FAIL |
| 75892 McLaren Senna | 6 | 223 | 8 faults | 12 | 12 | no (20) | 218/233 | FAIL |
| 75893 Demon + Charger | 6 | 481 | 1 fault (76-pc spare bag) | 2 | 28 | yes | 501/502 | FAIL |

Calibrated on 76897 and 75895 only. The four 6-wide failures were not tuned away. They are mostly the OMR transcriptions (spare parts placed loose, a second car, misplaced pieces in 75892) plus joints the engine does not find. Each needs a look before it is allowlisted or fixed in the connector data.

## Findings that changed the proposal

- **Raw 76897 file** (no dedupe): ten 2420s are placed twice. Hard gates fail on that alone. The test removes duplicate lines first.
- **Pivot gate.** The proposal says reject any piece that turns on one link with no flush stop at ±2°.
  - Implemented as ±4° with `collide::World::hits`. It clears about half the freedoms the kinematics finds.
  - The rest includes official designs. 76897's taillight clusters are 2420 with three 98138, held by one stud. Some 1×1 plates also sit on one stud. As far as the geometry shows, these are held by clutch friction alone.
  - So pivots are **hard for generated cars** and **soft for real sets** (`--real`).
  - The flush stop needs the unit to be clear at rest: a piece already crossing something is not "held".
  - Tested both ways: a row of 1×1 bricks holds; a lone one does not.
- **Connectivity.** 11090 (bar tube with clip) and 25893 (handle plate) join only each other.
  - Unverified whether the engine misses clip-on-handle or 25893 is misplaced in the file.
  - Real-set allowlist only, and both parts stay out of the car8 catalog.
- **Overlaps.**
  - 33909/35787: 35787 is placed 19 LDU from 33909 where 20 is expected, giving a 0.5 LDU crossing. That is a placement error in the OMR file, not a mesh problem.
  - 10247/25893: unverified. It may be the same misplaced 25893 that also fails to join 11090.
- **Stability** ("stands") and the **certifier** do not reach 100% on any official set, so both stay soft in slice 1.
- **Destructible physics** (not a gate): 65635/65634↔18974 joints break under gravity in 76897, so the clutch model needs calibrating before any equilibrium/LP gate.

## 76897 structure (for Task 5, spine)

The car is `Car.ldr` (190 lines), plus submodels for front bumper, hood, windshield, spoiler, back trunk, wheels and the pilot.

The chassis is the Speed Champions kit:
- 65634 Car Base 6×12 with 6 studs on each side
- 2× 65635 Plate 2×6 with side bricks and axle hole
- 4× 18974 Car Mudguard
- wheels: 18977 tyre on 18978a rim, on 3749 axle pins

Windscreen 92583 + 6180. Spoiler on 24201 clips (tilts).
