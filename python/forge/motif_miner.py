#!/usr/bin/env python3
"""BrickMotion Forge Phase 2 — Automated AFOL MotifLibrary Miner & RAG Index.

Scans all real Studio `.io` / `.mpd` / `.ldr` MOCs in a corpus directory (e.g.
`/Users/mac/Projects/BrickMotion-Data/MOC/cars8`), extracts reusable functional
sub-assemblies (both explicit Studio `0 FILE` submodels and spatial clusters for
flat models), canonicalizes geometry & abstracts literal colours into semantic
palette slots, deduplicates structurally identical techniques, classifies roles
and scales, and writes a compact searchable `native/data/forge/motif_library.json`.

No raw vehicle geometry is ever copied wholesale: only canonicalized,
colour-abstracted functional techniques (3..95 pieces) are stored.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import re
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CORPUS_DIR = Path("/Users/mac/Projects/BrickMotion-Data/MOC/cars8")
DEFAULT_LIBRARY_PATH = REPO_ROOT / "native" / "data" / "forge" / "motif_library.json"

# Studio archive password (matches native/core/src/io/studio_io.cpp)
STUDIO_PWDS = (b"soho0909", None)

# ─── Semantic Colour Abstraction Maps ───
TRANS_CLEAR_GLASS = {47, 40, 41, 42, 43, 44, 45, 33, 34, 37, 39}
TRANS_RED = {36}
TRANS_ORANGE_YELLOW = {57, 46, 182}
CHROME_METALLIC = {179, 383, 297, 334, 148, 80, 81, 82, 183, 135, 315}
NEUTRAL_TRIM = {0, 71, 72, 7, 8, 256, 308, 70, 19, 28, 320}

# ─── Functional Part Signatures for Role Classification ───
TYRE_RIM_PARTS = {
    "44309", "56145", "37195", "30699", "65789", "65790", "55981", "55982",
    "50945", "50951", "92402", "92409", "44771", "44772", "56890", "56891",
    "61480", "55976", "41897", "15038", "32019", "23798", "18976", "18977",
    "65703", "65704", "37383", "65787", "65788", "35578", "72206", "24314",
}
ARCH_PARTS = {
    "65633", "65734", "35789", "18974", "50745", "62361", "98282", "11291",
    "49097", "30357", "27507", "3395", "41854", "41855", "6091", "15068", "11477",
}
STEERING_PARTS = {"2819", "3829c01", "3829", "30663", "6571", "9566"}
SEAT_PARTS = {"4079", "4079b", "30145", "93273", "11477", "15068", "3040b"}
HINGE_PARTS = {
    "3937", "3938", "2429", "2430", "3830", "3831", "44301", "44302",
    "44567", "44568", "60471", "60478", "61252", "4085d", "48336", "2540",
}
SNOT_BRACKET_PARTS = {
    "99780", "99781", "44728", "99207", "99206", "4070", "87087", "4733",
    "47905", "22885", "36840", "36841", "73825", "79389", "2436b", "2436",
    "42446", "2877", "11211", "32952", "6541", "3700", "3701",
}
LIGHT_LENS_PARTS = {
    "3070b", "3069b", "54200", "85984", "4073", "98138", "3024", "3023",
    "2431", "4740", "30057", "6141", "35480", "25269", "33909",
}
GRILLE_PARTS = {"2412b", "2412a", "2412", "61409", "50950", "85984", "54200", "3023", "3069b"}
EXHAUST_PARTS = {
    "3062b", "4589", "4589b", "62462", "75937", "3941", "4073", "6141",
    "48729b", "30374", "65473", "25214", "18654", "4274",
}
ENGINE_PARTS = {
    "2850", "2851", "2852", "2853", "2854", "3647", "3648", "3649",
    "32270", "10928", "6589", "94925", "3062b", "2412b", "4589b", "30374",
    "25214", "65473", "43093", "32062", "4519",
}
TRACK_PARTS = {"57518", "3873", "57519", "57520", "32007", "65700"}
ROTOR_PARTS = {"64567", "32525", "41239", "6632", "24116", "44309", "3705", "6536"}
MIRROR_PARTS = {"4081b", "4085d", "6019", "48729b", "3024", "3070b", "2412b", "54200", "2540"}
WING_PARTS = {"2431", "6636", "4162", "3069b", "3666", "3460", "3710", "4477", "24201", "24299", "24307"}

ROLE_KEYWORDS: List[Tuple[str, Tuple[str, ...]]] = [
    ("steering_column", ("steer", "steering", "dash", "cockpit", "column", "console", "gauge", "instrument")),
    ("wheel_arch", ("arch", "fender", "flare", "mudguard", "wheelwell", "quarter")),
    ("wheel_hub", ("wheel", "tire", "tyre", "rim", "hub", "brake", "drum", "axle", "susp", "spring", "knuckle")),
    ("headlight_pod", ("headlight", "headlamp", "lamp", "light_front", "front_light", "fog", "beacon")),
    ("grille", ("grille", "grill", "bumper_front", "front_bumper", "nose", "splitter", "front", "intake")),
    ("taillight_bumper", ("taillight", "tail_light", "rear_light", "rear_bumper", "bumper_rear", "rear", "trunk", "boot", "tail")),
    ("seat", ("seat", "chair", "bucket", "bench", "interior", "cabin")),
    ("door", ("door", "side_panel", "flank", "skirt", "rocker", "sill")),
    ("mirror", ("mirror", "wing_mirror", "side_mirror")),
    ("spoiler_wing", ("spoiler", "wing", "whale", "aero", "fin", "louvre", "louver")),
    ("exhaust_diffuser", ("exhaust", "muffler", "diffuser", "pipe", "tailpipe")),
    ("engine_bay", ("engine", "motor", "v8", "v6", "v12", "i4", "turbo", "radiator", "hood", "bonnet", "bay")),
    ("pillar_roof", ("pillar", "roof", "windshield", "windscreen", "canopy", "rollcage", "roll_cage", "rollbar", "window", "greenhouse")),
    ("track_pod", ("track", "tread", "crawler", "bogie", "snowcat")),
    ("rotor_aircraft", ("rotor", "prop", "propeller", "blade", "heli", "tailboom", "turbine")),
]


@dataclass
class LeafPlacement:
    part: str
    color: int
    pos: np.ndarray  # (3,)
    rot: np.ndarray  # (3, 3)


def _read_io_text(path: Path) -> Optional[str]:
    suffix = path.suffix.lower()
    if suffix in (".ldr", ".mpd"):
        try:
            return path.read_text(encoding="utf-8-sig", errors="ignore")
        except OSError:
            return None
    if suffix == ".io":
        try:
            with zipfile.ZipFile(path, "r") as zf:
                names = zf.namelist()
                target = next((n for n in names if n.lower() == "model.ldr"), None)
                if target is None:
                    target = next((n for n in names if n.lower().endswith((".ldr", ".mpd"))), None)
                if target is None:
                    return None
                for pwd in STUDIO_PWDS:
                    try:
                        return zf.read(target, pwd=pwd).decode("utf-8-sig", errors="ignore")
                    except (RuntimeError, zipfile.BadZipFile, OSError):
                        continue
        except (zipfile.BadZipFile, OSError):
            return None
    return None


def _norm_part_name(raw: str) -> str:
    p = raw.strip().replace("\\", "/")
    if "/" in p:
        p = p.split("/")[-1]
    return p.lower()


def _part_id(dat_name: str) -> str:
    s = dat_name.lower()
    if s.endswith(".dat"):
        s = s[:-4]
    return s


def _parse_mpd(text: str) -> Tuple[str, Dict[str, List[Tuple[int, np.ndarray, np.ndarray, str]]]]:
    """Parses LDraw/MPD text into {lower_submodel_name: [(color, pos, rot, ref_name), ...]}
    plus the root model name."""
    sections: Dict[str, List[Tuple[int, np.ndarray, np.ndarray, str]]] = {}
    section_display: Dict[str, str] = {}
    root_key = "__root__"
    cur_key = root_key
    sections[cur_key] = []
    first_file = True

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("0 FILE ") or line.startswith("0 file "):
            fname = line[7:].strip()
            key = fname.lower()
            if first_file:
                # If nothing was before the first 0 FILE, make it the root
                if not sections[root_key]:
                    del sections[root_key]
                    root_key = key
                first_file = False
            cur_key = key
            sections.setdefault(cur_key, [])
            section_display.setdefault(cur_key, fname)
            continue
        if not line.startswith("1 "):
            continue
        parts = line.split(None, 14)
        if len(parts) < 15:
            continue
        try:
            col = int(parts[1])
            vals = [float(x) for x in parts[2:14]]
        except ValueError:
            continue
        pos = np.array(vals[0:3], dtype=np.float64)
        rot = np.array(vals[3:12], dtype=np.float64).reshape((3, 3))
        ref = parts[14].strip()
        sections.setdefault(cur_key, []).append((col, pos, rot, ref))

    return root_key, sections


def _flatten_submodel(
    key: str,
    sections: Dict[str, List[Tuple[int, np.ndarray, np.ndarray, str]]],
    parent_color: int = 16,
    depth: int = 0,
) -> List[LeafPlacement]:
    if depth > 10 or key not in sections:
        return []
    out: List[LeafPlacement] = []
    for col, pos, rot, ref in sections[key]:
        eff_col = parent_color if col == 16 else col
        ref_key = ref.lower()
        ref_base = _norm_part_name(ref)
        if ref_key in sections:
            sub_leaves = _flatten_submodel(ref_key, sections, eff_col, depth + 1)
            for lp in sub_leaves:
                out.append(LeafPlacement(
                    part=lp.part,
                    color=lp.color,
                    pos=pos + rot @ lp.pos,
                    rot=rot @ lp.rot,
                ))
        elif ref_base in sections:
            sub_leaves = _flatten_submodel(ref_base, sections, eff_col, depth + 1)
            for lp in sub_leaves:
                out.append(LeafPlacement(
                    part=lp.part,
                    color=lp.color,
                    pos=pos + rot @ lp.pos,
                    rot=rot @ lp.rot,
                ))
        else:
            pid = _part_id(ref_base)
            if pid and not pid.endswith((".ldr", ".mpd")):
                out.append(LeafPlacement(part=pid, color=eff_col, pos=pos, rot=rot))
    return out


def _collect_submodel_instances(
    key: str,
    sections: Dict[str, List[Tuple[int, np.ndarray, np.ndarray, str]]],
    parent_pos: np.ndarray,
    parent_rot: np.ndarray,
    parent_color: int,
    out_instances: Dict[str, List[Tuple[np.ndarray, np.ndarray, int]]],
    depth: int = 0,
) -> None:
    if depth > 10 or key not in sections:
        return
    for col, pos, rot, ref in sections[key]:
        eff_col = parent_color if col == 16 else col
        w_pos = parent_pos + parent_rot @ pos
        w_rot = parent_rot @ rot
        ref_key = ref.lower()
        ref_base = _norm_part_name(ref)
        matched = ref_key if ref_key in sections else (ref_base if ref_base in sections else None)
        if matched is not None:
            out_instances.setdefault(matched, []).append((w_pos, w_rot, eff_col))
            _collect_submodel_instances(matched, sections, w_pos, w_rot, eff_col, out_instances, depth + 1)


def _is_axis_aligned_90(rot: np.ndarray, tol: float = 0.03) -> bool:
    for v in rot.ravel():
        if abs(v) > tol and abs(abs(v) - 1.0) > tol:
            return False
    return True


def _is_snot(rot: np.ndarray, tol: float = 0.15) -> bool:
    # Local Y axis (column 1) pointing upright has |rot[1, 1]| ~= 1.0
    return abs(float(rot[1, 1])) < (1.0 - tol)


def _classify_scale(width_studs: float) -> str:
    if width_studs <= 9.5:
        return "6-9w"
    if width_studs <= 13.5:
        return "10-13w"
    if width_studs <= 19.5:
        return "14-19w"
    return "20w+"


def _detect_vehicle_palette(leaves: Sequence[LeafPlacement]) -> Tuple[int, int, int]:
    """Identify the parent vehicle's dominant primary, secondary, and accent non-neutral colours."""
    counts: collections.Counter[int] = collections.Counter()
    for lp in leaves:
        c = lp.color
        if c in (0, 16, 24, 71, 72, 7, 8, 256) or c in TRANS_CLEAR_GLASS or c in TRANS_RED or c in TRANS_ORANGE_YELLOW:
            continue
        counts[c] += 1
    top = [c for c, _ in counts.most_common(4)]
    primary = top[0] if len(top) >= 1 else 4
    secondary = top[1] if len(top) >= 2 else 15
    accent = top[2] if len(top) >= 3 else 14
    return primary, secondary, accent


def _abstract_color(color: int, part: str, primary: int, secondary: int, accent: int) -> str:
    if part in TYRE_RIM_PARTS and color == 0:
        return "rubber"
    if color in TRANS_RED:
        return "taillens"
    if color in TRANS_ORANGE_YELLOW:
        return "amber"
    if color in TRANS_CLEAR_GLASS:
        return "headlens" if part in LIGHT_LENS_PARTS else "glass"
    if color in CHROME_METALLIC:
        return "rim" if part in TYRE_RIM_PARTS else "chrome"
    if color == primary:
        return "primary"
    if color == secondary:
        return "secondary"
    if color == accent:
        return "accent"
    if color == 0:
        return "trim"
    if color in (71, 72, 7, 8):
        return "structure"
    if color in (70, 19, 28, 308, 320):
        return "interior"
    return "secondary"


def _classify_role(
    sub_name: str,
    leaves: Sequence[LeafPlacement],
    rel_pos: Tuple[float, float, float],
    snot_ratio: float,
) -> str:
    """Classify a motif's functional role from name cues, part composition, and vehicle-relative position."""
    lname = re.sub(r"[^a-z0-9]+", "_", sub_name.lower())
    for role, kws in ROLE_KEYWORDS:
        if any(kw in lname for kw in kws):
            return role

    parts = [lp.part for lp in leaves]
    pset = set(parts)
    n = max(1, len(parts))
    nx, ny, nz = rel_pos  # each in roughly [-1, +1]; -Z front, +Z rear, -Y top

    if pset & TRACK_PARTS:
        return "track_pod"
    if pset & STEERING_PARTS:
        return "steering_column"
    if sum(1 for p in parts if p in TYRE_RIM_PARTS) >= 2:
        return "wheel_hub"
    if pset & SEAT_PARTS and any(p in ("4079", "4079b", "30145") for p in pset):
        return "seat"
    if sum(1 for p in parts if p in ENGINE_PARTS) >= 3:
        return "engine_bay"
    if sum(1 for p in parts if p in ARCH_PARTS) >= 2 and abs(nx) > 0.4:
        return "wheel_arch"
    has_trans_clear = any(lp.color in TRANS_CLEAR_GLASS for lp in leaves)
    has_trans_red = any(lp.color in TRANS_RED for lp in leaves)
    has_amber = any(lp.color in TRANS_ORANGE_YELLOW for lp in leaves)
    if (has_trans_clear or has_amber) and nz < -0.35:
        return "headlight_pod"
    if has_trans_red and nz > 0.35:
        return "taillight_bumper"
    if sum(1 for p in parts if p in GRILLE_PARTS) / n >= 0.25 and nz < -0.35:
        return "grille"
    if sum(1 for p in parts if p in EXHAUST_PARTS) / n >= 0.35 and nz > 0.3:
        return "exhaust_diffuser"
    if sum(1 for p in parts if p in HINGE_PARTS) >= 2 and ny < -0.15:
        return "pillar_roof"
    if sum(1 for p in parts if p in WING_PARTS) / n >= 0.4 and nz > 0.35 and ny < -0.1:
        return "spoiler_wing"
    if sum(1 for p in parts if p in MIRROR_PARTS) >= 2 and len(parts) <= 12 and abs(nx) > 0.55:
        return "mirror"
    if abs(nx) > 0.55 and abs(nz) < 0.45:
        return "door"
    if snot_ratio >= 0.28 or (pset & SNOT_BRACKET_PARTS):
        return "snot_panel"
    return "structural_frame"


def _canonicalize_motif(
    leaves: Sequence[LeafPlacement],
    primary: int,
    secondary: int,
    accent: int,
) -> Tuple[List[Dict[str, Any]], Dict[str, float], str]:
    """Translates placements to a grid-snapped canonical origin, abstracts colours,
    and computes a structural fingerprint hash for deduplication."""
    pts = np.array([lp.pos for lp in leaves], dtype=np.float64)
    mins = pts.min(axis=0)
    maxs = pts.max(axis=0)
    center_xz = 0.5 * (mins + maxs)
    # Snap origin so stud pitch stays aligned: X,Z to 10 LDU (half-stud), Y to bottom-most (max Y in LDraw) snapped to 4 LDU
    ox = round(float(center_xz[0]) / 10.0) * 10.0
    oy = round(float(maxs[1]) / 4.0) * 4.0
    oz = round(float(center_xz[2]) / 10.0) * 10.0
    origin = np.array([ox, oy, oz], dtype=np.float64)

    canon_pieces: List[Dict[str, Any]] = []
    fp_tokens: List[str] = []
    for lp in leaves:
        p = lp.pos - origin
        slot = _abstract_color(lp.color, lp.part, primary, secondary, accent)
        r_flat = [round(float(v), 5) for v in lp.rot.ravel()]
        pos_r = [round(float(p[0]), 2), round(float(p[1]), 2), round(float(p[2]), 2)]
        canon_pieces.append({
            "part": lp.part,
            "pos": pos_r,
            "rot": r_flat,
            "slot": slot,
        })
        # Fingerprint uses part + quantized pos (4 LDU) + rounded up-vector (colour-invariant!)
        up_q = (round(float(lp.rot[0, 1]), 1), round(float(lp.rot[1, 1]), 1), round(float(lp.rot[2, 1]), 1))
        fp_tokens.append(f"{lp.part}:{int(round(p[0]/4))},{int(round(p[1]/4))},{int(round(p[2]/4))}:{up_q}")

    fp_tokens.sort()
    fp = hashlib.sha1("|".join(fp_tokens).encode("utf-8")).hexdigest()[:12]
    bbox = {
        "width": round(float(maxs[0] - mins[0]), 1),
        "height": round(float(maxs[1] - mins[1]), 1),
        "length": round(float(maxs[2] - mins[2]), 1),
    }
    return canon_pieces, bbox, fp


def _extract_spatial_clusters(
    leaves: Sequence[LeafPlacement],
    veh_mins: np.ndarray,
    veh_maxs: np.ndarray,
) -> List[Tuple[str, List[LeafPlacement]]]:
    """For flat `.io` models without Studio `0 FILE` submodels, extract high-value
    functional clusters (headlights, taillights, wheel hubs, seats, steering, engines)."""
    if len(leaves) < 12:
        return []
    pts = np.array([lp.pos for lp in leaves], dtype=np.float64)
    center = 0.5 * (veh_mins + veh_maxs)
    half = np.maximum(0.5 * (veh_maxs - veh_mins), 1.0)
    clusters: List[Tuple[str, List[LeafPlacement]]] = []

    # Seed regions: front-right corner, rear-right corner, cockpit steering, wheel hub right-front
    seed_defs = [
        ("auto_headlight_corner", lambda lp, r: r[2] < -0.55 and r[0] > 0.15),
        ("auto_taillight_corner", lambda lp, r: r[2] > 0.55 and r[0] > 0.15),
        ("auto_front_grille", lambda lp, r: r[2] < -0.65 and abs(r[0]) <= 0.55),
        ("auto_rear_diffuser", lambda lp, r: r[2] > 0.65 and abs(r[0]) <= 0.60),
        ("auto_cockpit_interior", lambda lp, r: abs(r[2]) <= 0.35 and abs(r[0]) <= 0.55 and r[1] > -0.25),
    ]
    for cname, pred in seed_defs:
        subset = []
        for lp, pt in zip(leaves, pts):
            rel = (pt - center) / half
            if pred(lp, rel):
                subset.append(lp)
        if 4 <= len(subset) <= 45:
            # Keep only clusters with interesting detail (SNOT, lenses, steering, grille, arches)
            has_detail = any(
                _is_snot(lp.rot) or lp.part in (LIGHT_LENS_PARTS | GRILLE_PARTS | STEERING_PARTS | ARCH_PARTS | SNOT_BRACKET_PARTS)
                for lp in subset
            )
            if has_detail:
                clusters.append((cname, subset))
    return clusters


def mine_corpus(
    corpus_dir: Path = DEFAULT_CORPUS_DIR,
    out_path: Path = DEFAULT_LIBRARY_PATH,
    *,
    min_pieces: int = 3,
    max_pieces: int = 95,
    max_motifs: int = 1200,
    verbose: bool = True,
) -> Dict[str, Any]:
    """Mine all `.io`/`.mpd`/`.ldr` files in `corpus_dir` and write `motif_library.json`."""
    files = sorted(
        p for p in corpus_dir.iterdir()
        if p.is_file() and p.suffix.lower() in (".io", ".mpd", ".ldr")
    )
    dedup: Dict[str, Dict[str, Any]] = {}
    scanned = 0
    submodels_seen = 0
    clusters_seen = 0
    role_counts: collections.Counter[str] = collections.Counter()
    scale_counts: collections.Counter[str] = collections.Counter()

    for fpath in files:
        text = _read_io_text(fpath)
        if not text:
            continue
        root_key, sections = _parse_mpd(text)
        all_leaves = _flatten_submodel(root_key, sections)
        if len(all_leaves) < 15:
            continue
        scanned += 1

        all_pts = np.array([lp.pos for lp in all_leaves], dtype=np.float64)
        veh_mins = all_pts.min(axis=0)
        veh_maxs = all_pts.max(axis=0)
        veh_center = 0.5 * (veh_mins + veh_maxs)
        veh_half = np.maximum(0.5 * (veh_maxs - veh_mins), 1.0)
        # True vehicle width is the narrower horizontal axis (some Studio .io files face along X instead of Z!)
        dx_span = float(veh_maxs[0] - veh_mins[0])
        dz_span = float(veh_maxs[2] - veh_mins[2])
        veh_width_studs = min(dx_span, dz_span) / 20.0
        scale_class = _classify_scale(veh_width_studs)
        primary, secondary, accent = _detect_vehicle_palette(all_leaves)
        source_slug = re.sub(r"[^A-Za-z0-9_]+", "_", fpath.stem)[:48]

        # Collect explicit Studio submodel instances
        instances: Dict[str, List[Tuple[np.ndarray, np.ndarray, int]]] = {}
        _collect_submodel_instances(
            root_key, sections, np.zeros(3), np.eye(3), 16, instances
        )

        candidates: List[Tuple[str, List[LeafPlacement], Tuple[float, float, float], str]] = []
        if instances:
            for sub_key, inst_list in instances.items():
                if sub_key == root_key:
                    continue
                leaves = _flatten_submodel(sub_key, sections)
                n_pcs = len(leaves)
                if n_pcs < min_pieces or n_pcs > max_pieces:
                    continue
                if n_pcs > 0.55 * len(all_leaves):
                    continue
                # Compute representative relative position inside parent vehicle
                w_pos, w_rot, _ = inst_list[0]
                l_pts = np.array([w_pos + w_rot @ lp.pos for lp in leaves], dtype=np.float64)
                rel = (l_pts.mean(axis=0) - veh_center) / veh_half
                candidates.append((sub_key, leaves, (float(rel[0]), float(rel[1]), float(rel[2])), "submodel"))
                submodels_seen += 1
        else:
            for cname, subset in _extract_spatial_clusters(all_leaves, veh_mins, veh_maxs):
                l_pts = np.array([lp.pos for lp in subset], dtype=np.float64)
                rel = (l_pts.mean(axis=0) - veh_center) / veh_half
                candidates.append((cname, subset, (float(rel[0]), float(rel[1]), float(rel[2])), "cluster"))
                clusters_seen += 1

        for cname, leaves, rel_pos, origin_kind in candidates:
            snot_n = sum(1 for lp in leaves if _is_snot(lp.rot))
            ang_n = sum(1 for lp in leaves if not _is_axis_aligned_90(lp.rot))
            snot_ratio = snot_n / len(leaves)
            ang_ratio = ang_n / len(leaves)
            role = _classify_role(cname, leaves, rel_pos, snot_ratio)
            canon_pieces, bbox, fp = _canonicalize_motif(leaves, primary, secondary, accent)

            # Skip gigantic flat plates spanning almost the whole car without SNOT
            if bbox["width"] > 380 or bbox["length"] > 480:
                continue

            if fp in dedup:
                dedup[fp]["frequency"] += 1
                if source_slug not in dedup[fp]["sources"] and len(dedup[fp]["sources"]) < 5:
                    dedup[fp]["sources"].append(source_slug)
                continue

            part_hist = collections.Counter(p["part"] for p in canon_pieces)
            top_parts = [p for p, _ in part_hist.most_common(8)]
            clean_name = re.sub(r"\.(ldr|mpd|io)$", "", cname, flags=re.IGNORECASE)
            clean_name = re.sub(r"[^A-Za-z0-9_ -]+", " ", clean_name).strip()[:48]
            tags = sorted({
                role,
                scale_class,
                origin_kind,
                *([tok.lower() for tok in re.split(r"[^A-Za-z0-9]+", source_slug) if len(tok) >= 3][:5]),
                *([tok.lower() for tok in re.split(r"[^A-Za-z0-9]+", clean_name) if len(tok) >= 3][:4]),
                *(["snot"] if snot_ratio >= 0.15 else []),
                *(["angled"] if ang_ratio >= 0.05 else []),
                *(["hinged"] if set(part_hist) & HINGE_PARTS else []),
            })
            # Quality score favors explicit submodels, SNOT/angled craftsmanship, moderate size, and functional specificity
            q_score = (
                (2.0 if origin_kind == "submodel" else 0.8)
                + min(2.5, snot_ratio * 3.0)
                + min(1.5, ang_ratio * 4.0)
                + (1.2 if role != "structural_frame" else 0.0)
                + (0.8 if 5 <= len(canon_pieces) <= 45 else 0.2)
            )
            dedup[fp] = {
                "id": f"{role}_{scale_class}_{fp[:8]}",
                "name": clean_name or role,
                "role": role,
                "scale": scale_class,
                "origin": origin_kind,
                "pieces_count": len(canon_pieces),
                "unique_parts": len(part_hist),
                "snot_ratio": round(snot_ratio, 3),
                "angle_ratio": round(ang_ratio, 3),
                "bbox_ldu": bbox,
                "top_parts": top_parts,
                "tags": tags,
                "frequency": 1,
                "quality": round(q_score, 3),
                "sources": [source_slug],
                "pieces": canon_pieces,
            }

    # Rank and balance across roles so every role has rich coverage up to max_motifs
    all_motifs = list(dedup.values())
    all_motifs.sort(key=lambda m: (m["frequency"] * 0.4 + m["quality"]), reverse=True)

    selected: List[Dict[str, Any]] = []
    per_role_cap = max(40, max_motifs // 8)
    role_bucket: collections.Counter[str] = collections.Counter()
    for m in all_motifs:
        if len(selected) >= max_motifs:
            break
        if role_bucket[m["role"]] >= per_role_cap:
            continue
        selected.append(m)
        role_bucket[m["role"]] += 1

    # Fill remaining capacity if under max_motifs
    if len(selected) < max_motifs:
        sel_ids = {m["id"] for m in selected}
        for m in all_motifs:
            if len(selected) >= max_motifs:
                break
            if m["id"] not in sel_ids:
                selected.append(m)
                sel_ids.add(m["id"])

    for m in selected:
        role_counts[m["role"]] += 1
        scale_counts[m["scale"]] += 1

    payload = {
        "version": 1,
        "corpus_dir": str(corpus_dir),
        "files_scanned": scanned,
        "submodels_extracted": submodels_seen,
        "clusters_extracted": clusters_seen,
        "total_unique_motifs": len(selected),
        "roles": dict(role_counts.most_common()),
        "scales": dict(scale_counts.most_common()),
        "motifs": selected,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")

    if verbose:
        print(
            f"[motif_miner] Scanned {scanned}/{len(files)} MOCs -> "
            f"{len(selected)} unique canonical motifs saved to {out_path} "
            f"({out_path.stat().st_size / 1024:.1f} KB)"
        )
        print(f"  Scales: {dict(scale_counts)}")
        print(f"  Roles:  {dict(role_counts.most_common())}")
    return payload


class MotifLibrary:
    """In-memory RAG index & live `BrickSDK` instantiator for mined AFOL motifs."""

    def __init__(self, data: Dict[str, Any]) -> None:
        self.meta = {k: v for k, v in data.items() if k != "motifs"}
        self.motifs: List[Dict[str, Any]] = list(data.get("motifs", []))
        self._by_id: Dict[str, Dict[str, Any]] = {m["id"]: m for m in self.motifs}

        # Build lightweight IDF weights over tags + top_parts + role + name tokens
        self._doc_tokens: List[set[str]] = []
        df: collections.Counter[str] = collections.Counter()
        for m in self.motifs:
            toks = set(m.get("tags", []))
            toks.add(m.get("role", ""))
            toks.add(m.get("scale", ""))
            toks.update(m.get("top_parts", []))
            toks.update(t.lower() for t in re.split(r"[^A-Za-z0-9]+", m.get("name", "")) if len(t) >= 2)
            self._doc_tokens.append(toks)
            for t in toks:
                df[t] += 1
        n_docs = max(1, len(self.motifs))
        self._idf: Dict[str, float] = {t: math.log((n_docs + 1.0) / (c + 1.0)) + 1.0 for t, c in df.items()}

    @classmethod
    def load(cls, path: Path = DEFAULT_LIBRARY_PATH) -> "MotifLibrary":
        if not path.exists():
            raise FileNotFoundError(
                f"MotifLibrary not found at {path}. Run `python python/forge/motif_miner.py` first."
            )
        return cls(json.loads(path.read_text(encoding="utf-8")))

    @classmethod
    def load_default(cls) -> "MotifLibrary":
        return cls.load(DEFAULT_LIBRARY_PATH)

    def get(self, motif_id: str) -> Dict[str, Any]:
        if motif_id not in self._by_id:
            raise KeyError(f"Unknown motif_id: {motif_id}")
        return self._by_id[motif_id]

    def search(
        self,
        query: str = "",
        *,
        role: str = "",
        scale: str = "",
        min_pieces: int = 3,
        max_pieces: int = 95,
        require_snot: bool = False,
        top_k: int = 6,
        include_pieces: bool = False,
    ) -> List[Dict[str, Any]]:
        q_tokens = {t.lower() for t in re.split(r"[^A-Za-z0-9_-]+", query) if len(t) >= 2}
        scored: List[Tuple[float, Dict[str, Any]]] = []

        for m, toks in zip(self.motifs, self._doc_tokens):
            if role and m["role"] != role:
                continue
            if scale and m["scale"] != scale:
                continue
            pc = m["pieces_count"]
            if pc < min_pieces or pc > max_pieces:
                continue
            if require_snot and m["snot_ratio"] < 0.12:
                continue

            score = m.get("quality", 1.0) * 0.25 + math.log1p(m.get("frequency", 1)) * 0.5
            if q_tokens:
                overlap = 0.0
                for qt in q_tokens:
                    if qt in toks:
                        overlap += self._idf.get(qt, 1.5)
                    elif any(qt in dt for dt in toks):
                        overlap += 0.6
                if overlap <= 0.0:
                    continue
                score += overlap * 2.0
            scored.append((score, m))

        scored.sort(key=lambda x: x[0], reverse=True)
        results: List[Dict[str, Any]] = []
        for sc, m in scored[:top_k]:
            entry = {
                "id": m["id"],
                "name": m["name"],
                "role": m["role"],
                "scale": m["scale"],
                "pieces_count": m["pieces_count"],
                "snot_ratio": m["snot_ratio"],
                "angle_ratio": m["angle_ratio"],
                "bbox_ldu": m["bbox_ldu"],
                "top_parts": m["top_parts"],
                "frequency": m["frequency"],
                "score": round(sc, 3),
            }
            if include_pieces:
                entry["pieces"] = m["pieces"]
            results.append(entry)
        return results

    def instantiate(
        self,
        asm: Any,
        motif_id: str,
        offset: Sequence[float] = (0.0, 0.0, 0.0),
        *,
        rot: Any = "r0",
        palette_override: Optional[Dict[str, Any]] = None,
        mirror_x: bool = False,
        group: Optional[str] = None,
        strict: bool = False,
    ) -> Dict[str, Any]:
        """Adapts & instantiates a canonical motif into a live `BrickSDK.Assembly`,
        resolving semantic colour slots and checking every piece through `bm forge serve`."""
        m = self.get(motif_id)
        if isinstance(rot, str):
            r_map = {
                "r0": np.eye(3),
                "r1": np.array([[0, 0, -1], [0, 1, 0], [1, 0, 0]], dtype=np.float64),
                "r2": np.array([[-1, 0, 0], [0, 1, 0], [0, 0, -1]], dtype=np.float64),
                "r3": np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]], dtype=np.float64),
            }
            rmat = r_map.get(rot, np.eye(3))
        else:
            rmat = np.array(rot, dtype=np.float64).reshape((3, 3))

        off = np.array(offset, dtype=np.float64)
        pal_over = palette_override or {}
        ops: List[Dict[str, Any]] = []
        for idx, p in enumerate(m["pieces"]):
            lp = np.array(p["pos"], dtype=np.float64)
            lr = np.array(p["rot"], dtype=np.float64).reshape((3, 3))
            wp = off + rmat @ lp
            wr = rmat @ lr
            slot = p["slot"]
            col: Any = pal_over.get(slot, 0 if slot == "rubber" else slot)
            ops.append({
                "op": "place",
                "part": p["part"],
                "pos": [round(float(wp[0]), 3), round(float(wp[1]), 3), round(float(wp[2]), 3)],
                "rot": [round(float(v), 6) for v in wr.ravel()],
                "colour": col,
                "name": f"{motif_id}_{idx}",
            })
        return asm.batch(
            ops,
            mirror_x=mirror_x,
            atomic=strict,
            group=group or m["role"],
            strict=strict,
        )


def main() -> None:
    ap = argparse.ArgumentParser(description="Mine AFOL motifs from Studio .io MOCs.")
    ap.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS_DIR)
    ap.add_argument("--out", type=Path, default=DEFAULT_LIBRARY_PATH)
    ap.add_argument("--max-motifs", type=int, default=1200)
    args = ap.parse_args()
    mine_corpus(args.corpus, args.out, max_motifs=args.max_motifs)


if __name__ == "__main__":
    main()
