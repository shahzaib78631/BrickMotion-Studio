#!/usr/bin/env python3
"""BrickMotion Forge v3 Flagship #2 — 16-Wide Original Mid-Engine Exotic Supercar ("SOLARIS V10").

Motorsport Red (4) + Obsidian Gloss Black (0) Canopy / Deep Side Air Intakes / Diffuser / Active Wing
+ Racing Yellow (14) Accents + Flat Silver (179) Sport Rims + Visible Sculpted Twin-Turbo V10 Engine Bay!
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT / "python") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "python"))

from forge.brick_sdk import Assembly, ForgeClient  # noqa: E402
from forge.craft_engines import add_clip_wing_mirrors  # noqa: E402
from forge.subassembly import (  # noqa: E402
    SubAssembly,
    build_collector_chassis_and_wheels,
    build_collector_interior_and_engine,
    build_enclosed_fender_arch,
    build_panoramic_greenhouse_12w,
    build_recessed_front_fascia,
    build_recessed_rear_fascia_and_wing,
    build_tall_snot_flank,
)

SOLARIS_PALETTE: Dict[str, int] = {
    "primary": 4,      # Classic Exotic Motorsport Red (100% real-world LEGO legal!)
    "secondary": 0,    # Gloss Black teardrop canopy, side intakes, splitter, diffuser & active wing
    "accent": 14,      # Racing Yellow harness stripes, V10 valve covers & aero accents
    "trim": 72,        # Dark Bluish Gray carbon grilles, intake louvers & engine block
    "interior": 0,     # Obsidian Black racing cockpit with Yellow contrast stripes
    "structure": 71,   # Light Bluish Gray hidden monocoque spine
    "rim": 179,        # Flat Silver 6-spoke exotic sport rims (`56145`)
    "chrome": 179,     # Flat Silver quad exhausts & V10 intake velocity stacks
    "glass": 40,       # Smoked Trans-Black 12w curved panoramic `6267` windscreen
    "headlens": 47,    # Trans-Clear razor exotic DRL headlights
    "taillens": 36,    # Trans-Red full-width exotic LED taillight bar
    "amber": 57,       # Trans-Orange corner turn lenses
}


def build_v3_mid_supercar(asm: Assembly, *, use_sdf_polish: bool = True) -> Dict[str, Any]:
    asm.reset(palette=SOLARIS_PALETTE, check_overlaps=True, check_colours=True)

    # Lock Stage-0 continuous CarSdf ("mid_supercar_16w") with stud-aligned axles (`±240`)
    sdf_info = asm.car_sdf_set(
        "mid_supercar_16w",
        z_front=-380.0,
        z_rear=380.0,
        z_front_axle=-240.0,
        z_rear_axle=240.0,
    )

    z_front = -380
    z_rear = 380
    z_fa = -240
    z_ra = 240

    # ── SUBASSEMBLY 1 & 2: Monocoque Chassis, Carbon Side Skirts & Exotic Sport Wheels ──
    bays = build_collector_chassis_and_wheels(
        asm,
        z_front=z_front,
        z_rear=z_rear,
        z_front_axle=z_fa,
        z_rear_axle=z_ra,
        axle_y=-22.0,
        half_track_x=130.0,
        bbs_wheels=False,
        skirt_color="secondary",
        splitter_color="secondary",
        caliper_color="accent",
    )

    # ── SUBASSEMBLY 3: Interlocked Inner Piers (up to -64 first so `3020` arch seats lock cleanly with 0 pivots!) ──
    with asm.zone("fender_piers"):
        # Low front exotic nose pier (`Z = -340..-300`, up to `-64`)
        for idx, yl in enumerate(range(-24, -72, -8)):
            asm.fill_layer(-120, 120, yl, -340, -300, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)
        # Front wheel-well spine (`Z = -300..-180`, up to `-64`) & cab-forward firewall (`Z = -180..-140`, grounded on `-8`!)
        for idx, yl in enumerate(range(-48, -72, -8)):
            asm.fill_layer(-100, 100, yl, -300, -180, "structure", kind="plate", stagger=idx % 2, hidden=True, allow_1x1=False)
        for idx, yl in enumerate(range(-16, -72, -8)):
            asm.fill_layer(-100, 100, yl, -180, -140, "structure", kind="plate", stagger=idx % 2, hidden=True, allow_1x1=False)

        # Mid door inner jamb walls (`X = ±100..±120`, `Z = -180..+40`, up to `-56`) + stepped-in intake wall (`X = ±80..±100`, `Z = +40..+180`)
        for idx, yl in enumerate(range(-32, -64, -8)):
            for sx in (1, -1):
                asm.fill_layer(100 if sx > 0 else -120, 120 if sx > 0 else -100, yl, -180, 60, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)
                asm.fill_layer(80 if sx > 0 else -100, 100 if sx > 0 else -80, yl, 40, 180, "secondary", kind="plate", stagger=idx % 2, allow_1x1=False)
                asm.fill_layer(100 if sx > 0 else -120, 120 if sx > 0 else -100, yl, 160, 180, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)
        for sx in (1, -1):
            asm.fill_layer(100 if sx > 0 else -120, 120 if sx > 0 else -100, -64, -180, -160, "primary", kind="plate", stagger=0, allow_1x1=False)
            asm.fill_layer(80 if sx > 0 else -120, 120 if sx > 0 else -80, -64, 160, 180, "primary", kind="plate", stagger=0, allow_1x1=False)

        # Rear structural pier core (`Z = +300..+340`, up to `-64`) + inner rear haunch walls (leaving center OPEN for V10 bay!)
        for idx, yl in enumerate(range(-24, -72, -8)):
            asm.fill_layer(-120, 120, yl, 300, 340, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)
        for idx, yl in enumerate(range(-48, -72, -8)):
            for sx in (1, -1):
                asm.fill_layer(80 if sx > 0 else -100, 100 if sx > 0 else -80, yl, 180, 300, "structure", kind="plate", stagger=idx % 2, hidden=True, allow_1x1=False)

    # ── SUBASSEMBLY 4 & 5: ZERO-Frog-Eye, ZERO-Keepout, ZERO-Pivot Flush Enclosed Exotic Fenders ──
    build_enclosed_fender_arch(
        asm,
        z_axle=z_fa,
        axle_y=-22.0,
        half_track_x=130.0,
        crown_y=-104,
        arch_color="primary",
        fender_color="primary",
        inner_color="primary",
        group="front_fender_arches",
    )
    build_enclosed_fender_arch(
        asm,
        z_axle=z_ra,
        axle_y=-22.0,
        half_track_x=130.0,
        crown_y=-112,
        arch_color="primary",
        fender_color="primary",
        inner_color="primary",
        group="rear_quarter_arches",
    )

    # Raise inner front/rear spines & firewall ABOVE `-72` (locking `3020` arch seats from above too -> 0 pivots!)
    with asm.zone("fender_piers"):
        asm.fill_layer(-80, 80, -72, -300, -180, "structure", kind="plate", stagger=0, hidden=True, allow_1x1=False)
        asm.fill_layer(-100, 100, -80, -280, -180, "primary", kind="plate", stagger=1, allow_1x1=False)
        for idx, yl in enumerate(range(-72, -96, -8)):
            asm.fill_layer(-100, 100, yl, -180, -140, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)
        for idx, yl in enumerate(range(-80, -112, -8)):
            for sx in (1, -1):
                asm.fill_layer(80 if sx > 0 else -100, 100 if sx > 0 else -80, yl, 180, 300, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)

    # ── SUBASSEMBLY 6 & 7: FULL-HEIGHT 2-TIER SNOT DOORS + DEEP MID-ENGINE SIDE AIR INTAKE COVES! ──
    build_tall_snot_flank(
        asm,
        z_start=bays["m_bay_start"],
        z_end=bays["m_bay_end"],
        y_sill=-24,
        x_bracket=130,
        body_color="primary",
        lower_accent="secondary",
        add_handle=False,
        recess_intake=(40, 160),
        intake_color="secondary",
        group="snot_doors_intakes",
    )
    # Tier-2 cantilevered SNOT shelf at `y = -64` + upper jamb walls (keeping `X = ±100..±120` clear at `-140..-60` for `6267`!)
    with asm.zone("fender_piers"):
        for sx in (1, -1):
            asm.fill_layer(100 if sx > 0 else -140, 140 if sx > 0 else -100, -64, -160, 40, "structure", kind="plate", stagger=1, hidden=True, allow_1x1=False)
            asm.fill_layer(80 if sx > 0 else -120, 120 if sx > 0 else -80, -64, 40, 160, "secondary", kind="plate", stagger=1, allow_1x1=False)
        for idx, yl in enumerate(range(-72, -96, -8)):
            for sx in (1, -1):
                asm.fill_layer(100 if sx > 0 else -120, 120 if sx > 0 else -100, yl, -160, -140, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)
                asm.fill_layer(100 if sx > 0 else -120, 120 if sx > 0 else -100, yl, -60, 40, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)
                asm.fill_layer(80 if sx > 0 else -100, 100 if sx > 0 else -80, yl, 40, 180, "secondary", kind="plate", stagger=idx % 2, allow_1x1=False)
        for idx, yl in enumerate(range(-80, -104, -8)):
            asm.fill_layer(-120, 120, yl, 300, 340, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)

    # Tier 2 upper SNOT doors (`y = -64..-104`, `-160..+160`) with deep dark intake cove `+40..+160`!
    build_tall_snot_flank(
        asm,
        z_start=-160,
        z_end=160,
        y_sill=-64,
        x_bracket=130,
        body_color="primary",
        handle_color="secondary",
        add_handle=True,
        handle_z=-20,
        recess_intake=(40, 160),
        intake_color="secondary",
        group="snot_doors_intakes",
    )
    # Front exotic nose cheeks & rear quarter cheeks
    build_tall_snot_flank(
        asm, z_start=-340, z_end=bays["f_bay_end"], y_sill=-24, x_bracket=130,
        body_color="primary", lower_accent="secondary", add_handle=False, group="front_cheeks",
    )
    build_tall_snot_flank(
        asm, z_start=bays["r_bay_start"], z_end=340, y_sill=-24, x_bracket=130,
        body_color="primary", lower_accent="secondary", add_handle=False, group="rear_cheeks",
    )
    build_tall_snot_flank(
        asm, z_start=320, z_end=360, y_sill=-64, x_bracket=130,
        body_color="primary", add_handle=False, group="rear_cheeks",
    )

    # Smooth curved upper waist sill along doors & dramatic intake top bridge (`Z = +40..+180`)!
    # Leave `X = ±100..±120` door sill studs untiled until AFTER B-pillars, side glass & wing mirrors attach!
    with asm.zone("snot_doors_intakes"):
        for sx in (1, -1):
            asm.fill_layer(100 if sx > 0 else -140, 140 if sx > 0 else -100, -96, -160, -140, "primary", kind="plate", stagger=0, allow_1x1=False)
            asm.fill_layer(120 if sx > 0 else -140, 140 if sx > 0 else -120, -96, -140, -60, "primary", kind="plate", stagger=0, allow_1x1=False)
            asm.fill_layer(100 if sx > 0 else -140, 140 if sx > 0 else -100, -96, -60, 40, "primary", kind="plate", stagger=0, allow_1x1=False)
            asm.fill_layer(80 if sx > 0 else -160, 160 if sx > 0 else -80, -104, 40, 180, "primary", kind="plate", stagger=1, allow_1x1=False)
        sub_belt = SubAssembly(asm, "snot_doors_intakes", mirror_x=True)
        for zc in range(-150, 31, 20):
            if -140 <= zc <= -100:
                continue
            sub_belt.place("11477", (140.0, -96.0, float(zc)), "r3", "primary")
        for zc in range(50, 171, 20):
            sub_belt.place("11477", (140.0, -104.0, float(zc)), "r3", "primary")
        sub_belt.commit(atomic=False, strict=False)

    # ── SUBASSEMBLY 8: Low Razor Exotic Front Fascia, Deep Chin Splitter & Corner DRL Headlights ──
    build_recessed_front_fascia(
        asm,
        z_front=z_front,
        y_nose_top=-56,
        body_color="primary",
        grille_color="secondary",
        splitter_color="secondary",
        headlens_color="headlens",
        amber_color="amber",
        group="front_fascia",
    )

    # ── SUBASSEMBLY 9: Exotic Low Frunk Valley Hood + Twin Carbon Aero Extractor Vents ──
    with asm.zone("sculpted_hood"):
        asm.fill_layer(-120, 120, -64, -340, -300, "primary", kind="plate", stagger=0, allow_1x1=False)
        asm.fill_layer(-100, 100, -72, -300, -260, "primary", kind="plate", stagger=1, allow_1x1=False)
        sub_h = SubAssembly(asm, "sculpted_hood", mirror_x=True)
        sub_h.place("93606", (20.0, -88.0, -300.0), "r0", "primary")
        sub_h.place("93606", (60.0, -88.0, -300.0), "r0", "primary")
        sub_h.place("93606", (100.0, -96.0, -300.0), "r0", "primary")
        sub_h.place("15068", (140.0, -72.0, -320.0), "r0", "primary")
        sub_h.commit(atomic=False, strict=False)

        asm.fill_layer(-80, 80, -88, -260, -160, "primary", kind="plate", stagger=0, allow_1x1=False)
        sub_h2 = SubAssembly(asm, "sculpted_hood", mirror_x=True)
        sub_h2.place("87079", (20.0, -96.0, -220.0), "r1", "primary")
        sub_h2.place("2412b", (60.0, -96.0, -240.0), "r0", "secondary")
        sub_h2.place("87079", (60.0, -96.0, -190.0), "r1", "primary")
        sub_h2.place("3069b", (20.0, -96.0, -170.0), "r0", "primary")
        for fz in (-250.0, -230.0, -210.0, -190.0):
            sub_h2.place("54200", (90.0, -88.0, fz), "r1", "primary")
        sub_h2.commit(atomic=False, strict=False)
        # Cowl deck (`Z = -160..-140`, `y = -96`) ending cleanly at `-140` for `48336`!
        asm.fill_layer(-100, 100, -96, -160, -140, "primary", kind="plate", stagger=0, allow_1x1=False)

    # ── SUBASSEMBLY 10: Racing Cockpit Interior + VISIBLE SCULPTED TWIN-TURBO V10 MID-ENGINE BAY! ──
    build_collector_interior_and_engine(
        asm,
        y_floor=-8,
        z_seats=-10,
        z_dash=-120,
        interior_color="interior",
        accent_color="accent",
        chrome_color="chrome",
        mid_engine_z=200,
        group="cockpit_interior",
    )

    # ── SUBASSEMBLY 11 & 12: CAB-FORWARD LOW EXOTIC 12w PANORAMIC CANOPY (`34°` RAKE -> y=-182!) + FLYING BUTTRESSES ──
    with asm.zone("fender_piers"):
        asm.fill_layer(-120, 120, -112, 280, 340, "primary", kind="plate", stagger=1, allow_1x1=False)

    gh_info = build_panoramic_greenhouse_12w(
        asm,
        z_cowl=-150,
        y_cowl=-96,
        extra_tilt_deg=34.0,     # Exact 34° exotic tilt -> roof peak ~ -181 (within 3 LDU of Stage-0 Supercar SDF -178!)
        roof_style="buttress",
        roof_color="secondary",
        pillar_color="secondary",
        sail_color="primary",    # Motorsport Red aerodynamic flying buttresses framing the dark V10 bay!
        glass_color="glass",
        trim_color="secondary",
        z_rear_deck=280,
        y_rear_deck=-112,
        group="greenhouse_canopy",
    )

    add_clip_wing_mirrors(
        asm,
        x_door_top=130.0,
        y_beltline=-104.0,
        z_mirror=-120.0,
        stalk_color="secondary",
        cap_color="primary",
        top_tile_color="secondary",
        group="micro_details",
    )

    # ── SUBASSEMBLY 13: Recessed Exotic LED Taillight Bar, Twin-Venturi Diffuser, Quad Exhausts & Active Wing ──
    build_recessed_rear_fascia_and_wing(
        asm,
        z_rear=z_rear,
        y_deck=-104,
        body_color="primary",
        trim_color="secondary",
        taillens_color="taillens",
        amber_color="amber",
        chrome_color="chrome",
        wing_color="secondary",
        wing_height_y=-144,
        has_wing=True,
        group="rear_fascia_wing",
    )
    with asm.zone("rear_deck_stripes"):
        for sx in (1, -1):
            asm.tile_rect(100 if sx > 0 else -120, 120 if sx > 0 else -100, -112, -300, -160, "primary")
            asm.tile_rect(100 if sx > 0 else -120, 120 if sx > 0 else -100, -104, -60, 40, "primary")
            asm.tile_rect(100 if sx > 0 else -120, 120 if sx > 0 else -100, -120, 160, 280, "primary")
        asm.tile_rect(-120, 120, -120, 280, 320, "primary")

    # ── SUBASSEMBLY 14: Hybrid C++20 Atlas-Guided CarSdf Fine-Gap Sculpting Pass ──
    sdf_polish_stats: Dict[str, Any] = {}
    if use_sdf_polish:
        sdf_polish_stats = asm.sdf_sculpt_car(
            allowed_zones=[1, 3, 4, 5, 12],
            mirror_x=True,
            allow_snot=True,
            allow_inverted=True,
            route_snot_backing=True,
            commit=True,
            max_protrusion=4.5,
            shell_band=12.0,
            atlas_prior_weight=1.8,
            group="sdf_sculpt_polish",
        )

    return {"sdf_proportions": sdf_info.get("proportions"), "greenhouse": gh_info, "sdf_polish": sdf_polish_stats}


def main() -> None:
    out_dir = REPO_ROOT / "output" / "forge_v3"
    out_dir.mkdir(parents=True, exist_ok=True)
    with ForgeClient() as fc:
        asm = Assembly(fc)
        meta = build_v3_mid_supercar(asm, use_sdf_polish=True)
        print("BUILD META:", json.dumps(meta, indent=2))

        vrep = asm.verify(keepouts=True, certify=False)
        print("\n=== BMCORE PHYSICAL GATES ===")
        print(vrep.summary())
        if vrep.faults:
            print("FIRST 10 FAULTS:")
            for flt in vrep.faults[:10]:
                print(" ", flt["gate"], flt["groups"], flt["message"], "@", [round(x, 1) for x in flt["at"]])

        diag_png = out_dir / "v3_mid_supercar_diag.png"
        diag = asm.sdf_diagnose(
            out_png=diag_png,
            title="FORGE V3 FLAGSHIP #2: SOLARIS V10 (MID-ENGINE SUPERCAR)",
        )
        print("\n=== QUANTITATIVE SDF FIDELITY ===")
        for k in ("pieces", "unique_molds", "snot_pct", "angled_pct", "exposed_stud_pct",
                  "mean_sdf_err_ldu", "p95_sdf_err_ldu", "missing_surface_pct",
                  "iou_front", "iou_side", "iou_top", "iou_mean", "worst_zone", "fidelity_pass", "elapsed_ms"):
            print(f"  {k:22s}: {diag.get(k)}")
        print("  top 5 error zones:", json.dumps(diag.get("per_zone", [])[:5], indent=2))

        asm.export(
            out_mpd=out_dir / "v3_mid_supercar.mpd",
            out_xml=out_dir / "v3_mid_supercar.xml",
            name="v3_mid_supercar",
        )
        studio_png = asm.render_sheet(
            out_dir / "v3_mid_supercar_studio.png",
            title="BrickMotion Forge v3 — SOLARIS V10 (16w Mid-Engine Supercar)",
            hide_roof_groups=("greenhouse_canopy", "c_pillar_sails"),
        )
        print("SAVED STUDIO SHEET:", studio_png)


if __name__ == "__main__":
    main()
