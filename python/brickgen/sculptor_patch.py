"""Compile an aligned facial-region mesh into a checked LEGO patch on a fixed anchor."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, closing
from dataclasses import asdict, dataclass
import json
from pathlib import Path

import numpy as np

from booklet_mpd.solver.render import rasterize
from moc_architect.catalog import PartCatalog
from moc_architect.target import load_mesh_any

from .affordance_intent import (
    EPSILON, MAX_CELLS, Candidate, _available_parts, _candidates, _export, _passes, _placed,
    _prepare_seed, _write_text, envelope_growth,
)
from .native import MAX_CANDS, BrickGenNative
from .part_knowledge import part_id
from .part_search import VIEWS, TargetView, target_from_mesh


@dataclass(frozen=True)
class PatchView:
    target: TargetView
    background: np.ndarray
    weights: np.ndarray | None = None

    @staticmethod
    def depths(view: TargetView, triangles: np.ndarray) -> np.ndarray:
        projected = triangles @ view.axes.T
        projected[:, :, :2] = (projected[:, :, :2] - view.origin) / view.cell
        depth, _ = rasterize(projected, np.zeros(len(projected), dtype=np.int64), view.mask.shape)
        return depth

    def evaluate(self, triangles: np.ndarray, tolerance: float) -> dict:
        depth = self.depths(self.target, triangles)
        visible = depth + 1e-5 < self.background
        common = visible & self.target.mask
        errors = np.abs(depth[common] - self.target.depth[common])
        union = int((visible | self.target.mask).sum())
        uvs = (triangles @ self.target.axes[:2].T - self.target.origin) / self.target.cell
        size = np.asarray(self.target.mask.shape[::-1])
        outside = np.maximum(-uvs.min(axis=(0, 1)), 0) + np.maximum(uvs.max(axis=(0, 1)) - size + 1, 0)
        overflow = float(np.sum(outside / size))
        good = np.exp(-errors / tolerance)
        if self.weights is None:
            score = good.sum() / union
        else:
            score = (good * self.weights[common]).sum() / self.weights[visible | self.target.mask].sum()
        return {
            "view": self.target.name,
            "mask_iou": float(common.sum() / union),
            "mean_depth_error_ldu": float(errors.mean()) if len(errors) else None,
            "frame_overflow": overflow,
            "score": float(score / (1 + overflow)),
        }


@dataclass(frozen=True)
class PatchFit:
    additions: tuple[Candidate, ...]
    views: tuple[dict, ...]
    growth: tuple[float, float, float]

    @property
    def score(self) -> float:
        return float(np.mean([view["score"] for view in self.views]))


def verify_fit(engine: BrickGenNative, fit: PatchFit, anchor: int | None = None) -> list[dict] | None:
    evidence = []
    with ExitStack() as stack:
        for candidate in fit.additions:
            placed = engine.size()
            stack.enter_context(_placed(engine, candidate.brick))
            check = engine.check()
            if not _passes(check, placed + 1, require_standing=True):
                return None
            insertion = engine.last_insertion()
            if not insertion["ok"] or (candidate.host if anchor is None else anchor) not in insertion["joined_to"]:
                return None
            evidence.append({**candidate.evidence(), "insertion": insertion, "static_check": asdict(check)})
            anchor = placed
    return evidence


def _select(engine, seed, anchor, fits, out, limit, minimum_score):
    selected = []
    seen = set()
    best = None
    for fit in sorted(fits, key=lambda item: -item.score):
        if fit.score <= 0 or (best is not None and fit.score < minimum_score):
            break
        parts = tuple(candidate.brick.part for candidate in fit.additions)
        if parts in seen:
            continue
        if (steps := verify_fit(engine, fit, anchor)) is None:
            continue
        if best is None:
            best = {"score": fit.score, "parts": list(parts), "views": fit.views, "growth_ldu": fit.growth}
        if fit.score < minimum_score:
            break
        path = _export(seed, [action.brick for action in fit.additions], out.parent / "models")
        selected.append({"score": fit.score, "views": fit.views, "growth_ldu": fit.growth, "additions": steps,
                         "model": str(path.relative_to(out.parent))})
        seen.add(parts)
        if len(selected) == limit:
            break
    return selected, best


def patch_targets(triangles: np.ndarray, views: list[str], cell: float) -> list[TargetView]:
    if len(set(views)) < 2 or any(view not in VIEWS for view in views):
        raise ValueError("Choose at least two distinct orthographic views")
    if not len(triangles) or not np.isfinite(triangles).all() or not np.isfinite(cell) or cell <= 0:
        raise ValueError("The region must contain finite triangles and use a positive cell size")
    size = np.ptp(triangles.reshape(-1, 3), axis=0)
    if np.prod(np.ceil(np.sort(size)[-2:] / cell) + 7) > MAX_CELLS:
        raise ValueError("Crop the mesh to a smaller region or use a larger cell size")
    return [target_from_mesh(triangles, view, cell) for view in dict.fromkeys(views)]


def _landmark_weights(view, landmarks):
    if not len(landmarks):
        return None
    pixels = (np.asarray(landmarks) @ view.axes[:2].T - view.origin) / view.cell
    rows, cols = np.ogrid[:view.mask.shape[0], :view.mask.shape[1]]
    weights = np.zeros(view.mask.shape)
    for x, y in pixels:
        dist_squared = ((cols - x) ** 2 + (rows - y) ** 2) * view.cell**2
        weights = np.maximum(weights, np.exp(-dist_squared / (2 * 6**2)))
    return 1 + weights


def patch_search(engine, catalog, targets, background, anchors, pool, *, tolerance, pose_budget,
                 extension_budget, max_growth=None, color=15, max_additions=2, allowed=None, landmarks=()):
    """Generate and measure candidates on the live world; leave the world intact."""
    measurements = [PatchView(view, PatchView.depths(view, background), _landmark_weights(view, landmarks))
                    for view in targets]
    bounds = np.stack((background.min(axis=(0, 1)), background.max(axis=(0, 1))))

    def measure(candidates, triangles):
        growth = envelope_growth(bounds, triangles)
        if max_growth is not None and any(value > limit + EPSILON for value, limit in zip(growth, max_growth)):
            return None
        if allowed is not None and not allowed(candidates):
            return None
        return PatchFit(tuple(candidates), tuple(view.evaluate(triangles, tolerance) for view in measurements), growth)

    singles = []
    saturated = []
    first_poses = 0
    for part in pool:
        candidates = _candidates(engine, part, pose_budget, hosts=anchors, color=color)
        first_poses += len(candidates)
        if len(candidates) == pose_budget:
            saturated.append(part)
        for candidate in candidates:
            mesh = catalog.world_triangles(part, candidate.brick.matrix)
            if (fit := measure([candidate], mesh)) is not None:
                singles.append(fit)

    expanded_poses = expansions = 0
    layers = [singles]
    for depth in range(2, max_additions + 1):
        next_layer = []
        budget_left = extension_budget - expanded_poses
        layer_budget = budget_left // (max_additions - depth + 1)
        used = 0
        if not layer_budget:
            break
        ranked = sorted(layers[-1], key=lambda fit: (-fit.score, -fit.additions[-1].mates))
        for fit in ranked:
            if used == layer_budget:
                break
            parent_mesh = np.concatenate([catalog.world_triangles(a.brick.part, a.brick.matrix) for a in fit.additions])
            expansions += 1
            with ExitStack() as stack:
                for action in fit.additions:
                    stack.enter_context(_placed(engine, action.brick))
                hosts = [engine.size() - 1]
                children = [candidate for part in pool
                            for candidate in _candidates(engine, part, pose_budget, hosts=hosts, color=color)]
                children.sort(key=lambda action: (-action.mates, -action.grip))
                for child in children[:layer_budget - used]:
                    used += 1
                    child_mesh = catalog.world_triangles(child.brick.part, child.brick.matrix)
                    candidate_fit = measure((*fit.additions, child), np.concatenate((parent_mesh, child_mesh)))
                    if candidate_fit is not None:
                        next_layer.append(candidate_fit)
        expanded_poses += used
        layers.append(next_layer)
    return layers, {
        "parts_at_first_pose_cap": saturated, "one_part_poses": first_poses,
        "expanded_prefixes": expansions, "extension_poses": expanded_poses,
    }


def compile_patch(mesh: Path, context: Path, out: Path, *, anchor: int, parts: list[str],
                  views: list[str], cell: float = 1.0, tolerance: float = 4.0,
                  minimum_score: float = 0.15, pose_budget: int = 96, extension_budget: int = 512,
                  max_growth: list[float] | None = None) -> dict:
    if len(set(views)) < 2 or any(view not in VIEWS for view in views):
        raise ValueError("Choose at least two distinct orthographic views")
    if not np.isfinite([cell, tolerance, minimum_score]).all() or min(cell, tolerance) <= 0 or not 0 < minimum_score <= 1:
        raise ValueError("Cell size and depth tolerance must be positive and the fit threshold must be in (0, 1]")
    if not 1 <= pose_budget <= MAX_CANDS or extension_budget < 1 or not parts:
        raise ValueError("Use positive pose budgets and an allowed part pool")
    if max_growth is not None and (len(max_growth) != 3 or not np.isfinite(max_growth).all() or min(max_growth) < 0):
        raise ValueError("Use three finite, nonnegative envelope growth limits")
    mesh, context, out = mesh.resolve(), context.resolve(), out.resolve()
    triangles = load_mesh_any(mesh)
    targets = patch_targets(triangles, views, cell)

    with closing(BrickGenNative(use_studio=True, with_metadata=True)) as engine:
        catalog = PartCatalog(engine=engine)
        seed, seed_check, background = _prepare_seed(engine, catalog, "3031", context)
        if not 0 <= anchor < len(seed):
            raise ValueError("The anchor index must identify a placed context part")
        pool, skipped = _available_parts(engine, catalog, sorted(set(map(part_id, parts))))
        (singles, pairs), stats = patch_search(
            engine, catalog, targets, background, [anchor], pool, tolerance=tolerance,
            pose_budget=pose_budget, extension_budget=extension_budget, max_growth=max_growth,
        )
        one, first_fit = _select(engine, seed, anchor, singles, out, 1, minimum_score)
        two, second_fit = _select(engine, seed, anchor, pairs, out, 3, minimum_score)

    report = {
        "schema": "brickmotion.sculptor-patch.v1", "mesh": str(mesh), "context": str(context),
        "anchor": anchor, "anchor_part": seed[anchor].part, "context_static_check": asdict(seed_check),
        "status": "matched" if one or two else "no_match_within_budget",
        "target": {"views": [view.name for view in targets], "cell_ldu": cell, "depth_tolerance_ldu": tolerance,
                   "minimum_score": minimum_score, "max_growth_ldu": max_growth},
        "search": {"parts": pool, "skipped_parts": skipped, **stats,
                   "pose_budget_per_part": pose_budget, "extension_budget": extension_budget,
                   "two_part_poses": stats["extension_poses"]},
        "best_verified_fit": {"one_part": first_fit, "two_part": second_fit},
        "one_part": one, "two_part": two,
    }
    _write_text(out, json.dumps(report, indent=2, allow_nan=False) + "\n")
    return report


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mesh", type=Path, required=True, help="Cropped region mesh aligned in LDraw world coordinates")
    cli.add_argument("--context", type=Path, required=True, help="Fixed LDraw support assembly")
    cli.add_argument("--anchor", type=int, required=True, help="Zero-based placed support index")
    cli.add_argument("--parts", nargs="+", required=True, help="Allowed LDraw part IDs")
    cli.add_argument("--views", nargs="+", default=["front", "top"], choices=sorted(VIEWS))
    cli.add_argument("--cell", type=float, default=1.0)
    cli.add_argument("--tolerance", type=float, default=4.0)
    cli.add_argument("--minimum-score", type=float, default=0.15)
    cli.add_argument("--max-growth", type=float, nargs=3, metavar=("X", "Y", "Z"))
    cli.add_argument("--pose-budget", type=int, default=96)
    cli.add_argument("--extension-budget", type=int, default=512)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    try:
        report = compile_patch(**vars(args))
    except (OSError, ValueError) as exc:
        cli.error(str(exc))
    print(f"{report['status']}. Report at {args.out.resolve()}")


if __name__ == "__main__":
    main()
