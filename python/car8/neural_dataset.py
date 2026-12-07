#!/usr/bin/env python3
"""BrickMotion CarForge V4 — Visual-Grounded Multimodal Training Dataset Builder.

Builds a paired Vision + Text + Structured-Vehicle-DNA dataset on Apple Silicon MPS:
  1. Generates & physically verifies N diverse Car8 V4 builds via `bm car8 build --check-colours`,
     renders each at 224x224 via Metal `bmshot`, and creates multi-style natural-language captions.
  2. Extracts & renders real human master MOCs from `/Users/mac/Projects/BrickMotion-Data/MOC/cars8`
     (via `dna_extractor.read_ldraw_text` supporting Studio zip password `soho0909`) at 224x224!
  3. Encodes ALL images & captions with the local pure-PyTorch CLIP ViT-B/32 (Text + Vision) encoder
     on Apple Silicon MPS into a fast, compact `.npz` training bundle for `CarForge-Net` & `CarCritic-Net`.

Usage:
  BM_LDRAW_DIR=public/ldraw python/.venv/bin/python python/car8/neural_dataset.py --n-synth 900 --max-real 220
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import numpy as np
import torch
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT / "python"), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from brickgen.clip_encoder import ClipEncoder
import dna_extractor

BM_BIN = ROOT / "native" / "build" / "tools" / "bm" / "bm"
BMSHOT_BIN = ROOT / "native" / "build" / "render" / "bmshot"
LDRAW_DIR = Path(os.environ.get("BM_LDRAW_DIR", str(ROOT / "public" / "ldraw")))
DNA_INDEX_PATH = ROOT / "native" / "data" / "car8" / "dna_index.json"
CORPUS_PALETTES_PATH = ROOT / "native" / "data" / "car8" / "corpus_palettes.json"
DEFAULT_CARS8_DIR = Path("/Users/mac/Projects/BrickMotion-Data/MOC/cars8")
DEFAULT_OUT_DIR = Path("/Users/mac/Projects/BrickMotion-Data/car8_neural")

# ---------------------------------------------------------------------------
# Canonical V4 Neural Vocabulary (matches CarSpec 1-to-1!)
# ---------------------------------------------------------------------------
CHASSIS_VOCAB = [
    "speed_champ", "offroad_4x4", "offroad_6x6", "formula_f1",
    "hotrod_drag", "dragster_rail", "parametric",
]
WHEEL_STYLE_VOCAB = ["street", "slick", "offroad", "staggered", "hover"]
FRONT_VOCAB = [
    "supercar_front", "gt_front", "jdm_front", "rally_front", "hypercar_front",
    "muscle_front", "wedge_front", "wagon_front", "lemans_front", "cyber_front",
    "f1_front", "hotrod_front", "dragster_front", "offroad_front",
    "cybertruck_front", "hover_front", "baja_front", "rig_front",
]
CABIN_VOCAB = [
    "supercar_cabin", "gt_cabin", "jdm_cabin", "rally_cabin", "hypercar_cabin",
    "muscle_cabin", "wedge_cabin", "wagon_cabin", "lemans_cabin", "cyber_cabin",
    "f1_cabin", "hotrod_cabin", "dragster_cabin", "offroad_cabin",
    "cybertruck_cabin", "hover_cabin", "baja_cabin", "rig_cabin",
]
REAR_VOCAB = [
    "supercar_rear", "gt_rear", "jdm_rear", "rally_rear", "hypercar_rear",
    "muscle_rear", "wedge_rear", "wagon_rear", "lemans_rear", "cyber_rear",
    "f1_rear", "hotrod_rear", "dragster_rear", "offroad_rear",
    "camper_rear", "truck6x6_rear", "cybertruck_rear", "hover_rear", "baja_rear", "rig_rear",
]
WING_VOCAB = ["none", "gt", "ducktail", "rally"]
LIVERY_VOCAB = ["solid", "stripe", "two_tone"]
HOOD_VOCAB = ["stock", "blower", "scoops", "twin_turbo"]
ROOF_VOCAB = ["none", "police", "taxi", "rack", "scifi_array", "baja_lights"]
GLASS_VOCAB = ["smoke", "clear", "blue", "amber"]
DRIVE_VOCAB = ["lhd", "rhd"]
HEAD_LENS_VOCAB = [47, 46, 41, 36, 57]
TAIL_LENS_VOCAB = [36, 57, 41, 42]
BODY_COLOUR_VOCAB = [0, 1, 2, 4, 14, 15, 19, 25, 27, 70, 71, 72, 272, 288, 320, 323]
RIM_COLOUR_VOCAB = [0, 15, 71, 72]

COLOUR_NAMES = {
    0: ["black", "matte black", "stealth obsidian"],
    1: ["blue", "cobalt blue", "bayside blue"],
    2: ["green", "emerald green"],
    4: ["red", "rosso corsa red", "ferrari red"],
    14: ["yellow", "giallo yellow", "bright yellow"],
    15: ["white", "pearl white", "rally white"],
    19: ["tan", "desert sand tan", "safari beige"],
    25: ["orange", "papaya orange", "baja orange"],
    27: ["lime", "acid lime green", "neon green"],
    70: ["brown", "terracotta brown"],
    71: ["silver", "stainless steel silver", "light grey"],
    72: ["dark grey", "gunmetal grey", "charcoal"],
    272: ["midnight blue", "dark navy blue"],
    288: ["british racing green", "dark forest green"],
    320: ["crimson", "dark burgundy red"],
    323: ["gulf baby blue", "sky azure cyan"],
}

FRONT_DESC = {
    "supercar_front": ["Italian V12 mid-engine supercar", "Ferrari exotic sports car", "low sculpted supercar nose"],
    "gt_front": ["front-engine V8 grand tourer GT coupe", "Aston Martin Corvette GT car", "long-hood touring sports coupe"],
    "jdm_front": ["90s JDM pop-up headlight drift coupe", "Japanese street racer RX-7 NSX Skyline", "Tokyo drift tuner sports car"],
    "rally_front": ["Group B turbo rally stage hatch with quad spotlight pods", "WRC Lancia Audi Subaru rally racer"],
    "hypercar_front": ["open-cockpit track speedster hypercar", "McLaren Pagani aerodynamic track hypercar"],
    "muscle_front": ["1970s classic American V8 muscle car", "Dodge Charger Mustang retro pony car"],
    "wedge_front": ["1980s retro wedge supercar", "Lamborghini Countach Ferrari Testarossa synthwave wedge"],
    "wagon_front": ["performance touring estate station wagon", "RS6 fast estate car", "sleek four-door wagon"],
    "lemans_front": ["Le Mans LMP1 endurance prototype race car", "24-hour endurance racing hypercar"],
    "cyber_front": ["stealth armored cyberpunk interceptor Batmobile", "dark sci-fi jet car"],
    "f1_front": ["Formula 1 open-wheel grand prix race car", "F1 single-seater monocoque racer"],
    "hotrod_front": ["1932 pro-street drag hot rod coupe with exposed chrome V8", "classic custom rat rod"],
    "dragster_front": ["NHRA top-fuel nitro rail dragster", "stretched open-frame quarter-mile dragster"],
    "offroad_front": ["lifted 4x4 overland off-road pickup truck", "rugged mud-terrain trail crawler"],
    "cybertruck_front": ["angular origami stainless steel Tesla Cybertruck", "futuristic wedge electric pickup truck"],
    "hover_front": ["futuristic anti-gravity flying hover car spinner", "Blade Runner zero-wheel cyberpunk hovercraft"],
    "baja_front": ["Dakar open-wheel desert trophy baja buggy", "lifted sand rail off-road racer with roll cage"],
    "rig_front": ["cab-over heavy semi-truck big rig hauler", "18-wheeler commercial tractor truck with smokestacks"],
}

REAR_EXTRAS = {
    "camper_rear": "with expedition overland camper shell and pop-top roof",
    "truck6x6_rear": "with triple-axle 6x6 tandem rear wheels and tactical utility bed",
    "cyber_rear": "with twin bat-fins and glowing jet afterburner exhaust",
    "lemans_rear": "with dorsal LMP shark fin and endurance rear wing",
    "rig_rear": "with vertical chrome smokestacks and fifth-wheel trailer deck",
    "hover_rear": "with glowing rear thruster vents and zero wheels",
    "baja_rear": "with open tubular roll cage and exposed desert suspension",
    "wagon_rear": "with extended touring estate rear cargo greenhouse",
}

SPEED_FRONTS = FRONT_VOCAB[:10]
SPEED_CABINS = CABIN_VOCAB[:10]
SPEED_REARS = REAR_VOCAB[:10]
LADDER_FRONTS = ["offroad_front", "cybertruck_front", "hover_front", "baja_front", "rig_front"]
LADDER_CABINS = ["offroad_cabin", "cybertruck_cabin", "hover_cabin", "baja_cabin", "rig_cabin"]
LADDER_4X4_REARS = ["offroad_rear", "camper_rear", "cybertruck_rear", "hover_rear", "baja_rear"]
LADDER_6X6_REARS = ["truck6x6_rear", "rig_rear"]

FLAGSHIP_PRESETS = [
    "supercar", "gt_coupe", "jdm", "rally", "hypercar", "classic_muscle",
    "wedge_gt", "wagon", "police", "lmp_lemans", "cyber_interceptor",
    "formula_f1", "hotrod", "top_fuel", "offroad", "camper_4x4",
    "truck_6x6", "cyber_truck", "hover_spinner", "baja_buggy", "semi_rig",
]


def bm_env() -> dict[str, str]:
    env = os.environ.copy()
    env["BM_LDRAW_DIR"] = str(LDRAW_DIR)
    return env


def contrast_interior(pri: int) -> int:
    if pri in (0, 15, 71):
        return 4
    if pri in (4, 272, 288, 320):
        return 19
    return 72


def idx_in(vocab: list[Any], val: Any, default: int = 0) -> int:
    try:
        return vocab.index(val)
    except ValueError:
        return default


def spec_to_labels(spec: dict[str, Any]) -> dict[str, int]:
    ch = spec.get("chassis", "speed_champ")
    cp = spec.get("chassisParams") or {}
    if ch == "parametric":
        ws = cp.get("wheelStyle", "street")
        wb = int(cp.get("wheelbaseStuds", 10))
        lift = int(cp.get("rideHeightPlates", 0))
        ax = int(cp.get("axles", 2))
    elif ch == "offroad_6x6":
        ws, wb, lift, ax = "offroad", 10, 1, 3
    elif ch == "offroad_4x4":
        ws, wb, lift, ax = "offroad", 10, 1, 2
    elif ch == "formula_f1":
        ws, wb, lift, ax = "slick", 12, 0, 2
    elif ch in ("hotrod_drag", "dragster_rail"):
        ws, wb, lift, ax = "staggered", 12 if ch == "hotrod_drag" else 16, 0, 2
    else:
        ws, wb, lift, ax = "street", 10, 0, 2

    pal = spec.get("palette") or {}
    return {
        "chassis": idx_in(CHASSIS_VOCAB, ch),
        "wheelStyle": idx_in(WHEEL_STYLE_VOCAB, ws),
        "front": idx_in(FRONT_VOCAB, spec.get("front", "supercar_front")),
        "cabin": idx_in(CABIN_VOCAB, spec.get("cabin", "supercar_cabin")),
        "rear": idx_in(REAR_VOCAB, spec.get("rear", "supercar_rear")),
        "wing": idx_in(WING_VOCAB, spec.get("wing", "none")),
        "livery": idx_in(LIVERY_VOCAB, spec.get("livery", "solid")),
        "hoodMod": idx_in(HOOD_VOCAB, spec.get("hoodMod", "stock")),
        "roofMod": idx_in(ROOF_VOCAB, spec.get("roofMod", "none")),
        "glassTint": idx_in(GLASS_VOCAB, spec.get("glassTint", "smoke")),
        "drive": idx_in(DRIVE_VOCAB, spec.get("drive", "lhd")),
        "headLens": idx_in(HEAD_LENS_VOCAB, int(pal.get("headLens", 47))),
        "tailLens": idx_in(TAIL_LENS_VOCAB, int(pal.get("tailLens", 36))),
        "primary": idx_in(BODY_COLOUR_VOCAB, int(pal.get("primary", 4)), default=3),
        "secondary": idx_in(BODY_COLOUR_VOCAB, int(pal.get("secondary", 0)), default=0),
        "accent": idx_in(BODY_COLOUR_VOCAB, int(pal.get("accent", 14)), default=4),
        "rim": idx_in(RIM_COLOUR_VOCAB, int(pal.get("rim", 71)), default=2),
        "wheelbase": max(8, min(16, wb)),
        "lift": max(0, min(3, lift)),
        "axles": max(2, min(4, ax)),
    }


def generate_captions(spec: dict[str, Any], rng: random.Random) -> list[str]:
    """Generates 3 rich, stylistically diverse natural-language captions for a CarSpec."""
    pal = spec.get("palette") or {}
    pri = int(pal.get("primary", 4))
    sec = int(pal.get("secondary", 0))
    pri_name = rng.choice(COLOUR_NAMES.get(pri, ["red"]))
    sec_name = rng.choice(COLOUR_NAMES.get(sec, ["black"]))
    front = spec.get("front", "supercar_front")
    rear = spec.get("rear", "supercar_rear")
    ch = spec.get("chassis", "speed_champ")
    cp = spec.get("chassisParams") or {}

    base_descs = FRONT_DESC.get(front, ["custom 8-wide LEGO vehicle"])
    d0 = base_descs[0]
    d1 = base_descs[-1]

    mods: list[str] = []
    if ch == "parametric":
        ws = cp.get("wheelStyle", "street")
        if ws == "hover":
            mods.append("flying zero-wheel anti-gravity hover thrusters")
        elif ws == "staggered":
            mods.append("staggered drag slick tires")
        elif cp.get("axles", 2) == 4:
            mods.append("massive 8x8 eight-wheel expedition chassis")
        elif cp.get("axles", 2) == 3:
            mods.append("heavy 6x6 six-wheel tandem axles")
        if int(cp.get("rideHeightPlates", 0)) >= 2:
            mods.append("high lifted monster suspension")
    elif ch == "offroad_6x6":
        mods.append("6x6 six-wheel tandem drivetrain")

    if rear in REAR_EXTRAS and rear.split("_")[0] != front.split("_")[0]:
        mods.append(REAR_EXTRAS[rear])
    if spec.get("hoodMod") == "blower":
        mods.append("exposed chrome V8 supercharger blower on the hood")
    elif spec.get("hoodMod") == "twin_turbo":
        mods.append("exposed twin-turbo intercooler engine bay")
    elif spec.get("hoodMod") == "scoops":
        mods.append("dual ram-air hood scoops")

    roof = spec.get("roofMod", "none")
    if roof == "police":
        mods.append("red and blue police pursuit roof lightbar")
    elif roof == "taxi":
        mods.append("yellow roof taxi sign")
    elif roof == "rack":
        mods.append("expedition cargo roof rack")
    elif roof == "scifi_array":
        mods.append("cyberpunk sci-fi radar and laser roof array")
    elif roof == "baja_lights":
        mods.append("quad desert baja roof spotlights")

    wing = spec.get("wing", "none")
    if wing == "gt":
        mods.append("tall motorsport GT rear wing")
    elif wing == "ducktail":
        mods.append("sleek ducktail rear spoiler")
    elif wing == "rally":
        mods.append("box-frame rally rear wing")

    livery = spec.get("livery", "solid")
    if livery == "stripe":
        mods.append(f"with {sec_name} racing stripes")
    elif livery == "two_tone":
        mods.append(f"in {pri_name} and {sec_name} two-tone livery")

    if spec.get("glassTint") == "blue":
        mods.append("ice-blue sci-fi canopy glass")
    elif spec.get("glassTint") == "amber":
        mods.append("amber visor windshield")
    if int(pal.get("headLens", 47)) == 41:
        mods.append("glowing blue laser headlights")
    elif int(pal.get("headLens", 47)) == 46:
        mods.append("yellow endurance GT3 headlights")
    if int(pal.get("tailLens", 36)) == 57:
        mods.append("glowing orange jet afterburner exhaust")
    if spec.get("drive") == "rhd":
        mods.append("right-hand drive cockpit")

    mod_str = ", ".join(mods[:4])
    cap1 = f"a {pri_name} {d0}" + (f", {mod_str}" if mod_str else "")
    cap2 = f"{pri_name} LEGO {d1}" + (f" featuring {mods[0]}" if mods else "")
    cap3 = f"detailed 8-wide {pri_name} {front.replace('_front', '')} vehicle" + (f" {mods[-1]}" if mods else "")
    return [cap1, cap2, cap3]


def sample_diverse_specs(n_synth: int, seed: int = 2026) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    pals = []
    if CORPUS_PALETTES_PATH.exists():
        try:
            pals = json.loads(CORPUS_PALETTES_PATH.read_text()).get("palettes", [])
        except Exception:
            pass

    specs: list[dict[str, Any]] = []

    def rand_palette(force_pri: int | None = None) -> dict[str, int]:
        if force_pri is None and pals and rng.random() < 0.45:
            rp = rng.choice(pals)
            pri = rp.get("primary", 4)
            sec = rp.get("secondary", 0)
            acc = rp.get("accent", 14)
        else:
            pri = force_pri if force_pri is not None else rng.choice(BODY_COLOUR_VOCAB)
            sec = rng.choice([0, 15, 72, 4, 14, 25, 71])
            if sec == pri:
                sec = 0 if pri != 0 else 15
            acc = rng.choice([14, 4, 25, 15, 27, 323])
        if pri not in BODY_COLOUR_VOCAB:
            pri = 4
        if sec not in BODY_COLOUR_VOCAB:
            sec = 0
        if acc not in BODY_COLOUR_VOCAB:
            acc = 14
        rim = rng.choice(RIM_COLOUR_VOCAB)
        glass_t = rng.choices(GLASS_VOCAB, weights=[55, 20, 18, 7])[0]
        glass_c = {"smoke": 40, "clear": 47, "blue": 41, "amber": 46}[glass_t]
        head_c = rng.choices(HEAD_LENS_VOCAB, weights=[55, 18, 15, 7, 5])[0]
        tail_c = rng.choices(TAIL_LENS_VOCAB, weights=[62, 22, 10, 6])[0]
        return {
            "primary": pri, "secondary": sec, "accent": acc, "trim": 0, "structure": 72,
            "interior": contrast_interior(pri), "headLens": head_c, "tailLens": tail_c,
            "amberLens": 57, "glass": glass_c, "rim": rim, "chrome": 179, "engine": 71,
        }, glass_t

    # 1. Include all 21 official flagships with canonical palettes + 3 colour/mod variations each (84 builds)
    for preset in FLAGSHIP_PRESETS:
        specs.append({"_preset": preset})
        for _ in range(3):
            pal, gt = rand_palette()
            specs.append({
                "_preset": preset,
                "palette": pal,
                "glassTint": gt,
                "livery": rng.choice(LIVERY_VOCAB),
                "drive": rng.choice(DRIVE_VOCAB),
            })

    # 2. Fill remaining quota with balanced multi-architecture & cross-module V4 combinations!
    while len(specs) < n_synth:
        roll = rng.random()
        pal, gt = rand_palette()
        if roll < 0.56:
            # Speed Champions 1,000-combo space (both cohesive & creative cross-archetype kitbashes!)
            if rng.random() < 0.45:
                idx = rng.randrange(len(SPEED_FRONTS))
                f, c, r = SPEED_FRONTS[idx], SPEED_CABINS[idx], SPEED_REARS[idx]
            else:
                f = rng.choice(SPEED_FRONTS)
                c = rng.choice(SPEED_CABINS)
                r = rng.choice(SPEED_REARS)
            hood = rng.choices(HOOD_VOCAB, weights=[50, 20, 15, 15])[0]
            roof = rng.choices(ROOF_VOCAB, weights=[55, 10, 8, 9, 10, 8])[0]
            if c == "hypercar_cabin":
                roof = "none"
            specs.append({
                "chassis": "speed_champ", "mudguard": "18974",
                "wheelFace": rng.choice(["18978a", "18978b", "18979a", "18979b", "29117a", "29117b"]),
                "front": f, "cabin": c, "rear": r,
                "wing": rng.choice(WING_VOCAB),
                "livery": rng.choice(LIVERY_VOCAB),
                "drive": rng.choice(DRIVE_VOCAB),
                "hoodMod": hood, "roofMod": roof, "glassTint": gt, "palette": pal,
                "checkOverlaps": True, "checkColours": True,
            })
        elif roll < 0.72:
            # 4x4 & 6x6 Trucks, Campers, Cybertrucks & Semi Rigs (including cross-mixes!)
            is6 = rng.random() < 0.42
            f = rng.choice(["offroad_front", "cybertruck_front", "rig_front", "baja_front"])
            c = rng.choice(["offroad_cabin", "cybertruck_cabin", "rig_cabin", "baja_cabin"])
            r = rng.choice(LADDER_6X6_REARS) if is6 else rng.choice(LADDER_4X4_REARS)
            hood = rng.choices(HOOD_VOCAB, weights=[50, 20, 15, 15])[0]
            roof = rng.choices(ROOF_VOCAB, weights=[45, 10, 8, 12, 10, 15])[0]
            if c == "rig_cabin":
                hood = "stock"
                roof = "none"
            specs.append({
                "chassis": "offroad_6x6" if is6 else "offroad_4x4",
                "mudguard": "1846", "wheelFace": "",
                "front": f, "cabin": c, "rear": r, "wing": "none",
                "livery": rng.choice(LIVERY_VOCAB), "drive": rng.choice(DRIVE_VOCAB),
                "hoodMod": hood, "roofMod": roof, "glassTint": gt, "palette": pal,
                "checkOverlaps": True, "checkColours": True,
            })
        elif roll < 0.86:
            # Parametric Hover-Spinners, Baja Buggies, Monster Lifts & Staggered Hybrids!
            mode = rng.choice(["hover", "baja", "monster_hover_ct", "staggered_truck"])
            if mode == "hover":
                f = rng.choice(["hover_front", "cybertruck_front", "rig_front"])
                c = rng.choice(["hover_cabin", "cybertruck_cabin"])
                r = rng.choice(["hover_rear", "cybertruck_rear", "camper_rear"])
                cp = {"wheelbaseStuds": 10, "rideHeightPlates": 0, "axles": 2, "wheelStyle": "hover"}
            elif mode == "baja":
                f, c, r = "baja_front", "baja_cabin", "baja_rear"
                cp = {"wheelbaseStuds": 10, "rideHeightPlates": rng.choice([1, 2]), "axles": 2, "wheelStyle": "offroad"}
            elif mode == "monster_hover_ct":
                f, c, r = "cybertruck_front", "cybertruck_cabin", "cybertruck_rear"
                cp = {"wheelbaseStuds": 10, "rideHeightPlates": rng.choice([1, 2]), "axles": 2, "wheelStyle": "offroad"}
            else:
                f, c, r = rng.choice(["offroad_front", "baja_front"]), rng.choice(["offroad_cabin", "baja_cabin"]), rng.choice(["offroad_rear", "baja_rear"])
                cp = {"wheelbaseStuds": 10, "rideHeightPlates": 1, "axles": 2, "wheelStyle": "staggered"}
            specs.append({
                "chassis": "parametric", "chassisParams": cp,
                "mudguard": "", "wheelFace": "",
                "front": f, "cabin": c, "rear": r, "wing": "none",
                "livery": rng.choice(LIVERY_VOCAB), "drive": rng.choice(DRIVE_VOCAB),
                "hoodMod": rng.choice(["stock", "twin_turbo", "blower"]) if c != "rig_cabin" else "stock",
                "roofMod": rng.choice(["none", "scifi_array", "baja_lights", "rack"]),
                "glassTint": gt, "palette": pal,
                "checkOverlaps": True, "checkColours": True,
            })
        else:
            # Specialty chassis: Formula 1, 1932 Hot Rod, Top-Fuel Dragster!
            kind = rng.choice(["formula_f1", "hotrod", "top_fuel"])
            specs.append({
                "_preset": kind,
                "palette": pal,
                "glassTint": gt,
                "livery": rng.choice(LIVERY_VOCAB),
                "drive": rng.choice(DRIVE_VOCAB),
                "wing": "gt" if kind in ("formula_f1", "top_fuel") else "none",
            })

    return specs[:n_synth]


def resolve_preset_base(preset: str, tmp: Path) -> dict[str, Any]:
    """Reads canonical preset JSON cleanly via `bm car8 build` or hardcoded fast lookup."""
    # Query exact preset spec from C++ via a tiny one-shot spec dump? Faster: read from preset specs via schema/helper
    # We map the 21 flagships directly to their exact canonical specs!
    PRESET_MAP: dict[str, dict[str, Any]] = {
        "supercar": {"chassis": "speed_champ", "mudguard": "18974", "wheelFace": "18978a", "front": "supercar_front", "cabin": "supercar_cabin", "rear": "supercar_rear", "wing": "gt", "livery": "solid", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 4, "secondary": 0, "accent": 14, "trim": 0, "structure": 72, "interior": 19, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 71, "chrome": 179, "engine": 71}},
        "gt_coupe": {"chassis": "speed_champ", "mudguard": "18974", "wheelFace": "18979a", "front": "gt_front", "cabin": "gt_cabin", "rear": "gt_rear", "wing": "ducktail", "livery": "stripe", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 272, "secondary": 15, "accent": 4, "trim": 0, "structure": 72, "interior": 19, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 71, "chrome": 179, "engine": 71}},
        "jdm": {"chassis": "speed_champ", "mudguard": "18974", "wheelFace": "29117b", "front": "jdm_front", "cabin": "jdm_cabin", "rear": "jdm_rear", "wing": "gt", "livery": "solid", "drive": "rhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 1, "secondary": 0, "accent": 14, "trim": 0, "structure": 72, "interior": 72, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 71, "chrome": 179, "engine": 71}},
        "rally": {"chassis": "speed_champ", "mudguard": "18974", "wheelFace": "18979b", "front": "rally_front", "cabin": "rally_cabin", "rear": "rally_rear", "wing": "rally", "livery": "two_tone", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 15, "secondary": 4, "accent": 14, "trim": 0, "structure": 72, "interior": 4, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 15, "chrome": 179, "engine": 71}},
        "hypercar": {"chassis": "speed_champ", "mudguard": "18974", "wheelFace": "18978b", "front": "hypercar_front", "cabin": "hypercar_cabin", "rear": "hypercar_rear", "wing": "gt", "livery": "two_tone", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 25, "secondary": 0, "accent": 14, "trim": 0, "structure": 72, "interior": 72, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 0, "chrome": 179, "engine": 71}},
        "classic_muscle": {"chassis": "speed_champ", "mudguard": "18974", "wheelFace": "29117a", "front": "muscle_front", "cabin": "muscle_cabin", "rear": "muscle_rear", "wing": "ducktail", "livery": "solid", "drive": "lhd", "hoodMod": "blower", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 0, "secondary": 4, "accent": 14, "trim": 0, "structure": 72, "interior": 4, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 71, "chrome": 179, "engine": 71}},
        "wedge_gt": {"chassis": "speed_champ", "mudguard": "18974", "wheelFace": "18978a", "front": "wedge_front", "cabin": "wedge_cabin", "rear": "wedge_rear", "wing": "gt", "livery": "solid", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 27, "secondary": 0, "accent": 14, "trim": 0, "structure": 72, "interior": 72, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 71, "chrome": 179, "engine": 71}},
        "wagon": {"chassis": "speed_champ", "mudguard": "18974", "wheelFace": "18979a", "front": "wagon_front", "cabin": "wagon_cabin", "rear": "wagon_rear", "wing": "none", "livery": "solid", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 71, "secondary": 0, "accent": 4, "trim": 0, "structure": 72, "interior": 4, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 71, "chrome": 179, "engine": 71}},
        "police": {"chassis": "speed_champ", "mudguard": "18974", "wheelFace": "18979a", "front": "wagon_front", "cabin": "wagon_cabin", "rear": "wagon_rear", "wing": "none", "livery": "two_tone", "drive": "lhd", "hoodMod": "stock", "roofMod": "police", "glassTint": "smoke", "palette": {"primary": 0, "secondary": 15, "accent": 4, "trim": 0, "structure": 72, "interior": 71, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 71, "chrome": 179, "engine": 71}},
        "lmp_lemans": {"chassis": "speed_champ", "mudguard": "18974", "wheelFace": "18978b", "front": "lemans_front", "cabin": "lemans_cabin", "rear": "lemans_rear", "wing": "gt", "livery": "stripe", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 323, "secondary": 25, "accent": 25, "trim": 0, "structure": 72, "interior": 72, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 0, "chrome": 179, "engine": 71}},
        "cyber_interceptor": {"chassis": "speed_champ", "mudguard": "18974", "wheelFace": "18978b", "front": "cyber_front", "cabin": "cyber_cabin", "rear": "cyber_rear", "wing": "gt", "livery": "solid", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 0, "secondary": 72, "accent": 25, "trim": 0, "structure": 72, "interior": 4, "headLens": 57, "tailLens": 57, "amberLens": 57, "glass": 40, "rim": 0, "chrome": 179, "engine": 71}},
        "formula_f1": {"chassis": "formula_f1", "mudguard": "", "wheelFace": "", "front": "f1_front", "cabin": "f1_cabin", "rear": "f1_rear", "wing": "gt", "livery": "two_tone", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 272, "secondary": 4, "accent": 14, "trim": 0, "structure": 72, "interior": 4, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 0, "chrome": 179, "engine": 71}},
        "hotrod": {"chassis": "hotrod_drag", "mudguard": "", "wheelFace": "29117a", "front": "hotrod_front", "cabin": "hotrod_cabin", "rear": "hotrod_rear", "wing": "none", "livery": "solid", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 320, "secondary": 0, "accent": 14, "trim": 0, "structure": 72, "interior": 19, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 71, "chrome": 179, "engine": 71}},
        "top_fuel": {"chassis": "dragster_rail", "mudguard": "", "wheelFace": "18978a", "front": "dragster_front", "cabin": "dragster_cabin", "rear": "dragster_rear", "wing": "gt", "livery": "two_tone", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 14, "secondary": 4, "accent": 15, "trim": 0, "structure": 72, "interior": 72, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 71, "chrome": 179, "engine": 71}},
        "offroad": {"chassis": "offroad_4x4", "mudguard": "1846", "wheelFace": "", "front": "offroad_front", "cabin": "offroad_cabin", "rear": "offroad_rear", "wing": "none", "livery": "solid", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 19, "secondary": 0, "accent": 14, "trim": 0, "structure": 72, "interior": 70, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 71, "chrome": 179, "engine": 71}},
        "camper_4x4": {"chassis": "offroad_4x4", "mudguard": "1846", "wheelFace": "", "front": "offroad_front", "cabin": "offroad_cabin", "rear": "camper_rear", "wing": "none", "livery": "two_tone", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 288, "secondary": 15, "accent": 14, "trim": 0, "structure": 72, "interior": 19, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 71, "chrome": 179, "engine": 71}},
        "truck_6x6": {"chassis": "offroad_6x6", "mudguard": "1846", "wheelFace": "", "front": "offroad_front", "cabin": "offroad_cabin", "rear": "truck6x6_rear", "wing": "none", "livery": "two_tone", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 72, "secondary": 0, "accent": 25, "trim": 0, "structure": 72, "interior": 4, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 0, "chrome": 179, "engine": 71}},
        "cyber_truck": {"chassis": "offroad_4x4", "mudguard": "1846", "wheelFace": "", "front": "cybertruck_front", "cabin": "cybertruck_cabin", "rear": "cybertruck_rear", "wing": "none", "livery": "two_tone", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 71, "secondary": 0, "accent": 72, "trim": 0, "structure": 72, "interior": 4, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 0, "chrome": 179, "engine": 71}},
        "hover_spinner": {"chassis": "parametric", "chassisParams": {"wheelbaseStuds": 10, "rideHeightPlates": 0, "axles": 2, "wheelStyle": "hover"}, "mudguard": "", "wheelFace": "", "front": "hover_front", "cabin": "hover_cabin", "rear": "hover_rear", "wing": "none", "livery": "two_tone", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "blue", "palette": {"primary": 72, "secondary": 0, "accent": 25, "trim": 0, "structure": 72, "interior": 4, "headLens": 41, "tailLens": 57, "amberLens": 57, "glass": 41, "rim": 71, "chrome": 179, "engine": 71}},
        "baja_buggy": {"chassis": "parametric", "chassisParams": {"wheelbaseStuds": 10, "rideHeightPlates": 1, "axles": 2, "wheelStyle": "offroad"}, "mudguard": "", "wheelFace": "", "front": "baja_front", "cabin": "baja_cabin", "rear": "baja_rear", "wing": "none", "livery": "two_tone", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 25, "secondary": 0, "accent": 14, "trim": 0, "structure": 72, "interior": 72, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 0, "chrome": 179, "engine": 71}},
        "semi_rig": {"chassis": "offroad_6x6", "mudguard": "1846", "wheelFace": "", "front": "rig_front", "cabin": "rig_cabin", "rear": "rig_rear", "wing": "none", "livery": "two_tone", "drive": "lhd", "hoodMod": "stock", "roofMod": "none", "glassTint": "smoke", "palette": {"primary": 4, "secondary": 15, "accent": 14, "trim": 0, "structure": 72, "interior": 19, "headLens": 47, "tailLens": 36, "amberLens": 57, "glass": 40, "rim": 71, "chrome": 179, "engine": 71}},
    }
    return json.loads(json.dumps(PRESET_MAP[preset]))


def build_and_render_synth(idx: int, raw_spec: dict[str, Any], tmp: Path, rng_seed: int) -> dict[str, Any] | None:
    rng = random.Random(rng_seed)
    if "_preset" in raw_spec:
        spec = resolve_preset_base(raw_spec["_preset"], tmp)
        for k, v in raw_spec.items():
            if k != "_preset":
                spec[k] = v
        spec["checkOverlaps"] = True
        spec["checkColours"] = True
    else:
        spec = raw_spec

    spec_p = tmp / f"s_{idx}.json"
    ldr_p = tmp / f"s_{idx}.ldr"
    png_p = tmp / f"s_{idx}.png"
    spec_p.write_text(json.dumps(spec))
    r = subprocess.run(
        [str(BM_BIN), "car8", "build", "--spec", str(spec_p), "--check-colours", "--out", str(ldr_p)],
        env=bm_env(), capture_output=True, text=True,
    )
    if r.returncode != 0 or "verdict    PASS" not in r.stdout or not ldr_p.exists():
        # Retry once with safer colour if palette hit rare restriction
        spec["palette"]["primary"] = 4 if spec["palette"]["primary"] == 323 else spec["palette"]["primary"]
        spec_p.write_text(json.dumps(spec))
        r = subprocess.run(
            [str(BM_BIN), "car8", "build", "--spec", str(spec_p), "--check-colours", "--out", str(ldr_p)],
            env=bm_env(), capture_output=True, text=True,
        )
        if r.returncode != 0 or "verdict    PASS" not in r.stdout or not ldr_p.exists():
            return None

    pcs, snot = 180, 14
    m = re.search(r"built\s+(\d+)\s+pieces", r.stdout)
    if m:
        pcs = int(m.group(1))
    sm = re.search(r"SNOT\s+(\d+)%", r.stdout, re.I)
    if sm:
        snot = int(sm.group(1))

    # Render front-3/4 thumbnail at 224x224 (CLIP ViT-B/32 native resolution!)
    shot = subprocess.run(
        [str(BMSHOT_BIN), str(ldr_p), "--out", str(png_p), "--size", "224x224", "--eye", "330,-148,-310", "--target", "0,-34,0"],
        env=bm_env(), capture_output=True,
    )
    ldr_p.unlink(missing_ok=True)
    spec_p.unlink(missing_ok=True)
    if shot.returncode != 0 or not png_p.exists():
        return None
    return {
        "png": png_p,
        "captions": generate_captions(spec, rng),
        "labels": spec_to_labels(spec),
        "pieces": pcs,
        "snot_pct": float(snot),
        "is_real": 0,
        "quality": min(1.0, 0.55 + 0.015 * snot + 0.001 * min(pcs, 250)),
    }


def render_real_moc(idx: int, v: dict[str, Any], cars8_dir: Path, tmp: Path) -> dict[str, Any] | None:
    src = cars8_dir / v["file"]
    if not src.exists():
        return None
    text = dna_extractor.read_ldraw_text(src)
    if not text or len(text) < 200:
        return None
    ldr_p = tmp / f"real_{idx}.mpd"
    png_p = tmp / f"real_{idx}.png"
    ldr_p.write_text(text, errors="ignore")
    # Auto-framed 3/4 view via bmshot (no fixed eye so any scale car fills the 224x224 frame cleanly!)
    shot = subprocess.run(
        [str(BMSHOT_BIN), str(ldr_p), "--out", str(png_p), "--size", "224x224"],
        env=bm_env(), capture_output=True, timeout=15,
    )
    ldr_p.unlink(missing_ok=True)
    if shot.returncode != 0 or not png_p.exists():
        return None

    m = dict(v.get("car8_mapping") or {})
    pal = v.get("palette") or {}
    pri = int(pal.get("primary", 4))
    if pri not in BODY_COLOUR_VOCAB:
        pri = 4
    sec = int(pal.get("secondary", 0))
    if sec not in BODY_COLOUR_VOCAB:
        sec = 0
    acc = int(pal.get("accent", 14))
    if acc not in BODY_COLOUR_VOCAB:
        acc = 14
    rim = int(pal.get("rim", 71))
    if rim not in RIM_COLOUR_VOCAB:
        rim = 71
    glass = int(pal.get("glass", 40))
    spec = {
        "chassis": m.get("chassis", "speed_champ"),
        "chassisParams": m.get("chassisParams"),
        "front": m.get("front", "supercar_front"),
        "cabin": m.get("cabin", "supercar_cabin"),
        "rear": m.get("rear", "supercar_rear"),
        "wing": m.get("wing", "gt"),
        "livery": m.get("livery", "solid"),
        "drive": "rhd" if "jdm" in v.get("genres", []) else "lhd",
        "hoodMod": m.get("hoodMod", "stock"),
        "roofMod": m.get("roofMod", "none"),
        "glassTint": {40: "smoke", 41: "blue", 46: "amber", 47: "clear"}.get(glass, "smoke"),
        "palette": {"primary": pri, "secondary": sec, "accent": acc, "rim": rim, "headLens": 47, "tailLens": 36},
    }
    label = v["label"]
    genres = ", ".join(v.get("genres", [])[:2])
    pri_name = COLOUR_NAMES.get(pri, ["painted"])[0]
    snot = float(v.get("techniques", {}).get("snot_pct", 15.0))
    pcs = int(v.get("pieces", 200))
    return {
        "png": png_p,
        "captions": [
            f"{label} {pri_name} LEGO {genres} car",
            f"master builder {label} custom MOC vehicle",
            f"{pri_name} {genres} {label}",
        ],
        "labels": spec_to_labels(spec),
        "pieces": pcs,
        "snot_pct": snot,
        "is_real": 1,
        "quality": min(1.0, 0.70 + 0.012 * snot),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Build Visual-Grounded Multimodal Dataset for CarForge-Net V4")
    ap.add_argument("--n-synth", type=int, default=900, help="Number of diverse verified Car8 V4 builds to render")
    ap.add_argument("--max-real", type=int, default=248, help="Max real cars8 MOCs to render")
    ap.add_argument("--workers", type=int, default=6, help="Parallel build+render workers")
    ap.add_argument("--cars8-dir", type=str, default=str(DEFAULT_CARS8_DIR))
    ap.add_argument("--out-dir", type=str, default=str(DEFAULT_OUT_DIR))
    ap.add_argument("--seed", type=int, default=2026)
    args = ap.parse_args()

    t0 = time.time()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="carforge_ds_"))

    print(f"[1/3] Sampling & rendering {args.n_synth} verified Car8 V4 vehicles ({args.workers} workers)...")
    synth_specs = sample_diverse_specs(args.n_synth, seed=args.seed)
    records: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(build_and_render_synth, i, s, tmp_dir, args.seed + i) for i, s in enumerate(synth_specs)]
        done = 0
        for fut in as_completed(futs):
            done += 1
            res = fut.result()
            if res is not None:
                records.append(res)
            if done % 150 == 0 or done == len(futs):
                print(f"  synth: {done}/{len(futs)} processed ({len(records)} valid, {time.time() - t0:.1f}s)")

    n_synth_ok = len(records)
    print(f"[2/3] Rendering real human master MOCs from {args.cars8_dir}...")
    dna_db = json.loads(DNA_INDEX_PATH.read_text()) if DNA_INDEX_PATH.exists() else {"vehicles": []}
    real_vehicles = dna_db.get("vehicles", [])[: args.max_real]
    cars8_dir = Path(args.cars8_dir)
    real_ok = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(render_real_moc, i, v, cars8_dir, tmp_dir) for i, v in enumerate(real_vehicles)]
        for fut in as_completed(futs):
            try:
                res = fut.result()
                if res is not None:
                    records.append(res)
                    real_ok += 1
            except Exception:
                pass
    print(f"  real MOCs rendered: {real_ok}/{len(real_vehicles)} (total records: {len(records)}, {time.time() - t0:.1f}s)")

    print("[3/3] Encoding CLIP ViT-B/32 Vision + Text embeddings on Apple Silicon MPS...")
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    clip = ClipEncoder(device=device, load_vision=True)

    img_embs = np.zeros((len(records), 512), dtype=np.float32)
    txt_embs = np.zeros((len(records), 3, 512), dtype=np.float32)
    batch_size = 64

    for start in range(0, len(records), batch_size):
        chunk = records[start : start + batch_size]
        imgs = [np.asarray(Image.open(r["png"]).convert("RGB"), dtype=np.float32) / 255.0 for r in chunk]
        img_embs[start : start + len(chunk)] = clip.encode_images(imgs, batch_size=32)
        for k in range(3):
            caps = [r["captions"][k] for r in chunk]
            _, pe = clip.encode_texts(caps, batch_size=64)
            txt_embs[start : start + len(chunk), k, :] = pe
        for r in chunk:
            r["png"].unlink(missing_ok=True)

    try:
        tmp_dir.rmdir()
    except Exception:
        pass

    label_keys = list(records[0]["labels"].keys())
    arrays: dict[str, np.ndarray] = {
        "img_emb": img_embs,
        "txt_emb": txt_embs,
        "pieces": np.array([r["pieces"] for r in records], dtype=np.float32),
        "snot_pct": np.array([r["snot_pct"] for r in records], dtype=np.float32),
        "is_real": np.array([r["is_real"] for r in records], dtype=np.int64),
        "quality": np.array([r["quality"] for r in records], dtype=np.float32),
    }
    for k in label_keys:
        arrays[f"y_{k}"] = np.array([r["labels"][k] for r in records], dtype=np.int64)

    out_npz = out_dir / "dataset_v4.npz"
    np.savez_compressed(out_npz, **arrays)
    meta = {
        "total": len(records),
        "n_synth": n_synth_ok,
        "n_real": real_ok,
        "label_keys": label_keys,
        "vocabs": {
            "chassis": CHASSIS_VOCAB, "wheelStyle": WHEEL_STYLE_VOCAB,
            "front": FRONT_VOCAB, "cabin": CABIN_VOCAB, "rear": REAR_VOCAB,
            "wing": WING_VOCAB, "livery": LIVERY_VOCAB, "hoodMod": HOOD_VOCAB,
            "roofMod": ROOF_VOCAB, "glassTint": GLASS_VOCAB, "drive": DRIVE_VOCAB,
            "headLens": HEAD_LENS_VOCAB, "tailLens": TAIL_LENS_VOCAB,
            "bodyColour": BODY_COLOUR_VOCAB, "rimColour": RIM_COLOUR_VOCAB,
        },
        "elapsed_s": round(time.time() - t0, 1),
    }
    (out_dir / "dataset_v4_meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(f"DONE: wrote {out_npz} ({len(records)} vehicles: {n_synth_ok} V4 synth + {real_ok} real MOCs) in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
