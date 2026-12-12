"""Project format, facial region contracts, and the stud-grid SculptorAI scaffold."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re

import numpy as np

from moc_architect.catalog import ROT_Y90, pose_matrix
from moc_architect.skeleton import PlacedBrick

from .part_knowledge import part_id
from .part_search import TargetView, view_axes
from .sculptor_geometry import aligned_mesh, crop_mesh
from .sculptor_patch import patch_targets


DEFAULT_PARTS = ("3069b", "3070b", "98138", "11477", "15068", "54200", "99780", "4070", "3023", "3024")
PLATES = {(2, 2): "3022", (4, 2): "3020", (6, 2): "3795", (8, 2): "3034",
          (4, 4): "3031", (6, 4): "3032", (6, 6): "3958"}
BRICKS = {(2, 2): "3003", (4, 2): "3001", (6, 2): "2456"}
ROWS = {2: "3004", 4: "3010", 6: "3009", 8: "3008"}
REGION_NAME = re.compile(r"[a-z][a-z0-9-]*")


@dataclass(frozen=True)
class Region:
    name: str
    targets: list[TargetView]
    anchor_at: np.ndarray
    color: int
    parts: tuple[str, ...]
    required: bool
    min_fit: float
    final_min_fit: float
    tolerance: float
    max_additions: int
    max_growth: tuple[float, float, float] | None
    landmarks: tuple[np.ndarray, ...]


@dataclass(frozen=True)
class Project:
    name: str
    source: Path
    mesh: np.ndarray
    scaffold: list[PlacedBrick] | Path
    regions: list[Region]
    landmarks: dict[str, np.ndarray]
    inventory: dict[tuple[str, int], int] | None
    max_pieces: int


def _xyz(values, field):
    vector = np.asarray(values, dtype=float)
    if vector.shape != (3,) or not np.isfinite(vector).all():
        raise ValueError(f"{field} requires three finite LDraw coordinates")
    return vector


def _color(value) -> int:
    if type(value) is not int or not 0 <= value <= 511 or value in (16, 24):
        raise ValueError("Use an explicit numeric LDraw colour code")
    return value


def _positive_int(value, field, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"{field} must be an integer between 1 and {maximum}")
    return value


def _fraction(value, field):
    if not isinstance(value, (float, int)) or isinstance(value, bool) or not 0 <= value <= 1:
        raise ValueError(f"{field} must be between 0 and 1")
    return float(value)


def scaffold_courses(courses: list[dict]) -> list[PlacedBrick]:
    """Stack connected courses on one stud grid with optional front-facing studs."""
    y = 0
    bricks = []
    for course in courses:
        size = course["studs"]
        if len(size) != 2:
            raise ValueError("scaffold.studs requires [width, depth]")
        width, depth = (_positive_int(n, "scaffold.studs", 8) for n in size)
        style = course.get("kind", "plate")
        repeat = _positive_int(course.get("repeat", 1), "scaffold.repeat", 100)
        color = _color(course.get("color", 19))
        if style in ("front-mount", "side-mount") and depth == 2 and width in ROWS:
            if style == "side-mount":
                if width - 2 not in ROWS:
                    raise ValueError("Side-mount courses require a width of four, six, or eight studs")
                edge = (width - 1) * 10
                face = [(ROWS[width - 2], 0, 10, None),
                        ("87087", -edge, 10, ROT_Y90), ("87087", edge, 10, ROT_Y90.T)]
            else:
                face = [(ROWS[width], 0, 10, None)]
            face.extend(("87087", x, -10, None) for x in range(10 - 10 * width, 10 * width, 20))
            height = 24
        elif style in ("plate", "brick"):
            catalog = PLATES if style == "plate" else BRICKS
            direct, rotated = catalog.get((width, depth)), catalog.get((depth, width))
            if not (direct or rotated):
                raise ValueError(f"Unsupported {style} course {width} by {depth} studs")
            face = [(direct or rotated, 0, 0, None if direct else ROT_Y90)]
            height = 8 if style == "plate" else 24
        else:
            raise ValueError(f"Unsupported scaffold course {style} at {width} by {depth} studs")
        for _ in range(repeat):
            y -= height
            bricks.extend(PlacedBrick(part, color, pose_matrix((x, y, z), rotation), "scaffold")
                          for part, x, z, rotation in face)
    if not bricks:
        raise ValueError("Provide an LDraw support model or scaffold courses")
    return bricks


def automatic_courses(mesh: np.ndarray, color: int) -> list[dict]:
    """Draft a conservative internal frame from horizontal bands of an aligned mesh."""
    lo, hi = mesh.min(axis=(0, 1)), mesh.max(axis=(0, 1))
    if abs(hi[1]) > 1e-4:
        raise ValueError("Automatic scaffolding requires the mesh bottom at Y=0")
    count = max(1, min(100, int((hi[1] - lo[1] - 16) / 24)))
    courses = [{"studs": [4, 4], "kind": "plate", "color": color}]
    tri_ymin, tri_ymax = mesh[:, :, 1].min(axis=1), mesh[:, :, 1].max(axis=1)
    for index in range(count):
        y = -20. - index * 24
        band = mesh[(tri_ymin <= y + 10) & (tri_ymax >= y - 10)]
        width = float(np.ptp(band[:, :, 0])) if len(band) else 0
        courses.append({"studs": [4 if width >= 115 else 2, 2], "kind": "front-mount", "color": color})
    return courses


def _region(row, mesh, default_parts, landmarks):
    name = row["name"]
    if not isinstance(name, str) or REGION_NAME.fullmatch(name) is None or name in ("bust", "scaffold"):
        raise ValueError("Use lowercase region names with letters, digits, and hyphens. 'bust' and 'scaffold' are reserved")
    lo, hi = [_xyz(vec, f"{name}.bounds_ldu") for vec in row["bounds_ldu"]]
    if np.any(lo >= hi):
        raise ValueError(f"{name} has an empty region")
    source = crop_mesh(mesh, np.array([lo, hi]))
    targets = patch_targets(source, row.get("views", ["front", "top"]), float(row.get("cell_ldu", 2)))
    center = (lo + hi) / 2
    anchor = _xyz(row.get("anchor_at_ldu", center), f"{name}.anchor_at_ldu")
    growth = row.get("max_growth_ldu")
    if growth is not None:
        growth = tuple(_xyz(growth, f"{name}.max_growth_ldu"))
        if min(growth) < 0:
            raise ValueError(f"{name} requires nonnegative growth limits")
    parts = tuple(sorted(set(map(part_id, row.get("parts", default_parts)))))
    if not parts:
        raise ValueError(f"{name} needs allowed parts")
    required = row.get("required", True)
    tolerance = float(row.get("tolerance_ldu", 8))
    if not isinstance(required, bool) or not np.isfinite(tolerance) or tolerance <= 0:
        raise ValueError(f"{name} needs a boolean 'required' and a positive finite tolerance")
    points = tuple(point for point in landmarks.values() if np.all(point >= lo) and np.all(point <= hi))
    return Region(name, targets, anchor, _color(row.get("color", 19)), parts, required,
                  _fraction(row.get("min_fit", 0.12), f"{name}.min_fit"),
                  _fraction(row.get("final_min_fit", 0.12), f"{name}.final_min_fit"),
                  tolerance, _positive_int(row.get("max_additions", 2), f"{name}.max_additions", 3), growth, points)


def choose_anchors(region: Region, ports: list[dict], scaffold_count: int, limit: int) -> list[int]:
    toward = -view_axes(region.targets[0].name)[2]
    scores = {}
    for port in ports:
        index = port["piece"]
        if index >= scaffold_count:
            continue
        direction = float(np.asarray(port["axis"]) @ toward)
        cost = np.linalg.norm(np.asarray(port["pos"]) - region.anchor_at) + (1 - direction) * 12
        scores[index] = min(scores.get(index, np.inf), cost)
    return sorted(scores, key=lambda index: (scores[index], index))[:limit]


def read_project(path: Path) -> Project:
    path = path.resolve()
    doc = json.loads(path.read_text(encoding="utf-8"))
    title = doc.get("name", path.stem)
    if not isinstance(title, str) or not title.strip() or any(ch in title for ch in "\r\n"):
        raise ValueError("Provide a single-line project name")
    scale = doc.get("height_ldu")
    if scale is not None and (not isinstance(scale, (float, int)) or not np.isfinite(scale) or scale <= 0):
        raise ValueError("height_ldu must be positive")
    mesh = aligned_mesh(path.parent / doc["mesh"], doc.get("coordinates", "ldraw"), scale)
    if "support" in doc and "scaffold" in doc:
        raise ValueError("Use either support or scaffold")
    if "support" in doc:
        scaffold = path.parent / doc["support"]
    else:
        courses = doc.get("scaffold")
        if courses is None:
            courses = automatic_courses(mesh, _color(doc.get("skin_color", 19)))
        scaffold = scaffold_courses(courses)
    default_parts = doc.get("parts", DEFAULT_PARTS)
    landmarks = {name: _xyz(point, f"landmark {name}") for name, point in doc.get("landmarks_ldu", {}).items()}
    regions = [_region(row, mesh, default_parts, landmarks) for row in doc["regions"]]
    if not regions or len({r.name for r in regions}) != len(regions):
        raise ValueError("Provide at least one named region and use each name once")
    if not any(region.required for region in regions):
        raise ValueError("Provide at least one required region")
    inventory = None
    if "inventory" in doc:
        inventory = {}
        for item in doc["inventory"]:
            key = (part_id(item["part"]), _color(item["color"]))
            inventory[key] = inventory.get(key, 0) + _positive_int(item["quantity"], "inventory.quantity", 10000)
    return Project(title, path, mesh, scaffold, regions, landmarks, inventory,
                   _positive_int(doc.get("max_pieces", 4000), "max_pieces", 10000))
