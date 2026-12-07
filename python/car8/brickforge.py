#!/usr/bin/env python3
"""BrickMotion BrickForge V3 — High-Level SNOT Sculpture Compiler, DNA Adopter & DNA Crossbreeder.

Connects the 248-car CarDNA index (`native/data/car8/dna_index.json`) directly to BrickMotion's
non-rigid C++ physical & craftsmanship engine (`bm car8 build --check-colours`):
  1. Compiles high-level automotive sculpture directives into verified `.car8` `inlineRecipe` geometry.
  2. Adopts the structural, proportion & palette DNA of ANY of the 248 vehicles in `dna_index.json`
     into a 100% original, legally coloured, physically verified BrickMotion vehicle.
  3. Crossbreeds ANY TWO vehicles from `dna_index.json` (`--crossbreed A B --ratio 0.5`) to invent
     brand-new original hybrid vehicles (including parametric lift, 6x6, hover & cross-archetype kits).

Usage:
  python/.venv/bin/python python/car8/brickforge.py --from-dna "Lancia Stratos" --out /tmp/stratos.car8.json
  python/.venv/bin/python python/car8/brickforge.py --crossbreed "Lancia Stratos" "Tumbler" --ratio 0.5 --out /tmp/hybrid.car8.json
  python/.venv/bin/python python/car8/brickforge.py --list-dna --query "porsche"
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
BM_BIN = ROOT / "native" / "build" / "tools" / "bm" / "bm"
LDRAW_DIR = Path(os.environ.get("BM_LDRAW_DIR", str(ROOT / "public" / "ldraw")))
DNA_INDEX_PATH = ROOT / "native" / "data" / "car8" / "dna_index.json"

SAFE_BODY_COLOURS = {0, 1, 2, 4, 14, 15, 19, 25, 27, 70, 71, 72, 272, 288, 320}
SAFE_RIM_COLOURS = {0, 15, 71, 72}

SPEED_CHAMP_FRONTS = {
    "supercar_front", "gt_front", "jdm_front", "rally_front", "hypercar_front",
    "muscle_front", "wedge_front", "wagon_front", "lemans_front", "cyber_front",
}
SPEED_CHAMP_CABINS = {
    "supercar_cabin", "gt_cabin", "jdm_cabin", "rally_cabin", "hypercar_cabin",
    "muscle_cabin", "wedge_cabin", "wagon_cabin", "lemans_cabin", "cyber_cabin",
}
SPEED_CHAMP_REARS = {
    "supercar_rear", "gt_rear", "jdm_rear", "rally_rear", "hypercar_rear",
    "muscle_rear", "wedge_rear", "wagon_rear", "lemans_rear", "cyber_rear",
}
LADDER_FRONTS = {"offroad_front", "cybertruck_front", "rig_front", "hover_front", "baja_front"}
LADDER_CABINS = {"offroad_cabin", "cybertruck_cabin", "rig_cabin", "hover_cabin", "baja_cabin"}
LADDER_4X4_REARS = {"offroad_rear", "camper_rear", "cybertruck_rear", "hover_rear", "baja_rear"}
LADDER_6X6_REARS = {"truck6x6_rear", "rig_rear"}


def bm_env() -> dict[str, str]:
    env = os.environ.copy()
    env["BM_LDRAW_DIR"] = str(LDRAW_DIR)
    return env


def load_dna_db() -> dict[str, Any]:
    if not DNA_INDEX_PATH.exists():
        return {"vehicles": []}
    return json.loads(DNA_INDEX_PATH.read_text())


def find_dna(query: str, db: dict[str, Any] | None = None) -> dict[str, Any]:
    if db is None:
        db = load_dna_db()
    vehicles = db.get("vehicles", [])
    if not vehicles:
        raise RuntimeError(f"Empty DNA index at {DNA_INDEX_PATH}")
    q = query.strip().lower()
    # 1. Exact id or label match
    for v in vehicles:
        if v.get("id", "").lower() == q or v.get("label", "").lower() == q or v.get("file", "").lower() == q:
            return v
    # 2. Substring match on label
    sub = [v for v in vehicles if q in v.get("label", "").lower() or q in v.get("file", "").lower()]
    if sub:
        sub.sort(key=lambda v: (-v["techniques"]["snot_pct"], -v["pieces"]))
        return sub[0]
    # 3. Token overlap match across label + genres
    q_toks = set(re.findall(r"[a-z0-9]+", q))
    best = None
    best_score = -1.0
    for v in vehicles:
        v_toks = set(re.findall(r"[a-z0-9]+", (v.get("label", "") + " " + " ".join(v.get("genres", []))).lower()))
        score = len(q_toks & v_toks) + 0.01 * v["techniques"]["snot_pct"]
        if score > best_score:
            best_score = score
            best = v
    return best or vehicles[0]


def contrast_interior(primary: int) -> int:
    if primary in (0, 15, 71):
        return 4
    if primary in (4, 272, 288, 320):
        return 19
    return 72


def safe_palette(pal: dict[str, Any], allow_earth_accent: bool = False) -> dict[str, int]:
    pri = int(pal.get("primary", 4))
    sec = int(pal.get("secondary", 0))
    acc = int(pal.get("accent", 14))
    if pri not in SAFE_BODY_COLOURS:
        pri = 4
    if sec not in SAFE_BODY_COLOURS:
        sec = 0 if pri != 0 else 72
    if acc not in SAFE_BODY_COLOURS or (not allow_earth_accent and acc in (70, 19)):
        acc = 14 if pri not in (14, 25) else (15 if pri != 15 else 4)
    rim = int(pal.get("rim", 71))
    if rim not in SAFE_RIM_COLOURS:
        rim = 71 if pri in (0, 72, 272) else 0
    glass = int(pal.get("glass", 40))
    if glass not in (40, 41, 46, 47):
        glass = 40
    interior = int(pal.get("interior", contrast_interior(pri)))
    if interior == 0 or interior not in SAFE_BODY_COLOURS:
        interior = contrast_interior(pri)
    return {
        "primary": pri,
        "secondary": sec,
        "accent": acc,
        "trim": 0,
        "structure": 72,
        "interior": interior,
        "headLens": int(pal.get("headLens", 47)),
        "tailLens": int(pal.get("tailLens", 36)),
        "amberLens": int(pal.get("amberLens", 57)),
        "glass": glass,
        "rim": rim,
        "chrome": 179,
        "engine": 71,
    }


def compile_sculpture_inline_recipe(hood_sculpt: str = "", roof_sculpt: str = "") -> str:
    """Compiles high-level BrickForge SNOT sculpture directives into exact connector-mated `.car8` DSL!"""
    lines: list[str] = []

    if hood_sculpt == "power_dome":
        lines += [
            "group addon_hood",
            "if has hood_mount {",
            "  bfDomeBase = mate hood_mount -10 0 -10 3022 -10 8 -10 r0 secondary",
            "  bfDomeVent = mate bfDomeBase -10 0 -10 2412b -10 8 0 r0 trim",
            "  bfDomeSlp  = mate bfDomeBase -10 0 10  85984 -10 0 0 r0 primary",
            "}",
        ]
    elif hood_sculpt == "naca_ducts":
        lines += [
            "group addon_hood",
            "if has hood_mount {",
            "  bfNaca1 = mate hood_mount -10 0 -10 2412b -10 8 0 r0 trim",
            "  bfNaca2 = mate hood_mount -10 0 10  2412b -10 8 0 r0 chrome",
            "}",
        ]

    if roof_sculpt == "ecto_gear":
        lines += [
            "group addon_roof",
            "if has roof_mount {",
            "  bfEctoBar  = mate roof_mount -50 0 -10 3666 -50 8 0 r0 trim",
            "  bfEctoPodL = mate bfEctoBar  -50 0 0   3023 -10 8 0 r0 chrome",
            "  bfEctoPodR = mate bfEctoBar  30  0 0   3023 -10 8 0 r0 chrome",
            "  bfEctoMid  = mate bfEctoBar  -10 0 0   3004 -10 24 0 r0 secondary",
            "  bfEctoCap  = mate bfEctoMid  -10 0 0   2412b -10 8 0 r0 chrome",
            "  asymmetric {",
            "    bfEctoBlu = mate bfEctoPodL -10 0 0 3069b -10 8 0 r0 41",
            "    bfEctoAmb = mate bfEctoPodR -10 0 0 3069b -10 8 0 r0 57",
            "  }",
            "}",
        ]
    elif roof_sculpt == "f1_airbox":
        lines += [
            "group addon_roof",
            "if has roof_mount {",
            "  bfAirBase = mate roof_mount -10 0 -10 3004 -10 24 0 r0 primary",
            "  bfAirTop  = mate bfAirBase  -10 0 0   85984 -10 0 0 r0 secondary",
            "}",
            "if !has roof_mount && has roof_mount_narrow {",
            "  bfAirN    = mate roof_mount_narrow -10 0 0 3004 -10 24 0 r0 primary",
            "  bfAirNTop = mate bfAirN -10 0 0 85984 -10 0 0 r0 secondary",
            "}",
        ]
    elif roof_sculpt == "solar_panel":
        lines += [
            "group addon_roof",
            "if has roof_mount {",
            "  bfSolFrame = mate roof_mount -50 0 -10 3666 -50 8 0 r0 chrome",
            "  bfSolCellL = mate bfSolFrame -50 0 0   3069b -10 8 0 r0 272",
            "  bfSolCellM = mate bfSolFrame -10 0 0   3069b -10 8 0 r0 41",
            "  bfSolCellR = mate bfSolFrame 30  0 0   3069b -10 8 0 r0 272",
            "}",
        ]

    return "\n".join(lines)


def verify_and_repair_spec(spec: dict[str, Any]) -> tuple[bool, dict[str, Any], dict[str, Any]]:
    """Compiles through C++ `bm car8 build --check-colours`, auto-repairing incompatibilities if needed."""
    def run_once(cand: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        with tempfile.TemporaryDirectory(prefix="brickforge_") as td:
            sp = Path(td) / "spec.car8.json"
            out = Path(td) / "out.ldr"
            sp.write_text(json.dumps(cand, indent=2))
            r = subprocess.run(
                [str(BM_BIN), "car8", "build", "--spec", str(sp), "--out", str(out), "--check-colours"],
                capture_output=True, text=True, env=bm_env(),
            )
            pieces, snot_pct = 0, 0
            m = re.search(r"built\s+(\d+)\s+pieces", r.stdout)
            if m:
                pieces = int(m.group(1))
            cm = re.search(r"SNOT\s+(\d+)%", r.stdout)
            if cm:
                snot_pct = int(cm.group(1))
            ok = (r.returncode == 0) and ("verdict    PASS" in r.stdout)
            return ok, {"pieces": pieces, "snot_pct": snot_pct, "stdout": r.stdout, "stderr": r.stderr}

    cand = json.loads(json.dumps(spec))
    cand["checkOverlaps"] = True
    cand["checkColours"] = True
    ok, rep = run_once(cand)
    if ok:
        return True, cand, rep

    # Repair step 1: drop inlineRecipe if incompatible with selected cabin/hood sockets
    if cand.get("inlineRecipe"):
        cand["inlineRecipe"] = ""
        ok, rep = run_once(cand)
        if ok:
            return True, cand, rep

    # Repair step 2: drop optional hood/roof mod overlays
    cand["hoodMod"] = "stock"
    cand["roofMod"] = "none"
    ok, rep = run_once(cand)
    if ok:
        return True, cand, rep

    # Repair step 3: sanitize palette strictly
    cand["palette"] = safe_palette(cand.get("palette", {}))
    ok, rep = run_once(cand)
    return ok, cand, rep


def adopt_dna(query: str, db: dict[str, Any] | None = None) -> dict[str, Any]:
    """Synthesizes a verified original BrickMotion vehicle echoing a real car's DNA from `dna_index.json`."""
    if db is None:
        db = load_dna_db()
    dna = find_dna(query, db)
    m = dict(dna.get("car8_mapping", {}))
    pal = safe_palette(dna.get("palette", {}))
    chassis = m.get("chassis", "speed_champ")

    spec: dict[str, Any] = {
        "chassis": chassis,
        "mudguard": "18974" if chassis == "speed_champ" else ("1846" if chassis in ("offroad_4x4", "offroad_6x6") else ""),
        "wheelFace": "18978a" if chassis in ("speed_champ", "hotrod_drag", "dragster_rail") else "",
        "front": m.get("front", "supercar_front"),
        "cabin": m.get("cabin", "supercar_cabin"),
        "rear": m.get("rear", "supercar_rear"),
        "wing": m.get("wing", "gt" if chassis == "speed_champ" else "none"),
        "livery": m.get("livery", "solid"),
        "drive": "rhd" if "jdm" in dna.get("genres", []) else "lhd",
        "hoodMod": m.get("hoodMod", "stock"),
        "roofMod": m.get("roofMod", "none"),
        "glassTint": {40: "smoke", 41: "blue", 46: "amber", 47: "clear"}.get(pal["glass"], "smoke"),
        "palette": pal,
    }
    if chassis == "parametric" and "chassisParams" in m:
        spec["chassisParams"] = m["chassisParams"]

    # Add signature procedural BrickForge sculpture if matching iconic idioms
    low = dna.get("label", "").lower()
    inline = ""
    if "ecto" in low:
        spec["roofMod"] = "custom"  # opens roof_mount slot on wagon/gt/truck cabins without running a built-in roof file!
        inline = compile_sculpture_inline_recipe(roof_sculpt="ecto_gear")
    elif "camper" in low or "overland" in low:
        spec["roofMod"] = "custom"
        inline = compile_sculpture_inline_recipe(roof_sculpt="solar_panel")
    if inline:
        spec["inlineRecipe"] = inline

    ok, final_spec, rep = verify_and_repair_spec(spec)
    return {
        "ok": ok,
        "title": f"CarDNA Adopted: {dna['label']}",
        "source_dna": dna["label"],
        "source_id": dna["id"],
        "source_snot_pct": dna["techniques"]["snot_pct"],
        "genres": dna["genres"],
        "spec": final_spec,
        "verification": {"pieces": rep["pieces"], "snot_pct": rep["snot_pct"], "verdict": "PASS" if ok else "FAIL"},
    }


def crossbreed_dna(donor_a_query: str, donor_b_query: str, ratio: float = 0.5, db: dict[str, Any] | None = None) -> dict[str, Any]:
    """Crossbreeds ANY TWO cars from the 248-car CarDNA index into a verified brand-new hybrid MOC!"""
    if db is None:
        db = load_dna_db()
    ratio = max(0.0, min(1.0, float(ratio)))
    dna_a = find_dna(donor_a_query, db)
    dna_b = find_dna(donor_b_query, db)
    ma = dna_a.get("car8_mapping", {})
    mb = dna_b.get("car8_mapping", {})

    ch_a = ma.get("chassis", "speed_champ")
    ch_b = mb.get("chassis", "speed_champ")

    # Intelligent non-rigid chassis fusion!
    ladder_set = {"offroad_4x4", "offroad_6x6", "parametric"}
    if ch_a == "speed_champ" and ch_b == "speed_champ":
        chassis = "speed_champ"
        front = ma.get("front", "supercar_front") if ratio <= 0.65 else mb.get("front", "supercar_front")
        cabin = ma.get("cabin", "supercar_cabin") if ratio < 0.5 else mb.get("cabin", "supercar_cabin")
        rear = mb.get("rear", "supercar_rear") if ratio >= 0.35 else ma.get("rear", "supercar_rear")
        wing = mb.get("wing", "gt") if ratio >= 0.5 else ma.get("wing", "gt")
        cparams = None
    elif ch_a in ladder_set and ch_b in ladder_set:
        # Cross-mix freely across 4x4, 6x6, Cybertruck, Semi-Rig, Baja Buggy, Hover-Spinner!
        use_hover = (ma.get("chassisParams", {}).get("wheelStyle") == "hover") or (mb.get("chassisParams", {}).get("wheelStyle") == "hover")
        use_6x6 = (ch_a == "offroad_6x6" or ch_b == "offroad_6x6") and not use_hover
        if use_hover:
            chassis = "parametric"
            cparams = {"wheelbaseStuds": 10, "rideHeightPlates": 0, "axles": 2, "wheelStyle": "hover"}
            rear_pool = LADDER_4X4_REARS
        elif use_6x6:
            chassis = "offroad_6x6"
            cparams = None
            rear_pool = LADDER_6X6_REARS
        else:
            chassis = "parametric"
            cparams = {"wheelbaseStuds": 10, "rideHeightPlates": 1 if ratio >= 0.4 else 0, "axles": 2, "wheelStyle": "offroad"}
            rear_pool = LADDER_4X4_REARS
        fa = ma.get("front", "offroad_front")
        fb = mb.get("front", "offroad_front")
        ca = ma.get("cabin", "offroad_cabin")
        cb = mb.get("cabin", "offroad_cabin")
        ra = ma.get("rear", "offroad_rear")
        rb = mb.get("rear", "offroad_rear")
        front = fa if fa in LADDER_FRONTS else "offroad_front"
        cabin = (cb if ratio >= 0.5 else ca)
        if cabin not in LADDER_CABINS:
            cabin = "offroad_cabin"
        rear = rb if rb in rear_pool else (ra if ra in rear_pool else next(iter(rear_pool)))
        wing = "none"
    else:
        # Cross-platform fusion (e.g. Supercar + Offroad/Baja/Semi/Dragster!):
        # Adopt structural chassis from higher-weight donor and infuse palette, stance, tuning & glow from the other!
        dominant = ma if ratio < 0.5 else mb
        other = mb if ratio < 0.5 else ma
        chassis = dominant.get("chassis", "speed_champ")
        front = dominant.get("front", "supercar_front")
        cabin = dominant.get("cabin", "supercar_cabin")
        rear = dominant.get("rear", "supercar_rear")
        wing = dominant.get("wing", "gt" if chassis == "speed_champ" else "none")
        cparams = dominant.get("chassisParams")
        # If crossing a street car with an off-road/concept car at mid-ratio, make it a badass lifted/hover/twin-turbo hybrid!
        if chassis == "offroad_4x4" and other.get("chassis") == "speed_champ":
            chassis = "parametric"
            cparams = {"wheelbaseStuds": 10, "rideHeightPlates": 1, "axles": 2, "wheelStyle": "staggered"}

    # Blend palettes: Primary from A, Secondary + Accent + Rim from B (shifting cleanly with ratio!)
    is_earth = bool({"offroad_buggy", "truck_rig", "van_camper"} & set(dna_a.get("genres", []) + dna_b.get("genres", [])))
    pa = safe_palette(dna_a.get("palette", {}), allow_earth_accent=is_earth)
    pb = safe_palette(dna_b.get("palette", {}), allow_earth_accent=is_earth)
    blended_pal = safe_palette({
        "primary": pa["primary"] if ratio <= 0.6 else pb["primary"],
        "secondary": pb["primary"] if pb["primary"] != pa["primary"] else pb["secondary"],
        "accent": pb["accent"] if ratio >= 0.3 else pa["accent"],
        "trim": 0,
        "interior": contrast_interior(pa["primary"] if ratio <= 0.6 else pb["primary"]),
        "rim": pb["rim"] if ratio >= 0.5 else pa["rim"],
        "glass": pb["glass"] if ratio >= 0.5 else pa["glass"],
        "headLens": 41 if (cparams and cparams.get("wheelStyle") == "hover") else 47,
        "tailLens": 57 if ("concept_movie" in dna_a["genres"] or "concept_movie" in dna_b["genres"]) else 36,
    }, allow_earth_accent=is_earth)

    hood_mod = ma.get("hoodMod", "stock")
    if hood_mod == "stock":
        hood_mod = mb.get("hoodMod", "stock")
    if hood_mod == "stock" and ("muscle" in dna_a["genres"] + dna_b["genres"]):
        hood_mod = "twin_turbo"
    roof_mod = mb.get("roofMod", "none") if ratio >= 0.5 else ma.get("roofMod", "none")
    if roof_mod == "none" and ("rally" in dna_a["genres"] + dna_b["genres"] or "offroad_buggy" in dna_a["genres"] + dna_b["genres"]):
        roof_mod = "baja_lights"

    spec: dict[str, Any] = {
        "chassis": chassis,
        "mudguard": "18974" if chassis == "speed_champ" else ("1846" if chassis in ("offroad_4x4", "offroad_6x6") else ""),
        "wheelFace": "18978b" if chassis in ("speed_champ", "hotrod_drag", "dragster_rail") else "",
        "front": front,
        "cabin": cabin,
        "rear": rear,
        "wing": wing,
        "livery": "two_tone" if 0.25 <= ratio <= 0.75 else "stripe",
        "drive": "rhd" if ("jdm" in dna_a["genres"] and ratio < 0.5) or ("jdm" in dna_b["genres"] and ratio >= 0.5) else "lhd",
        "hoodMod": hood_mod,
        "roofMod": roof_mod,
        "glassTint": {40: "smoke", 41: "blue", 46: "amber", 47: "clear"}.get(blended_pal["glass"], "smoke"),
        "palette": blended_pal,
    }
    if cparams:
        spec["chassisParams"] = cparams

    ok, final_spec, rep = verify_and_repair_spec(spec)
    return {
        "ok": ok,
        "title": f"{dna_a['label']} × {dna_b['label']} ({int(round((1 - ratio) * 100))}/{int(round(ratio * 100))} DNA Hybrid)",
        "donor_a": dna_a["label"],
        "donor_b": dna_b["label"],
        "ratio": ratio,
        "spec": final_spec,
        "verification": {"pieces": rep["pieces"], "snot_pct": rep["snot_pct"], "verdict": "PASS" if ok else "FAIL"},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="BrickMotion BrickForge V3 SNOT Compiler & DNA Crossbreeder")
    ap.add_argument("--from-dna", type=str, default="", help="Adopt DNA from any vehicle in dna_index.json")
    ap.add_argument("--crossbreed", nargs=2, metavar=("DONOR_A", "DONOR_B"), help="Crossbreed two vehicles from dna_index.json")
    ap.add_argument("--ratio", type=float, default=0.5, help="Crossbreed blend ratio 0.0 (Donor A) .. 1.0 (Donor B)")
    ap.add_argument("--list-dna", action="store_true", help="List/search indexed vehicles in dna_index.json")
    ap.add_argument("--query", type=str, default="", help="Optional filter for --list-dna")
    ap.add_argument("--out", type=str, default="", help="Write verified .car8.json blueprint to path")
    args = ap.parse_args()

    db = load_dna_db()
    if args.list_dna:
        q = args.query.lower()
        hits = [v for v in db.get("vehicles", []) if not q or q in v["label"].lower() or q in " ".join(v["genres"])]
        for v in hits[:40]:
            d, t = v["dimensions"], v["techniques"]
            print(f"{v['id']:42s} | {v['label'][:36]:36s} | {v['pieces']:4d} pcs | SNOT {t['snot_pct']:4.1f}% | {','.join(v['genres'][:2])}")
        print(f"({len(hits)} matching vehicles out of {len(db.get('vehicles', []))})")
        return 0

    if args.crossbreed:
        res = crossbreed_dna(args.crossbreed[0], args.crossbreed[1], ratio=args.ratio, db=db)
    elif args.from_dna:
        res = adopt_dna(args.from_dna, db=db)
    else:
        ap.print_help()
        return 1

    if args.out and res.get("ok"):
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(res["spec"], indent=2) + "\n")
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
