#!/usr/bin/env python3
"""BrickMotion Forge v3 Flagship #1 — 16-Wide Collector Touring / Fastback GT ("VALKYRIE GT-16").

Dark Blue (272) + Twin Crisp White (15) Motorsport Stripes + Gloss Black (0) Canopy & Aero
+ Flat Silver (179) BBS Rims + Smoked Trans-Black (40) Panoramic `6267` 12w Glass.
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

GT16_PALETTE: Dict[str, int] = {
    "primary": 272,    # Deep Motorsport Dark Blue (100% real-world LEGO legal!)
    "secondary": 0,    # Gloss Black compound-curved roof, aero wing, and lower skirts
    "accent": 15,      # Crisp White twin motorsport racing stripes & side pinstripe
    "trim": 72,        # Dark Bluish Gray grille, diffuser & window trim
    "interior": 72,    # Dark Bluish Gray racing cockpit with White harness stripes
    "structure": 71,   # Light Bluish Gray hidden monocoque core
    "rim": 179,        # Flat Silver BBS sport rims (`56145` + `37195`)
    "chrome": 179,     # Flat Silver quad exhaust tips & badges
    "glass": 40,       # Smoked Trans-Black real 12w curved `6267` windscreen & fastback glass
    "headlens": 47,    # Trans-Clear recessed DRL headlamp bars
    "taillens": 36,    # Trans-Red full-width recessed LED taillight bar
    "amber": 57,       # Trans-Orange corner indicators
}


def build_v3_touring_gt(asm: Assembly, *, use_sdf_polish: bool = True) -> Dict[str, Any]:
    asm.reset(palette=GT16_PALETTE, check_overlaps=True, check_colours=True)

    # Lock Stage-0 continuous CarSdf ("touring_gt_16w") with stud-aligned axles (`±240` -> WB=24s)
    sdf_info = asm.car_sdf_set("touring_gt_16w", z_front_axle=-240.0, z_rear_axle=240.0)

    z_front = -380
    z_rear = 380
    z_fa = -240
    z_ra = 240

    # ── SUBASSEMBLY 1 & 2: Monocoque Chassis Spine, Lower Side Skirts & Live BBS Running Gear ──
    bays = build_collector_chassis_and_wheels(
        asm,
        z_front=z_front,
        z_rear=z_rear,
        z_front_axle=z_fa,
        z_rear_axle=z_ra,
        axle_y=-22.0,
        half_track_x=130.0,
        bbs_wheels=True,
        skirt_color="secondary",
        splitter_color="secondary",
        caliper_color="accent",
    )

    # ── SUBASSEMBLY 3: Interlocked Inner Fender Piers & Cabin Jambs (up to y=-64 Arch Seat Shelf) ──
    with asm.zone("fender_piers"):
        # Front pier inner core (`Z = -340..-300`, `X = -120..+120`, rising to `-64`; leaves `-380..-340` open for SNOT fascia!)
        for idx, yl in enumerate(range(-24, -72, -8)):
            asm.fill_layer(-120, 120, yl, -340, -300, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)
        # Inner front wheel-well spine (`Z = -300..-180`, `X = -100..+100`, up to `-64` first so `3020` arch seats lock at `-72`!)
        for idx, yl in enumerate(range(-48, -72, -8)):
            asm.fill_layer(-100, 100, yl, -300, -180, "structure", kind="plate", stagger=idx % 2, hidden=True, allow_1x1=False)
        # Solid engine firewall grounded on keel `-8` up to `-64` first (`Z = -180..-120`, `X = -100..+100`)
        for idx, yl in enumerate(range(-16, -72, -8)):
            asm.fill_layer(-100, 100, yl, -180, -120, "structure", kind="plate", stagger=idx % 2, hidden=True, allow_1x1=False)

        # Inner cabin door jamb walls (`X = ±100..±120`, `Z = -180..+180`, rising to `-56` so `-64` bridges to `140`!)
        for idx, yl in enumerate(range(-32, -64, -8)):
            for sx in (1, -1):
                asm.fill_layer(
                    100 if sx > 0 else -120, 120 if sx > 0 else -100,
                    yl, -180, 180, "primary", kind="plate", stagger=idx % 2, allow_1x1=False,
                )
        # Anchor `y = -64` at `Z = -180..-160` and `+160..+180` (`X = ±100..±120`) for `3020` wheel-arch foot seats!
        for sx in (1, -1):
            asm.fill_layer(100 if sx > 0 else -120, 120 if sx > 0 else -100, -64, -180, -160, "primary", kind="plate", stagger=0, allow_1x1=False)
            asm.fill_layer(100 if sx > 0 else -120, 120 if sx > 0 else -100, -64, 160, 180, "primary", kind="plate", stagger=0, allow_1x1=False)

        # Rear structural pier core (`Z = +300..+340`, `X = -120..+120`, rising to `-64`; leaves `+340..+380` open for SNOT rear!)
        for idx, yl in enumerate(range(-24, -72, -8)):
            asm.fill_layer(-120, 120, yl, 300, 340, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)
        # Inner rear wheel-well & trunk spine (`Z = +180..+300`, `X = -100..+100`, up to `-64` first for `3020` seats!)
        for idx, yl in enumerate(range(-48, -72, -8)):
            asm.fill_layer(-100, 100, yl, 180, 300, "structure", kind="plate", stagger=idx % 2, hidden=True, allow_1x1=False)

    # ── SUBASSEMBLY 4 & 5: ZERO-Frog-Eye, ZERO-Keepout, ZERO-Pivot Flush Enclosed Wheel-Arch Fenders ──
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

    # Now raise inner front/rear spines & firewall ABOVE `-72` (locking `3020` arch seats from above too -> 0 pivots!)
    with asm.zone("fender_piers"):
        # Leave `Z = -300..-280` at `-80` FREE so sweeping `93606` front nose-to-hood bows lock flush!
        asm.fill_layer(-80, 80, -72, -300, -180, "structure", kind="plate", stagger=0, hidden=True, allow_1x1=False)
        asm.fill_layer(-100, 100, -80, -300, -180, "primary", kind="plate", stagger=1, allow_1x1=False)
        asm.fill_layer(-100, 100, -88, -280, -180, "primary", kind="plate", stagger=0, allow_1x1=False)
        for idx, yl in enumerate(range(-72, -104, -8)):
            asm.fill_layer(-100, 100, yl, -180, -120, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)
        for idx, yl in enumerate(range(-72, -112, -8)):
            asm.fill_layer(-80 if yl == -72 else -100, 80 if yl == -72 else 100, yl, 180, 300, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)

    # ── SUBASSEMBLY 6 & 7: FULL-HEIGHT 4-STUD (80 LDU) 2-TIER SNOT DOORS & FENDER CHEEKS ──
    # Tier 1 lower doors (`y = -24..-64`, full bay `-180..+180`) with crisp White lower pinstripe!
    build_tall_snot_flank(
        asm,
        z_start=bays["m_bay_start"],
        z_end=bays["m_bay_end"],
        y_sill=-24,
        x_bracket=130,
        body_color="primary",
        lower_accent="accent",
        add_handle=False,
        group="snot_doors",
    )
    # Tier-2 cantilevered SNOT shelf at `y = -64` (`X = ±100..±140`, `Z = -160..+160`) resting cleanly on `-56` cabin wall!
    # Above `-64`, keep `X = ±100..±120` clear at `Z = -140..-60` so tilted `6267` panoramic windscreen drops cleanly in!
    with asm.zone("fender_piers"):
        for sx in (1, -1):
            asm.fill_layer(
                100 if sx > 0 else -140, 140 if sx > 0 else -100,
                -64, -160, 160, "structure", kind="plate", stagger=1, hidden=True, allow_1x1=False,
            )
        for idx, yl in enumerate(range(-72, -104, -8)):
            for sx in (1, -1):
                asm.fill_layer(100 if sx > 0 else -120, 120 if sx > 0 else -100, yl, -160, -140, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)
                asm.fill_layer(100 if sx > 0 else -120, 120 if sx > 0 else -100, yl, -60, 160, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)
        for idx, yl in enumerate(range(-80, -104, -8)):
            asm.fill_layer(-120, 120, yl, 300, 340, "primary", kind="plate", stagger=idx % 2, allow_1x1=False)

    # Tier 2 upper doors (`y = -64..-104`, `-160..+160`) — FULL-HEIGHT 80-LDU ZERO-SEAM SNOT SHEET METAL + FLUSH HANDLES!
    build_tall_snot_flank(
        asm,
        z_start=-160,
        z_end=160,
        y_sill=-64,
        x_bracket=130,
        body_color="primary",
        handle_color="secondary",
        add_handle=True,
        handle_z=50,
        group="snot_doors",
    )
    # Front fender lower cheeks (`Z = -340..-300`, 1 SNOT tier `-24..-64`, flush with full-width front fascia at `-340`!)
    build_tall_snot_flank(
        asm,
        z_start=-340,
        z_end=bays["f_bay_end"],
        y_sill=-24,
        x_bracket=130,
        body_color="primary",
        lower_accent="accent",
        add_handle=False,
        group="front_cheeks",
    )
    # Rear quarter cheeks (`Z = +300..+340`, 2 full SNOT tiers `-24..-104`, flush with full-width rear fascia at `+340`!)
    build_tall_snot_flank(
        asm,
        z_start=bays["r_bay_start"],
        z_end=340,
        y_sill=-24,
        x_bracket=130,
        body_color="primary",
        lower_accent="accent",
        add_handle=False,
        group="rear_cheeks",
    )
    build_tall_snot_flank(
        asm,
        z_start=300,
        z_end=340,
        y_sill=-64,
        x_bracket=130,
        body_color="primary",
        add_handle=False,
        group="rear_cheeks",
    )

    # Smooth curved top beltline shoulder along doors (`X = ±120..±160`, `Z = -160..+160`, `y = -104`)
    # Bridge `X = ±120..±140` across the `-140..-60` windscreen corner pocket with a continuous rail anchored at BOTH ends,
    # leaving mirror stud (`Z = -90`) and `X = ±100..±120` glass pocket clear!
    with asm.zone("snot_doors"):
        for sx in (1, -1):
            asm.fill_layer(100 if sx > 0 else -140, 140 if sx > 0 else -100, -104, -160, -140, "primary", kind="plate", stagger=0, allow_1x1=False)
            asm.fill_layer(100 if sx > 0 else -140, 140 if sx > 0 else -100, -104, -60, 160, "primary", kind="plate", stagger=0, allow_1x1=False)
            # Continuous outer beltline bridge (`X = ±120..±140`, `Z = -160..-40`) locking onto `-160..-140` & `-60..-40`!
            asm.fill_layer(120 if sx > 0 else -140, 140 if sx > 0 else -120, -104, -160, -40, "primary", kind="plate", stagger=1, allow_1x1=False)
        sub_belt = SubAssembly(asm, "snot_doors", mirror_x=True)
        for zc in range(-150, 151, 20):
            if -100 <= zc <= -60:
                continue  # Leave mirror & A-pillar studs free at Z=-90..-70!
            sub_belt.place("11477", (140.0, -104.0, float(zc)), "r3", "primary")
        # Rear quarter cheek top beltline (`Z = +300..+340`, `y = -104`, curving flush out to `X = ±160`!)
        for zc in (310.0, 330.0):
            sub_belt.place("11477", (140.0, -104.0, zc), "r3", "primary")
        sub_belt.commit(atomic=False, strict=False)

    # ── SUBASSEMBLY 8: Deep Full-Width Recessed SNOT Front Fascia, Chin Splitter & Wrap-Around Headlights ──
    build_recessed_front_fascia(
        asm,
        z_front=z_front,
        y_nose_top=-64,
        body_color="primary",
        grille_color="trim",
        splitter_color="secondary",
        headlens_color="headlens",
        amber_color="amber",
        group="front_fascia",
    )

    # ── SUBASSEMBLY 9: Sculpted Compound Hood with Twin White Motorsport Stripes, Power-Dome & Vents ──
    with asm.zone("sculpted_hood"):
        # Exact stepped nose deck for `93606` (front `Z=-340..-300` at `y=-72`; rear `Z=-300..-260` at `y=-80`!)
        asm.fill_layer(-120, 120, -72, -340, -300, "primary", kind="plate", stagger=0, allow_1x1=False)
        asm.fill_layer(-100, 100, -80, -300, -260, "primary", kind="plate", stagger=1, allow_1x1=False)

        sub_h = SubAssembly(asm, "sculpted_hood", mirror_x=True)
        # Sweeping 4x2 `93606` front nose-to-hood bows (`Z = -340..-260`, peaking flush at `y = -96`!)
        sub_h.place("93606", (20.0, -96.0, -300.0), "r0", "accent")   # Center twin White racing stripes!
        sub_h.place("93606", (60.0, -96.0, -300.0), "r0", "primary")
        sub_h.place("93606", (100.0, -96.0, -300.0), "r0", "primary")
        # Front outer curved corner transition (`X = ±140`, `Z = -320`, `15068` on `-72` arch seat!)
        sub_h.place("15068", (140.0, -72.0, -320.0), "r0", "primary")
        sub_h.commit(atomic=False, strict=False)

        # Mid-hood deck (`Z = -260..-160`, `X = -100..+100`, `y = -96`) + subtle 1-plate raised power-dome (`X=-40..+40`)!
        asm.fill_layer(-100, 100, -96, -260, -160, "primary", kind="plate", stagger=1, allow_1x1=False)
        asm.fill_layer(-40, 40, -104, -260, -160, "accent", kind="plate", stagger=0, allow_1x1=False)

        # 100% Studless Smooth Hood Skin: twin crisp White racing stripes + chamfered power dome + carbon heat vents!
        sub_h2 = SubAssembly(asm, "sculpted_hood", mirror_x=True)
        sub_h2.place("87079", (20.0, -112.0, -220.0), "r1", "accent")
        sub_h2.place("3069b", (20.0, -112.0, -170.0), "r0", "accent")
        sub_h2.place("87079", (80.0, -104.0, -220.0), "r1", "primary")
        sub_h2.place("2412b", (80.0, -104.0, -170.0), "r0", "secondary")
        for fz in (-250.0, -230.0, -210.0, -190.0, -170.0):
            sub_h2.place("54200", (50.0, -96.0, fz), "r3", "primary")
        sub_h2.commit(atomic=False, strict=False)

        # Cowl deck (`Z = -160..-140`, `X = -100..+100`, `y = -104`) ending cleanly at `-140` for exact SDF-aligned `6267`!
        asm.fill_layer(-100, 100, -104, -160, -140, "primary", kind="plate", stagger=0, allow_1x1=False)

    # ── SUBASSEMBLY 10: Collector Racing Cockpit Interior (Roof-Off Cutaway Showcase!) ──
    build_collector_interior_and_engine(
        asm,
        y_floor=-8,
        z_seats=20,
        z_dash=-100,
        interior_color="interior",
        accent_color="accent",
        chrome_color="chrome",
        mid_engine_z=None,
        group="cockpit_interior",
    )

    # ── SUBASSEMBLY 11 & 12: FULL 12-STUD PANORAMIC GREENHOUSE (`6267` AT EXACT 25.5° RAKE, z_cowl=-150!) ──
    with asm.zone("fender_piers"):
        asm.fill_layer(-120, 120, -112, 180, 320, "primary", kind="plate", stagger=1, allow_1x1=False)

    gh_info = build_panoramic_greenhouse_12w(
        asm,
        z_cowl=-150,
        y_cowl=-104,
        extra_tilt_deg=25.5,     # Exact Stage-0 SDF match: bot_z=-120, roof_top_y=-204, roof_span=[-30..+110]!
        roof_style="fastback",
        roof_color="secondary",
        pillar_color="primary",
        sail_color="primary",
        glass_color="glass",
        trim_color="secondary",
        z_rear_deck=300,
        y_rear_deck=-112,
        group="greenhouse_canopy",
    )

    # Delicate Collector Clip-Bar Side Wing Mirrors grounded cleanly onto the bridged `y = -104` door sill (`X = ±130`)!
    add_clip_wing_mirrors(
        asm,
        x_door_top=130.0,
        y_beltline=-112.0,
        z_mirror=-80.0,
        stalk_color="secondary",
        cap_color="primary",
        top_tile_color="primary",
        group="micro_details",
    )

    # ── SUBASSEMBLY 13: Full-Width Recessed Rear Fascia, LED Taillight Bar, Diffuser, Quad 3062b Exhausts & GT Wing ──
    build_recessed_rear_fascia_and_wing(
        asm,
        z_rear=z_rear,
        y_deck=-104,
        body_color="primary",
        trim_color="trim",
        taillens_color="taillens",
        amber_color="amber",
        chrome_color="chrome",
        wing_color="secondary",
        wing_height_y=-128,
        has_wing=True,
        group="rear_fascia_wing",
    )
    # Smooth studless tiling pass AFTER greenhouse, mirrors, C-sails & wing have claimed their anchor studs!
    with asm.zone("rear_deck_stripes"):
        sub_rt = SubAssembly(asm, "rear_deck_stripes", mirror_x=True)
        sub_rt.place("3068b", (20.0, -120.0, 300.0), "r0", "accent")
        sub_rt.place("3068b", (60.0, -120.0, 300.0), "r0", "primary")
        sub_rt.place("3068b", (100.0, -120.0, 300.0), "r0", "primary")
        # Cap outer door-sill studs & front fender crest studs smoothly -> drive exposed_stud_pct < 5%!
        for zc in (-130.0, -110.0):
            sub_rt.place("3070b", (130.0, -112.0, zc), "r0", "primary")
        sub_rt.commit(atomic=False, strict=False)
        for sx in (1, -1):
            asm.tile_rect(100 if sx > 0 else -120, 120 if sx > 0 else -100, -112, -300, -160, "primary")
            asm.tile_rect(100 if sx > 0 else -140, 140 if sx > 0 else -100, -112, -60, 160, "primary")
            asm.tile_rect(100 if sx > 0 else -140, 140 if sx > 0 else -100, -120, 160, 300, "primary")
            asm.tile_rect(120 if sx > 0 else -160, 160 if sx > 0 else -120, -112, 300, 340, "primary")
        asm.tile_rect(-120, 120, -120, 280, 320, "primary")
        asm.tile_rect(-100, 100, -112, -160, -140, "primary")

    # ── SUBASSEMBLY 14: Hybrid C++20 Atlas-Guided CarSdf Fine-Gap Sculpting Pass ──
    sdf_polish_stats: Dict[str, Any] = {}
    if use_sdf_polish:
        sdf_polish_stats = asm.sdf_sculpt_car(
            allowed_zones=[1, 3, 4, 5, 12, 13],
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
        meta = build_v3_touring_gt(asm, use_sdf_polish=True)
        print("BUILD META:", json.dumps(meta, indent=2))

        vrep = asm.verify(keepouts=True, certify=False)
        print("\n=== BMCORE PHYSICAL GATES ===")
        print(vrep.summary())
        if vrep.faults:
            print("FIRST 10 FAULTS:")
            for flt in vrep.faults[:10]:
                print(" ", flt["gate"], flt["groups"], flt["message"], "@", [round(x, 1) for x in flt["at"]])

        diag_png = out_dir / "v3_touring_gt_diag.png"
        diag = asm.sdf_diagnose(
            out_png=diag_png,
            title="FORGE V3 FLAGSHIP #1: VALKYRIE GT-16 (DARK BLUE + WHITE STRIPES)",
        )
        print("\n=== QUANTITATIVE SDF FIDELITY ===")
        for k in ("pieces", "unique_molds", "snot_pct", "angled_pct", "exposed_stud_pct",
                  "mean_sdf_err_ldu", "p95_sdf_err_ldu", "missing_surface_pct",
                  "iou_front", "iou_side", "iou_top", "iou_mean", "worst_zone", "fidelity_pass", "elapsed_ms"):
            print(f"  {k:22s}: {diag.get(k)}")
        print("  top 5 error zones:", json.dumps(diag.get("per_zone", [])[:5], indent=2))

        asm.export(
            out_mpd=out_dir / "v3_touring_gt.mpd",
            out_xml=out_dir / "v3_touring_gt.xml",
            name="v3_touring_gt",
        )
        studio_png = asm.render_sheet(
            out_dir / "v3_touring_gt_studio.png",
            title="BrickMotion Forge v3 — VALKYRIE GT-16 (16w Collector Fastback GT)",
            hide_roof_groups=("greenhouse_canopy", "c_pillar_sails"),
        )
        macro_png = asm.render_closeup_sheet(
            out_dir / "v3_touring_gt_macro.png",
            shots=[
                ("1. Front Fascia, Grille & Wrap Headlights", (240.0, -140.0, -610.0), (0.0, -52.0, -340.0), False),
                ("2. Flush Wheel Arch, BBS Rim & Wing Mirror", (410.0, -135.0, -340.0), (130.0, -65.0, -175.0), False),
                ("3. Panoramic 12w Roof & Fastback C-Pillar Sail", (-340.0, -250.0, 290.0), (0.0, -140.0, 120.0), False),
                ("4. Full-Width LED Tail, Quad 3062b Exhaust & Wing", (-260.0, -150.0, 620.0), (0.0, -72.0, 350.0), False),
            ],
            title="BrickMotion Forge v3 — VALKYRIE GT-16 Macro Detail Inspection",
            hide_roof_groups=("greenhouse_canopy", "c_pillar_sails"),
        )
        print("SAVED STUDIO SHEET:", studio_png)
        print("SAVED MACRO SHEET :", macro_png)


if __name__ == "__main__":
    main()
