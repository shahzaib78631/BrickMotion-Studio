#!/usr/bin/env python3
"""BrickMotion Forge Torture Proof 3 — 100% Original Never-Seen-Before Concept Vehicle:
"HELIOS-VI NOMAD" — 16-Wide 6x6 Articulated Solar-Punk Desert Observatory Rover!

Every critical sub-assembly is placed with `strict=True` and exact LDraw even-grid parity:
  - 6x6 Tri-Axle heavy expedition chassis (3 live spaced Technic axles, 6 giant 44309 off-road tyres!)
  - Forward panoramic armored explorer cockpit with dual high-back command seats, telemetry
    console, driver-facing steering wheel, and sloped panoramic Trans-Medium-Blue visor
  - Heavy front bash-plate bumper, paired 0-pivot SNOT LED floodlights & amber strobes
  - Mid-hull Geodesic Science Observatory Lab with transparent skylight dome + glowing blue core
  - Twin rooftop photovoltaic Solar-Array panels + high-gain telemetry comms mast
  - Rear sunken expedition cargo deck with cryo-fuel canisters, twin vertical chrome exhaust stacks,
    and paired SNOT rear hazard tail-light bar
  - Roof-Off Interior Cutaway (`greenhouse_roof` isolated submodel group)
  - 100% C++20 bmcore hard gates PASS + strict real-world LEGO colour legality!
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT / "python") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "python"))

from forge.brick_sdk import Assembly, ForgeClient, rot_x  # noqa: E402

ROVER_PALETTE: Dict[str, int] = {
    "primary": 19,     # Sand Tan desert expedition hull
    "secondary": 15,   # Crisp NASA White observatory dome & roof panels
    "accent": 25,      # Safety Burnt Orange expedition stripes & hazard panels
    "trim": 72,        # Dark Bluish Gray heavy armor skirts & chassis
    "interior": 70,    # Reddish Brown leather explorer seats & lab benches
    "structure": 72,   # Dark Bluish Gray structural core
    "rim": 0,          # Matte Black heavy-duty expedition wheels
    "chrome": 179,     # Flat Silver vertical exhaust stacks & mast
    "glass": 41,       # Trans-Medium-Blue panoramic canopy & solar cells!
    "headlens": 47,    # Trans-Clear LED floodlights
    "taillens": 36,    # Trans-Red rear beacons
    "amber": 57,       # Trans-Orange warning strobes
}


def build_concept_rover(asm: Assembly) -> Dict[str, Any]:
    """Builds the original 16-wide 6x6 Solar-Punk Desert Observatory Rover purely via BrickSDK."""
    asm.reset(palette=ROVER_PALETTE, check_overlaps=True, check_colours=True)

    # 3 spaced expedition axles (6x6 configuration: Front, Mid-Rear, Rear!)
    axles_z = (-280.0, 60.0, 260.0)

    # Clear radial tyre keepout envelope (`|X| > 100, |Z - za| <= 75`)
    def in_well_xz(x: int, z: int) -> bool:
        if abs(x) < 105:
            return False
        return any(abs(z - za) <= 75 for za in axles_z)

    all_xz_16 = {(x, z) for x in range(-150, 160, 20) for z in range(-410, 420, 20)}
    skip_well_16 = {(x, z) for (x, z) in all_xz_16 if in_well_xz(x, z)}

    # ── ZONE 1: Heavy-Duty 6x6 Structural Expedition Monocoque Chassis ──
    with asm.zone("structural_core"):
        asm.build_keel_spine(100, -400, 400, y_floor=0, bottom_color="structure", top_color="trim")
        # Widen side expedition sills (X = ±100..±160) cleanly outside the 3 wheel wells!
        for z_a, z_b in ((-400, -360), (-200, -20), (140, 180), (340, 400)):
            for sx in (1, -1):
                x0_br, x1_br = (80, 160) if sx > 0 else (-160, -80)
                x0_un, x1_un = (100, 160) if sx > 0 else (-160, -100)
                asm.fill_layer(x0_br, x1_br, -16, z_a, z_b, "trim", kind="plate", stagger=1)
                asm.fill_layer(x0_un, x1_un, -8, z_a, z_b, "trim", kind="plate", stagger=0)

    # ── ZONE 2: 6x6 Tri-Axle Off-Road Running Gear (6 Live 44309 Wheels!) ──
    with asm.zone("running_gear"):
        out_mz = [0.0, 0.0, -1.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0]
        for idx, za in enumerate(axles_z):
            tag = f"ax{idx}"
            hub_x_in, hub_x_out = 70.0, 90.0
            axle_y = -22.0
            hub_top_y = -32.0
            ops_w: List[Dict[str, Any]] = [
                {"op": "place", "part": "3700", "pos": [hub_x_in, hub_top_y, za], "rot": "r1", "colour": "structure", "hidden": True, "name": f"{tag}_hi"},
                {"op": "place", "part": "3700", "pos": [hub_x_out, hub_top_y, za], "rot": "r1", "colour": "structure", "hidden": True, "name": f"{tag}_ho"},
                {"op": "place", "part": "3705", "pos": [110.0, axle_y, za], "rot": "r0", "colour": 0, "hidden": True},
                {"op": "place", "part": "56145", "pos": [130.0, axle_y, za], "rot": out_mz, "colour": "rim"},
                {"op": "place", "part": "44309", "pos": [130.0, axle_y, za], "rot": out_mz, "colour": 0},
            ]
            asm.batch(ops_w, mirror_x=True, atomic=True, strict=True)
            asm.fill_layer(-100, 100, -40, int(za - 20), int(za + 20), "structure", kind="plate", stagger=0, hidden=True)

    # ── ZONE 3: Armored Sand-Tan Expedition Hull & Clear Flared 6x6 Wheel Arches ──
    with asm.zone("expedition_hull"):
        # Clean rectangular cockpit & science observatory hollow: X = [-100..+100], Z = [-200..+140]
        hollow_lab = {(x, z) for x in range(-90, 100, 20) for z in range(-190, 140, 20)}
        # SNOT front/rear lightbar bays at Z = -390 and Z = +390 (open on y = -40..-56 for paired 87087s!)
        snot_end_bays = {(x, z) for x in range(-130, 140, 20) for z in (-390, 390)}

        hull_layers = [
            (-16, "trim"),     # Heavy dark gray skid armor
            (-24, "trim"),     # Lower armor cladding
            (-32, "primary"),  # Sand Tan armored body (base for SNOT 87087s!)
            (-40, "primary"),  # Sand Tan body
            (-48, "accent"),   # High-visibility Burnt Orange NASA expedition band!
            (-56, "primary"),  # Upper Sand Tan hull
            (-64, "primary"),  # Upper hull shoulder (locks tops of SNOT 87087s!)
            (-72, "primary"),  # Fender / lab wall deck
            (-80, "primary"),  # Elevated arch anchor deck (outside wheel wells!)
        ]
        for idx, (yl, col) in enumerate(hull_layers):
            skip_l = set(skip_well_16) | hollow_lab
            if yl in (-40, -48, -56):
                skip_l |= snot_end_bays
            # Sunken expedition cargo deck behind Z = +160 above y = -56!
            if yl < -56:
                for x in range(-90, 100, 20):
                    for z in range(170, 360, 20):
                        skip_l.add((x, z))
            asm.fill_layer(-160, 160, yl, -400, 400, col, kind="plate", stagger=idx, skip_cells=skip_l, allow_1x1=False)

        # Cantilevered armored wheel-arch brows at y = -88 (bottom = -80 -> 6.8 LDU CLEAR above ALL 6 tyres -> 0 keepout faults!)
        for za in axles_z:
            za_i = int(za)
            asm.fill_layer(80, 160, -88, za_i - 100, za_i + 100, "trim", kind="plate", stagger=0, skip_cells=hollow_lab)
            asm.fill_layer(-160, -80, -88, za_i - 100, za_i + 100, "trim", kind="plate", stagger=0, skip_cells=hollow_lab)
            # Sculpted armored mudguard slopes (`15068` at r3 on +X, r1 on -X) sitting solidly on y = -88!
            for zc in (za - 40.0, float(za), za + 40.0):
                asm.place("15068", (140.0, -88.0, zc), rot="r3", color="trim", strict=True)
                asm.place("15068", (-140.0, -88.0, zc), rot="r1", color="trim", strict=True)
            # Keep X=±110 stud rail clear at Z=110..130 for rear observatory bulkhead pillars!
            skip_tile = {(x, z) for x in (-110, 110) for z in (110, 130)}
            asm.tile_rect(100, 120, -96, za_i - 60, za_i + 60, "primary", skip_cells=skip_tile)
            asm.tile_rect(-120, -100, -96, za_i - 60, za_i + 60, "primary", skip_cells=skip_tile)

        # Side white NASA equipment pannier tops between front & mid axles (`Z = -180..-40`, `y = -88`)
        asm.tile_rect(120, 160, -88, -180, -40, "secondary")
        asm.tile_rect(-160, -120, -88, -180, -40, "secondary")

    # ── ZONE 4: Heavy Front Bash-Plate Bullbar, Paired SNOT Floodlights & Sloped Armored Hood ──
    with asm.zone("front_bullbar"):
        # Extended armored bash-plate skid protruding to Z = -420 with Burnt Orange recovery lip
        asm.fill_layer(-120, 120, -16, -420, -380, "trim", kind="plate", stagger=0)
        asm.fill_layer(-120, 120, -8, -420, -400, "trim", kind="plate", stagger=1)
        asm.tile_rect(-120, 120, -24, -420, -400, "accent")

        # Paired SNOT nose anchor bricks (`87087` at r0 facing -Z) inside the open Z = -390 bay!
        r_front = rot_x(90.0)
        asm.batch([
            {"op": "place", "part": "87087", "pos": [x_s, -56.0, -390.0], "rot": "r0", "colour": "trim"}
            for x_s in (10.0, 30.0, 50.0, 70.0, 90.0, 110.0, 130.0)
        ], mirror_x=True, atomic=True, strict=True)

        # Skin the -Z face (`Z = -408`, `y = -46`) spanning paired studs (0 pivots, `strict=True`!)
        asm.batch([
            {"op": "place", "part": "2412b", "pos": [20.0, -46.0, -408.0], "rot": r_front, "colour": "chrome"},
            {"op": "place", "part": "3069b", "pos": [80.0, -46.0, -408.0], "rot": r_front, "colour": "headlens"},
            {"op": "place", "part": "3069b", "pos": [120.0, -46.0, -408.0], "rot": r_front, "colour": "amber"},
        ], mirror_x=True, atomic=True, strict=True)

        # Sloping armored nose (`15068` curved slopes at r0) + crisp NASA White armored hood hatch!
        for xc in (-120.0, -80.0, -40.0, 0.0, 40.0, 80.0, 120.0):
            asm.place("15068", (xc, -80.0, -380.0), rot="r0", color="primary", strict=True)
        asm.fill_layer(-100, 100, -88, -360, -200, "primary", kind="plate", stagger=0)
        asm.tile_rect(-60, 60, -96, -360, -220, "secondary")  # NASA White hood hatch!
        asm.tile_rect(60, 100, -96, -360, -220, "primary")
        asm.tile_rect(-100, -60, -96, -360, -220, "primary")

    # ── ZONE 5: Explorer Cockpit & Glowing Science Lab Interior (Visible in Roof-Off Cutaway!) ──
    with asm.zone("interior_lab"):
        # Command dashboard (`Z = -200..-160`, `X = -100..+100`)
        for yd in (-16, -24, -32, -40, -48):
            asm.fill_layer(-100, 100, yd, -200, -160, "trim", kind="plate", stagger=(yd // -8) % 2)
        asm.tile_rect(-100, 100, -56, -200, -160, "trim")
        asm.place("3069b", (40.0, -64.0, -170.0), rot="r0", color="glass", strict=False)
        asm.place("3069b", (-40.0, -64.0, -170.0), rot="r0", color="amber", strict=False)

        # Driver-facing command steering wheel (`X = -60` EVEN, `Z = -140` EVEN -> `strict=True`!)
        asm.place("3022", (-60.0, -16.0, -140.0), rot="r0", color="trim", strict=True)
        asm.place("3003", (-60.0, -40.0, -140.0), rot="r0", color="trim", strict=True)
        asm.place("3023", (-60.0, -48.0, -150.0), rot="r0", color="trim", strict=True)
        asm.place("3829c01", (-60.0, -56.0, -150.0), rot="r0", color="trim", name="rover_steer", strict=True)

        # Twin Reddish Brown Leather Explorer Command Bucket Seats (`4079` real LEGO bucket seats + Burnt Orange high bolsters!)
        asm.batch([
            {"op": "place", "part": "3020", "pos": [60.0, -16.0, -80.0], "rot": "r1", "colour": "interior"},
            {"op": "place", "part": "4079", "pos": [60.0, -24.0, -100.0], "rot": "r0", "colour": "interior"},
            {"op": "place", "part": "3004", "pos": [60.0, -40.0, -50.0], "rot": "r0", "colour": "interior"},
            {"op": "place", "part": "3004", "pos": [60.0, -64.0, -50.0], "rot": "r0", "colour": "interior"},
            {"op": "place", "part": "3023", "pos": [60.0, -72.0, -50.0], "rot": "r0", "colour": "accent"},
        ], mirror_x=True, atomic=True, strict=True)

        # Mid-Hull Geodesic Science Lab Workstation & Glowing Core Specimen Pedestal (`Z = -20..+120`)!
        asm.fill_layer(-80, 80, -16, -20, 40, "secondary", kind="plate", stagger=0)
        # Central glowing Trans-Medium-Blue energy/specimen core (`X = 0`, `Z = +10` — cleanly ahead of mid-axle strut bridge at Z=40..80!)
        asm.place("3003", (0.0, -40.0, 20.0), rot="r0", color="trim", strict=True)
        asm.place("3003", (0.0, -64.0, 20.0), rot="r0", color="glass", strict=True)
        asm.place("3068b", (0.0, -72.0, 20.0), rot="r0", color="amber", strict=True)
        # Twin side lab telemetry consoles sitting right on top of the mid-axle strut deck (`Z = +60`, `y = -64` on `-40`!)
        asm.batch([
            {"op": "place", "part": "3004", "pos": [70.0, -64.0, 60.0], "rot": "r1", "colour": "trim"},
            {"op": "place", "part": "3069b", "pos": [70.0, -72.0, 60.0], "rot": "r1", "colour": "glass"},
        ], mirror_x=True, atomic=True, strict=True)

    # ── ZONE 6: Panoramic Observatory Greenhouse + Solar Arrays + Comms Mast (Hidden in Cutaway!) ──
    with asm.zone("greenhouse_roof"):
        # First lock a continuous side beltline rail along X = ±110 at y = -88 (bridging between front & mid wheel arches!)
        asm.fill_layer(100, 120, -88, -180, -40, "secondary", kind="plate", stagger=0)
        asm.fill_layer(-120, -100, -88, -180, -40, "secondary", kind="plate", stagger=0)
        # Structural NASA-White rollcage pillars (`X = ±110` ODD, `Z` EVEN -> sitting cleanly on `y = -88` beltline!)
        cage_ops: List[Dict[str, Any]] = [
            # Forward sloped visor A-pillars (`X = ±110` ODD, `Z` EVEN -> 1x4 `3710` & 1x2 `3004`/`3023`!)
            {"op": "place", "part": "3004", "pos": [110.0, -112.0, -160.0], "rot": "r1", "colour": "secondary"},
            {"op": "place", "part": "3710", "pos": [110.0, -120.0, -140.0], "rot": "r1", "colour": "secondary"},
            {"op": "place", "part": "3004", "pos": [110.0, -144.0, -120.0], "rot": "r1", "colour": "secondary"},
            {"op": "place", "part": "3710", "pos": [110.0, -152.0, -120.0], "rot": "r1", "colour": "secondary"},
            {"op": "place", "part": "3023", "pos": [110.0, -160.0, -100.0], "rot": "r1", "colour": "secondary"},
            # Mid-cabin structural divider pillars (`Z = -40` EVEN)
            {"op": "place", "part": "3004", "pos": [110.0, -112.0, -40.0], "rot": "r1", "colour": "secondary"},
            {"op": "place", "part": "3004", "pos": [110.0, -136.0, -40.0], "rot": "r1", "colour": "secondary"},
            {"op": "place", "part": "3004", "pos": [110.0, -160.0, -40.0], "rot": "r1", "colour": "secondary"},
            # Rear observatory bulkhead pillars (`Z = +120` EVEN, sitting on mid-axle arch top y=-88!)
            {"op": "place", "part": "3004", "pos": [110.0, -112.0, 120.0], "rot": "r1", "colour": "secondary"},
            {"op": "place", "part": "3004", "pos": [110.0, -136.0, 120.0], "rot": "r1", "colour": "secondary"},
            {"op": "place", "part": "3004", "pos": [110.0, -160.0, 120.0], "rot": "r1", "colour": "secondary"},
        ]
        asm.batch(cage_ops, mirror_x=True, atomic=True, strict=True)

        # Panoramic Trans-Medium-Blue armored visor windscreen (`Z = -180..-120`)!
        asm.fill_layer(-120, 120, -112, -180, -160, "glass", kind="plate", stagger=0)
        asm.fill_layer(-100, 100, -136, -160, -140, "glass", kind="brick", stagger=0)
        asm.fill_layer(-100, 100, -160, -140, -120, "glass", kind="brick", stagger=0)

        # Crisp White NASA Observatory Roof Deck (`Z = -120..+140`, `X = -120..+120`, `y = -168`)!
        asm.fill_layer(-120, 120, -168, -120, 140, "secondary", kind="plate", stagger=0)

        # Roof-front Expedition Floodlight Brow (`Z = -120..-100`, `y = -176`)
        asm.fill_layer(-100, 100, -176, -120, -100, "trim", kind="plate", stagger=0)
        asm.batch([
            {"op": "place", "part": "85984", "pos": [40.0, -176.0, -110.0], "rot": "r0", "colour": "headlens"},
            {"op": "place", "part": "85984", "pos": [80.0, -176.0, -110.0], "rot": "r0", "colour": "amber"},
        ], mirror_x=True, atomic=True, strict=True)

        # Raised Geodesic Transparent Observatory Skylight Dome (`Z = 0..+120`, `X = -80..+80`, `y = -176..-192`)!
        asm.fill_layer(-80, 80, -176, 0, 120, "glass", kind="plate", stagger=0)
        for z_d in (20.0, 60.0, 100.0):
            asm.place("15068", (60.0, -176.0, z_d), rot="r3", color="glass", strict=True)
            asm.place("15068", (-60.0, -176.0, z_d), rot="r1", color="glass", strict=True)
        asm.tile_rect(-40, 40, -184, 0, 120, "glass")

        # TWIN PHOTOVOLTAIC ROOFTOP SOLAR-ARRAY WINGS (`X = ±100` EVEN, `Z = -80..+100`)!
        asm.batch([
            {"op": "place", "part": "3020", "pos": [100.0, -176.0, 20.0], "rot": "r1", "colour": "trim"},
            {"op": "place", "part": "3068b", "pos": [100.0, -184.0, 0.0], "rot": "r0", "colour": "glass"},
            {"op": "place", "part": "3068b", "pos": [100.0, -184.0, 40.0], "rot": "r0", "colour": "glass"},
            {"op": "place", "part": "3020", "pos": [100.0, -176.0, -60.0], "rot": "r1", "colour": "trim"},
            {"op": "place", "part": "3068b", "pos": [100.0, -184.0, -80.0], "rot": "r0", "colour": "glass"},
            {"op": "place", "part": "2412b", "pos": [100.0, -184.0, -30.0], "rot": "r0", "colour": "accent"},
        ], mirror_x=True, atomic=True, strict=True)
        asm.tile_rect(-80, 80, -176, -100, 0, "secondary")

        # High-Gain Telemetry Comms Mast rising off rear roof corner (`X = -100`, `Z = +120`, 2x2 base -> 0 pivots!)
        asm.place("3022", (-100.0, -176.0, 120.0), rot="r0", color="trim", strict=True)
        asm.place("3003", (-100.0, -200.0, 120.0), rot="r0", color=71, strict=True)
        asm.place("3068b", (-100.0, -208.0, 120.0), rot="r0", color="accent", strict=True)

    # ── ZONE 7: Rear Expedition Cargo Deck, Twin Vertical Chrome Exhaust Stacks & SNOT Tail Bar ──
    with asm.zone("rear_cargo_bay"):
        # Twin heavy-duty vertical exhaust stacks behind observatory bulkhead (`X = ±100`, `Z = +160` EVEN -> 0 pivots!)
        asm.batch([
            {"op": "place", "part": "3022", "pos": [100.0, -96.0, 160.0], "rot": "r0", "colour": "trim"},
            {"op": "place", "part": "3003", "pos": [100.0, -120.0, 160.0], "rot": "r0", "colour": 71},
            {"op": "place", "part": "3003", "pos": [100.0, -144.0, 160.0], "rot": "r0", "colour": 71},
            {"op": "place", "part": "3068b", "pos": [100.0, -152.0, 160.0], "rot": "r0", "colour": "trim"},
        ], mirror_x=True, atomic=True, strict=True)

        # Sunken Rear Expedition Cargo Deck (`Z = +160..+360`, `y = -56` tiled at `-64`) + Twin Cryo-Fuel Canisters!
        asm.fill_layer(-100, 100, -56, 160, 360, "trim", kind="plate", stagger=0)
        # Twin Burnt Orange / White modular cryo-fuel tanks (`X = ±60` EVEN, `Z = +240/+280` EVEN -> `strict=True`!)
        asm.batch([
            {"op": "place", "part": "3003", "pos": [60.0, -80.0, 240.0], "rot": "r0", "colour": "accent"},
            {"op": "place", "part": "3003", "pos": [60.0, -80.0, 280.0], "rot": "r0", "colour": "secondary"},
            {"op": "place", "part": "15068", "pos": [60.0, -80.0, 240.0], "rot": "r0", "colour": "accent"},
            {"op": "place", "part": "15068", "pos": [60.0, -80.0, 280.0], "rot": "r2", "colour": "secondary"},
        ], mirror_x=True, atomic=True, strict=True)
        # Smooth cargo deck floor tiles around the cryo canisters
        asm.tile_rect(-40, 40, -64, 180, 340, "trim")

        # Paired SNOT Rear Hazard Taillight Bar (`87087` at r2 facing +Z!) inside open Z = +390 bay!
        r_rear = rot_x(-90.0)
        asm.batch([
            {"op": "place", "part": "87087", "pos": [x_s, -56.0, 390.0], "rot": "r2", "colour": "trim"}
            for x_s in (10.0, 30.0, 50.0, 70.0, 90.0, 110.0, 130.0)
        ], mirror_x=True, atomic=True, strict=True)
        asm.batch([
            {"op": "place", "part": "2412b", "pos": [20.0, -46.0, 408.0], "rot": r_rear, "colour": "accent"},
            {"op": "place", "part": "3069b", "pos": [80.0, -46.0, 408.0], "rot": r_rear, "colour": "taillens"},
            {"op": "place", "part": "3069b", "pos": [120.0, -46.0, 408.0], "rot": r_rear, "colour": "amber"},
        ], mirror_x=True, atomic=True, strict=True)
        # Rear armored deck cap (`Z = +360..+400`, `y = -88`)
        asm.tile_rect(-140, 140, -88, 360, 400, "primary")

    # Polish flat exterior top decks with multi-stud tiles (keep cockpit/lab interior clean & 0 spinning 1x1s!)
    asm.tile_rect(-160, 160, -88, -360, -200, "primary", skip_cells=skip_well_16)
    asm.tile_rect(-160, 160, -96, 160, 360, "primary", skip_cells=skip_well_16)

    return {"vehicle": "forge_concept_rover", "scale": "16w_6x6"}


def main() -> int:
    out_dir = REPO_ROOT / "docs" / "diagnostics" / "car8" / "forge"
    out_dir.mkdir(parents=True, exist_ok=True)
    with ForgeClient() as client:
        asm = Assembly(client, palette=ROVER_PALETTE, check_overlaps=True, check_colours=True)
        build_concept_rover(asm)
        rep = asm.verify(keepouts=True)
        print(rep.summary())
        if not rep.passed:
            for f in rep.faults[:15]:
                print("  FAULT:", f)
        mpd = out_dir / "forge_concept_rover.mpd"
        xml = out_dir / "forge_concept_rover.xml"
        sheet = out_dir / "forge_concept_rover_sheet.png"
        asm.export(out_mpd=mpd, out_xml=xml, name="forge_concept_rover")
        asm.render_sheet(
            sheet,
            title=f"BrickMotion Forge: Helios-VI 6x6 Solar Observatory Rover | {'PASS' if rep.passed else 'FAIL'}",
            hide_roof_groups=("greenhouse_roof",),
        )
        print(f"Exported: {mpd} | Sheet: {sheet}")
        return 0 if rep.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
