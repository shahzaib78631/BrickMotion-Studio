"""Human Design Understanding Engine (`HumanDesignBrain` & `HumanDesignKB`).

Deeply analyzes real human LEGO MOCs (`.io`, `.ldr`, `.mpd`) via `libbmcore` to
understand *how* master human builders achieve clean, cohesive, non-blocky shapes:
  1. Exact canonical proportions (wheelbase, overhangs, width/length/height, windscreen/arch/wheel pairings)
  2. Orientation breakdown (vertical vs horizontal SNOT vs angled pieces) & surface smoothness
  3. Zone-by-zone human craftsmanship idioms extracted directly from the real mate graph:
     - `curved_snot_bumper` (99207/99780 + 15068/11477/85984)
     - `slotted_grille_intake` (61409 / 2412b recessed air intakes & hood vents)
     - `cheese_angled_lights` (54200 / 85984 sideways lamps & corner wraps)
     - `curved_wedge_fenders` (29119/29120 / 80177/80178 flush wheel-arch transitions)
     - `inverted_skirt_diffuser` (24201 inverted curved slopes on splitters/rockers/diffusers)
     - `triangular_livery_flank` (35787 / 5091 / 5092 geometric door cladding)
     - `clip_bar_aero_wing` (15712 / 48336 / 2540 / 60478 articulated wings & spoilers)
     - `louvered_engine_deck` (61409 / 2412b / 85984 mid-engine louvers)
     - `clear_panel_greenhouse` (4865b / 6231 / 3065 sleek side glazing)
     - `half_stud_jumper_offset` (15573 / 3794b / 3386 half-stud offset transitions)
  4. Anchor-exact reusable human SNOT subassemblies ready for direct grafting into live builds!

Supports both:
  - Corpus-wide learning across all human MOCs (`build_human_design_kb`)
  - Single-MOC study (`study_human_moc(path)`) so users can point BrickArchitect at
    *any* human `.ldr`/`.mpd`/`.io` design to inspect its engineering and inspire new MOCs!
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Any

import numpy as np

from brickgen.native import BrickGenNative, ROOT
from brickgen.part_knowledge import DEFAULT_DATA, part_id

from .motifs import (
    CHEESE_PARTS,
    CLIP_WING_PARTS,
    CURVED_SLOPE_PARTS,
    EXHAUST_PARTS,
    HEADLIGHT_COLORS,
    HumanMotif,
    LIGHT_COLORS,
    NEUTRAL_TRIM,
    SCULPT_EXTERIOR,
    SNOT_CARRIERS,
    TAILLIGHT_COLORS,
    WEDGE_TILE_PARTS,
    WINDSCREEN_PARTS,
    detect_model_canonical_axes,
    extract_motifs_from_loaded_model,
)

DEFAULT_KB_PATH = ROOT / ".cache/brickgen/human-design-kb.json"
TECHNIQUES_DOC_PATH = ROOT / "python/knowledge/construction-techniques.json"

ARCH_PARTS = {"18974", "35789", "50745", "65735", "41854", "62361"}
WHEEL_PARTS = {"18976", "18977", "65789", "65790", "55981", "55982", "50945", "6014", "42610"}
CLEAR_PANEL_PARTS = {"4865b", "4865a", "4865", "6231", "3065", "2362b", "59349", "87552"}
JUMPER_OFFSET_PARTS = {"15573", "3794b", "3794a", "3386", "87580"}
GRILLE_PARTS = {"2412b", "2877", "61409"}
ROUND_LAMP_PARTS = {"6141", "98138", "4073"}
TOP_LIVERY_ZONES = {"hood", "greenhouse_roof", "rear_deck"}

STOP_WORDS = {
    "moc", "io", "ldr", "mpd", "for", "the", "and", "with", "pcs", "res", "bcs", "kcl", "pcl", "psc",
    "mod", "v1", "v2", "v3", "8w", "car", "by", "in", "of", "a", "an", "to", "build", "lego",
}


def _tokenize_title(text: str) -> list[str]:
    raw = re.findall(r"[a-z0-9]+", text.lower())
    return [t for t in raw if len(t) >= 2 and t not in STOP_WORDS]


def _guess_archetype(title: str, ws_part: str, length_studs: float, snot_ratio: float) -> str:
    tl = title.lower()
    if any(k in tl for k in ("countach", "diablo", "stratos", "f40", "esprit", "testarossa", "wedge", "de tomaso")):
        return "wedge_80s"
    if any(k in tl for k in ("rs6", "avant", "wagon", "estate", "shooting brake", "van", "jeep", "suv", "truck", "pickup")):
        return "wagon_avant"
    if any(k in tl for k in ("mustang", "camaro", "challenger", "charger", "falcon", "chevelle", "cuda", "barracuda", "muscle", "corvette c3")):
        return "muscle"
    if any(k in tl for k in ("bmw", "m3", "e30", "skyline", "gtr", "r32", "r34", "civic", "lancer", "evo", "impreza", "golf", "sedan", "rally", "delta", "lexus", "ls400", "ls430", "touring")):
        return "touring_sedan"
    if any(k in tl for k in ("roadster", "spyder", "spider", "convertible", "cabrio", "targa", "miata", "s2000")):
        return "roadster"
    if any(k in tl for k in ("911", "porsche", "gt3", "carrera", "aston", "db9", "db11", "vantage", "jaguar", "supra", "nsx", "rx7")):
        return "gt_fastback"
    if any(k in tl for k in ("ferrari", "lamborghini", "mclaren", "bugatti", "pagani", "koenigsegg", "r8", "huracan", "ford gt", "senna", "corvette", "c8")):
        return "supercar"
    if ws_part == "4176":
        return "touring_sedan"
    if ws_part == "62360":
        return "roadster"
    if length_studs >= 21.0 or snot_ratio >= 0.22:
        return "supercar"
    return "gt_fastback"


def _classify_piece_zone(
    part: str,
    color: int,
    rel_front_to_rear: float,
    rel_lat: float,
    rel_y: float,
) -> str:
    if part in WINDSCREEN_PARTS or (color == 40 and rel_y < 0.50):
        return "greenhouse_roof"
    if rel_front_to_rear < 0.20:
        if color in HEADLIGHT_COLORS:
            return "headlights"
        return "front_nose"
    if rel_front_to_rear < 0.42:
        if rel_y < 0.55 and abs(rel_lat - 0.5) < 0.36:
            return "hood"
        return "front_nose" if abs(rel_lat - 0.5) < 0.35 else "side_flanks"
    if rel_front_to_rear > 0.80:
        if color in TAILLIGHT_COLORS:
            return "taillights_rear"
        if part in EXHAUST_PARTS or rel_y > 0.65:
            return "diffuser_exhaust"
        if (part in CLIP_WING_PARTS or rel_y < 0.32):
            return "wing_spoiler"
        return "taillights_rear"
    if rel_y < 0.36:
        return "greenhouse_roof" if rel_front_to_rear < 0.65 else "rear_deck"
    if abs(rel_lat - 0.5) > 0.28:
        return "side_flanks"
    return "rear_deck" if rel_front_to_rear > 0.58 else "greenhouse_roof"


def _detect_zone_idioms(
    zone_parts: list[str],
    zone_colors: list[int],
    zone_snot_flags: list[bool],
    mated_pairs: list[tuple[str, str]],
) -> list[str]:
    ps = set(zone_parts)
    cs = set(zone_colors)
    idioms: list[str] = []
    has_snot = any(zone_snot_flags) or bool(ps & SNOT_CARRIERS)

    if has_snot and (ps & CURVED_SLOPE_PARTS):
        idioms.append("curved_snot_bumper")
    if "61409" in ps or "2412b" in ps:
        idioms.append("slotted_grille_intake")
    if has_snot and (ps & CHEESE_PARTS) and (cs & LIGHT_COLORS):
        idioms.append("cheese_angled_lights")
    elif has_snot and (ps & CHEESE_PARTS):
        idioms.append("cheese_snot_sculpt")
    if ps & {"29119", "29120", "80177", "80178"}:
        idioms.append("curved_wedge_fenders")
    if "24201" in ps:
        idioms.append("inverted_skirt_diffuser")
    if ps & {"35787", "5091", "5092", "22385"}:
        idioms.append("triangular_livery_flank")
    if ps & CLIP_WING_PARTS:
        idioms.append("clip_bar_aero_wing")
    if ("61409" in ps or "2412b" in ps or "85984" in ps) and not (cs & HEADLIGHT_COLORS):
        idioms.append("louvered_engine_deck")
    if ps & CLEAR_PANEL_PARTS:
        idioms.append("clear_panel_greenhouse")
    if ps & JUMPER_OFFSET_PARTS:
        idioms.append("half_stud_jumper_offset")

    # Also detect frequent real carrier->exterior mate pairs (e.g. "99207+15068")
    pair_cnt = Counter()
    for a, b in mated_pairs:
        if a in SNOT_CARRIERS and b in SCULPT_EXTERIOR:
            pair_cnt[f"{a}+{b}"] += 1
        elif b in SNOT_CARRIERS and a in SCULPT_EXTERIOR:
            pair_cnt[f"{b}+{a}"] += 1
    for pair_tag, _ in pair_cnt.most_common(2):
        idioms.append(f"pair:{pair_tag}")
    return idioms


def _detect_interior_color(
    colors: list[int],
    piece_zones: list[str],
    rel_lat: np.ndarray,
    rel_y: np.ndarray,
    primary: int,
) -> int:
    """The cabin colour: the dominant non-body colour in the central greenhouse."""
    cands = [
        colors[i]
        for i in range(len(colors))
        if piece_zones[i] == "greenhouse_roof"
        and abs(float(rel_lat[i]) - 0.5) < 0.32
        and 0.20 < float(rel_y[i]) < 0.80
        and colors[i] not in LIGHT_COLORS
        and colors[i] not in (40, primary)
    ]
    if not cands:
        return 72
    return Counter(cands).most_common(1)[0][0]


def _detect_rebuild_descriptors(
    names: list[str],
    colors: list[int],
    centers: np.ndarray,
    piece_zones: list[str],
    up_y: np.ndarray,
    lat_offset: np.ndarray,
    rel_y: np.ndarray,
    lat_axis: int,
    primary: int,
    secondary: int,
    accent: int,
    interior: int,
) -> dict[str, Any]:
    """Learn livery, grille, lamp and bumper descriptors from one human model."""
    n = len(names)

    # Livery: accent-coloured top-facing parts on hood / roof / rear deck.
    accent_idx = [
        i
        for i in range(n)
        if colors[i] == accent and piece_zones[i] in TOP_LIVERY_ZONES and up_y[i] > 0.80
    ]
    surfaces = sorted({piece_zones[i] for i in accent_idx})
    offs = sorted({round(float(lat_offset[i]) * 2.0) / 2.0 for i in accent_idx})
    if offs:
        pos = [o for o in offs if o > 0.25]
        neg = [o for o in offs if o < -0.25]
        twin = bool(pos and neg and min(min(pos), -max(neg)) >= 0.75)
        if twin:
            width = (max(pos) - min(pos) + 1.0) if len(pos) > 1 else 1.0
            gap = max(0.0, (min(pos) - 0.5) - (max(neg) + 0.5))
        else:
            width = max(1.0, (max(offs) - min(offs)) + 1.0)
            gap = 0.0
        stripe_pattern = "twin" if twin else "center"
    else:
        stripe_pattern, width, gap = "none", 1.0, 2.0

    # Front grille: the grille-tile footprint on the nose.
    grille_idx = [
        i
        for i in range(n)
        if names[i] in GRILLE_PARTS and piece_zones[i] in ("front_nose", "headlights")
    ]
    if grille_idx:
        gl = [float(centers[i, lat_axis]) for i in grille_idx]
        grille_width = max(2, min(6, int(round((max(gl) - min(gl)) / 20.0 + 2.0))))
        grille_rows = len({int(round(float(centers[i, 1]) / 20.0)) for i in grille_idx})
    else:
        grille_width, grille_rows = 0, 0

    lamp_idx = [
        i
        for i in range(n)
        if names[i] in ROUND_LAMP_PARTS
        and piece_zones[i] in ("front_nose", "headlights")
        and colors[i] in HEADLIGHT_COLORS
    ]
    lamp_count = len(lamp_idx)

    # Front bumper band: the dominant non-body metal in the nose.
    bumper_idx = [
        i
        for i in range(n)
        if piece_zones[i] in ("front_nose", "headlights")
        and 0.25 < float(rel_y[i]) < 0.85
        and colors[i] not in LIGHT_COLORS
        and colors[i] not in (primary, accent, interior, 40)
    ]
    if bumper_idx:
        bumper_color = Counter(colors[i] for i in bumper_idx).most_common(1)[0][0]
        bumper_bar = (
            sum(1 for i in bumper_idx if colors[i] == bumper_color) >= 2
            and bumper_color in (71, 72, 148, 179)
        )
    else:
        bumper_color, bumper_bar = 71, False

    return {
        "interior_color": interior,
        "bumper_color": bumper_color,
        "stripe_pattern": stripe_pattern,
        "stripe_color": accent,
        "stripe_width_studs": round(width, 1),
        "stripe_gap_studs": round(gap, 1),
        "stripe_surfaces": surfaces,
        "grille_width_studs": grille_width,
        "grille_rows": grille_rows,
        "lamp_count": lamp_count,
        "bumper_bar": bumper_bar,
    }


@dataclass
class ZoneTechnique:
    zone: str
    piece_count: int
    snot_ratio: float
    smooth_ratio: float
    top_parts: list[str]
    snot_carriers: list[str]
    idioms: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "zone": self.zone,
            "piece_count": self.piece_count,
            "snot_ratio": round(self.snot_ratio, 3),
            "smooth_ratio": round(self.smooth_ratio, 3),
            "top_parts": self.top_parts,
            "snot_carriers": self.snot_carriers,
            "idioms": self.idioms,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ZoneTechnique:
        return cls(
            zone=d["zone"],
            piece_count=int(d["piece_count"]),
            snot_ratio=float(d["snot_ratio"]),
            smooth_ratio=float(d["smooth_ratio"]),
            top_parts=list(d.get("top_parts", [])),
            snot_carriers=list(d.get("snot_carriers", [])),
            idioms=list(d.get("idioms", [])),
        )


@dataclass
class HumanDesignProfile:
    model_id: str
    title: str
    source_name: str
    archetype: str
    tokens: list[str]
    pieces: int
    distinct_parts: int
    width_studs: float
    length_studs: float
    height_plates: float
    wheelbase_studs: int
    front_overhang_studs: int
    rear_overhang_studs: int
    windscreen_part: str
    arch_part: str
    wheel_part: str
    snot_ratio: float
    angled_ratio: float
    smooth_ratio: float
    primary_color: int
    secondary_color: int
    accent_color: int
    zone_techniques: dict[str, ZoneTechnique] = field(default_factory=dict)
    all_idioms: list[str] = field(default_factory=list)
    motif_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "title": self.title,
            "source_name": self.source_name,
            "archetype": self.archetype,
            "tokens": self.tokens,
            "pieces": self.pieces,
            "distinct_parts": self.distinct_parts,
            "width_studs": round(self.width_studs, 2),
            "length_studs": round(self.length_studs, 2),
            "height_plates": round(self.height_plates, 2),
            "wheelbase_studs": self.wheelbase_studs,
            "front_overhang_studs": self.front_overhang_studs,
            "rear_overhang_studs": self.rear_overhang_studs,
            "windscreen_part": self.windscreen_part,
            "arch_part": self.arch_part,
            "wheel_part": self.wheel_part,
            "snot_ratio": round(self.snot_ratio, 3),
            "angled_ratio": round(self.angled_ratio, 3),
            "smooth_ratio": round(self.smooth_ratio, 3),
            "primary_color": self.primary_color,
            "secondary_color": self.secondary_color,
            "accent_color": self.accent_color,
            "zone_techniques": {k: v.to_dict() for k, v in self.zone_techniques.items()},
            "all_idioms": self.all_idioms,
            "motif_count": self.motif_count,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> HumanDesignProfile:
        return cls(
            model_id=d["model_id"],
            title=d["title"],
            source_name=d["source_name"],
            archetype=d["archetype"],
            tokens=list(d.get("tokens", [])),
            pieces=int(d["pieces"]),
            distinct_parts=int(d["distinct_parts"]),
            width_studs=float(d["width_studs"]),
            length_studs=float(d["length_studs"]),
            height_plates=float(d["height_plates"]),
            wheelbase_studs=int(d["wheelbase_studs"]),
            front_overhang_studs=int(d["front_overhang_studs"]),
            rear_overhang_studs=int(d["rear_overhang_studs"]),
            windscreen_part=str(d.get("windscreen_part", "")),
            arch_part=str(d.get("arch_part", "")),
            wheel_part=str(d.get("wheel_part", "")),
            snot_ratio=float(d["snot_ratio"]),
            angled_ratio=float(d["angled_ratio"]),
            smooth_ratio=float(d["smooth_ratio"]),
            primary_color=int(d.get("primary_color", 15)),
            secondary_color=int(d.get("secondary_color", 0)),
            accent_color=int(d.get("accent_color", 4)),
            zone_techniques={k: ZoneTechnique.from_dict(v) for k, v in d.get("zone_techniques", {}).items()},
            all_idioms=list(d.get("all_idioms", [])),
            motif_count=int(d.get("motif_count", 0)),
        )


def analyze_loaded_human_model(
    data: dict[str, Any],
    source_name: str,
) -> tuple[HumanDesignProfile | None, list[HumanMotif]]:
    """Extract a complete `HumanDesignProfile` AND anchor-relative `HumanMotif` list from one loaded model."""
    pieces = data.get("pieces") or []
    if len(pieces) < 30:
        return None, []

    names = [part_id(x["part"]) for x in pieces]
    colors = [int(x["color"]) for x in pieces]
    mats = np.array([x["matrix"] for x in pieces], dtype=np.float64).reshape(-1, 4, 4)
    centers = mats[:, :3, 3]
    lo = centers.min(axis=0)
    hi = centers.max(axis=0)
    span = np.maximum(hi - lo, 1.0)

    long_axis, front_sign = detect_model_canonical_axes(names, colors, mats)
    lat_axis = 2 if long_axis == 0 else 0
    length_studs = float((span[long_axis] + 20.0) / 20.0)
    width_studs = float((span[lat_axis] + 20.0) / 20.0)
    height_plates = float((span[1] + 8.0) / 8.0)

    # Measure orientation ratios: vertical (|up.y| > 0.92), horizontal SNOT (|up.y| < 0.15), angled (in between)
    up_y = np.abs(mats[:, 1, 1])
    snot_mask = up_y < 0.15
    angled_mask = (up_y >= 0.15) & (up_y <= 0.92)
    snot_ratio = float(snot_mask.mean())
    angled_ratio = float(angled_mask.mean())
    smooth_ratio = float(sum(1 for n in names if n in SCULPT_EXTERIOR) / len(names))

    # Measure wheel / arch / windscreen anatomy
    ws_counts = Counter(n for n in names if n in WINDSCREEN_PARTS)
    arch_counts = Counter(n for n in names if n in ARCH_PARTS)
    wheel_counts = Counter(n for n in names if n in WHEEL_PARTS)
    ws_part = ws_counts.most_common(1)[0][0] if ws_counts else ""
    arch_part = arch_counts.most_common(1)[0][0] if arch_counts else ""
    wheel_part = wheel_counts.most_common(1)[0][0] if wheel_counts else ""

    # Estimate wheelbase & overhangs from real wheel/arch longitudinal coordinates
    axle_coords = [
        float(centers[i, long_axis])
        for i, n in enumerate(names)
        if n in ARCH_PARTS or n in {"18976", "18977", "65789", "65790", "55981", "55982"}
    ]
    if len(axle_coords) >= 2:
        a_min, a_max = min(axle_coords), max(axle_coords)
        wb_raw = (a_max - a_min) / 20.0
        wheelbase_studs = int(max(8, min(14, round(wb_raw / 2.0) * 2)))
        if front_sign < 0:
            fo_raw = (a_min - lo[long_axis]) / 20.0
            ro_raw = (hi[long_axis] - a_max) / 20.0
        else:
            fo_raw = (hi[long_axis] - a_max) / 20.0
            ro_raw = (a_min - lo[long_axis]) / 20.0
        front_oh = int(max(2, min(6, round(fo_raw))))
        rear_oh = int(max(2, min(6, round(ro_raw))))
    else:
        wheelbase_studs, front_oh, rear_oh = 10, 4, 4

    # Color roles (primary opaque, secondary contrast, accent)
    opaque_cols = [c for c in colors if c not in LIGHT_COLORS and c != 40]
    body_cols = Counter(c for c in opaque_cols if c not in NEUTRAL_TRIM)
    all_opaque_cnt = Counter(opaque_cols)
    primary_color = body_cols.most_common(1)[0][0] if body_cols else (all_opaque_cnt.most_common(1)[0][0] if all_opaque_cnt else 15)
    sec_cands = [c for c, _ in all_opaque_cnt.most_common(5) if c != primary_color]
    secondary_color = sec_cands[0] if sec_cands else (0 if primary_color != 0 else 72)
    acc_cands = [c for c, _ in body_cols.most_common(4) if c != primary_color]
    accent_color = acc_cands[0] if acc_cands else (4 if primary_color != 4 else 15)

    # Zone-by-zone mate graph & idiom decomposition
    piece_zones: list[str] = []
    zone_indices: dict[str, list[int]] = defaultdict(list)
    for i in range(len(pieces)):
        raw_l = (centers[i, long_axis] - lo[long_axis]) / span[long_axis]
        rel_fr = raw_l if front_sign < 0 else (1.0 - raw_l)
        rel_lat = (centers[i, lat_axis] - lo[lat_axis]) / span[lat_axis]
        rel_y = (centers[i, 1] - lo[1]) / span[1]
        z = _classify_piece_zone(names[i], colors[i], float(rel_fr), float(rel_lat), float(rel_y))
        piece_zones.append(z)
        zone_indices[z].append(i)

    zone_pairs: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for edge in data.get("edges", []):
        a, b = int(edge[0]), int(edge[1])
        za, zb = piece_zones[a], piece_zones[b]
        zone_pairs[za].append((names[a], names[b]))
        if zb != za:
            zone_pairs[zb].append((names[a], names[b]))

    zone_techniques: dict[str, ZoneTechnique] = {}
    all_idioms_set: list[str] = []
    for zone_name, idxs in sorted(zone_indices.items()):
        zp = [names[i] for i in idxs]
        zc = [colors[i] for i in idxs]
        zs = [bool(snot_mask[i]) for i in idxs]
        top_parts = [p for p, _ in Counter(zp).most_common(6)]
        carriers = [p for p, _ in Counter(p for p in zp if p in SNOT_CARRIERS).most_common(4)]
        idioms = _detect_zone_idioms(zp, zc, zs, zone_pairs[zone_name])
        for idm in idioms:
            if not idm.startswith("pair:") and idm not in all_idioms_set:
                all_idioms_set.append(idm)
        zone_techniques[zone_name] = ZoneTechnique(
            zone=zone_name,
            piece_count=len(idxs),
            snot_ratio=float(sum(zs) / len(idxs)),
            smooth_ratio=float(sum(1 for p in zp if p in SCULPT_EXTERIOR) / len(idxs)),
            top_parts=top_parts,
            snot_carriers=carriers,
            idioms=idioms,
        )

    motifs = extract_motifs_from_loaded_model(data, source_name)
    title = Path(source_name).stem.replace("_", " ").strip()
    archetype = _guess_archetype(title, ws_part, length_studs, snot_ratio)
    profile = HumanDesignProfile(
        model_id=re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:64],
        title=title,
        source_name=source_name,
        archetype=archetype,
        tokens=_tokenize_title(title),
        pieces=len(pieces),
        distinct_parts=len(set(names)),
        width_studs=width_studs,
        length_studs=length_studs,
        height_plates=height_plates,
        wheelbase_studs=wheelbase_studs,
        front_overhang_studs=front_oh,
        rear_overhang_studs=rear_oh,
        windscreen_part=ws_part,
        arch_part=arch_part,
        wheel_part=wheel_part,
        snot_ratio=snot_ratio,
        angled_ratio=angled_ratio,
        smooth_ratio=smooth_ratio,
        primary_color=primary_color,
        secondary_color=secondary_color,
        accent_color=accent_color,
        zone_techniques=zone_techniques,
        all_idioms=all_idioms_set,
        motif_count=len(motifs),
    )
    return profile, motifs


def study_human_moc(path: Path) -> tuple[HumanDesignProfile, list[HumanMotif]]:
    """Deeply analyze ANY single human LEGO MOC file (`.io`, `.ldr`, `.mpd`) via `libbmcore`."""
    engine = BrickGenNative(use_studio=False)
    try:
        data = engine.load_model(path, check_overlaps=False)
        if not data.get("ok") or not data.get("pieces"):
            raise ValueError(f"Could not load LEGO MOC from {path}: {data.get('error', 'empty model')}")
        profile, motifs = analyze_loaded_human_model(data, path.name)
        if profile is None:
            raise ValueError(f"Model {path} has too few pieces to extract human design grammar.")
        return profile, motifs
    finally:
        engine.close()


def build_human_design_kb(
    data_root: Path = DEFAULT_DATA,
    output_path: Path = DEFAULT_KB_PATH,
    max_models: int = 400,
    exclude_terms: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Analyze the entire human MOC corpus to build the persistent `HumanDesignKB`."""
    cars_dir = data_root / "MOC/cars8"
    paths = sorted(p for p in cars_dir.iterdir() if p.suffix.lower() in (".io", ".ldr", ".mpd")) if cars_dir.exists() else []
    ex_norm = tuple(re.sub(r"[^a-z0-9]", "", t.lower()) for t in exclude_terms if t)

    engine = BrickGenNative(use_studio=False)
    profiles: list[HumanDesignProfile] = []
    scanned = 0
    try:
        for p in paths:
            if len(profiles) >= max_models:
                break
            norm_name = re.sub(r"[^a-z0-9]", "", p.stem.lower())
            if any(t in norm_name for t in ex_norm):
                continue
            scanned += 1
            data = engine.load_model(p, check_overlaps=False)
            if not data.get("ok") or not data.get("pieces"):
                continue
            if not (110 <= len(data["pieces"]) <= 560):
                continue
            prof, _ = analyze_loaded_human_model(data, p.name)
            if prof is not None:
                profiles.append(prof)
    finally:
        engine.close()

    # Aggregate corpus-wide master builder statistics
    arch_counts = Counter(p.archetype for p in profiles)
    idiom_counts = Counter(idm for p in profiles for idm in p.all_idioms)
    ws_counts = Counter(p.windscreen_part for p in profiles if p.windscreen_part)
    avg_snot = float(np.mean([p.snot_ratio for p in profiles])) if profiles else 0.0
    avg_smooth = float(np.mean([p.smooth_ratio for p in profiles])) if profiles else 0.0

    payload = {
        "scanned_models": scanned,
        "indexed_profiles": len(profiles),
        "avg_snot_ratio": round(avg_snot, 3),
        "avg_smooth_ratio": round(avg_smooth, 3),
        "archetype_counts": dict(arch_counts.most_common()),
        "top_windscreens": dict(ws_counts.most_common(8)),
        "top_idioms": dict(idiom_counts.most_common(15)),
        "profiles": [p.to_dict() for p in profiles],
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2))
    return {k: v for k, v in payload.items() if k != "profiles"}


class HumanDesignKB:
    """Retrieves real human master-builder precedents, proportions, and construction techniques."""

    def __init__(self, path: Path = DEFAULT_KB_PATH):
        self.path = path
        self.profiles: list[HumanDesignProfile] = []
        self.principles: list[dict[str, str]] = []
        if path.exists():
            data = json.loads(path.read_text())
            self.profiles = [HumanDesignProfile.from_dict(p) for p in data.get("profiles", [])]
        if TECHNIQUES_DOC_PATH.exists():
            try:
                self.principles = json.loads(TECHNIQUES_DOC_PATH.read_text())
            except Exception:
                self.principles = []

    def retrieve_precedents(
        self,
        prompt: str,
        *,
        archetype: str | None = None,
        exclude_terms: tuple[str, ...] = (),
        limit: int = 4,
    ) -> list[HumanDesignProfile]:
        """Find the closest real human MOCs matching `prompt` and/or `archetype`."""
        q_tokens = set(_tokenize_title(prompt))
        ex_norm = tuple(re.sub(r"[^a-z0-9]", "", t.lower()) for t in exclude_terms if t)
        scored: list[tuple[float, HumanDesignProfile]] = []
        for p in self.profiles:
            if ex_norm and any(t in re.sub(r"[^a-z0-9]", "", p.source_name.lower()) for t in ex_norm):
                continue
            p_tokens = set(p.tokens)
            overlap = len(q_tokens & p_tokens)
            # Strong boost for exact model/make tokens (e.g. countach, porsche, 911, r8, rs6, mustang, bmw, e30, f40)
            token_score = overlap * 3.0
            arch_score = 2.0 if (archetype and p.archetype == archetype) else 0.0
            # Craftsmanship bonus: reward rich SNOT + smooth sculpting + clean piece count (180..380)
            craft_score = 2.2 * min(p.snot_ratio, 0.35) + 1.5 * p.smooth_ratio + 0.02 * min(p.distinct_parts, 80)
            if 180 <= p.pieces <= 380:
                craft_score += 0.4
            total = token_score + arch_score + craft_score
            scored.append((total, p))
        scored.sort(key=lambda x: (-x[0], x[1].title))
        return [p for _, p in scored[:limit]]

    def extract_spec_hints(
        self,
        precedents: list[HumanDesignProfile],
        extra_study: HumanDesignProfile | None = None,
    ) -> dict[str, Any]:
        """Distill concrete engineering hints (idioms, windscreen, proportions, preferred motifs) from human precedents."""
        all_profs = ([extra_study] if extra_study is not None else []) + list(precedents)
        if not all_profs:
            return {"idioms": set(), "sources": set(), "windscreen": "", "wheelbase_studs": None}

        idiom_cnt: Counter[str] = Counter()
        ws_cnt: Counter[str] = Counter()
        sources: set[str] = set()
        for idx, p in enumerate(all_profs):
            weight = 3 if (extra_study is not None and idx == 0) else 1
            sources.add(p.source_name)
            if p.windscreen_part:
                ws_cnt[p.windscreen_part] += weight
            for idm in p.all_idioms:
                idiom_cnt[idm] += weight

        top_idioms = {k for k, _ in idiom_cnt.most_common(8)}
        ws_pref = ws_cnt.most_common(1)[0][0] if ws_cnt else ""
        hints: dict[str, Any] = {
            "idioms": top_idioms,
            "sources": sources,
            "windscreen": ws_pref,
            "avg_snot_target": round(float(np.mean([p.snot_ratio for p in all_profs])), 3),
            "prefer_curved_bumper": "curved_snot_bumper" in top_idioms,
            "prefer_slotted_intake": "slotted_grille_intake" in top_idioms,
            "prefer_cheese_lights": "cheese_angled_lights" in top_idioms,
            "prefer_inverted_diffuser": "inverted_skirt_diffuser" in top_idioms,
        }
        if extra_study is not None:
            hints["study_archetype"] = extra_study.archetype
            hints["study_wheelbase"] = extra_study.wheelbase_studs
            hints["study_palette"] = {
                "primary": extra_study.primary_color,
                "secondary": extra_study.secondary_color,
                "accent": extra_study.accent_color,
            }
        return hints

    def format_vlm_design_brief(
        self,
        prompt: str,
        precedents: list[HumanDesignProfile],
        *,
        domain: str = "vehicle8w",
        extra_study: HumanDesignProfile | None = None,
    ) -> str:
        """Render a concise, technical Human Master Builder Reference Brief for the VLM planner & Art Director."""
        lines: list[str] = []
        if extra_study is not None:
            lines.append(
                f"HUMAN REFERENCE MOC: '{extra_study.title}' "
                f"({extra_study.pieces}pcs, SNOT={extra_study.snot_ratio*100:.0f}%, Smooth={extra_study.smooth_ratio*100:.0f}%, "
                f"WB={extra_study.wheelbase_studs}st, WS={extra_study.windscreen_part or 'custom'}, "
                f"idioms={','.join(extra_study.all_idioms[:5])})."
            )
            for zname in ("front_nose", "side_flanks", "diffuser_exhaust"):
                zt = extra_study.zone_techniques.get(zname)
                if zt:
                    lines.append(
                        f"  - {zname}: SNOT {zt.snot_ratio*100:.0f}%, parts={','.join(zt.top_parts[:3])}, carriers={','.join(zt.snot_carriers[:2]) or 'none'}"
                    )

        if domain == "vehicle8w" and precedents:
            lines.append("CLOSEST REAL HUMAN 8-WIDE MOC PRECEDENTS FROM CORPUS:")
            for p in precedents[:2]:
                lines.append(
                    f"  • {p.title}: {p.pieces}pcs, WB={p.wheelbase_studs}st, WS={p.windscreen_part or 'n/a'}, "
                    f"SNOT={p.snot_ratio*100:.0f}%, Smooth={p.smooth_ratio*100:.0f}%"
                )

        # Attach 2 domain-matched official LEGO construction principles
        if self.principles:
            wanted_topics = (
                {"snot", "slope", "wedge", "curve"}
                if domain == "vehicle8w"
                else ({"roof", "arch", "offset", "snot"} if domain == "architecture" else {"angle", "wedge", "curve", "snot"})
            )
            picked = [t for t in self.principles if t.get("topic") in wanted_topics][:2]
            if picked:
                lines.append("HUMAN LEGO CONSTRUCTION PRINCIPLES:")
                for t in picked:
                    lines.append(f"  - [{t['topic']}] {t['name']}: {t['explanation']}")

        return "\n".join(lines)
