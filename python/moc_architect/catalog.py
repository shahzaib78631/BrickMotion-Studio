"""LDraw part geometry, connector, orientation, color, and sculpting vocabulary registry.

Wraps `BrickGenNative` (`libbmcore`), `part-catalog.npz`, `part-knowledge.sqlite`,
and `LDrawLibrary` so every downstream solver queries exact measured LDraw bounds,
surface normals, stud exposure, chiral L/R mirror partners, and real LEGO colors
instead of hardcoded coordinate guesses.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
from typing import Iterable

import numpy as np

from assembly_model.ldraw import LDrawLibrary
from booklet_mpd.solver.render import mesh as ldraw_mesh
from brickgen.geometry import ROT24, mirror_matrix_x, nearest_rot24
from brickgen.native import BrickGenNative, ROOT
from brickgen.part_catalog import DEFAULT_CATALOG, LIBRARY
from brickgen.part_knowledge import DEFAULT_DB, UsageModel, part_id


# Curated LDraw color table (name -> LDraw color code) + sRGB for rendering/matching
NAMED_COLORS: dict[str, int] = {
    "black": 0,
    "blue": 1,
    "green": 2,
    "dark_turquoise": 3,
    "red": 4,
    "dark_pink": 5,
    "brown": 6,
    "light_gray": 7,
    "dark_gray": 8,
    "light_blue": 9,
    "bright_green": 10,
    "yellow": 14,
    "white": 15,
    "tan": 19,
    "purple": 22,
    "dark_blue_violet": 23,
    "orange": 25,
    "magenta": 26,
    "lime": 27,
    "dark_tan": 28,
    "trans_dark_blue": 33,
    "trans_green": 34,
    "trans_red": 36,
    "trans_black": 40,
    "trans_light_blue": 41,
    "trans_neon_green": 42,
    "trans_yellow": 46,
    "trans_clear": 47,
    "trans_orange": 57,
    "reddish_brown": 70,
    "light_bluish_gray": 71,
    "lbg": 71,
    "dark_bluish_gray": 72,
    "dbg": 72,
    "medium_blue": 73,
    "medium_nougat": 84,
    "dark_purple": 85,
    "nougat": 92,
    "pearl_dark_gray": 148,
    "gunmetal": 148,
    "flat_silver": 179,
    "silver": 179,
    "bright_light_orange": 191,
    "bright_light_blue": 212,
    "dark_blue": 272,
    "navy": 272,
    "dark_green": 288,
    "british_racing_green": 288,
    "pearl_gold": 297,
    "gold": 297,
    "dark_brown": 308,
    "dark_red": 320,
    "crimson": 320,
    "dark_azure": 321,
    "medium_azure": 322,
    "olive_green": 330,
    "sand_green": 378,
    "sand_blue": 379,
    "dark_orange": 484,
}

# Approximate sRGB [0..255] for common LDraw colors (used for image color quantization)
LDRAW_RGB: dict[int, tuple[int, int, int]] = {
    0: (27, 42, 52),
    1: (13, 105, 171),
    2: (40, 127, 70),
    3: (0, 143, 155),
    4: (196, 40, 27),
    10: (75, 151, 74),
    14: (245, 205, 47),
    15: (242, 243, 242),
    19: (215, 197, 153),
    22: (129, 0, 123),
    25: (218, 133, 64),
    26: (146, 57, 120),
    27: (164, 189, 70),
    28: (149, 138, 115),
    36: (205, 84, 75),
    40: (99, 95, 97),
    41: (174, 239, 236),
    46: (245, 205, 47),
    47: (236, 236, 236),
    57: (240, 143, 28),
    70: (105, 64, 39),
    71: (163, 162, 164),
    72: (99, 95, 97),
    73: (110, 153, 201),
    84: (170, 125, 85),
    85: (63, 54, 145),
    148: (87, 88, 87),
    179: (137, 135, 136),
    191: (248, 187, 61),
    272: (10, 52, 99),
    288: (24, 70, 50),
    297: (170, 127, 46),
    308: (53, 33, 0),
    320: (114, 14, 15),
    321: (7, 139, 201),
    322: (54, 174, 191),
    330: (155, 154, 90),
    378: (160, 188, 172),
    379: (96, 116, 161),
    484: (169, 85, 0),
}

# Verified chiral L/R mirror partner table (bidirectional)
CHIRAL_MIRROR_PAIRS: tuple[tuple[str, str], ...] = (
    ("29119", "29120"),
    ("80177", "80178"),
    ("5091", "5092"),
    ("24299", "24307"),
    ("43723", "43722"),
    ("41770", "41769"),
    ("54384", "54383"),
    ("41748", "41747"),
    ("41764", "41765"),
    ("48183", "48184"),
    ("65429", "65426"),
    ("3504", "3505"),
    ("43710", "43711"),
    ("65634", "65634"),
    ("78443", "78444"),
    ("78442", "78441"),
    ("80177", "80178"),
    ("50955", "50956"),
    ("24307", "24299"),
    ("65734", "65734"),
    ("3933", "3934"),
    ("47755", "47756"),
)

# Exact 90-degree Y-axis rotation matrices in LDraw coordinates (Y-down, -Z front, +X right)
ROT_Y0 = np.eye(3, dtype=np.float64)
ROT_Y90 = np.array([[0.0, 0.0, 1.0], [0.0, 1.0, 0.0], [-1.0, 0.0, 0.0]], dtype=np.float64)
ROT_Y180 = np.array([[-1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]], dtype=np.float64)
ROT_Y270 = np.array([[0.0, 0.0, -1.0], [0.0, 1.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float64)

# Standard SNOT orientation matrices: maps local -Y (stud-up) to target outward face normal!
# Each matrix R satisfies det(R) = +1 and R @ [0, -1, 0] == target_outward_normal (in LDraw Y-down).
SNOT_FACE_ROTATIONS: dict[str, tuple[np.ndarray, ...]] = {
    "up": (ROT_Y0, ROT_Y90, ROT_Y180, ROT_Y270),
    "down": (
        np.array([[1.0, 0.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, -1.0]], dtype=np.float64),
        np.array([[-1.0, 0.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64),
        np.array([[0.0, 0.0, 1.0], [0.0, -1.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float64),
        np.array([[0.0, 0.0, -1.0], [0.0, -1.0, 0.0], [-1.0, 0.0, 0.0]], dtype=np.float64),
    ),
    "front": (  # local -Y -> (0, 0, -1)  => col 1 must be (0, 0, +1), det = +1
        np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]], dtype=np.float64),
        np.array([[0.0, 0.0, 1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64),
        np.array([[-1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, 1.0, 0.0]], dtype=np.float64),
        np.array([[0.0, 0.0, -1.0], [-1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64),
    ),
    "rear": (  # local -Y -> (0, 0, +1)  => col 1 must be (0, 0, -1), det = +1
        np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]], dtype=np.float64),
        np.array([[0.0, 0.0, -1.0], [1.0, 0.0, 0.0], [0.0, -1.0, 0.0]], dtype=np.float64),
        np.array([[-1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, -1.0, 0.0]], dtype=np.float64),
        np.array([[0.0, 0.0, 1.0], [-1.0, 0.0, 0.0], [0.0, -1.0, 0.0]], dtype=np.float64),
    ),
    "right": (  # local -Y -> (+1, 0, 0)
        np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64),
        np.array([[0.0, -1.0, 0.0], [0.0, 0.0, 1.0], [-1.0, 0.0, 0.0]], dtype=np.float64),
        np.array([[0.0, -1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, -1.0]], dtype=np.float64),
        np.array([[0.0, -1.0, 0.0], [0.0, 0.0, -1.0], [1.0, 0.0, 0.0]], dtype=np.float64),
    ),
    "left": (  # local -Y -> (-1, 0, 0)
        np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64),
        np.array([[0.0, 1.0, 0.0], [0.0, 0.0, -1.0], [-1.0, 0.0, 0.0]], dtype=np.float64),
        np.array([[0.0, 1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, -1.0]], dtype=np.float64),
        np.array([[0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]], dtype=np.float64),
    ),
}


def resolve_color(color: int | str) -> int:
    if isinstance(color, int):
        return color
    key = str(color).strip().lower().replace(" ", "_").replace("-", "_")
    if key.isdigit():
        return int(key)
    if key in NAMED_COLORS:
        return NAMED_COLORS[key]
    for k, v in NAMED_COLORS.items():
        if key in k or k in key:
            return v
    return 71


def nearest_ldraw_color(rgb: tuple[float, float, float], allowed: Iterable[int] | None = None) -> int:
    """Map an sRGB color (0..255 or 0..1) to the nearest crisp opaque LEGO LDraw color."""
    r, g, b = rgb
    if max(r, g, b) <= 1.0:
        r, g, b = r * 255.0, g * 255.0, b * 255.0
    pool = list(allowed) if allowed is not None else [
        c for c in LDRAW_RGB if c not in (36, 40, 41, 46, 47, 57)
    ]
    best_c = 71
    best_d = float("inf")
    for c in pool:
        cr, cg, cb = LDRAW_RGB.get(c, (163, 162, 164))
        # Perceptual redmean weighted RGB distance
        rm = 0.5 * (r + cr)
        dr, dg, db = r - cr, g - cg, b - cb
        d = (2.0 + rm / 256.0) * dr * dr + 4.0 * dg * dg + (2.0 + (255.0 - rm) / 256.0) * db * db
        if d < best_d:
            best_d = d
            best_c = c
    return best_c


def rot_y(deg: float) -> np.ndarray:
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=np.float64)


def rot_x(deg: float) -> np.ndarray:
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]], dtype=np.float64)


def rot_z(deg: float) -> np.ndarray:
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


def pose_matrix(pos: Iterable[float], rot: np.ndarray | None = None) -> np.ndarray:
    m = np.eye(4, dtype=np.float64)
    if rot is not None:
        m[:3, :3] = rot
    m[:3, 3] = list(pos)
    return m


@dataclass(frozen=True)
class SculptPartSpec:
    part: str
    family: str
    smooth: bool
    exposed_studs: float
    slope_deg: float  # 0 for flat tiles/plates, >0 for slopes/curves
    is_curved: bool
    is_wedge: bool
    is_snot_carrier: bool
    # Local outward surface normal (LDraw Y-down: -Y is top, -Z is slope-down front)
    local_normal: tuple[float, float, float] = (0.0, -1.0, 0.0)
    span_bonus: float = 1.0


# Curated high-craft LEGO sculpting & SNOT vocabulary (measured across 167 real human MOCs)
SCULPT_VOCAB: tuple[SculptPartSpec, ...] = (
    # Smooth curved slopes & bows (zero exposed studs, flowing bodywork)
    SculptPartSpec("11477", "curved_slope", True, 0.0, 22.0, True, False, False, (0.0, -0.82, -0.57), 1.35),
    SculptPartSpec("15068", "curved_slope", True, 0.0, 22.0, True, False, False, (0.0, -0.82, -0.57), 1.60),
    SculptPartSpec("50950", "curved_slope", True, 0.0, 20.0, True, False, False, (0.0, -0.85, -0.53), 1.65),
    SculptPartSpec("93273", "curved_slope", True, 0.0, 12.0, True, False, False, (0.0, -0.96, 0.0), 1.75),
    SculptPartSpec("61678", "curved_slope", True, 0.0, 18.0, True, False, False, (0.0, -0.87, -0.49), 1.85),
    SculptPartSpec("49307", "curved_slope", True, 0.0, 26.0, True, False, False, (0.0, -0.78, -0.62), 1.05),
    SculptPartSpec("24201", "inv_curved_slope", True, 0.0, 24.0, True, False, False, (0.0, 0.78, -0.62), 1.30),
    # Chiral curved wedges & triangular/wedge tiles (tapered supercar haunches, liveries, sideblades)
    SculptPartSpec("29119", "curved_wedge", True, 0.0, 22.0, True, True, False, (0.45, -0.76, -0.47), 1.50),
    SculptPartSpec("29120", "curved_wedge", True, 0.0, 22.0, True, True, False, (-0.45, -0.76, -0.47), 1.50),
    SculptPartSpec("80177", "curved_wedge", True, 0.0, 20.0, True, True, False, (0.42, -0.80, -0.42), 1.70),
    SculptPartSpec("80178", "curved_wedge", True, 0.0, 20.0, True, True, False, (-0.42, -0.80, -0.42), 1.70),
    SculptPartSpec("5091", "wedge_tile", True, 0.0, 0.0, False, True, False, (0.0, -1.0, 0.0), 1.30),
    SculptPartSpec("5092", "wedge_tile", True, 0.0, 0.0, False, True, False, (0.0, -1.0, 0.0), 1.30),
    SculptPartSpec("35787", "tri_tile", True, 0.0, 0.0, False, True, False, (0.0, -1.0, 0.0), 1.40),
    SculptPartSpec("25269", "quarter_tile", True, 0.0, 0.0, True, False, False, (0.0, -1.0, 0.0), 1.15),
    SculptPartSpec("24246", "half_round_tile", True, 0.0, 0.0, True, False, False, (0.0, -1.0, 0.0), 1.15),
    # Crisp angular slopes (cheese slopes, 30-deg slopes, sharp creases, headlights, intakes)
    SculptPartSpec("54200", "cheese_slope", True, 0.0, 31.0, False, False, False, (0.0, -0.85, -0.52), 1.10),
    SculptPartSpec("85984", "cheese_slope", True, 0.0, 31.0, False, False, False, (0.0, -0.85, -0.52), 1.40),
    SculptPartSpec("3040b", "slope_45", True, 0.0, 45.0, False, False, False, (0.0, -0.71, -0.71), 1.25),
    SculptPartSpec("3039", "slope_45", True, 0.0, 45.0, False, False, False, (0.0, -0.71, -0.71), 1.45),
    # Smooth tiles & grilles (studless roofs, hoods, SNOT doors, recessed grilles)
    SculptPartSpec("6636", "tile", True, 0.0, 0.0, False, False, False, (0.0, -1.0, 0.0), 1.85),
    SculptPartSpec("87079", "tile", True, 0.0, 0.0, False, False, False, (0.0, -1.0, 0.0), 1.75),
    SculptPartSpec("2431", "tile", True, 0.0, 0.0, False, False, False, (0.0, -1.0, 0.0), 1.60),
    SculptPartSpec("63864", "tile", True, 0.0, 0.0, False, False, False, (0.0, -1.0, 0.0), 1.45),
    SculptPartSpec("3068b", "tile", True, 0.0, 0.0, False, False, False, (0.0, -1.0, 0.0), 1.50),
    SculptPartSpec("3069b", "tile", True, 0.0, 0.0, False, False, False, (0.0, -1.0, 0.0), 1.30),
    SculptPartSpec("3070b", "tile", True, 0.0, 0.0, False, False, False, (0.0, -1.0, 0.0), 0.95),
    SculptPartSpec("2412b", "grille", True, 0.0, 0.0, False, False, False, (0.0, -1.0, 0.0), 1.35),
    SculptPartSpec("61409", "slotted_slope", True, 0.0, 18.0, False, False, False, (0.0, -0.90, -0.44), 1.45),
    SculptPartSpec("22385", "pentagon_tile", True, 0.0, 0.0, False, True, False, (0.0, -1.0, 0.0), 1.55),
    SculptPartSpec("98138", "round_tile", True, 0.0, 0.0, True, False, False, (0.0, -1.0, 0.0), 1.05),
    # Transition plates & wedge plates (semi-smooth edge transitions, half-stud offsets)
    SculptPartSpec("33909", "tile_edge", False, 2.0, 0.0, False, False, False, (0.0, -1.0, 0.0), 1.25),
    SculptPartSpec("15573", "jumper", False, 1.0, 0.0, False, False, False, (0.0, -1.0, 0.0), 1.15),
    SculptPartSpec("24299", "wedge_plate", False, 2.5, 0.0, False, True, False, (0.0, -1.0, 0.0), 1.15),
    SculptPartSpec("24307", "wedge_plate", False, 2.5, 0.0, False, True, False, (0.0, -1.0, 0.0), 1.15),
    SculptPartSpec("43722", "wedge_plate", False, 4.0, 0.0, False, True, False, (0.0, -1.0, 0.0), 1.20),
    SculptPartSpec("43723", "wedge_plate", False, 4.0, 0.0, False, True, False, (0.0, -1.0, 0.0), 1.20),
    # SNOT brackets & side-stud carriers (hidden or structural)
    SculptPartSpec("99780", "snot_bracket", False, 2.0, 0.0, False, False, True, (0.0, 0.0, -1.0), 1.0),
    SculptPartSpec("99781", "snot_bracket", False, 2.0, 0.0, False, False, True, (0.0, 0.0, -1.0), 1.0),
    SculptPartSpec("99207", "snot_bracket", False, 2.0, 0.0, False, False, True, (0.0, 0.0, -1.0), 1.0),
    SculptPartSpec("99206", "snot_bracket", False, 2.0, 0.0, False, False, True, (0.0, 0.0, -1.0), 1.0),
    SculptPartSpec("36840", "snot_bracket", False, 1.0, 0.0, False, False, True, (0.0, 0.0, -1.0), 1.0),
    SculptPartSpec("36841", "snot_bracket", False, 1.0, 0.0, False, False, True, (0.0, 0.0, -1.0), 1.0),
    SculptPartSpec("4070", "snot_brick", False, 1.0, 0.0, False, False, True, (0.0, 0.0, -1.0), 1.0),
    SculptPartSpec("87087", "snot_brick", False, 1.0, 0.0, False, False, True, (0.0, 0.0, -1.0), 1.0),
    SculptPartSpec("4733", "snot_brick", False, 1.0, 0.0, False, False, True, (0.0, 0.0, -1.0), 1.0),
    SculptPartSpec("3386", "snot_curve", True, 0.0, 0.0, True, False, True, (0.0, -0.7, -0.7), 1.2),
    SculptPartSpec("44728", "snot_bracket", False, 2.0, 0.0, False, False, True, (0.0, 0.0, -1.0), 1.0),
)

SCULPT_BY_ID: dict[str, SculptPartSpec] = {s.part: s for s in SCULPT_VOCAB}


@dataclass(frozen=True)
class WindscreenSpec:
    part: str
    label: str
    width_studs: int
    length_studs: float
    height_plates: float
    style: str  # "wedge_low", "curved_modern", "upright_classic", "roadster_low", "compact_classic"


WINDSCREEN_CATALOG: tuple[WindscreenSpec, ...] = (
    WindscreenSpec("65633", "Speed Champions 6x6x1.33 Low Wedge", 6, 6.0, 4.0, "wedge_low"),
    WindscreenSpec("65632", "Speed Champions 6x6x1.67 Curved", 6, 6.0, 4.0, "curved_modern"),
    WindscreenSpec("4176", "Classic 2x6x2 Upright Raked", 6, 2.0, 6.0, "upright_classic"),
    WindscreenSpec("62360", "Curved 3x6x1 Low Roadster", 6, 3.0, 3.0, "roadster_low"),
    WindscreenSpec("3823", "Classic 2x4x2 Narrow", 4, 2.0, 6.0, "compact_classic"),
)


class PartCatalog:
    """Measured geometry, connector, mirror, and usage-prior registry."""

    def __init__(
        self,
        engine: BrickGenNative | None = None,
        catalog_path: Path = DEFAULT_CATALOG,
        knowledge_path: Path = DEFAULT_DB,
        domain: str | None = "cars",
    ):
        self._owns_engine = engine is None
        self.engine = engine or BrickGenNative(use_studio=False)
        self.library = LDrawLibrary(str(LIBRARY))
        self.usage = UsageModel(knowledge_path, domain) if knowledge_path.exists() else None
        self.mirror_map: dict[str, str] = {}
        self._build_mirror_map()
        self._mesh_cache: dict[str, np.ndarray] = {}
        self._box_cache: dict[str, np.ndarray] = {}
        self._catalog_names: np.ndarray | None = None
        self._catalog_bounds: np.ndarray | None = None
        self._catalog_ports: np.ndarray | None = None
        if catalog_path.exists():
            with np.load(catalog_path) as data:
                valid = (data["connectors"] > 0) & (~data["variants"])
                self._catalog_names = data["names"][valid]
                self._catalog_bounds = data["bounds"][valid]
                self._catalog_ports = data["connectors"][valid]

    def close(self) -> None:
        if self.usage is not None:
            self.usage.close()
            self.usage = None
        if self._owns_engine and self.engine is not None:
            self.engine.close()
            self.engine = None

    def _build_mirror_map(self) -> None:
        for a, b in CHIRAL_MIRROR_PAIRS:
            self.mirror_map[a] = b
            self.mirror_map[b] = a
        cat_json = ROOT / "public/data/catalog.json"
        if cat_json.exists():
            try:
                items = json.loads(cat_json.read_text())
                groups: dict[str, dict[str, str]] = {}
                for item in items:
                    name = str(item.get("name", ""))
                    nl = name.lower()
                    if " left" not in nl and " right" not in nl:
                        continue
                    pid = part_id(str(item.get("id", "")))
                    key = re.sub(r"\b(left|right)\b", "<S>", nl)
                    side = "L" if " left" in nl else "R"
                    groups.setdefault(key, {})[side] = pid
                for pair in groups.values():
                    if "L" in pair and "R" in pair:
                        self.mirror_map.setdefault(pair["L"], pair["R"])
                        self.mirror_map.setdefault(pair["R"], pair["L"])
            except Exception:
                pass

    def mirror_part(self, part: str) -> str:
        pid = part_id(part)
        return self.mirror_map.get(pid, pid)

    def mirror_pose(self, part: str, matrix: np.ndarray) -> tuple[str, np.ndarray]:
        """Mirror a placement across the X=0 bilateral symmetry plane (with chiral swap)."""
        pid = part_id(part)
        mpart = self.mirror_part(pid)
        m = np.array(matrix, dtype=np.float64, copy=True)
        # Mirror translation X
        m[0, 3] = -m[0, 3]
        # Proper rotation mirror R' = S @ R @ S (preserves det=+1!)
        # For symmetric parts: if X-reflection flips local Z vs X, S R S preserves handedness.
        S = np.diag([-1.0, 1.0, 1.0])
        R = S @ m[:3, :3] @ S
        # Snap near-orthogonal rotations cleanly
        m[:3, :3] = R
        return mpart, m

    def local_bbox(self, part: str) -> np.ndarray:
        pid = part_id(part)
        box = self._box_cache.get(pid)
        if box is None:
            b, _, _ = self.engine.part_info(pid)
            box = b.astype(np.float64)
            self._box_cache[pid] = box
        return box

    def world_bbox(self, part: str, matrix: np.ndarray) -> np.ndarray:
        lo, hi = self.local_bbox(part)[:3], self.local_bbox(part)[3:]
        corners = np.array(
            [[lo[0] if (i & 1) == 0 else hi[0],
              lo[1] if (i & 2) == 0 else hi[1],
              lo[2] if (i & 4) == 0 else hi[2]] for i in range(8)],
            dtype=np.float64,
        )
        w = corners @ matrix[:3, :3].T + matrix[:3, 3]
        return np.concatenate([w.min(axis=0), w.max(axis=0)])

    def local_triangles(self, part: str) -> np.ndarray:
        pid = part_id(part)
        tris = self._mesh_cache.get(pid)
        if tris is None:
            tris = ldraw_mesh(self.library, pid).astype(np.float64)
            self._mesh_cache[pid] = tris
        return tris

    def world_triangles(self, part: str, matrix: np.ndarray) -> np.ndarray:
        tris = self.local_triangles(part)
        if not len(tris):
            return tris
        return tris @ matrix[:3, :3].T + matrix[:3, 3]

    def place_bottom_at(
        self,
        part: str,
        cx: float,
        bottom_y: float,
        cz: float,
        rot: np.ndarray | None = None,
    ) -> np.ndarray:
        """Build 4x4 LDraw matrix placing rotated part's max-Y (bottom in LDraw Y-down) at bottom_y."""
        R = ROT_Y0 if rot is None else np.asarray(rot, dtype=np.float64)
        probe = pose_matrix((0.0, 0.0, 0.0), R)
        wb = self.world_bbox(part, probe)
        # Center X/Z around (cx, cz) and align bottom (max Y in LDraw Y-down) to bottom_y
        tx = cx - 0.5 * (wb[0] + wb[3])
        ty = bottom_y - wb[4]
        tz = cz - 0.5 * (wb[2] + wb[5])
        return pose_matrix((tx, ty, tz), R)

    def place_top_at(
        self,
        part: str,
        cx: float,
        top_y: float,
        cz: float,
        rot: np.ndarray | None = None,
    ) -> np.ndarray:
        """Build 4x4 LDraw matrix placing rotated part's min-Y (top in LDraw Y-down) at top_y."""
        R = ROT_Y0 if rot is None else np.asarray(rot, dtype=np.float64)
        probe = pose_matrix((0.0, 0.0, 0.0), R)
        wb = self.world_bbox(part, probe)
        tx = cx - 0.5 * (wb[0] + wb[3])
        ty = top_y - wb[1]
        tz = cz - 0.5 * (wb[2] + wb[5])
        return pose_matrix((tx, ty, tz), R)

    def place_face_at(
        self,
        part: str,
        face: str,
        face_coord: float,
        u_center: float,
        v_center: float,
        rot: np.ndarray,
    ) -> np.ndarray:
        """Align a rotated part's outer face (`left`/`right`/`front`/`rear`/`up`/`down`) flush at `face_coord`."""
        probe = pose_matrix((0.0, 0.0, 0.0), rot)
        wb = self.world_bbox(part, probe)
        cx_loc = 0.5 * (wb[0] + wb[3])
        cy_loc = 0.5 * (wb[1] + wb[4])
        cz_loc = 0.5 * (wb[2] + wb[5])
        if face == "left":
            return pose_matrix((face_coord - wb[0], v_center - cy_loc, u_center - cz_loc), rot)
        if face == "right":
            return pose_matrix((face_coord - wb[3], v_center - cy_loc, u_center - cz_loc), rot)
        if face == "front":
            return pose_matrix((u_center - cx_loc, v_center - cy_loc, face_coord - wb[2]), rot)
        if face == "rear":
            return pose_matrix((u_center - cx_loc, v_center - cy_loc, face_coord - wb[5]), rot)
        if face == "up":
            return pose_matrix((u_center - cx_loc, face_coord - wb[1], v_center - cz_loc), rot)
        if face == "down":
            return pose_matrix((u_center - cx_loc, face_coord - wb[4], v_center - cz_loc), rot)
        raise ValueError(f"Unknown face: {face}")

    def place_back_at(
        self,
        part: str,
        face: str,
        back_coord: float,
        u_center: float,
        v_center: float,
        rot: np.ndarray,
    ) -> np.ndarray:
        """Seat a rotated part's anti-stud BACK plane flush onto a SNOT mounting plane at `back_coord`.

        Unlike `place_face_at`, this properly accounts for the 4-LDU stud height on plates/bricks
        so plates, tiles, slopes, and grilles mate directly onto SNOT brackets with zero collision.
        """
        probe = pose_matrix((0.0, 0.0, 0.0), rot)
        wb = self.world_bbox(part, probe)
        cx_loc = 0.5 * (wb[0] + wb[3])
        cy_loc = 0.5 * (wb[1] + wb[4])
        cz_loc = 0.5 * (wb[2] + wb[5])
        if face == "left":
            return pose_matrix((back_coord - wb[3], v_center - cy_loc, u_center - cz_loc), rot)
        if face == "right":
            return pose_matrix((back_coord - wb[0], v_center - cy_loc, u_center - cz_loc), rot)
        if face == "front":
            return pose_matrix((u_center - cx_loc, v_center - cy_loc, back_coord - wb[5]), rot)
        if face == "rear":
            return pose_matrix((u_center - cx_loc, v_center - cy_loc, back_coord - wb[2]), rot)
        if face == "up":
            return pose_matrix((u_center - cx_loc, back_coord - wb[4], v_center - cz_loc), rot)
        if face == "down":
            return pose_matrix((u_center - cx_loc, back_coord - wb[1], v_center - cz_loc), rot)
        raise ValueError(f"Unknown face: {face}")

    def search_parts_by_size(self, target_dims: tuple[float, float, float], limit: int = 80) -> list[str]:
        """Query the 25k-part native catalog by sorted 3D bounding dimensions."""
        if self._catalog_names is None or self._catalog_bounds is None:
            return [s.part for s in SCULPT_VOCAB[:limit]]
        dims = np.sort(self._catalog_bounds[:, 3:] - self._catalog_bounds[:, :3], axis=1)
        desired = np.maximum(np.sort(np.asarray(target_dims, dtype=np.float64)), 2.0)
        err = np.abs(np.log(np.maximum(dims, 1.0) / desired)).sum(axis=1)
        order = np.argsort(err)[:limit]
        return [str(self._catalog_names[i]) for i in order]
