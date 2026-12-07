# Connector coverage gap dashboard

**Phase 0 audit.** This establishes the review workload over the frozen shipped library. It is **not** a coverage claim, a validation result, or a runtime data change.

## Inputs

| input                  | value                                                                     |
| ---------------------- | ------------------------------------------------------------------------- |
| Inventory hash         | 49111bf044e4af4bae907e721703fd4aa3dc5c4b8a5f212841642d2ce2e0d183          |
| Inventory parts        | 35,575                                                                    |
| parts.csv SHA-256      | acf4a196dcbf6dc5e33dfd676eb043d69723735761be26271b20f42c9cd033fe          |
| LDCad shadow pack      | 4162 files, commit 9b1131fb1991f8c0bfc072325e4e12f6271aba35               |
| Vendor shadow checkout | 0057764ea8a855b2abc060f8bfeb8df4ffb5ce99 (upstream differs from checkout) |
| Generated              | 2026-12-06T03:04:09.258Z                                                  |

## Library metadata

| issue                                      | parts  | share |
| ------------------------------------------ | ------ | ----- |
| blank !LDRAW_ORG                           | 4,451  | 12.5% |
| 0 FILE header, no org metadata             | 3,079  | 8.7%  |
| blank !CATEGORY (optional; title fallback) | 23,490 | 66.0% |

`!CATEGORY` is optional, so blank values are not a defect; they are grouped by the first title word instead. The real header issues are missing `!LDRAW_ORG` and a leading `0 FILE` line without org metadata; these are concentrated in the `unknown` triage bucket.

## Review status

| status                 | parts  | share |
| ---------------------- | ------ | ----- |
| covered                | 22,962 | 64.5% |
| redirect/alias         | 2,371  | 6.7%  |
| flexible               | 65     | 0.2%  |
| no connectors expected | 4,460  | 12.5% |
| inheritance gap        | 191    | 0.5%  |
| geometry-only gap      | 2,395  | 6.7%  |
| unknown                | 3,131  | 8.8%  |
| target missing         | 0      | 0.0%  |

Flexible parts are separated from `geometry-only gap` (65 parts) because they have no rigid connectors by design. The raw app status still counts them as geometry-only.

Moved/alias/physical-colour parts (2,371) are excluded from review as aliases; 4,899 pure shortcuts are distinct shipped parts and keep their component-derived status.

Raw analyzer status (redirects resolved to target): covered 25,019; inheritance 213; geometry-only 2,547; no connectors 4,635; unknown 3,161; target missing 0.

## Review workload

| kind               | clusters | parts | usage instances |
| ------------------ | -------- | ----- | --------------- |
| primitive          | 35       | 157   | 0               |
| annotation         | 18       | 34    | 159             |
| geometry           | 116      | 2,301 | 18              |
| flexible-candidate | 1        | 131   | 0               |
| unknown            | 219      | 3,094 | 48              |

Connector gaps: **2,586 parts** (inheritance, geometry-only, missing target). Unknown triage: **3,131 parts**.

The raw analyzer reports **2,651 rankable gaps**. The queue removes 65 flexible geometry-only parts; the 6 flexible inheritance gaps stay in review. Moved/alias rows are not rankable.

Total review queue: **5,717 parts** in **389 clusters**, 225 local-corpus instances.

## Top reusable-file clusters

| cluster                              | kind      | parts | aliases | instances | top examples                          |
| ------------------------------------ | --------- | ----- | ------- | --------- | ------------------------------------- |
| primitive/clip/clip16.dat            | primitive | 24    | 2       | 0         | 11055(0), 11055d01(0), 11055d02(0)    |
| primitive/hinge/clh-finger.dat       | primitive | 18    | 0       | 0         | 21709(0), 21709a(0), 30298(0)         |
| primitive/axle-hole/axlehol9.dat     | primitive | 9     | 2       | 0         | 32199(0), 32200(0), 32201(0)          |
| primitive/axle-hole/wpinhol2.dat     | primitive | 7     | 3       | 0         | 6014b(0), 6014bc01(0), 6014bc02(0)    |
| primitive/hinge/dhingepin1.dat       | primitive | 7     | 0       | 0         | 13359(0), 13359p01(0), 16686(0)       |
| primitive/stud/studa.dat             | primitive | 7     | 0       | 0         | 277(0), 4091(0), 41850(0)             |
| primitive/hinge/dhingepin2.dat       | primitive | 6     | 0       | 0         | 15449(0), 16703(0), 17178(0)          |
| primitive/hinge/dhingesocket.dat     | primitive | 6     | 0       | 0         | 13355(0), 13358(0), 15450(0)          |
| primitive/stud/stud28.dat            | primitive | 6     | 0       | 0         | 15327(0), 24807(0), 3118(0)           |
| primitive/axle-hole/axlehol0.dat     | primitive | 5     | 0       | 0         | 5057(0), 53500(0), 54359(0)           |
| primitive/joint/joint8socket3.dat    | primitive | 5     | 0       | 0         | 14418(0), 14704(0), 23922(0)          |
| primitive/pin/connectcollar3.dat     | primitive | 5     | 0       | 0         | 24204(0), 49153(0), 51274(0)          |
| primitive/stud/zstud.dat             | primitive | 5     | 1       | 0         | 32211(0), 32212(0), 32221(0)          |
| primitive/clip/clip9.dat             | primitive | 4     | 0       | 0         | 15210p01(0), 15210pc0(0), 15210pc1(0) |
| primitive/pin/confricrib1.dat        | primitive | 4     | 0       | 0         | 42924(0), 61332(0), 65304(0)          |
| primitive/pin/connectcollar1.dat     | primitive | 4     | 0       | 0         | 100943(0), 100943p01(0), 3465a(0)     |
| primitive/axle-hole/axl3hol3.dat     | primitive | 3     | 0       | 0         | 1744(0), 30361dpsm(0), 5686(0)        |
| primitive/axle-hole/axleend2hole.dat | primitive | 3     | 1       | 0         | 2839a(0), u9374(0), u9374c01(0)       |
| primitive/joint/joint8socket2.dat    | primitive | 3     | 0       | 0         | 30842(0), 63082(0), 98263(0)          |
| primitive/peghole/peghole5.dat       | primitive | 3     | 0       | 0         | 19079(0), u9325(0), u9325c01(0)       |
| primitive/stud/mstud3.dat            | primitive | 3     | 0       | 0         | u7019(0), u7020(0), u7021(0)          |
| primitive/axle-hole/axl3hol2.dat     | primitive | 2     | 0       | 0         | 10288(0), 86208(0)                    |
| primitive/bar/handle3.dat            | primitive | 2     | 0       | 0         | 4972(0), 4972p01(0)                   |
| primitive/hinge/clh6c.dat            | primitive | 2     | 1       | 0         | 44568(0), 65133(0)                    |
| primitive/stud/hipstuda.dat          | primitive | 2     | 0       | 0         | 98376(0), 98376p01(0)                 |
| primitive/stud/stud27.dat            | primitive | 2     | 0       | 0         | 4839(0), u9491(0)                     |
| primitive/stud/stud27a.dat           | primitive | 2     | 0       | 0         | 4375(0), 4378a(0)                     |
| primitive/clip/clip10.dat            | primitive | 1     | 0       | 0         | 6089(0)                               |
| primitive/hinge/clh15.dat            | primitive | 1     | 0       | 0         | 53923(0)                              |
| primitive/peghole/peghole2.dat       | primitive | 1     | 0       | 0         | 42938(0)                              |

## Review batches

### Batch 1 - primitive annotation (highest confidence)

| cluster                           | parts | instances | top examples                       | action                                                                                                        |
| --------------------------------- | ----- | --------- | ---------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| primitive/clip/clip16.dat         | 24    | 0         | 11055(0), 11055d01(0), 11055d02(0) | Add or repair SNAP annotations on clip16.dat (clip); verify both genders, CLEAR/INCL and inheritance.         |
| primitive/hinge/clh-finger.dat    | 18    | 0         | 21709(0), 21709a(0), 30298(0)      | Add or repair SNAP annotations on clh-finger.dat (hinge); verify both genders, CLEAR/INCL and inheritance.    |
| primitive/axle-hole/axlehol9.dat  | 9     | 0         | 32199(0), 32200(0), 32201(0)       | Add or repair SNAP annotations on axlehol9.dat (axle-hole); verify both genders, CLEAR/INCL and inheritance.  |
| primitive/axle-hole/wpinhol2.dat  | 7     | 0         | 6014b(0), 6014bc01(0), 6014bc02(0) | Add or repair SNAP annotations on wpinhol2.dat (axle-hole); verify both genders, CLEAR/INCL and inheritance.  |
| primitive/hinge/dhingepin1.dat    | 7     | 0         | 13359(0), 13359p01(0), 16686(0)    | Add or repair SNAP annotations on dhingepin1.dat (hinge); verify both genders, CLEAR/INCL and inheritance.    |
| primitive/stud/studa.dat          | 7     | 0         | 277(0), 4091(0), 41850(0)          | Add or repair SNAP annotations on studa.dat (stud); verify both genders, CLEAR/INCL and inheritance.          |
| primitive/hinge/dhingepin2.dat    | 6     | 0         | 15449(0), 16703(0), 17178(0)       | Add or repair SNAP annotations on dhingepin2.dat (hinge); verify both genders, CLEAR/INCL and inheritance.    |
| primitive/hinge/dhingesocket.dat  | 6     | 0         | 13355(0), 13358(0), 15450(0)       | Add or repair SNAP annotations on dhingesocket.dat (hinge); verify both genders, CLEAR/INCL and inheritance.  |
| primitive/stud/stud28.dat         | 6     | 0         | 15327(0), 24807(0), 3118(0)        | Add or repair SNAP annotations on stud28.dat (stud); verify both genders, CLEAR/INCL and inheritance.         |
| primitive/axle-hole/axlehol0.dat  | 5     | 0         | 5057(0), 53500(0), 54359(0)        | Add or repair SNAP annotations on axlehol0.dat (axle-hole); verify both genders, CLEAR/INCL and inheritance.  |
| primitive/joint/joint8socket3.dat | 5     | 0         | 14418(0), 14704(0), 23922(0)       | Add or repair SNAP annotations on joint8socket3.dat (joint); verify both genders, CLEAR/INCL and inheritance. |
| primitive/pin/connectcollar3.dat  | 5     | 0         | 24204(0), 49153(0), 51274(0)       | Add or repair SNAP annotations on connectcollar3.dat (pin); verify both genders, CLEAR/INCL and inheritance.  |

### Batch 2 - inheritance / dropped-snap review

| cluster                                           | parts | instances | top examples                   | action                                                                                                                     |
| ------------------------------------------------- | ----- | --------- | ------------------------------ | -------------------------------------------------------------------------------------------------------------------------- |
| annotation/cyl-m/pin+stud                         | 6     | 99        | 4274(99), 501a(0), 501b(0)     | Inspect cyl M with families pin+stud; likely a dropped/consolidated snap, not a missing primitive.                         |
| annotation/cyl-f/conn-hole+peghole                | 5     | 24        | 2850a(24), 2850b(0), 35186(0)  | Inspect cyl F with families conn-hole+peghole; likely a dropped/consolidated snap, not a missing primitive.                |
| annotation/cyl-m/stud                             | 3     | 19        | 64567a(19), 243c02(0), 3838(0) | Inspect cyl M with families stud; likely a dropped/consolidated snap, not a missing primitive.                             |
| annotation/cyl-f/axle-hole+conn-hole+peghole+stud | 1     | 12        | 3651(12)                       | Inspect cyl F with families axle-hole+conn-hole+peghole+stud; likely a dropped/consolidated snap, not a missing primitive. |
| annotation/cyl-m/axle-hole+stud                   | 2     | 4         | 32494(4), 32165(0)             | Inspect cyl M with families axle-hole+stud; likely a dropped/consolidated snap, not a missing primitive.                   |
| annotation/cyl-f/pin+stud                         | 2     | 1         | 70358a(1), 2894(0)             | Inspect cyl F with families pin+stud; likely a dropped/consolidated snap, not a missing primitive.                         |
| annotation/cyl-m/axle-hole+peghole+stud           | 2     | 0         | 58120(0), 58120c01(0)          | Inspect cyl M with families axle-hole+peghole+stud; likely a dropped/consolidated snap, not a missing primitive.           |
| annotation/cyl-m/axle+peghole                     | 2     | 0         | 336(0), 337(0)                 | Inspect cyl M with families axle+peghole; likely a dropped/consolidated snap, not a missing primitive.                     |
| annotation/cyl-m/peghole+stud                     | 2     | 0         | 59143(0), 59143c01(0)          | Inspect cyl M with families peghole+stud; likely a dropped/consolidated snap, not a missing primitive.                     |
| annotation/cyl-f/antistud+stud                    | 1     | 0         | 93563(0)                       | Inspect cyl F with families antistud+stud; likely a dropped/consolidated snap, not a missing primitive.                    |
| annotation/cyl-f/axle+axle-hole+conn-hole+peghole | 1     | 0         | 40340(0)                       | Inspect cyl F with families axle+axle-hole+conn-hole+peghole; likely a dropped/consolidated snap, not a missing primitive. |
| annotation/cyl-f/conn-hole+peghole+pin            | 1     | 0         | 32577(0)                       | Inspect cyl F with families conn-hole+peghole+pin; likely a dropped/consolidated snap, not a missing primitive.            |

### Batch 3 - geometry-only and flexible triage

| cluster                    | parts | instances | top examples                       | action                                                                                                        |
| -------------------------- | ----- | --------- | ---------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| geometry/wheel             | 47    | 10        | 70720c01(10), 11140(0), 12588(0)   | No connector primitive evidence; hand-measure this Wheel family or classify it as non-connecting.             |
| geometry/technic           | 174   | 4         | 22977(4), 103671-f1(0), 127(0)     | No connector primitive evidence; hand-measure this Technic family or classify it as non-connecting.           |
| geometry/obsolete          | 9     | 4         | 70023(4), 10177(0), 108(0)         | No connector primitive evidence; hand-measure this Obsolete family or classify it as non-connecting.          |
| geometry/electric          | 395   | 0         | 10091(0), 10092(0), 10132(0)       | No connector primitive evidence; hand-measure this Electric family or classify it as non-connecting.          |
| geometry/metadata-missing  | 253   | 0         | 1148(0), 3361(0), 3560(0)          | No connector primitive evidence; hand-measure this metadata-missing family or classify it as non-connecting.  |
| geometry/minifig-accessory | 209   | 0         | 11092(0), 11107(0), 112073(0)      | No connector primitive evidence; hand-measure this Minifig Accessory family or classify it as non-connecting. |
| geometry/minifig-headwear  | 202   | 0         | 10056(0), 10056p01(0), 10164(0)    | No connector primitive evidence; hand-measure this Minifig Headwear family or classify it as non-connecting.  |
| geometry/train             | 118   | 0         | 129(0), 2344(0), 2860(0)           | No connector primitive evidence; hand-measure this Train family or classify it as non-connecting.             |
| geometry/minifig           | 113   | 0         | 100662p02(0), 10177b(0), 103912(0) | No connector primitive evidence; hand-measure this Minifig family or classify it as non-connecting.           |
| geometry/animal            | 83    | 0         | 11100(0), 11327(0), 115497(0)      | No connector primitive evidence; hand-measure this Animal family or classify it as non-connecting.            |
| geometry/minifig-neckwear  | 79    | 0         | 10052(0), 10065(0), 101658(0)      | No connector primitive evidence; hand-measure this Minifig Neckwear family or classify it as non-connecting.  |
| geometry/figure-accessory  | 64    | 0         | 2044(0), 25866(0), 25866p01(0)     | No connector primitive evidence; hand-measure this Figure Accessory family or classify it as non-connecting.  |

### Batch 4 - flexible-candidate triage

| cluster                   | parts | instances | top examples                         | action                                                                                                        |
| ------------------------- | ----- | --------- | ------------------------------------ | ------------------------------------------------------------------------------------------------------------- |
| triage/flexible-candidate | 131   | 0         | 103435c01(0), 103435c02(0), 13783(0) | Confirm flexible classification from title/category; exclude from rigid-connector review only after sign-off. |

### Batch 5 - unknown classification

| cluster                  | parts | instances | top examples                             | action                                                                                   |
| ------------------------ | ----- | --------- | ---------------------------------------- | ---------------------------------------------------------------------------------------- |
| unknown/glass            | 33    | 36        | 4036(20), 4034(14), 2918(2)              | Triage this Glass family: classify as decorative, flexible, or connector-bearing.        |
| unknown/electric         | 152   | 8         | u9269(6), 2919(2), 10361(0)              | Triage this Electric family: classify as decorative, flexible, or connector-bearing.     |
| unknown/exhaust          | 2     | 4         | 71137(4), 2956(0)                        | Triage this Exhaust family: classify as decorative, flexible, or connector-bearing.      |
| unknown/metadata-missing | 1,489 | 0         | _1000268(0), _1000270(0), _1002929(0)    | Repair the LDraw header (!LDRAW_ORG, leading 0 FILE) before connector triage.            |
| unknown/animal           | 166   | 0         | 11329(0), 11435(0), 11435p01(0)          | Triage this Animal family: classify as decorative, flexible, or connector-bearing.       |
| unknown/mini             | 144   | 0         | 10166(0), 11219(0), 11257(0)             | Triage this Mini family: classify as decorative, flexible, or connector-bearing.         |
| unknown/figure           | 126   | 0         | 100937p01(0), 100937p02(0), 100937p03(0) | Triage this Figure family: classify as decorative, flexible, or connector-bearing.       |
| unknown/minifig          | 94    | 0         | 100662(0), 100662p01(0), 100662p02-bl(0) | Triage this Minifig family: classify as decorative, flexible, or connector-bearing.      |
| unknown/flag             | 58    | 0         | 15793(0), 3596(0), 3596p01(0)            | Triage this Flag family: classify as decorative, flexible, or connector-bearing.         |
| unknown/weapon           | 40    | 0         | 11336(0), 11338(0), 15368(0)             | Triage this Weapon family: classify as decorative, flexible, or connector-bearing.       |
| unknown/constraction     | 37    | 0         | 21560(0), 28220(0), 32533p212(0)         | Triage this Constraction family: classify as decorative, flexible, or connector-bearing. |
| unknown/duplo            | 37    | 0         | 11854(0), 11854p01(0), 16702(0)          | Triage this Duplo family: classify as decorative, flexible, or connector-bearing.        |

## Stale supplementary keys

Redirect-keyed supplementary records: **156** across **154** distinct keys (high 0 records / 0 keys, low 74, both-keyed 82). A high row means the canonical target loses that source's connector data.

## Flexible parts

| kind   | parts |
| ------ | ----- |
| hose   | 125   |
| cloth  | 104   |
| rubber | 30    |
| string | 23    |

Flexible candidates outside the generated table: **131** parts. They are in the review queue under `triage/flexible-candidate`; confirm before excluding them.

## Integrity checks

**PASS** - 22/22 checks passed.

## Limits

- Local usage corpus only: the instance ranking is a prioritisation aid, not full-model coverage.
- Cluster membership is one row per part: a part with several unannotated primitives is placed under its highest-count source; the full list stays in `review-queue.csv`.
- Redirects/aliases are not separate review rows; they are counted as `aliases` on the canonical target cluster.
- No connector data has been authored, validated, or shipped by this dashboard.
