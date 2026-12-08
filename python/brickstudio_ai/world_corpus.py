"""Pack connected native CAD components for the general BrickMotion model.

The technique atlas includes flattened parts, their original LDraw poses, and
native mate edges. Every exported sequence retains its CAD source and an
earlier connector parent for every piece after the root. A source model can
contribute several independent components and all its components share a split.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import blake2s
import heapq
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from urllib.parse import unquote
import zlib

import numpy as np

from brickgen.geometry import ROT24, YAW90, nearest_rot24

from .corpus import DEFAULT_ATLAS, DEFAULT_DATA, _metadata

DEFAULT_OUT = DEFAULT_ATLAS.parents[1] / "brickstudio-ai/world/atlas"
SET_NUMBER = re.compile(r"^(\d{3,8})(?:-(\d{1,2}))?(?=$|[ _-])")
MOC_NUMBER = re.compile(r"^MOC[-_ ](\d+)[ _-]+", re.I)
VARIANT = re.compile(r"(?:[_ ](?:MOD|V\d+|copy|instructions?|studio file|8w(?:ide)?|for .+|by .+))+$",
                     re.I)
CATEGORIES = {
    "figure": r"brickheadz|minifig|action figure|bionicle|hero factory|character|superman|batman|doll",
    "rail": r"train|railway|locomotive|monorail|caboose|streetcar|railroad",
    "space": r"space|futur(?:e|istic)|ufo|galaxy|star wars|starship|lunar|spaceship",
    "aircraft": r"aircraft|helicopter|biplane|glider|airliner|jet|plane|airport",
    "watercraft": r"boat|submarine|watercraft|yacht|sailboat|frigate|shipwreck|ship|raft|galleon",
    "architecture": r"castles?|modular|architecture|house|building|station|bakery|diner|temple|tower|hotel|shop|village|palace",
    "vehicle": r"cars?|truck|buggy|roadster|van|tractor|motorcycle|speed champions|racer|coupe|coupé|dragster|vehicle|automobile",
    "creature": r"dinosaurs?|creatures?|dragon|dog|cats?|birds?|ducks?|shark|whale|animals?|turtle",
}


def _words(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def _identity(source: str, name: str, metadata: dict) -> tuple[str, str, list[str], set[str]]:
    path = Path(name)
    stem = unquote(path.stem)
    keys: list[str] = []
    given_set = path.parent.name if source == "omr" else None
    title, theme = "", ""
    moc = MOC_NUMBER.match(stem)
    if moc:
        keys.append(f"moc:{moc[1]}")
        remainder = stem[moc.end():]
        creator, sep, model = remainder.lstrip("_").partition("_")
        if sep and creator and model:
            keys.append(f"creator:{_words(creator)}")
            stem = model.lstrip("_")
        else:
            stem = remainder
    elif number := SET_NUMBER.match(stem):
        # Four-digit years in car names are also valid historical set numbers.
        if source == "omr" or number[2] or len(number[1]) >= 5:
            given_set = given_set or f"{number[1]}-{number[2] or '1'}"
            stem = stem[number.end():].lstrip(" _-")
    if given_set:
        keys.append(f"set:{given_set.split('-', 1)[0]}")
        title, theme = metadata.get(given_set, ("", ""))
    if source == "cars" and (creator := re.search(r"\bby ([^_]+?)(?:\s+for\s|$)", stem, re.I)):
        keys.append(f"creator:{_words(creator[1])}")

    short_title = VARIANT.sub("", stem.replace("_", " ")).strip(" -")
    short_title = re.sub(r"\s*\(\d+\)$", "", short_title).strip()
    caption = title
    if short_title and _words(short_title) != _words(title):
        caption = f"{title}, {short_title}" if title else short_title
    caption = caption or path.stem.replace("_", " ")
    category = "vehicle" if source == "cars" else next(
        (label for label, regex in CATEGORIES.items()
         if re.search(rf"\b(?:{regex})\b", f"{caption} {theme}", re.I)), "general")
    # Cross-source title matching only uses distinctive names.
    alternatives = {_words(value) for value in (title, short_title) if len(_words(value).split()) >= 2}
    return caption, category, keys, alternatives


class _Groups:
    def __init__(self) -> None:
        self.parents: dict[str, str] = {}

    def root(self, key: str) -> str:
        self.parents.setdefault(key, key)
        while key != self.parents[key]:
            self.parents[key] = self.parents[self.parents[key]]
            key = self.parents[key]
        return key

    def join(self, names: list[str]) -> None:
        roots = sorted({self.root(name) for name in names})
        for item in roots[1:]:
            self.parents[item] = roots[0]


def _shape_key(parts: np.ndarray, xyz: np.ndarray) -> str:
    """Match translations, quarter-turns and palette changes across source files."""
    keys = []
    for yaw in YAW90:
        positions = xyz @ yaw.T
        scaled = np.rint((positions - positions.min(axis=0)) * 20).astype("<i4")
        rows = np.column_stack((parts, scaled)).astype("<i4", copy=False)
        order = np.lexsort((rows[:, 3], rows[:, 2], rows[:, 1], rows[:, 0]))
        keys.append(blake2s(rows[order].tobytes(), digest_size=16).hexdigest())
    return min(keys)


def _components(data: dict, *, minimum: int):
    pieces = data["pieces"]
    order = [
        (piece["step"], -float(piece["bbox"][4]), index)
        for index, piece in enumerate(pieces)
    ]
    permitted = {i for i, piece in enumerate(pieces) if not piece["segment"]}
    graph = [[] for _ in pieces]
    for a, b, *_ in data["edges"]:
        if a in permitted and b in permitted and a != b:
            graph[a].append(b)
            graph[b].append(a)

    for root in sorted(permitted, key=order.__getitem__):
        if root not in permitted:
            continue
        # Prefer the source's early steps and a low base where permitted by
        # mates. A min-heap never inserts an unconnected instruction.
        visited = {}
        placements = []
        parents = []
        frontier = [(order[root], root, -1)]
        while frontier:
            _, node, parent = heapq.heappop(frontier)
            if node in visited:
                continue
            visited[node] = len(placements)
            permitted.remove(node)
            placements.append(node)
            parents.append(parent)
            for neighbor in graph[node]:
                if neighbor in permitted:
                    heapq.heappush(frontier, (order[neighbor], neighbor, visited[node]))
        if len(placements) >= minimum:
            yield placements, parents


def _choose_splits(records: list[dict], groups: _Groups, reserved: set[str]) -> dict[str, str]:
    names = {entry["name"]: groups.root("source:" + entry["name"]) for entry in records}
    forced = {names[name] for name in reserved if name in names}
    splits = {}
    for group in set(names.values()):
        bucket = int.from_bytes(blake2s(f"brickmotion-world-v1/{group}".encode(), digest_size=4).digest(), "big") % 20
        splits[group] = "test" if group in forced or bucket < 2 else "validation" if bucket < 4 else "train"
    return {name: splits[group] for name, group in names.items()}


def build(atlas: Path, data_root: Path, out: Path, *, minimum: int = 4) -> dict:
    if minimum < 2:
        raise ValueError("Component minimum must be at least two parts.")
    out.parent.mkdir(parents=True, exist_ok=True)
    metadata = _metadata(data_root)
    parts: dict[str, int] = {}
    groups = _Groups()
    records = []
    reserved = set()
    pointers = [0]
    scanned = 0
    connected = 0
    with closing(sqlite3.connect(atlas.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        capacity = db.execute("SELECT COALESCE(SUM(pieces), 0) FROM model_catalog").fetchone()[0]
        packed = {
            "part": np.empty(capacity, dtype=np.int32),
            "color": np.empty(capacity, dtype=np.int32),
            "parent": np.empty(capacity, dtype=np.int32),
            "xyz": np.empty((capacity, 3), dtype=np.float32),
            "rot": np.empty(capacity, dtype=np.uint8),
            "rotation": np.empty((capacity, 3, 3), dtype=np.float32),
        }
        rows = db.execute("SELECT source,name,geometry FROM model_catalog ORDER BY name")
        for source, name, payload in rows:
            scanned += 1
            data = json.loads(zlib.decompress(payload))
            pieces = data["pieces"]
            if not pieces:
                continue
            labels = [piece["part"].removesuffix(".dat") for piece in pieces]
            part_ids = np.asarray([parts.setdefault(label, len(parts)) for label in labels], dtype=np.int32)
            poses = np.asarray([piece["matrix"] for piece in pieces], dtype=np.float64).reshape(-1, 4, 4)
            colors = np.asarray([piece["color"] for piece in pieces], dtype=np.int32)
            positions, rotations = poses[:, :3, 3], poses[:, :3, :3]
            caption, category, keys, alternatives = _identity(source, name, metadata)
            groups.join(["source:" + name, *keys, *("title:" + label for label in alternatives),
                         "geometry:" + _shape_key(part_ids, positions)])
            # Preserve the explicit Lexus holdout used in the car research.
            if "ls400" in name.casefold() or "283448" in name:
                reserved.add(name)

            components = sorted(_components(data, minimum=minimum), key=lambda pair: -len(pair[0]))
            connected += bool(components)
            for component, (nodes, parents) in enumerate(components):
                span = slice(pointers[-1], pointers[-1] + len(nodes))
                packed["part"][span] = part_ids[nodes]
                packed["color"][span] = colors[nodes]
                packed["parent"][span] = parents
                packed["xyz"][span] = positions[nodes]
                packed["rotation"][span] = rotations[nodes]
                packed["rot"][span] = nearest_rot24(rotations[nodes])
                pointers.append(span.stop)
                records.append({
                    "name": name, "source": source, "caption": caption, "category": category,
                    "complete": len(nodes) == len(pieces), "component": component,
                    "model_parts": len(pieces),
                })
            if scanned % 500 == 0:
                print(f"Processed {scanned} CAD models ({pointers[-1]:,} retained placements)", flush=True)

    if not records:
        raise ValueError("No qualifying native connector components were found.")
    splits = _choose_splits(records, groups, reserved)
    for entry in records:
        entry["group"] = groups.root("source:" + entry["name"])
        entry["split"] = splits[entry["name"]]
    summary = {
        "models_scanned": scanned,
        "models_with_components": connected,
        "native_placements": capacity,
        "retained_placements": pointers[-1],
        "retained_components": len(records),
        "part_ids": len(parts),
        "complete_models": sum(record["complete"] for record in records),
        "sources": {},
        "splits": {},
    }
    for field in ("source", "split"):
        counts = defaultdict(Counter)
        identities = defaultdict(set)
        for index, record in enumerate(records):
            key = record[field]
            counts[key]["components"] += 1
            counts[key]["placements"] += pointers[index + 1] - pointers[index]
            identities[key].add(record["name"] if field == "source" else record["group"])
        for key, count in counts.items():
            count["models" if field == "source" else "groups"] = len(identities[key])
        summary["sources" if field == "source" else "splits"] = dict(counts)

    files = {field: array[:pointers[-1]] for field, array in packed.items()}
    with TemporaryDirectory(prefix=".atlas-pack-", dir=out.parent) as tmp:
        staged = Path(tmp) / "atlas"
        np.savez(staged.with_suffix(".npz"), ptr=np.asarray(pointers, dtype=np.int64), **files)
        staged.with_suffix(".json").write_text(
            json.dumps({"parts": list(parts), "records": records, "summary": summary}, indent=2) + "\n"
        )
        for ending in (".npz", ".json"):
            os.replace(staged.with_suffix(ending), out.with_suffix(ending))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--atlas", type=Path, default=DEFAULT_ATLAS)
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--minimum", type=int, default=4)
    args = parser.parse_args()
    print(json.dumps(build(args.atlas, args.data_root, args.out, minimum=args.minimum), indent=2))


if __name__ == "__main__":
    main()
