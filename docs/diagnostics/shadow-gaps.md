# LDCad shadow-library connector coverage gaps

Read-only diagnostic for **BrickMotion Studio**. It measures the connectors the app actually sees after `ownSnaps`, `SNAP_INCL` expansion and `SNAP_CLEAR`, not merely the number of shadow files. No source file was modified.

## Versions and inputs

| Input | Value |
| --- | --- |
| Official LDraw library | `public/ldraw`, 35,575 top-level parts, newest `!LDRAW_ORG ... UPDATE` stamp **2026-10** |
| LDCad Shadow Library checkout | `vendor/LDCadShadowLibrary` at `0057764ea8a855b2abc060f8bfeb8df4ffb5ce99` |
| Packed shadow copy | `public/data/ldcad-shadow.json` at `9b1131fb1991f8c0bfc072325e4e12f6271aba35`, 4,162 files, CC BY-SA 4.0, LDCad Shadow Library (Roland Melkert and contributors) |
| Upstream check | `36bdffd75d9fdbb035b48a104073b63f2f7bef12` — upstream differs from checkout |
| Connector-primitive seed | 12 families derived from the 86 SNAP-annotated primitives in `vendor/LDCadShadowLibrary/p`; unmapped seed primitives: none |
| Local usage corpus | 212 model files, 214 models, 34,023 piece instances, 852 distinct part ids |

The upstream check is read-only (`git ls-remote`). A result of “same as checkout” means the local vendor copy is current as of this run; “differs” means upstream has newer or rewritten history.

## Method

### Effective snaps (app pipeline)

For each official top-level part, the script walks the same reference tree as `src/ldraw/flatten.ts`:

- every referenced file contributes its own shadow snaps via `ownSnaps()` (which also expands `SNAP_INCL`);
- an including file's `SNAP_CLEAR` drops inherited snaps, either all of them or the named connector ids;
- transforms place each snap in the part's coordinate space;
- provenance is recorded as the source file that defined the snap, so “own” versus “inherited” is observable.

The two tyre/rim pairs are reported both ways: **shadow data alone** (the upstream-relevant number) and **with the app's supplementary connector library** (`src/data/connectorLibrary.ts`). Supplementary snaps are tagged and deduplicated by group exactly as `PartLibrary.loadPart()` does.

### Expected connectors (independent of shadow data)

The expected side is a data-driven primitive model, not a count of shadow files:

1. The seed families come from the primitives the shadow library annotates in `vendor/LDCadShadowLibrary/p` (studs, stud4 anti-studs, pegholes, beam/connector holes, axle holes, axles, pins, clips, hinge fingers, joints, bars). Regex variants catch official family members the seed implies but does not list (for example `npeghol7`, `stud5`, `axl5hol9`, `clip15`, `confricrib1`).
2. For every instance of an annotated primitive in the part's reference tree, its **own active snap counts** are added to the expected class totals. This is what the app would inherit if no `SNAP_CLEAR` removed anything.
3. An unannotated connector variant contributes **one inferred snap** only when it is a leaf in the primitive tree and only for a class with no annotated evidence. `stug-*` stud groups are excluded because their `stud.dat` children are counted directly. `stud4`/`stud8`/`stud16` anti-stud tubes are evidence-only because they are structural underside tubes; the parent shadow normally represents the seating positions as F snaps. Fragments (numbered axle-hole surfaces/edges, `axl5end`, `connectring`, `connectslit*`, `npeghol*` and similar numbered surface/edge variants) are evidence-only: several copies form one hole, axle perimeter or pin shaft, so counting each as an expected connector would invent gaps.
4. Per class, annotated evidence overrides unannotated evidence. This prevents a `beamhole` annotation plus its internal `npeghol` geometry from being double-counted.
5. A part with axle-end primitives (or flexible-axle `s/faxle*` segments) is an axle body: its `axlehol*` primitives draw the axle's own cross shape, so they add no expected holes.
6. Hinge primitives repeat once per tooth, but LDCad models a whole finger set as one `SNAP_FGR` with a `seq` of widths, so a hinge part needs at least one finger snap, not one per tooth.

Missing counts are compared per snap class (`cyl M`, `cyl F`, `clip`, `hinge finger`, `generic M/F`) with documented tolerance:

- 25% missing allowed for stud/hole/clip families;
- 50% for pins, axles, hinges and generic joints, where one long snap can consolidate several primitive segments;
- 50% when the only expected source is a peghole/axle-hole family (a long slide snap can cover several segments).

A part is an **inheritance gap** when an expected class falls below that tolerance. This catches both unannotated primitives and over-aggressive `SNAP_CLEAR`.

### Bucket rules (exactly one bucket per part)

| Bucket | Rule |
| --- | --- |
| **covered** | Expected connectors are present within tolerance, or the part has effective snaps but no primitive-derived expectation. |
| **redirect/alias** | `~Moved to`, `Part Alias`, `Part Physical_Colour`, or any `Shortcut`. For redirects the status is the target's status; for shortcuts the status is computed from the component-derived snaps. Report the target status. |
| **inheritance gap** | Has connector-primitive evidence but a snap class is below tolerance (unannotated primitive or over-clearing `SNAP_CLEAR`). |
| **geometry-only gap** | No or too little primitive evidence to derive an expectation, but the category/title says the part connects (Technic, wheel, tyre, hinge, clip, bar, minifig, hose, etc.) and effective snaps are absent. These need hand modelling/review. |
| **no connectors expected** | Sticker or sticker-sheet titles/categories, sheet fabric/plastic/cardboard, and the baseplate special case **only when there are no effective snaps**. Sticker shortcuts that include a base part keep that part's connectors, and printed variants of ordinary parts are **not** automatically excluded. |
| **unknown** | Neither connector evidence nor a decorative/connector hint. Listed rather than guessed. |

### Usage ranking

Every `*.mpd`/`*.ldr` file under `~/Downloads`, `samples/`, `public/ldraw/models/` and `public/data/` was parsed (212 files). MPD submodels are resolved recursively; embedded copies whose names follow `<title> - <partId>` are mapped to the library id (for example `31039 - 13971` -> `13971`) and not recursed into as submodels. Duplicate/derived 31039 instruction files and two copies of 10156 are counted as separate models, so the ranking is a usage signal, not a market survey.

**The corpus is small.** It contains 214 models and 34,023 piece instances, mostly one jet family plus demos. The **LDraw Official Model Repository (OMR)** is the right larger corpus for a representative ranking; it was not downloaded for this analysis. Recounting against OMR is the single highest-value follow-up for prioritisation.

## Totals

### Buckets (all 35,575 parts)

| Bucket | With supplementary | % | Shadow data only | % |
| --- | ---: | ---: | ---: | ---: |
| covered | 18,259 | 51.3% | 18,160 | 51.0% |
| redirect/alias | 7,270 | 20.4% | 7,270 | 20.4% |
| inheritance gap | 162 | 0.5% | 162 | 0.5% |
| geometry-only gap | 2,378 | 6.7% | 2,477 | 7.0% |
| no connectors expected | 4,406 | 12.4% | 4,406 | 12.4% |
| unknown | 3,100 | 8.7% | 3,100 | 8.7% |

### Coverage status (same parts, status is finer-grained for redirects/shortcuts)

| Status | With supplementary | % | Shadow data only | % |
| --- | ---: | ---: | ---: | ---: |
| covered | 25,019 | 70.3% | 24,908 | 70.0% |
| inheritance gap | 213 | 0.6% | 213 | 0.6% |
| geometry-only gap | 2,547 | 7.2% | 2,658 | 7.5% |
| no connectors expected | 4,635 | 13.0% | 4,635 | 13.0% |
| unknown | 3,161 | 8.9% | 3,161 | 8.9% |
| target missing | 0 | 0.0% | 0 | 0.0% |

Shortcuts (5,283 parts) break down as: covered 5073, inheritance gap 36, geometry-only gap 87, no connectors expected 55, unknown 32. Redirects are not themselves ranked as gaps; they inherit the target's status. Supplementary data changes the status of 100 part(s): 11209, 11957, 15413, 18450, 1872, 18977, 18978b, 18979a, 18979b, 2346, 23798, 23799, 24308b, 2696, 2807, 2857, 2902, 29117a, 2995, 2997, 30028b, 30155, 30190, 30391, 30648, 30699, 3139b, 32076, 32078, 32180, 32196, 32296, 32296p01, 32298, 32298p01, 3483, 35578, 36, 3634, 3740, 4084, 41893, 41897, 4410, 44308, 44309, 4455, 44771, 44799, 451b, 458, 458c01, 45982, 46335, 50861, 50951, 51011, 52985, 539, 54120, 55976, 55978, 56890, 56891, 56897, 56898, 56907, 574, 58090, 59895, 6015, 61254a, 61480, 61481, 6578, 6578c01, 6579, 6581, 6594, 6596, 67140, 69909, 69912, 70490, 70695, 71721, 71722, 72210a, 72210b, 7860, 80279, 80542, 87414, 87697, 88516, 89201, 92402, 92409, 92912, u9131.

## Top 50 gaps by usage

Only rankable gaps are shown (moved/alias redirects excluded). “Missing” lists the deficient snap classes as effective/expected. Usage is instances in the local corpus; models is the number of distinct models containing the part.

| # | Part | Title | Category | Bucket | Uses | Models | Missing feature types |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 756 | ~Hose Flexible Segment Center Section | — | geometry-only gap | 576 | 3 | no effective snaps |
| 2 | 71944k02 | ~Technic Ribbed Hose Mid Segment | — | geometry-only gap | 220 | 1 | no effective snaps |
| 3 | 4274 | Technic Pin 1/2 | — | inheritance gap | 99 | 18 | cyl M 1/2 |
| 4 | 2850a | Technic Engine Cylinder Head with Side Slots | — | inheritance gap | 24 | 3 | cyl F 3/8 |
| 5 | 64567a | Minifig Lightsaber Hilt with Slight Sloping Fingers with Bottom Ring | Minifig Accessory | inheritance gap | 19 | 15 | cyl M 1/2 |
| 6 | 3651 | Technic Connector (Pin/Bush) with 2 Studs | — | inheritance gap | 12 | 5 | cyl F 2/4 |
| 7 | 71944k01 | ~Technic Ribbed Hose End Segment | — | geometry-only gap | 12 | 1 | no effective snaps |
| 8 | 70720c01 | ~Axle Steel 5 x 112 LDU with Conical Ends with Two Train Wheels with Open Centres | Wheel | redirect/alias | 10 | 1 | no effective snaps |
| 9 | 32494 | Technic Wheel Spindle Axle Driver | — | inheritance gap | 4 | 1 | cyl M 0/2 |
| 10 | 22977 | ~Spring for Technic Shock Absorber 6.5L Extra Stiff | Technic | geometry-only gap | 4 | 1 | no effective snaps |
| 11 | 70023 | ~Magnet Cylindrical (Obsolete) | Obsolete | geometry-only gap | 4 | 1 | no effective snaps |
| 12 | 70358a | Electric Train Motor 9V (Complete) | Electric | inheritance gap | 1 | 1 | cyl F 0/1 |
| 13 | 42924 | Technic Pin Long with Friction Type 2 | — | inheritance gap | 0 | 0 | cyl M 1/24 |
| 14 | 65304 | Technic Pin Long with Stop Bush Type 2 | — | inheritance gap | 0 | 0 | cyl M 1/17 |
| 15 | 501ac01 | Electric Train Motor 12V with 2-Hole Sockets (Complete) | — | redirect/alias | 0 | 0 | cyl M 18/29; cyl F 4/6 |
| 16 | 61332 | Technic Pin with Friction Type 2 | — | inheritance gap | 0 | 0 | cyl M 1/14 |
| 17 | 42938 | Car Track 16 x 8 x 2 Curve | — | inheritance gap | 0 | 0 | cyl M 12/24 |
| 18 | 43123 | Technic Brick 4 x 6 with Open Center 2 x 4 Dual Pins on End | — | redirect/alias | 0 | 0 | cyl F 28/40 |
| 19 | 501bc01 | Electric Train Motor 12V Unslotted w/ 3-Hole Sockets (Complete) | — | redirect/alias | 0 | 0 | cyl M 18/29 |
| 20 | 501cc01 | Electric Train Motor 12V Slotted with 3-Hole Sockets (Complete) | — | redirect/alias | 0 | 0 | cyl M 18/29 |
| 21 | 5057 | Brick 3 x 3 Curved 45 Degrees | Brick | inheritance gap | 0 | 0 | cyl F 0/10 |
| 22 | 59143 | ~Electric Power Functions Medium Motor Front (Needs Work) | — | inheritance gap | 0 | 0 | cyl M 0/10 |
| 23 | 59143c01 | Electric Power Functions Medium Motor Body | — | redirect/alias | 0 | 0 | cyl M 0/10 |
| 24 | 32577 | Constraction Torso 5 x 3 with 3 Pins and 6 Pegholes | — | inheritance gap | 0 | 0 | cyl F 4/13 |
| 25 | 58120 | Electric Power Functions Medium Motor | — | redirect/alias | 0 | 0 | cyl M 1/10 |
| 26 | 58120c01 | Electric Power Functions Medium Motor with Coiled Cable | — | redirect/alias | 0 | 0 | cyl M 4/13 |
| 27 | 43086 | Panel Ramp Curved Turn 16 x 16 x 6 | — | inheritance gap | 0 | 0 | cyl M 18/26 |
| 28 | 39888 | Technic Pin Long without Friction Type 2 | — | inheritance gap | 0 | 0 | cyl M 1/8 |
| 29 | 44137 | Technic Connector Block 4 x 4 x 2 | — | inheritance gap | 0 | 0 | cyl F 4/11 |
| 30 | 501a | ~Electric Train Motor 12V with 2-Hole Plugs | — | inheritance gap | 0 | 0 | cyl M 18/25 |
| 31 | 501b | ~Electric Train Motor 12V Unslotted with 3-Hole Plugs | — | inheritance gap | 0 | 0 | cyl M 18/25 |
| 32 | 501c | ~Electric Train Motor 12V Slotted with 3-Hole Plugs | — | inheritance gap | 0 | 0 | cyl M 18/25 |
| 33 | 100943 | Technic Steering Wheel Bearing with 2 Towballs | — | inheritance gap | 0 | 0 | cyl M 0/6 |
| 34 | 100943p01 | Technic Steering Wheel Bearing with 2 Towballs with Dark Bluish Grey Shaft Pattern | — | redirect/alias | 0 | 0 | cyl M 0/6 |
| 35 | 11290 | Slope Brick Curved 2 x 8 x 2 Double | — | inheritance gap | 0 | 0 | cyl M 0/6 |
| 36 | 19079 | Electric Power Functions 2.0 Hub Battery Box | — | inheritance gap | 0 | 0 | cyl M 8/14 |
| 37 | 3465a | ~Technic Steering Wheel Bearing 3 Pins Wheel Hub | — | inheritance gap | 0 | 0 | cyl M 0/6 |
| 38 | 3465ac01 | Technic Steering Wheel Bearing Wheel Hub and Driving Shaft | — | redirect/alias | 0 | 0 | cyl M 0/6 |
| 39 | u9148 | ~Electric Power Functions E-Motor Front Case | — | inheritance gap | 0 | 0 | cyl M 0/2; cyl F 8/12 |
| 40 | u9325 | ~Electric Power Functions 2.0 Hub Rechargeable Battery Box Bottom | — | inheritance gap | 0 | 0 | cyl M 8/14 |
| 41 | u9325c01 | Electric Power Functions 2.0 Hub Rechargeable Battery Box | — | redirect/alias | 0 | 0 | cyl M 8/14 |
| 42 | 2850b | Technic Engine Cylinder Head with Bottom Slots | — | inheritance gap | 0 | 0 | cyl F 3/8 |
| 43 | 80477 | Technic Pin with Friction and Towball on 1L Bar | — | inheritance gap | 0 | 0 | cyl M 2/7 |
| 44 | 32211 | Znap Connector 3 x 3 - 4 Way | — | inheritance gap | 0 | 0 | cyl M 0/4 |
| 45 | 32221 | Znap Connector 3 x 3 - 4 Way Axial | — | inheritance gap | 0 | 0 | cyl M 0/4 |
| 46 | 4739b | Container Treasure Chest without Slots Lid | — | inheritance gap | 0 | 0 | cyl M 0/4 |
| 47 | 65093 | ~Brick 2 x 5 with Two Pins | — | inheritance gap | 0 | 0 | cyl M 0/4 |
| 48 | 65783 | Panel 10 x 4 x 13 Curved Tapered with Handle at Each End and 4 Studs On Side | — | inheritance gap | 0 | 0 | cyl M 0/4 |
| 49 | 79896 | Cockpit 4 x 2 x 5 with Handle | — | inheritance gap | 0 | 0 | cyl M 0/4 |
| 50 | 32165 | Technic Connector Block 3 x 6 x 1.667 | — | inheritance gap | 0 | 0 | cyl M 0/3 |

## Gaps grouped by family

Family is the part's `!CATEGORY`, or a title-derived family when the category is missing or `Obsolete`. “Missing/unmodelled” counts missing snaps for inheritance gaps and one placeholder per geometry-only part.

| Family | Gap parts | Uses | Missing/unmodelled | Example parts |
| --- | --- | --- | --- | --- |
| Hose | 54 | 576 | 54 | 756, 14301k02, 22678, 23221 |
| Technic | 298 | 375 | 417 | 71944k02, 4274, 2850a, 3651 |
| Minifig Accessory | 244 | 19 | 245 | 64567a, 11092, 11107, 112073 |
| Wheel | 33 | 10 | 34 | 70720c01, 12588, 12589, 12589c01 |
| Obsolete | 3 | 4 | 3 | 70023, u8014, u9226 |
| Electric | 214 | 1 | 214 | 70358a, 104928, 109369, 109481 |
| Uncategorised | 437 | 0 | 583 | 10091, 10132, 11032, 11033 |
| Minifig | 257 | 0 | 268 | 100662p02, 100937, 10177, 10177b |
| Minifig Headwear | 203 | 0 | 203 | 10056, 10056p01, 10164, 10164p01 |
| Minifig Neckwear | 96 | 0 | 97 | 10052, 10065, 101658, 101658c01 |
| Wheel/Tyre | 91 | 0 | 94 | 11140, 1148, 2344, 243c02 |
| Bar/Clip | 66 | 0 | 73 | 11055, 11055p30, 11100, 115551 |
| Figure Accessory | 65 | 0 | 65 | 2044, 25866, 25866p01, 25866p02 |
| Animal | 60 | 0 | 61 | 115497, 11568p02, 11575p01, 11575p02 |
| Tile | 53 | 0 | 57 | 102349, 102349p01, 102349p02, 1751p00 |
| Vehicle | 49 | 0 | 50 | 10042, 13756, 15709, 21709a |
| Hinge | 42 | 0 | 42 | 14418, 14704, 16686, 21709 |
| Window | 36 | 0 | 36 | 31022, 4809, 90265, u8016 |
| Brick | 34 | 0 | 51 | 11290, 13358, 32027, 33232 |
| Constraction | 33 | 0 | 33 | 21561, 21561p01, 24203, 24203p01 |
| Train | 30 | 0 | 30 | 13359, 13359p01, 2860b, 2862b |
| Door | 27 | 0 | 27 | 15582, 18816, 2294, 27382 |
| Duplo | 26 | 0 | 26 | 13355, 16703, 17178, 19451 |
| Minifig Head | 24 | 0 | 24 | 107032, 12611, 15662, 21970 |
| Plate | 18 | 0 | 18 | 10092, 10134, 2863, 2864c01 |
| Sticker Shortcut | 18 | 0 | 36 | 11055d01, 11055d02, 11055d03, 11055d04 |
| Tyre | 18 | 0 | 18 | 2346b, 2491, 4084b, 4456 |
| Bar | 13 | 0 | 13 | 16768, 16768p01, 35649, 3917 |
| Constraction Accessory | 12 | 0 | 13 | 1995, 1995p01, 1995p02, 1995p03 |
| Minifig Hipwear | 11 | 0 | 11 | 14295c01, 16820c01, 18200c01, 27145 |
| Container | 10 | 0 | 10 | 18742, 449, 4882, 4891 |
| Plant | 9 | 0 | 9 | 1578k03, 2297, 2298, 30131 |
| Crane | 6 | 0 | 6 | 15449, 15450, 21996, 4663 |
| Figure | 5 | 0 | 5 | 2715, 89993, 94162, u9200 |
| Boat | 4 | 0 | 4 | 4657, 4658, 4788, 47983 |
| Dish | 4 | 0 | 4 | 27372, 31333, 5950, 5950p01 |
| Sphere | 4 | 0 | 4 | 22119, 6908p01, 86500p01, 86500p02 |
| Car | 3 | 0 | 3 | 30842, 85543-f4, 85543-f5 |
| Cone | 3 | 0 | 3 | 4378a, 4378b, 8064 |
| Turntable | 3 | 0 | 3 | 4842, 4875, 92005 |
| Arch | 2 | 0 | 2 | 19086b, 6806 |
| Fence | 2 | 0 | 3 | 12602, 2214 |
| Homemaker | 2 | 0 | 2 | 457a, 457b |
| Magnet | 2 | 0 | 2 | u9044b, u9448 |
| Propeller | 2 | 0 | 2 | 15211, t1111 |
| Roadsign | 2 | 0 | 2 | 15210p01, 15210pc1 |
| Rock | 2 | 0 | 2 | 105311, 105311p01 |
| Scala | 2 | 0 | 2 | 33063, 33064 |
| Slope | 2 | 0 | 2 | bl_5847, bl_7512 |
| Support | 2 | 0 | 2 | 33267a, 4375 |
| Antenna | 1 | 0 | 1 | 51708 |
| Belville | 1 | 0 | 1 | 33160 |
| Clikits | 1 | 0 | 1 | 45472 |
| Cylinder | 1 | 0 | 2 | 30361dpsm |
| Flag | 1 | 0 | 2 | 11055p90 |
| Flexible | 1 | 0 | 1 | 27055k03 |
| Glass | 1 | 0 | 1 | 46103 |
| Minifig Arm | 1 | 0 | 1 | 21969 |
| Minifig Footwear | 1 | 0 | 1 | 15447 |
| Minifig Hand | 1 | 0 | 1 | 5059 |
| Minifig Leg | 1 | 0 | 1 | 105181 |
| Screw | 1 | 0 | 1 | u9389 |
| Tap | 1 | 0 | 1 | 15327 |
| Winch | 1 | 0 | 1 | 761 |
| Windscreen | 1 | 0 | 1 | 8009 |

## Inheritance gaps by primitive responsible

A part can appear under more than one primitive when several classes are deficient. “Usage-weighted missing” is missing snaps multiplied by local usage (at least 1), a rough priority signal.

| Primitive family | Id | Parts | Missing snaps | Usage-weighted missing | Example parts |
| --- | --- | --- | --- | --- | --- |
| stud | stud | 68 | 226 | 299 | 4274, 64567a, 32494, 11290 |
| Technic pin | pin | 29 | 111 | 160 | 4274, 70358a, 10042, 100943 |
| peg hole (peghole/npeghol) | peghole | 17 | 41 | 109 | 2850a, 3651, 10288, 2850 |
| Technic connector hole | conn-hole | 14 | 26 | 89 | 2850a, 3651, 10288, 2850 |
| clip | clip | 31 | 58 | 58 | 11055, 11055d01, 11055d02, 11055d03 |
| axle hole | axle-hole | 27 | 48 | 53 | 3651, 10288, 1744, 2837 |
| hinge finger | hinge | 41 | 41 | 41 | 13355, 13358, 13359, 13359p01 |
| joint / generic | joint | 8 | 8 | 8 | 14418, 14704, 23922, 23922c01 |
| axle | axle | 2 | 2 | 2 | 336, 337 |
| bar / handle | bar | 2 | 2 | 2 | 4972, 4972p01 |
| anti-stud / underside tube | antistud | 1 | 1 | 1 | 93563 |

## Sanity checks (hand-reviewed)

These parts span the buckets and the requested spot-check list (brick, plate, pin, beam, rim, tyres, shortcut, moved part, printed torso, hose, sticker, baseplate, tile). “Expected / effective” is total snaps; the verdict compares the rule's status with the hand expectation.

| Part | Title | Category | Bucket | Status | Hand expectation | Expected / effective | Missing | Verdict | Note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 3001 | Brick 2 x 4 | Brick | covered | covered | covered | 8 / 16 | — | OK | 2x4 brick: 8 top studs and 8 underside receptacles inherited from s/3001s01. |
| 3023b | Plate 1 x 2 | Plate | covered | covered | covered | 3 / 5 | — | OK | 1x2 plate: stud3 + two studs via stug-1x2; 2 underside receptacles from s/3023bs01. |
| 3673 | Technic Pin |  | covered | covered | covered | 2 / 2 | — | OK | Technic pin: SNAP_CLEAR drops two inherited connect snaps; one long M + one F consolidate them. |
| 32316 | Technic Beam 5 |  | covered | covered | covered | 15 / 33 | — | OK | Technic beam 5: four beamhole snaps + connhole + own SNAP_INCL. |
| 6558 | Technic Pin Long with Friction and Slot |  | covered | covered | covered | 1 / 2 | — | OK | Long friction pin: SNAP_CLEAR + consolidated M/F; pin tolerance accepts it. |
| 42610 | Wheel Rim 8 x 11.2 with Centre Groove |  | covered | covered | covered | 0 / 2 | — | OK | Wheel rim: shadow F hole; supplementary adds measured M seat. |
| 51011 | Tyre 6.4/ 75 x 8 Shallow Offset Tread |  | covered | covered | covered | 0 / 1 | — | OK | Tyre: no shadow; supplementary F seat makes it covered (geometry-only without supplement). |
| 61254 | ~Moved to 61254a | Moved | redirect/alias | covered | covered | 0 / 1 | — | OK | ~Moved to 61254a; the redirect and its canonical target both carry the measured wheel-seat supplement. |
| 61254a | Tyre 7/ 45 x 17 Offset Tread with Middle Band | Tyre | covered | covered | covered | 0 / 1 | — | OK | Canonical large tyre: no shadow; the wheel-seat supplement is keyed to both 61254 and 61254a. |
| 13971 | Wheel Rim 8 x 18 with Deep Centre Groove, Deep Spokes and Peghole |  | covered | covered | covered | 3 / 4 | — | OK | Wheel rim: shadow connhole F; supplementary adds measured M seat. |
| 6014c01 | ~Moved to 6014bc01 |  | redirect/alias | inheritance gap | inheritance gap | 1 / 0 | cyl F 0/1 | OK | ~Moved to shortcut 6014bc01; target exposes an axle-hole primitive but has no shadow, so the redirect inherits an inheritance-gap status. |
| 6014bc01 | Wheel Rim 12 x 11 with Notched Hole with Tyre 12/ 40 x 11 Wide |  | redirect/alias | inheritance gap | inheritance gap | 1 / 0 | cyl F 0/1 | OK | Wheel assembly shortcut: 6014b contains wpinhol2.dat (axle hole) but no shadow data covers it. |
| 10 | ~Moved to 10a |  | redirect/alias | covered | covered | 764 / 764 | — | OK | ~Moved to 10a; target baseplate has full stud coverage. |
| 973p34 | Minifig Torso with Open Jacket over Striped Vest Pattern |  | covered | covered | covered | 0 / 5 | — | OK | Printed minifig torso: printed suffix, but inherits the base torso subpart s/973s01. |
| 973 | Minifig Torso |  | covered | covered | covered | 0 / 5 | — | OK | Minifig torso base: 4 F + 1 M inherited from s/973s01. |
| 3811 | Baseplate 32 x 32 |  | covered | covered | covered | 1024 / 1024 | — | OK | 32x32 baseplate: 1024 stud.dat instances -> 1024 M snaps. |
| 3069b | Tile 1 x 2 with Groove |  | covered | covered | covered | 0 / 2 | — | OK | 1x2 tile: two F underside receptacles from s/3069bs01. |
| 22678 | Technic Ribbed Hose 31L | Hose | geometry-only gap | geometry-only gap | geometry-only gap | 0 / 0 | no effective snaps | OK | 31L ribbed hose: no shadow and no connector primitives; hand-modelled flexible part. |
| 10202d01 | Tile 6 x 6 with Dark Bluish Grey Line and Light Bluish Grey Open Rectangle Right Panel Sticker | Sticker Shortcut | redirect/alias | covered | covered | 0 / 36 | — | OK | Sticker shortcut keeps the base 6x6 tile underside: 36 F snaps from s/10202s01; the sticker itself adds no connectors. |

## Next 10 data-fill tasks

Ranked by usage-weighted expected gain. Primitive-family tasks benefit every part that references that primitive; geometry tasks group parts that need hand modelling. “Upstream” says whether the work belongs in the LDCad Shadow Library (CC BY-SA 4.0) or is app-specific.

| # | Task | Parts | Missing/assumed | Usage-weighted | Examples | Upstream suitability |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Add/repair stud connectors (primitive family "stud") | 68 | 226 | 299 | 4274, 64567a, 32494, 11290 | yes — directly useful to the LDCad Shadow Library |
| 2 | Promote the app-measured tyre/rim seat connectors into shadow data | 100 | 100 | 185 | 11209, 11957, 15413, 18450, 1872, 18977 | not ready — app-specific measured fallback; propose SNAP_GEN/SNAP_CYL upstream after review |
| 3 | Add/repair Technic pin connectors (primitive family "pin") | 29 | 111 | 160 | 4274, 70358a, 10042, 100943 | yes — directly useful to the LDCad Shadow Library |
| 4 | Add/repair peg hole (peghole/npeghol) connectors (primitive family "peghole") | 17 | 41 | 109 | 2850a, 3651, 10288, 2850 | yes — directly useful to the LDCad Shadow Library |
| 5 | Add/repair Technic connector hole connectors (primitive family "conn-hole") | 14 | 26 | 89 | 2850a, 3651, 10288, 2850 | yes — directly useful to the LDCad Shadow Library |
| 6 | Add/repair clip connectors (primitive family "clip") | 31 | 58 | 58 | 11055, 11055d01, 11055d02, 11055d03 | yes — directly useful to the LDCad Shadow Library |
| 7 | Add/repair axle hole connectors (primitive family "axle-hole") | 27 | 48 | 53 | 3651, 10288, 1744, 2837 | yes — directly useful to the LDCad Shadow Library |
| 8 | Add/repair hinge finger connectors (primitive family "hinge") | 41 | 41 | 41 | 13355, 13358, 13359, 13359p01 | yes — directly useful to the LDCad Shadow Library |
| 9 | Add/repair joint / generic connectors (primitive family "joint") | 8 | 8 | 8 | 14418, 14704, 23922, 23922c01 | yes — directly useful to the LDCad Shadow Library |
| 10 | Add/repair axle connectors (primitive family "axle") | 2 | 2 | 2 | 336, 337 | yes — directly useful to the LDCad Shadow Library |

## Uncertainties and limitations

- The local corpus is small and skewed to 31039 variants. Treat the ordering as a directional signal only until re-run against OMR.
- Expected counts are a model of the shadow library's own primitive annotations, not ground truth for every physical joint. Tolerance values are documented and deliberately conservative; parts near a threshold are marked “REVIEW” in the sanity table if hand inspection disagrees.
- `SNAP_CLEAR` can be intentional consolidation (for example `3673` and `6558`). The 50% pin tolerance accepts those; a part with a genuinely missing pin class can still fall below it.
- The connection-primitive seed covers the currently annotated upstream primitives plus obvious official variants. A primitive that is both unannotated and absent from the seed will show as geometry-only or unknown rather than inheritance gap.
- Embedded part copies are mapped by name pattern only when the extracted id is an official top-level part; geometry equality is not re-verified here (the app does that separately).
- Upstream check: `36bdffd75d9fdbb035b48a104073b63f2f7bef12` (upstream differs from checkout). Re-run the script to refresh.

## Outputs

- `docs/diagnostics/shadow-gaps/parts.csv` — one row per official top-level part with metadata, buckets, expected/effective class counts, primitive evidence, provenance and usage.
- `docs/diagnostics/shadow-gaps/usage.csv` — canonical part id, usage instances/models and classification.
- `docs/diagnostics/shadow-gaps/summary.json` — machine-readable versions, totals, top gaps, family/primitive groups, tasks and sanity checks.
