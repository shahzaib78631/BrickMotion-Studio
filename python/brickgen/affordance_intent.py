"""Compile a localized planar surface request into statically checked LDraw poses."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from assembly_model.ldraw import matrix_from_type1
from booklet_mpd.solver.render import rasterize
from moc_architect.catalog import PartCatalog
from moc_architect.skeleton import PlacedBrick

from .native import MAX_CANDS, BrickGenNative, CheckResult
from .part_knowledge import part_id
from .part_search import VIEWS, view_axes


EPSILON = 1e-5
MAX_CELLS = 64_000


@dataclass(frozen=True)
class SurfaceTarget:
    view: str
    depth_ldu: float
    window_ldu: tuple[float, float, float, float]
    min_area_ldu2: float
    max_growth_ldu: tuple[float, float, float] | None = None
    depth_tolerance_ldu: float = 0.25
    cell_ldu: float = 1.0
    require_standing: bool = False

    def __post_init__(self) -> None:
        if self.view not in VIEWS:
            raise ValueError(f"Unknown view {self.view!r}. Choose from {', '.join(VIEWS)}.")
        values = (self.depth_ldu, self.min_area_ldu2, self.depth_tolerance_ldu, self.cell_ldu)
        if not np.isfinite(values).all() or self.min_area_ldu2 <= 0 or self.cell_ldu <= 0 or self.depth_tolerance_ldu < 0:
            raise ValueError("Depth must be finite, area and cell size positive, and tolerance nonnegative")
        if len(self.window_ldu) != 4 or not np.isfinite(self.window_ldu).all():
            raise ValueError("window_ldu requires four finite coordinates [u0, u1, v0, v1]")
        if self.max_growth_ldu is not None and (
            len(self.max_growth_ldu) != 3 or not np.isfinite(self.max_growth_ldu).all()
            or min(self.max_growth_ldu) < 0
        ):
            raise ValueError("max_growth_ldu requires three nonnegative finite limits [x, y, z]")
        if not isinstance(self.require_standing, bool):
            raise ValueError("require_standing must be a boolean")
        try:
            height, width = self.shape
        except OverflowError as exc:
            raise ValueError("The window and cell size produce too many samples") from exc
        if height * width > MAX_CELLS or min(height, width) < 1:
            raise ValueError(f"The window must contain between 1 and {MAX_CELLS} sample cells")

    @property
    def shape(self) -> tuple[int, int]:
        u0, u1, v0, v1 = self.window_ldu
        return (math.floor((v1 - v0) / self.cell_ldu + 1e-9),
                math.floor((u1 - u0) / self.cell_ldu + 1e-9))


def _largest_patch(mask: np.ndarray, depth: np.ndarray) -> int:
    remaining = set(zip(*mask.nonzero()))
    largest = 0
    while remaining:
        origin = remaining.pop()
        plane = depth[origin]
        pending = [origin]
        size = 0
        while pending:
            row, col = pending.pop()
            size += 1
            for neighbor in ((row - 1, col), (row + 1, col), (row, col - 1), (row, col + 1)):
                if neighbor in remaining and abs(depth[neighbor] - plane) <= EPSILON:
                    remaining.remove(neighbor)
                    pending.append(neighbor)
        largest = max(size, largest)
    return largest


class SurfaceProbe:
    """Sample added visible coplanar geometry from a fixed orthographic window."""

    def __init__(self, target: SurfaceTarget, context: np.ndarray):
        self.target = target
        self.axes = view_axes(target.view)
        u0, _, v0, _ = target.window_ldu
        self.origin = np.array([u0, v0]) + target.cell_ldu / 2
        self.bounds = np.stack((context.min(axis=(0, 1)), context.max(axis=(0, 1))))
        self.background, _ = self.render(context)

    def render(self, triangles: np.ndarray, *, candidate: bool = False) -> tuple[np.ndarray, np.ndarray]:
        projected = triangles @ self.axes.T
        depth = projected[:, :, 2]
        on_plane = np.all(np.abs(depth - self.target.depth_ldu) <= self.target.depth_tolerance_ldu + EPSILON, axis=1)
        planar = np.ptp(depth, axis=1) <= EPSILON
        if candidate and not (on_plane & planar).any():
            return rasterize(projected[:0], np.empty(0, dtype=np.int64), self.target.shape)
        projected[:, :, :2] = (projected[:, :, :2] - self.origin) / self.target.cell_ldu
        return rasterize(projected, (on_plane & planar).astype(np.int64), self.target.shape)

    def measure(self, triangles: np.ndarray) -> tuple[float, tuple[float, float, float]]:
        growth = self.growth(triangles)
        if not self.fits(growth):
            return 0.0, growth
        depth, labels = self.render(triangles, candidate=True)
        visible = (labels == 1) & (depth + EPSILON < self.background)
        return _largest_patch(visible, depth) * self.target.cell_ldu**2, growth

    def growth(self, triangles: np.ndarray) -> tuple[float, float, float]:
        return envelope_growth(self.bounds, triangles)

    def fits(self, growth: tuple[float, float, float]) -> bool:
        return self.target.max_growth_ldu is None or all(
            value <= limit + EPSILON for value, limit in zip(growth, self.target.max_growth_ldu)
        )


def envelope_growth(bounds: np.ndarray, triangles: np.ndarray) -> tuple[float, float, float]:
    lower = bounds[0] - triangles.min(axis=(0, 1))
    upper = triangles.max(axis=(0, 1)) - bounds[1]
    return tuple(float(value) for value in np.maximum(np.maximum(lower, upper), 0))


@dataclass(frozen=True)
class Candidate:
    brick: PlacedBrick
    host: int
    mates: int
    grip: float

    def evidence(self) -> dict:
        return {"part": self.brick.part, "color": self.brick.color, "pose": self.brick.matrix.tolist(),
                "host_index": self.host, "reported_mates": self.mates, "reported_grip": self.grip}


@dataclass(frozen=True)
class Proposal:
    candidate: Candidate
    area: float
    growth: tuple[float, float, float]

    def evidence(self, check: CheckResult) -> dict:
        return {
            **self.candidate.evidence(),
            "patch_area_ldu2": self.area, "growth_ldu": self.growth,
            "static_check": asdict(check), "insertion_path_checked": False,
        }


def _load_context(engine: BrickGenNative, host: str, context: Path | None) -> list[PlacedBrick]:
    if context is None:
        host = part_id(host)
        box, has_mesh, _ = engine.part_info(host)
        if not has_mesh:
            raise ValueError(f"No mesh for host {host}")
        pose = np.eye(4)
        pose[:3, 3] = (-0.5 * (box[0] + box[3]), -box[4], -0.5 * (box[2] + box[5]))
        return [PlacedBrick(host, 71, pose, "context")]
    model = engine.load_model(context)
    if not model.get("ok") or not model.get("pieces"):
        raise ValueError(f"No placed parts in {context}")
    return [PlacedBrick(part_id(row["part"]), int(row["color"]), np.array(row["matrix"]).reshape(4, 4), "context")
            for row in model["pieces"]]


@contextmanager
def _placed(engine: BrickGenNative, brick: PlacedBrick):
    expected_index = engine.size()
    if engine.add(brick.part, brick.color, brick.matrix) != expected_index:
        raise RuntimeError(f"Native placement failed for {brick.part}")
    try:
        yield
    finally:
        if not engine.pop():
            raise RuntimeError("Could not restore the assembly context")


def _passes(check: CheckResult, count: int, require_standing: bool) -> bool:
    return (check.pieces == count and check.overlaps == 0 and check.groups == 1
            and (not require_standing or check.stands))


def _prepare_seed(engine, catalog, host, context):
    seed = _load_context(engine, host, context)
    engine.reset()
    meshes = []
    for i, brick in enumerate(seed):
        brick.matrix[:] = matrix_from_type1(brick.ldraw_line().split())
        triangles = catalog.world_triangles(brick.part, brick.matrix)
        if not len(triangles) or engine.add(brick.part, brick.color, brick.matrix) != i:
            raise ValueError(f"Cannot load context part {brick.part}")
        meshes.append(triangles)
    check = engine.check()
    if not _passes(check, len(seed), require_standing=False):
        raise ValueError("Context must be a connected assembly with zero native overlaps")
    return seed, check, np.concatenate(meshes)


def _prepare(engine, catalog, target, host, context):
    seed, check, mesh = _prepare_seed(engine, catalog, host, context)
    return seed, check, SurfaceProbe(target, mesh)


def _available_parts(engine, catalog, pool):
    skipped = {}
    for part in pool:
        _, has_mesh, connectors = engine.part_info(part)
        if not has_mesh or not len(catalog.local_triangles(part)):
            skipped[part] = "missing_geometry"
        elif not connectors:
            skipped[part] = "missing_connector_metadata"
    return [part for part in pool if part not in skipped], skipped


def _candidates(engine, part, pose_budget, hosts=None, color=15):
    got = engine.candidates(part, hosts=hosts, max_out=pose_budget, filter_collisions=True)
    candidates = []
    for pose, host, mates, grip in zip(got["matrices"], got["hosts"], got["mates"], got["grips"]):
        brick = PlacedBrick(part, color, pose, "surface")
        # Measure and verify the transform that will be serialized to LDraw.
        brick.matrix = matrix_from_type1(brick.ldraw_line().split())
        candidates.append(Candidate(brick, int(host), int(mates), float(grip)))
    return candidates


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(text)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def _export(context: list[PlacedBrick], additions: list[PlacedBrick], directory: Path) -> Path:
    brick_lines = [brick.ldraw_line() for brick in context]
    for brick in additions:
        if len(additions) > 1:
            brick_lines.append("0 STEP")
        brick_lines.append(brick.ldraw_line())
    body = "\n".join(["0 BrickMotion surface experiment", *brick_lines]) + "\n"
    digest = sha256(body.encode()).hexdigest()[:16]
    path = directory / f"surface-{digest}.ldr"
    _write_text(path, body)
    return path


def compile_surface(target: SurfaceTarget, host: str, parts: list[str], out: Path, *,
                    context: Path | None = None, pose_budget: int = 128, limit: int = 3,
                    max_additions: int = 1, extension_budget: int = 128) -> dict:
    if not 1 <= pose_budget <= MAX_CANDS or limit < 1 or not parts:
        raise ValueError(f"Use a pose budget from 1 to {MAX_CANDS}, a positive result limit and a nonempty part pool")
    pool = sorted(set(map(part_id, parts)))
    if max_additions == 2:
        from .affordance_compose import compile_composition

        return compile_composition(target, host, pool, out.resolve(), context, pose_budget, limit, extension_budget)
    if max_additions != 1:
        raise ValueError("max_additions must be 1 or 2")
    proposals = []
    at_budget = []
    solutions = []
    baseline = None
    checks = {}
    out = out.resolve()
    with closing(BrickGenNative(use_studio=True)) as engine:
        catalog = PartCatalog(engine=engine)
        seed, context_check, probe = _prepare(engine, catalog, target, host, context)
        usable, skipped = _available_parts(engine, catalog, pool)
        for part in usable:
            candidates = _candidates(engine, part, pose_budget)
            if len(candidates) == pose_budget:
                at_budget.append(part)
            for candidate in candidates:
                brick = candidate.brick
                area, growth = probe.measure(catalog.world_triangles(part, brick.matrix))
                proposals.append(Proposal(candidate, area, growth))

        def checked(index: int) -> CheckResult:
            if index not in checks:
                with _placed(engine, proposals[index].candidate.brick):
                    checks[index] = engine.check()
            return checks[index]

        connector_order = sorted(range(len(proposals)), key=lambda i: (-proposals[i].candidate.mates, -proposals[i].candidate.grip))
        for i in connector_order:
            check = checked(i)
            if _passes(check, len(seed) + 1, target.require_standing):
                baseline = proposals[i].evidence(check)
                baseline["matches_target"] = proposals[i].area >= target.min_area_ldu2
                break

        geometry_hits = [i for i in connector_order if proposals[i].area >= target.min_area_ldu2]
        geometry_hits.sort(key=lambda i: (-proposals[i].area, sum(proposals[i].growth)))
        selected_parts = set()
        valid_poses = 0
        for i in geometry_hits:
            proposal = proposals[i]
            check = checked(i)
            if not _passes(check, len(seed) + 1, target.require_standing):
                continue
            valid_poses += 1
            brick = proposal.candidate.brick
            if brick.part in selected_parts or len(solutions) >= limit:
                continue
            model = _export(seed, [brick], out.parent / "models")
            solutions.append({**proposal.evidence(check), "model": str(model.relative_to(out.parent))})
            selected_parts.add(brick.part)

    report = {
        "schema": "brickmotion.surface-intent.v1",
        "target": asdict(target),
        "context": [{"part": brick.part, "color": brick.color, "pose": brick.matrix.tolist()} for brick in seed],
        "context_static_check": asdict(context_check),
        "search": {"parts": pool, "pose_budget_per_part": pose_budget, "parts_at_pose_budget": at_budget,
                   "skipped_parts": skipped, "result_limit": limit, "poses": len(proposals),
                   "geometry_hits": len(geometry_hits), "verified_poses": valid_poses},
        "connector_baseline": baseline,
        "status": "matched" if solutions else "no_match_within_budget",
        "solutions": solutions,
    }
    _write_text(out, json.dumps(report, indent=2, allow_nan=False) + "\n")
    return report
