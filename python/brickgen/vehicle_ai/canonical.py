"""Canonical Vehicle Alignment, Atomic Bilateral SymBrick Collapse & 6-Stage Build Ordering.

Every real LEGO vehicle MOC / OMR set is mapped into a strict, lossless automotive frame:
  - Right-handed LDraw rotation matrices R in SO(3) (det=+1) + Y-up positions (x, y_up, z)
  - Ground plane at y_up = 0.0 (lowest tyre / brick bottom)
  - Exact bilateral symmetry plane at X = 0.0 (to <0.5 LDU, preserving stud/half-stud parity)
  - Canonical heading: FRONT at -Z, REAR at +Z (never blurred by random yaw!)
  - Atomic bilateral pair collapse (`sym_mode=1` for mirrored +X/-X pairs, `sym_mode=0` for
    centerline and asymmetric interior/detail bricks), compressing 400-piece MOCs to ~220 tokens
  - 6-Stage functional automotive build order (`0=chassis/wheels`, `1=sills/interior/snot_core`,
    `2=front/nose/headlights`, `3=doors/flanks/arches`, `4=rear/tail/diffuser`, `5=greenhouse/roof/wing`)
    strictly satisfying causal connector-graph parent ordering (`parent < idx`).
"""
from __future__ import annotations

import heapq
import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from ..geometry import (
    MIRROR_X_S,
    ROT24,
    ROT24_FLAT,
    YAW90,
    ldraw_bbox_to_yup,
    mirror_matrix_x,
    nearest_rot24,
    rotmat_to_6d,
    world_bbox_from_local,
)
from ..native import ROOT

CATALOG_PATH = ROOT / "public/data/catalog.json"

# 6 Semantic Automotive Build Stages
NUM_STAGES = 6
STAGE_NAMES = (
    "chassis_wheels",      # 0: floor pan, chassis base, axles, pins, hubs, rims, tyres
    "frame_snot_interior", # 1: sills, inner walls, seats, steering wheel, SNOT core brackets
    "front_fascia_hood",   # 2: front splitter, bumper, grille, headlights, hood, front fenders
    "doors_flanks_arches", # 3: side doors, wheel arches/mudguards, side intakes, rocker skirts
    "rear_tail_diffuser",  # 4: rear quarter, taillights, rear bumper, exhausts, diffuser
    "greenhouse_roof_wing",# 5: windscreen, A/C-pillars, mirrors, roof, rear spoiler/wing
)

# Color classes for automotive semantic channels & physics-legal palette augmentation
GLASS_COLORS = {33, 34, 40, 41, 43, 44, 47, 52}
HEADLIGHT_COLORS = {46, 47, 41, 42, 57}
TAILLIGHT_COLORS = {36, 57}
ALL_TRANS_COLORS = {33, 34, 36, 40, 41, 42, 43, 44, 46, 47, 52, 54, 57}
NEUTRAL_TRIM_COLORS = {0, 7, 8, 71, 72, 179, 183, 297, 383}

# Role IDs per brick for safe physics-legal color augmentation during training:
#   0 = fixed (black tyres, trim, interior, glass, lights, silver rims, technic pins)
#   1 = primary body paint
#   2 = secondary body / racing stripe / contrast roof paint
#   3 = accent paint
COLOR_ROLE_FIXED = 0
COLOR_ROLE_PRIMARY = 1
COLOR_ROLE_SECONDARY = 2
COLOR_ROLE_ACCENT = 3

# Curated real-world automotive LEGO color palettes: (primary, secondary, accent, label_str)
AUTOMOTIVE_AUG_PALETTES: tuple[tuple[int, int, int, str], ...] = (
    (4, 0, 14, "red with black and yellow accents"),
    (14, 0, 4, "yellow with black and red accents"),
    (15, 0, 4, "white with black and red accents"),
    (1, 15, 0, "blue with white and black accents"),
    (272, 15, 72, "dark blue with white and dark gray accents"),
    (320, 0, 179, "dark red with black and silver accents"),
    (25, 0, 15, "orange with black and white accents"),
    (27, 0, 15, "lime green with black and white accents"),
    (288, 19, 179, "dark green with tan and silver accents"),
    (321, 0, 14, "dark azure blue with black and yellow accents"),
    (322, 15, 25, "medium azure with white and orange accents"),
    (0, 72, 4, "black with dark gray and red accents"),
    (71, 0, 4, "light bluish gray with black and red accents"),
    (72, 0, 25, "dark bluish gray with black and orange accents"),
    (191, 0, 72, "bright light orange with black and dark gray accents"),
    (379, 15, 0, "sand blue with white and black accents"),
    (378, 19, 0, "sand green with tan and black accents"),
    (19, 70, 0, "tan with brown and black accents"),
    (2, 15, 14, "green with white and yellow accents"),
    (484, 0, 19, "dark orange with black and tan accents"),
    (22, 0, 27, "purple with black and lime accents"),
    (26, 0, 15, "magenta with black and white accents"),
    (212, 15, 25, "bright light blue with white and orange accents"),
    (330, 0, 19, "olive green with black and tan accents"),
)

# Known part keyword/ID sets for accurate automotive part classification
WHEEL_PART_IDS = {
    "18976", "18977", "18978", "18978a", "18979", "18979a", "65789", "65790",
    "55981", "55982", "30391", "6014", "6015", "56890", "56891", "56897", "56898",
    "44309", "56145", "92402", "50945", "50951", "30285", "4624", "3641", "30027",
    "30028", "58090", "6594", "6595", "11208", "11209", "23798", "23799", "61254",
    "15413", "32019", "44771", "44772", "54120", "41897", "41896", "37383", "65797",
    "65798", "65799", "65800", "72206", "72210", "72210a", "35578", "3749", "30157",
    "65634", "65635", "30029", "65636", "18975", "4600", "2926", "47720",
}
MUDGUARD_PART_IDS = {
    "18974", "65734", "50745", "35789", "98282", "62361", "44674", "24122", "60212",
}
WINDSCREEN_PART_IDS = {
    "65633", "65735", "92583", "62360", "30385", "50986", "4176", "65676", "84954",
    "13760", "2437", "3823", "4474", "6238", "87606", "11289", "41883", "71771",
    "71772", "73590", "45705", "65632", "50747", "42609", "41749", "41750",
}
INTERIOR_PART_IDS = {
    "4079", "4079b", "3829", "3829b", "3829c01", "30663", "73081", "2819", "4592c01",
    "4592", "3039p23", "3069bp06",
}
SNOT_PART_IDS = {
    "99780", "99781", "99207", "99206", "36840", "36841", "44728", "4070", "87087",
    "4733", "22885", "32952", "26604", "15573", "3794b", "33909", "34103", "87580",
    "2436", "2436b", "28802", "79389", "73825", "41682", "11211", "30414", "52107",
    "47905", "30042", "99784", "61252", "60470", "60470b", "15712", "4085d", "48336",
    "2540", "60478", "92280",
}
HINGE_CLIP_PART_IDS = {
    "2540", "48336", "60470", "60470b", "60478", "61252", "15712", "92280", "4085d",
    "30377", "14417", "14418", "14419", "3937", "3938", "44301", "44302", "2429",
    "2430", "11090", "25893", "30552", "30553", "44567", "44568", "44570", "98285",
    "98286", "4275", "4276", "3149c01", "73983", "6134", "4515", "60471", "26047",
}
SCULPTED_PART_KEYWORDS = (
    "slope", "curved", "wedge", "tile", "arch", "mudguard", "windscreen", "canopy",
    "wing", "grille", "panel", "round", "cone", "dish", "bracket", "bar", "clip", "hinge",
)

# Extra known L/R chiral pairs beyond catalog text matching
EXTRA_CHIRAL_PAIRS: tuple[tuple[str, str], ...] = (
    ("24299", "24307"), ("43723", "43722"), ("43723a", "43722a"),
    ("41770", "41769"), ("41770a", "41769a"), ("54384", "54383"),
    ("48208", "48205"), ("47397", "47398"), ("5091", "5092"),
    ("30355", "30356"), ("43710", "43711"), ("41748", "41747"),
    ("41764", "41765"), ("6564", "6565"), ("29119", "29120"),
    ("80177", "80178"), ("71771", "71772"), ("77844", "77845"),
    ("77845", "77844"), ("79756", "79757"), ("65426", "65429"),
    ("50955", "50956"), ("47757", "47758"), ("43712", "43713"),
    ("41762", "41763"), ("48183", "48183"), ("48205", "48208"),
    ("2450", "2450"), ("35787", "35787"), ("79850", "79851"),
    ("65632", "65632"), ("67810", "67810"), ("30356", "30355"),
    ("15706", "15706"), ("78443", "78444"), ("78442", "78441"),
    ("29117a", "29117b"), ("64567", "64567"), ("3504", "3504"),
)


def strip_stem(part_name: str) -> str:
    s = part_name.strip().lower().replace("\\", "/").rsplit("/", 1)[-1]
    return s[:-4] if s.endswith(".dat") else s


def load_part_catalog_map() -> dict[str, tuple[str, str]]:
    """Return `stem -> (name, category)` from `public/data/catalog.json`."""
    out: dict[str, tuple[str, str]] = {}
    if CATALOG_PATH.exists():
        try:
            for item in json.loads(CATALOG_PATH.read_text()):
                pid = str(item.get("id", "")).lower()
                if pid:
                    out[pid] = (str(item.get("name", "")), str(item.get("category", "")))
        except Exception:
            pass
    return out


def build_chiral_mirror_map(
    allowed_parts: set[str] | list[str] | None = None,
    cat_map: dict[str, tuple[str, str]] | None = None,
) -> dict[str, str]:
    """Build complete bidirectional chiral L/R mirror map (restricted to `allowed_parts` if given)."""
    if cat_map is None:
        cat_map = load_part_catalog_map()
    allowed = set(allowed_parts) if allowed_parts is not None else None
    out: dict[str, str] = {}

    by_norm: dict[str, dict[str, str]] = {}
    for pid, (name, _) in cat_map.items():
        if allowed is not None and pid not in allowed:
            continue
        nl = name.lower()
        if " left" not in nl and " right" not in nl:
            continue
        key = re.sub(r"\b(left|right)\b", "<SIDE>", nl)
        side = "L" if " left" in nl else "R"
        by_norm.setdefault(key, {})[side] = pid
    for pair in by_norm.values():
        if "L" in pair and "R" in pair and pair["L"] != pair["R"]:
            out[pair["L"]] = pair["R"]
            out[pair["R"]] = pair["L"]

    for a, b in EXTRA_CHIRAL_PAIRS:
        if a == b:
            continue
        if allowed is not None and (a not in allowed or b not in allowed):
            continue
        out.setdefault(a, b)
        out.setdefault(b, a)
    return out


def compute_chiral_local_rot_correction(
    stem_a: str,
    stem_b: str,
    local_bbox_a: np.ndarray,
    local_bbox_b: np.ndarray,
) -> int:
    """Return index in `ROT24` (usually 0 = identity, or 2 = 180° yaw for parts like 5091/5092)
    such that placing `stem_b` with `mirror_matrix_x(M) @ ROT24[idx]` matches the reflected bbox of `stem_a`."""
    if stem_a == stem_b:
        return 0
    ma = np.eye(4, dtype=np.float64)
    ma[0, 3] = 40.0
    wba = world_bbox_from_local(local_bbox_a, ma)
    target = np.array([-wba[3], wba[1], wba[2], -wba[0], wba[4], wba[5]], dtype=np.float64)

    # Check identity first (0.0 error for 95%+ of LDraw chiral pairs!)
    mb0 = mirror_matrix_x(ma)
    err0 = float(np.abs(world_bbox_from_local(local_bbox_b, mb0) - target).max())
    if err0 <= 0.5:
        return 0

    best_idx = 0
    best_err = err0
    for idx in (2, 1, 3):  # pure Y-yaw corrections first (preserves stud-up!)
        mb = mb0.copy()
        mb[:3, :3] = mb0[:3, :3] @ ROT24[idx]
        err = float(np.abs(world_bbox_from_local(local_bbox_b, mb) - target).max())
        if err + 0.25 < best_err:
            best_err = err
            best_idx = idx
    return best_idx


def mirror_pose_for_part(
    mat: np.ndarray,
    local_rot_corr_idx: int = 0,
    plane_x: float = 0.0,
) -> np.ndarray:
    """Compute exact right-handed mirrored 4x4 LDraw pose across X = plane_x with chiral local correction."""
    out = mirror_matrix_x(mat, plane_x=plane_x)
    if local_rot_corr_idx != 0:
        out[:3, :3] = out[:3, :3] @ ROT24[int(local_rot_corr_idx)]
    return out


def is_wheel_part(stem: str, cat_map: dict[str, tuple[str, str]]) -> bool:
    if stem in WHEEL_PART_IDS:
        return True
    nm, cat = cat_map.get(stem, ("", ""))
    blob = (nm + " " + cat).lower()
    return any(k in blob for k in ("tyre", "tire", "wheel", "rim", "hubcap")) and "steering" not in blob


def is_glass_part(stem: str, color: int, cat_map: dict[str, tuple[str, str]]) -> bool:
    if stem in WINDSCREEN_PART_IDS:
        return True
    nm, cat = cat_map.get(stem, ("", ""))
    blob = (nm + " " + cat).lower()
    if any(k in blob for k in ("windscreen", "windshield", "canopy", "glass")):
        return True
    return int(color) in GLASS_COLORS and ("window" in blob or "panel" in blob or "slope" in blob)


def is_light_part(stem: str, color: int, cat_map: dict[str, tuple[str, str]]) -> bool:
    c = int(color)
    if c not in (36, 46, 47, 57, 41, 42):
        return False
    if is_glass_part(stem, color, cat_map):
        return False
    return True


def is_sculpted_part(stem: str, cat_map: dict[str, tuple[str, str]]) -> bool:
    if stem in MUDGUARD_PART_IDS or stem in WINDSCREEN_PART_IDS or stem in SNOT_PART_IDS:
        return True
    nm, cat = cat_map.get(stem, ("", ""))
    blob = (nm + " " + cat).lower()
    return any(k in blob for k in SCULPTED_PART_KEYWORDS)


def _find_exact_sym_plane_x(wb_ld: np.ndarray, stems: list[str], cat_map: dict[str, tuple[str, str]]) -> tuple[float, float]:
    """Find the exact bilateral X symmetry plane `x_sym` maximizing mirrored piece matches."""
    n = len(wb_ld)
    if n == 0:
        return 0.0, 1.0
    centers = 0.5 * (wb_ld[:, :3] + wb_ld[:, 3:6])
    cx = centers[:, 0]
    cy = centers[:, 1]
    cz = centers[:, 2]

    cands: list[float] = [
        0.0,
        0.5 * (float(wb_ld[:, 0].min()) + float(wb_ld[:, 3].max())),
        float(np.median(cx)),
    ]
    # Wheel midpoints are gold-standard symmetry anchors!
    wheel_xs = [float(cx[i]) for i in range(n) if is_wheel_part(stems[i], cat_map)]
    if len(wheel_xs) >= 2:
        cands.append(0.5 * (min(wheel_xs) + max(wheel_xs)))
        cands.append(float(np.median(wheel_xs)))

    # Same-(y,z) pair midpoints
    buckets: dict[tuple[int, int], list[float]] = {}
    for i in range(n):
        key = (int(round(float(cy[i]) / 4.0)), int(round(float(cz[i]) / 4.0)))
        buckets.setdefault(key, []).append(float(cx[i]))
    mids: list[float] = []
    for xs in buckets.values():
        if 2 <= len(xs) <= 8:
            xs.sort()
            mids.append(0.5 * (xs[0] + xs[-1]))
    if mids:
        mc = Counter(round(m, 0) for m in mids)
        for val, _ in mc.most_common(6):
            cands.append(float(val))

    # Deduplicate candidates within 0.5 LDU and evaluate fast vectorized score
    uniq_cands = sorted({round(c, 1) for c in cands})
    pts = np.stack([cx, cy, cz], axis=-1)  # (N, 3)

    best_x = uniq_cands[0]
    best_score = -1.0
    for plane in uniq_cands:
        ref = pts.copy()
        ref[:, 0] = 2.0 * plane - ref[:, 0]
        # Compute L-inf nearest distance in chunks to stay O(N^2) fast even at N=800
        matched = 0
        # Sort by Z to prune quickly or direct matrix for N<=900 (900x900 float32 is <3MB!)
        diff = np.abs(pts[:, None, :] - ref[None, :, :]).max(axis=-1)
        matched = int((diff.min(axis=1) <= 3.0).sum())
        if matched > best_score:
            best_score = float(matched)
            best_x = float(plane)

    # Snap very close to 10-LDU half-stud grid if score doesn't drop (keeps clean stud parity)
    snapped = round(best_x / 10.0) * 10.0
    if abs(snapped - best_x) <= 1.5:
        ref = pts.copy()
        ref[:, 0] = 2.0 * snapped - ref[:, 0]
        diff = np.abs(pts[:, None, :] - ref[None, :, :]).max(axis=-1)
        snap_sc = float((diff.min(axis=1) <= 3.0).sum())
        if snap_sc >= best_score - 1:
            best_x = float(snapped)
            best_score = max(best_score, snap_sc)

    return best_x, best_score / max(n, 1)


def _detect_front_is_plus_z(
    wb_yup: np.ndarray,
    stems: list[str],
    colors: list[int],
    cat_map: dict[str, tuple[str, str]],
) -> bool:
    """Return True if the vehicle's FRONT is currently pointing toward +Z (needs 180° flip to -Z)."""
    n = len(wb_yup)
    if n < 6:
        return False
    cz = 0.5 * (wb_yup[:, 2] + wb_yup[:, 5])
    cy = 0.5 * (wb_yup[:, 1] + wb_yup[:, 4])
    z_min, z_max = float(wb_yup[:, 2].min()), float(wb_yup[:, 5].max())
    z_span = max(z_max - z_min, 20.0)
    z_neg_end = z_min + 0.25 * z_span
    z_pos_end = z_max - 0.25 * z_span
    z_mid = 0.5 * (z_min + z_max)

    score_neg_is_front = 0.0
    score_pos_is_front = 0.0

    for i in range(n):
        c = int(colors[i])
        s = stems[i]
        z = float(cz[i])
        # Taillights (trans-red 36) strongly indicate REAR!
        if c == 36:
            if z >= z_pos_end:
                score_neg_is_front += 3.5
            elif z <= z_neg_end:
                score_pos_is_front += 3.5
        # Headlights (trans-clear 47, trans-yellow 46, trans-lt-blue 41) strongly indicate FRONT!
        elif c in (47, 46, 41) and not is_glass_part(s, c, cat_map):
            if z <= z_neg_end:
                score_neg_is_front += 3.0
            elif z >= z_pos_end:
                score_pos_is_front += 3.0
        # Steering wheel sits in the forward half of the cabin (or slightly forward of seat)
        if s in ("3829", "3829b", "3829c01", "30663", "73081", "2819"):
            if z < z_mid:
                score_neg_is_front += 2.0
            else:
                score_pos_is_front += 2.0

    # Roof/height profile: front hood (front 28%) is typically lower than rear cabin/wing (rear 28%)
    neg_top = float(wb_yup[cz <= z_min + 0.28 * z_span, 4].max()) if (cz <= z_min + 0.28 * z_span).any() else 0.0
    pos_top = float(wb_yup[cz >= z_max - 0.28 * z_span, 4].max()) if (cz >= z_max - 0.28 * z_span).any() else 0.0
    if neg_top + 6.0 < pos_top:
        score_neg_is_front += 2.0
    elif pos_top + 6.0 < neg_top:
        score_pos_is_front += 2.0

    # Mean height of front 35% vs rear 35%
    neg_mean_y = float(cy[cz <= z_min + 0.35 * z_span].mean()) if (cz <= z_min + 0.35 * z_span).any() else 0.0
    pos_mean_y = float(cy[cz >= z_max - 0.35 * z_span].mean()) if (cz >= z_max - 0.35 * z_span).any() else 0.0
    if neg_mean_y + 3.0 < pos_mean_y:
        score_neg_is_front += 1.0
    elif pos_mean_y + 3.0 < neg_mean_y:
        score_pos_is_front += 1.0

    return score_pos_is_front > score_neg_is_front


def canonicalize_vehicle_poses(
    matrices: np.ndarray,
    local_bboxes: np.ndarray,
    stems: list[str],
    colors: list[int],
    cat_map: dict[str, tuple[str, str]],
) -> tuple[np.ndarray, np.ndarray, float]:
    """Canonicalize a LEGO vehicle to:
      1. Upright (+Y LDraw down majority)
      2. Longest horizontal span along Z
      3. FRONT at -Z, REAR at +Z
      4. Exact bilateral symmetry plane at X = 0.0
      5. Grounded at y_ldraw = 0.0 (y_up = 0.0) and Z-centered on 10-LDU half-stud grid.

    Returns `(mats[N, 4, 4] float64, world_bboxes_ldraw[N, 6] float32, sym_ratio float)`.
    """
    n = len(matrices)
    if n == 0:
        return matrices.copy(), np.zeros((0, 6), dtype=np.float32), 1.0

    mats = np.asarray(matrices, dtype=np.float64).copy()

    # 1. Upright alignment
    best_r = ROT24[0]
    best_score = -1
    for r in ROT24:
        ry = np.einsum("ij,nj->ni", r, mats[:, :3, 1])
        sc = int(np.sum(ry[:, 1] > 0.99))
        if sc > best_score:
            best_score = sc
            best_r = r
    if not np.allclose(best_r, np.eye(3)):
        R4 = np.eye(4, dtype=np.float64)
        R4[:3, :3] = best_r
        mats = R4[None] @ mats

    wb = np.stack([world_bbox_from_local(local_bboxes[i], mats[i]) for i in range(n)], axis=0)

    # 2. Longest horizontal axis along Z
    span_x = float(wb[:, 3].max() - wb[:, 0].min())
    span_z = float(wb[:, 5].max() - wb[:, 2].min())
    if span_x > span_z + 10.0:
        R90 = np.eye(4, dtype=np.float64)
        R90[:3, :3] = YAW90[1]
        mats = R90[None] @ mats
        wb = np.stack([world_bbox_from_local(local_bboxes[i], mats[i]) for i in range(n)], axis=0)

    # 3. Ensure FRONT faces -Z (rotate 180° around Y if front is at +Z)
    wb_yup = ldraw_bbox_to_yup(wb)
    if _detect_front_is_plus_z(wb_yup, stems, colors, cat_map):
        R180 = np.eye(4, dtype=np.float64)
        R180[:3, :3] = YAW90[2]
        mats = R180[None] @ mats
        wb = np.stack([world_bbox_from_local(local_bboxes[i], mats[i]) for i in range(n)], axis=0)

    # 4. Exact bilateral symmetry plane X = 0.0
    sym_x, sym_ratio = _find_exact_sym_plane_x(wb, stems, cat_map)
    cz_mid = 0.5 * (float(wb[:, 2].min()) + float(wb[:, 5].max()))
    shift_z = round(cz_mid / 10.0) * 10.0
    shift_y = float(wb[:, 4].max())  # lowest bottom sits at y_ldraw = 0 -> y_up = 0

    mats[:, 0, 3] -= sym_x
    mats[:, 1, 3] -= shift_y
    mats[:, 2, 3] -= shift_z

    wb[:, [0, 3]] -= sym_x
    wb[:, [1, 4]] -= shift_y
    wb[:, [2, 5]] -= shift_z

    return mats, wb.astype(np.float32), float(sym_ratio)


def classify_color_roles(
    stems: list[str],
    colors: list[int],
    cat_map: dict[str, tuple[str, str]],
) -> tuple[np.ndarray, int, int, int]:
    """Assign each brick a color role (0=fixed, 1=primary, 2=secondary, 3=accent)
    and return `(roles[N], primary_code, secondary_code, accent_code)`."""
    n = len(colors)
    roles = np.zeros(n, dtype=np.int8)

    # Count non-transparent, non-wheel, non-interior exterior body colors
    body_cnt: Counter[int] = Counter()
    for i, (s, c) in enumerate(zip(stems, colors)):
        ci = int(c)
        if ci in ALL_TRANS_COLORS:
            continue
        if is_wheel_part(s, cat_map) or s in INTERIOR_PART_IDS:
            continue
        body_cnt[ci] += 1

    # Prefer chromatic colors over neutral black/gray as primary body color!
    chromatic = [(c, cnt) for c, cnt in body_cnt.most_common() if c not in NEUTRAL_TRIM_COLORS and cnt >= max(4, int(0.03 * n))]
    neutral = [(c, cnt) for c, cnt in body_cnt.most_common() if c in NEUTRAL_TRIM_COLORS and cnt >= max(4, int(0.03 * n))]

    primary = chromatic[0][0] if chromatic else (neutral[0][0] if neutral else (body_cnt.most_common(1)[0][0] if body_cnt else 4))
    rem_chrom = [c for c, _ in chromatic if c != primary]
    rem_neut = [c for c, _ in neutral if c != primary]
    secondary = rem_chrom[0] if rem_chrom else (rem_neut[0] if rem_neut else 0)
    accent = rem_chrom[1] if len(rem_chrom) >= 2 else (rem_neut[1] if len(rem_neut) >= 2 else -1)

    for i, (s, c) in enumerate(zip(stems, colors)):
        ci = int(c)
        if ci in ALL_TRANS_COLORS or is_wheel_part(s, cat_map) or s in INTERIOR_PART_IDS:
            roles[i] = COLOR_ROLE_FIXED
            continue
        if ci == primary:
            roles[i] = COLOR_ROLE_PRIMARY
        elif ci == secondary and secondary not in (0, 71, 72, 179):
            # Only swap secondary if it's an intentional contrasting paint color (keep black/gray chassis/trim fixed!)
            roles[i] = COLOR_ROLE_SECONDARY
        elif ci == accent and accent not in (0, 71, 72, 179):
            roles[i] = COLOR_ROLE_ACCENT
        else:
            roles[i] = COLOR_ROLE_FIXED

    return roles, int(primary), int(secondary), int(accent)


@dataclass
class SymVehicleSequence:
    """Compact, symmetry-collapsed, 6-stage ordered canonical vehicle sequence."""
    stems: list[str]
    colors: np.ndarray            # (T,) int32 raw LDraw colors
    color_roles: np.ndarray       # (T,) int8 (0=fixed, 1=primary, 2=secondary, 3=accent)
    sym_mode: np.ndarray          # (T,) int8 (0=single, 1=bilateral mirror pair across X=0)
    stage_id: np.ndarray          # (T,) int8 in [0..5]
    parent: np.ndarray            # (T,) int32 causal parent token index in [-1 .. T-1]
    xyz: np.ndarray               # (T, 3) float32 canonical Y-up (x, y_up, z)
    rot24: np.ndarray             # (T,) int8 nearest ROT24 index
    rot6d: np.ndarray             # (T, 6) float32 continuous 6D rotation
    bbox: np.ndarray              # (T, 6) float32 Y-up world bbox of the primary (+X/center) brick
    is_angled: np.ndarray         # (T,) bool True if rotation deviates > 3° from ROT24
    raw_piece_count: int
    sym_ratio: float
    snot_ratio: float
    sculpted_ratio: float
    primary_color: int
    secondary_color: int
    accent_color: int
    # Full expanded bricks (for exact 3D blueprint rasterization & verification)
    full_stems: list[str]
    full_colors: np.ndarray       # (N,) int32
    full_color_roles: np.ndarray  # (N,) int8
    full_bboxes_yup: np.ndarray   # (N, 6) float32
    full_matrices: np.ndarray     # (N, 4, 4) float64
    wheel_z_front: float
    wheel_z_rear: float


def _assign_stage_id(
    stem: str,
    color: int,
    wb_yup: np.ndarray,
    car_min_y: float,
    car_max_y: float,
    z_front_axle: float,
    z_rear_axle: float,
    cat_map: dict[str, tuple[str, str]],
) -> int:
    """Classify a brick into one of 6 coherent automotive build stages [0..5]."""
    y0, y1 = float(wb_yup[1]), float(wb_yup[4])
    ymid = 0.5 * (y0 + y1)
    zmid = 0.5 * (float(wb_yup[2]) + float(wb_yup[5]))
    h_span = max(car_max_y - car_min_y, 40.0)
    rel_y = (ymid - car_min_y) / h_span

    # Stage 0: Chassis pan & running gear (wheels, axles, lowest floor)
    if is_wheel_part(stem, cat_map) or stem in ("65634", "65635", "30029", "18975", "30157"):
        return 0
    if y0 <= 20.0 and rel_y <= 0.26:
        return 0

    # Stage 5: Greenhouse, windscreen, roof & rear wing (upper ~35% or glass)
    if is_glass_part(stem, color, cat_map) or rel_y >= 0.68:
        return 5

    # Stage 1: Interior (seats, steering wheel) & lower SNOT/core skeleton
    if stem in INTERIOR_PART_IDS:
        return 1
    if rel_y <= 0.42 and abs(float(wb_yup[0]) + float(wb_yup[3])) * 0.5 <= 45.0:
        return 1

    # Stage 2 / 3 / 4: Front nose vs Mid doors/arches vs Rear tail
    if zmid < z_front_axle + 25.0:
        return 2
    if zmid > z_rear_axle - 25.0:
        return 4
    return 3


def collapse_and_order_vehicle(
    stems: list[str],
    colors: list[int],
    matrices: np.ndarray,
    local_bboxes: np.ndarray,
    edges: list[tuple[int, int]],
    mirror_map: dict[str, str],
    cat_map: dict[str, tuple[str, str]],
    max_tokens: int = 448,
) -> SymVehicleSequence:
    """Canonicalize a vehicle, collapse bilateral mirror pairs into atomic SymBrick tokens,
    and sort into a strictly parent-connected 6-stage automotive build sequence."""
    n = len(stems)
    mats, wb_ld, sym_ratio = canonicalize_vehicle_poses(matrices, local_bboxes, stems, colors, cat_map)
    wb_yup = ldraw_bbox_to_yup(wb_ld)
    colors_arr = np.asarray(colors, dtype=np.int32)
    roles_arr, pri_c, sec_c, acc_c = classify_color_roles(stems, colors, cat_map)

    # Estimate wheel axle Z positions for stage segmentation & proportion metadata
    wheel_zs = [0.5 * (float(wb_yup[i, 2]) + float(wb_yup[i, 5])) for i in range(n) if is_wheel_part(stems[i], cat_map)]
    z_min, z_max = float(wb_yup[:, 2].min()), float(wb_yup[:, 5].max())
    if len(wheel_zs) >= 2:
        wheel_zs_s = sorted(wheel_zs)
        z_front_axle = float(np.median(wheel_zs_s[: max(1, len(wheel_zs_s) // 2)]))
        z_rear_axle = float(np.median(wheel_zs_s[len(wheel_zs_s) // 2 :]))
        if z_rear_axle - z_front_axle < 40.0:
            z_front_axle = z_min + 0.24 * (z_max - z_min)
            z_rear_axle = z_max - 0.24 * (z_max - z_min)
    else:
        z_front_axle = z_min + 0.24 * (z_max - z_min)
        z_rear_axle = z_max - 0.24 * (z_max - z_min)

    # Compute craftsmanship stats across raw vehicle
    snot_cnt = int(np.sum(np.abs(mats[:, 1, 1]) < 0.75))
    sculpt_cnt = sum(1 for s in stems if is_sculpted_part(s, cat_map))
    snot_ratio = snot_cnt / max(n, 1)
    sculpted_ratio = sculpt_cnt / max(n, 1)

    # ---- Step 1: Atomic Bilateral Mirror-Pair Collapse ----
    centers_yup = 0.5 * (wb_yup[:, :3] + wb_yup[:, 3:6])
    used = np.zeros(n, dtype=bool)
    # Each group is (rep_idx, mate_idx_or_-1)
    groups: list[tuple[int, int]] = []
    piece_to_group = np.full(n, -1, dtype=np.int32)

    # Process pieces sorted by (-center_x, min_y, z) so +X bricks are picked cleanly as representatives
    order_scan = sorted(range(n), key=lambda i: (-float(centers_yup[i, 0]), float(wb_yup[i, 1]), float(centers_yup[i, 2])))
    for i in order_scan:
        if used[i]:
            continue
        cx_i = float(centers_yup[i, 0])
        if cx_i > 2.0:
            want_stem = mirror_map.get(stems[i], stems[i])
            want_col = int(colors_arr[i])
            # Expected mirrored bbox in Y-up: [-max_x, min_y, min_z, -min_x, max_y, max_z]
            mir_bb = np.array(
                [-wb_yup[i, 3], wb_yup[i, 1], wb_yup[i, 2], -wb_yup[i, 0], wb_yup[i, 4], wb_yup[i, 5]],
                dtype=np.float32,
            )
            best_j = -1
            best_err = 4.5
            for j in range(n):
                if used[j] or j == i:
                    continue
                if int(colors_arr[j]) != want_col or stems[j] != want_stem:
                    continue
                if float(centers_yup[j, 0]) > -1.0:
                    continue
                err = float(np.abs(wb_yup[j] - mir_bb).max())
                if err < best_err:
                    best_err = err
                    best_j = j
            if best_j >= 0:
                gid = len(groups)
                groups.append((i, best_j))
                used[i] = True
                used[best_j] = True
                piece_to_group[i] = gid
                piece_to_group[best_j] = gid
                continue
        gid = len(groups)
        groups.append((i, -1))
        used[i] = True
        piece_to_group[i] = gid

    G = len(groups)
    # Build group-level adjacency graph from piece-level libbmcore connector graph
    adj: list[set[int]] = [set() for _ in range(G)]
    for u, v in edges:
        if 0 <= u < n and 0 <= v < n:
            gu, gv = int(piece_to_group[u]), int(piece_to_group[v])
            if gu != gv and gu >= 0 and gv >= 0:
                adj[gu].add(gv)
                adj[gv].add(gu)

    # Classify each group's automotive build stage [0..5]
    car_min_y = float(wb_yup[:, 1].min())
    car_max_y = float(wb_yup[:, 4].max())
    g_stage = np.zeros(G, dtype=np.int8)
    g_rep = np.array([g[0] for g in groups], dtype=np.int32)
    g_sym = np.array([1 if g[1] >= 0 else 0 for g in groups], dtype=np.int8)
    for gid in range(G):
        r = int(g_rep[gid])
        g_stage[gid] = _assign_stage_id(
            stems[r], int(colors_arr[r]), wb_yup[r], car_min_y, car_max_y, z_front_axle, z_rear_axle, cat_map
        )

    # ---- Step 2: 6-Stage Strictly Parent-Connected Ordering ----
    # Pick root = centerline chassis/floor brick closest to (x=0, z=0) in lowest stage!
    def _root_key(gid: int):
        r = int(g_rep[gid])
        is_wheel = 1 if is_wheel_part(stems[r], cat_map) else 0
        is_center = 0 if abs(float(centers_yup[r, 0])) <= 12.0 else 1
        deg = len(adj[gid])
        # Prefer connected non-wheel centerline chassis floor pan near (0, y_low, 0)
        return (
            0 if deg > 0 else 1,
            is_wheel,
            int(g_stage[gid]),
            is_center,
            round(float(wb_yup[r, 1]) / 8.0),
            abs(float(centers_yup[r, 0])) + 0.3 * abs(float(centers_yup[r, 2])),
            -deg,
        )

    def _node_key(gid: int):
        r = int(g_rep[gid])
        # Primary: build stage 0..5 -> height (1 plate bands) -> front-to-back Z -> inside-out |X|
        return (
            int(g_stage[gid]),
            int(round(float(wb_yup[r, 1]) / 8.0)),
            round(float(centers_yup[r, 2]) / 20.0),
            abs(float(centers_yup[r, 0])),
            gid,
        )

    visited = np.zeros(G, dtype=bool)
    ordered_g: list[int] = []
    parent_pos: list[int] = []
    pos_of_g = np.full(G, -1, dtype=np.int32)
    g_centers = centers_yup[g_rep]  # (G, 3)

    while len(ordered_g) < G:
        unvisited = [g for g in range(G) if not visited[g]]
        if not ordered_g:
            root = min(unvisited, key=_root_key)
            p_pos = -1
        else:
            # Disconnected component: attach logically to nearest already-placed token
            root = min(unvisited, key=_node_key)
            placed_g = np.array(ordered_g, dtype=np.int32)
            d = np.linalg.norm(g_centers[placed_g] - g_centers[root : root + 1], axis=-1)
            p_pos = int(np.argmin(d))

        heap: list[tuple[tuple, int, int]] = [(_node_key(root), root, p_pos)]
        in_heap = {root}
        while heap:
            _, cur, par = heapq.heappop(heap)
            if visited[cur]:
                continue
            visited[cur] = True
            my_pos = len(ordered_g)
            ordered_g.append(cur)
            parent_pos.append(par)
            pos_of_g[cur] = my_pos
            for nb in adj[cur]:
                if not visited[nb] and nb not in in_heap:
                    in_heap.add(nb)
                    heapq.heappush(heap, (_node_key(nb), nb, my_pos))

    # Truncate cleanly only if > max_tokens (p90 of cars8 is 379 tokens < 448!)
    T = min(len(ordered_g), max_tokens)
    ordered_g = ordered_g[:T]
    parent_pos = parent_pos[:T]

    rep_idxs = np.array([groups[g][0] for g in ordered_g], dtype=np.int32)
    t_stems = [stems[i] for i in rep_idxs]
    t_colors = colors_arr[rep_idxs]
    t_roles = roles_arr[rep_idxs]
    t_sym = g_sym[ordered_g]
    t_stage = g_stage[ordered_g]
    t_parent = np.array(parent_pos, dtype=np.int32)

    t_mats = mats[rep_idxs]
    t_xyz = np.stack([t_mats[:, 0, 3], -t_mats[:, 1, 3], t_mats[:, 2, 3]], axis=-1).astype(np.float32)
    t_rot24 = nearest_rot24(t_mats[:, :3, :3]).astype(np.int8)
    t_rot6d = rotmat_to_6d(t_mats[:, :3, :3]).astype(np.float32)
    t_bbox = wb_yup[rep_idxs].astype(np.float32)
    r_err = np.abs(t_mats[:, :3, :3] - ROT24[t_rot24.astype(np.int64)]).max(axis=(1, 2))
    t_angled = (r_err > 0.05)

    return SymVehicleSequence(
        stems=t_stems,
        colors=t_colors,
        color_roles=t_roles,
        sym_mode=t_sym,
        stage_id=t_stage,
        parent=t_parent,
        xyz=t_xyz,
        rot24=t_rot24,
        rot6d=t_rot6d,
        bbox=t_bbox,
        is_angled=t_angled,
        raw_piece_count=n,
        sym_ratio=sym_ratio,
        snot_ratio=snot_ratio,
        sculpted_ratio=sculpted_ratio,
        primary_color=pri_c,
        secondary_color=sec_c,
        accent_color=acc_c,
        full_stems=list(stems),
        full_colors=colors_arr,
        full_color_roles=roles_arr,
        full_bboxes_yup=wb_yup.astype(np.float32),
        full_matrices=mats,
        wheel_z_front=z_front_axle,
        wheel_z_rear=z_rear_axle,
    )
