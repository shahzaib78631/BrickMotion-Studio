#!/usr/bin/env python3
"""BrickMotion Forge v3 — Layer 2B: Empirical Part-Usage & Visual Idiom Atlas Miner.

Directly solves: "not knowing how a part can be used, where to utilize it, how to orient
and mount it, and what visual look it creates."

Mines ALL 309+ real Studio `.io`/`.mpd`/`.ldr` MOCs in `/Users/mac/Projects/BrickMotion-Data/MOC/cars8`
plus collector reference MOCs (e.g. MOC-249159 The Big Cossie) to build:
  1. `native/data/forge/part_usage_atlas.json`:
     - Per-part WHERE (`zone_probs`, normalized `(u_x, u_y, u_z)` spatial envelope)
     - Per-part HOW-ORIENTED (`orient_global`, `orient_by_zone`: UP/DOWN/SNOT_OUT_X/SNOT_FRONT_Z/SNOT_REAR_Z/ANGLED)
     - Per-part HOW-MOUNTED (`mount_partners` with exact empirical relative offset & bracket/jumper/hinge class)
     - Per-part BLEND NEIGHBORS (`skin_neighbors` — which curved/wedge/tile molds meet flush beside it)
     - Per-part VISUAL LOOKS (`visual_looks` tags + concise `usage_guide`)
     - Reverse index `zone_catalog` (for every one of the 16 automotive zones: ranked skin parts, mounts & recipes!)
  2. Rendered Visual Idiom Contact Sheets (`output/forge_v3/idiom_sheets/*.png`) via Metal `bmshot`
     so both humans and AI planners can visually inspect real Master-AFOL part-usage recipes.
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "python") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "python"))

from forge.brick_sdk import DEFAULT_BMSHOT_BIN, DEFAULT_LDRAW_DIR  # noqa: E402
from forge.motif_miner import (  # noqa: E402
    DEFAULT_CORPUS_DIR,
    DEFAULT_LIBRARY_PATH,
    HINGE_PARTS,
    SNOT_BRACKET_PARTS,
    TRANS_CLEAR_GLASS,
    TRANS_ORANGE_YELLOW,
    TRANS_RED,
    TYRE_RIM_PARTS,
    LeafPlacement,
    _flatten_submodel,
    _parse_mpd,
    _part_id,
    _read_io_text,
)

DEFAULT_ATLAS_PATH = REPO_ROOT / "native" / "data" / "forge" / "part_usage_atlas.json"
DEFAULT_PART_DICT_PATH = REPO_ROOT / "native" / "data" / "forge" / "part_dict.json"
BIG_COSSIE_PATH = Path(
    "/Users/mac/.t3/userdata/attachments/0e9dcf7a-70c6-44fd-b962-42a64d488fc8-d6d6b0c0-896a-439e-add3-f40ef30c5182-io.io"
)

# 16 Canonical Automotive Zones (1-to-1 with C++20 `bm::gen::forge::CarZone`!)
ZONES: Tuple[str, ...] = (
    "chassis",
    "front_bumper",
    "headlights",
    "front_fender",
    "hood",
    "door_flank",
    "rocker_sill",
    "windscreen",
    "a_pillar",
    "roof_canopy",
    "c_pillar_sail",
    "side_glass",
    "rear_quarter",
    "rear_deck_wing",
    "rear_fascia",
    "diffuser",
)

ORIENT_CLASSES: Tuple[str, ...] = (
    "UP",
    "DOWN",
    "SNOT_OUT_X",
    "SNOT_IN_X",
    "SNOT_FRONT_Z",
    "SNOT_REAR_Z",
    "ANGLED",
)

MOUNT_BRACKETS = set(SNOT_BRACKET_PARTS) | {
    "99780", "99781", "99207", "99206", "36840", "36841", "73825", "79389",
    "44728", "4070", "87087", "4733", "47905", "22885", "11211", "32952",
    "2436b", "2436", "42446", "26604", "4081b", "6541", "3700", "3701",
}
MOUNT_JUMPERS = {"34103", "15573", "3794b", "3794a", "87580", "33909", "11203"}
MOUNT_ANGLED = set(HINGE_PARTS) | {
    "65578", "11090", "61252", "48336", "60470b", "60470", "20482", "18677",
    "2540", "4085d", "4085c", "6019", "48729b", "32828", "15712", "2429", "2430",
    "3937", "3938", "44301", "44302", "44567", "44568", "92690", "3614a",
}
ALL_MOUNTS = MOUNT_BRACKETS | MOUNT_JUMPERS | MOUNT_ANGLED

WINDSCREEN_PARTS = {
    "65735", "6267", "65632", "50747", "4176", "2437", "4474", "3823", "92583",
    "6070", "98281", "11289", "41740", "71772", "35314", "13760",
}


def _canonicalize_vehicle_frame(leaves: List[LeafPlacement]) -> Tuple[np.ndarray, np.ndarray, Dict[str, float]]:
    """Transforms arbitrary MOC coordinates into canonical LDraw car frame:
      X = width (symmetric around 0), -Y = up (ground near max_y), -Z = front, +Z = rear.
    Returns (pos_canon [N,3], rot_canon [N,3,3], dims dict).
    """
    pts = np.array([lp.pos for lp in leaves], dtype=np.float64)
    rots = np.array([lp.rot for lp in leaves], dtype=np.float64)

    # 1. Determine horizontal length axis (X vs Z): cars are longer than wide (L > 1.35 * W).
    span_x = float(np.percentile(pts[:, 0], 98) - np.percentile(pts[:, 0], 2))
    span_z = float(np.percentile(pts[:, 2], 98) - np.percentile(pts[:, 2], 2))
    swap_xz = span_x > span_z * 1.12
    if swap_xz:
        # Rotate +90 deg around Y: (x, y, z) -> (z, y, -x) so old X becomes new Z
        r_align = np.array([[0.0, 0.0, 1.0], [0.0, 1.0, 0.0], [-1.0, 0.0, 0.0]], dtype=np.float64)
        pts = pts @ r_align.T
        rots = np.einsum("ij,njk->nik", r_align, rots)

    # 2. Detect front (-Z) vs rear (+Z) using empirical automotive cues:
    #    - Trans-Red (36) taillights are at REAR (+Z)
    #    - Trans-Clear (47) / Trans-Yellow (46) headlights are at FRONT (-Z)
    #    - Windscreen pieces sit slightly forward of rear deck & rear spoiler sits at REAR (+Z)
    z_med = float(np.median(pts[:, 2]))
    z_min, z_max = float(np.percentile(pts[:, 2], 1)), float(np.percentile(pts[:, 2], 99))
    z_span = max(40.0, z_max - z_min)

    rear_score = 0.0  # positive means +Z is rear (already canonical); negative means flip 180 deg!
    for i, lp in enumerate(leaves):
        zn = (pts[i, 2] - z_med) / (0.5 * z_span)  # -1..+1
        if abs(zn) < 0.45:
            continue
        if lp.color in TRANS_RED:
            rear_score += 2.5 * zn
        elif lp.color == 47 or lp.color == 46:
            rear_score -= 1.8 * zn
        elif lp.part in WINDSCREEN_PARTS:
            rear_score -= 0.8 * zn

    if rear_score < -0.5:
        r_flip = np.array([[-1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]], dtype=np.float64)
        pts = pts @ r_flip.T
        rots = np.einsum("ij,njk->nik", r_flip, rots)

    # 3. Center X=0, normalize bounds robustly (1st..99th percentile ignores stray submodel junk)
    cx = 0.5 * (float(np.percentile(pts[:, 0], 1)) + float(np.percentile(pts[:, 0], 99)))
    pts[:, 0] -= cx
    x_abs99 = max(40.0, float(np.percentile(np.abs(pts[:, 0]), 99)))
    z_front = float(np.percentile(pts[:, 2], 1))
    z_rear = float(np.percentile(pts[:, 2], 99))
    y_top = float(np.percentile(pts[:, 1], 1))    # most negative Y = roof peak
    y_bot = float(np.percentile(pts[:, 1], 99))   # most positive Y = tyre ground

    dims = {
        "half_w": x_abs99,
        "width": 2.0 * x_abs99,
        "length": max(80.0, z_rear - z_front),
        "height": max(40.0, y_bot - y_top),
        "z_front": z_front,
        "z_rear": z_rear,
        "y_top": y_top,
        "y_bot": y_bot,
    }
    return pts, rots, dims


def _classify_orientation(rot: np.ndarray, pos_x: float) -> str:
    """Classifies a part's canonical car-space orientation from its local -Y (stud-up) axis."""
    # Local stud-up vector is (0, -1, 0) -> world_up = -rot[:, 1]
    up_w = -rot[:, 1]
    ax, ay, az = abs(float(up_w[0])), abs(float(up_w[1])), abs(float(up_w[2]))
    # Check if rotated off cardinal axes (non-90 degree angle!)
    max_axis = max(ax, ay, az)
    if max_axis < 0.94:
        return "ANGLED"
    # Also check secondary axes for yaw non-90 degrees (e.g. angled wedge/mirror in XZ plane!)
    x_w = rot[:, 0]
    if max(abs(float(x_w[0])), abs(float(x_w[1])), abs(float(x_w[2]))) < 0.94:
        return "ANGLED"
    if ay >= ax and ay >= az:
        return "UP" if up_w[1] < 0.0 else "DOWN"
    if ax >= az:
        # Outward away from X=0 centerline vs inward!
        outward = (up_w[0] * (1.0 if pos_x >= 0.0 else -1.0)) >= 0.0
        return "SNOT_OUT_X" if outward else "SNOT_IN_X"
    return "SNOT_FRONT_Z" if up_w[2] < 0.0 else "SNOT_REAR_Z"


def _classify_zone(
    part: str,
    color: int,
    ux: float,
    uy: float,
    uz: float,
    orient: str,
    submodel_hint: str,
) -> str:
    """Classifies one placed brick into one of the 16 canonical automotive zones."""
    hint = submodel_hint.lower()

    # High-confidence functional cues first
    if part in WINDSCREEN_PARTS:
        return "windscreen" if uz < 0.58 else "c_pillar_sail"
    if uz < 0.16 and (color in (47, 46, 57, 182, 41, 42) or "headlight" in hint or "headlamp" in hint):
        return "headlights"
    if uz > 0.85 and (color in TRANS_RED or color in TRANS_ORANGE_YELLOW or "taillight" in hint or "tail_light" in hint):
        return "rear_fascia"

    # Strong submodel name hints combined with spatial sanity
    if ("roof" in hint or "top" in hint) and uy > 0.65:
        return "roof_canopy"
    if ("spoiler" in hint or "wing" in hint) and uz > 0.72 and uy > 0.45:
        return "rear_deck_wing"
    if ("diffuser" in hint or "exhaust" in hint) and uz > 0.78 and uy < 0.42:
        return "diffuser"
    if ("door" in hint or "flank" in hint) and 0.28 <= uz <= 0.72 and ux > 0.65:
        return "door_flank"
    if ("hood" in hint or "bonnet" in hint) and uz < 0.38 and uy > 0.35:
        return "hood"
    if ("mirror" in hint) and 0.25 <= uz <= 0.55 and ux > 0.75:
        return "a_pillar"

    # Spatial automotive partition in normalized car coordinates (ux in [0,1], uy in [0,1], uz in [0,1])
    # 1. Upper greenhouse (uy > 0.56, mid/rear-mid longitudinal span)
    if uy > 0.58 and 0.24 <= uz <= 0.86:
        if uy > 0.82 and 0.36 <= uz <= 0.72:
            return "roof_canopy"
        if uz < 0.44:
            if color in TRANS_CLEAR_GLASS:
                return "windscreen"
            return "a_pillar" if ux > 0.55 else "windscreen"
        if uz > 0.66:
            if uz > 0.82 and uy > 0.60:
                return "rear_deck_wing"
            return "c_pillar_sail"
        # Mid greenhouse sides
        if color in TRANS_CLEAR_GLASS and ux > 0.55:
            return "side_glass"
        return "roof_canopy" if uy > 0.75 else "c_pillar_sail"

    # 2. Front nose / bumper / headlights (uz < 0.14)
    if uz < 0.14:
        if ux > 0.52 and 0.26 <= uy <= 0.62:
            return "headlights"
        return "front_bumper"

    # 3. Rear fascia / taillights / diffuser / wing (uz > 0.86)
    if uz > 0.86:
        if uy < 0.30:
            return "diffuser"
        if uy > 0.64:
            return "rear_deck_wing"
        return "rear_fascia"

    # 4. Lower underbody / chassis core / rocker sills
    if uy < 0.24:
        if ux > 0.72 and 0.24 <= uz <= 0.76:
            return "rocker_sill"
        return "chassis"

    # 5. Deep interior core (ux < 0.55, mid-Z, mid-height)
    if ux < 0.52 and 0.28 <= uz <= 0.72 and uy < 0.62:
        return "chassis"

    # 6. Front fenders & hood (0.14 <= uz < 0.36)
    if uz < 0.36:
        if ux < 0.62 and uy > 0.38:
            return "hood"
        return "front_fender"

    # 7. Rear quarters & rear deck (0.66 < uz <= 0.86)
    if uz > 0.66:
        if ux < 0.56 and uy > 0.45:
            return "rear_deck_wing"
        return "rear_quarter"

    # 8. Mid doors / flanks (0.36 <= uz <= 0.66, ux >= 0.52)
    return "door_flank"


def _flatten_with_submodel_hints(
    sections: Dict[str, List[Tuple[int, np.ndarray, np.ndarray, str]]],
    root_key: str,
) -> List[Tuple[LeafPlacement, str]]:
    """Flattens MPD while preserving the immediate enclosing submodel name for semantic zone hints."""
    out: List[Tuple[LeafPlacement, str]] = []

    def _visit(key: str, pos: np.ndarray, rot: np.ndarray, cur_color: int, hint: str, depth: int) -> None:
        if depth > 12 or key not in sections:
            return
        for col, lpos, lrot, ref in sections[key]:
            eff_col = cur_color if col == 16 else col
            wpos = pos + rot @ lpos
            wrot = rot @ lrot
            if ref in sections:
                _visit(ref, wpos, wrot, eff_col, ref, depth + 1)
            elif ref.endswith(".dat"):
                out.append((LeafPlacement(_part_id(ref), eff_col, wpos, wrot), hint))

    _visit(root_key, np.zeros(3), np.eye(3), 16, "", 0)
    return out


def _infer_visual_looks(
    part: str,
    cat: str,
    title: str,
    zone_probs: Dict[str, float],
    orient_global: Dict[str, float],
    mount_partners: List[Dict[str, Any]],
) -> Tuple[List[str], str]:
    """Synthesizes clear visual-look tags and an actionable AFOL usage guide for a part."""
    looks: List[str] = []
    tl = title.lower()
    snot_share = (
        orient_global.get("SNOT_OUT_X", 0.0)
        + orient_global.get("SNOT_IN_X", 0.0)
        + orient_global.get("SNOT_FRONT_Z", 0.0)
        + orient_global.get("SNOT_REAR_Z", 0.0)
    )
    angled_share = orient_global.get("ANGLED", 0.0)
    top_zones = [z for z, _ in sorted(zone_probs.items(), key=lambda kv: kv[1], reverse=True)[:3]]

    if part in MOUNT_BRACKETS:
        if part == "4070":
            looks.append("4ldu_micro_recess_mount")
        else:
            looks.append("snot_skin_bracket_mount")
    if part in MOUNT_JUMPERS:
        looks.append("half_stud_10ldu_offset_mount")
    if part in MOUNT_ANGLED:
        looks.append("non_90deg_angled_subassembly_joint")
    if "curved" in tl or cat == "curved_slope":
        if "cutout" in tl or part in ("29119", "29120", "24309", "77180", "77182", "80177", "80178"):
            looks.append("compound_cutout_fender_blend")
        elif "inverted" in tl or part in ("24201", "32803", "13547"):
            looks.append("curved_undercut_chin_or_arch_lip")
        else:
            looks.append("smooth_curved_crown_contour")
    if "wedge" in tl or cat == "wedge":
        looks.append("tapered_plan_nose_or_sail_panel")
    if "tile" in tl or cat == "tile":
        if "round" in tl or "quarter" in tl or part in ("25269", "27925", "24246", "35480"):
            looks.append("rounded_corner_bezel_or_arch_lip")
        elif "grille" in tl or part in ("2412b", "2412a"):
            looks.append("vent_grille_louver_or_flush_handle")
        else:
            looks.append("studless_sheet_metal_skin")
    if "cheese" in tl or part in ("54200", "85984"):
        looks.append("crisp_31deg_bevel_or_light_lens")
    if "mudguard" in tl or "arch" in tl or part in ("62361", "65734", "35789", "50745", "18974"):
        looks.append("flush_radial_wheel_arch")

    if "headlights" in top_zones or "rear_fascia" in top_zones:
        looks.append("fascia_lamp_bezel_detail")
    if "door_flank" in top_zones and snot_share > 0.25:
        looks.append("sideways_snot_door_panel")
    if "roof_canopy" in top_zones or "c_pillar_sail" in top_zones:
        looks.append("greenhouse_roof_or_sail_shaping")
    if angled_share > 0.12:
        looks.append("tilted_tumblehome_or_aero_angle")
    if not looks:
        looks.append(cat or "structural_fill")

    top_z_str = ", ".join(top_zones[:2])
    dom_orient = max(orient_global.items(), key=lambda kv: kv[1])[0] if orient_global else "UP"
    mount_str = ""
    if mount_partners:
        mp_ids = ", ".join(m["part"] for m in mount_partners[:3])
        mount_str = f"; commonly backed/mated with [{mp_ids}]"
    guide = (
        f"Best in [{top_z_str}] (dominant orient: {dom_orient}, SNOT={snot_share*100:.0f}%, "
        f"angled={angled_share*100:.0f}%){mount_str}."
    )
    return looks[:5], guide


def mine_part_usage_atlas(
    corpus_dir: Path = DEFAULT_CORPUS_DIR,
    extra_files: Sequence[Path] = (BIG_COSSIE_PATH,),
    part_dict_path: Path = DEFAULT_PART_DICT_PATH,
    out_path: Path = DEFAULT_ATLAS_PATH,
) -> Dict[str, Any]:
    t0 = time.time()
    part_dict_raw = json.loads(part_dict_path.read_text()) if part_dict_path.exists() else {}
    part_dict: Dict[str, Dict[str, Any]] = part_dict_raw.get("parts", {})

    # Collect all MOC files (prefer .io / .mpd / .ldr)
    moc_files: List[Tuple[Path, float]] = []
    if corpus_dir.exists():
        for ext in ("*.io", "*.mpd", "*.ldr"):
            for fp in sorted(corpus_dir.glob(ext)):
                moc_files.append((fp, 1.0))
    for ef in extra_files:
        if ef.exists():
            # Give collector 16w benchmark MOCs strong weight so 16w collector craft techniques shine!
            moc_files.append((ef, 4.0))

    # Accumulators per part
    part_total: Dict[str, float] = collections.defaultdict(float)
    part_mocs: Dict[str, int] = collections.defaultdict(int)
    part_zones: Dict[str, Dict[str, float]] = collections.defaultdict(lambda: collections.defaultdict(float))
    part_orients: Dict[str, Dict[str, float]] = collections.defaultdict(lambda: collections.defaultdict(float))
    part_orient_by_zone: Dict[str, Dict[str, Dict[str, float]]] = collections.defaultdict(
        lambda: collections.defaultdict(lambda: collections.defaultdict(float))
    )
    # Online sums for spatial mean & variance in normalized car coordinates (ux, uy, uz)
    part_u_sum: Dict[str, np.ndarray] = collections.defaultdict(lambda: np.zeros(3, dtype=np.float64))
    part_u_sq: Dict[str, np.ndarray] = collections.defaultdict(lambda: np.zeros(3, dtype=np.float64))

    # Neighbor / mounting partner accumulators: part -> partner -> [weight, sum_dx, sum_dy, sum_dz]
    mount_adj: Dict[str, Dict[str, List[float]]] = collections.defaultdict(dict)
    skin_adj: Dict[str, Dict[str, float]] = collections.defaultdict(lambda: collections.defaultdict(float))

    files_ok = 0
    total_pieces_analyzed = 0

    for fp, moc_w in moc_files:
        txt = _read_io_text(fp)
        if not txt:
            continue
        root_key, sections = _parse_mpd(txt)
        flat = _flatten_with_submodel_hints(sections, root_key)
        if len(flat) < 40 or len(flat) > 6500:
            continue

        leaves = [item[0] for item in flat]
        hints = [item[1] for item in flat]
        pts, rots, dims = _canonicalize_vehicle_frame(leaves)

        # Upweight 12w-20w collector MOCs (500+ pcs) slightly so collector craft dominates over tiny 4w toys!
        scale_w = moc_w * (2.2 if len(leaves) >= 650 else (1.4 if len(leaves) >= 300 else 0.8))
        files_ok += 1
        total_pieces_analyzed += len(leaves)

        seen_in_moc: set[str] = set()
        cell_grid: Dict[Tuple[int, int, int], List[int]] = collections.defaultdict(list)
        CELL = 24.0  # 24 LDU spatial hash cell for O(N) physical neighbor mining!

        for i, lp in enumerate(leaves):
            pid = lp.part
            if pid in TYRE_RIM_PARTS:
                continue
            p = pts[i]
            r = rots[i]
            ux = min(1.15, abs(float(p[0])) / dims["half_w"])
            uy = max(-0.1, min(1.1, (dims["y_bot"] - float(p[1])) / dims["height"]))
            uz = max(-0.1, min(1.1, (float(p[2]) - dims["z_front"]) / dims["length"]))

            orient = _classify_orientation(r, float(p[0]))
            zone = _classify_zone(pid, lp.color, ux, uy, uz, orient, hints[i])

            part_total[pid] += scale_w
            seen_in_moc.add(pid)
            part_zones[pid][zone] += scale_w
            part_orients[pid][orient] += scale_w
            part_orient_by_zone[pid][zone][orient] += scale_w
            u_vec = np.array([ux, uy, uz], dtype=np.float64)
            part_u_sum[pid] += u_vec * scale_w
            part_u_sq[pid] += (u_vec * u_vec) * scale_w

            cx_i = int(math.floor(p[0] / CELL))
            cy_i = int(math.floor(p[1] / CELL))
            cz_i = int(math.floor(p[2] / CELL))
            cell_grid[(cx_i, cy_i, cz_i)].append(i)

        for pid in seen_in_moc:
            part_mocs[pid] += 1

        # Mine physical mounting & skin-blending neighbor graph via spatial hash (distance <= 32 LDU)
        for (gx, gy, gz), idxs in cell_grid.items():
            # Gather candidate neighbors in 3x3x3 cell neighborhood
            cand: List[int] = []
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        nb = cell_grid.get((gx + dx, gy + dy, gz + dz))
                        if nb:
                            cand.extend(nb)
            for i in idxs:
                pid = leaves[i].part
                if pid in TYRE_RIM_PARTS:
                    continue
                pi = pts[i]
                ri_t = rots[i].T
                # Track closest 4 distinct neighbors to avoid dense plate-stack noise
                near: List[Tuple[float, int]] = []
                for j in cand:
                    if j == i:
                        continue
                    dp = pts[j] - pi
                    d2 = float(dp[0] * dp[0] + dp[1] * dp[1] + dp[2] * dp[2])
                    if 4.0 <= d2 <= 32.0 * 32.0:
                        near.append((d2, j))
                if not near:
                    continue
                near.sort(key=lambda t: t[0])
                for _, j in near[:5]:
                    qid = leaves[j].part
                    if qid == pid or qid in TYRE_RIM_PARTS:
                        continue
                    if qid in ALL_MOUNTS:
                        rel_local = ri_t @ (pts[j] - pi)
                        slot = mount_adj[pid].get(qid)
                        if slot is None:
                            mount_adj[pid][qid] = [scale_w, float(rel_local[0]) * scale_w, float(rel_local[1]) * scale_w, float(rel_local[2]) * scale_w]
                        else:
                            slot[0] += scale_w
                            slot[1] += float(rel_local[0]) * scale_w
                            slot[2] += float(rel_local[1]) * scale_w
                            slot[3] += float(rel_local[2]) * scale_w
                    else:
                        skin_adj[pid][qid] += scale_w

    # Assemble structured atlas for all parts in part_dict + frequent corpus parts (>= 12 weighted uses)
    selected_parts = sorted(
        set(part_dict.keys()) | {pid for pid, w in part_total.items() if w >= 12.0 and part_mocs[pid] >= 2},
        key=lambda k: part_total.get(k, 0.0),
        reverse=True,
    )

    atlas_parts: Dict[str, Any] = {}
    zone_rank: Dict[str, List[Tuple[float, str]]] = {z: [] for z in ZONES}

    for pid in selected_parts:
        tot = part_total.get(pid, 0.0)
        if tot <= 0.0:
            continue
        pinfo = part_dict.get(pid, {})
        cat = str(pinfo.get("category", ""))
        title = str(pinfo.get("title", ""))

        z_probs = {z: round(w / tot, 4) for z, w in sorted(part_zones[pid].items(), key=lambda kv: kv[1], reverse=True) if w / tot >= 0.015}
        o_probs = {o: round(w / tot, 4) for o, w in sorted(part_orients[pid].items(), key=lambda kv: kv[1], reverse=True) if w / tot >= 0.01}

        o_by_z: Dict[str, Dict[str, float]] = {}
        for z, omap in part_orient_by_zone[pid].items():
            zt = sum(omap.values())
            if zt < 3.0 or z not in z_probs:
                continue
            o_by_z[z] = {o: round(w / zt, 3) for o, w in sorted(omap.items(), key=lambda kv: kv[1], reverse=True)[:4] if w / zt >= 0.03}

        u_mean = part_u_sum[pid] / tot
        u_var = np.maximum(0.0, part_u_sq[pid] / tot - u_mean * u_mean)
        u_std = np.sqrt(u_var)

        # Top empirical mounting partners (brackets / jumpers / angled hinges!)
        mp_list: List[Dict[str, Any]] = []
        for qid, slot in sorted(mount_adj[pid].items(), key=lambda kv: kv[1][0], reverse=True)[:8]:
            w = slot[0]
            mkind = "bracket" if qid in MOUNT_BRACKETS else ("jumper" if qid in MOUNT_JUMPERS else "angled_joint")
            mp_list.append({
                "part": qid,
                "kind": mkind,
                "weight": round(w, 1),
                "mean_local_offset": [round(slot[1] / w, 1), round(slot[2] / w, 1), round(slot[3] / w, 1)],
            })

        sn_list = [
            {"part": qid, "weight": round(w, 1)}
            for qid, w in sorted(skin_adj[pid].items(), key=lambda kv: kv[1], reverse=True)[:8]
        ]

        looks, guide = _infer_visual_looks(pid, cat, title, z_probs, o_probs, mp_list)
        snot_ratio = round(
            o_probs.get("SNOT_OUT_X", 0.0)
            + o_probs.get("SNOT_IN_X", 0.0)
            + o_probs.get("SNOT_FRONT_Z", 0.0)
            + o_probs.get("SNOT_REAR_Z", 0.0),
            4,
        )
        angled_ratio = round(o_probs.get("ANGLED", 0.0), 4)

        atlas_parts[pid] = {
            "part": pid,
            "title": title,
            "category": cat,
            "weighted_freq": round(tot, 1),
            "moc_count": int(part_mocs[pid]),
            "snot_ratio": snot_ratio,
            "angled_ratio": angled_ratio,
            "spatial_mean": [round(float(u_mean[0]), 3), round(float(u_mean[1]), 3), round(float(u_mean[2]), 3)],
            "spatial_std": [round(float(u_std[0]), 3), round(float(u_std[1]), 3), round(float(u_std[2]), 3)],
            "zone_probs": z_probs,
            "orient_global": o_probs,
            "orient_by_zone": o_by_z,
            "mount_partners": mp_list,
            "skin_neighbors": sn_list,
            "visual_looks": looks,
            "usage_guide": guide,
        }

        # Score part specificity * log-frequency for reverse zone lookup
        for z, zp in z_probs.items():
            if z in zone_rank and zp >= 0.06:
                score = zp * math.log1p(tot) * (1.25 if pid not in ("3024", "3023", "3022", "3020", "3005") else 0.55)
                zone_rank[z].append((score, pid))

    zone_catalog: Dict[str, Any] = {}
    for z in ZONES:
        ranked = sorted(zone_rank[z], key=lambda t: t[0], reverse=True)
        top_skin = []
        top_mounts = []
        for sc, pid in ranked:
            entry = atlas_parts[pid]
            item = {
                "part": pid,
                "title": entry["title"],
                "zone_prob": entry["zone_probs"].get(z, 0.0),
                "orient": entry["orient_by_zone"].get(z, entry["orient_global"]),
                "looks": entry["visual_looks"][:3],
            }
            if pid in ALL_MOUNTS:
                if len(top_mounts) < 12:
                    top_mounts.append(item)
            else:
                if len(top_skin) < 20:
                    top_skin.append(item)
        zone_catalog[z] = {"top_skin_parts": top_skin, "top_mount_parts": top_mounts}

    atlas = {
        "version": 1,
        "files_analyzed": files_ok,
        "total_pieces_analyzed": total_pieces_analyzed,
        "parts_count": len(atlas_parts),
        "zones": list(ZONES),
        "orient_classes": list(ORIENT_CLASSES),
        "zone_catalog": zone_catalog,
        "parts": atlas_parts,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(atlas, indent=2), encoding="utf-8")
    elapsed = time.time() - t0
    print(
        f"[PartUsageAtlas] Mined {files_ok} MOCs ({total_pieces_analyzed:,} pieces) -> "
        f"{len(atlas_parts)} collector parts written to {out_path} in {elapsed:.1f}s"
    )
    return atlas


# ═════════════════════════════════════════════════════════════════════════════
# Visual Idiom Contact Sheet Renderer (Metal `bmshot`)
# ═════════════════════════════════════════════════════════════════════════════

SLOT_COLOURS: Dict[str, int] = {
    "primary": 4,        # Vibrant Red so form & curvature read razor-clearly
    "secondary": 0,      # Gloss Black
    "accent": 15,        # Crisp White
    "trim": 72,          # Dark Bluish Gray
    "structure": 71,     # Light Bluish Gray
    "interior": 72,
    "headlens": 47,      # Trans-Clear
    "taillens": 36,      # Trans-Red
    "amber": 57,         # Trans-Orange
    "glass": 40,         # Trans-Black
    "rim": 179,          # Flat Silver
    "chrome": 179,
}


def render_visual_idiom_sheets(
    motif_lib_path: Path = DEFAULT_LIBRARY_PATH,
    out_dir: Path = REPO_ROOT / "output" / "forge_v3" / "idiom_sheets",
    families: Sequence[str] = (
        "headlight_pod",
        "grille",
        "wheel_arch",
        "door",
        "pillar_roof",
        "taillight_bumper",
        "spoiler_wing",
        "seat",
    ),
    per_family: int = 6,
) -> Path:
    """Renders high-craft Visual Idiom Contact Sheets via Metal `bmshot` for core car feature
    families so designers and AI planners can literally SEE real AFOL part-usage techniques."""
    out_dir.mkdir(parents=True, exist_ok=True)
    ml = json.loads(motif_lib_path.read_text())
    motifs: List[Dict[str, Any]] = ml.get("motifs", [])
    by_role: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    for m in motifs:
        r = m.get("role", "")
        if r in families:
            by_role[r].append(m)

    env = {**os.environ, "BM_LDRAW_DIR": str(DEFAULT_LDRAW_DIR)}
    overview_tiles: List[Tuple[str, Image.Image]] = []

    with tempfile.TemporaryDirectory(prefix="bm_idiom_") as td:
        tdp = Path(td)
        for fam in families:
            cands = by_role.get(fam, [])
            # Rank by collector craft: diverse parts + SNOT/angled craft + clean piece count (6..48 pcs)
            def _craft_score(m: Dict[str, Any]) -> float:
                n = int(m.get("pieces_count", 0))
                if n < 5 or n > 60:
                    return -10.0
                uniq = int(m.get("unique_parts", 0))
                snot = float(m.get("snot_ratio", 0.0))
                ang = float(m.get("angle_ratio", 0.0))
                qual = float(m.get("quality", 1.0))
                return qual * 2.0 + uniq * 0.45 + snot * 5.0 + ang * 4.5 + min(n, 32) * 0.12

            cands.sort(key=_craft_score, reverse=True)
            chosen = cands[:per_family]
            if not chosen:
                continue

            pw, ph = 380, 290
            panels: List[Tuple[str, str, Image.Image]] = []
            for idx, m in enumerate(chosen):
                ldr_path = tdp / f"{fam}_{idx}.ldr"
                png_path = tdp / f"{fam}_{idx}.png"
                lines = [f"0 FILE {fam}_{idx}.ldr"]
                for pc in m.get("pieces", []):
                    cval = pc.get("color", "primary")
                    cid = cval if isinstance(cval, int) else SLOT_COLOURS.get(str(cval), 4)
                    pos = pc["pos"]
                    rot = pc["rot"]
                    part = str(pc["part"])
                    if not part.endswith(".dat"):
                        part += ".dat"
                    lines.append(
                        f"1 {cid} {pos[0]:.3f} {pos[1]:.3f} {pos[2]:.3f} "
                        f"{rot[0]:.5f} {rot[1]:.5f} {rot[2]:.5f} "
                        f"{rot[3]:.5f} {rot[4]:.5f} {rot[5]:.5f} "
                        f"{rot[6]:.5f} {rot[7]:.5f} {rot[8]:.5f} {part}"
                    )
                ldr_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
                cmd = [
                    str(DEFAULT_BMSHOT_BIN),
                    str(ldr_path),
                    "--out", str(png_path),
                    "--size", f"{pw}x{ph}",
                    "--azimuth", "38",
                    "--elevation", "26",
                ]
                res = subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if res.returncode != 0 or not png_path.exists():
                    continue
                im = Image.open(png_path).convert("RGB")
                top_p = ",".join(str(x) for x in (m.get("top_parts") or [])[:5])
                hdr = f"#{idx+1} {m.get('pieces_count',0)}pcs | SNOT {m.get('snot_ratio',0)*100:.0f}% | ANG {m.get('angle_ratio',0)*100:.0f}%"
                sub = f"Parts: {top_p}"
                panels.append((hdr, sub, im))
                if idx == 0:
                    overview_tiles.append((f"{fam.upper()} ({m.get('pieces_count',0)}pcs: {top_p})", im))

            if not panels:
                continue
            cols = 3
            rows = (len(panels) + cols - 1) // cols
            pad, hdr_h, lbl_h = 10, 40, 34
            sheet = Image.new(
                "RGB",
                (cols * pw + (cols + 1) * pad, hdr_h + rows * (ph + lbl_h) + (rows + 1) * pad),
                (238, 241, 246),
            )
            draw = ImageDraw.Draw(sheet)
            draw.rectangle([0, 0, sheet.width, hdr_h], fill=(22, 26, 34))
            draw.text((14, 12), f"FORGE V3 VISUAL IDIOM ATLAS: {fam.upper()} (Mined from Real Collector MOCs)", fill=(242, 246, 252))
            for i, (h1, h2, im) in enumerate(panels):
                r_i, c_i = divmod(i, cols)
                x = pad + c_i * (pw + pad)
                y = hdr_h + pad + r_i * (ph + lbl_h + pad)
                draw.rectangle([x, y, x + pw, y + lbl_h], fill=(38, 44, 56))
                draw.text((x + 8, y + 4), h1, fill=(130, 234, 168))
                draw.text((x + 8, y + 18), h2[:54], fill=(224, 230, 240))
                sheet.paste(im, (x, y + lbl_h))
            sheet.save(out_dir / f"{fam}_idioms.png")

    # Build a single master 4x2 Visual Idiom Overview sheet across all 8 automotive feature families!
    overview_path = out_dir / "visual_idiom_overview.png"
    if overview_tiles:
        pw, ph = 380, 290
        cols = 4
        rows = (len(overview_tiles) + cols - 1) // cols
        pad, hdr_h, lbl_h = 10, 42, 26
        ov = Image.new(
            "RGB",
            (cols * pw + (cols + 1) * pad, hdr_h + rows * (ph + lbl_h) + (rows + 1) * pad),
            (236, 240, 246),
        )
        draw = ImageDraw.Draw(ov)
        draw.rectangle([0, 0, ov.width, hdr_h], fill=(20, 24, 32))
        draw.text((14, 13), "FORGE V3 VISUAL IDIOM MASTER OVERVIEW — 8 COLLECTOR AUTOMOTIVE TECHNIQUE FAMILIES", fill=(244, 248, 254))
        for i, (lbl, im) in enumerate(overview_tiles):
            r_i, c_i = divmod(i, cols)
            x = pad + c_i * (pw + pad)
            y = hdr_h + pad + r_i * (ph + lbl_h + pad)
            draw.rectangle([x, y, x + pw, y + lbl_h], fill=(36, 42, 54))
            draw.text((x + 8, y + 7), lbl[:54], fill=(234, 240, 248))
            ov.paste(im, (x, y + lbl_h))
        ov.save(overview_path)
    print(f"[VisualIdioms] Rendered {len(overview_tiles)} feature family sheets -> {out_dir}")
    return overview_path


def main() -> None:
    ap = argparse.ArgumentParser(description="Mine Forge v3 Empirical Part-Usage & Visual Idiom Atlas")
    ap.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS_DIR)
    ap.add_argument("--out", type=Path, default=DEFAULT_ATLAS_PATH)
    ap.add_argument("--render-idioms", action="store_true", help="Also render Metal bmshot Visual Idiom Contact Sheets")
    args = ap.parse_args()

    atlas = mine_part_usage_atlas(corpus_dir=args.corpus, out_path=args.out)
    # Print a quick diagnostic preview of key AFOL collector sculpting parts!
    showcase = ("24309", "49307", "29119", "15068", "11477", "24201", "35480", "65578", "4070", "99780", "34103", "62361")
    print("\n--- SAMPLE COLLECTOR PART-USAGE CARDS ---")
    for pid in showcase:
        e = atlas["parts"].get(pid)
        if not e:
            continue
        print(f"  {pid:6s} ({e['title'][:34]:34s}): {e['usage_guide']}")
    if args.render_idioms:
        render_visual_idiom_sheets()


if __name__ == "__main__":
    main()
