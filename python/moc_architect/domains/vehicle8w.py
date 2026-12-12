"""Flagship Domain Profile: 8-Wide Human-Grade LEGO Vehicle Architect.

Instead of hardcoding monolithic car templates or filling noisy voxels, this profile:
  1. Plans an orthogonal `VehicleSpec` (via Frontier VLM/LLM from text + optional reference photo,
     or smart offline semantic + image-color analyzer) covering proportions, windscreen, roof/rear
     silhouette, hood curvature, SNOT front/rear fascia architecture, SNOT side flank/sideblade/livery,
     exhausts, and aero wing.
  2. Synthesizes the exact matching continuous 3D `DesignTarget` mesh + voids + 6-view depth/normal maps.
  3. Compiles each semantic region cleanly into `BrickWorld` using exact `libbmcore` connectors:
     - `chassis_wheels`: rolling `3700`+`3749`+`18976`+`18977`+hubcap axles at exact target wheelbase
     - `arches`: `18974` or sleek `35789` mudguards aligned to the 8-stud grid (`X = ±60`, top studs `±50, ±70`)
     - `interior`: hollow 4-wide cockpit (`4079` seat + `3829c01` steering wheel + dashboard — NEVER solid!)
     - `doors_flank`: true sideways SNOT doors (`99780`/`99207` brackets + flush `|X|=88` smooth tiles,
       diagonal `35787` triangular liveries, or recessed `|X|=80` R8 sideblades / NACA ducts!)
     - `hood`: smooth curved/wedge/domed hood & front fenders flowing cleanly into arch & windscreen edges
     - `front_fascia`: recessed SNOT nose/grille (`99780`/`99781` + `2412b`/bars + layered trans-clear lights + splitter)
     - `greenhouse`: matched real windscreen (`65633`, `65632`, `4176`, `62360`) + flush roof + fastback/wagon/louvered/sedan rear
     - `rear_deck`: sculpted fastback C-pillars, louvered mid-engine bay, trunk deck, or wagon hatch
     - `rear_fascia`: recessed SNOT taillights (full lightbar / quad round / wedge cluster), vents, diffuser & exhausts
     - `rear_wing` & `roof_accessory`: GT wing, Countach delta wing, ducktail, lip spoiler, or RS6 roof cargo box!

Every region can be unlocked and rebuilt surgically via `rebuild_regions(...)` during Stage-4 VLM repair.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
from pathlib import Path
import re
from typing import Any

import numpy as np

from ..catalog import (
    PartCatalog,
    ROT_Y0,
    ROT_Y90,
    ROT_Y180,
    ROT_Y270,
    SNOT_FACE_ROTATIONS,
    pose_matrix,
    resolve_color,
)
from ..human_primitives import (
    build_flush_c_pillars,
    build_studless_door_sill,
    place_human_canopy,
    solve_hinged_fastback_fit,
)
from ..human_study import HumanDesignKB, HumanDesignProfile
from ..motifs import MotifAtlas
from ..skeleton import BrickWorld, TILE_LENGTHS_1W, decompose_stud_span, fill_plate_layer
from ..surface_solver import (
    build_sculpted_top_strip,
    graft_best_human_motif,
    mount_on_snot_face,
    place_snot_bracket_rail,
    try_graft_motif,
)
from ..target import (
    DesignTarget,
    SurfaceRegion,
    VoidBox,
    analyze_reference_image,
    box_triangles,
    compute_triangle_normals,
    loft_section_triangles,
)
from ..vlm import VLMClient


@dataclass
class VehicleSpec:
    title: str = "Custom 8-Wide GT"
    archetype: str = "supercar"           # supercar, wedge_80s, gt_fastback, wagon_avant, touring_sedan, muscle, roadster
    # Exact proportions (studs; wheelbase is even so both arches land cleanly on stud grid!)
    wheelbase_studs: int = 12             # 10, 12, or 14
    front_overhang_studs: int = 4         # 3, 4, or 5
    rear_overhang_studs: int = 4          # 3, 4, or 5
    arch_style: str = "low_sleek"         # "low_sleek" (35789) or "standard" (18974)
    rim_style: str = "5spoke"             # "5spoke" (24308a), "turbine" (29117b), "mesh" (18978a)
    # Greenhouse & roof silhouette
    windscreen: str = "curved_modern"     # "wedge_low" (65633), "curved_modern" (65632), "upright_classic" (4176), "roadster_low" (62360)
    cabin_shift_studs: int = 0            # -1 (cab-forward mid-engine), 0 (balanced), +1 (long-hood GT/muscle)
    roof_style: str = "mid_engine_louvered"  # "mid_engine_louvered", "fastback_teardrop", "wagon_avant", "three_box_sedan", "convertible"
    roof_color_role: str = "primary"      # "primary", "secondary", "trim"
    roof_accessory: str = "none"          # "none", "cargo_box", "roof_scoop", "lightbar"
    # Hood & nose
    hood_profile: str = "sleek_taper"     # "razor_wedge", "curved_drop", "power_dome", "sleek_taper", "flat_classic"
    hood_detail: str = "none"             # "none", "center_stripe", "v_accent", "hood_vents", "intake_scoop"
    grille_style: str = "wide_chin_intake"  # "singleframe_hex", "twin_kidney", "wide_chin_intake", "chin_slots", "classic_mesh", "split_aero"
    grille_recess: bool = True            # True = deep 8-LDU recessed grille pocket behind bumper lip
    headlight_style: str = "sleek_drl"    # "round_porsche", "sleek_drl", "popup_hidden", "quad_classic"
    splitter_style: str = "thin_lip"      # "none", "thin_lip", "race_splitter", "bumper_bar"
    # SNOT side flanks
    flank_style: str = "clean_sculpted"   # "clean_sculpted", "r8_sideblade", "naca_duct", "geometric_camo", "classic_trim"
    mirrors: bool = True
    # Rear fascia & aero
    taillight_style: str = "full_lightbar"  # "full_lightbar", "quad_round", "wedge_cluster", "classic_rect"
    exhaust_style: str = "quad_outer"     # "dual_outer", "quad_outer", "center_twin", "hidden"
    wing_style: str = "none"              # "none", "ducktail", "gt_wing", "delta_wedge_wing", "lip_spoiler"
    # LDraw color palette (names or integer codes)
    palette: dict[str, int] = field(default_factory=lambda: {
        "primary": 15,      # White
        "secondary": 0,     # Black
        "accent": 4,        # Red
        "trim": 0,          # Black
        "dark": 72,         # Dark Bluish Gray
        "glass": 40,        # Trans-Black
        "headlight": 47,    # Trans-Clear
        "taillight": 36,    # Trans-Red
        "indicator": 57,    # Trans-Orange
        "interior": 72,     # Dark Bluish Gray
        "metallic": 179,    # Flat Silver
        "wheel": 179,       # Flat Silver
    })

    def normalized(self) -> VehicleSpec:
        self.wheelbase_studs = 10 if self.wheelbase_studs <= 10 else (14 if self.wheelbase_studs >= 14 else 12)
        self.front_overhang_studs = max(3, min(5, int(self.front_overhang_studs)))
        self.rear_overhang_studs = max(3, min(5, int(self.rear_overhang_studs)))
        self.cabin_shift_studs = max(-1, min(1, int(self.cabin_shift_studs)))
        pal = {
            "primary": 15, "secondary": 0, "accent": 4, "trim": 0, "dark": 72,
            "glass": 40, "headlight": 47, "taillight": 36, "indicator": 57,
            "interior": 72, "metallic": 179, "wheel": 179,
        }
        for k, v in (self.palette or {}).items():
            pal[k] = resolve_color(v)
        self.palette = pal
        return self

    def col(self, role: str, fallback: str = "primary") -> int:
        return int(self.palette.get(role, self.palette.get(fallback, 71)))


VLM_VEHICLE_PLANNER_SYSTEM = """You are a world-class LEGO Speed Champions (8-stud-wide) Master Builder and automotive industrial designer.
Given a user's vehicle prompt (and optional reference image), output an exact, faithful `VehicleSpec` JSON object so the compiled LEGO MOC captures the subject's UNMISTAKABLE silhouette, proportions, roofline, nose, side flanks, rear end, and colors.

Choose from ONLY these exact valid enum values:
- archetype: "supercar" | "wedge_80s" | "gt_fastback" | "wagon_avant" | "touring_sedan" | "muscle" | "roadster"
- wheelbase_studs: 10 | 12 | 14 (10=compact rally/E30/911/Stratos, 12=supercar/GT/R8/Countach/Mustang/RS6, 14=long cruiser)
- front_overhang_studs: 3 | 4 | 5
- rear_overhang_studs: 3 | 4 | 5
- arch_style: "low_sleek" | "standard"
- rim_style: "5spoke" | "turbine" | "mesh"
- windscreen: "wedge_low" (Countach/F40/Ford GT/Stratos) | "curved_modern" (R8/911/Ferrari/Corvette/Aston) | "upright_classic" (RS6 wagon/BMW E30/Mustang/sedan/SUV) | "roadster_low" (convertible/spyder)
- cabin_shift_studs: -1 (cab-forward mid-engine) | 0 (balanced) | 1 (long-hood front-engine GT/muscle)
- roof_style: "mid_engine_louvered" | "fastback_teardrop" | "wagon_avant" | "three_box_sedan" | "convertible"
- roof_color_role: "primary" | "secondary" | "trim"
- roof_accessory: "none" | "cargo_box" | "roof_scoop" | "lightbar"
- hood_profile: "razor_wedge" | "curved_drop" | "power_dome" | "sleek_taper" | "flat_classic"
- hood_detail: "none" | "center_stripe" | "v_accent" | "hood_vents" | "intake_scoop"
- grille_style: "singleframe_hex" | "twin_kidney" | "wide_chin_intake" | "chin_slots" | "classic_mesh" | "split_aero"
- grille_recess: true | false
- headlight_style: "round_porsche" | "sleek_drl" | "popup_hidden" | "quad_classic"
- splitter_style: "none" | "thin_lip" | "race_splitter" | "bumper_bar"
- flank_style: "clean_sculpted" | "r8_sideblade" | "naca_duct" | "geometric_camo" | "classic_trim"
- mirrors: true | false
- taillight_style: "full_lightbar" | "quad_round" | "wedge_cluster" | "classic_rect"
- exhaust_style: "dual_outer" | "quad_outer" | "center_twin" | "hidden"
- wing_style: "none" | "ducktail" | "gt_wing" | "delta_wedge_wing" | "lip_spoiler"
- palette: object with keys "primary", "secondary", "accent", "trim", "wheel", "interior" using standard LEGO color names (e.g. "white", "red", "yellow", "dark_blue", "dark_bluish_gray", "light_bluish_gray", "black", "orange", "lime", "dark_green", "dark_azure", "pearl_gold", "flat_silver", "dark_red", "sand_blue").

Match the SPECIFIC real-world car accurately! Do not default to generic choices."""


def _find_earliest_color(text: str) -> int | None:
    tl = text.lower()
    checks = [
        ("british racing green", 288), ("dark green", 288), ("forest green", 288),
        ("dark blue", 272), ("navy", 272), ("midnight blue", 272),
        ("dark red", 320), ("crimson", 320), ("burgundy", 320),
        ("dark azure", 321), ("miami blue", 321), ("riviera blue", 321), ("light blue", 212),
        ("dark gray", 72), ("dark grey", 72), ("gunmetal", 148), ("charcoal", 72), ("nardo", 71),
        ("light gray", 71), ("silver", 179), ("white", 15), ("black", 0),
        ("red", 4), ("yellow", 14), ("orange", 25), ("lime", 27), ("green", 2),
        ("blue", 1), ("purple", 85), ("gold", 297), ("tan", 19),
    ]
    best_pos = 10**9
    best_len = 0
    best_code: int | None = None
    for kw, code in checks:
        m = re.search(rf"\b{re.escape(kw)}\b", tl)
        if m is not None:
            pos = m.start()
            # Prefer earliest match; on ties prefer longer multi-word color ("dark blue" over "blue")
            if pos < best_pos or (pos == best_pos and len(kw) > best_len):
                best_pos = pos
                best_len = len(kw)
                best_code = code
    return best_code


def _detect_color_from_prompt(text: str) -> int | None:
    """Detect primary body color from the main subject clause (before 'with ...' trim/stripe clauses)."""
    tl = text.lower()
    head = re.split(r"\bwith\b", tl, maxsplit=1)[0]
    col = _find_earliest_color(head)
    if col is not None:
        return col
    return _find_earliest_color(tl)


def _detect_accent_color_from_prompt(text: str) -> int | None:
    """Detect accent / stripe color mentioned in a 'with ... stripe/accent/livery' clause."""
    tl = text.lower()
    parts = re.split(r"\bwith\b", tl, maxsplit=1)
    if len(parts) < 2:
        return None
    tail = parts[1]
    for phrase in ("stripe", "accent", "livery", "camo"):
        idx = tail.find(phrase)
        if idx > 0:
            col = _find_earliest_color(tail[max(0, idx - 32) : idx])
            if col is not None:
                return col
    return None


def _offline_plan_vehicle_spec(prompt: str, image_path: Path | None = None) -> VehicleSpec:
    """High-craft deterministic semantic + image-color planner when no live VLM is active."""
    pl = prompt.lower()
    spec = VehicleSpec(title=prompt.strip()[:60] or "Custom 8-Wide MOC")

    # Archetype & defining features matched faithfully from automotive semantics
    if any(k in pl for k in ("countach", "diablo", "wedge", "stratos", "f40", "esprit", "testarossa")):
        spec.archetype = "wedge_80s"
        spec.wheelbase_studs = 12
        spec.front_overhang_studs = 4
        spec.rear_overhang_studs = 4
        spec.arch_style = "low_sleek"
        spec.rim_style = "5spoke"
        spec.windscreen = "wedge_low"
        spec.cabin_shift_studs = -1
        spec.roof_style = "mid_engine_louvered"
        spec.hood_profile = "razor_wedge"
        spec.grille_style = "chin_slots"
        spec.headlight_style = "popup_hidden"
        spec.splitter_style = "thin_lip"
        spec.flank_style = "naca_duct"
        spec.taillight_style = "wedge_cluster"
        spec.exhaust_style = "quad_outer"
        spec.wing_style = "delta_wedge_wing" if "wing" in pl or "countach" in pl or "f40" in pl else "none"
        spec.palette["primary"] = 15 if "countach" in pl else (4 if "f40" in pl else 14)
        spec.palette["wheel"] = 15 if "countach" in pl else 297
        spec.palette["interior"] = 4 if "countach" in pl else 72
    elif any(k in pl for k in ("r8", "audi r8", "huracan", "gallardo")):
        spec.archetype = "supercar"
        spec.wheelbase_studs = 12
        spec.front_overhang_studs = 3
        spec.rear_overhang_studs = 4
        spec.arch_style = "low_sleek"
        spec.rim_style = "5spoke"
        spec.windscreen = "curved_modern"
        spec.cabin_shift_studs = -1
        spec.roof_style = "mid_engine_louvered"
        spec.hood_profile = "sleek_taper"
        spec.grille_style = "singleframe_hex"
        spec.headlight_style = "sleek_drl"
        spec.splitter_style = "thin_lip"
        spec.flank_style = "r8_sideblade"
        spec.taillight_style = "full_lightbar"
        spec.exhaust_style = "dual_outer"
        spec.wing_style = "lip_spoiler"
        spec.palette["primary"] = 15
        spec.palette["secondary"] = 0
        spec.palette["wheel"] = 72
    elif any(k in pl for k in ("rs6", "avant", "wagon", "estate", "shooting brake")):
        spec.archetype = "wagon_avant"
        spec.wheelbase_studs = 12
        spec.front_overhang_studs = 4
        spec.rear_overhang_studs = 4
        spec.arch_style = "standard"
        spec.rim_style = "turbine"
        spec.windscreen = "upright_classic"
        spec.cabin_shift_studs = 0
        spec.roof_style = "wagon_avant"
        spec.roof_color_role = "primary"
        spec.roof_accessory = "cargo_box" if ("box" in pl or "rs6" in pl or "avant" in pl or "dtm" in pl) else "none"
        spec.hood_profile = "flat_classic"
        spec.hood_detail = "v_accent" if ("camo" in pl or "dtm" in pl or "rs6" in pl) else "none"
        spec.grille_style = "singleframe_hex"
        spec.headlight_style = "sleek_drl"
        spec.splitter_style = "race_splitter"
        spec.flank_style = "geometric_camo" if ("camo" in pl or "dtm" in pl or "rs6" in pl) else "clean_sculpted"
        spec.taillight_style = "full_lightbar"
        spec.exhaust_style = "dual_outer"
        spec.wing_style = "lip_spoiler"
        spec.palette["primary"] = 72
        spec.palette["secondary"] = 71
        spec.palette["accent"] = 4
        spec.palette["wheel"] = 0
    elif any(k in pl for k in ("911", "porsche", "carrera", "992", "997")) or re.search(r"\bgt3\b", pl):
        spec.archetype = "gt_fastback"
        spec.wheelbase_studs = 10
        spec.front_overhang_studs = 4
        spec.rear_overhang_studs = 4
        spec.arch_style = "standard"
        spec.rim_style = "mesh"
        spec.windscreen = "curved_modern"
        spec.cabin_shift_studs = 0
        spec.roof_style = "fastback_teardrop"
        spec.roof_color_role = "primary"
        spec.hood_profile = "curved_drop"
        spec.hood_detail = "none"
        spec.grille_style = "wide_chin_intake"
        spec.headlight_style = "round_porsche"
        spec.splitter_style = "race_splitter" if "gt3" in pl or "rs" in pl else "thin_lip"
        spec.flank_style = "clean_sculpted"
        spec.taillight_style = "full_lightbar"
        spec.exhaust_style = "center_twin" if "gt3" in pl else "quad_outer"
        spec.wing_style = "gt_wing" if ("gt3" in pl or "rs" in pl or "wing" in pl) else "ducktail"
        spec.palette["primary"] = 15 if "gt3" in pl else 4
        spec.palette["accent"] = 4
        spec.palette["wheel"] = 0 if "gt3" in pl else 179
    elif any(k in pl for k in ("bmw", "m3", "e30", "2002", "skyline", "gtr", "r32", "r34", "sedan", "civic")):
        spec.archetype = "touring_sedan"
        spec.wheelbase_studs = 10
        spec.front_overhang_studs = 4
        spec.rear_overhang_studs = 4
        spec.arch_style = "standard"
        spec.rim_style = "mesh"
        spec.windscreen = "upright_classic"
        spec.cabin_shift_studs = 0
        spec.roof_style = "three_box_sedan"
        spec.roof_color_role = "primary"
        spec.hood_profile = "flat_classic"
        spec.grille_style = "twin_kidney" if ("bmw" in pl or "m3" in pl or "e30" in pl or "2002" in pl) else "classic_mesh"
        spec.headlight_style = "quad_classic"
        spec.splitter_style = "bumper_bar"
        spec.flank_style = "classic_trim"
        spec.taillight_style = "classic_rect" if "bmw" in pl or "e30" in pl else "quad_round"
        spec.exhaust_style = "dual_outer"
        spec.wing_style = "lip_spoiler" if ("m3" in pl or "gtr" in pl) else "none"
        spec.palette["primary"] = 4 if "m3" in pl or "e30" in pl else 25
        spec.palette["secondary"] = 0
        spec.palette["wheel"] = 179
    elif any(k in pl for k in ("mustang", "camaro", "challenger", "charger", "muscle", "gt500", "gt350", "shelby")):
        spec.archetype = "muscle"
        spec.wheelbase_studs = 12
        spec.front_overhang_studs = 4
        spec.rear_overhang_studs = 4
        spec.arch_style = "standard"
        spec.rim_style = "5spoke"
        spec.windscreen = "upright_classic"
        spec.cabin_shift_studs = 1
        spec.roof_style = "fastback_teardrop"
        spec.hood_profile = "power_dome"
        spec.hood_detail = "center_stripe"
        spec.grille_style = "classic_mesh"
        spec.headlight_style = "quad_classic"
        spec.splitter_style = "thin_lip"
        spec.flank_style = "clean_sculpted"
        spec.taillight_style = "classic_rect"
        spec.exhaust_style = "quad_outer"
        spec.wing_style = "ducktail"
        spec.palette["primary"] = 272
        spec.palette["accent"] = 15
        spec.palette["wheel"] = 179
    elif any(k in pl for k in ("roadster", "convertible", "spyder", "spider", "miata", "s2000")):
        spec.archetype = "roadster"
        spec.wheelbase_studs = 10
        spec.front_overhang_studs = 4
        spec.rear_overhang_studs = 3
        spec.arch_style = "low_sleek"
        spec.windscreen = "roadster_low"
        spec.cabin_shift_studs = 1
        spec.roof_style = "convertible"
        spec.hood_profile = "curved_drop"
        spec.grille_style = "classic_mesh"
        spec.headlight_style = "sleek_drl"
        spec.flank_style = "clean_sculpted"
        spec.taillight_style = "quad_round"
        spec.exhaust_style = "dual_outer"
        spec.wing_style = "none"
        spec.palette["primary"] = 4
    elif any(k in pl for k in ("ferrari", "corvette", "c8", "mclaren", "ford gt", "hypercar", "supercar")):
        spec.archetype = "supercar"
        spec.wheelbase_studs = 12
        spec.front_overhang_studs = 4
        spec.rear_overhang_studs = 4
        spec.arch_style = "low_sleek"
        spec.rim_style = "5spoke"
        spec.windscreen = "curved_modern"
        spec.cabin_shift_studs = -1
        spec.roof_style = "mid_engine_louvered"
        spec.hood_profile = "sleek_taper"
        spec.hood_detail = "hood_vents"
        spec.grille_style = "split_aero"
        spec.headlight_style = "sleek_drl"
        spec.splitter_style = "race_splitter"
        spec.flank_style = "naca_duct"
        spec.taillight_style = "quad_round"
        spec.exhaust_style = "quad_outer"
        spec.wing_style = "gt_wing" if "wing" in pl or "gt" in pl else "lip_spoiler"
        spec.palette["primary"] = 4 if "ferrari" in pl else (321 if "c8" in pl or "corvette" in pl else 25)
    elif any(k in pl for k in ("aston", "db9", "db11", "vantage", "jaguar", "grand tourer", "gt")):
        spec.archetype = "gt_fastback"
        spec.wheelbase_studs = 12
        spec.front_overhang_studs = 4
        spec.rear_overhang_studs = 4
        spec.arch_style = "low_sleek"
        spec.rim_style = "turbine"
        spec.windscreen = "curved_modern"
        spec.cabin_shift_studs = 1
        spec.roof_style = "fastback_teardrop"
        spec.hood_profile = "power_dome"
        spec.grille_style = "classic_mesh"
        spec.headlight_style = "sleek_drl"
        spec.flank_style = "clean_sculpted"
        spec.taillight_style = "full_lightbar"
        spec.exhaust_style = "dual_outer"
        spec.wing_style = "lip_spoiler"
        spec.palette["primary"] = 288
        spec.palette["wheel"] = 179

    # Explicit color override from reference image or text prompt
    if image_path is not None and image_path.exists():
        img_info = analyze_reference_image(image_path)
        spec.palette["primary"] = img_info["primary"]
        spec.palette["secondary"] = img_info["secondary"]
        spec.palette["accent"] = img_info["accent"]

    prompt_col = _detect_color_from_prompt(prompt)
    if prompt_col is not None:
        spec.palette["primary"] = prompt_col
        if prompt_col == 0:
            spec.palette["secondary"] = 72
            spec.palette["trim"] = 72
        elif prompt_col == 15:
            spec.palette["secondary"] = 0
    acc_col = _detect_accent_color_from_prompt(prompt)
    if acc_col is not None:
        spec.palette["accent"] = acc_col
    # Classic chrome/silver trim (grille, window surrounds, bumper bar) and tan cabins.
    if any(k in pl for k in ("chrome", "silver", "metallic")):
        spec.palette["trim"] = 179
        spec.palette["metallic"] = 179
    if any(k in pl for k in ("tan interior", "beige interior", "cream interior", "tan seats")):
        spec.palette["interior"] = 19

    if "wing" in pl and spec.wing_style == "none":
        spec.wing_style = "gt_wing"
    if "wingless" in pl or "no wing" in pl:
        spec.wing_style = "none"
    if "stripe" in pl:
        spec.hood_detail = "center_stripe"
    if "sideblade" in pl:
        spec.flank_style = "r8_sideblade"
    if "roof box" in pl or "cargo" in pl:
        spec.roof_accessory = "cargo_box"

    return spec.normalized()


def plan_vehicle_spec(
    prompt: str,
    image_path: Path | None = None,
    vlm: VLMClient | None = None,
    *,
    human_kb: HumanDesignKB | None = None,
    study_profile: HumanDesignProfile | None = None,
    exclude_sources: tuple[str, ...] = (),
) -> VehicleSpec:
    """Plan a subject-specific `VehicleSpec` grounded in learned real human MOC precedents & VLM reasoning."""
    base = _offline_plan_vehicle_spec(prompt, image_path)

    # If the user explicitly supplied a human MOC via `--study`, inherit its proportions/archetype/palette
    # whenever the user prompt did not already override them!
    if study_profile is not None:
        if study_profile.wheelbase_studs in (10, 12, 14):
            base.wheelbase_studs = study_profile.wheelbase_studs
        if study_profile.windscreen_part == "65633":
            base.windscreen = "wedge_low"
        elif study_profile.windscreen_part == "65632":
            base.windscreen = "curved_modern"
        elif study_profile.windscreen_part == "4176":
            base.windscreen = "upright_classic"
        elif study_profile.windscreen_part == "62360":
            base.windscreen = "roadster_low"
        if _detect_color_from_prompt(prompt) is None and (image_path is None or not image_path.exists()):
            base.palette["primary"] = study_profile.primary_color
            base.palette["secondary"] = study_profile.secondary_color
            base.palette["accent"] = study_profile.accent_color
        base = base.normalized()

    if vlm is None or not vlm.is_live:
        return base

    img_note = ""
    images = []
    if image_path is not None and image_path.exists():
        img_info = analyze_reference_image(image_path)
        img_note = f"\nReference image color hint (LDraw codes): {img_info}"
        images.append(image_path)

    human_brief = ""
    if human_kb is not None or study_profile is not None:
        precedents = (
            human_kb.retrieve_precedents(prompt, archetype=base.archetype, exclude_terms=exclude_sources, limit=3)
            if human_kb is not None
            else []
        )
        kb_use = human_kb if human_kb is not None else HumanDesignKB()
        brief_txt = kb_use.format_vlm_design_brief(prompt, precedents, domain="vehicle8w", extra_study=study_profile)
        if brief_txt:
            human_brief = f"\n\n{brief_txt}\n"

    user_msg = (
        f"Design an authentic 8-stud-wide LEGO Speed Champions MOC for:\n"
        f"Prompt: {prompt}\n{img_note}{human_brief}\n"
        f"Apply real human master-builder proportions, SNOT sculpting, and clean surfaces.\n"
        f"Return a JSON object with all VehicleSpec fields tuned specifically to this car."
    )
    try:
        raw = vlm.complete_json(VLM_VEHICLE_PLANNER_SYSTEM, user_msg, images=images)
        merged = asdict(base)
        for k, v in raw.items():
            if k == "palette" and isinstance(v, dict):
                merged["palette"].update(v)
            elif k in merged and v is not None:
                merged[k] = v
        return VehicleSpec(**merged).normalized()
    except Exception:
        return base


# ---------------------------------------------------------------------------
# Continuous 3D Vehicle DesignTarget Synthesis (for Multiview Scoring & Preview)
# ---------------------------------------------------------------------------

def synthesize_vehicle_target(spec: VehicleSpec, prompt: str = "", image_path: Path | None = None) -> DesignTarget:
    """Build a crisp subject-faithful 3D triangle mesh + voids + SurfaceRegions matching `spec`."""
    spec.normalized()
    half_wb = 0.5 * spec.wheelbase_studs * 20.0
    z_f = -half_wb
    z_r = +half_wb
    z_nose = z_f - spec.front_overhang_studs * 20.0
    z_tail = z_r + spec.rear_overhang_studs * 20.0

    # Key Y elevations (LDraw Y-down: Y = 0 is ground!)
    y_floor = -16.0
    y_belt = -64.0 if spec.arch_style == "low_sleek" else -72.0
    if spec.windscreen == "wedge_low":
        y_roof = y_belt - 32.0
    elif spec.windscreen == "curved_modern":
        y_roof = y_belt - 40.0
    elif spec.windscreen == "upright_classic":
        y_roof = y_belt - 48.0
    else:
        y_roof = y_belt - 24.0

    # Longitudinal profile curves tailored to archetype!
    z_cab_f = -40.0 + spec.cabin_shift_studs * 20.0
    z_cab_r = z_cab_f + (120.0 if spec.roof_style == "wagon_avant" else 80.0)
    z_cab_r = min(z_cab_r, z_tail - 20.0)

    if spec.hood_profile == "razor_wedge":
        y_nose_top = -32.0
        y_hood_mid = -52.0
    elif spec.hood_profile == "curved_drop":
        y_nose_top = -40.0
        y_hood_mid = -58.0
    elif spec.hood_profile == "flat_classic":
        y_nose_top = -56.0
        y_hood_mid = y_belt + 4.0
    else:
        y_nose_top = -44.0
        y_hood_mid = y_belt + 8.0

    if spec.roof_style == "wagon_avant":
        y_tail_top = y_roof + 8.0
    elif spec.roof_style == "fastback_teardrop":
        y_tail_top = y_belt + 4.0
    elif spec.roof_style == "convertible":
        y_tail_top = y_belt
    else:
        y_tail_top = y_belt - 4.0

    z_slices = [z_nose, z_f, z_cab_f, z_cab_f + 35.0, z_cab_r, z_r, z_tail]
    hws = [78.0, 88.0, 86.0, 84.0, 86.0, 88.0, 80.0]
    y_bots = [y_floor] * len(z_slices)
    y_tops = [
        y_nose_top,
        y_hood_mid,
        y_belt,
        y_roof,
        y_roof if spec.roof_style in ("wagon_avant", "three_box_sedan") else (y_roof + 8.0),
        y_tail_top,
        y_tail_top + 10.0,
    ]
    th = [6.0, 4.0, 12.0, 22.0, 22.0, 8.0, 8.0]

    body_tris = loft_section_triangles(z_slices, hws, y_bots, y_tops, th)
    tris_list = [body_tris]
    cols_list = [np.full(len(body_tris), spec.col("primary"), dtype=np.int32)]
    zones_list = [np.zeros(len(body_tris), dtype=np.int32)]
    zone_names = ["body", "wheels", "glass", "wing", "grille"]

    # Add 4 wheels
    for sx in (-78.0, 78.0):
        for wz in (z_f, z_r):
            wt = box_triangles((sx - 14.0, -60.0, wz - 30.0), (sx + 14.0, 0.0, wz + 30.0))
            tris_list.append(wt)
            cols_list.append(np.full(len(wt), 0, dtype=np.int32))
            zones_list.append(np.full(len(wt), 1, dtype=np.int32))

    # Add rear wing volume if requested
    if spec.wing_style in ("gt_wing", "delta_wedge_wing"):
        wing_y = y_roof + (8.0 if spec.wing_style == "delta_wedge_wing" else 0.0)
        wt = box_triangles((-80.0, wing_y - 8.0, z_tail - 25.0), (80.0, wing_y, z_tail))
        tris_list.append(wt)
        cols_list.append(np.full(len(wt), spec.col("primary" if spec.wing_style == "delta_wedge_wing" else "trim"), dtype=np.int32))
        zones_list.append(np.full(len(wt), 3, dtype=np.int32))

    tris = np.concatenate(tris_list, axis=0)
    cols = np.concatenate(cols_list, axis=0)
    zones = np.concatenate(zones_list, axis=0)
    lo = tris.reshape(-1, 3).min(axis=0)
    hi = tris.reshape(-1, 3).max(axis=0)

    # Explicit negative-space voids: 4 wheel sweep cylinders + hollow interior cockpit!
    voids = [
        VoidBox("wheel_fl", (-96.0, -61.0, z_f - 31.0), (-62.0, 0.0, z_f + 31.0), kind="wheel"),
        VoidBox("wheel_fr", (62.0, -61.0, z_f - 31.0), (96.0, 0.0, z_f + 31.0), kind="wheel"),
        VoidBox("wheel_rl", (-96.0, -61.0, z_r - 31.0), (-62.0, 0.0, z_r + 31.0), kind="wheel"),
        VoidBox("wheel_rr", (62.0, -61.0, z_r - 31.0), (96.0, 0.0, z_r + 31.0), kind="wheel"),
        VoidBox("cockpit_hollow", (-39.0, y_roof + 8.0, z_cab_f + 12.0), (39.0, -25.0, z_cab_f + 68.0), kind="interior"),
    ]

    regions = [
        SurfaceRegion("front_fascia", "front", (-88.0, y_belt, z_nose - 12.0), (88.0, -8.0, z_f - 30.0), priority=1, motif_role="grille"),
        SurfaceRegion("hood", "up", (-80.0, y_belt - 16.0, z_nose), (80.0, y_floor, z_cab_f), priority=2),
        SurfaceRegion("doors_flank", "left", (-90.0, y_belt, z_f + 40.0), (90.0, -8.0, z_r - 40.0), priority=3, motif_role="side_flank"),
        SurfaceRegion("greenhouse", "hero", (-70.0, y_roof - 16.0, z_cab_f - 20.0), (70.0, y_belt, z_r + 20.0), priority=4),
        SurfaceRegion("rear_deck", "up", (-80.0, y_roof, z_cab_f + 50.0), (80.0, y_floor, z_tail), priority=5),
        SurfaceRegion("rear_fascia", "rear", (-88.0, y_belt, z_r + 30.0), (88.0, -8.0, z_tail + 12.0), priority=6, motif_role="taillight"),
        SurfaceRegion("rear_wing", "angled", (-88.0, y_roof - 24.0, z_tail - 40.0), (88.0, y_belt, z_tail + 12.0), priority=7, motif_role="spoiler"),
        SurfaceRegion("roof_accessory", "up", (-60.0, y_roof - 32.0, z_cab_f), (60.0, y_roof, z_r), priority=8),
    ]

    tgt = DesignTarget(
        title=spec.title,
        prompt=prompt or spec.title,
        domain="vehicle8w",
        symmetric_x=True,
        palette=dict(spec.palette),
        bbox_lo=lo,
        bbox_hi=hi,
        triangles=tris,
        tri_normals=compute_triangle_normals(tris),
        tri_colors=cols,
        tri_zones=zones,
        zone_names=zone_names,
        voids=voids,
        regions=regions,
        design_spec=asdict(spec),
        reference_image=image_path,
    )
    tgt.build_views(cell=2.0)
    return tgt


# ---------------------------------------------------------------------------
# Exact LDraw Region Compilers (Clean, Zero-Overlap, 1-Group, SNOT + Sculpted!)
# ---------------------------------------------------------------------------

def _geometry_frame(spec: VehicleSpec) -> dict[str, float]:
    """Derive all exact coupled LDraw coordinates from `spec` (guarantees zero seam steps!)."""
    half_wb = 0.5 * spec.wheelbase_studs * 20.0  # 100, 120, or 140
    z_f = -half_wb
    z_r = +half_wb
    z_nose = z_f - spec.front_overhang_studs * 20.0
    z_tail = z_r + spec.rear_overhang_studs * 20.0
    # Floor plate sits at bottom Y = -8, top Y = -16 (1 plate = 8 LDU ground clearance)
    # 3700 Technic axle bricks sit at bottom Y = -16, top Y = -40 (hole at Y = -30 -> tire bottom = 0.0!)
    # Arches (18974 or 35789) mount directly onto 3700 top at Y = -40 (anti-studs at local +32 -> origin Y = -72!)
    # Arch top studs are at Y = -72 (inner/outer center 2 studs) and Y = -64 (outer front/rear ends) and Y = -48 (inner ends)!
    y_floor_bot = -8.0
    y_floor_top = -16.0
    y_axle_top = -40.0
    y_arch_top = -72.0
    # Lower beltline for doors/flanks: top of door wall aligns cleanly at Y = -64 (or -72 with curved top cap!)
    y_door_top = -64.0 if spec.arch_style == "low_sleek" else -72.0

    # Windscreen mounting Z (aligned cleanly on 20-LDU stud grid!)
    # Between front arch (ends at z_f + 40) and rear arch (starts at z_r - 40)
    z_between_f = z_f + 40.0
    z_between_r = z_r - 40.0
    z_mid = 0.5 * (z_between_f + z_between_r)
    # Snap windscreen front base to stud boundary
    z_ws_base = round((z_f + 40.0 + spec.cabin_shift_studs * 20.0) / 20.0) * 20.0
    # Ensure windscreen never runs forward over the front axle center
    z_ws_base = max(z_f + 20.0, min(z_r - 80.0, z_ws_base))

    # Windscreen base plate shelf sits at Y = -64 (1 plate below arch top -72 -> sleek low-slung Speed Champions cabin!)
    # Real human Speed Champions windscreens:
    #   - wedge_low:       `65633` (bare flush wedge canopy, top = -96, ZERO lid on top!)
    #   - curved_modern:   `65632` + `69729` (2x6 tile seated INSIDE recessed channel, top = -104, 100% flush!)
    #   - upright_classic: `92583` (curved 6x3x2 Speed Champions windscreen, top stud = -112, flush roof tile = -120!)
    #   - roadster_low:    `62360` (low open roadster windscreen)
    y_ws_base = -64.0
    if spec.windscreen == "wedge_low":
        ws_part, ws_h, ws_len = "65633", 32.0, 120.0
    elif spec.windscreen == "curved_modern":
        ws_part, ws_h, ws_len = "65632", 32.0, 120.0
    elif spec.windscreen == "upright_classic":
        ws_part, ws_h, ws_len = "92583", 48.0, 60.0
    else:
        ws_part, ws_h, ws_len = "62360", 24.0, 60.0

    return {
        "z_f": z_f,
        "z_r": z_r,
        "z_nose": z_nose,
        "z_tail": z_tail,
        "z_between_f": z_between_f,
        "z_between_r": z_between_r,
        "y_floor_bot": y_floor_bot,
        "y_floor_top": y_floor_top,
        "y_axle_top": y_axle_top,
        "y_arch_top": y_arch_top,
        "y_door_top": y_door_top,
        "z_ws_base": z_ws_base,
        "y_ws_base": y_ws_base,
        "ws_part": ws_part,
        "ws_h": ws_h,
        "ws_len": ws_len,
        "y_roof_top": y_ws_base - ws_h,
    }


def _install_wheel_unit(
    world: BrickWorld,
    sx: float,
    z_axle: float,
    rim_color: int,
    rim_style: str,
    chassis_brick_idx: int,
) -> bool:
    """Mate `3749` axle pin -> `18976` wheel -> `18977` tire -> real hubcap onto `3700` at `(sx, z_axle)`."""
    eng = world.engine
    cat = world.catalog
    c_pin = eng.candidates("3749", [chassis_brick_idx], max_out=32, filter_collisions=True)
    # Pick the exact symmetric pin + wheel pose whose tire sits cleanly at |X| in [65..93] and Y in [-60..0]
    best_combo = None
    for k in range(len(c_pin["matrices"])):
        mp = c_pin["matrices"][k]
        pwb = cat.world_bbox("3749", mp)
        if abs(pwb[5] - pwb[2]) > 20.0:
            continue
        cp = world.checkpoint()
        ip = world.try_place("3749", 71, mp, "wheels")
        if ip is None:
            continue
        c_wh = eng.candidates("18976", [ip], max_out=32, filter_collisions=True)
        for j in range(len(c_wh["matrices"])):
            mw = c_wh["matrices"][j]
            wwb = cat.world_bbox("18976", mw)
            inner_x = wwb[0] if sx > 0 else -wwb[3]
            outer_x = wwb[3] if sx > 0 else -wwb[0]
            if inner_x < 55.0 or outer_x > 95.0:
                continue
            cp2 = world.checkpoint()
            iw = world.try_place("18976", rim_color, mw, "wheels")
            if iw is None:
                continue
            c_ty = eng.candidates("18977", [iw], max_out=16, filter_collisions=True)
            for t in range(len(c_ty["matrices"])):
                mt = c_ty["matrices"][t]
                twb = cat.world_bbox("18977", mt)
                t_out = twb[3] if sx > 0 else -twb[0]
                # Prefer exact ground-touching tire (twb[4] == 0.0, not rotated 45 deg!) tucked closest to 93.0
                if abs(twb[4]) < 1.0 and abs(twb[1] + 60.0) < 1.0:
                    err = abs(t_out - 93.0)
                    if best_combo is None or err < best_combo[0]:
                        best_combo = (err, mp.copy(), mw.copy(), mt.copy())
            world.rollback(cp2)
        world.rollback(cp)
        if best_combo is not None and best_combo[0] < 1.0:
            break

    if best_combo is None:
        return False
    _, mp, mw, mt = best_combo
    ip = world.try_place("3749", 71, mp, "wheels")
    iw = world.try_place("18976", rim_color, mw, "wheels")
    it = world.try_place("18977", 0, mt, "wheels")
    if ip is None or iw is None or it is None:
        return False

    hub_part = {"5spoke": "24308a", "turbine": "29117b", "mesh": "18978a"}.get(rim_style, "24308a")
    c_hc = eng.candidates(hub_part, [iw], max_out=16, filter_collisions=True)
    if len(c_hc["matrices"]):
        best_h = max(
            (
                (cat.world_bbox(hub_part, m)[3] if sx > 0 else -cat.world_bbox(hub_part, m)[0], m)
                for m in c_hc["matrices"]
            ),
            key=lambda x: x[0],
        )
        world.try_place(hub_part, rim_color, best_h[1], "wheels")
    return True


def _build_chassis_and_wheels(world: BrickWorld, spec: VehicleSpec, f: dict[str, float]) -> None:
    """Build a rock-solid `groups==1, stands==True` 8-wide chassis + rolling wheels + arches + hollow cockpit."""
    dark = spec.col("dark", "trim")
    trim = spec.col("trim", "dark")
    body = spec.col("primary")
    wheel_col = spec.col("wheel", "metallic")
    interior = spec.col("interior", "dark")
    z_f, z_r = f["z_f"], f["z_r"]
    z_nose, z_tail = f["z_nose"], f["z_tail"]

    # 1. Layer 1 chassis floor at bottom Y = -8 (top Y = -16, 1 plate off ground)
    # Place overlapping 6-wide floor plates (`3036` 6x8 + `3032` 4x6 + `3795` 2x6) with NEVER a 1-stud tip scrap!
    world.try_place("3036", dark, world.catalog.place_bottom_at("3036", 0.0, -8.0, 0.0, ROT_Y90), "chassis_wheels")
    for z_start, z_end in ((z_nose, -80.0), (80.0, z_tail)):
        span_studs = int(round((z_end - z_start) / 20.0))
        # Decompose into chunks of >=2 studs (4, 3, 2) so Layer 2 always overlaps every Layer 1 plate!
        chunks: list[int] = []
        rem = span_studs
        while rem > 0:
            if rem == 5:
                chunks.extend([3, 2]); rem = 0
            elif rem >= 4:
                chunks.append(4); rem -= 4
            elif rem == 3:
                chunks.append(3); rem = 0
            elif rem == 2:
                chunks.append(2); rem = 0
            else:
                chunks.append(1); rem = 0
        z_cur = z_start
        for ch in chunks:
            w_ldu = ch * 20.0
            cz = z_cur + 0.5 * w_ldu
            if ch == 4:
                world.try_place("3032", dark, world.catalog.place_bottom_at("3032", 0.0, -8.0, cz, ROT_Y0), "chassis_wheels")
            elif ch == 3:
                # 3x6 = 3x2 + 3x4? Use 2x6 (`3795`) + 1x6 (`3666`) with inner side facing seam so Layer 2 bridges both!
                world.try_place("3795", dark, world.catalog.place_bottom_at("3795", 0.0, -8.0, z_cur + 20.0 if z_start < 0 else z_cur + 40.0, ROT_Y0), "chassis_wheels")
                world.try_place("3666", dark, world.catalog.place_bottom_at("3666", 0.0, -8.0, z_cur + 50.0 if z_start < 0 else z_cur + 10.0, ROT_Y0), "chassis_wheels")
            elif ch == 2:
                world.try_place("3795", dark, world.catalog.place_bottom_at("3795", 0.0, -8.0, cz, ROT_Y0), "chassis_wheels")
            else:
                world.try_place("3666", dark, world.catalog.place_bottom_at("3666", 0.0, -8.0, cz, ROT_Y0), "chassis_wheels")
            z_cur += w_ldu

    # 2. Layer 2 interlocking longitudinal beams at bottom Y = -16 (top Y = -24) bridging EVERY Layer-1 seam!
    axle_voids = [
        VoidBox(f"ax_{i}", (sx - 10.5, -41.0, za - 20.5), (sx + 10.5, -15.5, za + 20.5))
        for i, (sx, za) in enumerate([(-50, z_f), (50, z_f), (-50, z_r), (50, z_r)])
    ]
    for sx in (-20.0, 20.0):
        world.try_place("3034", dark, world.catalog.place_bottom_at("3034", sx, -16.0, -80.0, ROT_Y90), "chassis_wheels")
        world.try_place("3034", dark, world.catalog.place_bottom_at("3034", sx, -16.0, 80.0, ROT_Y90), "chassis_wheels")
    fill_plate_layer(
        world, -60.0, 60.0, z_nose + 20.0, z_tail - 20.0, -16.0, dark, "chassis_wheels",
        voids=axle_voids, stagger=False,
    )

    # 3. Mount 4 Technic 3700 axle bricks at (X=±50, Z=z_f/z_r, bottom=-16, top=-40, hole=-30 -> tire bottom = 0.0!) + Wheels!
    for z_ax in (z_f, z_r):
        for sx in (-50.0, 50.0):
            m37 = world.catalog.place_bottom_at("3700", sx, -16.0, z_ax, ROT_Y90)
            i37 = world.try_place("3700", dark, m37, "chassis_wheels")
            if i37 is not None:
                _install_wheel_unit(world, sx, z_ax, wheel_col, spec.rim_style, i37)
        # Solid axle bulkhead spine between X=-40..+40 (leaving X=±50 top studs at Y=-40 completely free for the arches!)
        fill_plate_layer(world, -40.0, 40.0, z_ax - 40.0, z_ax + 40.0, -24.0, dark, "chassis_wheels", voids=axle_voids, stagger=False)
        fill_plate_layer(world, -40.0, 40.0, z_ax - 40.0, z_ax + 40.0, -32.0, dark, "chassis_wheels", voids=axle_voids, stagger=True)
        # Arch end-stud risers at X=±50, Z=z_ax ± 30 (supports front & rear anti-studs of 18974/35789 at Y=-40!)
        for sx in (-50.0, 50.0):
            for dz in (-30.0, 30.0):
                world.try_place("3024", dark, world.catalog.place_bottom_at("3024", sx, -24.0, z_ax + dz, ROT_Y0), "chassis_wheels")
                world.try_place("3024", dark, world.catalog.place_bottom_at("3024", sx, -32.0, z_ax + dz, ROT_Y0), "chassis_wheels")

    # 4. Mount 4 real Speed Champions wheel arches (35789 sleek or 18974 classic) directly on 3700 top at Y_origin = -72!
    arch_part = "35789" if spec.arch_style == "low_sleek" else "18974"
    for z_ax in (z_f, z_r):
        for sx, rot in ((-60.0, ROT_Y90), (60.0, ROT_Y270)):
            world.try_place(arch_part, body, pose_matrix((sx, -72.0, z_ax), rot), "arches")

    # Lock frame elevations directly to actual arch crest!
    f["y_arch_top"] = -72.0
    f["y_ws_base"] = -64.0
    f["y_roof_top"] = f["y_ws_base"] - f["ws_h"]

    # 5. Hollow Cockpit Interior seated on Layer 2 cockpit floor (top Y = -24.0)!
    # Keep steering wheel at z_ws + 30 (inside the cabin behind the windscreen front glass!) so it NEVER collides with 65632/65633!
    z_ws = f["z_ws_base"]
    for sx in (-20.0, 20.0):
        m_seat = world.catalog.place_bottom_at("4079", sx, -24.0, z_ws + 55.0, ROT_Y0)
        world.try_place("4079", interior, m_seat, "interior", require_connected=True)
    m_dash = world.catalog.place_bottom_at("3020", 0.0, -24.0, z_ws + 20.0, ROT_Y0)
    world.try_place("3020", trim, m_dash, "interior", require_connected=True)
    m_sw = world.catalog.place_bottom_at("3829c01", -10.0, -32.0, z_ws + 30.0, ROT_Y180)
    if world.snap_near("3829c01", 0, m_sw, "interior", max_pos_err=16.0) is None:
        world.try_place("3829c01", 0, m_sw, "interior", require_connected=True)


def _build_doors_flank(
    world: BrickWorld,
    spec: VehicleSpec,
    f: dict[str, float],
    motifs: MotifAtlas | None = None,
) -> None:
    """Build true 100%-connected sideways SNOT doors/flanks at |X|=80..88 with sideblades, NACA ducts, human motifs & liveries!"""
    body = spec.col("primary")
    sec = spec.col("secondary", "trim")
    acc = spec.col("accent", "primary")
    trim = spec.col("trim", "dark")
    z0 = f["z_between_f"]  # z_f + 40
    z1 = f["z_between_r"]  # z_r - 40
    prefer_sources: set[str] = f.get("prefer_sources", set())  # type: ignore[assignment]
    exclude_sources: tuple[str, ...] = f.get("exclude_sources", ())  # type: ignore[assignment]

    z_cells = []
    zc = z0 + 10.0
    while zc <= z1 - 9.0:
        z_cells.append(zc)
        zc += 20.0
    if not z_cells:
        return
    n_studs = len(z_cells)

    recess_from = n_studs
    if spec.flank_style in ("r8_sideblade", "naca_duct") and n_studs >= 4:
        recess_from = n_studs - 2

    # Try grafting a real human SNOT side-intake subassembly symmetrically into the recessed intake pocket!
    intake_grafted = False
    if spec.flank_style == "naca_duct" and n_studs >= 4 and motifs is not None:
        cz_duct = 0.5 * (z_cells[recess_from] + z_cells[-1])
        m_hit = graft_best_human_motif(
            world,
            motifs,
            role="side_flank",
            face="right",
            anchor_world_pos=(50.0, -24.0, cz_duct),
            palette=spec.palette,
            region="doors_flank",
            symmetric=True,
            max_dims=(46.0, 44.0, 44.0),
            clip_box=(-90.0, -68.0, z_cells[recess_from] - 12.0, 90.0, -14.0, z1 + 2.0),
            anchor_parts={"99207", "99780", "99781", "36840"},
            prefer_idioms={"slotted_intake", "cheese_sculpt", "curved_snot"},
            prefer_sources=prefer_sources,
            exclude_sources=exclude_sources,
        )
        intake_grafted = m_hit is not None

    for side, face, sx_bracket in (("left", "left", -50.0), ("right", "right", 50.0)):
        sign = -1.0 if side == "left" else 1.0
        # 1. Mount 99207 inverted SNOT brackets directly on Layer 2 floor top (Y = -24.0)!
        # Outward side studs sit cleanly at |X| = 64.0, Y = -34.0 (lower row) AND Y = -54.0 (upper row)!
        bracket_limit = recess_from if intake_grafted else n_studs
        i = 0
        while i < bracket_limit:
            if i + 2 <= bracket_limit:
                cz = 0.5 * (z_cells[i] + z_cells[i + 1])
                place_snot_bracket_rail(world, face, [(sx_bracket, -24.0, cz)], trim, "doors_flank", bracket_part="99207")
                i += 2
            else:
                place_snot_bracket_rail(world, face, [(sx_bracket, -24.0, z_cells[i])], trim, "doors_flank", bracket_part="36840")
                i += 1

        # 2. Backing plates seated directly at back_coord = ±64.0 (plate top face at ±72.0)!
        if recess_from > 0:
            for off, length, pid in decompose_stud_span(recess_from, ((6, "3666"), (4, "3710"), (3, "3623"), (2, "3023"), (1, "3024"))):
                cz = z0 + off * 20.0
                mount_on_snot_face(world, face, pid, trim, sign * 64.0, cz, -34.0, "doors_flank", rot_step=1)
                mount_on_snot_face(world, face, pid, body, sign * 64.0, cz, -54.0, "doors_flank", rot_step=1)

        # 3. Outer SNOT smooth sculpted tiles & angled aerodynamic side intakes!
        if spec.flank_style == "r8_sideblade" and n_studs >= 4:
            for off, length, tid in decompose_stud_span(recess_from, TILE_LENGTHS_1W):
                cz = z0 + off * 20.0
                mount_on_snot_face(world, face, tid, body, sign * 72.0, cz, -34.0, "doors_flank", rot_step=1)
                mount_on_snot_face(world, face, tid, body, sign * 72.0, cz, -54.0, "doors_flank", rot_step=1)
            # Signature R8 contrasting black sculpted sideblade with recessed dark intake scoop (`2412b` + `3068b`)!
            cz_blade = 0.5 * (z_cells[recess_from] + z_cells[-1])
            mount_on_snot_face(world, face, "3068b", sec, sign * 64.0, cz_blade, -44.0, "doors_flank", rot_step=0)
            mount_on_snot_face(world, face, "54200", sec, sign * 64.0, z_cells[recess_from], -54.0, "doors_flank", rot_step=0)

        elif spec.flank_style == "naca_duct" and n_studs >= 4:
            for off, length, tid in decompose_stud_span(recess_from, TILE_LENGTHS_1W):
                cz = z0 + off * 20.0
                mount_on_snot_face(world, face, tid, body, sign * 72.0, cz, -34.0, "doors_flank", rot_step=1)
                mount_on_snot_face(world, face, tid, body, sign * 72.0, cz, -54.0, "doors_flank", rot_step=1)
            if not intake_grafted:
                # Sculpted 3D recessed NACA air scoop: forward-tapering `54200` cheek + `2412b` dark intake vent!
                cz_duct = 0.5 * (z_cells[recess_from] + z_cells[-1])
                mount_on_snot_face(world, face, "2412b", trim, sign * 64.0, cz_duct, -54.0, "doors_flank", rot_step=1)
                mount_on_snot_face(world, face, "54200", body, sign * 64.0, z_cells[recess_from], -34.0, "doors_flank", rot_step=0)
                mount_on_snot_face(world, face, "3070b", trim, sign * 64.0, z_cells[-1], -34.0, "doors_flank", rot_step=0)

        elif spec.flank_style == "geometric_camo" and n_studs >= 4:
            # Audi RS6 Avant geometric diagonal livery using exact native-snapped 2x2 triangular tiles (`35787`)!
            colors_seq = [acc, body, sec, acc]
            for k in range(0, n_studs - 1, 2):
                cz = 0.5 * (z_cells[k] + z_cells[k + 1])
                c1 = colors_seq[(k // 2) % len(colors_seq)]
                c2 = colors_seq[(k // 2 + 1) % len(colors_seq)]
                r1 = SNOT_FACE_ROTATIONS[face][0]
                r2 = SNOT_FACE_ROTATIONS[face][2]
                m1 = world.catalog.place_back_at("35787", face, sign * 72.0, cz, -44.0, r1)
                m2 = world.catalog.place_back_at("35787", face, sign * 72.0, cz, -44.0, r2)
                if world.snap_near("35787", c1, m1, "doors_flank", max_pos_err=18.0, rot_weight=8.0) is None:
                    mount_on_snot_face(world, face, "3069b", c1, sign * 72.0, cz, -54.0, "doors_flank", rot_step=1)
                if world.snap_near("35787", c2, m2, "doors_flank", max_pos_err=18.0, rot_weight=8.0) is None:
                    mount_on_snot_face(world, face, "3069b", c2, sign * 72.0, cz, -34.0, "doors_flank", rot_step=1)

        elif spec.flank_style == "classic_trim":
            for off, length, tid in decompose_stud_span(n_studs, TILE_LENGTHS_1W):
                cz = z0 + off * 20.0
                mount_on_snot_face(world, face, tid, trim, sign * 72.0, cz, -34.0, "doors_flank", rot_step=1)
                mount_on_snot_face(world, face, tid, body, sign * 72.0, cz, -54.0, "doors_flank", rot_step=1)

        else:
            # Clean sculpted flank: subtle dark aero lower rocker skirt + smooth body upper door panel!
            for off, length, tid in decompose_stud_span(n_studs, TILE_LENGTHS_1W):
                cz = z0 + off * 20.0
                mount_on_snot_face(world, face, tid, body, sign * 72.0, cz, -54.0, "doors_flank", rot_step=1)
                mount_on_snot_face(world, face, tid, body, sign * 72.0, cz, -34.0, "doors_flank", rot_step=1)
            # Subtle forward-tapered aerodynamic cheek scoop right ahead of rear wheel arch!
            if n_studs >= 4:
                mount_on_snot_face(world, face, "54200", trim, sign * 64.0, z_cells[-1], -34.0, "doors_flank", rot_step=0)

        # 4. Real-human smooth studless door beltline (`Y = -32 -> -64` — ZERO exposed studs under `65632`/`65633`!)
        build_studless_door_sill(
            world,
            sx_bracket,
            z0,
            z1,
            body,
            sec if spec.flank_style == "r8_sideblade" else body,
            ws_part=str(f.get("ws_part", "65632")),
            z_ws_front=float(f.get("z_ws_front", f["z_ws_base"] - 20.0)),
            z_ws_rear=float(f.get("z_ws_rear", f["z_ws_base"] + 80.0)),
            roof_style=spec.roof_style,
            mirrors=spec.mirrors,
            region="doors_flank",
        )


def _place_windscreen_hero(world: BrickWorld, spec: VehicleSpec, f: dict[str, Any]) -> None:
    """Lock the real moulded human Speed Champions canopy FIRST (`65632`+`69729`, bare `65633`, `92583`, or `62360`)!"""
    body = spec.col("primary")
    roof_col = spec.col(spec.roof_color_role, "primary")
    trim = spec.col("trim", "dark")
    glass = spec.col("glass", "dark")
    res = place_human_canopy(
        world,
        spec.windscreen,
        z_ws_base=float(f["z_ws_base"]),
        y_ws_base=float(f["y_ws_base"]),
        glass_col=glass,
        roof_col=roof_col,
        body_col=body,
        trim_col=trim,
        z_front_arch=float(f["z_f"]),
    )
    f["ws_part"] = res["ws_part"]
    f["z_ws_front"] = res["z_ws_front"]
    f["z_ws_rear"] = res["z_ws_rear"]
    f["y_ws_stud"] = res["y_ws_stud"]
    f["y_roof_actual"] = res["y_roof_flush"]


def _build_hood_and_front_fenders(world: BrickWorld, spec: VehicleSpec, f: dict[str, float]) -> None:
    """Sculpt full-width hood & front fenders (`X = -70..+70`) seamlessly up to the windscreen front edge!"""
    body = spec.col("primary")
    sec = spec.col("secondary", "trim")
    acc = spec.col("accent", "primary")
    trim = spec.col("trim", "dark")
    z_nose = f["z_nose"]
    z_ws_front = f.get("z_ws_front", f["z_ws_base"])
    y_arch = f["y_arch_top"]  # -72.0

    # Collect stud Z centers from nose + 30 (just behind the 99207 front bracket!) right up to windscreen front edge,
    # and cap the nose bracket top (z_nose + 10) cleanly with smooth forward-sloping 11477 / 54200 / tiles!
    z_cells = []
    zc = z_nose + 30.0
    while zc <= z_ws_front + 1.0:
        z_cells.append(zc)
        zc += 20.0
    if not z_cells:
        return
    n = len(z_cells)

    # Interlocking sub-hood core from Layer 2 (-24) up to -48 across X = -40..+40 (bridges seamlessly into 99207 bracket top!)
    fill_plate_layer(world, -40.0, 40.0, z_nose + 20.0, z_ws_front, -24.0, trim, "hood", stagger=False)
    fill_plate_layer(world, -40.0, 40.0, z_nose + 20.0, z_ws_front, -32.0, trim, "hood", stagger=True)
    # Cap the front nose lip directly above the 99207 front brackets (z_nose + 10, Y = -56!) with sleek curved/angled nose tiles!
    for cx in (-50.0, -30.0, -10.0, 10.0, 30.0, 50.0):
        # 99207 base bottom = -16 -> top stud at Y = -24, vertical wall goes UP to -56!
        # Bridge across z_nose + 10..+30 cleanly at bottom = -56 with 11477 curved nose slopes or smooth 3069b tiles!
        col_tip = (acc if acc != body else sec) if (spec.hood_detail == "center_stripe" and abs(cx) <= 15.0) else (
            acc if (spec.hood_detail == "v_accent" and abs(cx) <= 15.0) else (
                sec if (spec.hood_detail == "v_accent" and abs(cx) <= 35.0) else body
            )
        )
        m_nose_slope = world.catalog.place_bottom_at("11477", cx, -48.0, z_nose + 20.0, ROT_Y0)
        if world.try_place("11477", col_tip, m_nose_slope, "hood", require_connected=True) is None:
            world.try_place("54200", col_tip, world.catalog.place_bottom_at("54200", cx, -48.0, z_nose + 10.0, ROT_Y0), "hood", require_connected=True)

    # 1. Outer front fenders (`X = ±70`) in FRONT of the front wheel arch (`z_nose + 20 .. z_f - 40`)!
    # Keep corner base sleek & curved (`-40 -> -56` via curved `11477`/`29119` fender nose) so it flows up to the arch crest!
    z_pre_arch_end = f["z_f"] - 40.0
    if z_pre_arch_end > z_nose + 20.0:
        for side_sign in (-1.0, 1.0):
            x0, x1 = (40.0, 80.0) if side_sign > 0 else (-80.0, -40.0)
            fill_plate_layer(world, x0, x1, z_nose + 20.0, z_pre_arch_end, -16.0, trim, "hood", stagger=True)
            fill_plate_layer(world, x0, x1, z_nose + 20.0, z_pre_arch_end, -24.0, body, "hood", stagger=False)
            fill_plate_layer(world, x0, x1, z_nose + 20.0, z_pre_arch_end, -32.0, body, "hood", stagger=True)
            fill_plate_layer(world, x0, x1, z_nose + 20.0, z_pre_arch_end, -40.0, body, "hood", stagger=False)
            z_pf = list(np.arange(z_nose + 30.0, z_pre_arch_end - 5.0, 20.0))
            if len(z_pf) >= 2:
                # Smooth 2-stud curved wedge (`29119`/`29120` or `11477`) flowing seamlessly up into the wheel arch (-64)!
                pid = "29119" if side_sign > 0 else "29120"
                cz_c = 0.5 * (z_pf[0] + z_pf[1])
                if world.try_place(pid, body, world.catalog.place_bottom_at(pid, side_sign * 70.0, -48.0, cz_c, ROT_Y0), "hood") is None:
                    world.try_place("11477", body, world.catalog.place_bottom_at("11477", side_sign * 70.0, -48.0, cz_c, ROT_Y0), "hood")
                for zk in z_pf[2:]:
                    world.try_place("11477", body, world.catalog.place_bottom_at("11477", side_sign * 70.0, -48.0, zk, ROT_Y0), "hood")
            elif len(z_pf) == 1:
                world.try_place("54200", body, world.catalog.place_bottom_at("54200", side_sign * 70.0, -48.0, z_pf[0], ROT_Y0), "hood")

    # 2. Cap front wheel arch crests flush with sleek 8-LDU `3069b` tiles + tapered `54200` shoulders (`top = -80`, ZERO tall humps!)
    for cx in (-70.0, 70.0):
        world.try_place("3069b", body, world.catalog.place_bottom_at("3069b", cx, y_arch, f["z_f"], ROT_Y90), "hood")
        world.try_place("54200", body, world.catalog.place_bottom_at("54200", cx, y_arch + 8.0, f["z_f"] - 30.0, ROT_Y0), "hood")
        world.try_place("54200", body, world.catalog.place_bottom_at("54200", cx, y_arch + 8.0, f["z_f"] + 30.0, ROT_Y180), "hood")
    for cx in (-50.0, 50.0):
        world.try_place("3069b", body, world.catalog.place_bottom_at("3069b", cx, y_arch, f["z_f"], ROT_Y90), "hood")

    # 3. Sculpt center hood & inner fenders (`X = -50..+50`) matching `spec.hood_profile`!
    for cx in (-50.0, -30.0, -10.0, 10.0, 30.0, 50.0):
        is_fender = abs(cx) >= 45.0
        z_col = []
        y_col = []
        c_col = []
        for k, cz in enumerate(z_cells):
            if is_fender and abs(cz - f["z_f"]) <= 35.0:
                continue
            t = k / max(n - 1, 1)
            if spec.hood_profile == "razor_wedge":
                yt = -40.0 + t * (y_arch + 8.0 - (-40.0))
            elif spec.hood_profile == "curved_drop":
                yt = -48.0 + (t ** 0.85) * (y_arch + 8.0 - (-48.0))
                if is_fender:
                    yt = max(yt - 8.0, y_arch)
            elif spec.hood_profile == "power_dome":
                yt = -56.0 + t * (y_arch - (-56.0))
                if abs(cx) <= 15.0 and 0.2 <= t <= 0.85:
                    yt -= 8.0
            elif spec.hood_profile == "flat_classic":
                yt = y_arch + (8.0 if k == 0 else 0.0)
            else:
                yt = -48.0 + (t ** 0.9) * (y_arch + 4.0 - (-48.0))
                if is_fender:
                    yt -= 4.0

            col = body
            if spec.hood_detail == "center_stripe" and abs(cx) <= 15.0:
                col = acc if acc != body else sec
            elif spec.hood_detail == "v_accent" and ((abs(cx) <= 15.0 and t <= 0.55) or (abs(cx) <= 35.0 and t <= 0.25)):
                col = acc if abs(cx) <= 15.0 else sec
            elif spec.hood_detail == "hood_vents" and abs(cx) in (10.0, 30.0) and 0.35 <= t <= 0.65:
                col = trim

            z_col.append(cz)
            y_col.append(yt)
            c_col.append(col)

        if not z_col:
            continue
        edge_side = "left" if cx <= -45.0 else ("right" if cx >= 45.0 else None)
        build_sculpted_top_strip(
            world,
            cx,
            z_col,
            y_col,
            c_col,
            y_support_bottom=-16.0 if is_fender else -24.0,
            support_color=trim,
            region="hood",
            edge_side=edge_side,
            allow_curved=True,
            allow_wedges=True,
        )


def _build_front_fascia(world: BrickWorld, spec: VehicleSpec, f: dict[str, float], motifs: MotifAtlas | None = None) -> None:
    """Build 100%-connected layered SNOT front nose with live human motif grafting, angled cheese corners & recessed aero grille!"""
    body = spec.col("primary")
    trim = spec.col("trim", "dark")
    hl = spec.col("headlight", "headlight")
    ind = spec.col("indicator", "accent")
    metal = spec.col("metallic", "wheel")
    z_nose = f["z_nose"]
    z_br = z_nose + 10.0
    prefer_sources: set[str] = f.get("prefer_sources", set())  # type: ignore[assignment]
    exclude_sources: tuple[str, ...] = f.get("exclude_sources", ())  # type: ignore[assignment]

    # 1. Try grafting a real anchor-exact human center grille subassembly at `(0, -16, z_br)`
    #    ONLY for generic/open nose grilles (NEVER overwrite iconic Audi Singleframe, Porsche split_aero, or BMW Twin Kidney,
    #    and NEVER pull pickup/truck bumper blocks onto sleek sports cars!).
    center_grafted = False
    truck_ban = ("pickup", "truck", "van", "jeep", "hummer", "fall_guy", "tractor", "bus", "rover")
    eff_exclude = tuple(exclude_sources) + truck_ban
    if motifs is not None and spec.grille_style not in ("twin_kidney", "singleframe_hex", "split_aero"):
        m_hit = graft_best_human_motif(
            world,
            motifs,
            role="grille",
            face="front",
            anchor_world_pos=(0.0, -16.0, z_br),
            palette=spec.palette,
            region="front_fascia",
            symmetric=False,
            max_dims=(44.0, 44.0, 32.0),
            clip_box=(-24.0, -64.0, z_nose - 14.0, 24.0, -10.0, z_nose + 24.0),
            anchor_parts={"99207", "99780", "99781", "99206"},
            prefer_idioms={"slotted_intake", "curved_snot", "cheese_sculpt"},
            prefer_sources=prefer_sources,
            exclude_sources=eff_exclude,
        )
        center_grafted = m_hit is not None

    # 2. Front-facing 99207 SNOT brackets across X = -50..+50 on Layer 1 floor top (Y = -16.0) at Z = z_nose + 10!
    bracket_xs = [(-40.0, -16.0, z_br), (40.0, -16.0, z_br)] if center_grafted else [(-40.0, -16.0, z_br), (0.0, -16.0, z_br), (40.0, -16.0, z_br)]
    place_snot_bracket_rail(world, "front", bracket_xs, trim, "front_fascia", bracket_part="99207")
    # Outer corner bumper wrap: 1x2 plate on top of outer 99207 (`X=±60`, bottom=-24) + downward `36841` at `X=±70, bottom=-32`!
    for sx in (-60.0, 60.0):
        world.try_place("3023", body, world.catalog.place_bottom_at("3023", sx, -24.0, z_br, ROT_Y0), "front_fascia")
    place_snot_bracket_rail(world, "front", [(-70.0, -32.0, z_br), (70.0, -32.0, z_br)], body, "front_fascia", bracket_part="36841")

    z_back_recess = z_nose - 4.0     # directly on bracket studs -> smooth face at z_nose - 12.0!
    z_back_flush = z_nose - 12.0     # on 1-plate backing -> smooth face at z_nose - 20.0!

    # Backing plates ONLY where flat 8-LDU tiles/rounds need to stand flush at `z_nose - 20`;
    # 15.6-LDU cheese slopes (`54200`/`85984`) sit directly on `z_back_recess` so their peak lands FLUSH at `z_nose - 20`!
    if not center_grafted and not spec.grille_recess:
        mount_on_snot_face(world, "front", "3023", trim, z_back_recess, 0.0, -26.0, "front_fascia", rot_step=0, require_connected=True)
        mount_on_snot_face(world, "front", "3023", trim, z_back_recess, 0.0, -46.0, "front_fascia", rot_step=0, require_connected=True)
    need_hl_backing = spec.headlight_style in ("quad_classic", "popup_hidden", "round_porsche")
    if need_hl_backing:
        for sx in (-40.0, 40.0):
            mount_on_snot_face(world, "front", "3023", body, z_back_recess, sx, -46.0, "front_fascia", rot_step=0, require_connected=True)

    z_grille = z_back_recess if spec.grille_recess else z_back_flush

    # 3. Center Grille & Side Intakes (layered SNOT grilles, slotted slopes & angled intakes!)
    if not center_grafted:
        if spec.grille_style == "singleframe_hex":
            mount_on_snot_face(world, "front", "2412b", trim, z_grille, 0.0, -26.0, "front_fascia", rot_step=0, require_connected=True)
            mount_on_snot_face(world, "front", "2412b", trim, z_grille, 0.0, -46.0, "front_fascia", rot_step=0, require_connected=True)
        elif spec.grille_style == "twin_kidney":
            for sx in (-10.0, 10.0):
                mount_on_snot_face(world, "front", "3070b", trim, z_grille, sx, -26.0, "front_fascia", rot_step=0, require_connected=True)
                mount_on_snot_face(world, "front", "54200", metal, z_grille, sx, -46.0, "front_fascia", rot_step=2, require_connected=True)
        elif spec.grille_style == "chin_slots":
            mount_on_snot_face(world, "front", "2412b", trim, z_grille, 0.0, -26.0, "front_fascia", rot_step=0, require_connected=True)
            mount_on_snot_face(world, "front", "85984", body, z_back_recess, 0.0, -46.0, "front_fascia", rot_step=2, require_connected=True)
        elif spec.grille_style == "classic_mesh":
            mount_on_snot_face(world, "front", "2412b", trim, z_grille, 0.0, -26.0, "front_fascia", rot_step=0, require_connected=True)
            mount_on_snot_face(world, "front", "2412b", trim, z_grille, 0.0, -46.0, "front_fascia", rot_step=0, require_connected=True)
        else:
            # Modern split_aero / wide_chin_intake: recessed dark lower mouth + upward-sloping nose bridge (`85984`)!
            mount_on_snot_face(world, "front", "2412b", trim, z_grille, 0.0, -26.0, "front_fascia", rot_step=0, require_connected=True)
            if mount_on_snot_face(world, "front", "85984", body, z_back_recess, 0.0, -46.0, "front_fascia", rot_step=2, require_connected=True) is None:
                mount_on_snot_face(world, "front", "3069b", body, z_back_recess, 0.0, -46.0, "front_fascia", rot_step=0, require_connected=True)

    # Lower outer brake-cooling cheek intakes (angled `54200` splitter cheeks + recessed `2412b` grilles!)
    for sx in (-40.0, 40.0):
        sign = -1.0 if sx < 0 else 1.0
        if spec.grille_style == "classic_mesh":
            mount_on_snot_face(world, "front", "3069b", body, z_back_recess, sx, -26.0, "front_fascia", rot_step=0, require_connected=True)
        elif spec.splitter_style == "race_splitter":
            # Deep black brake intake (`2412b`) + low chin splitter feel!
            mount_on_snot_face(world, "front", "2412b", trim, z_grille, sx, -26.0, "front_fascia", rot_step=0, require_connected=True)
        else:
            mount_on_snot_face(world, "front", "2412b", trim, z_grille, sx, -26.0, "front_fascia", rot_step=0, require_connected=True)

    # 4. Subject-Specific Headlight Clusters — 100% FLUSH at `z_nose - 20` (8-LDU tiles on backing, 15.6-LDU slopes direct on bracket)!
    for sx in (-40.0, 40.0):
        sign = -1.0 if sx < 0 else 1.0
        if spec.headlight_style == "round_porsche":
            mount_on_snot_face(world, "front", "98138", hl, z_back_flush, sign * 50.0, -46.0, "front_fascia", rot_step=0, require_connected=True)
            mount_on_snot_face(world, "front", "3070b", ind, z_back_flush, sign * 30.0, -46.0, "front_fascia", rot_step=0, require_connected=True)
        elif spec.headlight_style == "popup_hidden":
            mount_on_snot_face(world, "front", "3070b", hl, z_back_flush, sign * 50.0, -46.0, "front_fascia", rot_step=0, require_connected=True)
            mount_on_snot_face(world, "front", "3070b", ind, z_back_flush, sign * 30.0, -46.0, "front_fascia", rot_step=0, require_connected=True)
        elif spec.headlight_style == "quad_classic":
            mount_on_snot_face(world, "front", "98138", hl, z_back_flush, sign * 50.0, -46.0, "front_fascia", rot_step=0, require_connected=True)
            mount_on_snot_face(world, "front", "98138", hl, z_back_flush, sign * 30.0, -46.0, "front_fascia", rot_step=0, require_connected=True)
        else:
            # Sleek modern DRL: 15.6-LDU `85984` angled lens directly on `z_back_recess` -> FLUSH at `z_nose - 20`!
            if mount_on_snot_face(world, "front", "85984", hl, z_back_recess, sx, -46.0, "front_fascia", rot_step=2, require_connected=True) is None:
                mount_on_snot_face(world, "front", "3069b", hl, z_back_recess, sx, -46.0, "front_fascia", rot_step=0, require_connected=True)

    # 5. Aerodynamic tapered outer front bumper corners (`54200` sideways cheese slopes tapering smoothly around X=±70!)
    # Verified vector table: front step=1 -> low_toe=[-1,0,0] (left corner); front step=3 -> low_toe=[+1,0,0] (right corner)!
    for sx, r_step in ((-70.0, 1), (70.0, 3)):
        corner_col = trim if spec.splitter_style == "race_splitter" else body
        if mount_on_snot_face(world, "front", "54200", corner_col, z_back_recess, sx, -30.0, "front_fascia", rot_step=r_step, require_connected=True) is None:
            mount_on_snot_face(world, "front", "3070b", corner_col, z_back_recess, sx, -30.0, "front_fascia", rot_step=0, require_connected=True)


def _build_greenhouse_and_rear_deck(world: BrickWorld, spec: VehicleSpec, f: dict[str, float]) -> None:
    """Build seamlessly joined roof, C-pillars, side glass & full-width rear deck (`X=-70..+70`, `groups==1`)!"""
    body = spec.col("primary")
    roof_col = spec.col(spec.roof_color_role, "primary")
    trim = spec.col("trim", "dark")
    glass = spec.col("glass", "dark")

    z_ws_rear = f["z_ws_rear"]
    y_roof_actual = f["y_roof_actual"]
    z_r = f["z_r"]
    z_tail = f["z_tail"]
    y_arch = f["y_arch_top"]  # -72.0

    # 1. Rear deck base platform + outer rear quarter panels (`X = ±70` behind rear arch `z_r + 40 .. z_tail - 20`)!
    fill_plate_layer(world, -40.0, 40.0, z_r - 40.0, z_tail - 20.0, -24.0, trim, "rear_deck", stagger=False)
    z_post_arch_start = z_r + 40.0
    if z_tail - 20.0 > z_post_arch_start:
        for side_sign in (-1.0, 1.0):
            x0, x1 = (40.0, 80.0) if side_sign > 0 else (-80.0, -40.0)
            fill_plate_layer(world, x0, x1, z_post_arch_start, z_tail - 20.0, -16.0, trim, "rear_deck", stagger=True)
            fill_plate_layer(world, x0, x1, z_post_arch_start, z_tail - 20.0, -24.0, body, "rear_deck", stagger=False)
            fill_plate_layer(world, x0, x1, z_post_arch_start, z_tail - 20.0, -32.0, body, "rear_deck", stagger=True)
            fill_plate_layer(world, x0, x1, z_post_arch_start, z_tail - 20.0, -40.0, body, "rear_deck", stagger=False)
            z_pr = list(np.arange(z_post_arch_start + 10.0, z_tail - 25.0, 20.0))
            if z_pr:
                ys_pr = [-64.0 + (k / max(len(z_pr) - 1, 1)) * 8.0 for k in range(len(z_pr))]
                build_sculpted_top_strip(
                    world, side_sign * 70.0, z_pr, ys_pr, [body] * len(z_pr),
                    y_support_bottom=-40.0, support_color=body, region="rear_deck",
                    edge_side="right" if side_sign > 0 else "left",
                )

    # Cap rear wheel arches flush with sleek 8-LDU `3069b` tiles at X = ±70 (ONLY cap X = ±50 on convertibles —
    # all closed roofs run their real-human C-pillars / `61678` / `60477` flying buttresses RIGHT OVER X = ±50!)
    for sx in (-70.0, 70.0):
        world.try_place("3069b", body, world.catalog.place_bottom_at("3069b", sx, y_arch, z_r, ROT_Y90), "rear_deck")
        world.try_place("54200", body, world.catalog.place_bottom_at("54200", sx, y_arch + 8.0, z_r + 30.0, ROT_Y180), "rear_deck")
        world.try_place("54200", body, world.catalog.place_bottom_at("54200", sx, y_arch + 8.0, z_r - 30.0, ROT_Y0), "rear_deck")
    if spec.roof_style == "convertible":
        for sx in (-50.0, 50.0):
            world.try_place("3069b", body, world.catalog.place_bottom_at("3069b", sx, y_arch, z_r, ROT_Y90), "rear_deck")

    # 2. Distinct Roof & Rear Silhouette seamlessly flush with `y_roof_actual`!
    if spec.roof_style == "convertible":
        for sx in (-30.0, 30.0):
            world.try_place("11477", body, world.catalog.place_bottom_at("11477", sx, y_arch + 8.0, z_r - 10.0, ROT_Y180), "rear_deck")
        z_cells = list(np.arange(z_r + 10.0, z_tail - 5.0, 20.0))
        for cx in (-30.0, -10.0, 10.0, 30.0):
            build_sculpted_top_strip(
                world, cx, z_cells, [y_arch + 8.0] * len(z_cells), [body] * len(z_cells),
                y_support_bottom=-24.0, support_color=trim, region="rear_deck",
            )
        return

    ws_part = str(f.get("ws_part", "65632"))
    y_ws_stud = float(f.get("y_ws_stud", y_roof_actual))
    acc = spec.col("accent", "primary")

    if spec.roof_style == "wagon_avant":
        # AUDI RS6 AVANT (`92583` curved windscreen!): Flush 1-plate roof (`top = y_ws_stud - 8`, ZERO forehead step!)
        # supported by clean `3065` multi-stud side & tailgate glass + solid B/C/D-pillars!
        z_roof_end = z_tail - 20.0
        y_plate_bot = y_ws_stud + 8.0   # plate bottom = -104 -> plate top = -112 (exact match to 92583 top studs!)
        z_cells_w = list(np.arange(z_ws_rear + 10.0, z_roof_end - 5.0, 20.0))
        i_w = 0
        while i_w < len(z_cells_w):
            z_win = float(z_cells_w[i_w])
            is_rear_arch = abs(z_win - z_r) <= 35.0
            is_pillar = (i_w == 0) or (i_w == len(z_cells_w) - 1) or (i_w == 3) or (z_win >= z_r + 30.0)
            next_is_glass = (
                not is_pillar
                and i_w + 1 < len(z_cells_w)
                and (abs(float(z_cells_w[i_w + 1]) - z_r) <= 35.0) == is_rear_arch
                and not ((i_w + 1 == len(z_cells_w) - 1) or (i_w + 1 == 3) or (float(z_cells_w[i_w + 1]) >= z_r + 30.0))
            )
            col_w = body if is_pillar else glass
            y_cur = y_arch if is_rear_arch else -64.0
            if z_win > z_r + 35.0:
                for y_sub in (-48.0, -56.0):
                    for sx in (-50.0, 50.0):
                        world.try_place("3024", body, world.catalog.place_bottom_at("3024", sx, y_sub, z_win, ROT_Y0), "greenhouse", require_connected=True)
            if next_is_glass:
                cz2 = 0.5 * (z_win + float(z_cells_w[i_w + 1]))
                while y_cur - 24.0 >= y_plate_bot - 0.5:
                    for sx in (-50.0, 50.0):
                        world.try_place("3065", glass, world.catalog.place_bottom_at("3065", sx, y_cur, cz2, ROT_Y90), "greenhouse", require_connected=True)
                    y_cur -= 24.0
                while y_cur - 8.0 >= y_plate_bot - 0.5:
                    for sx in (-50.0, 50.0):
                        world.try_place("3023", glass, world.catalog.place_bottom_at("3023", sx, y_cur, cz2, ROT_Y90), "greenhouse", require_connected=True)
                    y_cur -= 8.0
                i_w += 2
            else:
                while y_cur - 24.0 >= y_plate_bot - 0.5:
                    for sx in (-50.0, 50.0):
                        world.try_place("3005", col_w, world.catalog.place_bottom_at("3005", sx, y_cur, z_win, ROT_Y0), "greenhouse", require_connected=True)
                    y_cur -= 24.0
                while y_cur - 8.0 >= y_plate_bot - 0.5:
                    for sx in (-50.0, 50.0):
                        world.try_place("3024", col_w, world.catalog.place_bottom_at("3024", sx, y_cur, z_win, ROT_Y0), "greenhouse", require_connected=True)
                    y_cur -= 8.0
                i_w += 1
        # Rear cargo deck + enclosed `3065` tailgate glass meeting roof plate cleanly!
        for y_l in (-24.0, -32.0, -40.0, -48.0, -56.0, -64.0):
            fill_plate_layer(world, -40.0, 40.0, z_roof_end - 20.0, z_tail - 20.0, y_l, body if y_l <= -48 else trim, "rear_deck")
        for sx in (-20.0, 20.0):
            y_cur = -72.0
            while y_cur - 24.0 >= y_plate_bot - 0.5:
                world.try_place("3065", glass, world.catalog.place_bottom_at("3065", sx, y_cur, z_roof_end - 10.0, ROT_Y0), "greenhouse", require_connected=True)
                y_cur -= 24.0
            while y_cur - 8.0 >= y_plate_bot - 0.5:
                world.try_place("3023", glass, world.catalog.place_bottom_at("3023", sx, y_cur, z_roof_end - 10.0, ROT_Y0), "greenhouse", require_connected=True)
                y_cur -= 8.0
        # Recessed roof structural plate (`bottom = y_plate_bot`, top = `y_ws_stud`) behind windscreen + 100% FLUSH tiles across BOTH!
        fill_plate_layer(world, -60.0, 60.0, z_ws_rear, z_roof_end, y_plate_bot, roof_col, "greenhouse", stagger=False)
        for cx in (-50.0, -30.0, -10.0, 10.0, 30.0, 50.0):
            z_rt = list(np.arange(z_ws_rear - 10.0, z_roof_end - 15.0, 20.0))
            for off, _, tid in decompose_stud_span(len(z_rt), TILE_LENGTHS_1W):
                cz = (z_ws_rear - 20.0) + off * 20.0
                world.try_place(tid, roof_col, world.catalog.place_bottom_at(tid, cx, y_ws_stud, cz, ROT_Y90), "greenhouse", require_connected=True)
            world.try_place("54200", trim if abs(cx) <= 35.0 else roof_col, world.catalog.place_bottom_at("54200", cx, y_ws_stud, z_roof_end - 10.0, ROT_Y180), "greenhouse", require_connected=True)
        # Update actual roof top for cargo box seating (`y_ws_stud` = plate top where cargo box mounts cleanly!)
        f["y_roof_actual"] = y_ws_stud + 8.0

    elif spec.roof_style == "three_box_sedan":
        # BMW M3 E30 / CLASSIC SEDAN (`92583` curved windscreen!): Flush 1-plate roof (`top = y_ws_stud - 8`, ZERO step!)
        z_roof_end = min(z_ws_rear + 80.0, z_r)
        y_plate_bot = y_ws_stud + 8.0
        z_win = z_ws_rear + 10.0
        while z_win <= z_roof_end - 9.0:
            is_rear_arch = abs(z_win - z_r) <= 35.0
            is_c_pillar = (z_win + 20.0 > z_roof_end - 9.0)
            col_w = body if is_c_pillar else glass
            y_cur = y_arch if is_rear_arch else -64.0
            while y_cur - 24.0 >= y_plate_bot - 0.5:
                for sx in (-50.0, 50.0):
                    world.try_place("3005", col_w, world.catalog.place_bottom_at("3005", sx, y_cur, z_win, ROT_Y0), "greenhouse", require_connected=True)
                y_cur -= 24.0
            while y_cur - 8.0 >= y_plate_bot - 0.5:
                for sx in (-50.0, 50.0):
                    world.try_place("3024", col_w, world.catalog.place_bottom_at("3024", sx, y_cur, z_win, ROT_Y0), "greenhouse", require_connected=True)
                y_cur -= 8.0
            z_win += 20.0
        # Horizontal classic trunk deck behind C-pillars
        z_trunk = list(np.arange(z_roof_end - 10.0, z_tail - 5.0, 20.0))
        if z_trunk:
            for cx in (-50.0, -30.0, -10.0, 10.0, 30.0, 50.0):
                z_use = [z for z in z_trunk if not (abs(cx) >= 45.0 and abs(z - z_r) <= 35.0) and not (abs(cx) >= 45.0 and z < z_roof_end)]
                if z_use:
                    c_t = (acc if acc != body else body) if (spec.hood_detail == "center_stripe" and abs(cx) <= 15.0) else body
                    build_sculpted_top_strip(
                        world, cx, z_use, [y_arch] * len(z_use), [c_t] * len(z_use),
                        y_support_bottom=-24.0, support_color=trim, region="rear_deck", allow_curved=False,
                    )
        # Rear bulkhead & crystal-clear `3065` backlight glass up to roof plate
        for y_l in (-24.0, -32.0, -40.0, -48.0, -56.0, -64.0):
            fill_plate_layer(world, -40.0, 40.0, z_roof_end - 20.0, z_roof_end, y_l, body if y_l <= -56 else trim, "rear_deck")
        for sx in (-20.0, 20.0):
            y_cur = -72.0
            while y_cur - 24.0 >= y_plate_bot - 0.5:
                world.try_place("3065", glass, world.catalog.place_bottom_at("3065", sx, y_cur, z_roof_end - 10.0, ROT_Y0), "greenhouse", require_connected=True)
                y_cur -= 24.0
            while y_cur - 8.0 >= y_plate_bot - 0.5:
                world.try_place("3023", glass, world.catalog.place_bottom_at("3023", sx, y_cur, z_roof_end - 10.0, ROT_Y0), "greenhouse", require_connected=True)
                y_cur -= 8.0
        # Recessed roof plate behind `92583` (`bottom = y_plate_bot`) + 100% FLUSH tiles spanning `92583` + roof!
        fill_plate_layer(world, -60.0, 60.0, z_ws_rear, z_roof_end, y_plate_bot, roof_col, "greenhouse", stagger=False)
        for cx in (-50.0, -30.0, -10.0, 10.0, 30.0, 50.0):
            c_r = (acc if acc != body else roof_col) if (spec.hood_detail == "center_stripe" and abs(cx) <= 15.0) else roof_col
            z_rt = list(np.arange(z_ws_rear - 10.0, z_roof_end - 5.0, 20.0))
            for off, _, tid in decompose_stud_span(len(z_rt), TILE_LENGTHS_1W):
                cz = (z_ws_rear - 20.0) + off * 20.0
                world.try_place(tid, c_r, world.catalog.place_bottom_at(tid, cx, y_ws_stud, cz, ROT_Y90), "greenhouse", require_connected=True)
        # Smoothly cap any rear arch studs at X = ±50 strictly behind the C-pillar (`z_roof_end .. z_r + 40`)
        for sx in (-50.0, 50.0):
            zc_a = z_roof_end + 10.0
            while zc_a <= z_r + 35.0:
                world.try_place("3070b", body, world.catalog.place_bottom_at("3070b", sx, y_arch, zc_a, ROT_Y0), "rear_deck", require_connected=True)
                zc_a += 20.0

    elif spec.roof_style == "fastback_teardrop":
        # REAL HUMAN FASTBACK (Porsche 911 GT3 RS with `65632`+`69729`+`61678`, Mustang GT350R with `92583`+`60477`+14° hinged `60581`!)
        if ws_part == "92583":
            # MUSTANG GT350R / CLASSIC FASTBACK (exact `Linse_Ford_Mustang_GT350R_8w_V1.io` architecture!):
            # 1. Open sleek door window behind `92583` (`z_ws_rear + 10`) + crisp solid B-pillar (`z_roof_end - 10`) + flush striped roof!
            z_roof_end = min(z_ws_rear + 40.0, z_r - 40.0)
            y_plate_bot = y_ws_stud + 8.0  # -104 -> top = -112 (exact flush match with 92583 studs!)
            for sx in (-50.0, 50.0):
                y_cur = -64.0
                while y_cur - 24.0 >= y_plate_bot - 0.5:
                    world.try_place("3005", body, world.catalog.place_bottom_at("3005", sx, y_cur, z_roof_end - 10.0, ROT_Y0), "greenhouse", require_connected=True)
                    y_cur -= 24.0
                while y_cur - 8.0 >= y_plate_bot - 0.5:
                    world.try_place("3024", body, world.catalog.place_bottom_at("3024", sx, y_cur, z_roof_end - 10.0, ROT_Y0), "greenhouse", require_connected=True)
                    y_cur -= 8.0
            fill_plate_layer(world, -60.0, 60.0, z_ws_rear, z_roof_end, y_plate_bot, roof_col, "greenhouse", stagger=False)
            for cx in (-50.0, -30.0, -10.0, 10.0, 30.0, 50.0):
                c_r = (acc if acc != body else roof_col) if (spec.hood_detail == "center_stripe" and abs(cx) <= 15.0) else roof_col
                z_rt = list(np.arange(z_ws_rear - 10.0, z_roof_end - 5.0, 20.0))
                for off, _, tid in decompose_stud_span(len(z_rt), TILE_LENGTHS_1W):
                    cz = (z_ws_rear - 20.0) + off * 20.0
                    world.try_place(tid, c_r, world.catalog.place_bottom_at(tid, cx, y_ws_stud, cz, ROT_Y90), "greenhouse", require_connected=True)
            # 2. REAL 14..16-deg HINGED `60581` CLEAR FASTBACK REAR WINDOW + coplanar `15207` header!
            h_res = solve_hinged_fastback_fit(
                world, z_roof_end, y_ws_stud - 8.0,
                z_rear_limit=z_tail - 30.0, y_deck_base=-24.0,
                glass_col=glass, header_col=roof_col, hinge_col=trim, region="rear_deck",
            )
            z_trunk_start = (h_res["z_hinge"] + 10.0) if h_res is not None else (z_roof_end + 80.0)
            # 3. REAL `60477` SLOPED WEDGE C-PILLARS (`X = ±50`) sweeping unbroken RIGHT OVER the rear arch!
            build_flush_c_pillars(
                world, "mustang_wedge", z_roof_end, z_r, z_tail, y_ws_stud - 8.0,
                body, trim, y_arch_top=y_arch, region="rear_deck",
            )
            # 4. Crisp horizontal rear trunk deck behind the hinge (`z_trunk_start .. z_tail`) with matching center stripe!
            z_tr = list(np.arange(z_trunk_start + 10.0, z_tail - 5.0, 20.0))
            if z_tr:
                for cx in (-30.0, -10.0, 10.0, 30.0):
                    c_t = (acc if acc != body else body) if (spec.hood_detail == "center_stripe" and abs(cx) <= 15.0) else body
                    build_sculpted_top_strip(
                        world, cx, z_tr, [y_arch + 8.0] * len(z_tr), [c_t] * len(z_tr),
                        y_support_bottom=-24.0, support_color=trim, region="rear_deck", allow_curved=False,
                    )
        else:
            # PORSCHE 911 GT3 RS / MODERN FASTBACK (`65632` + flush `69729` tile ALREADY forms the roof — ZERO floating lid!!):
            # 1. REAL 14-deg HINGED `60581` CLEAR GLASS + coplanar `15207` HEADER sweeping straight off `65632`!
            h_res = solve_hinged_fastback_fit(
                world, z_ws_rear, y_roof_actual,
                z_rear_limit=z_tail - 30.0, y_deck_base=-24.0,
                glass_col=glass, header_col=roof_col, hinge_col=trim, region="rear_deck",
            )
            z_after_hinge = (h_res["z_hinge"] + 10.0) if h_res is not None else z_ws_rear
            # 2. REAL `61678` CURVED FLYING BUTTRESSES (`X = ±50`) + smoked quarter-window pocket bridging RIGHT OVER `z_r`!
            build_flush_c_pillars(
                world, "curved_buttress", z_ws_rear, z_r, z_tail, y_roof_actual,
                body, trim, y_arch_top=y_arch, region="rear_deck",
            )
            # 3. Clean interlocked rear engine deck behind the hinged glass (`z_after_hinge .. z_tail`) up to `-64`!
            #    Interlocking up to `-64` lets GT wing pylons mount cleanly ON TOP of `-64` -> 100% `bm plan` certified!
            if z_tail - z_after_hinge >= 20.0:
                for y_d in (-24.0, -32.0, -40.0, -48.0, -56.0):
                    fill_plate_layer(world, -40.0, 40.0, z_after_hinge, z_tail - 20.0, y_d, trim, "rear_deck", stagger=(int(abs(y_d)) // 8) % 2 == 1)
                # Also bridge cleanly onto the `99207` rear bracket lip (`z_tail - 20 .. z_tail`) at `-56` (above the `-56` bracket top)!
                fill_plate_layer(world, -40.0, 40.0, z_after_hinge, z_tail, -56.0, trim, "rear_deck", stagger=False)
                z_tail_deck = list(np.arange(z_after_hinge + 10.0, z_tail - 5.0, 20.0))
                for cx in (-30.0, -10.0, 10.0, 30.0):
                    col_d = trim if abs(cx) <= 15.0 else body
                    for z_t in z_tail_deck:
                        world.try_place("3070b", col_d, world.catalog.place_bottom_at("3070b", cx, -64.0, z_t, ROT_Y0), "rear_deck", require_connected=True)

    else:
        # MID-ENGINE SUPERCAR (Audi R8 with `65632`+`69729`, Countach & Ferrari F40 with bare `65633` — ZERO floating lid!!):
        h_res = None
        if ws_part == "65632":
            # 1. REAL 14-deg HINGED `60581` SMOKED V10 ENGINE GLASS + coplanar `15207` HEADER (`Linse_Audi_R8` technique!)
            h_res = solve_hinged_fastback_fit(
                world, z_ws_rear, y_roof_actual,
                z_rear_limit=z_tail - 30.0, y_deck_base=-24.0,
                glass_col=glass, header_col=roof_col, hinge_col=trim, region="rear_deck",
            )
            # Dark visible V10 engine block detail tucked cleanly UNDER the tilted smoked glass!
            fill_plate_layer(world, -20.0, 20.0, z_ws_rear + 20.0, z_tail - 60.0, -32.0, trim, "rear_deck")
            world.try_place("2412b", spec.col("metallic", "wheel"), world.catalog.place_bottom_at("2412b", 0.0, -40.0, z_ws_rear + 50.0, ROT_Y0), "rear_deck")
            # 2. REAL `61678` CURVED FLYING BUTTRESSES (`X = ±50`) + dark quarter-window pocket bridging RIGHT OVER `z_r`!
            build_flush_c_pillars(
                world, "curved_buttress", z_ws_rear, z_r, z_tail, y_roof_actual,
                body, trim, y_arch_top=y_arch, region="rear_deck",
            )
        else:
            # `65633` (Countach / Ferrari F40 — exact `Alex_Qwerty_Countach.io` low wedge profile, ZERO box lid, ZERO exposed firewall studs!):
            # Solid flush dark cabin rear firewall right behind `65633` (`Z = z_ws_rear .. z_ws_rear + 20`, up to `-72`)
            # capped immediately by 100% studless curved `11477` fairing (`z_ws_rear .. z_ws_rear + 40`, crest `-88`)!
            for y_fw in (-24.0, -32.0, -40.0, -48.0, -56.0, -64.0):
                fill_plate_layer(world, -40.0, 40.0, z_ws_rear, z_ws_rear + 20.0, y_fw, trim if y_fw > -60 else body, "rear_deck", stagger=(int(abs(y_fw)) // 8) % 2 == 1)
            for cx in (-30.0, -10.0, 10.0, 30.0):
                world.try_place("11477", body if abs(cx) > 15.0 else trim, world.catalog.place_bottom_at("11477", cx, -72.0, z_ws_rear + 20.0, ROT_Y180), "rear_deck", require_connected=True)
            # REAL `61678` FLUSH FLYING BUTTRESSES (`X = ±50`, crest `-96`) bridging RIGHT OVER `z_r` with ZERO air gap!
            build_flush_c_pillars(
                world, "wedge_supercar_buttress", z_ws_rear, z_r, z_tail, y_roof_actual,
                body, trim, y_arch_top=y_arch, region="rear_deck",
            )

        # 3. Center engine deck (`X = -30..+30`): if hinged glass already covers it, tile ONLY behind hinge;
        #    otherwise build the signature recessed `61409` slotted black louvers flanked by smooth sloped haunches!
        z_start_louver = (h_res["z_hinge"] + 10.0) if h_res is not None else (z_ws_rear + 40.0)
        z_deck = list(np.arange(z_start_louver + 10.0, z_tail - 5.0, 20.0))
        if z_deck:
            m_d = len(z_deck)
            for cx in (-30.0, -10.0, 10.0, 30.0):
                if abs(cx) <= 15.0 and m_d >= 2 and h_res is None:
                    for y_sub in (-32.0, -40.0, -48.0, -56.0):
                        fill_plate_layer(world, cx - 10.0, cx + 10.0, z_start_louver, z_tail - 20.0, y_sub, trim, "rear_deck")
                    k_l = 0
                    while k_l + 1 < m_d:
                        cz_l = 0.5 * (z_deck[k_l] + z_deck[k_l + 1])
                        y_l_bot = -64.0 if k_l == 0 else -56.0
                        if y_l_bot == -64.0:
                            world.try_place("3023", trim, world.catalog.place_bottom_at("3023", cx, -56.0, cz_l, ROT_Y90), "rear_deck")
                        if world.try_place("61409", trim, world.catalog.place_bottom_at("61409", cx, y_l_bot, cz_l, ROT_Y180), "rear_deck", require_connected=True) is None:
                            world.try_place("2412b", trim, world.catalog.place_bottom_at("2412b", cx, -64.0, cz_l, ROT_Y90), "rear_deck", require_connected=True)
                        k_l += 2
                    if m_d % 2 == 1:
                        world.try_place("3070b", trim, world.catalog.place_bottom_at("3070b", cx, -56.0, z_deck[-1], ROT_Y0), "rear_deck", require_connected=True)
                else:
                    y_d0 = (y_arch + 8.0) if h_res is not None else -72.0
                    ys_d = [y_d0 + (k / max(m_d - 1, 1)) * ((y_arch + 8.0) - y_d0) for k in range(m_d)]
                    c_d = [trim if abs(cx) <= 15.0 else (glass if spec.archetype == "supercar" else body) for _ in range(m_d)]
                    build_sculpted_top_strip(
                        world, cx, z_deck, ys_d, c_d,
                        y_support_bottom=-24.0, support_color=trim, region="rear_deck",
                        allow_curved=True, allow_wedges=False,
                    )


def _build_rear_fascia(
    world: BrickWorld,
    spec: VehicleSpec,
    f: dict[str, float],
    motifs: MotifAtlas | None = None,
) -> None:
    """Build 100%-connected layered SNOT rear fascia with live human motif grafting, finned diffuser & tapered corners!"""
    body = spec.col("primary")
    trim = spec.col("trim", "dark")
    tl = spec.col("taillight", "taillight")
    ind = spec.col("indicator", "accent")
    metal = spec.col("metallic", "wheel")
    z_tail = f["z_tail"]
    z_br = z_tail - 10.0
    prefer_sources: set[str] = f.get("prefer_sources", set())  # type: ignore[assignment]
    exclude_sources: tuple[str, ...] = f.get("exclude_sources", ())  # type: ignore[assignment]

    # Try grafting a real anchor-exact human center exhaust/diffuser subassembly at `(0, -16, z_br)` when center_twin/hidden!
    center_rear_grafted = False
    if motifs is not None and spec.exhaust_style in ("center_twin", "hidden"):
        m_hit = graft_best_human_motif(
            world,
            motifs,
            role="exhaust",
            face="rear",
            anchor_world_pos=(0.0, -16.0, z_br),
            palette=spec.palette,
            region="rear_fascia",
            symmetric=False,
            max_dims=(44.0, 44.0, 40.0),
            clip_box=(-24.0, -64.0, z_tail - 24.0, 24.0, -10.0, z_tail + 24.0),
            anchor_parts={"99207", "99780", "99781"},
            prefer_idioms={"round_exhaust", "cheese_sculpt", "slotted_intake"},
            prefer_sources=prefer_sources,
            exclude_sources=exclude_sources,
        )
        center_rear_grafted = m_hit is not None

    # 1. Rear-facing 99207 SNOT brackets directly on Layer 1 floor top (Y = -16.0) at Z = z_tail - 10!
    bracket_xs = [(-40.0, -16.0, z_br), (40.0, -16.0, z_br)] if center_rear_grafted else [(-40.0, -16.0, z_br), (0.0, -16.0, z_br), (40.0, -16.0, z_br)]
    place_snot_bracket_rail(world, "rear", bracket_xs, trim, "rear_fascia", bracket_part="99207")
    # Outer corner bumper wrap mated onto top of outer 99207 brackets (`X = ±60`, bottom = -24 -> `36841` at `X = ±70, bottom = -32`)!
    for sx in (-60.0, 60.0):
        world.try_place("3023", body, world.catalog.place_bottom_at("3023", sx, -24.0, z_br, ROT_Y0), "rear_fascia")
    place_snot_bracket_rail(world, "rear", [(-70.0, -32.0, z_br), (70.0, -32.0, z_br)], body, "rear_fascia", bracket_part="36841")

    z_back_recess = z_tail + 4.0
    z_back_flush = z_tail + 12.0

    # Backing plates for flush upper taillight bar!
    for sx in ((-40.0, 40.0) if center_rear_grafted else (-40.0, 0.0, 40.0)):
        mount_on_snot_face(world, "rear", "3023", trim, z_back_recess, sx, -46.0, "rear_fascia", rot_step=0, require_connected=True)

    # 3. Taillights (outward-facing sculpted SNOT tiles/rounds/angled cheese lenses!)
    if spec.taillight_style == "full_lightbar":
        if mount_on_snot_face(world, "rear", "6636", tl, z_back_flush, 0.0, -46.0, "rear_fascia", rot_step=0, require_connected=True) is None:
            for sx in (-40.0, 40.0):
                mount_on_snot_face(world, "rear", "3069b", tl, z_back_flush, sx, -46.0, "rear_fascia", rot_step=0, require_connected=True)
    elif spec.taillight_style == "quad_round":
        for sx in (-50.0, -30.0, 30.0, 50.0):
            mount_on_snot_face(world, "rear", "98138", tl, z_back_flush, sx, -46.0, "rear_fascia", rot_step=0, require_connected=True)
        if not center_rear_grafted:
            mount_on_snot_face(world, "rear", "2412b", trim, z_back_flush, 0.0, -46.0, "rear_fascia", rot_step=0, require_connected=True)
    elif spec.taillight_style == "wedge_cluster":
        for sx, r_step in ((-50.0, 3), (50.0, 1)):
            if mount_on_snot_face(world, "rear", "54200", ind, z_back_flush, sx, -46.0, "rear_fascia", rot_step=r_step, require_connected=True) is None:
                mount_on_snot_face(world, "rear", "3070b", ind, z_back_flush, sx, -46.0, "rear_fascia", rot_step=0, require_connected=True)
        for sx in (-30.0, 30.0):
            mount_on_snot_face(world, "rear", "3070b", tl, z_back_flush, sx, -46.0, "rear_fascia", rot_step=0, require_connected=True)
        if not center_rear_grafted:
            mount_on_snot_face(world, "rear", "2412b", trim, z_back_flush, 0.0, -46.0, "rear_fascia", rot_step=0, require_connected=True)
    else:
        for sx in (-40.0, 40.0):
            mount_on_snot_face(world, "rear", "3069b", tl, z_back_flush, sx, -46.0, "rear_fascia", rot_step=0, require_connected=True)
        if not center_rear_grafted:
            mount_on_snot_face(world, "rear", "3069b", trim, z_back_flush, 0.0, -46.0, "rear_fascia", rot_step=0, require_connected=True)

    # Aerodynamic tapered outer rear bumper corners (`54200` sideways cheese slopes: rear step=3 left, rear step=1 right!)
    for sx, r_step in ((-70.0, 3), (70.0, 1)):
        c_col = tl if spec.taillight_style == "full_lightbar" else body
        if mount_on_snot_face(world, "rear", "54200", c_col, z_back_recess, sx, -30.0, "rear_fascia", rot_step=r_step, require_connected=True) is None:
            mount_on_snot_face(world, "rear", "3070b", c_col, z_back_recess, sx, -30.0, "rear_fascia", rot_step=0, require_connected=True)

    # 4. Lower rear license plate, finned diffuser strakes (`54200` downward step=2) & metallic exhaust tips!
    if not center_rear_grafted:
        mount_on_snot_face(world, "rear", "3069b", 15, z_back_recess, 0.0, -26.0, "rear_fascia", rot_step=0, require_connected=True)
    if spec.exhaust_style == "quad_outer":
        for sx in (-50.0, -30.0, 30.0, 50.0):
            mount_on_snot_face(world, "rear", "6141", metal, z_back_recess, sx, -26.0, "rear_fascia", rot_step=0, require_connected=True)
    elif spec.exhaust_style == "dual_outer":
        for sx in (-50.0, 50.0):
            mount_on_snot_face(world, "rear", "6141", metal, z_back_recess, sx, -26.0, "rear_fascia", rot_step=0, require_connected=True)
        # Sculpted finned diffuser strakes (`54200` sloping downward) inboard of dual exhausts!
        for sx in (-30.0, 30.0):
            mount_on_snot_face(world, "rear", "54200", trim, z_back_recess, sx, -26.0, "rear_fascia", rot_step=2, require_connected=True)
    elif spec.exhaust_style == "center_twin":
        if not center_rear_grafted:
            for sx in (-10.0, 10.0):
                mount_on_snot_face(world, "rear", "6141", metal, z_back_recess, sx, -26.0, "rear_fascia", rot_step=0, require_connected=True)
        for sx in (-40.0, 40.0):
            mount_on_snot_face(world, "rear", "2412b", trim, z_back_recess, sx, -26.0, "rear_fascia", rot_step=0, require_connected=True)
    else:
        for sx in (-40.0, 40.0):
            mount_on_snot_face(world, "rear", "2412b", trim, z_back_recess, sx, -26.0, "rear_fascia", rot_step=0, require_connected=True)


def _find_surface_top_y(world: BrickWorld, x: float, z: float, fallback_y: float) -> float:
    best_y = None
    for b in world.bricks:
        wb = world.catalog.world_bbox(b.part, b.matrix)
        if wb[0] <= x <= wb[3] and wb[2] <= z <= wb[5]:
            # Stud knobs protrude 4 LDU above a brick's top plane (`-76` -> top plane `-72`), so ceil to 8-LDU grid!
            y_top = float(math.ceil((float(wb[1]) - 0.1) / 8.0) * 8.0)
            if best_y is None or y_top < best_y:
                best_y = y_top
    return best_y if best_y is not None else fallback_y


def _build_wing_and_accessories(world: BrickWorld, spec: VehicleSpec, f: dict[str, float]) -> None:
    """Build 100%-connected rear wing / spoiler AND optional roof cargo box / scoop."""
    body = spec.col("primary")
    trim = spec.col("trim", "dark")
    z_tail = f["z_tail"]
    y_arch = f["y_arch_top"]
    y_roof = f.get("y_roof_actual", f["y_roof_top"])

    z_wing = z_tail - 10.0
    if spec.wing_style in ("gt_wing", "delta_wedge_wing"):
        wing_col = trim if spec.wing_style == "gt_wing" else body
        y_wing_bot = y_arch - (24.0 if spec.wing_style == "gt_wing" else 16.0)
        px = 30.0 if spec.wing_style == "gt_wing" else 50.0
        # Clear any studless top slope/tile covering `(±px, z_wing - 20 .. z_wing)` so a crisp cantilever `3023`
        # plate bridges cleanly FROM `z_wing - 20` (on top of the rear deck!) OUT OVER `z_wing` (clear ABOVE the `-56` rear bracket!)
        studless_caps = {
            "3070b", "3069b", "2431", "63864", "6636", "3068b",
            "11477", "54200", "50950", "61678", "15068", "29119", "29120",
        }
        z_anchor = z_wing - 20.0
        cleared_spans: list[tuple[float, float, float, float, int]] = []
        kept = []
        for b in world.bricks:
            wb = world.catalog.world_bbox(b.part, b.matrix)
            if (
                b.region == "rear_deck"
                and b.part in studless_caps
                and (wb[0] <= -px <= wb[3] or wb[0] <= px <= wb[3])
                and (wb[5] > z_anchor - 5.0)
            ):
                cx_b = 0.5 * (wb[0] + wb[3])
                cleared_spans.append((cx_b, float(wb[4]), float(wb[2]), float(wb[5]), b.color))
            else:
                kept.append(b)
        if cleared_spans:
            world.bricks = kept
            world._reload_engine()
            # Re-cap ONLY exposed studs strictly in FRONT of `z_anchor` with 1x1 `3070b` tiles!
            for cx_b, y_bot_b, z0_b, z1_b, col_b in cleared_spans:
                z_fill = z0_b + 10.0
                while z_fill <= z_anchor - 15.0:
                    world.try_place("3070b", col_b, world.catalog.place_bottom_at("3070b", cx_b, y_bot_b, z_fill, ROT_Y0), "rear_deck", require_connected=True)
                    z_fill += 20.0
        for sx in (-px, px):
            # Discover exact rear-deck stud top at `(sx, z_anchor)` (`-64` on GT3RS, `-72` on Countach/F40 — ALWAYS above `-56` bracket!)
            y_anchor_top = _find_surface_top_y(world, sx, z_anchor, -64.0)
            y_anchor_top = min(y_anchor_top, -56.0)
            # Bridge cleanly with 1x2 plate (`3023`, `ROT_Y90`) from `z_anchor` out over `z_wing` -> 100% straight-down `bm plan` legal!
            bridge = world.try_place("3023", wing_col, world.catalog.place_bottom_at("3023", sx, y_anchor_top, z_wing - 10.0, ROT_Y90), "rear_wing", require_connected=True)
            y_cur = (y_anchor_top - 8.0) if bridge is not None else y_anchor_top
            while y_cur > y_wing_bot + 0.5:
                world.try_place("3024", wing_col, world.catalog.place_bottom_at("3024", sx, y_cur, z_wing, ROT_Y0), "rear_wing", require_connected=True)
                y_cur -= 8.0
            # Cap the exposed front stud of the `3023` bridge at `z_anchor` cleanly with a smooth `3070b` tile!
            if bridge is not None:
                world.try_place("3070b", body, world.catalog.place_bottom_at("3070b", sx, y_anchor_top - 8.0, z_anchor, ROT_Y0), "rear_wing", require_connected=True)
        world.try_place("3460", wing_col, world.catalog.place_bottom_at("3460", 0.0, y_wing_bot, z_wing, ROT_Y0), "rear_wing", require_connected=True)
        world.try_place("6636", wing_col, world.catalog.place_bottom_at("6636", 0.0, y_wing_bot - 8.0, z_wing, ROT_Y0), "rear_wing", require_connected=True)
        for sx in (-70.0, 70.0):
            world.try_place("54200", body, world.catalog.place_bottom_at("54200", sx, y_wing_bot - 8.0, z_wing, ROT_Y0 if spec.wing_style == "gt_wing" else ROT_Y180), "rear_wing", require_connected=True)

    elif spec.wing_style == "ducktail":
        for sx in (-50.0, -30.0, -10.0, 10.0, 30.0, 50.0):
            yt = _find_surface_top_y(world, sx, z_wing, y_arch)
            world.try_place("54200", body, world.catalog.place_bottom_at("54200", sx, yt, z_wing, ROT_Y0), "rear_wing", require_connected=True)

    elif spec.wing_style == "lip_spoiler":
        yt = _find_surface_top_y(world, 0.0, z_wing, y_arch)
        world.try_place("6636", trim, world.catalog.place_bottom_at("6636", 0.0, yt, z_wing, ROT_Y0), "rear_wing", require_connected=True)

    if spec.roof_accessory == "cargo_box":
        # Center sleek aerodynamic cargo box cleanly on the rear flat wagon roof (mated onto roof plate top = y_roof - 8)!
        z_roof_end = z_tail - 20.0
        z_box = round((0.5 * (f.get("z_ws_rear", 0.0) + 20.0 + z_roof_end)) / 20.0) * 20.0
        z_box_lo, z_box_hi = z_box - 60.0, z_box + 60.0
        # Remove ONLY center roof tiles overlapping the cargo box footprint, then re-tile any exposed stud outside `[z_box_lo, z_box_hi]`!
        cleared_roof: list[tuple[float, float, float, float, int]] = []
        kept_roof = []
        for b in world.bricks:
            wb = world.catalog.world_bbox(b.part, b.matrix)
            if (
                b.region == "greenhouse"
                and b.part in ("6636", "2431", "63864", "3069b", "3070b")
                and abs(b.matrix[0, 3]) <= 22.0
                and wb[5] > z_box_lo + 1.0 and wb[2] < z_box_hi - 1.0
            ):
                cleared_roof.append((float(b.matrix[0, 3]), float(wb[4]), float(wb[2]), float(wb[5]), b.color))
            else:
                kept_roof.append(b)
        world.bricks = kept_roof
        world._reload_engine()
        for cx_r, y_bot_r, z0_r, z1_r, col_r in cleared_roof:
            zf = z0_r + 10.0
            while zf <= z1_r - 9.0:
                if zf < z_box_lo or zf > z_box_hi:
                    world.try_place("3070b", col_r, world.catalog.place_bottom_at("3070b", cx_r, y_bot_r, zf, ROT_Y0), "greenhouse", require_connected=True)
                zf += 20.0
        y_box_bot = y_roof - 8.0
        world.try_place("3795", trim, world.catalog.place_bottom_at("3795", 0.0, y_box_bot, z_box, ROT_Y90), "roof_accessory", require_connected=True)
        for sx in (-10.0, 10.0):
            world.try_place("11477", trim, world.catalog.place_bottom_at("11477", sx, y_box_bot - 8.0, z_box - 40.0, ROT_Y0), "roof_accessory", require_connected=True)
            world.try_place("11477", trim, world.catalog.place_bottom_at("11477", sx, y_box_bot - 8.0, z_box + 40.0, ROT_Y180), "roof_accessory", require_connected=True)
        world.try_place("3068b", trim, world.catalog.place_bottom_at("3068b", 0.0, y_box_bot - 8.0, z_box, ROT_Y0), "roof_accessory", require_connected=True)
    elif spec.roof_accessory == "roof_scoop":
        z_sc = f.get("z_ws_rear", 0.0)
        world.try_place("54200", trim, world.catalog.place_bottom_at("54200", 0.0, y_roof, z_sc, ROT_Y0), "roof_accessory")
    elif spec.roof_accessory == "lightbar":
        z_lb = f.get("z_ws_rear", 0.0)
        world.try_place("3069b", 36, world.catalog.place_bottom_at("3069b", -20.0, y_roof, z_lb, ROT_Y0), "roof_accessory")
        world.try_place("3069b", 33, world.catalog.place_bottom_at("3069b", 20.0, y_roof, z_lb, ROT_Y0), "roof_accessory")


REGION_BUILDERS = {
    "doors_flank": lambda w, s, f, m: _build_doors_flank(w, s, f, m),
    "hood": lambda w, s, f, m: _build_hood_and_front_fenders(w, s, f),
    "front_fascia": lambda w, s, f, m: _build_front_fascia(w, s, f, m),
    "greenhouse": lambda w, s, f, m: (_place_windscreen_hero(w, s, f), _build_greenhouse_and_rear_deck(w, s, f)),
    "rear_deck": lambda w, s, f, m: _build_greenhouse_and_rear_deck(w, s, f),
    "rear_fascia": lambda w, s, f, m: _build_rear_fascia(w, s, f, m),
    "rear_wing": lambda w, s, f, m: _build_wing_and_accessories(w, s, f),
    "roof_accessory": lambda w, s, f, m: _build_wing_and_accessories(w, s, f),
}


def compile_vehicle(
    world: BrickWorld,
    spec: VehicleSpec,
    motifs: MotifAtlas | None = None,
    *,
    prefer_sources: set[str] | None = None,
    exclude_sources: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Compile a complete, zero-overlap, 1-connected-component 8-wide vehicle MOC.

    Hero-first ordering: Chassis/Wheels/Arches -> Moulded Windscreen -> SNOT Front & Rear Fascias
    (with live anchor-exact human motif grafting!) -> SNOT Doors -> Sculpted Hood/Fenders ->
    Roof/Rear Deck -> Wing/Accessories.
    """
    spec.normalized()
    world.clear()
    frame: dict[str, Any] = _geometry_frame(spec)
    frame["prefer_sources"] = set(prefer_sources or ())
    frame["exclude_sources"] = tuple(exclude_sources)
    _build_chassis_and_wheels(world, spec, frame)
    _place_windscreen_hero(world, spec, frame)
    _build_front_fascia(world, spec, frame, motifs)
    _build_rear_fascia(world, spec, frame, motifs)
    _build_doors_flank(world, spec, frame, motifs)
    _build_hood_and_front_fenders(world, spec, frame)
    _build_greenhouse_and_rear_deck(world, spec, frame)
    _build_wing_and_accessories(world, spec, frame)
    world.prune_disconnected(protected_regions={"chassis_wheels", "wheels", "arches"})
    return frame


CANONICAL_REGION_ORDER: tuple[str, ...] = (
    "greenhouse_hero",
    "front_fascia",
    "rear_fascia",
    "doors_flank",
    "hood",
    "greenhouse_roof_deck",
    "rear_wing",
    "roof_accessory",
)


def rebuild_vehicle_regions(
    world: BrickWorld,
    spec: VehicleSpec,
    frame: dict[str, Any],
    regions: list[str],
    motifs: MotifAtlas | None = None,
) -> None:
    """Surgically unlock & recompile ONLY the named defective region(s) in strict HERO-FIRST order, pinning everything else!"""
    to_remove = set(regions)
    # Coupled boundary invariants:
    # - Rebuilding greenhouse or rear_deck rebuilds both + rear_wing/roof_accessory cleanly
    # - Rebuilding front_fascia or hood together respects fascia-before-hood ordering
    if "greenhouse" in to_remove or "rear_deck" in to_remove:
        to_remove.update({"greenhouse", "rear_deck", "rear_wing", "roof_accessory"})
    if "rear_wing" in to_remove or "roof_accessory" in to_remove:
        to_remove.update({"rear_wing", "roof_accessory"})
    if "front_fascia" in to_remove:
        to_remove.add("hood")
    if "rear_fascia" in to_remove:
        to_remove.update({"rear_deck", "rear_wing"})

    # Keep only valid editable regions (NEVER touch pinned chassis_wheels, wheels, arches, interior!)
    editable = {"front_fascia", "rear_fascia", "doors_flank", "hood", "greenhouse", "rear_deck", "rear_wing", "roof_accessory"}
    to_remove &= editable
    if not to_remove:
        return

    world.remove_regions(to_remove)

    # Execute strictly in HERO-FIRST canonical order so windscreen & SNOT brackets ALWAYS lock in before hood/deck/wing!
    if "greenhouse" in to_remove:
        _place_windscreen_hero(world, spec, frame)
    if "front_fascia" in to_remove:
        _build_front_fascia(world, spec, frame, motifs)
    if "rear_fascia" in to_remove:
        _build_rear_fascia(world, spec, frame, motifs)
    if "doors_flank" in to_remove:
        _build_doors_flank(world, spec, frame, motifs)
    if "hood" in to_remove:
        _build_hood_and_front_fenders(world, spec, frame)
    if "greenhouse" in to_remove or "rear_deck" in to_remove:
        _build_greenhouse_and_rear_deck(world, spec, frame)
    if "rear_wing" in to_remove or "roof_accessory" in to_remove:
        _build_wing_and_accessories(world, spec, frame)

    world.prune_disconnected(protected_regions={"chassis_wheels", "wheels", "arches"})
