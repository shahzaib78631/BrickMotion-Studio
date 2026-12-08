"""Compose learned LEGO assemblies around real anchor parts and certify the result."""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np

from .native import BrickGenNative
from .part_catalog import LIBRARY
from .part_knowledge import DEFAULT_DB, UsageModel
from .part_search import LDrawLibrary, TargetView, rasterize, score_surface
from .region_search import Placement, load_world, plan_model, replay_pieces, write_model
from .technique_atlas import DEFAULT_ATLAS, TOPICS, TechniqueAtlas


def matrix(rows: list) -> np.ndarray:
    return np.vstack((rows, [0, 0, 0, 1]))


@dataclass
class Candidate:
    pieces: list[Placement]
    decisions: list[dict]
    score: float = 0.0


def graft(example: dict, anchor: list, host: Placement, color: int | None = None) -> list[Placement]:
    if anchor[0] != host.part:
        raise ValueError("The learned boundary part must match the host")
    frame = host.matrix @ np.linalg.inv(matrix(anchor[2]))
    return [Placement(part, frame @ matrix(rows), original if color is None else color)
            for part, original, rows in example["pieces"]]


def start_hosts(anchor: list, dims: np.ndarray, center: np.ndarray | None, rotate: bool) -> list:
    placed = []
    for steps in range(4 if rotate else 1):
        angle = steps * np.pi / 2
        cos, sin = round(np.cos(angle)), round(np.sin(angle))
        turn = np.array([[cos, 0, sin], [0, 1, 0], [-sin, 0, cos]])
        transformed = turn @ dims
        origin = -np.minimum(transformed, 0)
        if center is not None:
            origin += center - np.abs(transformed) / 2
        frame = np.eye(4)
        frame[:3, :3], frame[:3, 3] = turn, origin
        placed.append((0, Placement(anchor[0], frame @ matrix(anchor[2]), anchor[1])))
    return placed


def slope_profile(view: TargetView) -> tuple[np.ndarray, np.ndarray] | None:
    if view.depth is None or min(view.mask.shape) < 3:
        return None
    depth = np.where(view.mask, view.depth, 0)
    rise_u = (depth[1:-1, 2:] - depth[1:-1, :-2]) / (2 * view.cell)
    rise_v = (depth[2:, 1:-1] - depth[:-2, 1:-1]) / (2 * view.cell)
    core = (view.mask[1:-1, 1:-1] & view.mask[1:-1, 2:] & view.mask[1:-1, :-2] &
            view.mask[2:, 1:-1] & view.mask[:-2, 1:-1])
    sloped = core & (np.hypot(rise_u, rise_v) > 0.12)
    if not sloped.any():
        return None
    directions = np.stack((-rise_u, -rise_v, np.ones_like(rise_u)), axis=-1)
    directions /= np.linalg.norm(directions, axis=-1, keepdims=True)
    return sloped, directions


def sloped_finish(triangles: np.ndarray, view: TargetView, profile: tuple[np.ndarray, np.ndarray]) -> float:
    sloped, directions = profile
    projected = triangles @ view.axes.T
    normals = np.cross(projected[:, 1] - projected[:, 0], projected[:, 2] - projected[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
    projected[:, :, :2] = (projected[:, :, :2] - view.origin) / view.cell
    _, indices = rasterize(projected, np.arange(len(projected), dtype=np.int64), view.mask.shape)
    visible = indices[1:-1, 1:-1][sloped]
    found = visible >= 0
    # A shallow step can match silhouette and depth while every visible face has the wrong normal.
    similarity = np.abs((directions[sloped][found] * normals[visible[found]]).sum(axis=1))
    return float(np.count_nonzero(similarity >= np.cos(np.deg2rad(20))) / len(visible))


def place_stage(engine: BrickGenNative, library: LDrawLibrary, atlas: TechniqueAtlas, state: Candidate,
                spec: dict, budget: int, keep: int) -> list[Candidate]:
    size = np.asarray(spec["size"], dtype=float)
    center = np.asarray(spec["center"], dtype=float) if "center" in spec else None
    if size.shape != (3,) or not np.isfinite(size).all() or (size <= 0).any():
        raise ValueError("Technique size needs three positive finite LDraw dimensions")
    if center is not None and (center.shape != (3,) or not np.isfinite(center).all()):
        raise ValueError("Technique center needs three finite LDraw coordinates")
    targets = [TargetView.from_json(view) for view in spec.get("views", [])]
    slope_goals = [(view, profile) for view in targets if (profile := slope_profile(view)) is not None]
    hosts = defaultdict(list)
    for i, piece in enumerate(state.pieces):
        if center is None or np.linalg.norm(piece.matrix[:3, 3] - center) <= np.linalg.norm(size) + 32:
            hosts[piece.part].append((i, piece))
    if state.pieces and not hosts:
        return []
    used_models = {entry["model"] for entry in state.decisions}
    candidates = []
    for entry in atlas.examples(spec["topic"], tuple(size), limit=budget, hosts=tuple(hosts)):
        if entry["model"] in used_models:
            continue
        dims = np.array([entry[k] for k in ("width", "height", "depth")])
        # Preserve scale. A learned assembly may be rotated at an anchor but never stretched.
        if (np.sort(dims) > np.sort(size) * 1.5 + 12).any():
            continue
        for anchor in entry["anchors"]:
            available = hosts.get(anchor[0], [])
            if not state.pieces:
                available = start_hosts(anchor, dims, center, rotate=bool(targets))
            for index, host in available[:12]:
                additions = graft(entry, anchor, host, spec.get("color"))
                positions = np.array([piece.matrix[:3, 3] for piece in additions])
                error = (np.abs(np.sort(dims) - np.sort(size)) / np.maximum(np.sort(size), 20)).mean()
                if center is not None:
                    distance = np.linalg.norm(positions.mean(axis=0) - center)
                    if distance > np.linalg.norm(size):
                        continue
                    error += distance / max(np.linalg.norm(size), 20)
                candidates.append((float(error), entry, index, host, additions))
    candidates.sort(key=lambda row: (row[0], row[1]["id"], row[2]))
    # Rasterize only plausible geometric fits. Techniques are ranked against actual LDraw surfaces.
    ranked = []
    for error, entry, index, host, additions in candidates[:max(500 if targets else 120, keep * 40)]:
        if any(not engine.part_info(piece.part)[1] for piece in additions):
            continue
        fidelity = None
        finish = None
        if targets:
            triangles = np.concatenate([part.triangles(library) for part in additions])
            if not len(triangles):
                continue
            fidelity = float(np.mean([score_surface(triangles, view) for view in targets]))
            if fidelity < spec.get("minimum_fit", 0.45):
                continue
            error += 2 * (1 - fidelity)
            if slope_goals:
                finish = float(np.mean([sloped_finish(triangles, view, profile) for view, profile in slope_goals]))
                if finish < spec.get("minimum_sloped_surface", 0.0):
                    continue
                error += 1.8 * (1 - finish)
        ranked.append((error, entry, index, host, additions, fidelity, finish))
    ranked.sort(key=lambda row: row[0])
    results = []
    seen = set()
    for error, entry, index, host, additions, fidelity, finish in ranked:
        key = frozenset(piece.pose_key() for piece in additions)
        if key in seen:
            continue
        seen.add(key)
        context = state.pieces or [host]
        load_world(engine, context)
        if not replay_pieces(engine, additions):
            continue
        results.append(Candidate(context + additions, state.decisions + [{
            "topic": spec["topic"], "model": entry["model"], "example": entry["id"],
            "host": index, "host_part": host.part, "new_parts": [piece.part for piece in additions],
            "geometry_fit": fidelity, "sloped_surface_alignment": finish,
        }], state.score + error))
        if len(results) == keep:
            break
    return results


def compose(base: Path | None, specification: dict, output: Path, atlas_path: Path, budget: int) -> dict:
    stages = specification["stages"]
    if not stages or any(stage["topic"] not in TOPICS for stage in stages):
        raise ValueError("Use one or more known construction technique families")
    output.mkdir(parents=True, exist_ok=True)
    library = LDrawLibrary(str(LIBRARY))
    with closing(BrickGenNative(use_studio=False)) as engine, closing(TechniqueAtlas(atlas_path)) as atlas:
        initial = []
        if base:
            data = engine.load_model(base)
            if not data.get("ok") or not data["pieces"]:
                raise ValueError(f"Could not load a base assembly from {base}")
            initial = list(map(Placement.from_piece, data["pieces"]))
        beam = [Candidate(initial, [])]
        tried = []
        failed_stage = None
        for i, stage in enumerate(stages, 1):
            branches = [candidate for state in beam for candidate in place_stage(engine, library, atlas, state,
                                                                                stage, budget, keep=6)]
            if not branches:
                failed_stage = i
                beam = []
                break
            beam = sorted(branches, key=lambda item: item.score)[:8]
        selected = None
        for i, candidate in enumerate(beam, 1):
            path = output / f"candidate-{i}.ldr"
            write_model(path, candidate.pieces)
            physical = engine.load_model(path, check_overlaps=True, check_stability=True)
            row = {"rank": i, "file": str(path), "decisions": candidate.decisions,
                   **{key: physical.get(key) for key in ("n_pieces", "overlaps", "groups", "stands")},
                   "plans": {}}
            tried.append(row)
            if physical.get("overlaps") != 0 or physical.get("groups") != 1 or not physical.get("stands"):
                continue
            for order in ("reverse", "forward"):
                plan = plan_model(path, output / f"candidate-{i}-{order}.json", order)
                certificate = plan.get("certificate", {})
                row["plans"][order] = certificate
                if (plan.get("complete") and certificate.get("moves", 0) > 0
                        and certificate.get("moves") == certificate.get("certified")
                        and not any(certificate.get(k) for k in ("crossings", "flagged", "floating", "offAxis", "unjoined"))):
                    selected = i
                    break
            if selected is not None:
                break
        result = {"selected_rank": selected, "failed_stage": failed_stage, "stages": len(stages), "candidates": tried}
        (output / "report.json").write_text(json.dumps(result, indent=2) + "\n")
        return result


def panel_pose(x: float, y: float, z: float, rotation: np.ndarray | None = None) -> np.ndarray:
    pose = np.eye(4)
    pose[:3, 3] = [x, y, z]
    if rotation is not None:
        pose[:3, :3] = rotation
    return pose


def pitched_panel(spec: dict, output: Path, atlas_path: Path, knowledge: Path = DEFAULT_DB) -> dict:
    """Compose a continuous tiled plane on an observed handle/clip joint at a new pitch."""
    length = int(spec.get("length_studs", 3))
    pitch = float(spec.get("pitch", 45))
    if length not in (2, 3, 4) or pitch not in (45, 60, 75):
        raise ValueError("This panel fixture supports 2–4 studs of run and pitches of 45, 60, or 75 degrees")
    plate, tile = {2: ("3022", "3069b"), 3: ("3021", "63864"), 4: ("3020", "2431")}[length]
    color = int(spec.get("color", 72))
    handle = "48336"
    output.mkdir(parents=True, exist_ok=True)
    with closing(BrickGenNative(use_studio=False)) as engine, closing(UsageModel(knowledge)) as usage, \
            closing(TechniqueAtlas(atlas_path)) as atlas:
        supports, _ = usage.host_counts(handle)
        angled = atlas.vocabulary("angle")
        roof = atlas.vocabulary("roof")
        ordered = sorted(((part, support) for (part, relation), support in supports.items()
                          if relation == "angled" and part in angled), key=lambda row: (-row[1], row[0]))
        base = [Placement("3031", np.eye(4), color), Placement(handle, panel_pose(0, -8, -30), color)]
        angle = np.deg2rad(pitch)
        cos, sin = np.cos(angle), np.sin(angle)
        orientation = np.array([[1, 0, 0], [0, cos, -sin], [0, sin, cos]])
        crosswise = np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]])
        result = {"selected": None, "pitch": pitch, "length_studs": length}
        for part, evidence in ordered[:30]:
            load_world(engine, base)
            options = engine.candidates(part, [1], max_out=1024, fine_angles=True)
            transforms = options["matrices"]
            fit = np.linalg.norm(transforms[:, :3, :3] - orientation, axis=(1, 2))
            centered = np.abs(transforms[:, 0, 3]) <= 0.1
            for index in np.flatnonzero((fit < 1e-3) & centered):
                joint = transforms[index]
                run = 30 if length == 4 else 20 if length == 3 else 10
                skin = [Placement(part, joint, color), Placement(plate, joint @ panel_pose(0, -8, run, crosswise), color)]
                skin.extend(Placement(tile, joint @ panel_pose(x, -16, run, crosswise), color) for x in (-10, 10))
                if not replay_pieces(engine, skin):
                    continue
                model = output / "panel.ldr"
                write_model(model, base + skin)
                native = engine.load_model(model, check_overlaps=True, check_stability=True)
                if native.get("overlaps") != 0 or native.get("groups") != 1 or not native.get("stands"):
                    for _ in skin:
                        engine.pop()
                    continue
                plan = plan_model(model, output / "panel-plan.json", "reverse")
                certificate = plan.get("certificate", {})
                if (plan.get("complete") and certificate.get("moves", 0) > 0 and
                        certificate.get("certified") == certificate.get("moves")):
                    result.update(selected=str(model), handle=handle, clip=part, observed_models=evidence,
                                  roof_examples={plate: roof.get(plate, 0), tile: roof.get(tile, 0)},
                                  pieces=len(base) + len(skin), certificate=certificate)
                    break
                for _ in skin:
                    engine.pop()
            if result["selected"]:
                break
        (output / "report.json").write_text(json.dumps(result, indent=2) + "\n")
        return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--base", type=Path)
    parser.add_argument("--atlas", type=Path, default=DEFAULT_ATLAS)
    parser.add_argument("--examples", type=int, default=300)
    args = parser.parse_args()
    if args.examples < 1:
        parser.error("example budget must be positive")
    specification = json.loads(args.spec.read_text())
    if "pitched_panel" in specification:
        if args.base:
            parser.error("pitched panel fixture supplies its own base")
        result = pitched_panel(specification["pitched_panel"], args.out, args.atlas)
    else:
        result = compose(args.base, specification, args.out, args.atlas, args.examples)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
