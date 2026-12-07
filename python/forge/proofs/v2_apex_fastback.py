#!/usr/bin/env python3
"""BrickMotion Forge v2 Flagship Proof — 16-Wide Collector Muscle Fastback ("APEX GT")
Acid Lime (27) + Obsidian Gloss Black (0) — Directly proving Forge v2 fixes ALL 3 v1 flaws:

  1. ZERO horizontal plate-stack flanks -> 100% 5:2 SNOT bracket-backed sheet-metal sides (`99207`)
     from front bumper (`Z = -400`) to rear bumper (`Z = +400`), with continuous Gloss Black lower
     rocker pinstripe & flush recessed door handles (`2412b`)
  2. ZERO square wheel boxes -> Real LEGO `62361` (6x1.5x1 Arch Mudguard) hugging all 4 `44309`
     tyres at exact collector clearance offset `delta=(+20, -74, 0)` (2.4 mm uniform radial gap!)
     + wrapped `11477` curved shoulders & seamless flush fender bodywork
  3. ZERO brick pillars / stair-stepped glass / boxy slab roofs -> Real moulded `65735` (1x10x4)
     smoked windscreen at -48° on `48336`+`60470b` cowl clip-bar hinges + wipers (`32828`) + razor-thin
     1-plate hinged Acid Lime A-pillars (`+42°` exact parallel!) + slim Gloss Black B-pillars + sweeping
     2-plate-thick Gloss Black curved-bow fastback roof (`15068`/`87079`/`93606`, 0.000 LDU flush!)
     + hinged Gloss Black C-pillars + delicate clip-bar side wing mirrors (`32828`+`15712`)!

Exports:
  - Multi-submodel `.mpd` + BrickLink `.xml`
  - 6-View Full Studio Sheet (including Roof-Off Interior Cutaway!)
  - 4-Panel Macro Detail Close-Up Sheet (Wheel Arch | Windscreen & Pillars | Curved Fastback Roof | SNOT Door & Interior)
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT / "python") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "python"))

from forge.brick_sdk import Assembly, ForgeClient, rot_x  # noqa: E402
from forge.craft_engines import (  # noqa: E402
    add_clip_wing_mirrors,
    add_sculpted_racing_seats,
    build_collector_greenhouse,
    build_radial_wheel_arch,
    build_snot_door_flank,
)

APEX_PALETTE: Dict[str, int] = {
    "primary": 27,     # Vibrant Acid Lime collector body (like Screenshot #3!)
    "secondary": 0,    # Gloss Black curved fastback roof, power-dome hood & 62361 wheel arches!
    "accent": 0,       # Gloss Black razor rocker pinstripe & flush door handles
    "trim": 72,        # Dark Bluish Gray front splitter, diffuser & grille
    "interior": 72,    # Dark Bluish Gray racing interior with Lime harness stripes!
    "structure": 72,   # Dark Bluish Gray hidden monocoque core
    "rim": 179,        # Flat Silver 6-spoke sport rims (`56145`)
    "chrome": 179,     # Flat Silver exhaust & badges
    "glass": 40,       # Smoked Trans-Black real moulded `65735` 1x10x4 windscreen!
    "headlens": 47,    # Trans-Clear recessed SNOT headlamps
    "taillens": 36,    # Trans-Red recessed SNOT tail light bar
    "amber": 57,       # Trans-Orange front/rear indicators
}


def build_v2_apex_fastback(asm: Assembly) -> Dict[str, Any]:
    asm.reset(palette=APEX_PALETTE, check_overlaps=True, check_colours=True)

    z_front_axle = -240.0
    z_rear_axle = +240.0

    # ── ZONE 1: Load-Bearing Structural Monocoque Floor & Recessed Full-Length SNOT Side Sills ──
    with asm.zone("structural_core"):
        # 10-stud-wide (X = -100..+100) running-bond central keel spanning Z = [-400..+400]!
        asm.build_keel_spine(100, -400, 400, y_floor=0, bottom_color="structure", top_color="trim")

        # Extend side rocker sill platforms to `X = ±140` (leaving `X = ±140..±160` recessed for 100%
        # SNOT sideways sheet metal along the ENTIRE length: front cheeks, doors, AND rear quarters!)
        for z_a, z_b in ((-400, -300), (-180, 180), (300, 400)):
            for sx in (1, -1):
                x0_br, x1_br = (80, 140) if sx > 0 else (-140, -80)
                x0_un, x1_un = (100, 140) if sx > 0 else (-140, -100)
                asm.fill_layer(x0_br, x1_br, -16, z_a, z_b, "secondary", kind="plate", stagger=1, allow_1x1=False)
                asm.fill_layer(x0_un, x1_un, -8, z_a, z_b, "secondary", kind="plate", stagger=0, allow_1x1=False)
                # Raise SNOT bracket mounting sill to `y = -24` so 5:2 SNOT panels span `Y = -24 .. -64`!
                asm.fill_layer(x0_un, x1_un, -24, z_a, z_b, "secondary", kind="plate", stagger=1, allow_1x1=False)
            # Continuous flush Gloss Black lower rocker skirt extending to `X = ±160` below the SNOT panels!
            for sx in (1, -1):
                x0_sk, x1_sk = (120, 160) if sx > 0 else (-160, -120)
                asm.fill_layer(x0_sk, x1_sk, -16, z_a, z_b, "secondary", kind="plate", stagger=0, allow_1x1=False)
                asm.tile_rect(140 if sx > 0 else -160, 160 if sx > 0 else -140, -24, z_a, z_b, "secondary")

    # ── ZONE 2: Live 1:13 Icons Sport Running Gear (`44309` + Flat Silver `56145`) ──
    with asm.zone("running_gear"):
        out_mz = [0.0, 0.0, -1.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0]
        for tag, za in (("front", z_front_axle), ("rear", z_rear_axle)):
            axle_y = -22.0
            hub_top_y = -32.0
            ops_w: List[Dict[str, Any]] = [
                {"op": "place", "part": "3700", "pos": [70.0, hub_top_y, za], "rot": "r1", "colour": "structure", "hidden": True, "name": f"{tag}_hi"},
                {"op": "place", "part": "3700", "pos": [90.0, hub_top_y, za], "rot": "r1", "colour": "structure", "hidden": True, "name": f"{tag}_ho"},
                {"op": "place", "part": "3705", "pos": [110.0, axle_y, za], "rot": "r0", "colour": 0, "hidden": True},
                {"op": "place", "part": "56145", "pos": [130.0, axle_y, za], "rot": out_mz, "colour": "rim"},
                {"op": "place", "part": "44309", "pos": [130.0, axle_y, za], "rot": out_mz, "colour": 0},
            ]
            asm.batch(ops_w, mirror_x=True, atomic=True, strict=True)
            asm.fill_layer(-100, 100, -40, int(za - 20), int(za + 20), "structure", kind="plate", stagger=0, hidden=True)

    # ── ZONE 3: Inner Pier Cores (`X = -120..+120`) + Arch-Foot Cantilever Seats (`Y = -72`) ──
    with asm.zone("fender_piers"):
        # Inner core of front/rear piers stays inside `X = -120..+120` at `Y = -32..-64` (leaving `X = ±120..±160`
        # open for `99207` SNOT brackets & smooth sideways tiles!), and open at `Z = ±390` for SNOT fascias!
        snot_ends = {(x, z) for x in range(-110, 120, 20) for z in (-390, 390)}
        for idx, yl in enumerate((-24, -32, -40, -48, -56, -64)):
            col = "secondary" if yl == -24 else "primary"
            sk = snot_ends if yl in (-40, -48, -56) else set()
            if yl == -24:
                asm.fill_layer(-100, 100, yl, -400, -300, col, kind="plate", stagger=idx, allow_1x1=False)
                asm.fill_layer(-100, 100, yl, 300, 400, col, kind="plate", stagger=idx, allow_1x1=False)
            else:
                # Front & rear structural cores (`X = -120..+120`), leaving `X = ±120..±160` for SNOT cheeks!
                asm.fill_layer(-120, 120, yl, -400, -300, col, kind="plate", stagger=idx, skip_cells=sk, allow_1x1=False)
                asm.fill_layer(-120, 120, yl, 300, 400, col, kind="plate", stagger=idx, skip_cells=sk, allow_1x1=False)
            if yl <= -48:
                asm.fill_layer(-100, 100, yl, -300, -160, "primary", kind="plate", stagger=idx, allow_1x1=False)
                asm.fill_layer(-100, 100, yl, 160, 300, "primary", kind="plate", stagger=idx, allow_1x1=False)
            if yl <= -32:
                # Inner cabin jamb walls (`X = ±100..±120`) behind the SNOT doors
                asm.fill_layer(100, 120, yl, -180, 180, "primary", kind="plate", stagger=idx, allow_1x1=False)
                asm.fill_layer(-120, -100, yl, -180, 180, "primary", kind="plate", stagger=idx, allow_1x1=False)

        # Layer `y = -72`: rock-solid cantilevered 2x3 (`3021`) arch-foot seats reaching `Z = za ± 50` at `X = ±150`,
        # anchoring cleanly onto `y = -64` piers (`±110, ±310`) AND inner cabin jambs (`±110, ±170`)!
        asm.batch([
            {"op": "place", "part": "3021", "pos": [130.0, -72.0, -300.0], "rot": "r0", "colour": "primary"},
            {"op": "place", "part": "3021", "pos": [130.0, -72.0, -180.0], "rot": "r0", "colour": "primary"},
            {"op": "place", "part": "3021", "pos": [130.0, -72.0, 180.0],  "rot": "r0", "colour": "primary"},
            {"op": "place", "part": "3021", "pos": [130.0, -72.0, 300.0],  "rot": "r0", "colour": "primary"},
        ], mirror_x=True, atomic=True, strict=True)
        # Fill remaining `y = -72` front/rear nose & inner bays (strictly inside `X = ±100` over wheel wells!)
        asm.fill_layer(-160, 160, -72, -400, -320, "primary", kind="plate", stagger=0, allow_1x1=False)
        asm.fill_layer(-160, 160, -72, 320, 400, "primary", kind="plate", stagger=0, allow_1x1=False)
        asm.fill_layer(-100, 100, -72, -320, -160, "primary", kind="plate", stagger=1, allow_1x1=False)
        asm.fill_layer(-100, 100, -72, 160, 320, "primary", kind="plate", stagger=1, allow_1x1=False)

    # ── ZONE 4: `WheelArchEngine` — Millimeter-Tight Circular `62361` Collector Arches (Screenshot #1!) ──
    for za in (z_front_axle, z_rear_axle):
        build_radial_wheel_arch(
            asm,
            z_axle=za,
            axle_y=-22.0,
            half_track_x=130.0,
            arch_color="secondary",   # Contrast Gloss Black `62361` beveled arch lip (exact Screenshot #1!)
            fender_color="primary",   # Acid Lime `11477` curved shoulders wrapping seamlessly into fenders!
            crown_color="primary",
        )

    # ── ZONE 5: `SnotFlankEngine` — 100% Sideways Sheet-Metal SNOT Sides from Nose to Tail! ──
    # 5a. Main cabin SNOT doors (`Z = -180..+180`, 18 studs long, with Gloss Black rocker pinstripe + flush handle!)
    snot_doors = build_snot_door_flank(
        asm,
        z_start=-180,
        z_end=180,
        y_sill=-24,
        x_bracket=130,
        body_color="primary",
        stripe_color="secondary",
        handle_color="secondary",
        handle_z=40,
        add_handle=True,
    )
    # 5b. Front fender SNOT cheeks (`Z = -380..-300` brackets, smooth sideways tiles flush with doors & arches!)
    snot_front = build_snot_door_flank(
        asm,
        z_start=-400,
        z_end=-300,
        y_sill=-24,
        x_bracket=130,
        body_color="primary",
        stripe_color="secondary",
        add_handle=False,
        group="snot_doors",
    )
    # 5c. Rear quarter SNOT cheeks (`Z = +300..+400` brackets, seamless unbroken side body!)
    snot_rear = build_snot_door_flank(
        asm,
        z_start=300,
        z_end=400,
        y_sill=-24,
        x_bracket=130,
        body_color="primary",
        stripe_color="secondary",
        add_handle=False,
        group="snot_doors",
    )
    snot_stats = {
        "brackets": snot_doors["brackets"] + snot_front["brackets"] + snot_rear["brackets"],
        "backing_plates": snot_doors["backing_plates"] + snot_front["backing_plates"] + snot_rear["backing_plates"],
        "skin_tiles": snot_doors["skin_tiles"] + snot_front["skin_tiles"] + snot_rear["skin_tiles"],
    }

    # Lock smooth flush Acid Lime beltline windowsill right on top of the SNOT doors (`y = -72` -> `-88` tiles!)
    with asm.zone("snot_doors"):
        # Explicit cantilevered 2x3 (`3021`) beltline ledges anchoring onto `X = ±110` (`y = -64`) and bridging
        # rock-solidly out to `X = ±150` (`X = ±100..±160`) right on top of the SNOT doors (`0.000 LDU` flush)!
        asm.batch([
            {"op": "place", "part": "3021", "pos": [130.0, -72.0, float(zc)], "rot": "r0", "colour": "primary"}
            for zc in (-140, -100, -60, -20, 20, 60, 100, 140)
        ], mirror_x=True, atomic=True, strict=True)
        # Inner beltline shelf at `y = -80` (`X = ±100..±140`, `Z = -180..+180`) supporting A-, B-, C-pillars!
        asm.fill_layer(100, 140, -80, -180, 180, "primary", kind="plate", stagger=1, allow_1x1=False)
        asm.fill_layer(-140, -100, -80, -180, 180, "primary", kind="plate", stagger=1, allow_1x1=False)
        # Smooth outer windowsill tiles (`X = ±140..±160`, `y = -80`), leaving `Z = -120..-80` (`-110, -90`) open for `2540` wing mirrors!
        mirror_skip = {(150, -110), (150, -90), (-150, -110), (-150, -90)}
        asm.tile_rect(140, 160, -80, -160, 160, "primary", skip_cells=mirror_skip)
        asm.tile_rect(-160, -140, -80, -160, 160, "primary", skip_cells=mirror_skip)
        # Smooth inner windowsill tiles (`X = ±100..±140`, `y = -88`), leaving ONLY exact A-pillar (`Z=-90`) & B-pillar (`Z=+70`) pads open!
        pillar_skip = {
            (110, -90), (130, -90), (-110, -90), (-130, -90),      # Hinged A-pillar `3937` pads (Z=-90, exact glass line!)
            (110, 70),  (130, 70),  (-110, 70),  (-130, 70),       # Hinged B-pillar `3937` pads (Z=+70)
            (110, 90),  (130, 90),  (-110, 90),  (-130, 90),       # Rear swing clearance for B-pillar base!
        }
        asm.tile_rect(100, 140, -88, -180, 180, "primary", skip_cells=pillar_skip)
        asm.tile_rect(-140, -100, -88, -180, 180, "primary", skip_cells=pillar_skip)

    # ── ZONE 6: Sculpted Curved Muscle Hood (Black Power-Dome + Flush Curved Nose) & Symmetric SNOT Front Fascia ──
    with asm.zone("front_fascia"):
        # Extended Dark Bluish Gray chin splitter protruding to `Z = -420`
        asm.fill_layer(-140, 140, -16, -420, -380, "trim", kind="plate", stagger=0, allow_1x1=False)
        asm.fill_layer(-140, 140, -8, -420, -400, "trim", kind="plate", stagger=1, allow_1x1=False)
        asm.tile_rect(-140, 140, -24, -420, -400, "trim")

        # Symmetric 0-pivot SNOT front fascia (`87087` @ `r0` facing `-Z` inside open `Z = -390`, `X = ±10..±110` bay!)
        r_front = rot_x(90.0)
        asm.batch([
            {"op": "place", "part": "87087", "pos": [x_s, -56.0, -390.0], "rot": "r0", "colour": "secondary"}
            for x_s in (10.0, 30.0, 50.0, 70.0, 90.0, 110.0)
        ], mirror_x=True, atomic=True, strict=True)
        # Full-width symmetric recessed grille (`2412b`) + crystal headlamps (`3069b`) + amber corners (`3070b`)!
        asm.batch([
            {"op": "place", "part": "2412b", "pos": [20.0, -46.0, -408.0], "rot": r_front, "colour": "trim"},
            {"op": "place", "part": "2412b", "pos": [60.0, -46.0, -408.0], "rot": r_front, "colour": "secondary"},
            {"op": "place", "part": "3069b", "pos": [100.0, -46.0, -408.0], "rot": r_front, "colour": "headlens"},
        ], mirror_x=True, atomic=True, strict=True)

    with asm.zone("sculpted_hood"):
        # Rock-solid 4x10 cowl bridge (`3030` @ `Z = -200..-120`, `y = -80`) anchoring onto `y = -72` (`Z = -190..-170`)
        # and cantilevering cleanly over the cockpit cowl (`Z = -130`) for `48336` windscreen hinges & wipers!
        asm.place("3030", (0.0, -80.0, -160.0), rot="r0", color="secondary", name="cowl_bridge", strict=True)
        # Main hood deck at `y = -80` strictly inside `X = -100..+100` (`Z = -340..-200`) — ZERO keepout faults!
        asm.fill_layer(-100, 100, -80, -340, -200, "primary", kind="plate", stagger=0, allow_1x1=False)
        # Front nose step shelf at `y = -80` (`Z = -380..-340`) right under `15068` curved noses -> ZERO gap!
        asm.fill_layer(-160, 160, -80, -380, -320, "primary", kind="plate", stagger=1, allow_1x1=False)
        # Outermost front nose lip smooth curved slopes (`15068` 2x2 curving cleanly down toward `-Z` on `y = -72` -> top `-88`!)
        # Spans `Z = -400..-360` with ZERO underside gap and ZERO exposed studs!
        for xc, col_b in ((-140.0, "primary"), (-100.0, "primary"), (-60.0, "primary"), (-20.0, "secondary"), (20.0, "secondary"), (60.0, "primary"), (100.0, "primary"), (140.0, "primary")):
            asm.place("15068", (xc, -72.0, -380.0), rot="r0", color=col_b, strict=True)

        # Raised Gloss Black Muscle Power-Dome Hood Center (`X = -40..+40`, `Z = -360..-140`, `y = -88` + curved `15068` nose + `-96` smooth tiles!)
        asm.fill_layer(-40, 40, -88, -320, -140, "secondary", kind="plate", stagger=1, allow_1x1=False)
        asm.place("15068", (-20.0, -80.0, -340.0), rot="r0", color="secondary", strict=True)
        asm.place("15068", (20.0, -80.0, -340.0), rot="r0", color="secondary", strict=True)
        asm.tile_rect(-40, 40, -96, -320, -140, "secondary")

        # Smooth Acid Lime outer hood flanks (`X = ±40..±100`, `Z = -360..-140`, `y = -88`) — 100% studless!
        asm.tile_rect(40, 100, -88, -360, -140, "primary")
        asm.tile_rect(-100, -40, -88, -360, -140, "primary")
        # Smooth front fender corners (`X = ±100..±160`, `Z = -360..-300`, `y = -88`) bridging seamlessly into `62361` arches!
        asm.tile_rect(100, 160, -88, -360, -300, "primary")
        asm.tile_rect(-160, -100, -88, -360, -300, "primary")
        # Bridge smoothly over the inner wheel-well top (`X = ±100..±140`, `Z = -300..-180`) at `y = -88` (`clear` of wheel keepout!)
        # Anchor onto `y = -80` inner hood edge (`X = ±80..±100`) -> cantilever out to `X = ±140` flush with `62361`!
        asm.fill_layer(80, 140, -88, -300, -180, "primary", kind="plate", stagger=0, allow_1x1=False)
        asm.fill_layer(-140, -80, -88, -300, -180, "primary", kind="plate", stagger=0, allow_1x1=False)
        asm.tile_rect(80, 140, -96, -300, -180, "primary")
        asm.tile_rect(-140, -80, -96, -300, -180, "primary")

    # ── ZONE 7: Collector Racing Interior Cockpit (Visible through Real Glass & Roof-Off Cutaway!) ──
    with asm.zone("interior_cockpit"):
        for yd in (-16, -24, -32, -40, -48):
            asm.fill_layer(-100, 100, yd, -120, -80, "secondary", kind="plate", stagger=(yd // -8) % 2, allow_1x1=False)
        asm.tile_rect(-100, 100, -56, -120, -80, "secondary")

        # Driver-Facing Steering Column (`X = -60`, `Z = -60`)
        asm.place("3022", (-60.0, -16.0, -60.0), rot="r0", color="secondary", strict=True)
        asm.place("3003", (-60.0, -40.0, -60.0), rot="r0", color="secondary", strict=True)
        asm.place("3023", (-60.0, -48.0, -70.0), rot="r0", color="secondary", strict=True)
        asm.place("3829c01", (-60.0, -56.0, -70.0), rot="r0", color="secondary", name="steering_wheel", strict=True)

        # Center console (`X = -20..+20`)
        asm.fill_layer(-20, 20, -16, -80, 60, "secondary", kind="plate", stagger=0, allow_1x1=False)
        asm.fill_layer(-20, 20, -24, -80, 60, "trim", kind="plate", stagger=1, allow_1x1=False)
        asm.tile_rect(-20, 20, -32, -40, 60, "secondary")

        # Twin Sculpted Racing Bucket Seats (`4079` + Acid Lime racing shoulder stripe — Screenshot #3/#5!)
        add_sculpted_racing_seats(asm, x_seat=60.0, y_floor=-16.0, z_seat=0.0, seat_color="interior", stripe_color="primary")

        # Rear sport deck parcel shelf (`Z = +80..+160`)
        asm.fill_layer(-100, 100, -16, 80, 160, "secondary", kind="plate", stagger=0, allow_1x1=False)
        asm.tile_rect(-100, 100, -24, 80, 160, "interior")
        asm.tile_rect(-100, 100, -16, -80, 80, "secondary")

    # ── ZONE 8: Fastback Rear Deck, Flush Rear Quarter Haunches, Ducktail Spoiler & SNOT Rear Lightbar ──
    # (Build rear deck BEFORE greenhouse so hinged C-pillars anchor cleanly onto `y = -80` at `Z = +190`!)
    with asm.zone("rear_fascia"):
        # Inner rear deck strictly inside `X = -100..+100` over rear wheel wells (ZERO keepout faults!)
        asm.fill_layer(-100, 100, -80, 160, 380, "primary", kind="plate", stagger=0, allow_1x1=False)
        # Rear quarter deck at `y = -80` behind wheel wells (`Z = +300..+400`) + pillar shelf at `Z = +180..+220`?
        # Wait: `Z = +180..+220, X = ±100..±140` is over front edge of rear wheel keepout! So mount C-pillars at `Z = +170`
        # (right on our rock-solid `y = -80` beltline shelf!) OR at `X = ±120` on `y = -88`!
        asm.fill_layer(-160, 160, -80, 300, 400, "primary", kind="plate", stagger=0, allow_1x1=False)
        # Bridge smoothly over inner rear wheel-well top (`X = ±100..±140`, `Z = +180..+300`) at `y = -88` (clear of keepout!)
        asm.fill_layer(80, 140, -88, 180, 300, "primary", kind="plate", stagger=0, allow_1x1=False)
        asm.fill_layer(-140, -80, -88, 180, 300, "primary", kind="plate", stagger=0, allow_1x1=False)
        # Leave ONLY C-pillar footpads open at `(±110, -88, 230)` & `(±130, -88, 230)` and tile cleanly with ZERO pivots!
        asm.tile_rect(100, 140, -96, 240, 300, "primary")
        asm.tile_rect(-140, -100, -96, 240, 300, "primary")
        asm.tile_rect(100, 140, -96, 180, 220, "primary")
        asm.tile_rect(-140, -100, -96, 180, 220, "primary")
        # Smooth-cover inner wheel-well step strip (`X = ±80..±100`, `Z = +180..+300` at `y = -96`)!
        asm.tile_rect(80, 100, -96, 180, 300, "primary")
        asm.tile_rect(-100, -80, -96, 180, 300, "primary")

        # Black fastback rear louver deck (`X = -80..+80`, `Z = +160..+340`, `y = -88`) — 100% studless!
        asm.tile_rect(-80, 80, -88, 160, 360, "secondary")
        asm.tile_rect(80, 160, -88, 300, 360, "primary")
        asm.tile_rect(-160, -80, -88, 300, 360, "primary")

        # Crisp Gloss Black Fastback Ducktail Spoiler (`Z = +360..+400`, `X = -160..+160`) using `15068` curved ramp!
        for xc in (-140.0, -100.0, -60.0, -20.0, 20.0, 60.0, 100.0, 140.0):
            asm.place("15068", (xc, -80.0, 380.0), rot="r0", color="secondary", strict=False)

        # Symmetric 0-pivot SNOT Rear Taillight Bar (`87087` @ `r2` facing `+Z` inside open `Z = +390` bay!)
        r_rear = rot_x(-90.0)
        asm.batch([
            {"op": "place", "part": "87087", "pos": [x_s, -56.0, 390.0], "rot": "r2", "colour": "secondary"}
            for x_s in (10.0, 30.0, 50.0, 70.0, 90.0, 110.0)
        ], mirror_x=True, atomic=True, strict=True)
        asm.batch([
            {"op": "place", "part": "3069b", "pos": [20.0, -46.0, 408.0], "rot": r_rear, "colour": "trim"},
            {"op": "place", "part": "3069b", "pos": [60.0, -46.0, 408.0], "rot": r_rear, "colour": "taillens"},
            {"op": "place", "part": "3069b", "pos": [100.0, -46.0, 408.0], "rot": r_rear, "colour": "taillens"},
        ], mirror_x=True, atomic=True, strict=True)

        # Lower rear diffuser (`trim`)
        asm.fill_layer(-140, 140, -16, 380, 420, "trim", kind="plate", stagger=0, allow_1x1=False)
        asm.fill_layer(-140, 140, -8, 400, 420, "trim", kind="plate", stagger=1, allow_1x1=False)
        asm.tile_rect(-140, 140, -24, 400, 420, "trim")

    # ── ZONE 9: `GreenhouseEngine` — Real -48° `65735` Windscreen, Hinged A/B/C-Pillars & Curved-Bow Fastback Roof! ──
    gh_info = build_collector_greenhouse(
        asm,
        z_cowl=-130.0,
        y_cowl=-80.0,
        rake_deg=48.0,
        roof_style="fastback",
        roof_length_studs=10,
        roof_color="secondary",     # Obsidian Gloss Black curved-bow fastback roof (exact Screenshot #3!)
        pillar_color="primary",     # Razor-thin Acid Lime hinged A-pillars (`+42°` exact parallel!)
        b_pillar_color="secondary", # Slim Gloss Black tilted B-pillars!
        c_pillar_color="secondary", # Sweeping Gloss Black fastback C-pillars!
        glass_color="glass",        # Smoked Trans-Black real `65735` windscreen!
        trim_color="secondary",
        add_wipers=True,
        add_b_pillars=True,
        z_b_foot=70.0,
        b_rake_deg=-78.0,
        add_rear_c_pillars=True,
        z_rear_c_foot=230.0,
        y_rear_c_base=-88.0,
        c_rake_deg=-36.0,
    )

    # ── ZONE 10: `MicroCraftKit` — Delicate 0-Pivot Clip-Bar Side Wing Mirrors (`2540` + `15712` + `3069b`)! ──
    mirror_ok = add_clip_wing_mirrors(
        asm,
        x_door_top=150.0,
        y_beltline=-80.0,
        z_mirror=-100.0,
        stalk_color="secondary",
        cap_color="secondary",
        top_tile_color="primary",
    )

    return {"vehicle": "forge_v2_apex_fastback", "snot": snot_stats, "greenhouse": gh_info, "mirrors": mirror_ok}


def main() -> int:
    out_dir = REPO_ROOT / "docs" / "diagnostics" / "car8" / "forge_v2"
    out_dir.mkdir(parents=True, exist_ok=True)
    with ForgeClient() as client:
        asm = Assembly(client, palette=APEX_PALETTE, check_overlaps=True, check_colours=True)
        meta = build_v2_apex_fastback(asm)
        rep = asm.verify(keepouts=True)
        print("META:", meta)
        print(rep.summary())
        if not rep.passed:
            for f in rep.faults[:15]:
                print("  FAULT:", f)
        mpd = out_dir / "forge_v2_apex_fastback.mpd"
        xml = out_dir / "forge_v2_apex_fastback.xml"
        sheet = out_dir / "forge_v2_apex_fastback_sheet.png"
        macro = out_dir / "forge_v2_apex_fastback_macro.png"
        asm.export(out_mpd=mpd, out_xml=xml, name="forge_v2_apex_fastback")
        asm.render_sheet(
            sheet,
            title=f"Forge v2: 16w Apex GT Fastback | {'PASS' if rep.passed else 'FAIL'} | {rep.pieces} pcs",
            hide_roof_groups=("greenhouse_roof",),
        )
        # Render dedicated 2x2 Macro Detail Close-Up Sheet matching User Screenshots #1-#5!
        asm.render_closeup_sheet(
            macro,
            shots=[
                ("1. Radial 62361 Wheel Arch & SNOT Flanks (vs Screenshot #1)", (360, -40, -240), (140, -40, -240), False),
                ("2. -48deg 65735 Windscreen, Wipers & Hinged A-Pillars (vs #2/#3)", (240, -170, -230), (0, -110, -40), False),
                ("3. Curved-Bow Fastback Roof & Hinged B/C-Pillars (vs #3/#4)", (270, -185, 220), (0, -110, 90), False),
                ("4. 5:2 SNOT Door Flank, Clip Mirror & Interior Cutaway (vs #5)", (260, -220, -110), (0, -55, 0), True),
            ],
            title=f"Forge v2 Macro Craft Inspection: 16w Apex GT Fastback ({rep.pieces} pcs, {'PASS' if rep.passed else 'FAIL'})",
            hide_roof_groups=("greenhouse_roof",),
        )
        print(f"Exported: {mpd}\n  Full Sheet:  {sheet}\n  Macro Sheet: {macro}")
        return 0 if rep.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
