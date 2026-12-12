#!/usr/bin/env python3
"""
BrickMotion Car8 Corpus Miner & Design-DNA Analyzer.

Scans any directory of real LEGO vehicle MOCs (.io Studio archives, .ldr, .mpd),
deduplicates identical files, extracts each vehicle's structural DNA:
  - Chassis family (65634 Speed Champions, Brick-Built 8-Wide, 6x6 Multi-Axle, Technic, etc.)
  - Exact dimensions (studs L x W x H) and piece count
  - Windscreen / canopy, wheel / tyre, and mudguard vocabulary
  - Top SNOT & sculpting parts across the entire corpus
  - Real human-curated LDraw colour palettes (primary / secondary / accent / trim / interior / rim)

Exports:
  1. JSON corpus index + mined palettes (`--out-json`, optionally loadable live by `bmcar.app`!)
  2. Markdown design-DNA report (`--out-md`)

Zero external dependencies — safe to re-run anytime new cars are added to the cars8 folder.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import io
import json
import math
import os
import re
import sys
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# Known signature LEGO vehicle parts for automatic architectural classification.
CHASSIS_PARTS = {
    "65634": "Speed Champions 8-Wide (65634)",
    "18974": "Speed Champions Arch (18974)",
    "65783": "Speed Champions Base (65783)",
    "52031": "6-Wide Car Base (52031)",
    "30029": "4-Wide Car Base (30029)",
}
CANOPY_PARTS = {
    "65633", "65632", "3383", "92583", "65631", "65734", "4176", "3823",
    "62360", "84954", "2437", "24607", "50986", "4474", "71944", "65768", "41883",
}
MUDGUARD_PARTS = {"18974", "35789", "49097", "65735", "50745", "62361", "98282", "18975"}
TYRE_PARTS = {
    "18977", "65700", "58090", "92402", "55978", "56898", "30648", "50945",
    "30391", "61480", "44309", "56891", "30028", "30028b", "55976", "6578", "6579b", "32180",
}
NEUTRAL_COLOURS = {0, 15, 16, 24, 71, 72, 179, 80, 308, 70, 19, 40, 47, 41, 36, 33, 46, 57, 182}
GLASS_COLOURS = {40, 47, 41, 43, 46, 33, 36}
INTERIOR_CANDIDATES = {19, 70, 308, 0, 72, 4, 320, 15, 28, 84}
RIM_CANDIDATES = {71, 72, 179, 15, 0, 297, 14, 4, 80}


def normalize_part(raw: str) -> str:
    p = raw.strip().replace("\\", "/").split("/")[-1].lower()
    if p.endswith(".dat"):
        p = p[:-4]
    return p


def _zip_read_text(zf: zipfile.ZipFile, name: str) -> Optional[str]:
    # Try Studio's standard .io format key first (same as studio_io.cpp), then unencrypted.
    for pwd in (b"soho0909", None):
        try:
            return zf.read(name, pwd=pwd).decode("utf-8-sig", errors="ignore")
        except (RuntimeError, zipfile.BadZipFile, OSError):
            continue
    return None


def read_ldraw_text(path: Path) -> Optional[str]:
    ext = path.suffix.lower()
    if ext in (".ldr", ".mpd"):
        try:
            return path.read_text(encoding="utf-8-sig", errors="ignore")
        except OSError:
            return None
    if ext == ".io":
        try:
            with zipfile.ZipFile(path, "r") as zf:
                for cand in ("model.ldr", "modelv2.ldr", "model2.ldr"):
                    if cand in zf.namelist():
                        txt = _zip_read_text(zf, cand)
                        if txt:
                            return txt
                for name in zf.namelist():
                    if name.lower().endswith((".ldr", ".mpd")):
                        txt = _zip_read_text(zf, name)
                        if txt:
                            return txt
        except (zipfile.BadZipFile, OSError):
            return None
    return None


def parse_model_lines(text: str) -> Tuple[List[Tuple[int, float, float, float, str]], set]:
    """Extract all non-submodel type-1 lines (colour, x, y, z, part_id)."""
    subfiles: set = set()
    lines = text.splitlines()
    for ln in lines:
        s = ln.strip()
        if s.upper().startswith("0 FILE "):
            subfiles.add(normalize_part(s[7:]))
    pieces: List[Tuple[int, float, float, float, str]] = []
    for ln in lines:
        s = ln.strip()
        if not s.startswith("1 "):
            continue
        toks = s.split()
        if len(toks) < 15:
            continue
        try:
            col = int(toks[1])
            x, y, z = float(toks[2]), float(toks[3]), float(toks[4])
        except ValueError:
            continue
        part = normalize_part(" ".join(toks[14:]))
        if part in subfiles:
            continue
        pieces.append((col, x, y, z, part))
    return pieces, subfiles


def slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", name).strip("_").lower()
    return s[:48] or "car"


def extract_palette(pieces: List[Tuple[int, float, float, float, str]], raw_name: str) -> Optional[dict]:
    """Derive a clean, real-world LEGO CarSpec palette from a model's colour distribution."""
    if len(pieces) < 30:
        return None
    body_counts: collections.Counter = collections.Counter()
    all_counts: collections.Counter = collections.Counter()
    trim_counts: collections.Counter = collections.Counter()
    rim_counts: collections.Counter = collections.Counter()
    glass_counts: collections.Counter = collections.Counter()

    for col, _, _, _, part in pieces:
        if col in (16, 24) or col < 0:
            continue
        all_counts[col] += 1
        if col in GLASS_COLOURS:
            glass_counts[col] += 1
            continue
        if part in TYRE_PARTS or part in ("65634", "3749", "4519"):
            continue
        if part in ("18978a", "18978b", "18979a", "18979b", "29117a", "29117b", "66727", "55982"):
            if col in RIM_CANDIDATES:
                rim_counts[col] += 1
            continue
        if col in (0, 72, 71):
            trim_counts[col] += 1
        body_counts[col] += 1

    if not body_counts:
        return None

    # Prefer the most frequent chromatic body colour; fall back to white/black/grey if monochrome car.
    non_neutral = [(c, n) for c, n in body_counts.most_common() if c not in NEUTRAL_COLOURS]
    if non_neutral and non_neutral[0][1] >= max(10, int(0.12 * sum(body_counts.values()))):
        primary = non_neutral[0][0]
    else:
        primary = body_counts.most_common(1)[0][0]

    secondary = 15 if primary != 15 else 0
    for c, n in body_counts.most_common():
        if c != primary and c not in (71, 72) and n >= 4:
            secondary = c
            break

    accent = secondary
    for c, n in non_neutral:
        if c not in (primary, secondary) and n >= 2:
            accent = c
            break
    if accent == primary:
        accent = 14 if primary != 14 else 4

    trim = 0 if trim_counts[0] >= trim_counts[72] else 72
    rim = rim_counts.most_common(1)[0][0] if rim_counts else (71 if primary == 0 else 72)
    interior = 19 if primary in (0, 4, 272, 288, 320) else 0
    glass = glass_counts.most_common(1)[0][0] if glass_counts else 40
    if glass not in (40, 47, 41):
        glass = 40

    # Clean human label from filename (strip MOC-xxxxx_Author_ prefix).
    label = Path(raw_name).stem
    label = re.sub(r"^MOC-\d+_[A-Za-z0-9-]+?_", "", label)
    label = label.replace("_", " ").strip()
    label = re.sub(r"\s+(8w|8wide|MOD|V\d+|copy).*$", "", label, flags=re.I).strip()

    return {
        "id": "corpus_" + slugify(label),
        "label": label[:36] or Path(raw_name).stem[:36],
        "source": raw_name,
        "primary": primary,
        "secondary": secondary,
        "accent": accent,
        "trim": trim,
        "interior": interior,
        "rim": rim,
        "glass": glass,
    }


def classify_chassis(part_counts: collections.Counter, tyre_positions: List[Tuple[float, float, float]]) -> Tuple[str, int]:
    """Identify chassis family and distinct axle count."""
    # Estimate unique axle stations along the vehicle's longer horizontal axis.
    axles = 2
    if len(tyre_positions) >= 4:
        xs = [p[0] for p in tyre_positions]
        zs = [p[2] for p in tyre_positions]
        use_z = (max(zs) - min(zs)) >= (max(xs) - min(xs))
        coords = sorted(zs if use_z else xs)
        clusters: List[float] = []
        for c in coords:
            if not clusters or abs(c - clusters[-1]) > 35.0:
                clusters.append(c)
        axles = len(clusters)

    if axles >= 3:
        return "Multi-Axle 6x6 / Heavy Truck", axles
    if part_counts["65634"] > 0:
        return "Speed Champions 8-Wide (65634)", axles
    if part_counts["18974"] >= 2 or part_counts["65783"] > 0:
        return "Brick-Built 8-Wide Street / Custom", axles
    if sum(part_counts[p] for p in ("32524", "32525", "40490", "32316", "32523")) >= 8:
        return "Technic Supercar / Chassis", axles
    return "Brick-Built Custom Vehicle", axles


def analyze_corpus(corpus_dir: Path) -> dict:
    entries = []
    seen_hashes: Dict[str, str] = {}
    duplicates: List[Tuple[str, str]] = []
    skipped_unsupported: List[str] = []

    global_parts: collections.Counter = collections.Counter()
    global_canopies: collections.Counter = collections.Counter()
    global_mudguards: collections.Counter = collections.Counter()
    global_tyres: collections.Counter = collections.Counter()
    global_primary_cols: collections.Counter = collections.Counter()
    chassis_families: collections.Counter = collections.Counter()
    mined_palettes: List[dict] = []
    seen_palette_sigs = set()

    for path in sorted(corpus_dir.iterdir()):
        if path.is_dir() or path.name.startswith("."):
            continue
        ext = path.suffix.lower()
        if ext not in (".io", ".ldr", ".mpd"):
            skipped_unsupported.append(path.name)
            continue

        h = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        if h in seen_hashes:
            duplicates.append((path.name, seen_hashes[h]))
            continue
        seen_hashes[h] = path.name

        text = read_ldraw_text(path)
        if not text:
            skipped_unsupported.append(path.name)
            continue

        pieces, _ = parse_model_lines(text)
        if not pieces:
            continue

        pcounts: collections.Counter = collections.Counter()
        xs, ys, zs = [], [], []
        tyre_pos: List[Tuple[float, float, float]] = []
        for col, x, y, z, part in pieces:
            pcounts[part] += 1
            global_parts[part] += 1
            xs.append(x)
            ys.append(y)
            zs.append(z)
            if part in CANOPY_PARTS:
                global_canopies[part] += 1
            if part in MUDGUARD_PARTS:
                global_mudguards[part] += 1
            if part in TYRE_PARTS:
                global_tyres[part] += 1
                tyre_pos.append((x, y, z))

        dx = (max(xs) - min(xs)) / 20.0
        dy = (max(ys) - min(ys)) / 24.0
        dz = (max(zs) - min(zs)) / 20.0
        length_studs = round(max(dx, dz), 1)
        width_studs = round(min(dx, dz), 1)
        height_bricks = round(dy, 1)

        family, axles = classify_chassis(pcounts, tyre_pos)
        chassis_families[family] += 1

        pal = extract_palette(pieces, path.name)
        if pal:
            global_primary_cols[pal["primary"]] += 1
            sig = (pal["primary"], pal["secondary"], pal["accent"], pal["trim"], pal["rim"])
            if sig not in seen_palette_sigs:
                seen_palette_sigs.add(sig)
                mined_palettes.append(pal)

        canopies_here = sorted(p for p in pcounts if p in CANOPY_PARTS)
        mudguards_here = sorted(p for p in pcounts if p in MUDGUARD_PARTS)
        tyres_here = sorted(p for p in pcounts if p in TYRE_PARTS)

        entries.append({
            "file": path.name,
            "pieces": len(pieces),
            "unique_parts": len(pcounts),
            "chassis_family": family,
            "axles": axles,
            "length_studs": length_studs,
            "width_studs": width_studs,
            "height_bricks": height_bricks,
            "canopies": canopies_here,
            "mudguards": mudguards_here,
            "tyres": tyres_here,
            "palette": pal,
        })

    return {
        "corpus_dir": str(corpus_dir),
        "unique_models": len(entries),
        "duplicates_skipped": len(duplicates),
        "unsupported_skipped": skipped_unsupported,
        "chassis_families": dict(chassis_families.most_common()),
        "top_parts": global_parts.most_common(40),
        "top_canopies": global_canopies.most_common(15),
        "top_mudguards": global_mudguards.most_common(12),
        "top_tyres": global_tyres.most_common(15),
        "top_primary_colours": global_primary_cols.most_common(20),
        "palettes": mined_palettes,
        "models": entries,
    }


def write_markdown_report(data: dict, out_md: Path) -> None:
    lines: List[str] = [
        "# BrickMotion Car8 Corpus DNA Report",
        "",
        f"- **Corpus directory**: `{data['corpus_dir']}`",
        f"- **Unique LDraw/Studio vehicles indexed**: **{data['unique_models']}** "
        f"({data['duplicates_skipped']} exact duplicates ignored; {len(data['unsupported_skipped'])} non-LDraw files skipped)",
        f"- **Distinct real-world colour palettes harvested**: **{len(data['palettes'])}**",
        "",
        "## Chassis Architecture Breakdown",
        "",
        "| Architecture | Count |",
        "| --- | ---: |",
    ]
    for fam, cnt in data["chassis_families"].items():
        lines.append(f"| {fam} | {cnt} |")

    lines += [
        "",
        "## Most-Used Canopies / Windscreens",
        "",
        "| Part ID | Uses Across Corpus |",
        "| --- | ---: |",
    ]
    for pid, cnt in data["top_canopies"]:
        lines.append(f"| `{pid}` | {cnt} |")

    lines += [
        "",
        "## Most-Used Mudguards & Tyres",
        "",
        "| Category | Part ID | Uses |",
        "| --- | --- | ---: |",
    ]
    for pid, cnt in data["top_mudguards"][:8]:
        lines.append(f"| Mudguard | `{pid}` | {cnt} |")
    for pid, cnt in data["top_tyres"][:10]:
        lines.append(f"| Tyre | `{pid}` | {cnt} |")

    lines += [
        "",
        "## Top 25 Structural & SNOT Parts",
        "",
        "| Rank | Part ID | Total Placements |",
        "| ---: | --- | ---: |",
    ]
    for idx, (pid, cnt) in enumerate(data["top_parts"][:25], 1):
        lines.append(f"| {idx} | `{pid}` | {cnt} |")

    lines += [
        "",
        "## Indexed Vehicles (Piece Count & Proportions)",
        "",
        "| Model | Architecture | Pieces | L × W (studs) | H (bricks) | Canopies | Primary Col |",
        "| --- | --- | ---: | --- | ---: | --- | ---: |",
    ]
    for m in data["models"]:
        pcol = m["palette"]["primary"] if m["palette"] else "-"
        cans = ", ".join(m["canopies"][:2]) or "-"
        lines.append(
            f"| `{m['file']}` | {m['chassis_family']} | {m['pieces']} | "
            f"{m['length_studs']} × {m['width_studs']} | {m['height_bricks']} | `{cans}` | {pcol} |"
        )

    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="Analyze a directory of LEGO car MOCs (.io/.ldr/.mpd) for Car8 engine DNA.")
    ap.add_argument("corpus", nargs="?", default="/Users/mac/Projects/BrickMotion-Data/MOC/cars8",
                    help="Folder containing .io/.ldr/.mpd cars")
    ap.add_argument("--out-json", default="docs/diagnostics/car8/corpus-dna.json",
                    help="Path to write full JSON corpus index + mined palettes")
    ap.add_argument("--out-md", default="docs/diagnostics/car8/corpus-dna.md",
                    help="Path to write Markdown design-DNA report")
    ap.add_argument("--export-palettes", default="",
                    help="Optional path to write standalone palettes-only JSON (for bmcar live loading)")
    args = ap.parse_args()

    corpus = Path(args.corpus)
    if not corpus.is_dir():
        print(f"corpus_miner: directory not found: {corpus}", file=sys.stderr)
        return 1

    data = analyze_corpus(corpus)
    out_json = Path(args.out_json)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    out_md = Path(args.out_md)
    write_markdown_report(data, out_md)

    if args.export_palettes:
        pal_path = Path(args.export_palettes)
        pal_path.parent.mkdir(parents=True, exist_ok=True)
        pal_path.write_text(json.dumps({"palettes": data["palettes"]}, indent=2) + "\n", encoding="utf-8")

    print(f"Indexed {data['unique_models']} unique vehicles ({data['duplicates_skipped']} duplicates skipped)")
    print(f"Chassis breakdown: {data['chassis_families']}")
    print(f"Harvested {len(data['palettes'])} distinct palettes")
    print(f"Top 10 canopies: {data['top_canopies'][:10]}")
    print(f"Top 10 mudguards: {data['top_mudguards'][:10]}")
    print(f"Top 15 parts: {data['top_parts'][:15]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
