#!/usr/bin/env python3
"""BrickMotion Car8 Deep CarDNA Extractor (V3).

Incrementally scans a directory of BrickLink Studio (.io), .mpd, and .ldr vehicle MOCs
and extracts IP-clean, canonical geometric, silhouette, construction-technique, and
micro-idiom DNA — NEVER copying raw MOC geometry into the repository.

Outputs:
  - native/data/car8/dna_index.json        (searchable DNA database for bmcar.app & ai_designer.py)
  - native/data/car8/corpus_palettes.json  (deduplicated real-world automotive palettes)
  - docs/diagnostics/car8/corpus-dna-v3.md (engineering & design DNA report)

Usage:
  python/.venv/bin/python python/car8/dna_extractor.py /Users/mac/Projects/BrickMotion-Data/MOC/cars8
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import os
import re
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DNA = ROOT / "native" / "data" / "car8" / "dna_index.json"
DEFAULT_OUT_PAL = ROOT / "native" / "data" / "car8" / "corpus_palettes.json"
DEFAULT_OUT_MD = ROOT / "docs" / "diagnostics" / "car8" / "corpus-dna-v3.md"

# Known tyre part IDs (for canonical wheelbase, track width, axle count, and heading detection)
TYRE_PARTS = {
    "18977", "58090", "92402", "44309", "50945", "50951", "55978", "55976",
    "61481", "30699", "56891", "56897", "56898", "6578", "65789", "30391",
    "11209", "30648", "6015", "92409", "41897", "32296", "2997", "61480",
    "23798", "87697", "55981", "6595", "32019", "15413", "56145", "30285",
    "4624", "6579", "3641", "3739", "61482", "54120", "11957", "42611",
}

CANOPY_PARTS = {
    "65633", "65632", "92583", "62360", "24607", "4176", "3383", "65734",
    "2437", "65768", "3823", "50986", "4474", "84954", "62576", "98102",
    "65633a", "41749", "41750", "87606", "57783",
}

MUDGUARD_PARTS = {
    "18974", "35789", "98282", "18975", "62361", "3387", "1846", "50745",
    "65735", "65783", "66897", "49098", "93593",
}

# Idiom taxonomy sets
IDIOM_SETS = {
    "snot_brackets": {"99780", "99781", "36840", "36841", "44728", "28802", "41682", "73825", "79389", "2436", "2436b"},
    "snot_bricks": {"3386", "87087", "4070", "4733", "4081b", "22885", "32952", "30414", "11211", "47905"},
    "curved_slopes": {"11477", "15068", "50950", "24201", "93273", "80177", "80178", "29119", "29120", "65632", "61678"},
    "wedge_slopes": {"24299", "24300", "41769", "41770", "5091", "5092", "85984", "54200", "35787", "65426", "65429"},
    "jumpers": {"15573", "33909", "35480", "3794", "3794b", "87580", "18674"},
    "hinge_clips": {"15712", "3937", "3938", "6134", "48336", "60478", "60470", "60470b", "26047", "11090", "79194", "23443"},
    "round_micro_lamps": {"25269", "24246", "98138", "6141", "4073", "85861", "3062b"},
    "grille_vents": {"2412b", "2412a", "61409"},
    "technic_parts": {"2780", "6558", "32524", "32525", "32523", "32316", "11946", "11947", "64391", "64683", "32062", "3705"},
}

STRUCTURAL_NEUTRALS = {0, 7, 8, 15, 71, 72, 179, 256, 308}
TRANS_COLOURS = {33, 34, 36, 40, 41, 42, 43, 44, 46, 47, 52, 54, 57, 182}
SAFE_BODY_COLOURS = {0, 1, 2, 4, 14, 15, 19, 25, 27, 70, 71, 72, 179, 272, 288, 320, 323}


def mat3_mul(a: list[float], b: list[float]) -> list[float]:
    return [
        a[0]*b[0] + a[1]*b[3] + a[2]*b[6], a[0]*b[1] + a[1]*b[4] + a[2]*b[7], a[0]*b[2] + a[1]*b[5] + a[2]*b[8],
        a[3]*b[0] + a[4]*b[3] + a[5]*b[6], a[3]*b[1] + a[4]*b[4] + a[5]*b[7], a[3]*b[2] + a[4]*b[5] + a[5]*b[8],
        a[6]*b[0] + a[7]*b[3] + a[8]*b[6], a[6]*b[1] + a[7]*b[4] + a[8]*b[7], a[6]*b[2] + a[7]*b[5] + a[8]*b[8],
    ]


def mat3_vec(m: list[float], v: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        m[0]*v[0] + m[1]*v[1] + m[2]*v[2],
        m[3]*v[0] + m[4]*v[1] + m[5]*v[2],
        m[6]*v[0] + m[7]*v[1] + m[8]*v[2],
    )


def bare_part(name: str) -> str:
    s = name.strip().replace("\\", "/").split("/")[-1].lower()
    if s.endswith(".dat"):
        s = s[:-4]
    return s


def read_ldraw_text(path: Path) -> str | None:
    suf = path.suffix.lower()
    try:
        if suf == ".io":
            with zipfile.ZipFile(path) as zf:
                names = zf.namelist()
                target = "model.ldr" if "model.ldr" in names else next((n for n in names if n.lower().endswith(".ldr") and "model2" not in n.lower()), None)
                if not target:
                    return None
                for pwd in (None, b"soho0909"):
                    try:
                        return zf.read(target, pwd=pwd).decode("utf-8-sig", errors="ignore")
                    except RuntimeError:
                        continue
                return None
        if suf in (".ldr", ".mpd"):
            return path.read_text(encoding="utf-8-sig", errors="ignore")
    except Exception:
        return None
    return None


def flatten_ldraw(text: str, max_pieces: int = 8000) -> list[tuple[str, int, float, float, float, list[float]]]:
    """Recursively flattens an MPD / Studio model.ldr into leaf part placements."""
    submodels: dict[str, list[str]] = {}
    order: list[str] = []
    cur = "__main__"
    submodels[cur] = []
    order.append(cur)

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.upper().startswith("0 FILE "):
            cur = line[7:].strip().lower()
            if cur not in submodels:
                submodels[cur] = []
                order.append(cur)
            continue
        if line.startswith("1 "):
            submodels[cur].append(line)

    # Pick entry model: first non-empty submodel (MPD rule: first 0 FILE is root)
    root_name = next((k for k in order if submodels[k]), "__main__")
    out: list[tuple[str, int, float, float, float, list[float]]] = []

    def walk(model_name: str, parent_col: int, pt: tuple[float, float, float], pr: list[float], depth: int):
        if depth > 10 or len(out) >= max_pieces:
            return
        for line in submodels.get(model_name, []):
            toks = line.split()
            if len(toks) < 15:
                continue
            try:
                col = int(toks[1])
                lx, ly, lz = float(toks[2]), float(toks[3]), float(toks[4])
                lr = [float(toks[i]) for i in range(5, 14)]
            except ValueError:
                continue
            ref = " ".join(toks[14:]).strip()
            ref_low = ref.lower()
            eff_col = parent_col if col == 16 else col
            dx, dy, dz = mat3_vec(pr, (lx, ly, lz))
            wt = (pt[0] + dx, pt[1] + dy, pt[2] + dz)
            wr = mat3_mul(pr, lr)
            if ref_low in submodels:
                walk(ref_low, eff_col, wt, wr, depth + 1)
            else:
                out.append((bare_part(ref), eff_col, wt[0], wt[1], wt[2], wr))
                if len(out) >= max_pieces:
                    return

    walk(root_name, 16, (0.0, 0.0, 0.0), [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0], 0)
    return out


def canonicalize_placements(pieces: list[tuple[str, int, float, float, float, list[float]]]) -> dict[str, Any]:
    """Aligns vehicle into canonical frame (X=width, -Y=up, Z=length -Z=front) and computes full DNA."""
    if not pieces:
        return {}

    xs = [p[2] for p in pieces]
    ys = [p[3] for p in pieces]
    zs = [p[4] for p in pieces]

    # Trim extreme 1% outliers (floating spare parts / instructions) for robust span estimation
    def qspan(vals: list[float]) -> tuple[float, float]:
        sv = sorted(vals)
        lo = sv[min(len(sv) - 1, max(0, int(len(sv) * 0.01)))]
        hi = sv[max(0, min(len(sv) - 1, int(len(sv) * 0.99)))]
        return lo, hi

    x0, x1 = qspan(xs)
    y0, y1 = qspan(ys)
    z0, z1 = qspan(zs)
    span_x = max(1.0, x1 - x0)
    span_z = max(1.0, z1 - z0)
    span_y = max(1.0, y1 - y0)

    # Determine whether vehicle's length axis is along Z (standard) or X (rotated 90 deg)
    tyres = [p for p in pieces if p[0] in TYRE_PARTS]
    length_is_x = span_x > span_z * 1.15
    if len(tyres) >= 4:
        tx_span = max(t[2] for t in tyres) - min(t[2] for t in tyres)
        tz_span = max(t[4] for t in tyres) - min(t[4] for t in tyres)
        if tx_span > tz_span * 1.15:
            length_is_x = True
        elif tz_span > tx_span * 1.15:
            length_is_x = False

    # Map every piece into (u_width, u_height_up, u_length)
    # In LDraw, -Y is up, so height_up = (y1 - y) >= 0.
    mapped: list[tuple[str, int, float, float, float, list[float]]] = []
    for part, col, x, y, z, r in pieces:
        w = z if length_is_x else x
        l = x if length_is_x else z
        h = y1 - y
        mapped.append((part, col, w, h, l, r))

    # Disambiguate front (-L) vs rear (+L) using taillights (trans-red 36) vs headlights (47/46) & canopy
    l_vals = [m[4] for m in mapped]
    l_lo, l_hi = qspan(l_vals)
    l_mid = 0.5 * (l_lo + l_hi)
    red_ls = [m[4] for m in mapped if m[1] == 36]
    clear_ls = [m[4] for m in mapped if m[1] in (47, 46)]
    flip_l = False
    if red_ls and clear_ls:
        avg_red = sum(red_ls) / len(red_ls)
        avg_clr = sum(clear_ls) / len(clear_ls)
        if avg_red < avg_clr:
            flip_l = True  # red taillights were on -L side; flip so front = -L, rear = +L!

    if flip_l:
        mapped = [(p, c, -w, h, -l, r) for (p, c, w, h, l, r) in mapped]
        l_lo, l_hi = -l_hi, -l_lo
        l_mid = -l_mid

    w_vals = [m[2] for m in mapped]
    w_lo, w_hi = qspan(w_vals)
    w_mid = 0.5 * (w_lo + w_hi)
    h_vals = [m[3] for m in mapped]
    h_lo, h_hi = qspan(h_vals)

    length_ldu = max(20.0, l_hi - l_lo)
    width_ldu = max(20.0, w_hi - w_lo)
    height_ldu = max(8.0, h_hi - h_lo)

    # Axle clustering from mapped tyres
    m_tyres = [m for m in mapped if m[0] in TYRE_PARTS]
    axle_ls: list[float] = []
    tyre_parts_counter = collections.Counter(m[0] for m in m_tyres)
    if len(m_tyres) >= 2:
        # Cluster tyres within 30 LDU along length axis into axles
        sorted_tl = sorted(m[4] for m in m_tyres)
        clusters: list[list[float]] = []
        for lv in sorted_tl:
            if not clusters or lv - clusters[-1][-1] > 35.0:
                clusters.append([lv])
            else:
                clusters[-1].append(lv)
        axle_ls = [sum(cl) / len(cl) for cl in clusters if len(cl) >= 2]
        if len(axle_ls) < 2 and len(clusters) >= 2:
            axle_ls = [sum(cl) / len(cl) for cl in clusters]

    if len(axle_ls) >= 2:
        wheelbase_ldu = axle_ls[-1] - axle_ls[0]
        front_overhang = max(0.0, axle_ls[0] - l_lo)
        rear_overhang = max(0.0, l_hi - axle_ls[-1])
        axle_count = len(axle_ls)
    else:
        wheelbase_ldu = length_ldu * 0.58
        front_overhang = length_ldu * 0.21
        rear_overhang = length_ldu * 0.21
        axle_count = 2

    track_ldu = (max(m[2] for m in m_tyres) - min(m[2] for m in m_tyres)) if len(m_tyres) >= 2 else width_ldu * 0.85

    # 16-bin normalized Side Profile Envelope & Plan-View Width Envelope
    bins = 16
    side_max = [0.0] * bins
    plan_lo = [1e9] * bins
    plan_hi = [-1e9] * bins
    roof_w_lo, roof_w_hi = 1e9, -1e9
    upper_thresh = h_lo + 0.65 * height_ldu

    # Technique DNA counters (overall + per zone)
    stud_up = snot_90 = angled = half_stud = 0
    zone_snot = {"front": [0, 0], "cabin": [0, 0], "rear": [0, 0]}  # [snot_count, total]
    part_counter = collections.Counter()
    snot_part_counter = collections.Counter()
    angled_part_counter = collections.Counter()
    idiom_counts = {k: 0 for k in IDIOM_SETS}
    canopies = collections.Counter()
    mudguards = collections.Counter()
    col_counts = collections.Counter()
    rim_cols = collections.Counter()
    glass_cols = collections.Counter()

    for part, col, w, h, l, r in mapped:
        part_counter[part] += 1
        u = (l - l_lo) / length_ldu
        b_idx = max(0, min(bins - 1, int(u * bins)))
        hn = max(0.0, min(1.0, (h - h_lo) / height_ldu))
        if hn > side_max[b_idx]:
            side_max[b_idx] = hn
        if w < plan_lo[b_idx]:
            plan_lo[b_idx] = w
        if w > plan_hi[b_idx]:
            plan_hi[b_idx] = w
        if h >= upper_thresh:
            roof_w_lo = min(roof_w_lo, w)
            roof_w_hi = max(roof_w_hi, w)

        zone = "front" if u < 0.33 else ("cabin" if u < 0.67 else "rear")
        zone_snot[zone][1] += 1

        # Orientation classification from local up vector (col 1 of R: r[1], r[4], r[7])
        uy = abs(r[4])
        ux, uz = abs(r[1]), abs(r[7])
        if uy > 0.99:
            stud_up += 1
        elif ux > 0.99 or uz > 0.99:
            snot_90 += 1
            snot_part_counter[part] += 1
            zone_snot[zone][0] += 1
        else:
            angled += 1
            angled_part_counter[part] += 1
            zone_snot[zone][0] += 1

        if abs((w % 20.0) - 10.0) < 0.6 or abs((l % 20.0) - 10.0) < 0.6:
            half_stud += 1

        for ik, iset in IDIOM_SETS.items():
            if part in iset:
                idiom_counts[ik] += 1
        if part in CANOPY_PARTS:
            canopies[part] += 1
            if col in TRANS_COLOURS:
                glass_cols[col] += 1
        if part in MUDGUARD_PARTS:
            mudguards[part] += 1
        if part in {"66727", "55982", "18976", "18978a", "18978b", "18979a", "18979b", "29117a", "29117b", "56145", "15038"}:
            rim_cols[col] += 1
        # Ignore internal Technic pins/axles/bushings (always blue/red/tan!) when estimating exterior body paint!
        _TECH_INTERNALS = {
            "2780", "43093", "6558", "32054", "4274", "32062", "3705", "3706",
            "4459", "15100", "32002", "11214", "18651", "3713", "4265c", "6587", "4519", "32123",
        }
        if col not in TRANS_COLOURS and part not in TYRE_PARTS and part not in _TECH_INTERNALS and col != 16:
            col_counts[col] += 1

    # Smooth any empty envelope bin by linear neighbor interpolation
    for i in range(bins):
        if side_max[i] == 0.0 and i > 0 and i + 1 < bins:
            side_max[i] = 0.5 * (side_max[i - 1] + side_max[i + 1])
    plan_profile = []
    for i in range(bins):
        pw = max(0.0, plan_hi[i] - plan_lo[i]) if plan_hi[i] >= plan_lo[i] else 0.0
        plan_profile.append(round(min(1.0, pw / width_ldu), 3))
    side_profile = [round(v, 3) for v in side_max]

    roof_width = max(0.0, roof_w_hi - roof_w_lo) if roof_w_hi >= roof_w_lo else width_ldu * 0.6
    tumblehome = round(min(1.0, roof_width / width_ldu), 3)

    # Cabin longitudinal center (from canopies or peak height bins)
    canopy_ls = [(m[4] - l_lo) / length_ldu for m in mapped if m[0] in CANOPY_PARTS]
    if canopy_ls:
        cabin_center = sum(canopy_ls) / len(canopy_ls)
    else:
        peak_h = max(side_profile)
        peak_bins = [(i + 0.5) / bins for i, v in enumerate(side_profile) if v >= peak_h * 0.88]
        cabin_center = sum(peak_bins) / len(peak_bins) if peak_bins else 0.5

    total_p = max(1, len(mapped))
    snot_pct = round(100.0 * snot_90 / total_p, 1)
    angled_pct = round(100.0 * angled / total_p, 1)
    half_stud_pct = round(100.0 * half_stud / total_p, 1)

    width_studs = round(width_ldu / 20.0, 1)
    length_studs = round(length_ldu / 20.0, 1)
    height_bricks = round(height_ldu / 24.0, 1)
    wb_studs = round(wheelbase_ldu / 20.0, 1)

    # Scale & Architecture classification
    technic_ratio = idiom_counts["technic_parts"] / total_p
    if technic_ratio > 0.14 or width_studs >= 14.0:
        scale_class = "technic_large"
    elif axle_count >= 3:
        scale_class = "multi_axle_6x6"
    elif "65634" in part_counter:
        scale_class = "speed_champ_8w"
    elif 6.8 <= width_studs <= 10.5:
        scale_class = "brick_built_8w"
    elif width_studs < 6.8:
        scale_class = "compact_6w"
    else:
        scale_class = "wide_custom"

    # Extract real-world automotive palette
    body_ranked = [c for c, _ in col_counts.most_common() if c not in STRUCTURAL_NEUTRALS]
    all_ranked = [c for c, _ in col_counts.most_common()]
    primary = body_ranked[0] if body_ranked else (all_ranked[0] if all_ranked else 71)
    secondary = body_ranked[1] if len(body_ranked) > 1 else (0 if primary != 0 else 72)
    accent = body_ranked[2] if len(body_ranked) > 2 else (14 if primary not in (14, 25) else 4)
    rim = rim_cols.most_common(1)[0][0] if rim_cols else (71 if primary in (0, 72, 272) else 0)
    if rim not in {0, 4, 14, 15, 71, 72}:
        rim = 71
    glass = glass_cols.most_common(1)[0][0] if glass_cols else 40
    if glass not in {40, 41, 46, 47}:
        glass = 40
    interior = 4 if primary in (0, 15, 71) else (19 if primary in (4, 272, 288, 320) else 72)

    return {
        "pieces": len(mapped),
        "scale_class": scale_class,
        "dimensions": {
            "length_studs": length_studs,
            "width_studs": width_studs,
            "height_bricks": height_bricks,
            "wheelbase_studs": wb_studs,
            "front_overhang_studs": round(front_overhang / 20.0, 1),
            "rear_overhang_studs": round(rear_overhang / 20.0, 1),
            "track_studs": round(track_ldu / 20.0, 1),
            "aspect_lw": round(length_ldu / width_ldu, 2),
            "aspect_hl": round(height_ldu / length_ldu, 2),
            "axle_count": axle_count,
            "cabin_center_frac": round(cabin_center, 2),
            "tumblehome": tumblehome,
        },
        "envelopes": {
            "side_profile": side_profile,
            "plan_profile": plan_profile,
        },
        "techniques": {
            "snot_pct": snot_pct,
            "angled_pct": angled_pct,
            "half_stud_pct": half_stud_pct,
            "zone_snot_pct": {
                z: round(100.0 * c[0] / max(1, c[1]), 1) for z, c in zone_snot.items()
            },
            "top_snot_parts": [p for p, _ in snot_part_counter.most_common(6)],
            "top_angled_parts": [p for p, _ in angled_part_counter.most_common(4)],
        },
        "idioms": {k: v for k, v in idiom_counts.items() if v > 0},
        "hardware": {
            "canopies": [p for p, _ in canopies.most_common(3)],
            "mudguards": [p for p, _ in mudguards.most_common(3)],
            "tyres": [p for p, _ in tyre_parts_counter.most_common(3)],
            "staggered_tyres": len(tyre_parts_counter) >= 2,
        },
        "palette": {
            "primary": primary,
            "secondary": secondary,
            "accent": accent,
            "trim": 0,
            "interior": interior,
            "rim": rim,
            "glass": glass,
        },
    }


def infer_genres_and_car8_mapping(name: str, dna: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    """Classifies automotive genres and computes the nearest Car8 non-rigid recipe mapping."""
    low = name.lower()
    dims = dna["dimensions"]
    scale = dna["scale_class"]
    genres: list[str] = []

    def kw(*words: str) -> bool:
        return any(w in low for w in words)

    if kw("f1", "formula", "grand prix", "simtek", "indy", "mclaren mp4"):
        genres.append("formula")
    if kw("dragster", "top fuel", "funny car"):
        genres.append("dragster")
    if kw("hot rod", "hotrod", "deuce", "rat rod"):
        genres.append("hotrod")
    if kw("semi", "rig", "unimog", "transporter", "loader", "truck", "pickup", "tractor"):
        genres.append("truck_rig")
    if kw("buggy", "dakar", "baja", "crawler", "trial", "monster", "off-road", "offroad", "4x4", "defender", "discovery", "jeep"):
        genres.append("offroad_buggy")
    if kw("6x6", "6×6", "8x8") or (dims["axle_count"] >= 3 and not kw("hoonicorn", "mustang", "charger", "ferrari", "porsche", "mclaren", "bmw", "audi", "ford gt", "lamborghini", "rally", "subaru")):
        genres.append("multi_axle")
    if kw("van", "kei", "microvan", "kombi", "bus", "transporter t3", "camper"):
        genres.append("van_camper")
    if kw("rally", "stratos", "quattro", "lancia", "subaru", "wrx", "fiesta", "r5 turbo", "953"):
        genres.append("rally")
    if kw("muscle", "charger", "mustang", "shelby", "camaro", "daytona", "hoonicorn", "pony", "challenger", "gto"):
        genres.append("muscle")
    if kw("jdm", "silvia", "s13", "350z", "skyline", "gtr", "gt-r", "rx-7", "rx7", "supra", "nsx", "miata", "ae86", "civic", "toyota", "nissan", "mazda", "honda"):
        genres.append("jdm")
    if kw("countach", "testarossa", "diablo", "delorean", "bttf", "wedge"):
        genres.append("wedge_80s")
    if kw("le mans", "lmp", "917", "24 hours", "endurance", "ford gt", "gt40"):
        genres.append("lemans")
    if kw("tumbler", "batmobile", "cyber", "space", "hover", "ecto", "ghostbuster", "time machine", "wave master"):
        genres.append("concept_movie")
    if kw("ferrari", "lamborghini", "mclaren", "bugatti", "pagani", "koenigsegg", "supercar", "hypercar"):
        genres.append("supercar")
    if kw("porsche", "911", "bmw", "m3", "audi", "r8", "corvette", "aston", "gt", "coupe"):
        genres.append("gt_coupe")
    if kw("wagon", "estate", "shooting brake", "hearse"):
        genres.append("wagon")
    if kw("police", "patrol", "swat"):
        genres.append("police")
    if kw("taxi", "cab"):
        genres.append("taxi")
    if not genres:
        # Infer purely from silhouette DNA!
        if dims["aspect_hl"] > 0.42:
            genres.append("offroad_buggy" if dims["cabin_center_frac"] > 0.4 else "van_camper")
        elif dims["cabin_center_frac"] > 0.56:
            genres.append("gt_coupe")
        else:
            genres.append("supercar")

    # Map DNA to a verified Car8 non-rigid preset/module prior (for instant DNA adoption & crossbreeding!)
    mapping: dict[str, Any] = {
        "chassis": "speed_champ",
        "front": "supercar_front",
        "cabin": "supercar_cabin",
        "rear": "supercar_rear",
        "wing": "gt",
        "hoodMod": "stock",
        "roofMod": "none",
        "livery": "solid",
    }
    if "formula" in genres:
        mapping.update({"chassis": "formula_f1", "front": "f1_front", "cabin": "f1_cabin", "rear": "f1_rear"})
    elif "dragster" in genres:
        mapping.update({"chassis": "dragster_rail", "front": "dragster_front", "cabin": "dragster_cabin", "rear": "dragster_rear"})
    elif "hotrod" in genres:
        mapping.update({"chassis": "hotrod_drag", "front": "hotrod_front", "cabin": "hotrod_cabin", "rear": "hotrod_rear", "wing": "none"})
    elif "multi_axle" in genres:
        is_rig = kw("rig", "semi", "transporter", "unimog")
        mapping.update({
            "chassis": "offroad_6x6", "front": "rig_front" if is_rig else "offroad_front",
            "cabin": "rig_cabin" if is_rig else "offroad_cabin",
            "rear": "rig_rear" if is_rig else "truck6x6_rear", "wing": "none",
        })
    elif "offroad_buggy" in genres and kw("buggy", "dakar", "baja", "trial", "ultra"):
        mapping.update({
            "chassis": "parametric", "chassisParams": {"wheelbaseStuds": 10, "rideHeightPlates": 1, "axles": 2, "wheelStyle": "offroad"},
            "front": "baja_front", "cabin": "baja_cabin", "rear": "baja_rear", "wing": "none",
        })
    elif "truck_rig" in genres and kw("rig", "semi", "unimog", "transporter"):
        mapping.update({"chassis": "offroad_6x6", "front": "rig_front", "cabin": "rig_cabin", "rear": "rig_rear", "wing": "none"})
    elif "van_camper" in genres:
        mapping.update({"chassis": "offroad_4x4", "front": "offroad_front", "cabin": "offroad_cabin", "rear": "camper_rear", "wing": "none"})
    elif "offroad_buggy" in genres or "truck_rig" in genres:
        mapping.update({"chassis": "offroad_4x4", "front": "offroad_front", "cabin": "offroad_cabin", "rear": "offroad_rear", "wing": "none"})
    elif "concept_movie" in genres:
        if kw("space", "hover", "wave"):
            mapping.update({
                "chassis": "parametric", "chassisParams": {"wheelbaseStuds": 10, "rideHeightPlates": 0, "axles": 2, "wheelStyle": "hover"},
                "front": "hover_front", "cabin": "hover_cabin", "rear": "hover_rear", "wing": "none",
            })
        elif kw("ecto", "ghostbuster"):
            mapping.update({"front": "wagon_front", "cabin": "wagon_cabin", "rear": "wagon_rear", "wing": "none", "roofMod": "scifi_array"})
        elif kw("bttf", "delorean", "time machine"):
            mapping.update({"front": "wedge_front", "cabin": "wedge_cabin", "rear": "wedge_rear", "wing": "none", "roofMod": "scifi_array"})
        else:
            mapping.update({"front": "cyber_front", "cabin": "cyber_cabin", "rear": "cyber_rear", "wing": "gt"})
    elif "lemans" in genres:
        mapping.update({"front": "lemans_front", "cabin": "lemans_cabin", "rear": "lemans_rear", "livery": "stripe"})
    elif "rally" in genres:
        mapping.update({"front": "rally_front", "cabin": "rally_cabin", "rear": "rally_rear", "wing": "rally", "livery": "two_tone"})
    elif "muscle" in genres:
        mapping.update({"front": "muscle_front", "cabin": "muscle_cabin", "rear": "muscle_rear", "wing": "ducktail",
                        "hoodMod": "twin_turbo" if kw("hoonicorn", "turbo") else "blower"})
    elif "jdm" in genres:
        mapping.update({"front": "jdm_front", "cabin": "jdm_cabin", "rear": "jdm_rear", "wing": "gt"})
    elif "wedge_80s" in genres:
        mapping.update({"front": "wedge_front", "cabin": "wedge_cabin", "rear": "wedge_rear", "wing": "gt"})
    elif "wagon" in genres:
        mapping.update({"front": "wagon_front", "cabin": "wagon_cabin", "rear": "wagon_rear", "wing": "none"})
    elif "gt_coupe" in genres:
        mapping.update({"front": "gt_front", "cabin": "gt_cabin", "rear": "gt_rear", "wing": "ducktail", "livery": "stripe"})
    elif "supercar" in genres and kw("mclaren", "hypercar", "speedster"):
        mapping.update({"front": "hypercar_front", "cabin": "hypercar_cabin", "rear": "hypercar_rear", "wing": "gt"})

    if "police" in genres:
        mapping["roofMod"] = "police"
    elif "taxi" in genres:
        mapping["roofMod"] = "taxi"

    return genres, mapping


def clean_label(filename: str) -> str:
    stem = Path(filename).stem
    stem = re.sub(r"^MOC-\d+_[A-Za-z0-9]+_", "", stem)
    stem = stem.replace("_", " ").strip()
    return stem or Path(filename).stem


def extract_corpus_dna(
    cars_dir: Path,
    out_dna: Path = DEFAULT_OUT_DNA,
    out_pal: Path = DEFAULT_OUT_PAL,
    out_md: Path = DEFAULT_OUT_MD,
    force: bool = False,
) -> dict[str, Any]:
    t0 = time.time()
    cached_by_sha: dict[str, dict[str, Any]] = {}
    if not force and out_dna.exists():
        try:
            old = json.loads(out_dna.read_text())
            for v in old.get("vehicles", []):
                if "sha256" in v:
                    cached_by_sha[v["sha256"]] = v
        except Exception:
            pass

    vehicles: list[dict[str, Any]] = []
    seen_sha: set[str] = set()
    dup_count = 0
    cache_hits = 0
    new_parsed = 0
    skipped = 0

    files = sorted(cars_dir.iterdir()) if cars_dir.exists() else []
    for p in files:
        if not p.is_file() or p.suffix.lower() not in (".io", ".ldr", ".mpd"):
            skipped += 1
            continue
        sha = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
        if sha in seen_sha:
            dup_count += 1
            continue
        seen_sha.add(sha)

        if sha in cached_by_sha:
            entry = dict(cached_by_sha[sha])
            entry["file"] = p.name
            vehicles.append(entry)
            cache_hits += 1
            continue

        text = read_ldraw_text(p)
        if not text:
            skipped += 1
            continue
        pieces = flatten_ldraw(text)
        if len(pieces) < 25:
            skipped += 1
            continue
        dna = canonicalize_placements(pieces)
        if not dna:
            skipped += 1
            continue
        label = clean_label(p.name)
        genres, car8_map = infer_genres_and_car8_mapping(p.name, dna)
        vid = "dna_" + re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")[:48]
        entry = {
            "id": vid,
            "label": label,
            "file": p.name,
            "sha256": sha,
            "genres": genres,
            "car8_mapping": car8_map,
            **dna,
        }
        vehicles.append(entry)
        new_parsed += 1

    # Aggregate statistics across corpus
    scale_counts = collections.Counter(v["scale_class"] for v in vehicles)
    genre_counts = collections.Counter(g for v in vehicles for g in v["genres"])
    snot_leaders = sorted(vehicles, key=lambda v: -v["techniques"]["snot_pct"])[:12]
    # Focused 8-wide stats
    w8 = [v for v in vehicles if v["scale_class"] in ("speed_champ_8w", "brick_built_8w")]
    avg_snot_8w = round(sum(v["techniques"]["snot_pct"] for v in w8) / max(1, len(w8)), 1)
    avg_half_8w = round(sum(v["techniques"]["half_stud_pct"] for v in w8) / max(1, len(w8)), 1)
    avg_ang_8w = round(sum(v["techniques"]["angled_pct"] for v in w8) / max(1, len(w8)), 1)

    # Export deduplicated palettes compatible with bmcar.app (`corpus_palettes.json`)
    pal_seen: set[tuple[int, int, int, int, int]] = set()
    palettes = []
    for v in vehicles:
        pal = v["palette"]
        key = (pal["primary"], pal["secondary"], pal["accent"], pal["rim"], pal["glass"])
        if key in pal_seen:
            continue
        pal_seen.add(key)
        pal_id = "corpus_" + re.sub(r"[^a-z0-9]+", "_", v["label"].lower()).strip("_")[:48]
        palettes.append({
            "id": pal_id,
            "label": v["label"],
            "source": v["file"],
            **pal,
        })

    db = {
        "version": 3,
        "corpus_dir": str(cars_dir),
        "vehicle_count": len(vehicles),
        "duplicates_skipped": dup_count,
        "palette_count": len(palettes),
        "summary": {
            "scale_breakdown": dict(scale_counts),
            "genre_breakdown": dict(genre_counts),
            "eight_wide_count": len(w8),
            "eight_wide_avg_snot_pct": avg_snot_8w,
            "eight_wide_avg_half_stud_pct": avg_half_8w,
            "eight_wide_avg_angled_pct": avg_ang_8w,
        },
        "vehicles": vehicles,
    }

    out_dna.parent.mkdir(parents=True, exist_ok=True)
    out_dna.write_text(json.dumps(db, indent=2) + "\n")
    out_pal.parent.mkdir(parents=True, exist_ok=True)
    out_pal.write_text(json.dumps({"palettes": palettes}, indent=2) + "\n")

    # Write Markdown diagnostic DNA report
    md_lines = [
        "# BrickMotion CarDNA V3 — Deep Structural & Technique Intelligence Report",
        "",
        f"- **Corpus directory**: `{cars_dir}`",
        f"- **Unique vehicles indexed**: **{len(vehicles)}** (`{new_parsed}` newly extracted, `{cache_hits}` SHA-256 cached, `{dup_count}` duplicates skipped)",
        f"- **Distinct real-world automotive palettes**: **{len(palettes)}**",
        f"- **Extraction time**: `{time.time() - t0:.2f} s`",
        "",
        "## Empirical Master-Builder Technique DNA (8-Wide Minifig Scale)",
        f"- **8-Wide / Speed-Champions Vehicles**: `{len(w8)}`",
        f"- **Average 90° Sideways SNOT Ratio**: **`{avg_snot_8w}%`**",
        f"- **Average Half-Stud Jumper Alignment**: **`{avg_half_8w}%`**",
        f"- **Average Angled / Hinged / Clipped Geometry**: **`{avg_ang_8w}%`**",
        "",
        "## Scale & Architecture Breakdown",
        "| Scale Class | Count |",
        "| --- | ---: |",
    ]
    for k, cnt in scale_counts.most_common():
        md_lines.append(f"| `{k}` | {cnt} |")
    md_lines += [
        "",
        "## Genre Clusters Discovered",
        "| Genre | Vehicles |",
        "| --- | ---: |",
    ]
    for k, cnt in genre_counts.most_common():
        md_lines.append(f"| `{k}` | {cnt} |")
    md_lines += [
        "",
        "## Top 12 Highest-SNOT Craftsmanship Benchmarks in Corpus",
        "| Vehicle | Pieces | L × W (studs) | SNOT % | Half-Stud % | Angled % | Top SNOT Parts |",
        "| --- | ---: | --- | ---: | ---: | ---: | --- |",
    ]
    for v in snot_leaders:
        d = v["dimensions"]
        t = v["techniques"]
        md_lines.append(
            f"| {v['label']} | {v['pieces']} | {d['length_studs']} × {d['width_studs']} | **{t['snot_pct']}%** | {t['half_stud_pct']}% | {t['angled_pct']}% | `{', '.join(t['top_snot_parts'][:4])}` |"
        )
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(md_lines) + "\n")

    print(
        f"CarDNA V3: indexed {len(vehicles)} unique vehicles ({new_parsed} new, {cache_hits} cached, {dup_count} dups) "
        f"in {time.time() - t0:.2f}s -> {out_dna} ({len(palettes)} palettes)"
    )
    print(f"  8-wide ({len(w8)} cars): avg SNOT={avg_snot_8w}%, half-stud={avg_half_8w}%, angled={avg_ang_8w}%")
    print(f"  Genres: {dict(genre_counts.most_common(10))}")
    return db


def main() -> int:
    ap = argparse.ArgumentParser(description="BrickMotion CarDNA V3 Deep Extractor")
    ap.add_argument("cars_dir", nargs="?", default="/Users/mac/Projects/BrickMotion-Data/MOC/cars8")
    ap.add_argument("--out-dna", default=str(DEFAULT_OUT_DNA))
    ap.add_argument("--out-palettes", default=str(DEFAULT_OUT_PAL))
    ap.add_argument("--out-md", default=str(DEFAULT_OUT_MD))
    ap.add_argument("--force", action="store_true", help="Ignore SHA-256 cache and re-extract every car")
    args = ap.parse_args()
    extract_corpus_dna(Path(args.cars_dir), Path(args.out_dna), Path(args.out_palettes), Path(args.out_md), force=args.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
