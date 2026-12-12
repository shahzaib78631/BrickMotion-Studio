"""Roll out learned construction actions through BrickMotion's native snap solver."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import numpy as np

from brickgen.geometry import ROT24, ROT24_FLAT, nearest_rot24
from brickgen.native import BrickGenNative, CheckResult
from brickgen.region_search import Placement, write_model

PART_STEM = re.compile(r"[a-zA-Z0-9_-]+\Z")
OFFSET_SCALE = 2
OFFSET_CENTER = 41
LAG_OVERFLOW = 64
GROUND_TOLERANCE = 0.2


@dataclass(frozen=True)
class Placed:
    part: str
    color: int
    parent: int
    matrix: np.ndarray


@dataclass(frozen=True)
class Proposal:
    part: str
    color: int
    log_probability: float
    lag_logp: np.ndarray
    rotation_logp: np.ndarray
    offset_logp: np.ndarray


Predictor = Callable[[Sequence[Placed], np.random.Generator], tuple[list[Proposal], float]]


@dataclass
class Rollout:
    pieces: tuple[Placed, ...]
    termination: str
    proposed_pairs: int
    native_poses: int
    unsupported_candidates: int
    backtracks: int
    seed: int


@dataclass
class _SearchStats:
    proposed_pairs: int = 0
    native_poses: int = 0
    unsupported_candidates: int = 0
    backtracks: int = 0


@dataclass
class _Choices:
    items: list[Placed]
    cursor: int = 0

    def next(self) -> Placed | None:
        if self.cursor == len(self.items):
            return None
        self.cursor += 1
        return self.items[self.cursor - 1]


def _passes(check: CheckResult, count: int) -> bool:
    return (check.certified and check.pieces == count and check.largest_group == count
            and check.tipping == 0 and check.unsupported == 0)


def _valid_proposal(engine: BrickGenNative, proposal: Proposal) -> bool:
    if (not PART_STEM.fullmatch(proposal.part) or not 0 <= proposal.color <= 0x7FFFFFFF
            or not np.isfinite(proposal.log_probability)):
        return False
    bbox, mesh, connectors = engine.part_info(proposal.part)
    return bool(mesh and connectors > 0 and np.isfinite(bbox).all())


def _ranked_pairs(history: list[Placed], proposals: list[Proposal], pair_budget: int):
    count = len(history)
    # Several older pieces share the overflow token. Sample evenly across that
    # interval so a late phase can still attach to early structural members.
    end = count - LAG_OVERFLOW + 1
    old = np.linspace(0, end - 1, min(end, 8), dtype=int) if end > 0 else np.empty(0, dtype=int)
    hosts = np.concatenate((np.arange(max(0, end), count), old))
    lags = np.minimum(count - hosts, LAG_OVERFLOW)
    rankings = []
    for index, proposal in enumerate(proposals):
        logp = proposal.lag_logp[lags] + proposal.log_probability
        rankings.extend((float(value), index, int(host)) for value, host in zip(logp, hosts)
                        if np.isfinite(value))
    # Fetch a physical candidate set once per part and host even if several
    # colors share that set. Their model probabilities remain independent.
    groups = {}
    for score, index, host in sorted(rankings, key=lambda item: -item[0]):
        proposal = proposals[index]
        key = (proposal.part, host)
        if key not in groups:
            if len(groups) == pair_budget:
                continue
            groups[key] = []
        groups[key].append((score, proposal))
    return groups


def _roots(engine: BrickGenNative, proposals: list[Proposal]) -> list[tuple[float, Placed]]:
    roots = []
    for proposal in proposals:
        bbox = engine.part_info(proposal.part)[0].reshape(2, 3)
        for orient in np.argsort(-proposal.rotation_logp, kind="stable")[:4]:
            score = float(proposal.log_probability + proposal.rotation_logp[orient])
            if not np.isfinite(score):
                continue
            rotation = ROT24[orient]
            # Transform the bounding box extrema and ground the physical bottom.
            floor = np.sum(np.maximum(bbox[0] * rotation[1], bbox[1] * rotation[1]))
            pose = np.eye(4)
            pose[:3, :3], pose[1, 3] = rotation, -floor
            roots.append((score, Placed(proposal.part, proposal.color, -1, pose)))
    return roots


def _attachments(engine: BrickGenNative, history: list[Placed], proposals: list[Proposal],
                 pair_budget: int, pose_budget: int, stats: _SearchStats):
    ranked = []
    for (part, host), group in _ranked_pairs(history, proposals, pair_budget).items():
        stats.proposed_pairs += 1
        candidates = engine.candidates(part, [host], max_out=pose_budget, filter_collisions=True)
        # The first physical piece establishes the ground plane. Keep native
        # poses whose lowest point remains on or above that plane.
        valid = (candidates["bboxes"][:, 4] <= GROUND_TOLERANCE) & (candidates["mates"] > 0)
        poses = candidates["matrices"][valid]
        stats.native_poses += len(poses)
        if not len(poses):
            continue
        rotation = nearest_rot24(poses[:, :3, :3])
        flat = poses[:, :3, :3].reshape(-1, 9)
        # Disfavor off-axis positions whose quantized rotation has the same
        # token as a closer quarter-turn candidate.
        error = np.square(flat - ROT24_FLAT[rotation]).sum(axis=1)
        delta = poses[:, :3, 3] - history[host].matrix[:3, 3]
        offsets = np.clip(np.rint(delta / OFFSET_SCALE), -OFFSET_CENTER, OFFSET_CENTER)
        offsets = offsets.astype(np.int64).T + OFFSET_CENTER
        for score, proposal in group:
            logp = score + proposal.rotation_logp[rotation]
            logp += proposal.offset_logp[np.arange(3)[:, None], offsets].sum(axis=0)
            logp -= error
            for index in np.argsort(-logp, kind="stable")[:4]:
                if np.isfinite(logp[index]):
                    ranked.append((float(logp[index]), Placed(part, proposal.color, host, poses[index])))
    return ranked


def _choices(engine: BrickGenNative, history: list[Placed], proposals: list[Proposal],
             pair_budget: int, pose_budget: int, stats: _SearchStats) -> _Choices:
    present = [proposal for proposal in proposals if _valid_proposal(engine, proposal)]
    ranked = (_attachments(engine, history, present, pair_budget, pose_budget, stats)
              if history else _roots(engine, present))
    choices = []
    seen = set()
    for _, piece in sorted(ranked, key=lambda item: -item[0]):
        identity = (piece.part, piece.color, np.round(piece.matrix, 5).tobytes())
        if identity not in seen:
            choices.append(piece)
            seen.add(identity)
    return _Choices(choices)


def rollout(predict: Predictor, *, seed: int = 31, min_parts: int = 18, max_parts: int = 48,
            pair_budget: int = 16, pose_budget: int = 128, max_backtracks: int = 16) -> Rollout:
    """Generate from an empty world. Every committed prefix passes static verification."""
    if not 2 <= min_parts <= max_parts:
        raise ValueError("Part bounds must satisfy 2 <= min_parts <= max_parts.")
    if pair_budget < 1 or not 1 <= pose_budget <= 8192 or max_backtracks < 0:
        raise ValueError("Use positive candidate budgets and a nonnegative backtrack budget.")
    rng = np.random.default_rng(seed)
    stats = _SearchStats()
    history: list[Placed] = []
    stack: list[_Choices] = []
    best: tuple[Placed, ...] = ()
    termination = "proposal_exhausted"

    with closing(BrickGenNative(use_studio=False)) as engine:
        while True:
            if len(history) == max_parts:
                termination = "part_limit"
                break
            if len(stack) == len(history):
                proposals, stop = predict(tuple(history), rng)
                if len(history) >= min_parts and rng.random() < stop:
                    termination = "learned_stop"
                    best = tuple(history)
                    break
                stack.append(_choices(engine, history, proposals, pair_budget, pose_budget, stats))

            piece = stack[-1].next()
            if piece is None:
                if not history or stats.backtracks == max_backtracks:
                    break
                stack.pop()
                history.pop()
                engine.pop()
                stats.backtracks += 1
                continue

            if engine.add(piece.part, piece.color, piece.matrix) != len(history):
                raise RuntimeError("The native world did not append the proposed piece.")
            if not _passes(engine.check(), len(history) + 1):
                engine.pop()
                stats.unsupported_candidates += 1
                continue
            history.append(piece)
            if len(history) > len(best):
                best = tuple(history)

    return Rollout(best, termination, stats.proposed_pairs, stats.native_poses,
                   stats.unsupported_candidates, stats.backtracks, seed)


def export_checked(result: Rollout, output: Path, *, budget: float = 15,
                   plan_out: Path | None = None) -> dict:
    """Reimport an LDraw candidate, publish only if its entire assembly certifies."""
    from .evaluation import audit

    if not result.pieces:
        return {"accepted": False, "pieces": 0, "reason": "no connected placements"}
    if output.exists() or (plan_out is not None and plan_out.exists()):
        raise FileExistsError("The LDraw or plan output already exists.")
    if plan_out is not None and output.resolve() == plan_out.resolve():
        raise ValueError("The LDraw model and assembly plan require different output paths.")
    with TemporaryDirectory(prefix="brickstudio-world-") as folder:
        candidate = Path(folder) / "moc.ldr"
        plan = candidate.with_suffix(".json") if plan_out is not None else None
        write_model(candidate, [Placement(item.part, item.matrix, item.color) for item in result.pieces])
        report = audit(candidate, budget, plan_out=plan)
        if report["accepted"]:
            output.parent.mkdir(parents=True, exist_ok=True)
            if plan_out is not None and plan is not None:
                plan_out.parent.mkdir(parents=True, exist_ok=True)
                with plan_out.open("xb") as handle:
                    handle.write(plan.read_bytes())
            with output.open("xb") as handle:
                handle.write(candidate.read_bytes())
        return report
