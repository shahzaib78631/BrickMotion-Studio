"""Master Real-Vehicle Corpus Builder for BrickGen-Auto.

Ingests ALL genuine wheeled/ground LEGO vehicles across:
  - Tier 1 (`source=1`, MOC):   `/Users/mac/Projects/BrickMotion-Data/MOC/cars8` + vehicle MOCs in `MOC/`
  - Tier 2 (`source=2`, OMR):   Official LEGO vehicle sets in `/Users/mac/Projects/BrickMotion-Data/omr/models/`
  - Tier 3 (`source=3`, BNet):  Curated rich vehicles (>=42 parts, >=12 unique parts, with wheels) from `corpus_v3`

Applies:
  - Exact canonical vehicle alignment (X=0 symmetry plane, -Z front, Y_up=0 ground)
  - Atomic bilateral SymBrick pair collapse (compresses 400+ piece MOCs into ~220 tokens!)
  - 6-Stage automotive functional build ordering with strict causal connector-graph parent pointers
  - High-res `(7, 16, 12, 32)` semantic+RGB 3D Vehicle Blueprint + role mask for 24x palette augmentation
  - Multi-caption automotive descriptions (with color-template substitution!) + Metal `bmshot` CLIP Vision embeddings!
"""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ..blueprint import load_ldraw_color_rgba
from ..clip_encoder import ClipBpeTokenizer, ClipEncoder
from ..corpus import FALLBACK_COLOR_NAMES, base_mold_fallback, clean_filename_title, load_color_names
from ..geometry import ROT24, ldraw_bbox_to_yup, world_bbox_from_local
from ..native import ROOT, BrickGenNative
from . import DATA_ROOT, DEFAULT_CORPUS_DIR, DEFAULT_V3_CORPUS
from .blueprint3d import (
    VBP_CH,
    VBP_GX,
    VBP_GY,
    VBP_GZ,
    VBP_SCALE_DIM,
    compute_vehicle_box,
    rasterize_vehicle_blueprint,
    render_vehicle_blueprint_sheet,
)
from .canonical import (
    HINGE_CLIP_PART_IDS,
    INTERIOR_PART_IDS,
    MUDGUARD_PART_IDS,
    SNOT_PART_IDS,
    WINDSCREEN_PART_IDS,
    build_chiral_mirror_map,
    collapse_and_order_vehicle,
    compute_chiral_local_rot_correction,
    is_glass_part,
    is_sculpted_part,
    is_wheel_part,
    load_part_catalog_map,
    strip_stem,
)

BMSHOT = ROOT / "native/build/render/bmshot"
CARS8_DIR = DATA_ROOT / "MOC" / "cars8"
MOC_ROOT_DIR = DATA_ROOT / "MOC"
OMR_DIR = DATA_ROOT / "omr"

MAX_TOKENS = 448
MIN_PIECES = 36
MAX_RAW_PIECES = 1100

EXCLUDE_KEYWORDS = (
    "star wars", "spaceship", "starfighter", "shuttle", "airplane", "aeroplane",
    "biplane", "fighter jet", "aircraft", "helicopter", "chopper", "boat", "ship",
    "yacht", "submarine", "train", "locomotive", "castle", "house", "cottage",
    "villa", "tower", "skyscraper", "skyline", "architecture", "fabuland",
    "brickheadz", "minifig", "dragon", "dinosaur", "mech", "robot", "animal",
    "x-wing", "tie fighter", "millennium", "mediator", "galaxy", "rocket",
)
VEHICLE_KEYWORDS = (
    "speed champions", "racers", "car", "truck", "formula", "ferrari", "porsche",
    "lamborghini", "bugatti", "ford", "chevrolet", "audi", "mclaren", "dodge",
    "jeep", "van", "bus", "tractor", "buggy", "rally", "dragster", "hot rod",
    "coupe", "pickup", "suv", "taxi", "police", "fire", "ambulance", "camper",
    "roadster", "convertible", "supercar", "hypercar", "nascar", "monster",
    "off-road", "crawler", "loader", "excavator", "bulldozer", "forklift",
    "dumper", "tanker", "limousine", "kart", "racer", "f1", "sedan", "wagon",
    "hummer", "batmobile", "tumbler", "delorean", "ecto-1", "mini cooper",
    "beetle", "mustang", "corvette", "camaro", "charger", "challenger", "civic",
    "supra", "skyline", "bmw", "mercedes", "volvo", "scania", "mack", "land rover",
    "rover", "snowcat", "aston martin", "maserati", "alfa romeo", "lancia",
    "nissan", "mazda", "toyota", "honda", "subaru", "mitsubishi", "volkswagen",
    "pagani", "koenigsegg", "bentley", "jaguar", "lotus", "peugeot", "renault",
    "fiat", "pontiac", "plymouth", "bronco", "raptor", "unimog", "pickup",
    "semi", "rig", "gt", "gt3", "gt40", "gt500", "911", "rx7", "rx-7", "countach",
    "stratos", "quattro", "cossie", "cosworth", "miata", "s2000", "nsx", "gtr",
)

# Archetype classifier from title + dimensions + part features
ARCHETYPE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("formula 1 open-wheel race car", ("f1", "formula", "grand prix", "indy", "open wheel")),
    ("dragster race car", ("dragster", "top fuel", "funny car")),
    ("classic hot rod", ("hot rod", "hotrod", "rat rod", "1932", "coupe 32")),
    ("6x6 off-road expedition truck", ("6x6", "unimog", "expedition", "overland", "camper")),
    ("heavy semi-truck rig", ("semi", "tractor", "rig", "mack", "scania", "volvo", "peterbilt", "flatbed", "dumper", "loader", "excavator", "fire engine", "fire truck")),
    ("off-road pickup truck", ("pickup", "f-150", "f-250", "f150", "raptor", "c10", "bronco", "heavy duty", "land rover", "defender", "discovery", "jeep", "hummer", "crawler", "trophy", "baja", "4x4", "off-road", "offroad", "suv", "truck")),
    ("van", ("van", "kei", "astro", "microvan", "minibus", "bus", "ambulance", "camper")),
    ("rally race car", ("rally", "stratos", "quattro", "delta", "integrale", "subaru", "impreza", "wrx", "lancer", "evo", "escort", "cosworth", "cossie", "group b")),
    ("Le Mans endurance prototype race car", ("lemans", "le mans", "lmp", "gt40", "ford gt", "24 hours", "daytona", "prototype", "962", "917")),
    ("futuristic concept vehicle", ("batmobile", "tumbler", "cyber", "cybertruck", "futuristic", "sci-fi", "spinner", "concept", "delorean", "hover")),
    ("1980s wedge supercar", ("countach", "diablo", "testarossa", "f40", "esprit", "wedge", "m1", "de tomaso", "pantera")),
    ("mid-engine supercar", ("ferrari", "lamborghini", "mclaren", "bugatti", "pagani", "koenigsegg", "supercar", "hypercar", "corvette", "c8", "r8", "nsx", "aventador", "huracan", "senna", "chiron", "laferrari", "enzo", "488", "458", "296", "stradale")),
    ("classic muscle car", ("mustang", "camaro", "charger", "challenger", "shelby", "gt500", "falcon", "chevelle", "barracuda", "cuda", "firebird", "trans am", "pontiac", "gto", "muscle", "corvette c3")),
    ("JDM sports coupe", ("rx7", "rx-7", "skyline", "gtr", "gt-r", "supra", "silvia", "s15", "ae86", "trueno", "miata", "mx-5", "s2000", "civic", "350z", "370z", "240z", "jdm", "drift", "initial d")),
    ("station wagon", ("wagon", "estate", "rs6", "avant", "touring", "shooting brake")),
    ("convertible roadster", ("convertible", "roadster", "spider", "spyder", "cabriolet", "speedster")),
    ("grand tourer sports coupe", ("porsche", "911", "gt3", "aston martin", "db9", "db5", "bmw", "m3", "m4", "e30", "audi", "rs7", "maserati", "mercedes", "amg", "jaguar", "bentley", "alfa romeo", "coupe", "gt", "sedan", "mini", "beetle", "golf")),
)


def infer_archetype(title: str, span_x: float, span_y: float, span_z: float, n_pieces: int) -> str:
    tl = title.lower()
    for arch, kws in ARCHETYPE_RULES:
        if any(k in tl for k in kws):
            return arch
    # Fallback from physical proportions
    aspect_hl = span_y / max(span_z, 40.0)
    if aspect_hl >= 0.48:
        return "off-road utility truck"
    if aspect_hl <= 0.27:
        return "low-slung aerodynamic supercar"
    if span_z / max(span_x, 40.0) >= 2.55:
        return "long-wheelbase grand tourer"
    return "custom LEGO sports car"


def width_label(span_x_ldu: float) -> str:
    studs = span_x_ldu / 20.0
    if studs < 7.2:
        return "6-wide"
    if studs < 9.8:
        return "8-wide Speed Champions"
    if studs < 12.8:
        return "10-wide"
    if studs < 15.5:
        return "12-wide"
    return "16-wide collector"


def describe_vehicle_features(
    stems: list[str],
    colors: np.ndarray,
    snot_ratio: float,
    sculpted_ratio: float,
    has_angled: bool,
    cat_map: dict[str, tuple[str, str]],
) -> list[str]:
    feats: list[str] = []
    sset = set(stems)
    cset = set(int(c) for c in colors.tolist())

    if snot_ratio >= 0.22:
        feats.append("detailed sideways SNOT bodywork")
    elif snot_ratio >= 0.10:
        feats.append("SNOT tiled body panels")
    if sculpted_ratio >= 0.40:
        feats.append("smooth curved slopes and wedge sculpting")
    if sset & MUDGUARD_PART_IDS:
        feats.append("molded wheel arch mudguards")
    if sset & WINDSCREEN_PART_IDS:
        feats.append("angled tinted windscreen")
    if sset & INTERIOR_PART_IDS:
        feats.append("detailed cockpit with seat and steering wheel")
    if "2412b" in sset or "61409" in sset:
        feats.append("recessed front grille and cooling vents")
    if 36 in cset:
        feats.append("translucent red taillights")
    if (47 in cset or 46 in cset or 57 in cset):
        feats.append("detailed headlights")
    if sset & HINGE_CLIP_PART_IDS or has_angled:
        feats.append("angled aero trim and clip-mounted details")
    if "3062b" in sset or "85861" in sset or "4589" in sset:
        feats.append("exhaust pipes")
    return feats[:6]


def build_vehicle_captions(
    title: str,
    archetype: str,
    w_label: str,
    color_desc: str,
    feats: list[str],
    n_pieces: int,
    unique_parts: int,
) -> tuple[list[str], str]:
    """Return `(3 rich natural-language captions, template_caption_with_{COLOR_DESC})`."""
    clean_t = clean_filename_title(title)
    feat_str = ", ".join(feats[:4]) if feats else "four wheels and sculpted bodywork"
    feat_str2 = ", ".join(feats[1:5]) if len(feats) > 2 else feat_str

    # Strip trailing generic noise like "V1", "MOD", "(1)" for clean natural phrasing
    nice_name = re.sub(r"\b(8w|8wide|6w|mod|v\d+|copy)\b", "", clean_t, flags=re.I)
    nice_name = re.sub(r"\(\d+\)", "", nice_name)
    nice_name = re.sub(r"\s+", " ", nice_name).strip()

    tpl_primary = (
        f"A detailed {w_label} LEGO MOC {archetype} ({nice_name}) in {{COLOR_DESC}} "
        f"featuring {feat_str}."
    ) if nice_name and len(nice_name) >= 3 else (
        f"A detailed {w_label} LEGO MOC {archetype} in {{COLOR_DESC}} featuring {feat_str}."
    )

    c1 = tpl_primary.format(COLOR_DESC=color_desc)
    c2 = f"Custom human-designed {w_label} {color_desc} LEGO {archetype} with {feat_str2}."
    c3 = (
        f"Complex {n_pieces}-piece LEGO {archetype}"
        + (f" inspired by {nice_name}" if nice_name and len(nice_name) >= 3 else "")
        + f", painted {color_desc}, built with {unique_parts} unique parts and {feat_str}."
    )
    return [c1, c2, c3], tpl_primary


def color_desc_from_codes(pri: int, sec: int, acc: int, color_names: dict[int, str]) -> str:
    p = color_names.get(int(pri), "red")
    s = color_names.get(int(sec), "") if sec >= 0 and sec != pri else ""
    a = color_names.get(int(acc), "") if acc >= 0 and acc not in (pri, sec) else ""
    if s and a:
        return f"{p} with {s} and {a} accents"
    if s:
        return f"{p} and {s}"
    return p


def _model_to_ldr_text(stems: list[str], colors: np.ndarray, matrices: np.ndarray) -> str:
    lines = ["0 canonical_vehicle", "0 Name: vehicle.ldr"]
    for s, c, m in zip(stems, colors, matrices):
        nums = " ".join(f"{round(float(v), 4) + 0.0:g}" for v in [*m[:3, 3], *m[:3, :3].flat])
        lines.append(f"1 {int(c)} {nums} {s}.dat")
    lines.append("0 NOFILE")
    return "\n".join(lines) + "\n"


def _render_single_vehicle_png(args: tuple[int, str, Path, int]) -> tuple[int, Path | None]:
    idx, ldr_text, out_png, size = args
    if not BMSHOT.exists():
        return idx, None
    with tempfile.TemporaryDirectory() as td:
        ldr_path = Path(td) / "v.ldr"
        ldr_path.write_text(ldr_text)
        # Front-3/4 canonical angle (-Z is front, +X is right -> azimuth ~ -0.68 rad or 2.45 rad;
        # bmshot azimuth 0 views from +Z or -Z; let's render crisp front-3/4 view!)
        cmd = [
            str(BMSHOT),
            str(ldr_path),
            "--out",
            str(out_png),
            "--size",
            f"{size}x{size}",
            "--azimuth",
            "2.45",
            "--elevation",
            "0.42",
            "--studio",
            "--no-floor",
        ]
        res = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if res.returncode == 0 and out_png.exists():
            return idx, out_png
    return idx, None


def _load_omr_metadata() -> tuple[dict[str, str], dict[str, str]]:
    """Return `(set_num -> name, set_num -> full_theme)` from OMR index + CSVs."""
    names: dict[str, str] = {}
    idx_path = OMR_DIR / "index.jsonl"
    if idx_path.exists():
        for ln in idx_path.read_text().splitlines():
            try:
                d = json.loads(ln)
                num = str(d.get("number", "")).strip()
                if num:
                    names[num] = str(d.get("name", ""))
            except Exception:
                pass
    themes_raw: dict[str, tuple[str, str]] = {}
    th_csv = OMR_DIR / "themes.csv"
    if th_csv.exists():
        with open(th_csv) as f:
            for r in csv.DictReader(f):
                themes_raw[r["id"]] = (r["name"], r.get("parent_id", ""))
    set_theme_id: dict[str, str] = {}
    sets_csv = OMR_DIR / "sets.csv"
    if sets_csv.exists():
        with open(sets_csv) as f:
            for r in csv.DictReader(f):
                sn = r["set_num"]
                set_theme_id[sn] = r["theme_id"]
                names.setdefault(sn, r["name"])

    def _full_th(tid: str) -> str:
        out, seen = [], set()
        while tid and tid not in seen and tid in themes_raw:
            seen.add(tid)
            nm, pid = themes_raw[tid]
            out.append(nm)
            tid = pid
        return " / ".join(reversed(out))

    full_themes = {sn: _full_th(tid) for sn, tid in set_theme_id.items()}
    return names, full_themes


def _dedup_family_key(title: str) -> str:
    """Group minor color/mod variants of the same car (e.g. '2016 Ford GT for EPS' / 'for MSU') into one split group."""
    s = clean_filename_title(title).lower()
    s = re.sub(r"\b(for\s+\w+|v\d+|mod|red|blue|white|black|yellow|green|orange|copy|\d+\s*wide|\d+w)\b", "", s)
    s = re.sub(r"\(\d+\)", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s[:36] or title.lower()[:36]


def build_vehicle_corpus(
    out_dir: Path = DEFAULT_CORPUS_DIR,
    include_bricknet: bool = True,
    max_bricknet: int = 1200,
    render_vision: bool = True,
    render_workers: int = 4,
    val_frac: float = 0.10,
    seed: int = 42,
) -> dict[str, Any]:
    """Build the complete canonical, symmetry-collapsed, 6-stage, high-res 3D blueprint Vehicle Corpus."""
    t0 = time.time()
    out_dir.mkdir(parents=True, exist_ok=True)
    renders_dir = out_dir / "renders"
    renders_dir.mkdir(parents=True, exist_ok=True)

    nat = BrickGenNative(use_studio=True)
    cat_map = load_part_catalog_map()
    color_names = load_color_names()
    color_rgba_map = load_ldraw_color_rgba()

    # Load BrickGen v3 vocab stems as fallback targets for patterned/printed parts
    v3_parts_set: set[str] = set()
    v3_vocab_path = DEFAULT_V3_CORPUS / "vocab.json"
    if v3_vocab_path.exists():
        v3_parts_set = set(json.loads(v3_vocab_path.read_text()).get("parts", []))

    # Build global chiral mirror map across all catalog + v3 parts
    all_known_parts = set(cat_map.keys()) | v3_parts_set
    mirror_map_full = build_chiral_mirror_map(all_known_parts, cat_map)

    raw_records: list[dict[str, Any]] = []
    seen_geom_hashes: set[str] = set()
    stats = Counter()

    def _ingest_loaded(
        pieces: list[dict],
        edges: list[tuple[int, int]],
        title: str,
        source_id: int,
        require_wheels: bool = True,
        min_sym: float = 0.65,
        extra_caption: str = "",
    ) -> bool:
        n = len(pieces)
        if n < MIN_PIECES or n > MAX_RAW_PIECES:
            stats[f"skip_size_s{source_id}"] += 1
            return False

        stems_raw = [strip_stem(p["part"]) for p in pieces]
        # Clean printed/custom mold IDs where needed and drop parts without valid meshes
        valid_idx: list[int] = []
        clean_stems: list[str] = []
        local_bbs: list[np.ndarray] = []
        for idx, s in enumerate(stems_raw):
            # Reject Studio custom GUID blobs
            if len(s) > 18 and "_" in s:
                continue
            bb, has_mesh, n_conns = nat.part_info(s)
            if not has_mesh:
                fb = base_mold_fallback(s, all_known_parts)
                if fb is not None:
                    bb2, hm2, nc2 = nat.part_info(fb)
                    if hm2:
                        s, bb, has_mesh, n_conns = fb, bb2, hm2, nc2
            if not has_mesh:
                continue
            valid_idx.append(idx)
            clean_stems.append(s)
            local_bbs.append(bb)

        if len(valid_idx) < MIN_PIECES or len(valid_idx) < 0.80 * n:
            stats[f"skip_missing_mesh_s{source_id}"] += 1
            return False

        # Check wheel presence for automotive authenticity
        wheel_cnt = sum(1 for s in clean_stems if is_wheel_part(s, cat_map))
        if require_wheels and wheel_cnt < 2:
            stats[f"skip_no_wheels_s{source_id}"] += 1
            return False

        # Remap edges to valid_idx
        old_to_new = {old: new for new, old in enumerate(valid_idx)}
        remapped_edges = [(old_to_new[u], old_to_new[v]) for u, v in edges if u in old_to_new and v in old_to_new]

        mats = np.array([pieces[i]["matrix"] for i in valid_idx], dtype=np.float64).reshape(-1, 4, 4)
        cols = [int(pieces[i]["color"]) for i in valid_idx]
        lb_arr = np.stack(local_bbs, axis=0).astype(np.float32)

        # Dedup by exact sorted (stem, rounded_pos) geometry fingerprint
        sig = hashlib.sha256(
            "|".join(sorted(f"{s}:{int(round(m[0,3]))},{int(round(m[1,3]))},{int(round(m[2,3]))}" for s, m in zip(clean_stems, mats))).encode()
        ).hexdigest()[:20]
        if sig in seen_geom_hashes:
            stats[f"skip_dup_s{source_id}"] += 1
            return False

        seq = collapse_and_order_vehicle(
            stems=clean_stems,
            colors=cols,
            matrices=mats,
            local_bboxes=lb_arr,
            edges=remapped_edges,
            mirror_map=mirror_map_full,
            cat_map=cat_map,
            max_tokens=MAX_TOKENS,
        )

        if seq.sym_ratio < min_sym:
            stats[f"skip_low_sym_s{source_id}"] += 1
            return False

        # Compute vehicle box & aspect-matched (7, 16, 12, 32) blueprint
        scale_vec = compute_vehicle_box(seq.full_bboxes_yup, seq.wheel_z_front, seq.wheel_z_rear)
        # Skip wildly un-carlike towering/tiny shapes (e.g. a crane tower or flat baseplate)
        sx, sy, sz = float(scale_vec[0]), float(scale_vec[1]), float(scale_vec[2])
        if sz < 100.0 or sx < 60.0 or sy > sz * 1.15:
            stats[f"skip_aspect_s{source_id}"] += 1
            return False

        bp_grid, role_grid, scale_vec = rasterize_vehicle_blueprint(
            bboxes_yup=seq.full_bboxes_yup,
            stems=seq.full_stems,
            colors=seq.full_colors,
            color_roles=seq.full_color_roles,
            cat_map=cat_map,
            color_rgba_map=color_rgba_map,
            scale_vec=scale_vec,
            wheel_z_front=seq.wheel_z_front,
            wheel_z_rear=seq.wheel_z_rear,
        )
        if int((bp_grid[0] > 0.5).sum()) < 80:
            stats[f"skip_empty_bp_s{source_id}"] += 1
            return False

        seen_geom_hashes.add(sig)
        arch = infer_archetype(title + " " + extra_caption, sx, sy, sz, seq.raw_piece_count)
        wl = width_label(sx)
        cdesc = color_desc_from_codes(seq.primary_color, seq.secondary_color, seq.accent_color, color_names)
        feats = describe_vehicle_features(
            seq.full_stems, seq.full_colors, seq.snot_ratio, seq.sculpted_ratio, bool(seq.is_angled.any()), cat_map
        )
        captions, tpl_caption = build_vehicle_captions(
            title, arch, wl, cdesc, feats, seq.raw_piece_count, len(set(seq.full_stems))
        )
        if extra_caption and len(extra_caption) >= 20:
            captions.append(extra_caption.strip())

        raw_records.append(
            {
                "title": title,
                "family": _dedup_family_key(title),
                "source": source_id,
                "archetype": arch,
                "width_label": wl,
                "seq": seq,
                "bp_grid": bp_grid,
                "role_grid": role_grid,
                "scale_vec": scale_vec,
                "captions": captions,
                "tpl_caption": tpl_caption,
                "ldr_text": _model_to_ldr_text(seq.full_stems, seq.full_colors, seq.full_matrices)
                if source_id in (1, 2)
                else "",
            }
        )
        stats[f"kept_s{source_id}"] += 1
        return True

    # ── 1. Tier 1: Real Human Car MOCs (MOC/cars8 + vehicle files in MOC/) ──
    print("Stage 1/4: Loading real human MOCs from MOC/cars8 & MOC/...")
    moc_files: list[Path] = []
    if CARS8_DIR.exists():
        moc_files.extend(sorted(p for p in CARS8_DIR.iterdir() if p.is_file() and p.suffix.lower() in {".io", ".mpd", ".ldr"}))
    if MOC_ROOT_DIR.exists():
        for p in sorted(MOC_ROOT_DIR.iterdir()):
            if p.is_file() and p.suffix.lower() in {".io", ".mpd", ".ldr"}:
                nl = p.stem.lower()
                if any(k in nl for k in VEHICLE_KEYWORDS) and not any(b in nl for b in EXCLUDE_KEYWORDS):
                    moc_files.append(p)

    for f in moc_files:
        res = nat.load_model(f, check_overlaps=False, check_stability=False)
        if not res.get("ok"):
            stats["load_fail_moc"] += 1
            continue
        _ingest_loaded(
            res.get("pieces") or [],
            [(int(e[0]), int(e[1])) for e in (res.get("edges") or [])],
            title=f.stem,
            source_id=1,
            require_wheels=False,  # allow hover/cyber/concept cars in cars8!
            min_sym=0.60,
        )
    print(f"  MOC cars kept: {stats['kept_s1']} (from {len(moc_files)} files)")

    # ── 2. Tier 2: Official LEGO OMR Vehicle Sets ──
    print("Stage 2/4: Loading official LEGO OMR vehicle sets...")
    omr_names, omr_themes = _load_omr_metadata()
    omr_models_dir = OMR_DIR / "models"
    omr_files = sorted(omr_models_dir.iterdir()) if omr_models_dir.exists() else []
    omr_candidates = 0
    for f in omr_files:
        if not f.is_file() or f.suffix.lower() not in {".mpd", ".ldr", ".io"}:
            continue
        sn = f.stem
        nm = omr_names.get(sn, sn)
        th = omr_themes.get(sn, "")
        blob = (nm + " " + th).lower()
        if any(b in blob for b in EXCLUDE_KEYWORDS):
            continue
        if not any(k in blob for k in VEHICLE_KEYWORDS):
            continue
        omr_candidates += 1
        res = nat.load_model(f, check_overlaps=False, check_stability=False)
        if not res.get("ok"):
            stats["load_fail_omr"] += 1
            continue
        _ingest_loaded(
            res.get("pieces") or [],
            [(int(e[0]), int(e[1])) for e in (res.get("edges") or [])],
            title=f"{nm} ({th})" if th else nm,
            source_id=2,
            require_wheels=True,
            min_sym=0.68,
        )
    print(f"  OMR vehicles kept: {stats['kept_s2']} (from {omr_candidates} candidates)")

    # ── 3. Tier 3: Curated High-Craftsmanship BrickNet Vehicles from corpus_v3 ──
    if include_bricknet and v3_vocab_path.exists() and (DEFAULT_V3_CORPUS / "train.npz").exists():
        print("Stage 3/4: Extracting curated rich BrickNet vehicles from corpus_v3...")
        v3_v = json.loads(v3_vocab_path.read_text())
        v3_parts = v3_v["parts"]
        v3_colors = [int(c) for c in v3_v["colors"]]
        v3_meta = json.loads((DEFAULT_V3_CORPUS / "meta_train.json").read_text())
        v3_npz = np.load(DEFAULT_V3_CORPUS / "train.npz", allow_pickle=False)
        seq_ptr = v3_npz["seq_ptr"]
        part_id_arr = v3_npz["part_id"]
        color_id_arr = v3_npz["color_id"]
        parent_arr = v3_npz["parent"]
        xyz_arr = v3_npz["xyz"]
        rot24_arr = v3_npz["rot24"]

        # Rank BrickNet vehicles by piece count & richness
        bn_cands: list[tuple[int, int, str, str]] = []
        for idx, meta in enumerate(v3_meta):
            if int(meta.get("source", 0)) != 1:
                continue
            npcs = int(meta.get("n_parts", 0))
            if npcs < 42:
                continue
            cap = str(meta.get("caption", ""))
            cl = cap.lower()
            if any(b in cl for b in EXCLUDE_KEYWORDS):
                continue
            if any(k in cl for k in ("car", "truck", "coupe", "supercar", "racer", "pickup", "suv", "van", "jeep", "formula", "buggy", "rally", "vehicle", "tractor", "loader", "excavator", "taxi", "ambulance", "police car", "fire truck", "hot rod", "dragster")):
                bn_cands.append((npcs, idx, str(meta.get("name", f"bn_{idx}")), cap))
        bn_cands.sort(key=lambda x: -x[0])

        bn_kept = 0
        for npcs, idx, nm, cap in bn_cands:
            if bn_kept >= max_bricknet:
                break
            p0, p1 = int(seq_ptr[idx]), int(seq_ptr[idx + 1])
            stems_bn = [v3_parts[int(pid)] for pid in part_id_arr[p0:p1]]
            if len(set(stems_bn)) < 12:
                continue
            if sum(1 for s in stems_bn if is_wheel_part(s, cat_map)) < 2:
                continue
            cols_bn = [v3_colors[max(0, int(cid) - 1)] for cid in color_id_arr[p0:p1]]
            xyz_bn = xyz_arr[p0:p1].astype(np.float64)
            r24_bn = rot24_arr[p0:p1].astype(np.int64)
            par_bn = parent_arr[p0:p1].astype(np.int64)
            pieces_bn = []
            edges_bn = []
            for k in range(p1 - p0):
                m = np.eye(4, dtype=np.float64)
                m[:3, :3] = ROT24[r24_bn[k] % 24]
                m[0, 3] = xyz_bn[k, 0]
                m[1, 3] = -xyz_bn[k, 1]
                m[2, 3] = xyz_bn[k, 2]
                pieces_bn.append({"part": stems_bn[k], "color": cols_bn[k], "matrix": m.reshape(-1).tolist()})
                if par_bn[k] >= 0:
                    edges_bn.append((int(par_bn[k]), k))
            if _ingest_loaded(
                pieces_bn,
                edges_bn,
                title=nm,
                source_id=3,
                require_wheels=True,
                min_sym=0.70,
                extra_caption=cap,
            ):
                bn_kept += 1
        print(f"  Curated BrickNet vehicles kept: {stats['kept_s3']} (scanned {len(bn_cands)} >=42-part candidates)")

    if not raw_records:
        raise RuntimeError("No valid vehicles were loaded into corpus!")

    # ── 4. Build Focused Automotive Vocabulary & Exact Chiral Mirror Tables ──
    part_counter: Counter[str] = Counter()
    color_counter: Counter[int] = Counter()
    for rec in raw_records:
        part_counter.update(rec["seq"].full_stems)
        color_counter.update(int(c) for c in rec["seq"].full_colors.tolist())
    # Ensure all augmentation palette colors are always in color vocab!
    for p_c, s_c, a_c, _ in (
        (4, 0, 14, ""), (14, 0, 4, ""), (15, 0, 4, ""), (1, 15, 0, ""), (272, 15, 72, ""),
        (320, 0, 179, ""), (25, 0, 15, ""), (27, 0, 15, ""), (288, 19, 179, ""),
        (321, 0, 14, ""), (322, 15, 25, ""), (71, 0, 4, ""), (72, 0, 25, ""),
        (191, 0, 72, ""), (379, 15, 0, ""), (378, 19, 0, ""), (19, 70, 0, ""),
        (2, 15, 14, ""), (484, 0, 19, ""), (22, 0, 27, ""), (26, 0, 15, ""),
        (212, 15, 25, ""), (330, 0, 19, ""), (36, 46, 47, ""), (40, 41, 57, ""),
    ):
        color_counter[p_c] += 1
        color_counter[s_c] += 1
        color_counter[a_c] += 1

    # Also ensure mirror counterpart of every included chiral part is in vocab!
    vocab_part_set = {p for p, cnt in part_counter.items() if cnt >= 2}
    # Always keep ALL parts from Tier-1 MOCs even if count==1 (unique creative MOC parts!)
    for rec in raw_records:
        if rec["source"] == 1:
            vocab_part_set.update(rec["seq"].full_stems)
    for p in list(vocab_part_set):
        mp = mirror_map_full.get(p)
        if mp:
            _, hm, _ = nat.part_info(mp)
            if hm:
                vocab_part_set.add(mp)

    vocab_parts = sorted(vocab_part_set, key=lambda p: (-part_counter[p], p))
    part_to_idx = {p: i for i, p in enumerate(vocab_parts)}
    vocab_colors = sorted(color_counter.keys(), key=lambda c: (-color_counter[c], c))
    color_to_tok = {c: i + 1 for i, c in enumerate(vocab_colors)}  # 0 = PAD

    # Precompute per-part geometry, semantic flags, and exact chiral mirror rotation corrections!
    part_bboxes = []
    part_conns = []
    part_flags = []  # [is_wheel, is_glass, is_snot, is_hinge, is_sculpted]
    for p in vocab_parts:
        bb, _, nc = nat.part_info(p)
        part_bboxes.append(bb.tolist())
        part_conns.append(int(nc))
        part_flags.append(
            [
                int(is_wheel_part(p, cat_map)),
                int(p in WINDSCREEN_PART_IDS),
                int(p in SNOT_PART_IDS),
                int(p in HINGE_CLIP_PART_IDS),
                int(is_sculpted_part(p, cat_map)),
            ]
        )

    vocab_mirror_map: dict[str, str] = {}
    vocab_mirror_rot_corr: dict[str, int] = {}
    for p in vocab_parts:
        mp = mirror_map_full.get(p)
        if mp and mp in part_to_idx:
            vocab_mirror_map[p] = mp
            corr = compute_chiral_local_rot_correction(
                p, mp, np.array(part_bboxes[part_to_idx[p]], dtype=np.float32), np.array(part_bboxes[part_to_idx[mp]], dtype=np.float32)
            )
            if corr != 0:
                vocab_mirror_rot_corr[p] = int(corr)

    color_rgba_lut = [[0.0, 0.0, 0.0, 0.0]]
    for c in vocab_colors:
        color_rgba_lut.append(list(color_rgba_map.get(c, (0.58, 0.58, 0.58, 0.0))))

    vocab_obj = {
        "parts": vocab_parts,
        "colors": vocab_colors,
        "color_rgba": color_rgba_lut,
        "color_names": {str(c): color_names.get(c, FALLBACK_COLOR_NAMES.get(c, "gray")) for c in vocab_colors},
        "part_bboxes": part_bboxes,
        "part_conns": part_conns,
        "part_flags": part_flags,
        "mirror_map": vocab_mirror_map,
        "mirror_rot_corr": vocab_mirror_rot_corr,
        "max_tokens": MAX_TOKENS,
        "vbp_shape": [VBP_CH, VBP_GX, VBP_GY, VBP_GZ],
    }
    (out_dir / "vocab.json").write_text(json.dumps(vocab_obj))
    print(f"Vocab built: {len(vocab_parts)} unique automotive LEGO parts, {len(vocab_colors)} colors, {len(vocab_mirror_map)//2} chiral pairs.")

    # Filter any rare Tier-2/3 record that had a count==1 part dropped
    kept_records = [r for r in raw_records if all(s in part_to_idx for s in r["seq"].stems)]
    print(f"Total clean vehicles ready for encoding: {len(kept_records)}")

    # ── 5. Render Metal bmshot Hero Views & Encode CLIP Vision + Text Tokens ──
    print("Stage 4/4: Rendering Metal bmshot views & encoding CLIP Vision + Text embeddings...")
    img_emb_all = np.zeros((len(kept_records), 512), dtype=np.float16)
    has_img_all = np.zeros((len(kept_records),), dtype=bool)

    if render_vision and BMSHOT.exists():
        render_jobs = []
        for idx, rec in enumerate(kept_records):
            if rec["ldr_text"]:
                out_png = renders_dir / f"v_{idx:04d}.png"
                if not out_png.exists():
                    render_jobs.append((idx, rec["ldr_text"], out_png, 256))
        t_ren = time.time()
        if render_jobs:
            with concurrent.futures.ThreadPoolExecutor(max_workers=render_workers) as ex:
                list(ex.map(_render_single_vehicle_png, render_jobs))
        # Load all available PNGs and batch-encode with CLIP ViT-B/32 on MPS!
        clip_enc = ClipEncoder(device="mps", load_vision=True)
        png_idxs = []
        png_arrs = []
        for idx in range(len(kept_records)):
            p = renders_dir / f"v_{idx:04d}.png"
            if p.exists():
                im = Image.open(p).convert("RGB")
                png_idxs.append(idx)
                png_arrs.append(np.asarray(im, dtype=np.float32) / 255.0)
        if png_arrs:
            bs = 64
            for i in range(0, len(png_arrs), bs):
                vecs = clip_enc.encode_images(png_arrs[i : i + bs])
                for j, vec in enumerate(vecs):
                    ri = png_idxs[i + j]
                    img_emb_all[ri] = vec.astype(np.float16)
                    has_img_all[ri] = True
        print(f"  Rendered & CLIP-Vision-encoded {int(has_img_all.sum())} real MOC/OMR vehicles in {time.time()-t_ren:.1f}s")
        del clip_enc

    # Save a quick blueprint visual contact sheet of 6 real MOCs for human/agent verification!
    sample_sheets = []
    for rec in [r for r in kept_records if r["source"] == 1][:6]:
        sample_sheets.append(render_vehicle_blueprint_sheet(rec["bp_grid"], title=f"{rec['title'][:32]} ({rec['seq'].raw_piece_count}p -> {len(rec['seq'].stems)}t)"))
    if sample_sheets:
        cols_n = 2
        rows_n = (len(sample_sheets) + 1) // 2
        sw, sh = sample_sheets[0].size
        grid_im = Image.new("RGB", (sw * cols_n, sh * rows_n), (240, 242, 245))
        for si, sim in enumerate(sample_sheets):
            grid_im.paste(sim, ((si % cols_n) * sw, (si // cols_n) * sh))
        grid_im.save(out_dir / "sample_blueprints_16x12x32.png")

    # ── 6. Family-Grouped Stratified Train / Val Split ──
    rng = np.random.default_rng(seed)
    by_src_fam: dict[tuple[int, str], list[int]] = {}
    for idx, rec in enumerate(kept_records):
        by_src_fam.setdefault((rec["source"], rec["family"]), []).append(idx)

    train_idxs: list[int] = []
    val_idxs: list[int] = []
    for src in (1, 2, 3):
        fams = [k for k in by_src_fam if k[0] == src]
        rng.shuffle(fams)
        n_val_fams = max(1, int(round(len(fams) * val_frac))) if len(fams) >= 4 else 0
        for fi, fk in enumerate(fams):
            if fi < n_val_fams:
                val_idxs.extend(by_src_fam[fk])
            else:
                train_idxs.extend(by_src_fam[fk])

    tok = ClipBpeTokenizer()

    def _pack_split(indices: list[int], split_name: str) -> dict[str, Any]:
        part_ids, color_ids, color_roles = [], [], []
        sym_modes, stage_ids, parents = [], [], []
        xyzs, rot24s, rot6ds, bboxes, angleds = [], [], [], [], []
        seq_ptr = [0]
        sources, raw_pcs, snot_rs, sculpt_rs, sym_rs = [], [], [], [], []
        pri_cols, sec_cols, acc_cols = [], [], []
        bp_grids, role_grids, scale_vecs = [], [], []
        img_embs, has_imgs = [], []
        cap_ptr = [0]
        clip_tokens_list, clip_lens_list = [], []
        tpl_captions: list[str] = []
        meta_list: list[dict[str, Any]] = []

        for idx in indices:
            rec = kept_records[idx]
            s = rec["seq"]
            T = len(s.stems)
            part_ids.append(np.array([part_to_idx[p] for p in s.stems], dtype=np.int16))
            color_ids.append(np.array([color_to_tok.get(int(c), 1) for c in s.colors], dtype=np.int16))
            color_roles.append(s.color_roles.astype(np.int8))
            sym_modes.append(s.sym_mode.astype(np.int8))
            stage_ids.append(s.stage_id.astype(np.int8))
            parents.append(s.parent.astype(np.int16))
            xyzs.append(s.xyz.astype(np.float16))
            rot24s.append(s.rot24.astype(np.int8))
            rot6ds.append(s.rot6d.astype(np.float16))
            bboxes.append(s.bbox.astype(np.float16))
            angleds.append(s.is_angled.astype(bool))
            seq_ptr.append(seq_ptr[-1] + T)

            sources.append(rec["source"])
            raw_pcs.append(s.raw_piece_count)
            snot_rs.append(s.snot_ratio)
            sculpt_rs.append(s.sculpted_ratio)
            sym_rs.append(s.sym_ratio)
            pri_cols.append(s.primary_color)
            sec_cols.append(s.secondary_color)
            acc_cols.append(s.accent_color)

            bp_grids.append(rec["bp_grid"].astype(np.float16))
            role_grids.append(rec["role_grid"].astype(np.int8))
            scale_vecs.append(rec["scale_vec"].astype(np.float32))
            img_embs.append(img_emb_all[idx])
            has_imgs.append(bool(has_img_all[idx]))

            c_ids, c_lens = tok.encode_batch(rec["captions"])
            clip_tokens_list.append(c_ids.astype(np.int32))
            clip_lens_list.append(c_lens.astype(np.int16))
            cap_ptr.append(cap_ptr[-1] + len(rec["captions"]))
            tpl_captions.append(rec["tpl_caption"])

            meta_list.append(
                {
                    "title": rec["title"],
                    "source": rec["source"],
                    "archetype": rec["archetype"],
                    "width_label": rec["width_label"],
                    "raw_pieces": int(s.raw_piece_count),
                    "tokens": int(T),
                    "unique_parts": int(len(set(s.full_stems))),
                    "snot_ratio": round(float(s.snot_ratio), 3),
                    "sym_ratio": round(float(s.sym_ratio), 3),
                    "caption": rec["captions"][0],
                    "tpl_caption": rec["tpl_caption"],
                }
            )

        np.savez_compressed(
            out_dir / f"{split_name}.npz",
            part_id=np.concatenate(part_ids),
            color_id=np.concatenate(color_ids),
            color_role=np.concatenate(color_roles),
            sym_mode=np.concatenate(sym_modes),
            stage_id=np.concatenate(stage_ids),
            parent=np.concatenate(parents),
            xyz=np.concatenate(xyzs, axis=0),
            rot24=np.concatenate(rot24s),
            rot6d=np.concatenate(rot6ds, axis=0),
            bbox=np.concatenate(bboxes, axis=0),
            is_angled=np.concatenate(angleds),
            seq_ptr=np.array(seq_ptr, dtype=np.int64),
            source_id=np.array(sources, dtype=np.int8),
            raw_pieces=np.array(raw_pcs, dtype=np.int16),
            snot_ratio=np.array(snot_rs, dtype=np.float32),
            sculpted_ratio=np.array(sculpt_rs, dtype=np.float32),
            sym_ratio=np.array(sym_rs, dtype=np.float32),
            primary_color=np.array(pri_cols, dtype=np.int16),
            secondary_color=np.array(sec_cols, dtype=np.int16),
            accent_color=np.array(acc_cols, dtype=np.int16),
            bp_grid=np.stack(bp_grids, axis=0),
            role_grid=np.stack(role_grids, axis=0),
            scale_vec=np.stack(scale_vecs, axis=0),
            img_emb=np.stack(img_embs, axis=0),
            has_img=np.array(has_imgs, dtype=bool),
            cap_ptr=np.array(cap_ptr, dtype=np.int64),
            clip_tokens=np.concatenate(clip_tokens_list, axis=0),
            clip_lengths=np.concatenate(clip_lens_list, axis=0),
        )
        (out_dir / f"meta_{split_name}.json").write_text(json.dumps(meta_list, indent=1))
        return {"models": len(indices), "tokens": int(seq_ptr[-1]), "with_img": int(sum(has_imgs))}

    tr_info = _pack_split(train_idxs, "train")
    va_info = _pack_split(val_idxs, "val")

    summary = {
        "elapsed_s": round(time.time() - t0, 2),
        "total_models": len(kept_records),
        "train": tr_info,
        "val": va_info,
        "by_source": {
            "moc": int(sum(1 for r in kept_records if r["source"] == 1)),
            "omr": int(sum(1 for r in kept_records if r["source"] == 2)),
            "bricknet": int(sum(1 for r in kept_records if r["source"] == 3)),
        },
        "vocab_parts": len(vocab_parts),
        "vocab_colors": len(vocab_colors),
        "chiral_pairs": len(vocab_mirror_map) // 2,
        "stats": dict(stats),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    print("\n=== MASTER VEHICLE CORPUS COMPLETE ===")
    print(json.dumps(summary, indent=2))
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description="Build BrickGen-Auto canonical real-vehicle corpus")
    ap.add_argument("--out", type=str, default=str(DEFAULT_CORPUS_DIR))
    ap.add_argument("--no-bricknet", action="store_true")
    ap.add_argument("--max-bricknet", type=int, default=1200)
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    build_vehicle_corpus(
        out_dir=Path(args.out),
        include_bricknet=not args.no_bricknet,
        max_bricknet=args.max_bricknet,
        render_vision=not args.no_render,
        render_workers=args.workers,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
