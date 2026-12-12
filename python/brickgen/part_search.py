"""Find real attached placements for a desired visible silhouette and surface depth."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from contextlib import closing, nullcontext
from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np

from assembly_model.ldraw import LDrawLibrary
from booklet_mpd.solver.render import mesh, rasterize

from .native import BrickGenNative, KIND_NAMES
from .part_catalog import DEFAULT_CATALOG, LIBRARY
from .part_knowledge import DEFAULT_DB, DOMAINS, UsageModel, orientation, part_id

VIEWS = {
    "front": ((0, 0, -1), (0, 1, 0)),
    "rear": ((0, 0, 1), (0, 1, 0)),
    "right": ((1, 0, 0), (0, 1, 0)),
    "left": ((-1, 0, 0), (0, 1, 0)),
    "top": ((0, -1, 0), (0, 0, 1)),
}


@dataclass(frozen=True)
class TargetView:
    name: str
    axes: np.ndarray
    origin: np.ndarray
    cell: float
    mask: np.ndarray
    depth: np.ndarray | None

    @classmethod
    def from_json(cls, item: dict) -> TargetView:
        name = item["view"]
        if name not in VIEWS:
            raise ValueError(f"Unknown view {name!r}; expected one of {', '.join(VIEWS)}")
        origin = np.asarray(item["origin"], dtype=float)
        cell = float(item["cell"])
        rows = item["mask"]
        if (origin.shape != (2,) or not np.isfinite(origin).all() or not np.isfinite(cell) or cell <= 0
                or not isinstance(rows, list) or not rows or not isinstance(rows[0], str)
                or not all(isinstance(row, str) and len(row) == len(rows[0]) for row in rows)
                or len(rows) * len(rows[0]) > 64_000):
            raise ValueError("Each view needs a finite origin, positive cell size and rectangular mask of at most 64000 cells")
        if any(set(row) - {".", "#"} for row in rows):
            raise ValueError("Mask rows contain only '.' and '#'")
        mask = np.array([list(row) for row in rows]) == "#"
        if not mask.any():
            raise ValueError("The view has no occupied target cells")
        depth = None
        if item.get("depth") is not None:
            depth = np.broadcast_to(np.asarray(item["depth"], dtype=float), mask.shape)
            if not np.isfinite(depth[mask]).all():
                raise ValueError("Every occupied pixel needs a finite depth when specified")
        return cls(name, view_axes(name), origin, cell, mask, depth)


def view_axes(name: str) -> np.ndarray:
    eye, down = VIEWS[name]
    return np.array([np.cross(eye, down), down, -np.asarray(eye)])


def target_from_mesh(triangles: np.ndarray, name: str, cell: float = 1.0) -> TargetView:
    axes = view_axes(name)
    projected = triangles @ axes.T
    lower = np.floor(projected[:, :, :2].min(axis=(0, 1)) / cell) * cell - 2 * cell
    upper = np.ceil(projected[:, :, :2].max(axis=(0, 1)) / cell) * cell + 2 * cell
    w, h = np.rint((upper - lower) / cell).astype(int) + 1
    projected[:, :, :2] = (projected[:, :, :2] - lower) / cell
    depth, _ = rasterize(projected, np.zeros(len(projected), dtype=int), (h, w))
    mask = np.isfinite(depth)
    if not mask.any():
        raise ValueError(f"Feature is too small to sample in {name} at {cell:g} LDU")
    return TargetView(name, axes, lower, cell, mask, depth)


def score_surface(triangles: np.ndarray, view: TargetView) -> float:
    projected = triangles @ view.axes.T
    projected[:, :, :2] = (projected[:, :, :2] - view.origin) / view.cell
    h, w = view.mask.shape
    mins = projected[:, :, :2].min(axis=(0, 1))
    maxs = projected[:, :, :2].max(axis=(0, 1))
    overflow = (np.maximum(-mins, 0) + np.maximum(maxs - [w - 1, h - 1], 0)) / [w, h]
    depth, _ = rasterize(projected, np.zeros(len(projected), dtype=int), (h, w))
    visible = np.isfinite(depth)
    common = view.mask & visible
    if not common.any():
        return 0.0
    score = common.sum() / (view.mask | visible).sum()
    if view.depth is not None:
        error = np.abs(depth[common] - view.depth[common])
        score *= 0.65 + 0.35 * np.exp(-error / 4.0).mean()
    return float(score / (1 + overflow.sum()))


def bounds_corners(bounds: np.ndarray) -> np.ndarray:
    bits = np.array([[i & 1, (i >> 1) & 1, (i >> 2) & 1] for i in range(8)])
    return bounds[:, None, :3] + bits[None] * (bounds[:, None, 3:] - bounds[:, None, :3])


def coarse_scores(bounds: np.ndarray, targets: list[TargetView]) -> np.ndarray:
    corners = bounds_corners(bounds)
    scores = np.zeros(len(bounds))
    for target in targets:
        xy = corners @ target.axes[:2].T
        lo, hi = xy.min(axis=1), xy.max(axis=1)
        y, x = np.where(target.mask)
        wanted = np.stack((x, y), axis=1) * target.cell + target.origin
        left, right = wanted.min(axis=0) - target.cell / 2, wanted.max(axis=0) + target.cell / 2
        overlap = np.maximum(np.minimum(hi, right) - np.maximum(lo, left), 0).prod(axis=1)
        area = (hi - lo).prod(axis=1) + (right - left).prod() - overlap
        scores += overlap / np.maximum(area, 1e-9)
    return scores / len(targets)


def catalogue_candidates(path: Path, sizes: list[float], limit: int,
                         hosts: Sequence[str] = (), usage: UsageModel | None = None) -> list[str]:
    with np.load(path) as index:
        if "variants" not in index.files:
            raise ValueError("Rebuild this catalogue with python -m brickgen.part_catalog")
        valid = (index["connectors"] > 0) & ~index["variants"]
        names, bounds = index["names"][valid], index["bounds"][valid]
    dimensions = np.sort(bounds[:, 3:] - bounds[:, :3], axis=1)
    desired = np.maximum(np.sort(sizes), 1)
    # Rotated and thin parts may have larger bounds than the visible feature.
    error = np.abs(np.log(np.maximum(dimensions, 1) / desired)).sum(axis=1)
    # Interleave dimensional families so one brick's decoration variants cannot consume the budget.
    families: dict[tuple, int] = {}
    ranked = []
    for i in np.argsort(error, kind="stable"):
        group = tuple(dimensions[i].round(1))
        count = families.get(group, 0)
        families[group] = count + 1
        ranked.append((float(error[i]) + 0.12 * count, str(names[i])))
    geometric = [part for _, part in sorted(ranked)[:limit]]
    if usage is None or not hosts or limit < 10:
        return geometric
    # Reserve a bounded share for observed mating partners. Large or hidden mounting
    # features can make the bounding box a poor proxy for visible shape.
    by_host = []
    for host in dict.fromkeys(hosts):
        support = {}
        for (part, _), count in usage.host_counts(host)[0].items():
            support[part] = max(support.get(part, 0), count)
        by_host.append(sorted(support, key=lambda part: (-support[part], part)))
    take = max(1, (limit // 5) // len(by_host))
    available = set(names)
    prior = [part for ordered in by_host for part in ordered[:take] if part in available]
    return list(dict.fromkeys([*prior[:limit // 5], *geometric]))[:limit]


def target_sizes(targets: list[TargetView]) -> list[float]:
    dimensions = [None] * 3
    for target in targets:
        y, x = np.where(target.mask)
        for direction, extent in zip(target.axes[:2], (np.ptp(x), np.ptp(y))):
            axis = int(np.argmax(np.abs(direction)))
            dimensions[axis] = max(dimensions[axis] or 0, (extent + 1) * target.cell)
    return [dim if dim is not None else 4 for dim in dimensions]


def search(engine: BrickGenNative, library: LDrawLibrary, pieces: list[dict], hosts: list[int],
           targets: list[TargetView], parts: list[str], usage: UsageModel | None = None,
           pose_budget: int = 16, fine_angles: bool = False) -> list[dict]:
    if not targets or not hosts or any(i < 0 or i >= len(pieces) for i in hosts):
        raise ValueError("Search needs at least one target view and at least one valid host index")
    if pose_budget < 1:
        raise ValueError("The per-part pose budget must be positive")
    engine.reset()
    try:
        poses = [np.asarray(piece["matrix"]).reshape(4, 4) for piece in pieces]
        for i, (piece, pose) in enumerate(zip(pieces, poses)):
            if engine.add(part_id(piece["part"]), piece["color"], pose) != i:
                raise ValueError(f"Cannot load context piece {i}: {piece['part']}")
        inverses = {i: np.linalg.inv(poses[i]) for i in hosts}
        results = []
        for part in dict.fromkeys(map(part_id, parts)):
            if not part or "/" in part or ".." in part:
                raise ValueError(f"Invalid library part ID {part!r}")
            _, available, ports = engine.part_info(part)
            if not available or not ports:
                continue
            options = engine.candidates(part, hosts, max_out=2048, fine_angles=fine_angles,
                                        filter_collisions=True)
            if not len(options["matrices"]):
                continue
            boxes = coarse_scores(options["bboxes"], targets)
            # Only rasterize promising candidates, comparing actual mesh surfaces at the native mate.
            order = np.argsort(-boxes, kind="stable")[:pose_budget]
            geometry = mesh(library, part)
            if not len(geometry):
                continue
            for i in order:
                if boxes[i] <= 0:
                    break
                matrix = options["matrices"][i]
                host = int(options["hosts"][i])
                host_part = part_id(pieces[host]["part"])
                direction = orientation(inverses[host] @ matrix)
                triangles = geometry @ matrix[:3, :3].T + matrix[:3, 3]
                views = {target.name: score_surface(triangles, target) for target in targets}
                fit = sum(views.values()) / len(views)
                if fit <= 0:
                    continue
                evidence = usage.boost(host_part, part, direction) if usage is not None else 0.0
                results.append({"part": part, "matrix": matrix.tolist(), "host": host,
                                "host_part": host_part, "orientation": direction,
                                "connection": KIND_NAMES[int(options["kinds"][i])],
                                "mates": int(options["mates"][i]), "geometry_score": fit, "views": views,
                                "usage_log_lift": evidence, "score": fit + min(0.035, 0.005 * evidence)})
        return sorted(results, key=lambda result: (-result["score"], -result["geometry_score"], result["part"]))
    finally:
        engine.reset()


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--model", type=Path, required=True, help="LDraw or Studio context with the desired feature absent")
    cli.add_argument("--query", type=Path, required=True, help="target views and zero-based native host indices")
    cli.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    cli.add_argument("--knowledge", type=Path, default=DEFAULT_DB)
    cli.add_argument("--geometry-only", action="store_true")
    cli.add_argument("--domain", choices=DOMAINS)
    cli.add_argument("--parts", type=int, default=700)
    cli.add_argument("--poses", type=int, default=16)
    cli.add_argument("--top", type=int, default=10)
    args = cli.parse_args()
    if min(args.parts, args.poses, args.top) < 1:
        cli.error("search budgets and result limit must be positive")
    query = json.loads(args.query.read_text())
    views = [TargetView.from_json(item) for item in query["views"]]
    if not views or len({view.name for view in views}) != len(views):
        cli.error("provide at least one target view and give each view a distinct name")
    library = LDrawLibrary(str(LIBRARY))
    knowledge = nullcontext(None) if args.geometry_only else closing(UsageModel(args.knowledge, args.domain))
    with closing(BrickGenNative(use_studio=False)) as engine, knowledge as usage:
        model = engine.load_model(args.model)
        if not model.get("ok"):
            cli.error(model.get("error", "could not import model"))
        pieces, hosts = model["pieces"], query["hosts"]
        if not hosts or any(type(i) is not int or i < 0 or i >= len(pieces) for i in hosts):
            cli.error("provide one or more valid zero-based host indices")
        parts = query.get("allowed_parts")
        if parts is None:
            parts = catalogue_candidates(args.catalog, target_sizes(views), args.parts,
                                         [part_id(pieces[i]["part"]) for i in hosts], usage)
        results = search(engine, library, pieces, hosts, views, parts, usage, args.poses)
    print(json.dumps({"searched_parts": len(parts), "results": results[:args.top]}, indent=2))


if __name__ == "__main__":
    main()
