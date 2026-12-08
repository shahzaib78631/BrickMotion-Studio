"""Search two dependent placements and verify their insertion against each fixed prefix."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from dataclasses import asdict, dataclass
import json
from pathlib import Path

import numpy as np

from moc_architect.catalog import PartCatalog
from moc_architect.skeleton import PlacedBrick

from .affordance_intent import (
    Candidate, SurfaceProbe, SurfaceTarget, _available_parts, _candidates, _export,
    _passes, _placed, _prepare, _write_text,
)
from .native import BrickGenNative, CheckResult


@dataclass(frozen=True)
class Prefix:
    candidate: Candidate
    check: CheckResult
    port_cost: float


@dataclass(frozen=True)
class Match:
    additions: tuple[Candidate, ...]
    paths: tuple[dict, ...]
    area: float
    growth: tuple[float, float, float]
    checks: tuple[CheckResult, ...]
    pose_rank: int

    def evidence(self) -> dict:
        return {
            "additions": [{**candidate.evidence(), "insertion": path, "static_check": asdict(check)}
                          for candidate, path, check in zip(self.additions, self.paths, self.checks)],
            "patch_area_ldu2": self.area, "growth_ldu": self.growth,
            "static_check": asdict(self.checks[-1]), "pose_rank": self.pose_rank,
        }


def _connector_order(candidate: Candidate) -> tuple:
    return -candidate.mates, -candidate.grip


def _port_cost(probe: SurfaceProbe, ports: list[dict]) -> float:
    """Prefer open, outward-facing mounts near the requested surface and window."""
    u0, u1, v0, v1 = probe.target.window_ldu
    costs = []
    for port in ports:
        u, v, depth = probe.axes @ np.asarray(port["pos"])
        alignment = -float(probe.axes[2] @ np.asarray(port["axis"]))
        forward = depth - probe.target.depth_ldu
        window_gap = np.hypot(max(u0 - u, 0, u - u1), max(v0 - v, 0, v - v1))
        costs.append(float(window_gap + abs(forward) + 3 * max(-forward, 0) + 20 * (1 - alignment)))
    return min(costs, default=float("inf"))


def _first_moves(engine, catalog, probe, parts, pose_budget):
    prefixes = []
    singles = []
    rejections = []
    stats = Counter()
    at_cap = []
    for part in parts:
        candidates = _candidates(engine, part, pose_budget)
        stats["poses"] += len(candidates)
        if len(candidates) == pose_budget:
            at_cap.append(part)
        for candidate in candidates:
            brick = candidate.brick
            mesh = catalog.world_triangles(brick.part, brick.matrix)
            area, growth = probe.measure(mesh)
            if not probe.fits(growth):
                continue
            index = engine.size()
            with _placed(engine, brick):
                check = engine.check()
                if not _passes(check, index + 1, require_standing=False):
                    continue
                ports = engine.free_connectors([index])["connectors"]
                prefixes.append(Prefix(candidate, check, _port_cost(probe, ports)))
                if area < probe.target.min_area_ldu2 or (probe.target.require_standing and not check.stands):
                    continue
                stats["static_hits"] += 1
                path = engine.last_insertion()
            if path["ok"]:
                singles.append(Match((candidate,), (path,), area, growth, (check,), len(prefixes)))
            else:
                rejections.append(_rejection((candidate,), area, growth, check, 0, path))
    singles.sort(key=_match_order)
    return prefixes, singles, rejections, {
        "poses": stats["poses"], "valid_prefixes": len(prefixes), "parts_at_pose_budget": at_cap,
        "static_hits": stats["static_hits"], "verified_hits": len(singles),
    }


def _rejection(additions, area, growth, check, failed_step, path):
    return {
        "additions": [candidate.evidence() for candidate in additions],
        "patch_area_ldu2": area, "growth_ldu": growth, "static_check": asdict(check),
        "failed_step": failed_step + 1, "insertion": path,
    }


def _match_order(match: Match) -> tuple:
    return -match.area, sum(match.growth), match.pose_rank


def _follow(engine, catalog, probe, ordered_prefixes, parts, pose_budget, extension_budget):
    matches = []
    rejected = []
    stats = Counter()
    saturated = False
    for prefix in ordered_prefixes:
        if stats["poses"] == extension_budget:
            break
        root = prefix.candidate
        first = root.brick
        first_mesh = catalog.world_triangles(first.part, first.matrix)
        first_index = engine.size()
        first_path = None
        stats["expanded_prefixes"] += 1
        with _placed(engine, first):
            children = []
            for part in parts:
                candidates = _candidates(engine, part, pose_budget, hosts=[first_index])
                saturated |= len(candidates) == pose_budget
                children.extend(candidates)
            stats["enumerated_poses"] += len(children)
            children.sort(key=_connector_order)
            for child in children[:extension_budget - stats["poses"]]:
                stats["poses"] += 1
                mesh = catalog.world_triangles(child.brick.part, child.brick.matrix)
                area, growth = probe.measure(np.concatenate((first_mesh, mesh)))
                if area < probe.target.min_area_ldu2:
                    continue
                if first_path is None:
                    first_path = engine.last_insertion()
                with _placed(engine, child.brick):
                    check = engine.check()
                    if not _passes(check, first_index + 2, probe.target.require_standing):
                        continue
                    second_path = engine.last_insertion()
                if first_index not in second_path.get("joined_to", ()):
                    continue
                stats["static_hits"] += 1
                additions = (root, child)
                if not first_path["ok"] or not second_path["ok"]:
                    stats["insertion_rejected"] += 1
                    if len(rejected) < 5:
                        failed_step, path = (1, second_path) if first_path["ok"] else (0, first_path)
                        rejected.append(_rejection(additions, area, growth, check, failed_step, path))
                    continue
                matches.append(Match(additions, (first_path, second_path), area, growth,
                                     (prefix.check, check), stats["poses"]))
    return matches, rejected, {
        "poses": stats["poses"], "enumerated_poses": stats["enumerated_poses"],
        "expanded_prefixes": stats["expanded_prefixes"], "extension_budget_reached": stats["poses"] == extension_budget,
        "per_part_cap_reached": saturated, "static_hits": stats["static_hits"],
        "insertion_rejected": stats["insertion_rejected"], "verified_hits": len(matches),
        "first_verified_pose": matches[0].pose_rank if matches else None,
    }


def _export_matches(seed: list[PlacedBrick], matches: list[Match], directory: Path, limit: int) -> list[dict]:
    solutions = []
    seen = set()
    for match in matches:
        parts = tuple(action.brick.part for action in match.additions)
        if parts in seen:
            continue
        seen.add(parts)
        bricks = [action.brick for action in match.additions]
        path = _export(seed, bricks, directory / "models")
        solutions.append({**match.evidence(), "model": str(path.relative_to(directory))})
        if len(solutions) == limit:
            break
    return solutions


def compile_composition(target: SurfaceTarget, host: str, parts: list[str], out: Path,
                        context: Path | None, pose_budget: int, limit: int, extension_budget: int) -> dict:
    if extension_budget < 1:
        raise ValueError("extension_budget must be positive")
    with closing(BrickGenNative(use_studio=True, with_metadata=True)) as engine:
        catalog = PartCatalog(engine=engine)
        seed, context_check, probe = _prepare(engine, catalog, target, host, context)
        usable, skipped = _available_parts(engine, catalog, parts)
        prefixes, singles, single_rejections, first_stats = _first_moves(engine, catalog, probe, usable, pose_budget)
        measured_stats = baseline = None
        rejected = single_rejections[:5]
        matches = singles
        if not singles:
            by_connector = sorted(prefixes, key=lambda prefix: _connector_order(prefix.candidate))
            by_surface = sorted(by_connector, key=lambda prefix: prefix.port_cost)
            matches, rejected, measured_stats = _follow(
                engine, catalog, probe, by_surface, usable, pose_budget, extension_budget,
            )
            baseline_matches, baseline_rejected, baseline_stats = _follow(
                engine, catalog, probe, by_connector, usable, pose_budget, extension_budget,
            )
            baseline = {
                "search": baseline_stats, "insertion_rejections": baseline_rejected,
                "first_solution": baseline_matches[0].evidence() if baseline_matches else None,
            }
            matches.sort(key=_match_order)

    solutions = _export_matches(seed, matches, out.parent, limit)
    report = {
        "schema": "brickmotion.surface-intent.v2", "target": asdict(target),
        "context": [{"part": brick.part, "color": brick.color, "pose": brick.matrix.tolist()} for brick in seed],
        "context_static_check": asdict(context_check),
        "search": {"parts": parts, "skipped_parts": skipped, "pose_budget_per_part": pose_budget,
                   "extension_pose_budget": extension_budget, "first_moves": first_stats, "extensions": measured_stats},
        "connector_baseline": baseline, "insertion_rejections": rejected,
        "status": "matched" if solutions else "no_match_within_budget", "solutions": solutions,
    }
    _write_text(out, json.dumps(report, indent=2, allow_nan=False) + "\n")
    return report
