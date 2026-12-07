#!/usr/bin/env python3
"""BrickMotion Car8 Frontier AI Vehicle Co-Designer.

Non-rigid vehicle design engine combining:
  1. Engine A (Instant Offline): Natural-language intent parser + 249-car Corpus-RAG
     (mining real MOC proportions & 174 palettes from cars8) + multi-candidate genetic
     variation + live C++ physical & LEGO-colour verification via `bm car8 build`.
  2. Engine B (Frontier LLM Closed-Loop Master-Builder): Auto-detects Gemini, Anthropic,
     OpenAI, or local Ollama to synthesize creative CarSpecs AND author custom `.car8`
     DSL geometry (`inlineRecipe` / `parametric` / `freeform`), running an autonomous
     Build -> Physics-Verify -> Exact-Error-Repair loop until `verdict PASS`.
  3. Frontier Agent Brief Exporter (`--export-brief`): Outputs the live `bm car8 schema`
     + connector geometry contract + Corpus-RAG references for direct collaboration with
     frontier coding agents.

Usage:
  python/.venv/bin/python python/car8/ai_designer.py "cyberpunk flying hover cybertruck with blue thrusters" --out /tmp/ai.car8.json
  python/.venv/bin/python python/car8/ai_designer.py "mad max 6x6 armored truck with twin turbos" --mode llm --out /tmp/ai.car8.json
  python/.venv/bin/python python/car8/ai_designer.py "tokyo drift jdm coupe" --variants 3 --out-dir /tmp/ai_batch
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

ROOT = Path(__file__).resolve().parents[2]
BM_BIN = ROOT / "native" / "build" / "tools" / "bm" / "bm"
BMSHOT_BIN = ROOT / "native" / "build" / "render" / "bmshot"
LDRAW_DIR = Path(os.environ.get("BM_LDRAW_DIR", str(ROOT / "public" / "ldraw")))
DATA_DIR = ROOT / "native" / "data" / "car8"
CORPUS_PALETTES_PATH = DATA_DIR / "corpus_palettes.json"
DNA_INDEX_PATH = DATA_DIR / "dna_index.json"
CORPUS_DNA_PATH = ROOT / "docs" / "diagnostics" / "car8" / "corpus-dna.json"

# Colour name -> LDraw solid colour code (guaranteed wide LEGO part legality!)
SOLID_COLOURS: dict[str, int] = {
    "black": 0, "obsidian": 0, "matte black": 0, "stealth": 0, "bat": 0,
    "blue": 1, "cobalt": 1, "bayside": 1,
    "green": 2, "racing green": 288, "dark green": 288, "british": 288, "olive": 288, "forest": 288,
    "red": 4, "rosso": 4, "ferrari": 4, "crimson": 320, "dark red": 320, "burgundy": 320, "maroon": 320,
    "yellow": 14, "taxi": 14, "giallo": 14, "gold": 14, "bumblebee": 14,
    "white": 15, "pearl": 15, "rally white": 15, "martini": 15, "arctic": 15, "stormtrooper": 15,
    "tan": 19, "desert": 19, "sand": 19, "safari": 19, "dune": 19, "beige": 19,
    "orange": 25, "papaya": 25, "mclaren": 25, "tangerine": 25, "baja": 25,
    "lime": 27, "acid": 27, "neon green": 27, "toxic": 27, "cyber green": 27,
    "brown": 70, "terracotta": 70, "rust": 70, "mud": 70,
    "silver": 71, "stainless": 71, "grey": 71, "gray": 71, "light grey": 71, "metallic": 71, "delorean": 71,
    "dark grey": 72, "dark gray": 72, "gunmetal": 72, "charcoal": 72, "titanium": 72, "carbon": 72, "armor": 72,
    "navy": 272, "midnight": 272, "dark blue": 272,
    "cyan": 323, "gulf": 323, "baby blue": 323, "sky": 323, "azure": 323, "ice": 323,
}

SAFE_LEGAL_RIM_COLOURS = {0, 15, 71, 72}
SAFE_LEGAL_BODY_COLOURS = {0, 1, 4, 14, 15, 19, 25, 27, 70, 71, 72, 272, 288, 320}

HEAD_LENS_CODES = {"clear": 47, "yellow": 46, "blue": 41, "red": 36, "orange": 57}
TAIL_LENS_CODES = {"red": 36, "afterburner": 57, "orange": 57, "blue": 41, "green": 42}
GLASS_TINT_CODES = {"smoke": 40, "clear": 47, "blue": 41, "amber": 46}

# Compatible cross-mix pools per chassis architecture
SPEED_CHAMP_FRONTS = [
    "supercar_front", "gt_front", "jdm_front", "rally_front", "hypercar_front",
    "muscle_front", "wedge_front", "wagon_front", "lemans_front", "cyber_front",
]
SPEED_CHAMP_CABINS = [
    "supercar_cabin", "gt_cabin", "jdm_cabin", "rally_cabin", "hypercar_cabin",
    "muscle_cabin", "wedge_cabin", "wagon_cabin", "lemans_cabin", "cyber_cabin",
]
SPEED_CHAMP_REARS = [
    "supercar_rear", "gt_rear", "jdm_rear", "rally_rear", "hypercar_rear",
    "muscle_rear", "wedge_rear", "wagon_rear", "lemans_rear", "cyber_rear",
]
LADDER_4X4_FRONTS = ["offroad_front", "cybertruck_front", "rig_front", "hover_front", "baja_front"]
LADDER_4X4_CABINS = ["offroad_cabin", "cybertruck_cabin", "rig_cabin", "hover_cabin", "baja_cabin"]
LADDER_4X4_REARS = ["offroad_rear", "camper_rear", "cybertruck_rear", "hover_rear", "baja_rear"]
LADDER_6X6_REARS = ["truck6x6_rear", "rig_rear"]


def bm_env() -> dict[str, str]:
    env = os.environ.copy()
    env["BM_LDRAW_DIR"] = str(LDRAW_DIR)
    return env


def load_engine_schema() -> dict[str, Any]:
    """Queries `bm car8 schema` dynamically so newly added .car8 modules/addons are live."""
    try:
        r = subprocess.run([str(BM_BIN), "car8", "schema"], capture_output=True, text=True, env=bm_env(), check=True)
        return json.loads(r.stdout)
    except Exception:
        return {
            "presets": [
                "supercar", "gt_coupe", "jdm", "rally", "hypercar", "classic_muscle",
                "wedge_gt", "wagon", "police", "lmp_lemans", "cyber_interceptor",
                "formula_f1", "hotrod", "top_fuel", "offroad", "camper_4x4",
                "truck_6x6", "cyber_truck", "hover_spinner", "baja_buggy", "semi_rig",
            ],
            "modules": SPEED_CHAMP_FRONTS + SPEED_CHAMP_CABINS + SPEED_CHAMP_REARS,
            "addons": ["hood_blower", "hood_scoops", "hood_twin_turbo", "roof_police", "roof_taxi", "roof_rack", "roof_scifi_array", "roof_baja_lights"],
        }


def load_corpus_palettes() -> list[dict[str, Any]]:
    if not CORPUS_PALETTES_PATH.exists():
        return []
    try:
        return json.loads(CORPUS_PALETTES_PATH.read_text()).get("palettes", [])
    except Exception:
        return []


def load_corpus_dna() -> list[dict[str, Any]]:
    for path in (DNA_INDEX_PATH, CORPUS_DNA_PATH):
        if path.exists():
            try:
                data = json.loads(path.read_text())
                vehicles = data.get("vehicles", data.get("models", []))
                if vehicles:
                    return vehicles
            except Exception:
                pass
    return []


def tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def rag_retrieve_corpus(prompt: str, corpus_models: list[dict[str, Any]], corpus_palettes: list[dict[str, Any]], top_k: int = 5):
    """Retrieves top matching real LEGO MOCs and palettes from the 248-car CarDNA V3 index."""
    q_toks = tokenize(prompt)
    scored_models = []
    for m in corpus_models:
        label = str(m.get("label") or m.get("name") or m.get("file") or "")
        genres = " ".join(m.get("genres", [])) if isinstance(m.get("genres"), list) else str(m.get("architecture") or "")
        m_toks = tokenize(label + " " + genres)
        overlap = len(q_toks & m_toks)
        if overlap > 0:
            snot = float(m.get("techniques", {}).get("snot_pct", 0.0)) if isinstance(m.get("techniques"), dict) else 0.0
            scored_models.append((overlap, snot, int(m.get("pieces", 0)), m))
    scored_models.sort(key=lambda x: (-x[0], -x[1], -x[2]))

    scored_pals = []
    for p in corpus_palettes:
        label = str(p.get("label") or p.get("id") or "")
        p_toks = tokenize(label)
        overlap = len(q_toks & p_toks)
        if overlap > 0:
            scored_pals.append((overlap, p))
    scored_pals.sort(key=lambda x: -x[0])

    return [m for _, _, _, m in scored_models[:top_k]], [p for _, p in scored_pals[:top_k]]


def contrast_interior(primary: int) -> int:
    """Guarantees seats are ALWAYS clearly visible inside the cabin (never hidden black-on-black)."""
    if primary in (0, 72, 272):
        return 4 if primary == 0 else 19  # Red leather on black cars, Tan leather on dark blue/grey
    if primary in (4, 320, 288):
        return 19  # Warm Tan interior on red/crimson/British green
    if primary in (15, 71):
        return 4   # Sport Red interior on white/silver
    return 72      # Dark Bluish Grey contrast on bright yellow/orange/lime/blue


def sanitize_palette(pal: dict[str, Any]) -> dict[str, Any]:
    """Ensures every palette slot has safe, high-contrast, LEGO-legal colours."""
    out = {
        "primary": int(pal.get("primary", 4)),
        "secondary": int(pal.get("secondary", 0)),
        "accent": int(pal.get("accent", 14)),
        "trim": int(pal.get("trim", 0)),
        "structure": int(pal.get("structure", 72)),
        "interior": int(pal.get("interior", 19)),
        "headLens": int(pal.get("headLens", 47)),
        "tailLens": int(pal.get("tailLens", 36)),
        "amberLens": int(pal.get("amberLens", 57)),
        "glass": int(pal.get("glass", 40)),
        "rim": int(pal.get("rim", 71)),
        "chrome": int(pal.get("chrome", 179)),
        "engine": int(pal.get("engine", 71)),
    }
    if out["rim"] not in SAFE_LEGAL_RIM_COLOURS:
        out["rim"] = 71 if out["primary"] in (0, 72, 272) else 0
    if out["interior"] == 0:
        out["interior"] = contrast_interior(out["primary"])
    if out["trim"] not in (0, 72, 71, 15):
        out["trim"] = 0
    return out


def verify_spec_with_bm(spec: dict[str, Any], check_colours: bool = True, certify: bool = False) -> tuple[bool, dict[str, Any]]:
    """Compiles & physically verifies a CarSpec JSON through the real C++ `bm car8 build` engine."""
    with tempfile.TemporaryDirectory(prefix="car8_ai_") as td:
        spec_path = Path(td) / "spec.car8.json"
        out_path = Path(td) / "out.ldr"
        spec_path.write_text(json.dumps(spec, indent=2))
        cmd = [str(BM_BIN), "car8", "build", "--spec", str(spec_path), "--out", str(out_path)]
        if check_colours:
            cmd.append("--check-colours")
        if certify:
            cmd.append("--certify")
        r = subprocess.run(cmd, capture_output=True, text=True, env=bm_env())
        stdout = r.stdout.strip()
        stderr = r.stderr.strip()
        pieces = 0
        lots = 0
        snot_pct = 0
        m = re.search(r"built\s+(\d+)\s+pieces\s+\((\d+)\s+unique lots\)", stdout)
        if m:
            pieces = int(m.group(1))
            lots = int(m.group(2))
        sm = re.search(r"snot\s+(\d+)%", stdout, flags=re.IGNORECASE)
        if sm:
            snot_pct = int(sm.group(1))
        ok = (r.returncode == 0) and ("verdict    PASS" in stdout)
        return ok, {
            "returncode": r.returncode,
            "pieces": pieces,
            "unique_lots": lots,
            "snot_pct": snot_pct,
            "stdout": stdout,
            "stderr": stderr,
            "error": stderr if stderr else ("\n".join(l for l in stdout.splitlines() if "FAIL" in l or "  " in l)[:600]),
        }


def parse_prompt_to_candidates(
    prompt: str,
    corpus_models: list[dict[str, Any]],
    corpus_palettes: list[dict[str, Any]],
    seed: int = 42,
    n_candidates: int = 5,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Engine A: Semantic + 249-Car Corpus-RAG + Non-Rigid Parametric/Cross-Module Synthesizer."""
    rng = random.Random(seed)
    p_low = prompt.lower()
    toks = tokenize(prompt)
    rag_models, rag_pals = rag_retrieve_corpus(prompt, corpus_models, corpus_palettes, top_k=5)

    def has_any(*phrases: str) -> bool:
        return any(re.search(rf"\b{re.escape(w)}\b", p_low) for w in phrases)

    # 1. Detect vehicle archetype, chassis, propulsion, and non-rigid cross-mix intents (word-boundary safe!)
    wants_hover = has_any("hover", "flying", "fly", "spinner", "blade runner", "anti-grav", "antigrav", "spaceship", "no wheel", "hovercar")
    wants_dragster = has_any("dragster", "top fuel", "nitro", "nhra", "funny car", "wheelie bar")
    wants_f1 = has_any("formula", "f1", "open wheel", "open-wheel", "grand prix", "indy", "monocoque")
    wants_hotrod = has_any("hot rod", "hotrod", "1932", "deuce", "rat rod", "pro street", "pro-street")
    wants_semi = has_any("semi", "big rig", "hauler", "optimus", "peterbilt", "cab over", "cab-over", "freightliner", "tractor", "18 wheeler", "rig")
    wants_6x6 = has_any("6x6", "6×6", "six wheel", "6 wheel", "tandem", "apocalypse")
    wants_8x8 = has_any("8x8", "8×8", "eight wheel", "8 wheel", "mars rover")
    wants_baja_lights = has_any("baja light", "baja lights", "desert light", "roof light", "rally light", "spotlight", "floodlight")
    wants_baja = (has_any("buggy", "dakar", "trophy", "dune", "rock bouncer", "ultra 4", "ultra-4", "sand rail") or (has_any("baja") and not wants_baja_lights))
    wants_cybertruck = has_any("cybertruck", "cyber truck", "tesla truck", "origami", "stainless")
    wants_batmobile = has_any("batmobile", "batman", "tumbler", "mad max", "stealth fighter", "jet car", "afterburner", "cyber interceptor", "cyber")
    wants_camper = has_any("camper", "overland", "rv", "expedition", "vanlife", "solar", "tent", "motorhome")
    wants_offroad = has_any("truck", "pickup", "4x4", "4×4", "offroad", "off-road", "monster", "unimog", "jeep", "land rover", "defender", "crawler", "lifted")
    wants_lemans = has_any("le mans", "lemans", "lmp", "endurance", "prototype", "gulf", "917", "ford gt")
    wants_police = has_any("police", "cop", "pursuit", "swat", "polizia", "patrol", "siren")
    wants_taxi = has_any("taxi", "cab", "nyc")
    wants_wagon = has_any("wagon", "estate", "shooting brake", "touring", "hearse", "ecto", "van", "kei")
    wants_muscle = has_any("muscle", "charger", "challenger", "mustang", "shelby", "camaro", "daytona", "hoonicorn", "dodge", "pontiac", "gto")
    wants_rally = has_any("rally", "group b", "lancia", "stratos", "subaru", "wrx", "quattro", "delta", "fiesta", "wrc")
    wants_jdm = has_any("jdm", "tokyo", "drift", "rx7", "rx-7", "silvia", "s13", "skyline", "gtr", "gt-r", "nsx", "supra", "miata", "pop-up", "popup", "japanese", "ae86")
    wants_wedge = has_any("wedge", "countach", "testarossa", "80s", "1980", "retro", "delorean", "bttf", "time machine", "diablo", "synthwave", "outrun")
    wants_hypercar = has_any("hypercar", "speedster", "spyder", "open cockpit", "mclaren", "bugatti", "pagani", "koenigsegg", "monza")
    wants_gt = has_any("gt", "grand tourer", "coupe", "aston", "corvette", "porsche", "911", "bmw", "m3", "viper")
    wants_monster = has_any("monster", "lifted", "huge", "giant", "tall", "jacked")
    wants_staggered = has_any("staggered", "drag", "slicks", "rake")

    # Start with a strong base preset or parametric chassis
    base: dict[str, Any] = {
        "chassis": "speed_champ",
        "mudguard": "18974",
        "wheelFace": "18978a",
        "front": "supercar_front",
        "cabin": "supercar_cabin",
        "rear": "supercar_rear",
        "wing": "gt",
        "livery": "solid",
        "drive": "lhd",
        "hoodMod": "stock",
        "roofMod": "none",
        "glassTint": "smoke",
        "palette": {
            "primary": 4, "secondary": 0, "accent": 14, "trim": 0, "structure": 72,
            "interior": 19, "headLens": 47, "tailLens": 36, "amberLens": 57,
            "glass": 40, "rim": 71, "chrome": 179, "engine": 71,
        },
        "checkOverlaps": True,
        "checkColours": True,
    }

    archetype_note = "Custom Italian Mid-Engine Supercar"

    if wants_hover:
        base.update({
            "chassis": "parametric",
            "chassisParams": {"wheelbaseStuds": 10, "rideHeightPlates": 0, "axles": 2, "wheelStyle": "hover"},
            "mudguard": "", "wheelFace": "", "wing": "none", "livery": "two_tone", "glassTint": "blue",
            "front": "cybertruck_front" if wants_cybertruck else ("rig_front" if wants_semi else "hover_front"),
            "cabin": "cybertruck_cabin" if wants_cybertruck else ("rig_cabin" if wants_semi else "hover_cabin"),
            "rear": "cybertruck_rear" if wants_cybertruck else ("camper_rear" if wants_camper else "hover_rear"),
        })
        base["palette"].update({"primary": 72, "secondary": 0, "accent": 25, "interior": 4, "headLens": 41, "tailLens": 57, "glass": 41})
        archetype_note = "Zero-Wheel Anti-Gravity Hover-Spinner (Parametric Hover Chassis)"
    elif wants_dragster:
        base.update({"preset": "top_fuel", "chassis": "dragster_rail", "mudguard": "", "wheelFace": "18978a",
                     "front": "dragster_front", "cabin": "dragster_cabin", "rear": "dragster_rear", "wing": "gt", "livery": "two_tone"})
        base["palette"].update({"primary": 14, "secondary": 4, "accent": 15, "interior": 72, "rim": 71})
        archetype_note = "320-LDU NHRA Top-Fuel Nitro Dragster Rail"
    elif wants_f1:
        base.update({"chassis": "formula_f1", "mudguard": "", "wheelFace": "",
                     "front": "f1_front", "cabin": "f1_cabin", "rear": "f1_rear", "wing": "gt", "livery": "two_tone"})
        base["palette"].update({"primary": 272, "secondary": 4, "accent": 14, "interior": 4, "rim": 0})
        archetype_note = "Formula 1 Open-Wheel VR-Slick Monocoque"
    elif wants_hotrod:
        base.update({"chassis": "hotrod_drag", "mudguard": "", "wheelFace": "29117a",
                     "front": "hotrod_front", "cabin": "hotrod_cabin", "rear": "hotrod_rear", "wing": "none", "livery": "solid"})
        base["palette"].update({"primary": 320, "secondary": 0, "accent": 14, "interior": 19, "rim": 71})
        archetype_note = "1932 Pro-Street Staggered Drag Hot Rod"
    elif wants_semi:
        ch = "offroad_4x4" if (wants_camper and not wants_6x6) else "offroad_6x6"
        base.update({
            "chassis": ch, "mudguard": "1846", "wheelFace": "", "wing": "none", "livery": "two_tone",
            "front": "rig_front", "cabin": "rig_cabin",
            "rear": "camper_rear" if (wants_camper and ch == "offroad_4x4") else ("truck6x6_rear" if wants_offroad else "rig_rear"),
        })
        base["palette"].update({"primary": 4, "secondary": 15, "accent": 14, "interior": 19, "rim": 71})
        archetype_note = "6x6 Cab-Over Semi-Truck Hauler Rig"
    elif wants_6x6 or wants_8x8:
        if wants_8x8 or wants_monster:
            base.update({
                "chassis": "parametric",
                "chassisParams": {"wheelbaseStuds": 10, "rideHeightPlates": 2 if wants_monster else 1, "axles": 4 if wants_8x8 else 3, "wheelStyle": "offroad"},
                "mudguard": "1846", "wheelFace": "", "wing": "none", "livery": "two_tone",
                "front": "cybertruck_front" if wants_cybertruck else "offroad_front",
                "cabin": "cybertruck_cabin" if wants_cybertruck else "offroad_cabin",
                "rear": "truck6x6_rear",
            })
            archetype_note = "Parametric Multi-Axle Armored Expedition Monster Crawler"
        else:
            base.update({
                "chassis": "offroad_6x6", "mudguard": "1846", "wheelFace": "", "wing": "none", "livery": "two_tone",
                "front": "cybertruck_front" if wants_cybertruck else "offroad_front",
                "cabin": "cybertruck_cabin" if wants_cybertruck else "offroad_cabin",
                "rear": "truck6x6_rear",
            })
            archetype_note = "6x6 Triple-Axle Tactical Expedition Monster Truck"
        base["palette"].update({"primary": 71 if wants_cybertruck else 72, "secondary": 0, "accent": 25, "interior": 4, "rim": 0})
    elif wants_baja:
        lift = 2 if wants_monster else 1
        base.update({
            "chassis": "parametric",
            "chassisParams": {"wheelbaseStuds": 10, "rideHeightPlates": lift, "axles": 2, "wheelStyle": "offroad"},
            "mudguard": "", "wheelFace": "", "wing": "none", "livery": "two_tone",
            "front": "baja_front", "cabin": "baja_cabin", "rear": "baja_rear",
        })
        base["palette"].update({"primary": 25, "secondary": 0, "accent": 14, "interior": 72, "rim": 0})
        archetype_note = f"Extreme Dakar Open-Wheel Trophy Buggy (Parametric Lift +{lift})"
    elif wants_cybertruck:
        use_param = wants_monster or wants_staggered
        base.update({
            "chassis": "parametric" if use_param else "offroad_4x4",
            "mudguard": "1846", "wheelFace": "", "wing": "none", "livery": "two_tone",
            "front": "cybertruck_front", "cabin": "cybertruck_cabin",
            "rear": "camper_rear" if wants_camper else "cybertruck_rear",
        })
        if use_param:
            base["chassisParams"] = {"wheelbaseStuds": 10, "rideHeightPlates": 2 if wants_monster else 1, "axles": 2, "wheelStyle": "staggered" if wants_staggered else "offroad"}
        base["palette"].update({"primary": 71, "secondary": 0, "accent": 72, "interior": 4, "rim": 0})
        archetype_note = "Angular Stainless-Steel Origami Cybertruck"
    elif wants_camper or wants_offroad:
        use_param = wants_monster or wants_staggered
        base.update({
            "chassis": "parametric" if use_param else "offroad_4x4",
            "mudguard": "1846", "wheelFace": "", "wing": "none", "livery": "two_tone",
            "front": "offroad_front", "cabin": "offroad_cabin",
            "rear": "camper_rear" if wants_camper else "offroad_rear",
        })
        if use_param:
            base["chassisParams"] = {"wheelbaseStuds": 10, "rideHeightPlates": 2 if wants_monster else 1, "axles": 2, "wheelStyle": "staggered" if wants_staggered else "offroad"}
        base["palette"].update({"primary": 288 if wants_camper else 19, "secondary": 15 if wants_camper else 0, "accent": 14, "interior": 70, "rim": 71})
        archetype_note = "Lifted 4x4 Overland Camper" if wants_camper else "Lifted 4x4 Overland Pickup"
    elif wants_batmobile:
        base.update({"front": "cyber_front", "cabin": "cyber_cabin", "rear": "cyber_rear", "wheelFace": "18978b", "wing": "gt"})
        base["palette"].update({"primary": 0, "secondary": 72, "accent": 25, "interior": 4, "rim": 0, "headLens": 57, "tailLens": 57})
        archetype_note = "Stealth Armored Cyber Interceptor / Batmobile"
    elif wants_lemans:
        base.update({"front": "lemans_front", "cabin": "lemans_cabin", "rear": "lemans_rear", "wheelFace": "18978b", "wing": "gt", "livery": "stripe"})
        base["palette"].update({"primary": 323, "secondary": 25, "accent": 25, "interior": 72, "rim": 0})
        archetype_note = "Le Mans LMP1 Endurance Prototype Hypercar"
    elif wants_police and not (wants_muscle or wants_jdm or wants_rally or wants_gt):
        base.update({"front": "wagon_front" if wants_wagon else "gt_front", "cabin": "wagon_cabin" if wants_wagon else "gt_cabin",
                     "rear": "wagon_rear" if wants_wagon else "gt_rear", "roofMod": "police", "wing": "none", "livery": "two_tone", "wheelFace": "18979a"})
        base["palette"].update({"primary": 0, "secondary": 15, "accent": 4, "interior": 71, "rim": 71})
        archetype_note = "Police Pursuit Interceptor"
    elif wants_wagon:
        base.update({"front": "wagon_front", "cabin": "wagon_cabin", "rear": "wagon_rear", "wing": "none", "wheelFace": "18979a"})
        base["palette"].update({"primary": 71, "secondary": 0, "accent": 4, "interior": 4, "rim": 71})
        archetype_note = "Performance Touring Estate Wagon"
    elif wants_muscle:
        base.update({"front": "muscle_front", "cabin": "muscle_cabin", "rear": "muscle_rear", "wing": "ducktail",
                     "hoodMod": "blower", "wheelFace": "29117a"})
        base["palette"].update({"primary": 0, "secondary": 4, "accent": 14, "interior": 4, "rim": 71})
        archetype_note = "Classic V8 Muscle Coupe"
    elif wants_rally:
        base.update({"front": "rally_front", "cabin": "rally_cabin", "rear": "rally_rear", "wing": "rally", "livery": "two_tone", "wheelFace": "18979b"})
        base["palette"].update({"primary": 15, "secondary": 4, "accent": 14, "interior": 4, "rim": 15})
        archetype_note = "Group B Turbo Rally Stage Special"
    elif wants_jdm:
        base.update({"front": "jdm_front", "cabin": "jdm_cabin", "rear": "jdm_rear", "wing": "gt", "drive": "rhd", "wheelFace": "29117b"})
        base["palette"].update({"primary": 1, "secondary": 0, "accent": 14, "interior": 72, "rim": 71})
        archetype_note = "JDM 90s Pop-Up Street Drift Coupe (RHD)"
    elif wants_wedge:
        base.update({"front": "wedge_front", "cabin": "wedge_cabin", "rear": "wedge_rear", "wing": "gt", "wheelFace": "18978a"})
        base["palette"].update({"primary": 27, "secondary": 0, "accent": 14, "interior": 72, "rim": 71})
        archetype_note = "1980s Retro Wedge Supercar"
    elif wants_hypercar:
        base.update({"front": "hypercar_front", "cabin": "hypercar_cabin", "rear": "hypercar_rear", "wing": "gt", "livery": "two_tone", "wheelFace": "18978b"})
        base["palette"].update({"primary": 25, "secondary": 0, "accent": 14, "interior": 72, "rim": 0})
        archetype_note = "Open-Cockpit Track Speedster Hypercar"
    elif wants_gt:
        base.update({"front": "gt_front", "cabin": "gt_cabin", "rear": "gt_rear", "wing": "ducktail", "livery": "stripe", "wheelFace": "18979a"})
        base["palette"].update({"primary": 272, "secondary": 15, "accent": 4, "interior": 19, "rim": 71})
        archetype_note = "Front-Engine V8 GT Muscle Coupe"

    # 2. Apply explicit tuning, plug-in add-ons, wing, livery, drive & lighting overrides!
    if any(w in p_low for w in ("twin turbo", "twin-turbo", "twinturbo", "intercooler", "bi-turbo")):
        base["hoodMod"] = "twin_turbo"
    elif any(w in p_low for w in ("blower", "supercharger", "supercharged", "v8 scoop", "hoonicorn")):
        base["hoodMod"] = "blower"
    elif any(w in p_low for w in ("hood scoop", "ram air", "ram-air", "scoops")):
        base["hoodMod"] = "scoops"

    if any(w in p_low for w in ("scifi", "sci-fi", "flux", "radar", "laser", "ghostbuster", "ecto", "time machine", "delorean", "cyberpunk")):
        base["roofMod"] = "scifi_array"
    elif any(w in p_low for w in ("baja light", "desert light", "roof light", "rally light", "spotlight", "floodlight")):
        base["roofMod"] = "baja_lights"
    elif wants_police:
        base["roofMod"] = "police"
    elif wants_taxi:
        base["roofMod"] = "taxi"
    elif any(w in p_low for w in ("roof rack", "cargo", "luggage", "safari rack")):
        base["roofMod"] = "rack"

    if "no wing" in p_low or "clean deck" in p_low or "wingless" in p_low:
        base["wing"] = "none"
    elif "ducktail" in p_low or "lip spoiler" in p_low:
        base["wing"] = "ducktail"
    elif "rally wing" in p_low or "box wing" in p_low:
        base["wing"] = "rally"
    elif any(w in p_low for w in ("gt wing", "big wing", "daytona wing", "spoiler")):
        base["wing"] = "gt"

    if any(w in p_low for w in ("stripe", "striped", "racing stripe", "le mans")):
        base["livery"] = "stripe"
    elif any(w in p_low for w in ("two tone", "two-tone", "bicolor")):
        base["livery"] = "two_tone"

    if any(w in p_low for w in ("rhd", "right hand", "right-hand", "uk ", "british", "japanese", "jdm", "tokyo")):
        base["drive"] = "rhd"

    # Glass tint & glow colours
    if any(w in p_low for w in ("blue glass", "ice glass", "cyan canopy", "cyber glass")):
        base["glassTint"] = "blue"
        base["palette"]["glass"] = GLASS_TINT_CODES["blue"]
    elif any(w in p_low for w in ("clear glass", "crystal glass", "transparent")):
        base["glassTint"] = "clear"
        base["palette"]["glass"] = GLASS_TINT_CODES["clear"]
    elif any(w in p_low for w in ("amber glass", "yellow glass", "gold visor")):
        base["glassTint"] = "amber"
        base["palette"]["glass"] = GLASS_TINT_CODES["amber"]

    if any(w in p_low for w in ("blue headlight", "blue laser", "blue thruster", "cyan glow", "neon blue")):
        base["palette"]["headLens"] = HEAD_LENS_CODES["blue"]
    elif any(w in p_low for w in ("yellow headlight", "french headlight", "gt3 yellow", "le mans yellow")):
        base["palette"]["headLens"] = HEAD_LENS_CODES["yellow"]
    elif any(w in p_low for w in ("red headlight", "evil eye", "demon", "crimson eye")):
        base["palette"]["headLens"] = HEAD_LENS_CODES["red"]

    if any(w in p_low for w in ("afterburner", "jet flame", "orange exhaust", "plasma", "flame", "rocket")):
        base["palette"]["tailLens"] = TAIL_LENS_CODES["afterburner"]
    elif any(w in p_low for w in ("blue exhaust", "blue tail", "ion thruster")):
        base["palette"]["tailLens"] = TAIL_LENS_CODES["blue"]
    elif any(w in p_low for w in ("green tail", "neon green glow", "toxic glow")):
        base["palette"]["tailLens"] = TAIL_LENS_CODES["green"]

    # 3. Paint selection: explicit colour keywords -> Corpus-RAG palette match -> archetype default!
    matched_colour = None
    for cname, code in sorted(SOLID_COLOURS.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"\b{re.escape(cname)}\b", p_low):
            matched_colour = code
            break
    if matched_colour is not None:
        base["palette"]["primary"] = matched_colour
        if matched_colour == 15:
            base["palette"]["secondary"] = 4 if wants_rally else 0
        elif matched_colour == 0:
            base["palette"]["secondary"] = 72
            base["palette"]["accent"] = 25 if wants_batmobile else 4
        base["palette"]["interior"] = contrast_interior(matched_colour)
    elif rag_pals and not (wants_police or wants_taxi or wants_lemans or wants_hover or wants_cybertruck):
        # Adopt real-world palette mined directly from the matching cars8 MOC!
        rp = rag_pals[0]
        for slot in ("primary", "secondary", "accent", "trim", "interior", "rim"):
            if slot in rp and isinstance(rp[slot], int):
                base["palette"][slot] = rp[slot]
        if base["palette"]["primary"] not in SAFE_LEGAL_BODY_COLOURS:
            base["palette"]["primary"] = 4

    base["palette"] = sanitize_palette(base["palette"])

    # 4. Generate N creative genetic candidates (primary + non-rigid cross-module/tuning mutations!)
    candidates: list[dict[str, Any]] = [json.loads(json.dumps(base))]
    for idx in range(1, max(1, n_candidates)):
        cand = json.loads(json.dumps(base))
        if cand["chassis"] == "speed_champ":
            # Creative cross-archetype kitbashing across the 1,000-combo Speed Champions space!
            if idx % 3 == 1:
                cand["front"] = rng.choice(SPEED_CHAMP_FRONTS)
            elif idx % 3 == 2:
                cand["rear"] = rng.choice(SPEED_CHAMP_REARS)
            else:
                cand["cabin"] = rng.choice(SPEED_CHAMP_CABINS)
            if cand["hoodMod"] == "stock" and rng.random() < 0.45:
                cand["hoodMod"] = rng.choice(["blower", "twin_turbo", "scoops"])
        elif cand["chassis"] in ("offroad_4x4", "parametric") and cand["front"] in LADDER_4X4_FRONTS:
            if idx % 2 == 1:
                cand["front"] = rng.choice(["offroad_front", "cybertruck_front", "rig_front", "hover_front", "baja_front"])
            else:
                cand["rear"] = rng.choice(["offroad_rear", "camper_rear", "cybertruck_rear", "hover_rear", "baja_rear"])
        elif cand["chassis"] == "offroad_6x6":
            cand["front"] = rng.choice(["offroad_front", "cybertruck_front", "rig_front"])
            cand["cabin"] = rng.choice(["offroad_cabin", "cybertruck_cabin", "rig_cabin"])
            cand["rear"] = rng.choice(LADDER_6X6_REARS)
        if rag_pals and idx < len(rag_pals):
            rp = rag_pals[idx]
            if isinstance(rp.get("primary"), int) and rp["primary"] in SAFE_LEGAL_BODY_COLOURS:
                cand["palette"]["primary"] = rp["primary"]
                cand["palette"]["interior"] = contrast_interior(rp["primary"])
        cand["palette"] = sanitize_palette(cand["palette"])
        candidates.append(cand)

    meta = {
        "archetype": archetype_note,
        "corpus_rag_matches": [str(m.get("label") or m.get("name") or m.get("file") or "") for m in rag_models],
        "corpus_palette_matches": [str(p.get("label") or "") for p in rag_pals],
    }
    return candidates, meta


def detect_dna_directive(prompt: str) -> tuple[str, list[str], float] | None:
    """Detects natural-language CarDNA crossbreed or adoption commands inside a user prompt.

    Examples:
      - "crossbreed Lancia Stratos and Tumbler"
      - "mix Porsche 911 with Mercedes Unimog 60/40"
      - "fuse McLaren F1 x Batmobile"
      - "adopt dna of Ecto-1"
    """
    p = prompt.strip()
    ratio = 0.5
    rm = re.search(r"\b(\d{1,2})\s*/\s*(\d{1,2})\b", p)
    if rm:
        a_w, b_w = int(rm.group(1)), int(rm.group(2))
        if a_w + b_w > 0:
            ratio = max(0.0, min(1.0, b_w / (a_w + b_w)))
        p = (p[: rm.start()] + " " + p[rm.end() :]).strip()

    xb_patterns = [
        r"(?:crossbreed|cross-breed|hybrid(?:ize)?(?:\s+of)?|fuse|blend|combine|mix|mashup(?:\s+of)?)\s+(.+?)\s+(?:and|with|x|×|\+|into)\s+(.+)",
        r"^([A-Za-z0-9][A-Za-z0-9 \-]{2,36})\s*[×]\s*([A-Za-z0-9][A-Za-z0-9 \-]{2,36})$",
    ]
    for pat in xb_patterns:
        m = re.search(pat, p, flags=re.IGNORECASE)
        if m:
            a = m.group(1).strip(" .,;:\"'")
            b = m.group(2).strip(" .,;:\"'")
            if len(a) >= 2 and len(b) >= 2:
                return ("crossbreed", [a, b], ratio)

    adopt_m = re.search(r"(?:adopt(?:\s+dna)?(?:\s+of|\s+from)?|from\s+dna|build\s+dna(?:\s+of)?)\s+(.+)", p, flags=re.IGNORECASE)
    if adopt_m:
        q = adopt_m.group(1).strip(" .,;:\"'")
        if len(q) >= 2:
            return ("adopt", [q], 0.5)
    return None


# ---------------------------------------------------------------------------
# Engine B: Frontier LLM Closed-Loop Master-Builder Agent + Multimodal Vision Critique
# ---------------------------------------------------------------------------

def build_frontier_brief(prompt: str, schema: dict[str, Any], rag_models: list[dict[str, Any]], rag_pals: list[dict[str, Any]], author_recipe: bool = False) -> str:
    def _fmt_dna(m: dict[str, Any]) -> str:
        label = m.get("label") or m.get("name") or m.get("file")
        dims = m.get("dimensions", {})
        tech = m.get("techniques", {})
        genres = ",".join(m.get("genres", [])[:3]) or str(m.get("architecture") or "")
        if dims and tech:
            top_snot = ",".join(tech.get("top_snot_parts", [])[:3])
            idioms = ",".join(k for k, v in m.get("micro_idioms", {}).items() if v)
            return (
                f"  - {label} [{genres}]: {m.get('pieces')} pcs, {dims.get('length_studs')}×{dims.get('width_studs')}×{dims.get('height_plates')}p, "
                f"SNOT={tech.get('snot_pct')}%, half-stud={tech.get('half_stud_pct')}%, topSNOT=[{top_snot}], idioms=[{idioms}]"
            )
        return f"  - {label}: {genres}, {m.get('pieces')} pcs, primary={m.get('primary_colour')}"

    rag_lines = "\n".join(_fmt_dna(m) for m in rag_models[:5]) or "  (none directly matched — invent freely!)"
    pal_lines = "\n".join(
        f"  - {p.get('label')}: primary={p.get('primary')}, secondary={p.get('secondary')}, accent={p.get('accent')}, rim={p.get('rim')}"
        for p in rag_pals[:5]
    ) or "  (use any legal LDraw colour codes)"

    dsl_doc = """
## BrickMotion Car8 V3 Non-Rigid JSON Blueprint & `.car8` SNOT DSL Contract
Coordinate frame: -Y UP, -Z FRONT, +X RIGHT. 1 stud = 20 LDU, 1 plate = 8 LDU, 1 brick = 24 LDU.
Critical Master-Builder Rules (HARD C++ `craft` GATE — NEVER VIOLATE):
  1. Steering wheel `3829c01` MUST ALWAYS use `r0` (pointing toward driver +Z, NEVER r2!).
  2. Every enclosed vehicle MUST have visible bucket seat(s) (`4079`) in a contrasting `interior` colour.
  3. Curved slopes `15068` (2x2) & `11477` (1x2) have a stepped rear underside at y=-8; back them or use flush tiles (`3068b`/`3069b`) to prevent side gaps.
  4. Never create single-stud pivots: brace stacks of 1x1 bricks or use 1x2+ bricks (`3004`, `3023`, `3010`).
  5. Safe LEGO legal solid colours: 0=Black, 1=Blue, 4=Red, 14=Yellow, 15=White, 19=Tan, 25=Orange, 27=Lime, 70=Brown, 71=LBG/Silver, 72=DBG, 179=FlatSilver, 272=DarkBlue, 288=DarkGreen, 320=DarkRed.
  6. Legal rims on 18978a/66727: ONLY 0=Black, 15=White, 71=Silver/LBG, 72=Gunmetal/DBG.
  7. Legal transparent colours: 40=Smoke, 41=TransLightBlue, 46=TransYellow, 47=TransClear, 57=TransOrange, 36=TransRed.

Valid `CarSpec` JSON fields:
  - `chassis`: "speed_champ" | "offroad_4x4" | "offroad_6x6" | "formula_f1" | "hotrod_drag" | "dragster_rail" | "parametric" | "freeform"
  - `chassisParams` (when `chassis == "parametric"`): `{"wheelbaseStuds": 8|10|12|14|16, "rideHeightPlates": 0..3, "axles": 2|3|4, "wheelStyle": "street"|"slick"|"offroad"|"staggered"|"hover"}`
  - `front`, `cabin`, `rear`: module stem from `modules` below (or `"none"` when using `inlineRecipe`)
  - `wing`: "gt" | "ducktail" | "rally" | "none"
  - `livery`: "solid" | "stripe" | "two_tone"
  - `drive`: "lhd" | "rhd"
  - `hoodMod`: "stock" | "blower" | "scoops" | "twin_turbo"
  - `roofMod`: "none" | "police" | "taxi" | "rack" | "scifi_array" | "baja_lights" | "custom"
  - `glassTint`: "smoke" | "clear" | "blue" | "amber"
  - `addons`: optional array of extra addon stems
  - `palette`: `{"primary":int,"secondary":int,"accent":int,"trim":int,"structure":72,"interior":int,"headLens":int,"tailLens":int,"amberLens":57,"glass":int,"rim":int,"chrome":179,"engine":71}`
  - `inlineRecipe` (OPTIONAL): raw `.car8` DSL lines to add bespoke custom SNOT structures, power domes, NACA ducts, weapons, thrusters, fins, cargo, or build an entire `freeform` vehicle from `name = root PART x y z r0 COLOUR`!

Available modules: """ + ", ".join(schema.get("modules", [])) + """
Available addons:  """ + ", ".join(schema.get("addons", [])) + """
"""
    mode_instr = (
        "You MUST also author custom `.car8` geometry in `inlineRecipe` (either bespoke custom details mated to `hood_mount`/`roof_mount`/`base`/`deckF`/`deckR`, OR a full custom vehicle on `parametric`/`freeform`)."
        if author_recipe
        else "Use any creative combination of chassis (including `parametric` hover/6x6/8x8/staggered!), cross-compatible modules, stacked add-ons, custom lighting, and optional `inlineRecipe`."
    )
    return (
        f"{dsl_doc}\n"
        f"## 248-Car CarDNA V3 RAG References (from BrickMotion-Data/MOC/cars8)\n{rag_lines}\n"
        f"## Matched Corpus Palettes\n{pal_lines}\n\n"
        f"## User Vehicle Request\n\"{prompt}\"\n\n"
        f"{mode_instr}\n"
        "Respond with ONLY a single valid JSON object containing keys: `title` (string), `rationale` (1-2 sentences), and `spec` (a valid CarSpec JSON object). No markdown fences."
    )


def render_visual_critique_sheet(spec: dict[str, Any]) -> str | None:
    """Renders a 2×2 studio visual-critique sheet (Hero Front, Hero Rear, Side, Cabin Macro) as base64 PNG."""
    if not BMSHOT_BIN.exists():
        return None
    try:
        from PIL import Image
    except Exception:
        return None
    with tempfile.TemporaryDirectory(prefix="car8_vis_") as td:
        td_p = Path(td)
        spec_p = td_p / "spec.car8.json"
        ldr_p = td_p / "car.ldr"
        spec_p.write_text(json.dumps(spec, indent=2))
        b = subprocess.run([str(BM_BIN), "car8", "build", "--spec", str(spec_p), "--out", str(ldr_p)], capture_output=True, env=bm_env())
        if b.returncode != 0 or not ldr_p.exists():
            return None
        views = [
            ("front34", "340,-150,-320", "0,-36,0"),
            ("rear34",  "340,-150,320",  "0,-36,0"),
            ("side",    "420,-42,0",     "0,-36,0"),
            ("cabin",   "-215,-110,-50", "-10,-32,-8"),
        ]
        imgs = []
        for name, eye, target in views:
            out_png = td_p / f"{name}.png"
            r = subprocess.run(
                [str(BMSHOT_BIN), str(ldr_p), "--out", str(out_png), "--size", "480x320", "--eye", eye, "--target", target],
                capture_output=True, env=bm_env(),
            )
            if r.returncode == 0 and out_png.exists():
                imgs.append(Image.open(out_png).convert("RGB"))
        if len(imgs) < 4:
            return None
        sheet = Image.new("RGB", (960, 640), (242, 244, 247))
        sheet.paste(imgs[0], (0, 0))
        sheet.paste(imgs[1], (480, 0))
        sheet.paste(imgs[2], (0, 320))
        sheet.paste(imgs[3], (480, 320))
        sheet_p = td_p / "sheet.png"
        sheet.save(sheet_p, format="PNG")
        return base64.b64encode(sheet_p.read_bytes()).decode("ascii")


def detect_llm_provider() -> tuple[str, str, str] | None:
    if os.environ.get("GEMINI_API_KEY"):
        return ("gemini", os.environ["GEMINI_API_KEY"], os.environ.get("CAR8_GEMINI_MODEL", "gemini-2.5-flash"))
    if os.environ.get("ANTHROPIC_API_KEY"):
        return ("anthropic", os.environ["ANTHROPIC_API_KEY"], os.environ.get("CAR8_ANTHROPIC_MODEL", "claude-sonnet-4-20250514"))
    if os.environ.get("OPENAI_API_KEY"):
        return ("openai", os.environ["OPENAI_API_KEY"], os.environ.get("CAR8_OPENAI_MODEL", "gpt-4o"))
    if os.environ.get("OLLAMA_HOST"):
        return ("ollama", os.environ["OLLAMA_HOST"], os.environ.get("CAR8_OLLAMA_MODEL", "qwen2.5-coder:14b"))
    return None


def call_llm(provider: str, key: str, model: str, messages: list[dict[str, Any]]) -> str:
    if provider == "gemini":
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        contents = []
        for m in messages:
            parts: list[dict[str, Any]] = [{"text": m["content"]}]
            if m.get("image_b64"):
                parts.append({"inline_data": {"mime_type": "image/png", "data": m["image_b64"]}})
            contents.append({"role": "user" if m["role"] == "user" else "model", "parts": parts})
        body = json.dumps({"contents": contents, "generationConfig": {"temperature": 0.4}}).encode()
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode())
            return data["candidates"][0]["content"]["parts"][0]["text"]
    if provider == "anthropic":
        url = "https://api.anthropic.com/v1/messages"
        a_msgs = []
        for m in messages:
            if m.get("image_b64"):
                a_msgs.append({
                    "role": m["role"],
                    "content": [
                        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": m["image_b64"]}},
                        {"type": "text", "text": m["content"]},
                    ],
                })
            else:
                a_msgs.append({"role": m["role"], "content": m["content"]})
        body = json.dumps({"model": model, "max_tokens": 2048, "messages": a_msgs}).encode()
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode())
            return data["content"][0]["text"]
    if provider == "openai":
        url = "https://api.openai.com/v1/chat/completions"
        o_msgs = []
        for m in messages:
            if m.get("image_b64"):
                o_msgs.append({
                    "role": m["role"],
                    "content": [
                        {"type": "text", "text": m["content"]},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{m['image_b64']}"}},
                    ],
                })
            else:
                o_msgs.append({"role": m["role"], "content": m["content"]})
        body = json.dumps({"model": model, "temperature": 0.4, "messages": o_msgs}).encode()
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode())
            return data["choices"][0]["message"]["content"]
    if provider == "ollama":
        host = key.rstrip("/")
        url = f"{host}/api/chat"
        o_msgs = [{"role": m["role"], "content": m["content"], **({"images": [m["image_b64"]]} if m.get("image_b64") else {})} for m in messages]
        body = json.dumps({"model": model, "stream": False, "messages": o_msgs}).encode()
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read().decode())
            return data["message"]["content"]
    raise RuntimeError(f"Unsupported LLM provider: {provider}")


def extract_json_object(raw: str) -> dict[str, Any]:
    s = raw.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\n?", "", s)
        s = re.sub(r"\n?```$", "", s)
    start = s.find("{")
    end = s.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("LLM response did not contain a JSON object")
    return json.loads(s[start : end + 1])


def run_llm_closed_loop(
    prompt: str,
    schema: dict[str, Any],
    rag_models: list[dict[str, Any]],
    rag_pals: list[dict[str, Any]],
    author_recipe: bool = False,
    visual_critique: bool = False,
    max_rounds: int = 4,
) -> dict[str, Any] | None:
    detected = detect_llm_provider()
    if not detected:
        return None
    provider, key, model = detected
    brief = build_frontier_brief(prompt, schema, rag_models, rag_pals, author_recipe=author_recipe)
    messages: list[dict[str, Any]] = [{"role": "user", "content": brief}]

    for round_idx in range(1, max_rounds + 1):
        try:
            reply = call_llm(provider, key, model, messages)
            payload = extract_json_object(reply)
            spec = payload.get("spec", payload)
            spec["checkOverlaps"] = True
            spec["checkColours"] = True
            if "palette" in spec and isinstance(spec["palette"], dict):
                spec["palette"] = sanitize_palette(spec["palette"])
            ok, report = verify_spec_with_bm(spec, check_colours=True)
            if ok:
                vision_note = ""
                if visual_critique:
                    sheet_b64 = render_visual_critique_sheet(spec)
                    if sheet_b64:
                        try:
                            messages.append({"role": "assistant", "content": reply})
                            messages.append({
                                "role": "user",
                                "content": (
                                    f"This is the actual rendered 4-view studio sheet (Front 3/4, Rear 3/4, Side, Cabin Macro) of your physically verified build for: \"{prompt}\". "
                                    "Inspect proportions, colour contrast, SNOT smoothness, and faithfulness. "
                                    "If it looks great, reply ONLY with {\"approved\": true, \"critique\": \"...\"}. "
                                    "Otherwise reply ONLY with {\"approved\": false, \"critique\": \"...\", \"title\": \"...\", \"rationale\": \"...\", \"spec\": { ...refined CarSpec... }}."
                                ),
                                "image_b64": sheet_b64,
                            })
                            v_reply = call_llm(provider, key, model, messages)
                            v_obj = extract_json_object(v_reply)
                            vision_note = str(v_obj.get("critique", ""))
                            if not v_obj.get("approved", True) and isinstance(v_obj.get("spec"), dict):
                                refined = v_obj["spec"]
                                refined["checkOverlaps"] = True
                                refined["checkColours"] = True
                                if "palette" in refined and isinstance(refined["palette"], dict):
                                    refined["palette"] = sanitize_palette(refined["palette"])
                                v_ok, v_rep = verify_spec_with_bm(refined, check_colours=True)
                                if v_ok:
                                    spec, report = refined, v_rep
                                    payload["title"] = v_obj.get("title", payload.get("title", prompt))
                                    payload["rationale"] = v_obj.get("rationale", payload.get("rationale", ""))
                        except Exception:
                            pass
                return {
                    "engine": f"frontier-llm:{provider}/{model} (verified round {round_idx}{', vision-refined' if vision_note else ''})",
                    "title": payload.get("title", prompt),
                    "rationale": payload.get("rationale", "Frontier LLM custom design verified through BrickMotion C++ physics engine."),
                    **({"visual_critique": vision_note} if vision_note else {}),
                    "spec": spec,
                    "verification": {
                        "pieces": report["pieces"],
                        "unique_lots": report["unique_lots"],
                        "snot_pct": report["snot_pct"],
                        "verdict": "PASS",
                    },
                }
            # Feed exact C++ physics/clash/connector/craft error back to the LLM to self-repair!
            messages.append({"role": "assistant", "content": reply})
            messages.append({
                "role": "user",
                "content": (
                    f"Physical/craftsmanship verification FAILED on round {round_idx} with exact BrickMotion C++ error:\n"
                    f"{report['error']}\n\n"
                    "Repair the exact clashing/missing connector, craft issue, or invalid colour/module and return ONLY the corrected JSON object."
                ),
            })
        except Exception as exc:
            messages.append({"role": "user", "content": f"Parsing/API error ({exc}). Return ONLY a valid JSON object matching the CarSpec schema."})
    return None


def design_vehicle(
    prompt: str,
    mode: str = "hybrid",
    seed: int | None = None,
    variants: int = 1,
    author_recipe: bool = False,
    visual_critique: bool = False,
    image_path: str = "",
    dream: bool = False,
) -> list[dict[str, Any]]:
    if seed is None:
        seed = int(hashlib.sha256((prompt + image_path).encode()).hexdigest()[:8], 16) % 1000000

    # 0A. Photo / Sketch-to-LEGO-Car OR explicit trained local PyTorch MPS CarForge-Net mode!
    if image_path or mode == "neural":
        import neural_designer
        eng = neural_designer.NeuralCarEngine(load_vision=(dream or bool(image_path)))
        res = eng.generate(
            prompt=prompt,
            image_path=image_path or None,
            dream=dream,
            n_candidates=6 if dream else 1,
            seed=seed,
        )
        return [res]

    # 0B. Check for explicit natural-language CarDNA Crossbreed / Adoption directives!
    directive = detect_dna_directive(prompt)
    if directive and variants == 1:
        kind, targets, ratio = directive
        try:
            import brickforge
            if kind == "crossbreed":
                res = brickforge.crossbreed_dna(targets[0], targets[1], ratio=ratio)
                if res.get("ok"):
                    return [{
                        "engine": "brickforge-dna-crossbreed-v3",
                        "title": res["title"],
                        "rationale": f"Crossbred CarDNA of '{res['donor_a']}' × '{res['donor_b']}' at ratio {ratio:.2f}, verified through C++ physics & craft gates.",
                        "spec": res["spec"],
                        "verification": res["verification"],
                    }]
            elif kind == "adopt":
                res = brickforge.adopt_dna(targets[0])
                if res.get("ok"):
                    return [{
                        "engine": "brickforge-dna-adopt-v3",
                        "title": res["title"],
                        "rationale": f"Adopted CarDNA V3 proportions, palette & micro-idioms of '{res['source_dna']}' into a 100% original verified build.",
                        "spec": res["spec"],
                        "verification": res["verification"],
                    }]
        except Exception:
            pass

    schema = load_engine_schema()
    corpus_models = load_corpus_dna()
    corpus_palettes = load_corpus_palettes()
    rag_models, rag_pals = rag_retrieve_corpus(prompt, corpus_models, corpus_palettes, top_k=5)

    results: list[dict[str, Any]] = []

    # Try Engine B (Frontier LLM closed-loop + optional multimodal visual critique) first when API key is configured
    if mode in ("llm", "auto"):
        llm_res = run_llm_closed_loop(
            prompt, schema, rag_models, rag_pals, author_recipe=author_recipe, visual_critique=visual_critique
        )
        if llm_res:
            results.append(llm_res)
            if len(results) >= variants:
                return results[:variants]

    # Try Engine C (Trained Local PyTorch MPS CarForge-Net + CarCritic-Net!) in `auto` mode when no cloud LLM key is set
    if mode == "auto" and variants == 1:
        try:
            import neural_designer
            if neural_designer.models_available():
                eng = neural_designer.NeuralCarEngine(load_vision=dream)
                n_res = eng.generate(prompt=prompt, dream=dream, n_candidates=6 if dream else 1, seed=seed)
                results.append(n_res)
                return results
        except Exception:
            pass

    # Engine A: Instant Semantic + 248-Car CarDNA V3 RAG + Genetic Evolution + Live C++ Physics Verification
    candidates, meta = parse_prompt_to_candidates(
        prompt, corpus_models, corpus_palettes, seed=seed, n_candidates=max(5, variants + 3)
    )
    seen_sigs: set[str] = set()
    for idx, cand in enumerate(candidates):
        sig = json.dumps(cand, sort_keys=True)
        if sig in seen_sigs:
            continue
        seen_sigs.add(sig)
        ok, rep = verify_spec_with_bm(cand, check_colours=True)
        if not ok:
            # Auto-repair fallback: drop incompatible roof/hood mod or normalize rare corpus colour
            repaired = json.loads(json.dumps(cand))
            repaired["palette"]["primary"] = repaired["palette"]["primary"] if repaired["palette"]["primary"] in SAFE_LEGAL_BODY_COLOURS else 4
            repaired["palette"]["secondary"] = repaired["palette"]["secondary"] if repaired["palette"]["secondary"] in SAFE_LEGAL_BODY_COLOURS else 0
            repaired["palette"]["accent"] = repaired["palette"]["accent"] if repaired["palette"]["accent"] in SAFE_LEGAL_BODY_COLOURS else 14
            repaired["palette"] = sanitize_palette(repaired["palette"])
            ok, rep = verify_spec_with_bm(repaired, check_colours=True)
            if ok:
                cand = repaired
            else:
                repaired["hoodMod"] = "stock"
                repaired["roofMod"] = "none"
                ok, rep = verify_spec_with_bm(repaired, check_colours=True)
                if ok:
                    cand = repaired
        if ok:
            results.append({
                "engine": "semantic-cardna-v3" if idx == 0 else f"genetic-variant-{idx}",
                "title": f"{meta['archetype']}" + (f" (Variant #{idx + 1})" if idx > 0 else ""),
                "rationale": (
                    f"Matched archetype '{meta['archetype']}' on '{cand['chassis']}' chassis "
                    f"({cand['front']} + {cand['cabin']} + {cand['rear']}), hood={cand['hoodMod']}, roof={cand['roofMod']}. "
                    + (f"CarDNA V3 inspired by: {', '.join(meta['corpus_rag_matches'][:3])}." if meta["corpus_rag_matches"] else "Synthesized from full non-rigid parametric space.")
                ),
                "corpus_rag_matches": meta["corpus_rag_matches"],
                "spec": cand,
                "verification": {
                    "pieces": rep["pieces"],
                    "unique_lots": rep["unique_lots"],
                    "snot_pct": rep["snot_pct"],
                    "verdict": "PASS",
                },
            })
            if len(results) >= variants:
                break

    if not results:
        raise RuntimeError("No candidate passed physical verification")
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description="BrickMotion Car8 V3 Frontier AI & CarDNA Vehicle Co-Designer")
    ap.add_argument("prompt", nargs="?", default="stealth matte black batmobile with glowing orange afterburner",
                    help="Natural-language description of ANY vehicle, concept, or DNA crossbreed")
    ap.add_argument("--mode", choices=["hybrid", "auto", "neural", "llm"], default="hybrid",
                    help="hybrid=instant Semantic+CarDNA; neural=trained local PyTorch MPS CarForge-Net; auto=LLM->CarForge-Net->hybrid; llm=force LLM")
    ap.add_argument("--image", type=str, default="", help="Path to ANY car photo/sketch for trained CLIP Vision Photo-to-LEGO-Car")
    ap.add_argument("--dream", action="store_true", help="Enable Closed-Loop Neural Dream & Refine (CLIP Vision + CarCritic-Net reranking)")
    ap.add_argument("--from-dna", type=str, default="", help="Directly adopt a vehicle from dna_index.json via BrickForge")
    ap.add_argument("--crossbreed", nargs=2, metavar=("DONOR_A", "DONOR_B"), help="Directly crossbreed two vehicles from dna_index.json")
    ap.add_argument("--ratio", type=float, default=0.5, help="Crossbreed blend ratio 0.0..1.0")
    ap.add_argument("--author-recipe", action="store_true",
                    help="Instruct Frontier LLM to author custom `.car8` DSL geometry in `inlineRecipe`")
    ap.add_argument("--visual-critique", action="store_true",
                    help="Enable closed-loop multimodal vision critique (renders 4-view studio sheet via bmshot -> LLM inspects -> refines)")
    ap.add_argument("--variants", type=int, default=1, help="Number of verified design variants to generate")
    ap.add_argument("--seed", type=int, default=None, help="Random seed")
    ap.add_argument("--out", type=str, default="", help="Write the top verified `.car8.json` blueprint to this path")
    ap.add_argument("--out-dir", type=str, default="", help="Write all variants as `.car8.json` into this directory")
    ap.add_argument("--export-brief", action="store_true", help="Print full Frontier Agent Engineering Brief & exit")
    ap.add_argument("--quiet", action="store_true", help="Print only compact JSON summary")
    args = ap.parse_args()

    if args.export_brief:
        schema = load_engine_schema()
        rag_m, rag_p = rag_retrieve_corpus(args.prompt, load_corpus_dna(), load_corpus_palettes())
        print(build_frontier_brief(args.prompt, schema, rag_m, rag_p, author_recipe=args.author_recipe))
        return 0

    if args.crossbreed:
        import brickforge
        res = brickforge.crossbreed_dna(args.crossbreed[0], args.crossbreed[1], ratio=args.ratio)
        designs = [{
            "engine": "brickforge-dna-crossbreed-v3",
            "title": res["title"],
            "rationale": f"Crossbred '{res['donor_a']}' × '{res['donor_b']}' at ratio {args.ratio:.2f}.",
            "spec": res["spec"],
            "verification": res["verification"],
        }]
    elif args.from_dna:
        import brickforge
        res = brickforge.adopt_dna(args.from_dna)
        designs = [{
            "engine": "brickforge-dna-adopt-v3",
            "title": res["title"],
            "rationale": f"Adopted CarDNA of '{res['source_dna']}'.",
            "spec": res["spec"],
            "verification": res["verification"],
        }]
    else:
        designs = design_vehicle(
            args.prompt,
            mode=args.mode,
            seed=args.seed,
            variants=max(1, args.variants),
            author_recipe=args.author_recipe,
            visual_critique=args.visual_critique,
            image_path=args.image,
            dream=args.dream,
        )

    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(designs[0]["spec"], indent=2) + "\n")

    if args.out_dir:
        od = Path(args.out_dir)
        od.mkdir(parents=True, exist_ok=True)
        for i, d in enumerate(designs):
            (od / f"ai_variant_{i + 1}.car8.json").write_text(json.dumps(d["spec"], indent=2) + "\n")

    summary = {
        "prompt": args.prompt,
        "count": len(designs),
        "best": designs[0],
        "variants": designs if len(designs) > 1 else None,
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
