"""Build a region-constrained LEGO bust from an aligned SculptorAI project mesh."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack, closing
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from uuid import uuid4

import numpy as np

from moc_architect.catalog import PartCatalog
from moc_architect.skeleton import PlacedBrick

from .affordance_intent import Candidate, _available_parts, _passes, _placed, _prepare_seed, _write_text
from .native import MAX_CANDS, BrickGenNative
from .sculptor_export import BM_BIN, plan_assembly, verify_export, write_instructions, write_ldraw, write_materials
from .sculptor_geometry import landmark_depths, preview, regional_fit, whole_views
from .sculptor_patch import PatchFit, patch_search, verify_fit
from .sculptor_project import Project, Region, choose_anchors, read_project


@dataclass(frozen=True)
class Choice:
    region: str
    fit: PatchFit | None
    replay: list[dict]


@dataclass(frozen=True)
class State:
    choices: tuple[Choice, ...] = ()

    @property
    def bricks(self) -> list[PlacedBrick]:
        return [action.brick for choice in self.choices if choice.fit is not None for action in choice.fit.additions]

    @property
    def score(self) -> float:
        return sum(choice.fit.score - 0.015 * len(choice.fit.additions)
                   for choice in self.choices if choice.fit is not None)


def _inventory(bricks):
    return Counter((brick.part, brick.color) for brick in bricks)


def _allows(project: Project, used: Counter, additions) -> bool:
    if sum(used.values()) + len(additions) > project.max_pieces:
        return False
    if project.inventory is None:
        return True
    for key, count in Counter((item.brick.part, item.brick.color) for item in additions).items():
        if count + used[key] > project.inventory.get(key, 0):
            return False
    return True


def _mesh(catalog, bricks):
    return np.concatenate([catalog.world_triangles(brick.part, brick.matrix) for brick in bricks])


def _start(engine, catalog, project):
    if isinstance(project.scaffold, Path):
        seed, check, _ = _prepare_seed(engine, catalog, "3031", project.scaffold)
    else:
        engine.reset()
        seed = project.scaffold
        for i, brick in enumerate(seed):
            if not len(catalog.local_triangles(brick.part)) or engine.add(brick.part, brick.color, brick.matrix) != i:
                raise ValueError(f"Cannot load scaffold part {brick.part}")
        check = engine.check()
    if not _passes(check, len(seed), require_standing=True):
        raise ValueError(f"The support needs to be standing, connected and overlap-free. Native result {check}")
    counts = _inventory(seed)
    if sum(counts.values()) > project.max_pieces or (
        project.inventory is not None and any(qty > project.inventory.get(key, 0) for key, qty in counts.items())
    ):
        raise ValueError("The scaffold exceeds the project's piece budget or inventory")
    return seed, check


def _fit_order(fit: PatchFit):
    return -(fit.score - 0.015 * len(fit.additions))


def _locked_choice(engine, project, seed, state, region, previous):
    if not previous["filled"]:
        return [] if region.required else [Choice(region.name, None, [])]
    size = len(seed) + len(state.bricks)
    actions = []
    for index, step in enumerate(previous["additions"]):
        host = step["host_index"] if index == 0 else size + index - 1
        pose = np.asarray(step["pose"], dtype=float)
        if pose.shape != (4, 4) or not np.isfinite(pose).all() or (index == 0 and not 0 <= host < len(seed)):
            raise ValueError(f"The prior report has an invalid placement in {region.name}")
        brick = PlacedBrick(step["part"], step["color"], pose, "surface")
        actions.append(Candidate(brick, host, step["reported_mates"], step["reported_grip"]))
    if not _allows(project, _inventory(seed + state.bricks), actions):
        return []
    views = previous.get("local_views") or [{"score": previous["local_fit"]}]
    fit = PatchFit(tuple(actions), tuple(views), (0., 0., 0.))
    with ExitStack() as stack:
        for brick in state.bricks:
            stack.enter_context(_placed(engine, brick))
        replay = verify_fit(engine, fit)
    return [Choice(region.name, fit, replay)] if replay is not None else []


def _alternatives(engine, catalog, project, seed, state, region, pose_budget, extension_budget, limit, anchor_limit):
    base = state.bricks
    with ExitStack() as stack:
        for brick in base:
            stack.enter_context(_placed(engine, brick))
        anchors = choose_anchors(region, engine.free_connectors()["connectors"], len(seed), anchor_limit)
        inventory = _inventory(seed + base)
        pool, skipped = _available_parts(engine, catalog, region.parts)
        if project.inventory is not None:
            pool = [part for part in pool if inventory[part, region.color] < project.inventory.get((part, region.color), 0)]
        background = _mesh(catalog, seed + base)
        if not anchors or not pool:
            return [], {"anchors": anchors, "skipped_parts": skipped, "verified_candidates": 0}
        # Inventory, context collision, and insertion are shared across all competing patches.
        fits, stats = patch_search(
            engine, catalog, region.targets, background, anchors, pool, tolerance=region.tolerance,
            pose_budget=pose_budget, extension_budget=extension_budget,
            max_growth=region.max_growth, color=region.color, max_additions=region.max_additions,
            allowed=lambda additions: _allows(project, inventory, additions), landmarks=region.landmarks,
        )
        seen = set()
        choices = []
        checked = 0
        for fit in sorted((fit for layer in fits for fit in layer if fit.score >= region.min_fit), key=_fit_order):
            # Retain geometrically distinct placements, including different poses of the same parts.
            key = tuple((action.brick.part, tuple(np.round(action.brick.matrix[:3, 3], 2)),
                         tuple(np.round(action.brick.matrix[:3, :3].ravel(), 2))) for action in fit.additions)
            if key in seen:
                continue
            seen.add(key)
            checked += 1
            if (replay := verify_fit(engine, fit)) is not None:
                choices.append(Choice(region.name, fit, replay))
                if len(choices) == limit:
                    break
            if checked == max(32, limit * 12):
                break
        return choices, {**stats, "anchors": anchors, "skipped_parts": skipped,
                         "checked_candidates": checked, "verified_candidates": len(choices)}


def _search(engine, catalog, project, seed, *, beam_width, pose_budget, extension_budget, anchor_limit, locked):
    states = [State()]
    diagnostics = []
    for region in project.regions:
        next_states = []
        attempts = []
        for state in states:
            if region.name in locked:
                choices = _locked_choice(engine, project, seed, state, region, locked[region.name])
                stats = {"locked": True, "verified_candidates": len(choices)}
            else:
                choices, stats = _alternatives(engine, catalog, project, seed, state, region, pose_budget,
                                               extension_budget, beam_width + 1, anchor_limit)
                if not region.required:
                    choices.append(Choice(region.name, None, []))
            attempts.append(stats)
            next_states.extend(State((*state.choices, option)) for option in choices)
        next_states.sort(key=lambda state: -state.score)
        states = next_states[:beam_width]
        diagnostics.append({"region": region.name, "required": region.required, "attempts": attempts,
                            "retained_states": len(states)})
        if not states:
            break
    return states, diagnostics


def _final_evaluation(catalog, project, seed, states):
    evaluated = []
    for state in states:
        bricks = seed + state.bricks
        assembly = _mesh(catalog, bricks)
        regions = []
        for region, choice in zip(project.regions, state.choices):
            views = regional_fit(region.targets, assembly, region.tolerance)
            score = float(np.mean([view["score"] for view in views]))
            regions.append({"name": region.name, "required": region.required, "filled": choice.fit is not None,
                            "fit": score, "min_fit": region.final_min_fit, "views": views,
                            "local_fit": choice.fit.score if choice.fit is not None else None,
                            "local_views": choice.fit.views if choice.fit is not None else [],
                            "additions": choice.replay})
        accepted = all(row["filled"] and row["fit"] >= row["min_fit"] for row in regions if row["required"])
        score = float(np.mean([row["fit"] for row in regions])) - 0.003 * len(state.bricks)
        evaluated.append((accepted, score, state, assembly, regions))
    return sorted(evaluated, key=lambda item: (not item[0], -item[1]))


def _locked_regions(project, source, revise, signature):
    if source is None and not revise:
        return {}
    if source is None or not revise:
        raise ValueError("Pass both a prior build report and the region names to revise")
    previous = json.loads(source.read_text(encoding="utf-8"))
    if previous.get("status") != "built" or previous.get("scaffold_signature") != signature:
        raise ValueError("A local revision requires a successful build with identical scaffold poses and colors")
    old = {row["name"]: row for row in previous["regions"]}
    names = {region.name for region in project.regions}
    if names != set(old) or not set(revise) <= names:
        raise ValueError("A local revision needs the same named regions and valid names to revise")
    return {name: row for name, row in old.items() if name not in revise}


def compile_project(project_file: Path, output: Path, *, beam_width: int = 3, pose_budget: int = 60,
                    extension_budget: int = 160, anchor_limit: int = 2,
                    revise_from: Path | None = None, revise: list[str] | None = None) -> dict:
    if not 1 <= beam_width <= 16 or not 1 <= pose_budget <= MAX_CANDS or extension_budget < 1 or not 1 <= anchor_limit <= 16:
        raise ValueError("Use positive search budgets, with beam width and anchor limit up to 16")
    if not BM_BIN.is_file():
        raise ValueError(f"Build the native bm planner first. Expected binary at {BM_BIN}")
    project = read_project(project_file)
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    report = {"schema": "brickmotion.sculptor-project.v1", "project": str(project.source), "name": project.name,
              "budgets": {"beam_width": beam_width, "pose_budget_per_part": pose_budget,
                          "extension_pose_budget": extension_budget, "anchors_per_region": anchor_limit}}
    with closing(BrickGenNative(use_studio=True, with_metadata=True)) as engine:
        catalog = PartCatalog(engine=engine)
        seed, check = _start(engine, catalog, project)
        signature = sha256("\n".join(brick.ldraw_line() for brick in seed).encode()).hexdigest()
        locked = _locked_regions(project, revise_from, revise, signature)
        report.update({"scaffold_signature": signature, "locked_regions": list(locked),
                       "revised_regions": revise or []})
        states, diagnostics = _search(engine, catalog, project, seed, beam_width=beam_width,
                                      pose_budget=pose_budget, extension_budget=extension_budget, anchor_limit=anchor_limit,
                                      locked=locked)
        report.update({"scaffold": asdict(check), "search": diagnostics, "status": "no_solution_within_budget"})
        evaluated = _final_evaluation(catalog, project, seed, states)
        if evaluated:
            report["regions"] = evaluated[0][-1]
        for acceptable, score, state, assembly, regions in evaluated:
            if not acceptable:
                continue
            bricks = seed + state.bricks
            with TemporaryDirectory(dir=output, prefix=".sculptor-") as scratch:
                stage = Path(scratch)
                flat, mpd = write_ldraw(stage, project.name, seed, state.choices)
                verify_export(engine, flat, bricks)
                report["static_check"] = verify_export(engine, mpd, bricks)
                plan = plan_assembly(flat, stage)
                report["assembly_plan"] = plan
                if not plan["certified"]:
                    report["status"] = "assembly_plan_incomplete"
                    continue
                colors = np.concatenate([np.full(len(catalog.local_triangles(brick.part)), brick.color) for brick in bricks])
                whole = whole_views(project.mesh, assembly, tolerance=10)
                landmarks = landmark_depths(project.mesh, assembly, project.landmarks)
                preview(stage / "preview.png", project.mesh, assembly, colors)
                write_materials(stage, bricks)
                write_instructions(stage, project.name, plan["plan"], bricks)
                folder = output / f"build-{uuid4().hex[:12]}"
                shutil.copytree(stage, folder)
                report.update({"status": "built", "regions": regions, "global_score": score,
                               "whole_views": whole, "landmarks": landmarks,
                               "refinement_order": [row["name"] for row in sorted(regions, key=lambda row: row["fit"])],
                               "files": {name: str((folder / filename).relative_to(output)) for name, filename in (
                                   ("mpd", "bust.mpd"), ("ldr", "bust.ldr"), ("materials", "materials.csv"),
                                   ("instructions", "instructions.html"), ("plan", plan["plan"]), ("preview", "preview.png"),
                               )}})
                break
    _write_text(output / "report.json", json.dumps(report, indent=2, allow_nan=False) + "\n")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--beam-width", type=int, default=3)
    parser.add_argument("--pose-budget", type=int, default=60)
    parser.add_argument("--extension-budget", type=int, default=160)
    parser.add_argument("--anchor-limit", type=int, default=2)
    parser.add_argument("--revise-from", type=Path, help="Prior build report with the same scaffold and regions")
    parser.add_argument("--revise", nargs="+", help="Replan only these regions and recheck the complete assembly")
    args = parser.parse_args()
    try:
        report = compile_project(args.project, args.out, beam_width=args.beam_width, pose_budget=args.pose_budget,
                                 extension_budget=args.extension_budget, anchor_limit=args.anchor_limit,
                                 revise_from=args.revise_from, revise=args.revise)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        parser.error(str(exc))
    print(f"{report['status']}. Report at {(args.out / 'report.json').resolve()}")
    if report["status"] != "built":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
