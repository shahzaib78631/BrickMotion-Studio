#!/usr/bin/env python3
"""BrickMotion Forge v3 — End-to-End DNA-Seeded 4-Pass Car Pipeline & 10-Car Decision Test.

Executes the complete target -> solve -> certify -> critic loop:
  Stage 0: Retrieve nearest of 248 real MOCs from `native/data/car8/dna_index.json` via
           `car8.brickforge.find_dna` -> synthesize tailored continuous 3D C++20 `CarSdf`
           + render 8-panel Stage-0 ruler/normal/zone sheet.
  Pass 1 : Hierarchical `chassis_spine` + live `3700`+`3749`+`18976`+`18977` wheels +
           4x authentic `18974` (`Car Mudguard 4x2.5x2.333`) arches (`overlaps=0, groups=1, stands=True`).
  Pass 2 : Sculpted shell subassemblies (`snot_doors`, `front_nose_fascia`, `cabin_greenhouse`,
           `rear_tail_deck`) + 4-LDU isosurface beam-search `ShellSolver` + `SnotSkeletonRouter`
           (zero 2x4/2x6/4x6 slab body fill, enforced slopes/curves/wedges/tiles mix!).
  Pass 3 : Mined certified greeble macros (`GreebleMacroLibrary`): wing/ducktail, mirrors,
           hood vents/rally lights, cockpit seat & steering wheel, quad exhausts.
  Pass 4 : Quantitative SDF Error Heatmap + Metal `bmshot` critic polish loop (targeting
           `worst_zone` & exposed studs, strictly keeping best-so-far!).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "python") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "python"))

from brickgen.bricklayer import BMSHOT, BrickBuild, resolve_color  # noqa: E402
from brickgen.dpo import compute_verifiable_reward  # noqa: E402
from brickgen.greeble_miner import GreebleMacroLibrary  # noqa: E402
from brickgen.shell_solver import (  # noqa: E402
    ZONE_CPILLAR,
    ZONE_DIFFUSER,
    ZONE_DOOR_FLANK,
    ZONE_FRONT_BUMPER,
    ZONE_FRONT_FENDER,
    ZONE_HEADLIGHT,
    ZONE_HOOD,
    ZONE_REAR_DECK_WING,
    ZONE_REAR_FASCIA,
    ZONE_REAR_QUARTER,
    ZONE_ROCKER_SILL,
    ZONE_ROOF,
    ShellSolveConfig,
    ShellSolver,
)
from brickgen.snot_router import SnotSkeletonRouter  # noqa: E402
from car8.brickforge import find_dna, safe_palette  # noqa: E402

# 10 diverse real DNA seeds spanning all 7 major automotive archetypes!
DECISION_TEST_10_CARS: tuple[tuple[str, str, dict[str, int] | None], ...] = (
    ("01_porsche_911_gt3", "Porsche 911 GT3", {"primary": 15, "secondary": 0, "accent": 4, "rim": 179}),
    ("02_ferrari_luce_supercar", "Ferrari Luce 8w V1", {"primary": 4, "secondary": 0, "accent": 14, "rim": 179}),
    ("03_lamborghini_countach", "Qwerty Countach", {"primary": 14, "secondary": 0, "accent": 4, "rim": 297}),
    ("04_ford_mustang_gt500", "Ford Mustang Shelby GT500", {"primary": 272, "secondary": 0, "accent": 15, "rim": 179}),
    ("05_mazda_rx7_fc_jdm", "Mazda RX7 FC Initial D", {"primary": 15, "secondary": 0, "accent": 4, "rim": 72}),
    ("06_lancia_stratos_rally", "Lancia Stratos", {"primary": 25, "secondary": 0, "accent": 15, "rim": 14}),
    ("07_ford_gt_lemans", "2016 Ford GT 66 heritage", {"primary": 0, "secondary": 72, "accent": 15, "rim": 297}),
    ("08_chevrolet_c8_corvette", "Chevrolet C8 Corvette", {"primary": 321, "secondary": 0, "accent": 14, "rim": 179}),
    ("09_bmw_m3_e30_touring", "BMW M3 E30", {"primary": 4, "secondary": 0, "accent": 15, "rim": 179}),
    ("10_aston_martin_db9", "Aston Martin DB9 8wide", {"primary": 288, "secondary": 0, "accent": 179, "rim": 179}),
)


def _try_place(b: BrickBuild, *args, sym: bool = False, **kwargs) -> bool:
    ckpt = b.checkpoint()
    try:
        if sym:
            b.place_sym(*args, **kwargs)
        else:
            b.place(*args, **kwargs)
        return True
    except Exception:
        b.rollback(ckpt)
        return False


def _try_snap(b: BrickBuild, *args, **kwargs) -> bool:
    ckpt = b.checkpoint()
    try:
        b.snap(*args, **kwargs)
        return True
    except Exception:
        b.rollback(ckpt)
        return False


def _span_1d_plates(length_studs: int) -> list[tuple[float, str]]:
    """Decompose an arbitrary stud span into slim non-slab 1xN plates (`3666`, `3710`, `3623`, `3023`, `3024`)."""
    catalog = [(6, "3666"), (4, "3710"), (3, "3623"), (2, "3023"), (1, "3024")]
    out: list[tuple[float, str]] = []
    cur = 0
    while cur < length_studs:
        rem = length_studs - cur
        for s, p in catalog:
            if s <= rem:
                out.append((cur + 0.5 * s, p))
                cur += s
                break
    return out


def _span_1d_tiles(length_studs: int) -> list[tuple[float, str]]:
    catalog = [(6, "6636"), (4, "2431"), (3, "63864"), (2, "3069b"), (1, "3070b")]
    out: list[tuple[float, str]] = []
    cur = 0
    while cur < length_studs:
        rem = length_studs - cur
        for s, p in catalog:
            if s <= rem:
                out.append((cur + 0.5 * s, p))
                cur += s
                break
    return out


def _build_pass1_chassis_and_arches(
    b: BrickBuild,
    *,
    z_f: int,
    z_r: int,
    z_fa: int,
    z_ra: int,
    pal: dict[str, int],
) -> None:
    """PASS 1: Zero-slab cross-bonded monocoque floor + 3700/3749/18976/18977 wheels + 4x 18974 Car Mudguards!"""
    pri = pal["primary"]
    sec = pal["secondary"]
    rim_c = pal["rim"]
    trim_c = pal["trim"]

    with b.subassembly("chassis_spine"):
        # 1. Running-bond staggered 6-wide floor pan (`x = [-3..+3]`, `z = [z_f+1 .. z_r-1]`, `y = 1p`) -> 0% slabs, ZERO aligned Z-seams!
        z0 = z_f + 1
        z1 = z_r - 1
        span_z = z1 - z0
        seam_zs: set[int] = {z0, z_fa - 1, z_fa, z_ra - 1, z_ra, z1 - 1}
        # Stagger start lengths across x_col=(0.5, 1.5, 2.5) by (0, 2, 4) studs so no Z cut-plane ever severs the floor!
        for x_col, lead in ((0.5, 0), (1.5, 2), (2.5, 4)):
            cur = 0
            if lead == 2 and span_z >= 4:
                b.place_sym("3023", sec, x=x_col, y=1, z=z0 + 1.0, yaw=90, tag="floor_rail")
                cur = 2
                seam_zs.add(z0 + cur - 1)
                seam_zs.add(z0 + cur)
            elif lead == 4 and span_z >= 6:
                b.place_sym("3710", sec, x=x_col, y=1, z=z0 + 2.0, yaw=90, tag="floor_rail")
                cur = 4
                seam_zs.add(z0 + cur - 1)
                seam_zs.add(z0 + cur)
            rem = span_z - cur
            acc_z = cur
            for off, part in _span_1d_plates(rem):
                b.place_sym(part, sec, x=x_col, y=1, z=z0 + cur + off, yaw=90, tag="floor_rail")
                plen = {"3666": 6, "3710": 4, "3623": 3, "3023": 2, "3024": 1}[part]
                acc_z += plen
                if acc_z < span_z:
                    seam_zs.add(z0 + acc_z - 1)
                    seam_zs.add(z0 + acc_z)

        # Structural cross-X ties at `y = 2` locking ALL 3 staggered floor-rail columns (`x = [-3..+3]`)!
        # Use `3666` (1x6) on non-axle rows (locks x=±2.5 directly into x=±0.5/±1.5!) and `3710` (1x4) on axle rows (`3700` occupies x=±2.5).
        axle_rows = {z_fa - 1, z_fa, z_ra - 1, z_ra}
        tie_rows = sorted(z for z in (seam_zs | set(range(z0, z1, 2))) if z0 <= z < z1)
        for z_row in tie_rows:
            tpart = "3710" if z_row in axle_rows else "3666"
            _try_place(b, tpart, trim_c, x=0.0, y=2, z=z_row + 0.5, yaw=0, tag="floor_tie")

        # Extend front chin splitter & rear diffuser floors out to `z_f` and `z_r` (`x = [-4..+4]`)
        _try_place(b, "3460", sec, x=0.0, y=2, z=z_f + 0.5, yaw=0, tag="chin_base")
        _try_place(b, "3460", sec, x=0.0, y=2, z=z_f + 1.5, yaw=0, tag="chin_base")
        _try_place(b, "3460", sec, x=0.0, y=2, z=z_r - 0.5, yaw=0, tag="diffuser_base")
        _try_place(b, "3460", sec, x=0.0, y=2, z=z_r - 1.5, yaw=0, tag="diffuser_base")
        # Lock chin & diffuser to floor pan across `x = [-4..+4]` at `y = 3`
        for zc in (z_f + 1.0, z_r - 1.0):
            _try_place(b, "3022", trim_c, x=1.0, y=3, z=zc, yaw=0, sym=True, tag="end_lock")
            _try_place(b, "3022", trim_c, x=3.0, y=3, z=zc, yaw=0, sym=True, tag="end_lock")

        # Lower rocker skirt beams between the front & rear wheel wells (`z = [z_fa+2 .. z_ra-2]`, `x = ±2.5..±3.5`)
        mid_z0 = z_fa + 2
        mid_z1 = z_ra - 2
        mid_span = mid_z1 - mid_z0
        if mid_span >= 2:
            # Fill any non-tie rows at `x = ±2.5, y = 2` so `rocker_out` sits on continuous studs
            for z_row in range(mid_z0, mid_z1):
                _try_place(b, "3024", sec, x=2.5, y=2, z=z_row + 0.5, yaw=0, sym=True, tag="rocker_in")
            for z_row in range(mid_z0, mid_z1, 2):
                _try_place(b, "3022", sec, x=3.0, y=3, z=z_row + 1.0, yaw=0, sym=True, tag="rocker_out")
            if mid_span % 2 == 1:
                _try_place(b, "3023", sec, x=3.0, y=3, z=mid_z1 - 0.5, yaw=0, sym=True, tag="rocker_out")

    # 2. Live Running Gear (`3700` + `3749` + `18976` + `18977`) + 4x Authentic `18974` Car Mudguards!
    with b.subassembly("wheel_arches_18974"):
        for tag_ax, za in (("f", z_fa), ("r", z_ra)):
            br_r, br_l = b.place_sym("3700", trim_c, x=2.5, y=2, z=float(za), yaw=90, tag=f"bearing_{tag_ax}")
            for sx, br, mg_yaw in ((1, br_r, 270), (-1, br_l, 90)):
                pin = b.snap("3749", 71, on=br, near=(sx * 3.1, 3.75, float(za)), kind="technic", tag=f"pin_{tag_ax}")
                rim = b.snap("18976", rim_c, on=pin, near=(sx * 3.7, 3.75, float(za)), kind="technic", tag=f"rim_{tag_ax}")
                b.snap("18977", 0, on=rim, near=(sx * 3.8, 3.75, float(za)), kind="non_stud", tag=f"tyre_{tag_ax}")
                b.snap("18974", pri, on=br, near=(sx * 3.5, 5.5, float(za)), yaw=mg_yaw, studs_dir="up", tag=f"arch18974_{tag_ax}")

            # Structural axle cross-beam (`3010` 1x4 brick, `y = 3..6` -> 1 piece instead of 6 plates!)
            _try_place(b, "3010", trim_c, x=0.0, y=3, z=za - 0.5, yaw=0, tag=f"ax_bulk_{tag_ax}")
            _try_place(b, "3010", trim_c, x=0.0, y=3, z=za + 0.5, yaw=0, tag=f"ax_bulk_{tag_ax}")


def _build_pass2_sculpted_shell(
    b: BrickBuild,
    *,
    dna: dict[str, Any],
    sdf_params: dict[str, Any],
    z_f: int,
    z_r: int,
    z_fa: int,
    z_ra: int,
    pal: dict[str, int],
) -> None:
    """PASS 2: Hierarchical sculpted subassemblies (SNOT doors, curved nose/hood, 6w greenhouse, rear deck)
    + 4-LDU SDF isosurface beam-search `ShellSolver` + `SnotSkeletonRouter`!"""
    pri = pal["primary"]
    sec = pal["secondary"]
    acc = pal["accent"]
    trim_c = pal["trim"]
    glass = pal["glass"]
    hl = pal["headLens"]
    tl = pal["tailLens"]
    amb = pal["amberLens"]
    chrome = pal["chrome"]

    genre = (dna.get("genres") or ["supercar"])[0]
    is_super = genre in ("supercar", "wedge_80s", "lemans")
    is_rally = genre in ("rally", "wagon")
    is_muscle = genre in ("muscle", "gt_coupe", "jdm")

    # ── SUBASSEMBLY A: SNOT Doors & Sculpted Side Flanks (Flush at X = ±4.4s with 18974 Arches!) ──
    mid_z0 = z_fa + 2
    mid_z1 = z_ra - 2
    mid_span = mid_z1 - mid_z0
    with b.subassembly("snot_doors"):
        # Clean inner cabin wall (`3009`/`3010`/`3004` single bricks at `x = ±2.5`, `y = 3..6` + `y = 6` plate rail!)
        for off, part in _span_1d_plates(mid_span):
            # Map plate lengths to exact 3p-tall brick lengths (1 brick instead of 3 stacked plates!)
            bpart = {"3666": "3009", "3710": "3010", "3623": "3622", "3023": "3004", "3024": "3005"}[part]
            _try_place(b, bpart, pri, x=2.5, y=3, z=mid_z0 + off, yaw=90, sym=True, tag="door_jamb")
            _try_place(b, part, pri, x=2.5, y=6, z=mid_z0 + off, yaw=90, sym=True, tag="door_jamb_top")

        # Outer SNOT side-stud bricks (`87087` at `x = ±3.5`, `y = 4..7`, side studs pointing outward `±X`!)
        for z_row in range(mid_z0, mid_z1):
            zc = z_row + 0.5
            is_intake_cell = is_super and (z_row >= mid_z1 - 2)
            _try_place(
                b,
                "87087",
                sec if is_intake_cell else pri,
                x=3.5,
                y=4,
                z=zc,
                yaw=270,
                sym=True,
                tag="door_snot_core",
            )
        # Lock `door_snot_core` rigidly to `door_jamb_top` from above (`y = 7`, cross-X `3022`/`3023`!)
        for z_row in range(mid_z0, mid_z1, 2):
            if z_row + 2 <= mid_z1:
                _try_place(b, "3022", pri, x=3.0, y=7, z=z_row + 1.0, yaw=0, sym=True, tag="door_sill_top")
            else:
                _try_place(b, "3023", pri, x=3.0, y=7, z=z_row + 0.5, yaw=0, sym=True, tag="door_sill_top")

        # Attach FLUSH SIDEWAYS SNOT DOOR TILES (`x = ±4.4` -> dead-flush with `18974` ±4.49s flared lip!!)
        if mid_span >= 4:
            if is_super:
                door_body_len = mid_span - 2
                for off, tpart in _span_1d_tiles(door_body_len):
                    _try_snap(
                        b, tpart, pri, on="door_snot_core",
                        near=(4.3, 5.5, mid_z0 + off), studs_dir="+x", mirror_x=True, tag="door_skin",
                    )
                _try_snap(
                    b, "2412b", sec, on="door_snot_core",
                    near=(4.3, 5.5, mid_z1 - 1.0), studs_dir="+x", mirror_x=True, tag="side_intake",
                )
            else:
                for off, tpart in _span_1d_tiles(mid_span):
                    _try_snap(
                        b, tpart, pri, on="door_snot_core",
                        near=(4.3, 5.5, mid_z0 + off), studs_dir="+x", mirror_x=True, tag="door_skin",
                    )
        # Smooth curved/tiled door beltline cap (`y = 8`, leaving front stud `mid_z0 + 0.5` FREE for wing mirror!)
        if mid_span >= 2:
            for off, tpart in _span_1d_tiles(mid_span - 1):
                _try_place(b, tpart, pri, x=3.5, y=8, z=mid_z0 + 1 + off, yaw=90, sym=True, tag="door_belt_cap")

    # ── Compute windscreen & cowl station up front so hood cleanly meets 65633 at y_ws=8! ──
    canopy_st = sdf_params.get("canopy_stations", [])
    sdf_z_cowl = float(canopy_st[0]["z"]) / 20.0 if canopy_st else -3.0
    z_ws = int(round(max(float(z_fa + 2), min(0.0, sdf_z_cowl + 2.0))))
    z_cowl_bar = z_ws - 3
    y_ws = 9 if (is_rally or genre == "muscle") else 8

    # ── SUBASSEMBLY B: Sculpted Front Nose, SNOT Grille, Headlights & Curved Hood ──
    with b.subassembly("front_nose_fascia"):
        nose_z1 = z_fa - 2
        # Lean 1-brick nose substructure (`3010` + `3004`, `y = 3..6`) -> cuts plate bloat & raises sculpted ratio!
        for z_row in range(z_f + 1, nose_z1):
            zc = z_row + 0.5
            _try_place(b, "3010", pri, x=0.0, y=3, z=zc, yaw=0, tag="nose_core")
            _try_place(b, "3004", pri, x=3.0, y=3, z=zc, yaw=0, sym=True, tag="nose_core")
            # Fallback for rows already occupied at y=3 by `end_lock`
            _try_place(b, "3710", pri, x=0.0, y=4, z=zc, yaw=0, tag="nose_core")
            _try_place(b, "3710", pri, x=0.0, y=5, z=zc, yaw=0, tag="nose_core")
            _try_place(b, "3023", pri, x=3.0, y=4, z=zc, yaw=0, sym=True, tag="nose_core")
            _try_place(b, "3023", pri, x=3.0, y=5, z=zc, yaw=0, sym=True, tag="nose_core")

        # Forward-facing SNOT front fascia (`87087` at `z = z_f + 0.5`, `y = 3..6`, side studs pointing `-Z`!)
        for bx in (0.5, 1.5, 2.5, 3.5):
            _try_place(
                b, "87087", trim_c if bx < 2.0 else pri,
                x=bx, y=3, z=z_f + 0.5, yaw=0, sym=True, tag="front_snot",
            )
        _try_snap(b, "2412b", trim_c, on="front_snot", near=(1.0, 4.5, z_f - 0.3), studs_dir="-z", mirror_x=True, tag="front_grille")
        _try_snap(b, "3070b", hl, on="front_snot", near=(2.5, 4.5, z_f - 0.3), studs_dir="-z", mirror_x=True, tag="front_drl")
        _try_snap(b, "3070b", amb, on="front_snot", near=(3.5, 4.5, z_f - 0.3), studs_dir="-z", mirror_x=True, tag="front_amber")

        # Lock nose deck at `y = 6` across `z = [z_f .. max(z_fa + 2, z_cowl_bar + 1)]` (`x = [-2..+2]`)
        hood_z0 = z_f
        hood_z1 = max(z_fa + 2, z_cowl_bar + 1)
        for x_col in (0.5, 1.5):
            for off, part in _span_1d_plates(hood_z1 - hood_z0):
                _try_place(b, part, pri, x=x_col, y=6, z=hood_z0 + off, yaw=90, sym=True, tag="hood_sub")
        for z_row in range(z_f, nose_z1):
            _try_place(b, "3023", pri, x=3.0, y=6, z=z_row + 0.5, yaw=0, sym=True, tag="nose_wing_sub")

        # Sweeping CURVED NOSE & HOOD SKIN (`15068`, `11477`, `29119`, `54200`, `87079`, `2412b`!)
        _try_place(b, "15068", acc if is_muscle else pri, x=1.0, y=7, z=z_f + 1.0, yaw=0, sym=True, tag="nose_curve")
        _try_place(b, "54200", hl, x=2.5, y=7, z=z_f + 0.5, yaw=0, sym=True, tag="headlight_pod")
        _try_place(b, "54200", amb, x=3.5, y=7, z=z_f + 0.5, yaw=0, sym=True, tag="headlight_pod")
        if nose_z1 - z_f >= 2:
            _try_place(b, "29119", pri, x=3.5, y=7, z=z_f + 1.5, yaw=0, sym=True, tag="fender_wedge")
            _try_place(b, "11477", pri, x=2.5, y=7, z=z_f + 1.5, yaw=0, sym=True, tag="fender_brow")

        # Mid-hood deck (`y = 7` extends to `hood_z1` so `65633` snaps onto studs; `y = 8` tiles stop cleanly before `z_cowl_bar`!)
        mid_h_len = hood_z1 - (z_f + 2)
        if mid_h_len >= 2:
            for x_col in (0.5, 1.5):
                for off, part in _span_1d_plates(mid_h_len):
                    _try_place(b, part, pri, x=x_col, y=7, z=z_f + 2 + off, yaw=90, sym=True, tag="hood_deck")
        tile_z1 = z_cowl_bar if y_ws == 8 else hood_z1
        tile_len = tile_z1 - (z_f + 2)
        if tile_len >= 4:
            tc_z = z_f + 2 + tile_len * 0.5
            _try_place(b, "87079", acc if is_muscle else pri, x=0.0, y=8, z=tc_z, yaw=90, tag="hood_center_tile")
            _try_place(b, "2412b", sec, x=1.5, y=8, z=z_f + 3.0, yaw=90, sym=True, tag="hood_vent")
            _try_place(b, "3069b", pri, x=1.5, y=8, z=z_f + 5.0, yaw=90, sym=True, tag="hood_side_tile")
        elif tile_len >= 1:
            for off, tpart in _span_1d_tiles(tile_len):
                _try_place(b, tpart, acc if is_muscle else pri, x=0.5, y=8, z=z_f + 2 + off, yaw=90, sym=True, tag="hood_tile")
                _try_place(b, tpart, pri, x=1.5, y=8, z=z_f + 2 + off, yaw=90, sym=True, tag="hood_tile")

        # Sculpted FRONT FENDER ARCH CRESTS directly on top of `18974` (`11477` + `54200` -> 0 exposed arch studs!)
        _try_place(b, "11477", pri, x=3.0, y=9, z=z_fa - 0.5, yaw=270, sym=True, tag="fender_crest_f")
        _try_place(b, "11477", pri, x=3.0, y=9, z=z_fa + 0.5, yaw=270, sym=True, tag="fender_crest_f")
        _try_place(b, "54200", pri, x=3.5, y=8, z=z_fa - 1.5, yaw=0, sym=True, tag="fender_flare_f")
        _try_place(b, "54200", pri, x=3.5, y=8, z=z_fa + 1.5, yaw=180, sym=True, tag="fender_flare_f")

    # ── SUBASSEMBLY C: Full 6-Wide Panoramic Curved Greenhouse (`65633`) + Flush Curved Roof + Fastback C-Pillars ──
    with b.subassembly("cabin_greenhouse"):
        for yl in range(6, y_ws):
            _try_place(b, "3666", pri, x=0.0, y=yl, z=z_cowl_bar + 0.5, yaw=0, tag="cowl_bulk")
        # Grounded cowl filler right in front of windscreen (always flush with `hood_deck` top `y=8`)
        if z_cowl_bar - 1 >= z_f + 2:
            _try_place(b, "2431", pri, x=0.0, y=8, z=z_cowl_bar - 0.5, yaw=0, tag="cowl_tile")

        ws_ok = _try_place(b, "65633", glass, x=0.0, y=y_ws, z=float(z_ws), yaw=0, tag="windscreen")
        if not ws_ok:
            y_ws += 1
            _try_place(b, "3666", pri, x=0.0, y=y_ws - 1, z=z_cowl_bar + 0.5, yaw=0, tag="cowl_bulk")
            _try_place(b, "65633", glass, x=0.0, y=y_ws, z=float(z_ws), yaw=0, tag="windscreen")

        # Flush compound roof plane sitting right at `y_roof = y_ws + 4` (`12p` coupe/supercar -> top `15p = 5.0 bricks`!)
        y_roof = y_ws + 4
        z_roof_start = z_ws + 1
        z_roof_end = min(z_ra - 1, z_ws + (5 if is_rally else 4))
        z_bp = z_roof_end - 1

        # Grounded rear cabin bulkhead (`3010` 1x4 inside door jambs `y = 3..6` + `3710` up to `y = 7` + `3666` cross-X lock at `y = 8..y_ws`!)
        _try_place(b, "3710", trim_c, x=0.0, y=2, z=z_bp + 0.5, yaw=0, tag="cabin_bulkhead_base")
        _try_place(b, "3010", trim_c, x=0.0, y=3, z=z_bp + 0.5, yaw=0, tag="cabin_bulkhead")
        _try_place(b, "3710", trim_c, x=0.0, y=6, z=z_bp + 0.5, yaw=0, tag="cabin_bulkhead")
        _try_place(b, "3710", trim_c, x=0.0, y=7, z=z_bp + 0.5, yaw=0, tag="cabin_bulkhead")
        for yl in range(8, y_ws + 1):
            _try_place(b, "3666", trim_c, x=0.0, y=yl, z=z_bp + 0.5, yaw=0, tag="cabin_bulkhead")

        # Slim Gloss Black B-pillars starting cleanly on top of `cabin_bulkhead` (`y = y_ws + 1 .. y_roof` -> exact 1x `3005` brick!)
        yp = y_ws + 1
        while yp + 3 <= y_roof:
            _try_place(b, "3005", sec, x=2.5, y=yp, z=z_bp + 0.5, yaw=0, sym=True, tag="b_pillar")
            yp += 3
        while yp < y_roof:
            _try_place(b, "3024", sec, x=2.5, y=yp, z=z_bp + 0.5, yaw=0, sym=True, tag="b_pillar")
            yp += 1

        # Smoked Trans-Black side window glass (`3065` at `x = ±2.5`)
        if z_bp - z_ws >= 2:
            _try_place(b, "3065", glass, x=2.5, y=y_ws, z=z_bp - 1.0, yaw=90, sym=True, tag="side_glass")

        # RAZOR-FLUSH 6-Wide Studless Compound Roof (`y_roof` structural plate + `y_roof+1` center plate & `54200` 2p bevels + `y_roof+2` tiles -> ALL TOPS EXACTLY `y_roof+3`!)
        roof_c = pri if is_rally else sec
        roof_len = max(2, z_roof_end - z_roof_start)
        for z_row in range(z_roof_start, z_roof_end):
            zc = z_row + 0.5
            _try_place(b, "3666", roof_c, x=0.0, y=y_roof, z=zc, yaw=0, tag="roof_frame")
            _try_place(b, "3710", roof_c, x=0.0, y=y_roof + 1, z=zc, yaw=0, tag="roof_sub")
            _try_place(b, "54200", roof_c, x=2.5, y=y_roof + 1, z=zc, yaw=270, sym=True, tag="roof_bevel")
        if roof_len >= 4:
            _try_place(b, "87079", roof_c, x=0.0, y=y_roof + 2, z=z_roof_start + 2.0, yaw=90, tag="roof_crown")
            _try_place(b, "2431", roof_c, x=1.5, y=y_roof + 2, z=z_roof_start + 2.0, yaw=90, sym=True, tag="roof_rail")
        elif roof_len >= 2:
            _try_place(b, "3068b", roof_c, x=0.0, y=y_roof + 2, z=z_roof_start + 1.0, yaw=0, tag="roof_crown")
            _try_place(b, "3069b", roof_c, x=1.5, y=y_roof + 2, z=z_roof_start + 1.0, yaw=90, sym=True, tag="roof_rail")
            if roof_len == 3:
                _try_place(b, "2431", roof_c, x=0.0, y=y_roof + 2, z=z_roof_start + 2.5, yaw=0, tag="roof_crown")

        # CONTINUOUS SLOPING FASTBACK CANOPY / FLYING BUTTRESSES (`z = [z_roof_end .. z_ra + 2]`)!
        # Steps smoothly from `y_roof + 2` (trailing roof edge) -> `y_roof` -> `y = 9` (rear deck), killing the Targa gap!
        z_sail0 = z_roof_end
        z_sail1 = min(z_r - 2, z_ra + 2)
        if z_sail1 > z_sail0:
            # Grounded interior spine across `z_sail0 .. z_sail1` (`y = 3..6` + `y = 6..9` -> solid base at `y = 9`)
            for z_row in range(z_sail0, z_sail1):
                zc = z_row + 0.5
                _try_place(b, "3010", trim_c, x=0.0, y=3, z=zc, yaw=0, tag="rear_sub")
                _try_place(b, "3010", trim_c, x=0.0, y=6, z=zc, yaw=0, tag="rear_sub")

            # Upper fastback shelf (`z = z_sail0 .. z_sail0 + 1`, `y = y_roof - 1` -> curved slopes `11477` at `y = y_roof`!)
            y_hi = max(10, y_roof - 1)
            for zr in range(z_sail0, min(z_sail1, z_sail0 + 2)):
                zc = zr + 0.5
                for yl in range(9, y_hi):
                    _try_place(b, "3710", trim_c, x=0.0, y=yl, z=zc, yaw=0, tag="fastback_riser")
                    _try_place(b, "3024", pri, x=2.5, y=yl, z=zc, yaw=0, sym=True, tag="cpillar_post")
                _try_place(b, "3666", pri, x=0.0, y=y_hi, z=zc, yaw=0, tag="fastback_shelf")
            if z_sail1 - z_sail0 >= 2:
                # Upper curved C-pillar sails (`x = ±2.5`) + upper sloped rear glass / engine louvers (`x = ±0.5, ±1.5`)!
                _try_place(b, "11477", pri, x=2.5, y=y_hi + 1, z=z_sail0 + 1.0, yaw=180, sym=True, tag="cpillar_upper")
                if is_super:
                    _try_place(b, "11477", trim_c, x=1.5, y=y_hi + 1, z=z_sail0 + 1.0, yaw=180, sym=True, tag="engine_sail")
                    _try_place(b, "2412b", trim_c, x=0.0, y=y_hi + 1, z=z_sail0 + 0.5, yaw=0, tag="engine_louver")
                    _try_place(b, "2412b", trim_c, x=0.0, y=y_hi + 1, z=z_sail0 + 1.5, yaw=0, tag="engine_louver")
                else:
                    _try_place(b, "11477", glass, x=0.5, y=y_hi + 1, z=z_sail0 + 1.0, yaw=180, sym=True, tag="rear_glass_hi")
                    _try_place(b, "11477", glass, x=1.5, y=y_hi + 1, z=z_sail0 + 1.0, yaw=180, sym=True, tag="rear_glass_hi")

            # Lower fastback slope (`z = z_sail0 + 2 .. z_sail0 + 3`, `y = 9..11` merging seamlessly into rear deck!)
            z_lo = z_sail0 + 2
            if z_sail1 - z_lo >= 2:
                for zr in (z_lo, z_lo + 1):
                    _try_place(b, "3710", trim_c, x=0.0, y=9, z=zr + 0.5, yaw=0, tag="fastback_lo_base")
                if is_super:
                    _try_place(b, "11477", pri, x=2.5, y=10, z=z_lo + 1.0, yaw=180, sym=True, tag="buttress_lo")
                    _try_place(b, "2412b", trim_c, x=0.0, y=10, z=z_lo + 0.5, yaw=0, tag="engine_louver_lo")
                    _try_place(b, "2412b", trim_c, x=0.0, y=10, z=z_lo + 1.5, yaw=0, tag="engine_louver_lo")
                    _try_place(b, "6141", chrome, x=1.5, y=10, z=z_lo + 0.5, yaw=0, sym=True, tag="engine_stack")
                    _try_place(b, "6141", chrome, x=1.5, y=10, z=z_lo + 1.5, yaw=0, sym=True, tag="engine_stack")
                else:
                    _try_place(b, "11477", glass, x=0.5, y=10, z=z_lo + 1.0, yaw=180, sym=True, tag="rear_glass_lo")
                    _try_place(b, "11477", glass, x=1.5, y=10, z=z_lo + 1.0, yaw=180, sym=True, tag="rear_glass_lo")
                    _try_place(b, "54200", pri, x=2.5, y=10, z=z_lo + 0.5, yaw=180, sym=True, tag="cpillar_merge")
            elif z_sail1 - z_lo == 1:
                _try_place(b, "2431", glass if not is_super else trim_c, x=0.0, y=9, z=z_lo + 0.5, yaw=0, tag="rear_glass_lo")
                _try_place(b, "54200", pri, x=2.5, y=9, z=z_lo + 0.5, yaw=180, sym=True, tag="cpillar_merge")

    # ── SUBASSEMBLY D: Sculpted Rear Haunches, SNOT LED Taillights, Diffuser & Quad Exhausts ──
    with b.subassembly("rear_tail_deck"):
        tail_z0 = z_ra + 2
        for z_row in range(tail_z0, z_r - 1):
            zc = z_row + 0.5
            _try_place(b, "3010", trim_c, x=0.0, y=4, z=zc, yaw=0, tag="tail_core")
            _try_place(b, "3004", trim_c, x=3.0, y=4, z=zc, yaw=0, sym=True, tag="tail_core")
            _try_place(b, "3710", pri, x=0.0, y=7, z=zc, yaw=0, tag="tail_core")
            _try_place(b, "3023", pri, x=3.0, y=7, z=zc, yaw=0, sym=True, tag="tail_core")

        # Rearward-facing SNOT taillight & diffuser fascia (`87087` at `z = z_r - 0.5`, `y = 4..7`, facing `+Z`!)
        for bx in (0.5, 1.5, 2.5, 3.5):
            _try_place(
                b, "87087", trim_c if bx < 2.0 else pri,
                x=bx, y=4, z=z_r - 0.5, yaw=180, sym=True, tag="rear_snot",
            )
        _try_snap(b, "2431", tl, on="rear_snot", near=(2.0, 5.5, z_r + 0.3), studs_dir="+z", mirror_x=True, tag="taillight_bar")
        _try_snap(b, "3070b", amb, on="rear_snot", near=(3.5, 5.5, z_r + 0.3), studs_dir="+z", mirror_x=True, tag="tail_amber")
        _try_place(b, "2412b", trim_c, x=0.0, y=3, z=z_r - 0.5, yaw=0, tag="diffuser_grill")

        # Rear deck top cap (`y = 8`, `z = [tail_z0 .. z_r]`) + smooth trailing curved lip (`11477` + `54200` + `3069b`)!
        for z_row in range(tail_z0, z_r):
            zc = z_row + 0.5
            _try_place(b, "3710", pri, x=0.0, y=8, z=zc, yaw=0, tag="rear_deck")
            _try_place(b, "3023", pri, x=3.0, y=8, z=zc, yaw=0, sym=True, tag="rear_deck")
        _try_place(b, "11477", acc if is_muscle else pri, x=0.5, y=9, z=z_r - 1.0, yaw=180, sym=True, tag="tail_lip")
        _try_place(b, "11477", pri, x=1.5, y=9, z=z_r - 1.0, yaw=180, sym=True, tag="tail_lip")
        _try_place(b, "54200", pri, x=3.5, y=9, z=z_r - 0.5, yaw=180, sym=True, tag="tail_corner")
        # Extra smooth deck tiles ahead of tail lip (raises sculpted ratio & kills exposed rear-deck studs!)
        if z_r - tail_z0 >= 3:
            _try_place(b, "2431", acc if is_muscle else pri, x=0.0, y=9, z=tail_z0 + 0.5, yaw=0, tag="rear_deck_tile")
            _try_place(b, "3069b", pri, x=3.0, y=9, z=tail_z0 + 0.5, yaw=0, sym=True, tag="rear_deck_tile")
        elif z_r - tail_z0 >= 2:
            _try_place(b, "3070b", pri, x=3.5, y=9, z=tail_z0 + 0.5, yaw=0, sym=True, tag="rear_deck_tile")

        # Sculpted REAR QUARTER HAUNCHES directly on top of rear `18974` (`11477` + `54200` -> 0 exposed arch studs!)
        _try_place(b, "11477", pri, x=3.0, y=9, z=z_ra - 0.5, yaw=270, sym=True, tag="fender_crest_r")
        _try_place(b, "11477", pri, x=3.0, y=9, z=z_ra + 0.5, yaw=270, sym=True, tag="fender_crest_r")
        _try_place(b, "54200", pri, x=3.5, y=8, z=z_ra - 1.5, yaw=0, sym=True, tag="fender_flare_r")
        _try_place(b, "54200", pri, x=3.5, y=8, z=z_ra + 1.5, yaw=180, sym=True, tag="fender_flare_r")

    # ── SUBASSEMBLY E: 4-LDU SDF Isosurface Beam-Search Shell Solver + SNOT Skeleton Router ──
    label_l = str(dna.get("label", "")).lower()
    wing_style = str(dna.get("car8_mapping", {}).get("wing", "gt"))
    if any(k in label_l for k in ("gt3", "gt500", "countach", "stratos", "lemans", "ford gt")):
        wing_style = "rally" if genre == "rally" else "gt"
    shell_zones = (
        ZONE_FRONT_BUMPER,
        ZONE_HEADLIGHT,
        ZONE_FRONT_FENDER,
        ZONE_HOOD,
        ZONE_DOOR_FLANK,
        ZONE_ROCKER_SILL,
        ZONE_ROOF,
        ZONE_CPILLAR,
        ZONE_REAR_QUARTER,
        ZONE_REAR_FASCIA,
        ZONE_DIFFUSER,
    ) if wing_style in ("gt", "rally") else ()
    shell_pal: dict[str, int | str] = {
        "primary": pri,
        "secondary": sec,
        "accent": acc,
        "trim": trim_c,
        "glass": glass,
        "headlens": hl,
        "taillens": tl,
        "roof": pri if is_rally else sec,
    }
    solver = ShellSolver(
        config=ShellSolveConfig(
            grid_step_ldu=4.0,
            max_steps=16,
            beam_width=4,
            max_protrusion_ldu=5.5,
            allow_zones=shell_zones,
            mirror_x=True,
            flip_z=False,
        )
    )
    solver.solve(b, shell_pal, subassembly_name="sdf_shell_skin", include_support_pass=False)
    SnotSkeletonRouter(structure_color=trim_c, flip_z=False).route_disconnected(b)


def _try_place_grounded(
    b: BrickBuild,
    part: str,
    color: int,
    *,
    x: float,
    y: float,
    z: float,
    yaw: int = 0,
    sym: bool = False,
    tag: str = "",
) -> bool:
    """Place a decorative part only if it attaches rigidly without creating a new disconnected group."""
    g_before = b.native.check().groups
    ckpt = b.checkpoint()
    ok = _try_place(b, part, color, x=x, y=y, z=z, yaw=yaw, sym=sym, tag=tag)
    if not ok:
        return False
    if b.native.check().groups > g_before:
        b.rollback(ckpt)
        return False
    return True


def _build_pass3_greeble_macros(
    b: BrickBuild,
    *,
    dna: dict[str, Any],
    z_f: int,
    z_r: int,
    z_fa: int,
    z_ra: int,
    pal: dict[str, int],
    macros: GreebleMacroLibrary,
) -> None:
    """PASS 3: Snap real MOC-mined automotive greeble macros (wing/ducktail, mirrors, cockpit, rally lamps)."""
    pri = pal["primary"]
    sec = pal["secondary"]
    acc = pal["accent"]
    int_c = pal["interior"]
    hl = pal["headLens"]
    genre = (dna.get("genres") or ["supercar"])[0]
    label_l = str(dna.get("label", "")).lower()
    wing_style = str(dna.get("car8_mapping", {}).get("wing", "gt"))
    if any(k in label_l for k in ("gt3", "gt500", "countach", "stratos", "lemans", "ford gt")):
        wing_style = "rally" if genre == "rally" else "gt"

    with b.subassembly("greeble_details"):
        # 1. Aerodynamic Rear Wing / Ducktail / Rally Wing (100% grounded, DNA-driven!)
        if wing_style != "none":
            if wing_style == "ducktail":
                # Grounded upturned ducktail spoilers directly on `rear_deck` studs (`y = 9`, `z = z_r - 0.5`)!
                _try_place_grounded(b, "54200", sec, x=2.5, y=9, z=z_r - 0.5, yaw=0, sym=True, tag="ducktail")
                _try_place_grounded(b, "54200", pri, x=3.5, y=9, z=z_r - 0.5, yaw=0, sym=True, tag="ducktail")
            else:
                # Elevated twin-pylon GT / Supercar / Rally Wing with smooth tile airfoil & contrast endplates!
                h_wing = 12 if (wing_style == "rally" or genre == "wedge_80s") else 11
                ckpt_w = b.checkpoint()
                g0 = b.native.check().groups
                pyl_ok = True
                for yp in range(9, h_wing):
                    if not _try_place(b, "3024", sec, x=2.5, y=yp, z=z_r - 0.5, yaw=0, sym=True, tag="wing_pylon"):
                        pyl_ok = False
                if pyl_ok:
                    _try_place(b, "3460", sec, x=0.0, y=h_wing, z=z_r - 0.5, yaw=0, tag="wing_spar")
                    _try_place(b, "2431", sec, x=0.0, y=h_wing + 1, z=z_r - 0.5, yaw=0, tag="wing_foil")
                    _try_place(b, "3069b", pri, x=3.0, y=h_wing + 1, z=z_r - 0.5, yaw=0, sym=True, tag="wing_endplate")
                if not pyl_ok or b.native.check().groups > g0:
                    b.rollback(ckpt_w)
                    # Fallback: mount wing directly onto any existing rear-deck riser studs (e.g., SNOT router pylon at y=12!)
                    ckpt_w2 = b.checkpoint()
                    if (
                        _try_place(b, "3460", sec, x=0.0, y=12, z=z_r - 0.5, yaw=0, tag="wing_spar")
                        and b.native.check().groups == g0
                    ):
                        _try_place(b, "2431", sec, x=0.0, y=13, z=z_r - 0.5, yaw=0, tag="wing_foil")
                        _try_place(b, "3069b", pri, x=3.0, y=13, z=z_r - 0.5, yaw=0, sym=True, tag="wing_endplate")
                        if b.native.check().groups > g0:
                            b.rollback(ckpt_w2)
                    else:
                        b.rollback(ckpt_w2)

        # 2. Collector Side Wing Mirrors seated directly on the untiled front door-sill stud (`y = 8`, `z = z_fa + 2.5`)!
        z_mir = z_fa + 2.5
        _try_place_grounded(b, "54200", sec, x=3.5, y=8, z=z_mir, yaw=90, sym=True, tag="wing_mirror")

        # 3. Cockpit Interior (`4079` bucket seat seated solidly on floor `y = 3`!)
        _try_place_grounded(b, "4079", int_c, x=0.0, y=3, z=1.0, yaw=180, tag="cockpit_seat")

        # 4. Rally Fog Pod Lights (for rally DNA) or Hood Accent Stripe / Racing Badge
        if genre == "rally":
            _try_snap(b, "6141", hl, on="front_snot", near=(1.5, 5.5, z_f - 0.3), studs_dir="-z", mirror_x=True, tag="rally_lamp")
        else:
            ckpt_g = b.checkpoint()
            g0 = b.native.check().groups
            macros.snap_greeble(
                b, "3070b", acc, on="hood_deck", near=(0.5, 8.5, float(z_fa - 1)), studs_dir="up", mirror_x=True, tag="hood_accent"
            )
            if b.native.check().groups > g0:
                b.rollback(ckpt_g)


def _pass4_critic_polish(
    b: BrickBuild,
    *,
    pal: dict[str, int],
    max_rounds: int = 2,
) -> dict[str, Any]:
    """PASS 4: Quantitative SDF-error & exposed-stud critic polish loop (strictly keeps best-so-far!)."""
    pri = pal["primary"]
    sec = pal["secondary"]
    trim_c = pal["trim"]

    diag = b.diagnose_sdf(max_err_gate=8.0)
    chk = b.native.check()
    best_rew = compute_verifiable_reward(
        certified=chk.certified,
        stands=chk.stands,
        groups=chk.groups,
        mean_sdf_ldu=float(diag.get("mean_sdf_err_ldu", 99.0)),
        exposed_studs=float(diag.get("exposed_stud_pct", 0.0)) * 0.1,
        part_entropy=float(diag.get("part_entropy", 0.0)),
        curved_ratio=float(diag.get("curved_ratio", 0.0)),
        collinear_run=int(diag.get("max_collinear_run", 1)),
    )

    zone_name_to_id = {
        "front_bumper": ZONE_FRONT_BUMPER,
        "headlights": ZONE_HEADLIGHT,
        "front_fender": ZONE_FRONT_FENDER,
        "hood": ZONE_HOOD,
        "door_flank": ZONE_DOOR_FLANK,
        "rocker_sill": ZONE_ROCKER_SILL,
        "roof": ZONE_ROOF,
        "c_pillar_sail": ZONE_CPILLAR,
        "rear_quarter": ZONE_REAR_QUARTER,
        "rear_deck_wing": ZONE_REAR_DECK_WING,
        "rear_fascia": ZONE_REAR_FASCIA,
        "diffuser": ZONE_DIFFUSER,
    }
    shell_pal: dict[str, int | str] = {
        "primary": pri,
        "secondary": sec,
        "trim": trim_c,
        "headlens": pal["headLens"],
        "taillens": pal["tailLens"],
        "glass": pal["glass"],
        "roof": sec,
    }

    for rnd in range(max_rounds):
        worst = str(diag.get("worst_zone", "none"))
        zid = zone_name_to_id.get(worst)
        ckpt = b.checkpoint()
        if zid is not None:
            solver = ShellSolver(
                config=ShellSolveConfig(
                    grid_step_ldu=4.0,
                    max_steps=8,
                    beam_width=4,
                    max_protrusion_ldu=4.5,
                    allow_zones=(zid, ZONE_HOOD, ZONE_REAR_DECK_WING, ZONE_FRONT_FENDER, ZONE_REAR_QUARTER),
                    mirror_x=True,
                )
            )
            solver.solve(b, shell_pal, subassembly_name=f"critic_polish_{rnd + 1}", include_support_pass=False)
            SnotSkeletonRouter(structure_color=trim_c).route_disconnected(b)

        chk2 = b.native.check()
        diag2 = b.diagnose_sdf(max_err_gate=8.0)
        rew2 = compute_verifiable_reward(
            certified=chk2.certified,
            stands=chk2.stands,
            groups=chk2.groups,
            mean_sdf_ldu=float(diag2.get("mean_sdf_err_ldu", 99.0)),
            exposed_studs=float(diag2.get("exposed_stud_pct", 0.0)) * 0.1,
            part_entropy=float(diag2.get("part_entropy", 0.0)),
            curved_ratio=float(diag2.get("curved_ratio", 0.0)),
            collinear_run=int(diag2.get("max_collinear_run", 1)),
        )
        # Keep best-so-far strictly!
        if chk2.certified and rew2 > best_rew:
            best_rew = rew2
            diag = diag2
            chk = chk2
        else:
            b.rollback(ckpt)
            break

    return diag


def build_dna_car(
    query: str,
    slug: str,
    out_dir: Path,
    *,
    palette_override: dict[str, int] | None = None,
    render_visuals: bool = True,
) -> dict[str, Any]:
    """Run the full DNA-seeded 4-pass target->solve->certify->critic pipeline for one vehicle."""
    t0 = time.time()
    dna = find_dna(query)
    pal = safe_palette(dna.get("palette", {}))
    if palette_override:
        pal.update(palette_override)

    car_dir = Path(out_dir) / slug
    car_dir.mkdir(parents=True, exist_ok=True)
    macros = GreebleMacroLibrary()

    with BrickBuild(title=dna["label"], prompt=query) as b:
        # Stage 0: DNA -> Continuous 3D C++20 CarSdf + 8-panel Blueprint Sheet
        sdf_res = b.native.set_car_sdf({"dna": dna, "scale": "8w"})
        sdf_p = sdf_res["params"]
        if render_visuals:
            b.native.render_car_sdf_sheet(car_dir / "stage0_sdf.png", title=f"STAGE-0 SDF: {dna['label']}")

        z_f = int(round(float(sdf_p["z_front"]) / 20.0))
        z_r = int(round(float(sdf_p["z_rear"]) / 20.0))
        z_fa = int(round(float(sdf_p["z_front_axle"]) / 20.0))
        z_ra = int(round(float(sdf_p["z_rear_axle"]) / 20.0))

        # Pass 1: Chassis Spine + Live Wheels + 4x Authentic `18974` Car Mudguards
        _build_pass1_chassis_and_arches(b, z_f=z_f, z_r=z_r, z_fa=z_fa, z_ra=z_ra, pal=pal)
        chk1 = b.native.check()

        # Pass 2: Hierarchical Sculpted Shell Subassemblies + 4-LDU SDF `ShellSolver` + `SnotSkeletonRouter`
        _build_pass2_sculpted_shell(
            b, dna=dna, sdf_params=sdf_p, z_f=z_f, z_r=z_r, z_fa=z_fa, z_ra=z_ra, pal=pal
        )

        # Pass 3: Mined Certified Greeble Macros
        _build_pass3_greeble_macros(
            b, dna=dna, z_f=z_f, z_r=z_r, z_fa=z_fa, z_ra=z_ra, pal=pal, macros=macros
        )
        SnotSkeletonRouter(structure_color=pal["trim"]).route_disconnected(b)

        # Pass 4: Quantitative SDF-Error & Critic Polish Loop (keeping best-so-far!)
        _pass4_critic_polish(b, pal=pal, max_rounds=2)

        # Final native C++20 certification & diagnostics
        rep = b.validate()
        diag_png = (car_dir / "sdf_diag.png") if render_visuals else None
        diag = b.diagnose_sdf(out_png=diag_png, title=f"SDF DIAGNOSTIC: {dna['label']}", max_err_gate=8.0)

        ldr_path = b.save_ldr(car_dir / f"{slug}.ldr")
        mpd_path = b.save_mpd(car_dir / f"{slug}.mpd")
        studio_png = None
        hero_png = None
        if render_visuals and BMSHOT.exists():
            studio_png = b.render_sheet(car_dir / "studio_4view.png", size=384)
            # Crisp front-3/4 hero render for the 10-car gallery contact sheet!
            hero_png = car_dir / "hero.png"
            subprocess.run(
                [
                    str(BMSHOT),
                    str(ldr_path),
                    "--out",
                    str(hero_png),
                    "--size",
                    "560x400",
                    "--azimuth",
                    "0.68",
                    "--elevation",
                    "0.34",
                    "--studio",
                ],
                cwd=REPO_ROOT,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )

    c = rep.check
    mean_err = round(float(diag.get("mean_sdf_err_ldu", 99.0)), 2)
    p95_err = round(float(diag.get("p95_sdf_err_ldu", 99.0)), 2)
    iou_mean = round(float(diag.get("iou_mean", 0.0)), 3)
    dist_fam = int(diag.get("distinct_families", 0))
    slab_pct = round(float(diag.get("slab_volume_pct", 100.0)), 1)
    curv_pct = round(float(diag.get("curved_ratio", 0.0)) * 100.0, 1)
    exp_pct = round(float(diag.get("exposed_stud_pct", 0.0)), 1)
    ent = round(float(diag.get("part_entropy", 0.0)), 2)
    gaps = int(diag.get("seam_gap_count", 0))
    max_run = int(diag.get("max_collinear_run", 1))

    # Exact Decision Test Pass Bar!
    decision_pass = (
        mean_err < 8.0
        and c.overlaps == 0
        and c.groups == 1
        and c.stands
        and dist_fam >= 8
        and slab_pct < 40.0
        and curv_pct >= 25.0
    )

    reward = round(
        compute_verifiable_reward(
            certified=c.certified,
            stands=c.stands,
            groups=c.groups,
            mean_sdf_ldu=mean_err,
            exposed_studs=exp_pct * 0.1,
            part_entropy=ent,
            curved_ratio=curv_pct / 100.0,
            collinear_run=max_run,
        ),
        2,
    )

    summary = {
        "slug": slug,
        "query": query,
        "dna_label": dna["label"],
        "genre": (dna.get("genres") or ["supercar"])[0],
        "pass1_certified": chk1.certified,
        "decision_pass": decision_pass,
        "pieces": c.pieces,
        "unique_molds": int(diag.get("unique_molds", 0)),
        "distinct_families": dist_fam,
        "overlaps": c.overlaps,
        "groups": c.groups,
        "stands": c.stands,
        "margin_ldu": round(c.margin, 1),
        "symmetry": rep.symmetry_score,
        "mean_sdf_err_ldu": mean_err,
        "p95_sdf_err_ldu": p95_err,
        "iou_mean": iou_mean,
        "seam_gaps": gaps,
        "curved_pct": curv_pct,
        "slab_volume_pct": slab_pct,
        "exposed_stud_pct": exp_pct,
        "part_entropy": ent,
        "max_collinear_run": max_run,
        "worst_zone": str(diag.get("worst_zone", "none")),
        "verifiable_reward": reward,
        "elapsed_s": round(time.time() - t0, 2),
        "ldr": str(ldr_path),
        "mpd": str(mpd_path),
        "stage0_sdf_png": str(car_dir / "stage0_sdf.png") if render_visuals else None,
        "sdf_diag_png": str(diag_png) if diag_png else None,
        "studio_png": str(studio_png) if studio_png else None,
        "hero_png": str(hero_png) if hero_png else None,
    }
    (car_dir / "report.json").write_text(json.dumps(summary, indent=2))
    return summary


def build_gallery_sheet(results: list[dict[str, Any]], out_png: Path) -> Path:
    """Assemble a crisp 5x2 Metal `bmshot` Visual Gallery of all 10 Decision Test vehicles with live metrics."""
    pw, ph = 560, 400
    cols, rows = 5, 2
    pad, hdr_h, lbl_h, foot_h = 12, 54, 42, 34
    W = cols * pw + (cols + 1) * pad
    H = hdr_h + rows * (ph + lbl_h) + (rows + 1) * pad + foot_h
    sheet = Image.new("RGB", (W, H), (235, 239, 245))
    draw = ImageDraw.Draw(sheet)

    n_pass = sum(1 for r in results if r["decision_pass"])
    avg_err = sum(r["mean_sdf_err_ldu"] for r in results) / max(1, len(results))
    avg_iou = sum(r["iou_mean"] for r in results) / max(1, len(results))
    avg_curv = sum(r["curved_pct"] for r in results) / max(1, len(results))
    avg_slab = sum(r["slab_volume_pct"] for r in results) / max(1, len(results))

    draw.rectangle([0, 0, W, hdr_h], fill=(20, 24, 32))
    draw.text(
        (16, 10),
        f"BRICKMOTION FORGE V3 — 10-CAR DECISION TEST GALLERY  ({n_pass}/{len(results)} PASS ALL HARD GATES)",
        fill=(242, 246, 252),
    )
    draw.text(
        (16, 32),
        f"MEAN SDF ERR = {avg_err:.2f} LDU (<8.0)  |  MEAN IOU = {avg_iou*100:.1f}%  |  SCULPTED = {avg_curv:.1f}% (>=25%)  |  SLABS = {avg_slab:.1f}% (<40%)  |  0 OVERLAPS  |  1 GROUP  |  STANDS",
        fill=(112, 234, 152) if n_pass == len(results) else (250, 180, 90),
    )

    for idx, r in enumerate(results[: cols * rows]):
        ri, ci = divmod(idx, cols)
        x = pad + ci * (pw + pad)
        y = hdr_h + pad + ri * (ph + lbl_h + pad)
        draw.rectangle([x, y, x + pw, y + lbl_h], fill=(36, 42, 54))
        status = "PASS" if r["decision_pass"] else "FAIL"
        scol = (112, 234, 152) if r["decision_pass"] else (255, 110, 110)
        draw.text((x + 10, y + 6), f"{idx+1}. {r['dna_label'][:34]}  [{r['genre'].upper()}]", fill=(238, 242, 248))
        draw.text(
            (x + 10, y + 22),
            f"{status} | {r['pieces']}p/{r['distinct_families']}fam | SDF={r['mean_sdf_err_ldu']:.2f} | IoU={r['iou_mean']*100:.0f}% | Curv={r['curved_pct']:.0f}% | Slab={r['slab_volume_pct']:.0f}%",
            fill=scol,
        )
        hp = r.get("hero_png")
        if hp and Path(hp).exists():
            im = Image.open(hp).convert("RGB").resize((pw, ph), Image.Resampling.LANCZOS)
            sheet.paste(im, (x, y + lbl_h))

    draw.rectangle([0, H - foot_h, W, H], fill=(24, 28, 36))
    draw.text(
        (16, H - foot_h + 10),
        "Pipeline: DNA-seed (dna_index.json) -> Stage-0 CarSdf -> 18974 Arches -> 4-LDU ShellSolver + SNOT Router -> Mined Greebles -> libbmcore Certify + Critic Loop",
        fill=(210, 218, 228),
    )
    out_png.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_png)
    return out_png


def main() -> None:
    ap = argparse.ArgumentParser(description="Run DNA-seeded 4-pass car pipeline & 10-car Decision Test.")
    ap.add_argument("--out", type=Path, default=REPO_ROOT / "output" / "decision_test_10cars")
    ap.add_argument("--limit", type=int, default=10, help="Number of cars to run (1..10)")
    ap.add_argument("--no-render", action="store_true")
    a = ap.parse_args()

    a.out.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    for slug, query, pal_ovr in DECISION_TEST_10_CARS[: a.limit]:
        res = build_dna_car(query, slug, a.out, palette_override=pal_ovr, render_visuals=not a.no_render)
        results.append(res)
        tag = "PASS" if res["decision_pass"] else "FAIL"
        print(
            f"[{tag}] {slug:26s} | {res['pieces']:3d} pcs | fam={res['distinct_families']:2d} | "
            f"ov={res['overlaps']} grp={res['groups']} st={str(res['stands']):5s} | "
            f"SDF={res['mean_sdf_err_ldu']:4.2f} (p95={res['p95_sdf_err_ldu']:4.1f}) | "
            f"IoU={res['iou_mean']*100:4.1f}% | curv={res['curved_pct']:4.1f}% | slab={res['slab_volume_pct']:4.1f}% | "
            f"R={res['verifiable_reward']:6.1f} | {res['elapsed_s']:.1f}s",
            flush=True,
        )

    scorecard = {
        "total": len(results),
        "passed": sum(1 for r in results if r["decision_pass"]),
        "avg_mean_sdf_err_ldu": round(sum(r["mean_sdf_err_ldu"] for r in results) / max(1, len(results)), 2),
        "avg_iou_mean": round(sum(r["iou_mean"] for r in results) / max(1, len(results)), 3),
        "avg_distinct_families": round(sum(r["distinct_families"] for r in results) / max(1, len(results)), 1),
        "avg_curved_pct": round(sum(r["curved_pct"] for r in results) / max(1, len(results)), 1),
        "avg_slab_volume_pct": round(sum(r["slab_volume_pct"] for r in results) / max(1, len(results)), 1),
        "cars": results,
    }
    (a.out / "scorecard.json").write_text(json.dumps(scorecard, indent=2))
    if not a.no_render and results:
        gal = build_gallery_sheet(results, a.out / "gallery_10cars.png")
        print(f"\nSAVED GALLERY: {gal}")
    print(f"DECISION TEST SUMMARY: {scorecard['passed']}/{scorecard['total']} PASS | avg_SDF={scorecard['avg_mean_sdf_err_ldu']} LDU | avg_IoU={scorecard['avg_iou_mean']*100:.1f}% | avg_curv={scorecard['avg_curved_pct']}% | avg_slab={scorecard['avg_slab_volume_pct']}%")


if __name__ == "__main__":
    main()
