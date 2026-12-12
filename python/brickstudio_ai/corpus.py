"""Extract measured façade-style observations from local LDraw/Studio models.

Features record recognizable opening molds and nearby arch parts. Wall, frame
and sill colors are local dominant colors. Masonry describes embossed molds.
Widths are contiguous wall-course widths and rooflines describe visible caps
above those courses. Missing keys indicate insufficient evidence.

Examples share groups by set family, named MOC creator and detectable copies.
Unattributed MOCs form a single group. The split does not establish designer
independence for official sets, and visually related builds with different names
and poses can escape deduplication. Model-level grouping matters when evaluating
bands, as several observations can come from the same façade.
"""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import csv
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from tempfile import NamedTemporaryFile
import zlib

import numpy as np

from .language import FIELDS, PALETTE


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ATLAS = ROOT / ".cache/brickgen/technique-atlas.sqlite"
DEFAULT_DATA = ROOT.parent / "BrickMotion-Data"
DEFAULT_OUTPUT = ROOT / ".cache/brickstudio-ai/corpus.jsonl"
BUILDING = re.compile(
    r"\b(cottage|townhouse|house|town hall|shop|restaurant|tower|castle|palace|villa|"
    r"tavern|pub|emporium|diner|library|bakery|hotel|market|bank|museum|cafe|café|"
    r"blacksmith|building bonanza|signal box|pharmacy|police station|fire brigade)\b"
)
EXCLUDED = re.compile(
    r"\b(tree house|cafe racer|siege tower|opera house|lunar|airport|rover|"
    r"universal building|architecture|car|mini|eiffel|leaning tower)\b"
)
MOC_BUILDINGS = (
    "baby boutique", "dance club", "savage pub", "bell tower", "astronomy tower",
    "tour de lhorloge", "lower fortress", "skalitz castle", "signal box", "seaside cabin",
    "ma odele", "modular house", "ninjago city garden", "space diorama building",
    "sanctum sanctorum", "diner", "toystore",
)


@dataclass
class Model:
    source: str
    group: str
    title: str
    signature: frozenset
    observations: list[dict]


def _metadata(data_root: Path) -> dict[str, tuple[str, str]]:
    with (data_root / "omr/themes.csv").open(encoding="utf-8", newline="") as stream:
        themes = {row["id"]: row["name"] for row in csv.DictReader(stream)}
    with (data_root / "omr/sets.csv").open(encoding="utf-8", newline="") as stream:
        return {
            row["set_num"]: (row["name"], themes.get(row["theme_id"], ""))
            for row in csv.DictReader(stream)
        }


def _source_identity(source: str, name: str, metadata: dict) -> tuple[str, str] | None:
    if source == "omr":
        family = Path(name).parent.name
        title, theme = metadata.get(family, ("", ""))
        if theme == "Modular Buildings" or (
            theme != "Architecture" and BUILDING.search(title.lower()) and not EXCLUDED.search(title.lower())
        ):
            return f"set:{family}", title
        return None
    if source != "moc":
        return None
    title = re.sub(r"_+", " ", Path(name).stem)
    if not any(term in title.lower() for term in MOC_BUILDINGS):
        return None
    author = re.match(r"moc-\d+_([^_]+)_", Path(name).stem, re.I)
    return ("creator:" + author[1].strip().lower() if author else "creator:unattributed"), title


def _part_roles() -> dict[str, str]:
    entries = json.loads((ROOT / "public/data/catalog.json").read_text())
    roles = {}
    for item in entries:
        title = item["name"].lower()
        category = item["category"]
        if re.match(r"(?:brick )?arch \d", title) and "inverted" not in title:
            role = "arch"
        elif category == "Windows and Doors" and re.match(r"(?:window|door frame) \d", title):
            role = "frame"
        elif re.search(r"masonry|embossed bricks|profile brick", title):
            role = "texture"
        elif category in {"Bricks", "Bricks Special", "Bricks Curved", "Panels"}:
            role = "wall"
        elif category == "Tiles" or re.match(r"plate \d", title):
            role = "trim"
        else:
            continue
        roles[item["id"].lower()] = role
    return roles


def _color(colors: np.ndarray, allowed: np.ndarray, weights: np.ndarray) -> int | None:
    counts: Counter = Counter()
    for value, weight in zip(colors[allowed], weights[allowed]):
        counts[int(value)] += float(weight)
    best = counts.most_common(1)
    if best and best[0][0] in PALETTE and best[0][1] >= sum(counts.values()) * 0.32:
        return best[0][0]
    return None


def _merge_intervals(low: np.ndarray, high: np.ndarray) -> list[tuple[float, float]]:
    intervals: list[tuple[float, float]] = []
    for start, end in sorted(zip(low, high)):
        if intervals and start <= intervals[-1][1] + 2:
            intervals[-1] = (intervals[-1][0], max(end, intervals[-1][1]))
        else:
            intervals.append((start, end))
    return intervals


def _roof_edge(
    boxes: np.ndarray, width_axis: int, low: float, high: float,
    surface: np.ndarray, wall: np.ndarray, trim: np.ndarray, openings_top: float,
) -> str | None:
    # This reads a masonry wall cap immediately above this aperture band.
    # It deliberately abstains on gables, deeply recessed roofs, and incomplete caps.
    upper = surface & (wall | trim) & (boxes[:, 1] >= openings_top - 96)
    if not any(upper):
        return None
    sample = np.arange(low + 10, high, 20)
    heights: list[float] = []
    for at in sample:
        covering = upper & (boxes[:, width_axis] < at) & (boxes[:, width_axis + 3] > at)
        if not any(covering):
            return None
        lowest = float(boxes[covering, 1].min())
        if lowest > openings_top + 4 or not any(covering & trim & (abs(boxes[:, 1] - lowest) < 2)):
            return None
        heights.append(lowest)
    if len(heights) < 4:
        return None
    if max(heights) - min(heights) <= 2:
        return "flat"
    levels = Counter(round(height / 4) for height in heights)
    if 2 <= len(levels) <= 3 and min(levels.values()) >= 2 and max(heights) - min(heights) >= 8:
        return "stepped"
    return None


def _observations(pieces: list[dict], names: list[str], roles: dict[str, str]) -> list[dict]:
    boxes = np.array([piece["bbox"] for piece in pieces], dtype=float)
    spans = boxes[:, 3:] - boxes[:, :3]
    centers = (boxes[:, 3:] + boxes[:, :3]) / 2
    upright = np.array([piece["matrix"][5] > 0.985 for piece in pieces])
    labels = np.array([roles.get(name, "") for name in names])
    colors = np.array([piece["color"] for piece in pieces])
    walls = (labels == "wall") | (labels == "texture")
    trim = labels == "trim"
    frames = (labels == "frame") & upright & (spans[:, 1] >= 23)
    arches = (labels == "arch") & upright & (spans[:, 1] >= 14)
    data = []

    for depth_axis, width_axis in ((0, 2), (2, 0)):
        narrow = ((spans[:, width_axis] >= 30) & (spans[:, depth_axis] <= 24))
        openings = (frames | arches) & narrow
        remaining = set(np.flatnonzero(openings).tolist())
        while remaining:
            focus = min(remaining)
            same_band = openings & (abs(centers[:, depth_axis] - centers[focus, depth_axis]) <= 14)
            same_band &= abs(centers[:, 1] - centers[focus, 1]) <= 24
            same_band &= abs(centers[:, width_axis] - centers[focus, width_axis]) <= 88
            indices = sorted(remaining.intersection(np.flatnonzero(same_band).tolist()))
            remaining.difference_update(indices)
            row = boxes[indices]
            left, right = float(row[:, width_axis].min()), float(row[:, width_axis + 3].max())
            top, bottom = float(row[:, 1].min()), float(row[:, 4].max())
            depth = float(np.median(centers[indices, depth_axis]))
            surface = (boxes[:, depth_axis] <= depth + 4) & (boxes[:, depth_axis + 3] >= depth - 4)
            nearby = (boxes[:, width_axis + 3] > left - 44) & (boxes[:, width_axis] < right + 44)
            in_band = (boxes[:, 4] > top) & (boxes[:, 1] < bottom)
            wall = surface & nearby & in_band & walls & upright
            projected_area = spans[:, width_axis] * spans[:, 1]
            wall_color = _color(colors, wall, projected_area)
            if wall_color is None or sum(projected_area[wall]) < 1000:
                continue
            program: dict = {"wall_color": wall_color}
            arch_covers_opening = (boxes[:, width_axis] <= left + 12) & (boxes[:, width_axis + 3] >= right - 12)
            arch_covers_opening &= (boxes[:, 1] < top + 8) & (boxes[:, 4] >= top - 14)
            if any(arches[indices]) or any(surface & arch_covers_opening & arches):
                program["feature"] = "arched"
            elif any(frames[indices]):
                program["feature"] = "rectangular"

            area = sum(projected_area[wall])
            texture = sum(projected_area[wall & (labels == "texture")])
            if texture / area >= 0.12:
                program["masonry"] = "textured"
            elif texture == 0:
                program["masonry"] = "smooth"

            opening_row = np.zeros(len(pieces), dtype=bool)
            opening_row[indices] = True
            frame_color = _color(colors, opening_row, projected_area)
            if frame_color is not None and frame_color != wall_color:
                program["accent_color"] = frame_color
            sill = surface & trim & upright & (boxes[:, width_axis + 3] > left) & (boxes[:, width_axis] < right)
            sill &= (abs(boxes[:, 1] - bottom) <= 8) | (abs(boxes[:, 4] - top) <= 8)
            trim_color = _color(colors, sill, projected_area)
            if trim_color is not None:
                program["trim_color"] = trim_color

            # The nearest observed span must be supported by a continuous wall or sill.
            for y in (top - 4, bottom + 4):
                course = surface & (walls | trim) & upright & (boxes[:, 1] <= y) & (boxes[:, 4] >= y)
                intervals = _merge_intervals(boxes[course, width_axis], boxes[course, width_axis + 3])
                for a, b in intervals:
                    if a > left + 2 or b < right - 2:
                        continue
                    width = min(FIELDS["width"], key=lambda candidate: abs(candidate * 20 - (b - a)))
                    if abs(width * 20 - (b - a)) <= 10:
                        program["width"] = width
                        roofline = _roof_edge(boxes, width_axis, a, b, surface, walls, trim, top)
                        if roofline is not None:
                            program["roofline"] = roofline
                        break
                if "width" in program:
                    break
            data.append({
                "program": program,
                "evidence": {"opening_ids": [pieces[i]["id"] for i in indices],
                             "depth_axis": "x" if depth_axis == 0 else "z",
                             "opening_extent_ldu": [round(left, 2), round(top, 2), round(right, 2),
                                                    round(bottom, 2)]},
            })
    # Repeated equal bands in a single model give the same supervision.
    return list({tuple(sorted(row["program"].items())): row for row in data}.values())


def _shape_signature(pieces: list[dict], names: list[str]) -> frozenset:
    matrices = np.array([piece["matrix"] for piece in pieces]).reshape(-1, 4, 4)
    locations = matrices[:, :3, 3]
    locations = np.round((locations - locations.min(axis=0)) / 4).astype(int)
    # Ignore colour and the source's global translation in related-model comparisons.
    return frozenset((name, *location) for name, location in zip(names, locations))


def _related_groups(models: list[Model]) -> dict[str, str]:
    parent = {model.group: model.group for model in models}

    def root(key: str) -> str:
        while key != parent[key]:
            key = parent[key]
        return key

    for i, a in enumerate(models):
        for b in models[:i]:
            if root(a.group) == root(b.group):
                continue
            same_title = a.title.casefold() == b.title.casefold()
            small, large = sorted((len(a.signature), len(b.signature)))
            near_copy = small >= large * 0.90 and len(a.signature & b.signature) >= large * 0.90
            if same_title or near_copy:
                first, second = sorted((root(a.group), root(b.group)))
                parent[second] = first
    return {key: root(key) for key in parent}


def _split(group: str) -> str:
    slot = int.from_bytes(sha256(("brickstudio-corpus-v1/" + group).encode()).digest()[:4], "big") % 10
    return "test" if slot < 2 else "validation" if slot < 4 else "train"


def _atlas_models(atlas: Path, metadata: dict):
    with closing(sqlite3.connect(atlas.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for source, name, compressed in db.execute(
            "SELECT source,name,geometry FROM model_catalog WHERE source IN ('omr','moc') ORDER BY name"
        ):
            identity = _source_identity(source, name, metadata)
            if identity is not None:
                yield name, identity, json.loads(zlib.decompress(compressed))["pieces"]


def _cad_models(data_root: Path, metadata: dict):
    from brickgen.native import BrickGenNative
    from brickgen.part_knowledge import corpus_paths

    paths = sorted((path.relative_to(data_root), source) for source, path in corpus_paths(data_root)
                   if source != "cars")
    with closing(BrickGenNative(use_studio=False, with_metadata=True)) as engine:
        for relative, source in paths:
            name = relative.as_posix()
            identity = _source_identity(source, name, metadata)
            if identity is None:
                continue
            loaded = engine.load_model(data_root / relative, detailed=True)
            if loaded.get("ok") and loaded["pieces"]:
                yield name, identity, loaded["pieces"]


def build(atlas: Path | None, data_root: Path, output: Path) -> dict:
    metadata = _metadata(data_root)
    roles = _part_roles()
    models = []
    sources = _atlas_models(atlas, metadata) if atlas is not None else _cad_models(data_root, metadata)
    for name, (group, title), placements in sources:
        pieces = [piece for piece in placements if not piece["segment"]]
        if not pieces:
            continue
        names = [piece["part"].lower().removesuffix(".dat") for piece in pieces]
        observations = _observations(pieces, names, roles)
        models.append(Model(name, group, title, _shape_signature(pieces, names), observations))

    groups = _related_groups(models)
    seen = set()
    result = []
    for model in models:
        group = groups[model.group]
        for row in model.observations:
            style = tuple(sorted(row["program"].items()))
            if (group, style) in seen:
                continue
            seen.add((group, style))
            result.append({"source": model.source, "group": group, "split": _split(group), **row})
    if not result:
        raise ValueError("The native corpus did not contain usable façade observations")
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent,
                            prefix=f".{output.name}.", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            for row in result:
                stream.write(json.dumps(row, sort_keys=True) + "\n")
            stream.close()
            temporary.replace(output)
        finally:
            temporary.unlink(missing_ok=True)
    return {
        "source_models_examined": len(models),
        "source_models_used": len({row["source"] for row in result}),
        "groups": dict(Counter(_split(group) for group in {row["group"] for row in result})),
        "records": dict(Counter(row["split"] for row in result)),
        "field_counts": dict(Counter(key for row in result for key in row["program"])),
        "output": str(output),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--atlas", type=Path, help="read an existing technique atlas")
    mode.add_argument("--from-cad", action="store_true", help="read native CAD files without an atlas")
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    atlas = args.atlas
    if atlas is None and not args.from_cad and args.data_root == DEFAULT_DATA and DEFAULT_ATLAS.is_file():
        atlas = DEFAULT_ATLAS
    print(json.dumps(build(atlas, args.data_root, args.output), indent=2))


if __name__ == "__main__":
    main()
