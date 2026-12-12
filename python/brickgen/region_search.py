"""Rebuild a local, roughly planar LEGO feature, including its hidden mounts."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
import json
import math
from pathlib import Path
import subprocess
from time import monotonic

import numpy as np
from scipy.spatial import cKDTree

from forge.brick_sdk import DEFAULT_BM_BIN, ForgeClient

from .native import BrickGenNative
from .part_catalog import DEFAULT_CATALOG, LIBRARY
from .part_knowledge import DEFAULT_DB, UsageModel, part_id
from .part_search import LDrawLibrary, TargetView, VIEWS, mesh, rasterize, view_axes
from .technique_atlas import DEFAULT_ATLAS, TOPICS, TechniqueAtlas


@dataclass(frozen=True)
class Placement:
    part: str
    matrix: np.ndarray
    color: int

    @classmethod
    def from_piece(cls, piece: dict) -> Placement:
        return cls(part_id(piece["part"]), np.array(piece["matrix"]).reshape(4, 4), piece["color"])

    def ldraw(self) -> str:
        values = np.r_[self.matrix[:3, 3], self.matrix[:3, :3].ravel()]
        return f"1 {self.color} " + " ".join(f"{v:.9g}" for v in values) + f" {self.part}.dat"

    def triangles(self, library: LDrawLibrary) -> np.ndarray:
        return mesh(library, self.part) @ self.matrix[:3, :3].T + self.matrix[:3, 3]

    def pose_key(self) -> tuple:
        return self.part, tuple(np.rint(self.matrix[:3, 3] * 20)), tuple(np.rint(self.matrix[:3, :3].ravel() * 1000))


@dataclass(frozen=True)
class Mount:
    pieces: tuple[Placement, ...]
    host: int


@dataclass(frozen=True)
class Region:
    view: TargetView
    background: np.ndarray

    def render(self, triangles: np.ndarray) -> np.ndarray:
        projected = triangles @ self.view.axes.T
        projected[:, :, :2] = (projected[:, :, :2] - self.view.origin) / self.view.cell
        return rasterize(projected, np.zeros(len(projected), dtype=int), self.view.mask.shape)[0]

    def score(self, rendered: np.ndarray) -> float:
        visible = rendered + 0.2 < self.background
        wanted = self.view.mask
        common = visible & wanted
        if not common.any():
            return 0.0
        error = np.abs(rendered[common] - self.view.depth[common])
        return float(np.exp(-error / 2.5).sum() / (wanted | visible).sum())

    def window(self) -> tuple[np.ndarray, np.ndarray, float]:
        y, x = np.where(self.view.mask)
        uv = np.column_stack((x, y)) * self.view.cell + self.view.origin
        return uv.min(axis=0) - self.view.cell / 2, uv.max(axis=0) + self.view.cell / 2, float(
            np.median(self.view.depth[self.view.mask]))


def region_from_reference(library: LDrawLibrary, context: list[Placement], reference: list[Placement],
                          view: str, box: tuple[float, float, float, float], cell: float = 1.0) -> Region:
    """Produce a one-view depth target from rendered exterior pixels only."""
    u0, u1, v0, v1 = box
    axes = view_axes(view)
    origin = np.array([u0, v0]) + cell / 2
    empty = np.zeros((len(np.arange(v0, v1, cell)), len(np.arange(u0, u1, cell))), dtype=bool)
    template = Region(TargetView(view, axes, origin, cell, empty, None), empty)

    def render(pieces: list[Placement]) -> np.ndarray:
        # Discard pieces outside the analysis window before concatenating their triangles.
        batches = []
        for piece in pieces:
            triangles = piece.triangles(library)
            if not len(triangles):
                continue
            xy = triangles @ axes[:2].T
            if np.all(xy.min(axis=(0, 1)) <= [u1, v1]) and np.all(xy.max(axis=(0, 1)) >= [u0, v0]):
                batches.append(triangles)
        return template.render(np.concatenate(batches) if batches else np.empty((0, 3, 3)))

    background = render(context)
    depth = render(reference)
    mask = depth + 0.2 < background
    if not mask.any():
        raise ValueError("The reference has no new visible surface in the selected window")
    return Region(TargetView(view, axes, origin, cell, mask, depth), background)


class Catalogue:
    def __init__(self, path: Path, knowledge: UsageModel, technique: dict[str, int] | None = None):
        with np.load(path) as index:
            valid = (index["connectors"] > 0) & ~index["variants"]
            self.names = index["names"][valid]
            self.bounds = index["bounds"][valid]
            self.ports = index["connectors"][valid]
        self.dimensions = self.bounds[:, 3:] - self.bounds[:, :3]
        self.knowledge = knowledge
        self.technique = technique or {}
        self.technique_scale = max(self.technique.values(), default=1)

    def ranked(self, valid: np.ndarray, hosts: list[str], limit: int) -> list[str]:
        # Rank by model support rather than repeated uses within a single model.
        evidence = defaultdict(float)
        for host in dict.fromkeys(hosts):
            counts, total = self.knowledge.host_counts(host)
            for (part, _), count in counts.items():
                evidence[part] += count / max(total, 1)
        names = self.names[valid]

        def prior(part: str) -> float:
            return evidence[part] + 0.08 * math.sqrt(self.technique.get(part, 0) / self.technique_scale)

        return sorted(names.tolist(), key=lambda part: (-prior(part), -self.knowledge.base.get(part, 0), part))[:limit]

    def carriers(self, region: Region, hosts: list[str], color: int, limit: int) -> list[Placement]:
        lo, hi, face = region.window()
        width, height = hi - lo
        xy = np.sort(self.dimensions[:, [0, 2]], axis=1)
        size = np.sort([width, height])
        valid = ((self.ports >= 4) & (self.dimensions[:, 1] <= 16) &
                 (np.abs(xy[:, 1] - size[1]) <= 12) & (np.abs(xy[:, 0] - size[0]) <= 12))
        ids = self.ranked(valid, hosts, limit)
        answer = []
        index = dict(zip(self.names[valid], self.dimensions[valid]))
        u, v, depth = region.view.axes
        wide = width >= height
        center = np.round((lo + hi) / 4) * 2
        for part in ids:
            w, _, h = index[part]
            first_axis = u if (w >= h) == wide else v
            # Plate top faces the requested exterior. Both stud directions are tested.
            for axis in (first_axis, -first_axis):
                rotation = np.column_stack((axis, depth, np.cross(axis, depth)))
                for gap in (8, 4, 12, 10, 6):
                    pose = np.eye(4)
                    pose[:3, :3] = rotation
                    pose[:3, 3] = region.view.axes.T @ [*center, round(face / 2) * 2 + gap]
                    answer.append(Placement(part, pose, color))
        return answer


def load_world(engine: BrickGenNative, context: list[Placement]) -> None:
    engine.reset()
    for piece in context:
        engine.add(piece.part, piece.color, piece.matrix)


def infer_hosts(engine: BrickGenNative, region: Region, reach: float = 48) -> list[int]:
    lo, hi, face = region.window()
    sockets = engine.free_connectors()["connectors"]
    candidates = {}
    for socket in sockets:
        if not socket["in_main"]:
            continue
        u, v, z = region.view.axes @ socket["pos"]
        error = np.maximum(lo - [u, v], 0) + np.maximum([u, v] - hi, 0)
        if error.max() > 14 or not -2 <= z - face <= reach:
            continue
        piece = socket["piece"]
        candidates[piece] = min(candidates.get(piece, float("inf")), float(error.sum() + (z - face) / 8))
    return sorted(candidates, key=lambda piece: (candidates[piece], piece))


def enumerate_ground(engine: BrickGenNative, host_ids: list[int], parts: list[str],
                     region: Region, color: int) -> dict[tuple, Mount]:
    lo, hi, face = region.window()
    existing = {}
    for part in parts:
        poses = engine.candidates(part, host_ids, max_out=2048)
        boxes = poses["bboxes"]
        projected = ((boxes[:, :3] + boxes[:, 3:]) / 2) @ region.view.axes.T
        ok = ((projected[:, :2] >= lo - 14) & (projected[:, :2] <= hi + 14)).all(axis=1)
        ok &= (projected[:, 2] >= face + 1) & (projected[:, 2] < face + 48)
        for i in np.flatnonzero(ok):
            piece = Placement(part, poses["matrices"][i], color)
            existing[piece.pose_key()] = Mount((piece,), int(poses["hosts"][i]))
    return existing


def mount_options(engine: BrickGenNative, carrier: int, parts: list[str], ground: dict, color: int) -> list:
    matches = []
    for part in parts:
        poses = engine.candidates(part, [carrier], max_out=512)
        for pose in poses["matrices"]:
            piece = Placement(part, pose, color)
            mount = ground.get(piece.pose_key())
            if mount is not None:
                matches.append((piece, mount.host))
    return matches


def stud_ports(placement: Placement, forge: ForgeClient) -> list[tuple[np.ndarray, np.ndarray, str]]:
    """Native port frames for the broad phase. The assembly engine resolves exact mates."""
    rot, at = placement.matrix[:3, :3], placement.matrix[:3, 3]
    return [(rot @ c["at"] + at, rot @ c["axis"], c["gender"])
            for c in forge.part_info(placement.part)["connectors"]
            if c["kind"] == "cyl" and 5.5 <= c["radius"] <= 8.5]


def connect_mounts(engine: BrickGenNative, forge: ForgeClient, ground: list[Mount], outer: list[Placement],
                   checks: int = 900) -> tuple[list[Mount], dict]:
    """Join separately grounded and carrier-attached pieces at actual native mate poses."""
    inner_ports = [(at, axis, gender, i) for i, m in enumerate(ground)
                   for at, axis, gender in stud_ports(m.pieces[0], forge)]
    if not inner_ports:
        return [], {"interface_matches": 0, "native_checks": 0, "valid_chains": 0}
    tree = cKDTree([p[0] for p in inner_ports])
    proposals = {}
    outer_keys = [placement.pose_key() for placement in outer]
    for j, candidate in enumerate(outer):
        for at, axis, gender in stud_ports(candidate, forge):
            for port_id in tree.query_ball_point(at, r=8.1):
                other, normal, other_gender, i = inner_ports[port_id]
                if gender == other_gender or abs(axis @ normal) < 0.995:
                    continue
                delta = at - other
                cross = np.linalg.norm(np.cross(delta, normal))
                if cross > 0.12:
                    continue
                key = i, j
                proposals[key] = min(proposals.get(key, np.inf), abs(delta @ normal))

    # One native enumeration covers the full set of proposed outer poses for a part.
    groups = defaultdict(list)
    for (i, j), distance in proposals.items():
        groups[i, outer[j].part].append((distance, j))
    order = sorted(groups, key=lambda key: (min(p[0] for p in groups[key]), key))
    matches = []
    checked = 0
    for i, part in order[:checks]:
        mount = ground[i]
        inner = mount.pieces[0]
        if engine.hits(inner.part, inner.matrix):
            continue
        anchor = engine.add(inner.part, inner.color, inner.matrix)
        try:
            native = engine.candidates(part, [anchor], max_out=512)
            valid = {Placement(part, matrix, inner.color).pose_key() for matrix in native["matrices"]}
            checked += 1
            for _, j in groups[i, part]:
                if outer_keys[j] in valid:
                    matches.append(Mount((inner, outer[j]), mount.host))
        finally:
            engine.pop()
    return matches, {"interface_matches": len(proposals), "native_checks": checked, "valid_chains": len(matches)}


def carrier_end(engine: BrickGenNative, region: Region, carrier: int, parts: list[str], color: int,
                filter_collisions: bool = True) -> list[Placement]:
    lo, hi, face = region.window()
    found = []
    for part in parts:
        poses = engine.candidates(part, [carrier], max_out=256, filter_collisions=filter_collisions)
        boxes = poses["bboxes"]
        center = ((boxes[:, :3] + boxes[:, 3:]) / 2) @ region.view.axes.T
        keep = ((center[:, :2] >= lo - 12) & (center[:, :2] <= hi + 12)).all(axis=1)
        keep &= (center[:, 2] > face + 8) & (center[:, 2] < face + 45)
        found.extend(Placement(part, matrix, color) for matrix in poses["matrices"][keep])
    return found


def collision_witnesses(engine: BrickGenNative, context: list[Placement], probes: list[Placement],
                        limit: int = 72) -> list[dict]:
    if not probes:
        return []

    def bounds(placement):
        box, _, _ = engine.part_info(placement.part)
        rot, offset = placement.matrix[:3, :3], placement.matrix[:3, 3]
        center = rot @ ((box[:3] + box[3:]) / 2) + offset
        radius = np.abs(rot) @ ((box[3:] - box[:3]) / 2)
        return np.array([center - radius, center + radius])

    context_boxes = np.array([bounds(piece) for piece in context])
    pose_boxes = [(probe, bounds(probe)) for probe in probes]
    pose_boxes.sort(key=lambda pair: float((pair[1][1] - pair[1][0]).prod()))
    groups = Counter()
    tested = set()
    with closing(BrickGenNative(use_studio=False)) as scratch:
        for piece, box in pose_boxes:
            # Quarter-turn stud orientations and their compact envelopes isolate real mounting constraints.
            if not np.allclose(piece.matrix[:3, :3], np.rint(piece.matrix[:3, :3]), atol=0.01):
                continue
            key = piece.part, tuple(box.round(1).ravel())
            if key in tested:
                continue
            tested.add(key)
            nearby = ((context_boxes[:, 0] < box[1] + 0.1) & (box[0] < context_boxes[:, 1] + 0.1)).all(axis=1)
            blockers = []
            for i in np.flatnonzero(nearby):
                load_world(scratch, [context[i]])
                if scratch.hits(piece.part, piece.matrix):
                    blockers.append(int(i))
            if blockers:
                groups[tuple(blockers)] += 1
            if len(tested) >= limit:
                break
    return [{"indices": list(indices), "parts": [context[i].part for i in indices], "sampled_poses": count}
            for indices, count in sorted(groups.items(), key=lambda row: (len(row[0]), -row[1], row[0]))[:12]]


def release_candidates(interfaces: list[dict], limit: int = 3) -> list[list[int]]:
    evidence = Counter()
    for interface in interfaces:
        for group in interface.get("blocked_interfaces", []):
            evidence[frozenset(group["indices"])] += group["sampled_poses"]
    groups = [key for key in evidence if 0 < len(key) <= 4]
    choices = set(groups)
    for i, group in enumerate(groups):
        for other in groups[:i]:
            joined = group | other
            if group & other and len(joined) <= 4:
                choices.add(joined)

    def rank(choices):
        resolved = sum(count for indices, count in evidence.items() if indices <= choices)
        return -resolved / (1 + 0.25 * len(choices)), len(choices), sorted(choices)

    return [sorted(indices) for indices in sorted(choices, key=rank)[:limit]]


def mount_pairs(mounts: list[Mount], axis: np.ndarray, limit: int) -> list[tuple[Mount, Mount]]:
    # Keep different mount chemistries and spaces open for assembly alternatives.
    ordered = sorted(mounts, key=lambda m: float(m.pieces[-1].matrix[:3, 3] @ axis))
    pairs = []
    for i, a in enumerate(ordered):
        for b in ordered[:i]:
            span = float((a.pieces[-1].matrix[:3, 3] - b.pieces[-1].matrix[:3, 3]) @ axis)
            if span >= 12:
                pairs.append((len(a.pieces) + len(b.pieces), -span, a, b))
    pairs.sort(key=lambda pair: pair[:2])
    variants = defaultdict(int)
    chosen = []
    for _, _, a, b in pairs:
        key = tuple(p.part for p in a.pieces), tuple(p.part for p in b.pieces)
        if variants[key] >= 3:
            continue
        variants[key] += 1
        chosen.append((a, b))
        if len(chosen) == limit:
            break
    return chosen


def replay_pieces(engine: BrickGenNative, pieces: list[Placement]) -> bool:
    """Check simultaneous clearance. Leave successful placements staged for the caller."""
    start = engine.size()
    for piece in pieces:
        if engine.hits(piece.part, piece.matrix):
            while engine.size() > start:
                engine.pop()
            return False
        engine.add(piece.part, piece.color, piece.matrix)
    return True


def cover(engine: BrickGenNative, library: LDrawLibrary, region: Region, carrier: int,
          support: list[Placement], parts: list[str], color: int, max_pieces: int = 4) -> tuple[float, list[Placement]]:
    depth = region.render(np.concatenate([piece.triangles(library) for piece in support]))
    score = region.score(depth)
    options = []
    for part in parts:
        poses = engine.candidates(part, [carrier], max_out=128)
        for matrix in poses["matrices"]:
            item = Placement(part, matrix, color)
            layer = region.render(item.triangles(library))
            new_score = region.score(np.minimum(depth, layer))
            if new_score > score + 0.003:
                options.append((new_score, item, layer))
    options.sort(key=lambda item: -item[0])
    # Keep alternative endings for the same skin, with collision checks after each placement.
    beam = [(score, depth, [], frozenset())]
    root = engine.size()
    best = beam[0]
    for _ in range(max_pieces):
        branches = []
        seen = set()
        for current, rendered, active, keys in beam:
            for child in active:
                engine.add(child.part, child.color, child.matrix)
            for i, (_, piece, layer) in enumerate(options[:180]):
                key = keys | {i}
                if i in keys or key in seen:
                    continue
                combined = np.minimum(rendered, layer)
                fit = region.score(combined)
                if fit <= current + 0.003 or engine.hits(piece.part, piece.matrix):
                    continue
                seen.add(key)
                branches.append((fit, combined, [*active, piece], key))
            while engine.size() > root:
                engine.pop()
        if not branches:
            break
        beam = sorted(branches, key=lambda item: -item[0])[:5]
        if beam[0][0] > best[0]:
            best = beam[0]
    return best[0], best[2]


def solve(engine: BrickGenNative, library: LDrawLibrary, context: list[Placement], region: Region,
          catalogue: Catalogue, color: int, carrier_limit: int, support_limit: int, surface_limit: int,
          result_limit: int, minimum_fit: float = 0.85, forge: ForgeClient | None = None) -> tuple[list, dict]:
    load_world(engine, context)
    hosts = infer_hosts(engine, region)
    info = {"inferred_hosts": hosts, "carriers_checked": 0, "supported_carriers": 0,
            "carrier_collisions": 0, "mount_conflicts": 0, "interfaces": []}
    if not hosts:
        return [], info
    host_parts = [context[i].part for i in hosts]
    carriers = catalogue.carriers(region, host_parts, color, carrier_limit)
    lo, hi, _ = region.window()
    width, height = sorted(hi - lo)
    dims = np.sort(catalogue.dimensions, axis=1)
    eligible = (dims[:, 0] <= 12) & (dims[:, 1] <= width + 6) & (dims[:, 2] <= height + 4)
    candidates = catalogue.ranked((dims[:, 2] <= 68) & (catalogue.ports >= 2), host_parts, support_limit)
    ground = enumerate_ground(engine, hosts, candidates, region, color)
    info["reachable_support_poses"] = len(ground)
    results = []
    seen = set()
    surface_lists = {}
    diagnosed = set()
    for plate in carriers:
        if engine.hits(plate.part, plate.matrix):
            info["carrier_collisions"] += 1
            continue
        info["carriers_checked"] += 1
        carrier = engine.add(plate.part, color, plate.matrix)
        if plate.part not in surface_lists:
            surface_lists[plate.part] = catalogue.ranked(eligible, [plate.part], surface_limit)
        surfaces = surface_lists[plate.part]
        possible = [Mount((piece,), host) for piece, host in mount_options(engine, carrier, candidates, ground, color)]
        exterior_skin = []
        try:
            if forge is not None:
                exterior, exterior_skin = cover(engine, library, region, carrier, [plate], surfaces, color)
                if exterior < minimum_fit or not exterior_skin:
                    continue
                outer = carrier_end(engine, region, carrier, candidates, color)
                extra, metrics = connect_mounts(engine, forge, list(ground.values()), outer)
                interface = plate.part, tuple(np.rint(plate.matrix[:3, 3] * 20))
                if not outer and interface not in diagnosed:
                    diagnosed.add(interface)
                    probes = carrier_end(engine, region, carrier, candidates, color, filter_collisions=False)
                    metrics["blocked_interfaces"] = collision_witnesses(engine, context, probes)
                info["interfaces"].append({"carrier": plate.part, "position": plate.matrix[:3, 3].tolist(),
                                           "exterior_fit": exterior, "direct_mounts": len(possible),
                                           "carrier_end_poses": len(outer), **metrics})
                possible.extend(extra)
            distinct_pairs = 0
            for a, b in mount_pairs(possible, region.view.axes[0], 300 if forge is not None else 28):
                by_key = {p.pose_key(): p for p in (*a.pieces, *b.pieces)}
                key = (plate.pose_key(), frozenset(by_key))
                if key in seen:
                    continue
                seen.add(key)
                mounts = list(by_key.values())
                if not replay_pieces(engine, mounts):
                    info["mount_conflicts"] += 1
                    continue
                try:
                    if exterior_skin and replay_pieces(engine, exterior_skin):
                        skin = exterior_skin
                        fit = region.score(region.render(np.concatenate([
                            piece.triangles(library) for piece in [*mounts, plate, *skin]])))
                        for _ in skin:
                            engine.pop()
                    else:
                        fit, skin = cover(engine, library, region, carrier, [*mounts, plate], surfaces, color)
                    if skin:
                        distinct_pairs += 1
                        results.append((fit, [*mounts, plate, *skin], sorted({a.host, b.host})))
                        if distinct_pairs >= (4 if forge is not None else 2):
                            break
                finally:
                    for _ in mounts:
                        engine.pop()
            if distinct_pairs:
                info["supported_carriers"] += 1
        finally:
            engine.pop()
        if len(results) >= result_limit:
            break
    return sorted(results, key=lambda item: (-item[0], len(item[1])))[:result_limit], info


def write_model(path: Path, items: list[Placement]) -> None:
    path.write_text(f"0 {path.stem}\n" + "\n".join(piece.ldraw() for piece in items) + "\n")


def plan_model(model: Path, path: Path, order: str) -> dict:
    try:
        run = subprocess.run([str(DEFAULT_BM_BIN), "plan", str(model), "--out", str(path), "--order", order,
                              "--no-studio", "--threads", "2"], capture_output=True, text=True, timeout=45)
    except subprocess.TimeoutExpired:
        path.with_suffix(".log").write_text("Native planning exceeded 45 seconds.\n")
        return {}
    path.with_suffix(".log").write_text(run.stdout + run.stderr)
    return json.loads(path.read_text()) if run.returncode == 0 else {}


def generated_moves(plan: dict, start: int, count: int) -> dict:
    # The flat export has one LDraw step with rows 0 through (start + count - 1).
    requested = {f"0:{i}" for i in range(start, start + count)}
    covered = set()
    failures = []
    for move in plan.get("moves", []):
        new_pieces = requested.intersection(move["pieces"])
        if new_pieces and move["certified"]:
            covered.update(new_pieces)
        elif new_pieces:
            failures.append({"pieces": sorted(new_pieces), "parts": move["parts"], "flag": move["flag"]})
    return {"parts_certified": len(covered), "parts_requested": count, "failures": failures,
            "certificate": plan.get("certificate", {}),
            "complete": plan.get("complete", False) and covered == requested and not failures}


def visible_release(library: LDrawLibrary, context: list[Placement], released: list[Placement],
                    replacements: list[Placement], cell: float = 2.0) -> dict[str, int]:
    """Compare the edited model with and without the released parts in five exterior views."""
    def scene(parts):
        triangles = [piece.triangles(library) for piece in parts]
        return (np.concatenate(triangles), np.concatenate([
            np.full(len(batch), piece.color, dtype=np.int32) for piece, batch in zip(parts, triangles)]))

    base, base_colors = scene(context + replacements)
    omitted, omitted_colors = scene(released)
    results = {}
    for name in VIEWS:
        axes = view_axes(name)
        points = base @ axes.T
        omitted_points = omitted @ axes.T
        bounds = np.concatenate((points[:, :, :2].reshape(-1, 2), omitted_points[:, :, :2].reshape(-1, 2)))
        lower = np.floor(bounds.min(axis=0) / cell) * cell
        size = np.ceil((bounds.max(axis=0) - lower) / cell).astype(int) + 1
        if math.prod(size) > 1_000_000:
            raise ValueError("Exterior audit exceeds one million pixels")
        points[:, :, :2] = (points[:, :, :2] - lower) / cell
        omitted_points[:, :, :2] = (omitted_points[:, :, :2] - lower) / cell
        shape = (size[1], size[0])
        base_depth, base_color = rasterize(points, base_colors, shape)
        cut_depth, cut_color = rasterize(omitted_points, omitted_colors, shape)
        nearer = cut_depth < base_depth - 0.35
        tied = np.isfinite(cut_depth) & np.isfinite(base_depth)
        tied[tied] = np.abs(cut_depth[tied] - base_depth[tied]) <= 0.35
        results[name] = int((nearer | (tied & (cut_color != base_color))).sum())
    return results


def verify(engine: BrickGenNative, output: Path, context: list[Placement], items: list[Placement],
           anchors: list[int], baseline: dict) -> dict:
    local = output / "local-module.ldr"
    reconstructed = output / "reconstruction.ldr"
    write_model(local, [context[i] for i in anchors] + items)
    write_model(reconstructed, context + items)
    sub = engine.load_model(local, check_overlaps=True)
    full = engine.load_model(reconstructed, check_overlaps=True, check_stability=True)
    local_order = None
    local_plans = {}
    for order in ("reverse", "forward"):
        path = output / ("local-plan.json" if order == "reverse" else "local-forward.json")
        plan_data = plan_model(local, path, order)
        certificate = plan_data.get("certificate", {})
        local_plans[order] = certificate
        if (plan_data.get("complete", False) and certificate.get("moves", 0) > 0
                and certificate.get("moves") == certificate.get("certified")
                and not any(certificate.get(k) for k in ("flagged", "unjoined", "crossings", "offAxis", "floating"))):
            local_order = order
            break
    in_context = {}
    for order in ("reverse", "forward"):
        if order == "forward" and in_context["reverse"]["complete"]:
            break
        full_plan = plan_model(reconstructed, output / f"full-{order}.json", order)
        in_context[order] = generated_moves(full_plan, len(context), len(items))
    local_ok = sub.get("groups") == 1 and sub.get("overlaps") == 0 and local_order is not None
    stable = not baseline.get("stands", False) or (full.get("stands", False) and
                                                   full.get("tipping", 0) <= baseline.get("tipping", 0))
    return {"local_groups": sub.get("groups"), "local_overlaps": sub.get("overlaps"),
            "full_overlaps": full.get("overlaps"), "full_groups": full.get("groups"),
            "full_stands": full.get("stands"), "local_order": local_order,
            "local_certificate": certificate, "local_plans": local_plans, "local_complete": local_ok,
            "in_context": in_context,
            "accepted": (local_ok and any(check["complete"] for check in in_context.values()) and
                         stable and full.get("ok", False) and full["overlaps"] <= baseline["overlaps"] and
                         full["groups"] <= baseline["groups"])}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--context", type=Path, help="LDraw or Studio context with the target feature absent")
    source.add_argument("--reference", type=Path, help="held-out model for a masked reconstruction test")
    parser.add_argument("--target", type=Path, help="one view in part-search JSON format, with depth")
    parser.add_argument("--mask", type=int, nargs="+", help="piece indices masked from --reference")
    repair = parser.add_mutually_exclusive_group()
    repair.add_argument("--release", type=int, nargs="+", default=[],
                        help="allow specific neighboring pieces to be removed, only if the exterior checks pass")
    repair.add_argument("--repair-hidden", action="store_true",
                        help="try releasing blockers identified by the native mate search")
    parser.add_argument("--view", default="left", choices=VIEWS)
    parser.add_argument("--window", type=float, nargs=4, metavar=("U0", "U1", "V0", "V1"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--color", type=int, required=True)
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    parser.add_argument("--knowledge", type=Path, default=DEFAULT_DB)
    parser.add_argument("--technique", choices=TOPICS, help="prioritize parts observed in learned assemblies of this kind")
    parser.add_argument("--technique-atlas", type=Path, default=DEFAULT_ATLAS)
    parser.add_argument("--carriers", type=int, default=8)
    parser.add_argument("--supports", type=int, default=120)
    parser.add_argument("--surfaces", type=int, default=120)
    parser.add_argument("--results", type=int, default=5)
    parser.add_argument("--minimum-fit", type=float, default=0.85)
    parser.add_argument("--direct-only", action="store_true", help="skip retry with two-piece supports")
    args = parser.parse_args()
    if (args.reference and (not args.mask or not args.window)) or (args.context and not args.target):
        parser.error("use --reference with --mask and --window, or --context with --target")
    if min(args.carriers, args.supports, args.surfaces, args.results) < 1:
        parser.error("search budgets must be positive")
    if not 0 < args.minimum_fit <= 1:
        parser.error("minimum fit must be greater than zero and at most one")
    if args.repair_hidden and args.direct_only:
        parser.error("hidden repair needs the two-piece support search")
    started = monotonic()
    library = LDrawLibrary(str(LIBRARY))
    with closing(BrickGenNative(use_studio=False)) as engine, closing(UsageModel(args.knowledge, "cars")) as usage:
        model = engine.load_model(args.reference or args.context, check_overlaps=True)
        if not model.get("ok"):
            parser.error(model.get("error", "cannot load model"))
        source_pieces = list(map(Placement.from_piece, model["pieces"]))
        mask = set(args.mask or ())
        release = set(args.release)
        if mask & release or any(i < 0 or i >= len(source_pieces) for i in mask | release):
            parser.error("masked and released indices must be disjoint and in range")
        locked_context = [piece for i, piece in enumerate(source_pieces) if i not in mask]
        context = [piece for i, piece in enumerate(source_pieces) if i not in mask | release]
        if not context:
            parser.error("region search needs a retained assembly to attach to")
        if args.reference:
            u0, u1, v0, v1 = args.window
            if (not np.isfinite(args.window).all() or u0 >= u1 or v0 >= v1
                    or np.ceil(u1 - u0) * np.ceil(v1 - v0) > 64_000):
                parser.error("window must have positive finite dimensions and at most 64000 cells")
            locked_region = region_from_reference(library, locked_context, source_pieces, args.view, args.window)
            target = locked_region.view
        else:
            target = TargetView.from_json(json.loads(args.target.read_text()))
            if target.depth is None:
                parser.error("region target requires surface depth")
        bg = Region(target, np.full(target.mask.shape, np.inf))
        triangles = np.concatenate([part.triangles(library) for part in context])
        region = Region(target, bg.render(triangles))
        args.out.mkdir(parents=True, exist_ok=True)
        context_file = args.out / "context.ldr"
        write_model(context_file, context)
        baseline_file = args.out / "locked-context.ldr" if release else context_file
        if release:
            write_model(baseline_file, locked_context)
        baseline = engine.load_model(baseline_file, check_overlaps=True, check_stability=True)
        if not baseline.get("ok"):
            parser.error(baseline.get("error", "cannot reload exported context"))
        target = region.view
        (args.out / "target.json").write_text(json.dumps({"view": target.name, "origin": target.origin.tolist(),
            "cell": target.cell, "mask": ["".join("#" if pixel else "." for pixel in row) for row in target.mask],
            "depth": np.where(target.mask, target.depth, 0).tolist()}, indent=2) + "\n")
        prior = None
        if args.technique:
            with closing(TechniqueAtlas(args.technique_atlas)) as atlas:
                prior = atlas.vocabulary(args.technique)
        catalogue = Catalogue(args.catalog, usage, prior)
        reported = []

        def region_for(pieces: list[Placement]) -> Region:
            triangles = np.concatenate([part.triangles(library) for part in pieces])
            return Region(target, bg.render(triangles))

        def record(results: list, stage: str, pieces_in_context: list[Placement], removed: list[int]) -> None:
            for score, pieces, anchors in results:
                rank = len(reported) + 1
                folder = args.out / f"candidate-{rank}"
                folder.mkdir(exist_ok=True)
                checks = verify(engine, folder, pieces_in_context, pieces, anchors, baseline)
                checks["passes_assembly"] = checks["accepted"]
                visibility = visible_release(library, pieces_in_context, [source_pieces[i] for i in removed], pieces) if removed else {}
                checks["released_surface_pixels"] = visibility
                checks["accepted"] = checks["passes_assembly"] and score >= args.minimum_fit
                checks["accepted"] = checks["accepted"] and not any(visibility.values())
                reported.append({"rank": rank, "stage": stage, "score": score, "new_parts": [p.part for p in pieces],
                                 "anchors": [pieces_in_context[i].part for i in anchors],
                                 "released": [{"index": i, "part": source_pieces[i].part} for i in removed], **checks})

        def run_search(forge=None, parts=context, target_region=region):
            return solve(engine, library, parts, target_region, catalogue, args.color, args.carriers,
                         args.supports, args.surfaces, args.results, args.minimum_fit, forge)

        results, info = run_search()
        record(results, "direct", context, sorted(release))
        extended = None
        repair_attempts = []
        if not args.direct_only and not any(c["accepted"] for c in reported):
            with ForgeClient() as forge:
                results, extended = run_search(forge)
                record(results, "two-piece", context, sorted(release))
                if args.repair_hidden and not any(c["accepted"] for c in reported):
                    source_indices = [i for i in range(len(source_pieces)) if i not in mask]
                    for blocked in release_candidates(extended["interfaces"]):
                        removed = [source_indices[i] for i in blocked]
                        retained = [piece for i, piece in enumerate(context) if i not in blocked]
                        if not retained:
                            continue
                        results, observations = run_search(forge, retained, region_for(retained))
                        repair_attempts.append({"released": removed, **observations})
                        record(results, "hidden-repair", retained, removed)
                        if any(c["accepted"] for c in reported):
                            break
        result = {"masked_pieces": len(mask), "target_pixels": int(target.mask.sum()),
                  "released": [{"index": i, "part": source_pieces[i].part} for i in sorted(release)],
                  "source_overlaps": model["overlaps"], "context_overlaps": baseline["overlaps"], **info,
                  "minimum_fit": args.minimum_fit, "technique": args.technique, "two_piece_search": extended,
                  "hidden_repair": repair_attempts,
                  "selected_rank": next((c["rank"] for c in reported if c["accepted"]), None), "candidates": reported,
                  "seconds": round(monotonic() - started, 2)}
        (args.out / "report.json").write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
