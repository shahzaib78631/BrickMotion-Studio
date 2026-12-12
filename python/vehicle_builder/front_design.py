"""Choose fender, hood, and glazing as a coupled, certified front body assembly."""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, replace
from itertools import product
import json
import math
from pathlib import Path

import numpy as np

from assembly_model.ldraw import LDrawLibrary
from booklet_mpd.solver.render import mesh
from brickgen.part_catalog import DEFAULT_CATALOG
from brickgen.technique_atlas import DEFAULT_ATLAS, TechniqueAtlas
from car8.flatten import flatten, read
from car8.quarter_views import Camera, SurfaceView, project
from forge.brick_sdk import DEFAULT_BM_BIN, DEFAULT_LDRAW_DIR
from vehicle_builder.builder import build_vehicle
from vehicle_builder.idioms import compile_program
from vehicle_builder.program import IDIOM_SPECS, VehicleProgram, parse_program
from vehicle_builder.spec import Brief, Fixed

TOP = Camera("Junction", (0, -1, 0), (0, 0, 1), (-90, 90, -150, 44))
CELL = 2
HOOD, FENDER, GLASS = 1, 2, 3


@dataclass(frozen=True)
class DesignChoice:
    hood_height: int
    hood_profile: str
    fender_profile: str
    glazing_style: str
    learned_curve: str = ""


def choice_of(program: VehicleProgram) -> DesignChoice:
    hood = next(call for call in program.calls if call.idiom == "deck" and call.args["zone"] == "hood")
    fender = next(call for call in program.calls if call.idiom == "fender_arch" and call.args["end"] == "front")
    glazing = next(call for call in program.calls if call.idiom == "greenhouse")
    return DesignChoice(hood.args["height_plates"], hood.args["profile"], fender.args["profile"], glazing.args["style"])


def variant(program: VehicleProgram, choice: DesignChoice) -> VehicleProgram:
    if type(choice.hood_height) is not int or not 3 <= choice.hood_height <= 5:
        raise ValueError("Hood height must be 3, 4, or 5 plates")
    for value, idiom, field in ((choice.hood_profile, "deck", "profile"),
                                (choice.fender_profile, "fender_arch", "profile"),
                                (choice.glazing_style, "greenhouse", "style")):
        if value not in IDIOM_SPECS[idiom].params[field][1]:
            raise ValueError(f"Unsupported {idiom} {field}: {value}")
    calls = []
    for call in program.calls:
        args = call.args
        if call.idiom == "deck" and args["zone"] == "hood":
            args = {**args, "profile": choice.hood_profile, "height_plates": choice.hood_height}
        elif call.idiom == "fender_arch" and args["end"] == "front":
            args = {**args, "profile": choice.fender_profile}
        elif call.idiom == "greenhouse":
            args = {**args, "style": choice.glazing_style}
        calls.append(replace(call, args=args))
    return replace(program, calls=tuple(calls))


def curve_options() -> list[tuple[str, int]]:
    """Propose narrower curve moulds that can tessellate across the stock 40 LDU crown."""
    with closing(TechniqueAtlas(DEFAULT_ATLAS)) as atlas, np.load(DEFAULT_CATALOG) as catalog:
        evidence = atlas.vocabulary("curve")
        spans = catalog["bounds"][:, 3:] - catalog["bounds"][:, :3]
        suitable = (np.abs(spans - [20, 16, 40]) <= [0.5, 1, 0.5]).all(axis=1)
        suitable &= (catalog["connectors"] > 0) & ~catalog["variants"]
        return sorted(((str(part), evidence.get(str(part), 0)) for part in catalog["names"][suitable]
                       if evidence.get(str(part), 0)), key=lambda row: (-row[1], row[0]))[:2]


def with_curve_pair(brief: Brief, part: str) -> Brief:
    if not part:
        return brief
    features = []
    for feature in brief.features:
        if feature.name == "fender_front_arch" and isinstance(feature, Fixed):
            pieces = []
            for piece in feature.pieces:
                if piece.part == "15068":
                    x, y, z = piece.position
                    pieces.extend(replace(piece, part=part, position=(x + shift, y, z)) for shift in (-10, 10))
                else:
                    pieces.append(piece)
            feature = replace(feature, pieces=tuple(pieces))
        features.append(feature)
    return replace(brief, features=tuple(features))


def feature_root(path: tuple[str, ...]) -> str:
    return Path(path[0]).stem if path else ""


def mutable_feature(name: str) -> bool:
    return (name.startswith(("hood_", "front_", "nose_core", "greenhouse_", "roof_", "canopy_", "sedan_roof"))
            or name in {"cockpit_cowl", "cockpit_firewall", "fender_front_arch", "fascia_front_high"})


def frozen_parts(pieces: list) -> Counter:
    return Counter((part, color, tuple(rot.ravel()), tuple(at), path)
                   for part, color, rot, at, path in pieces if not mutable_feature(feature_root(path)))


def surface_role(path: tuple[str, ...], color: int, glass_color: int) -> int:
    group = feature_root(path)
    if group == "fender_front_arch":
        return FENDER
    if group == "cockpit_cowl" or group.startswith("hood_"):
        return HOOD
    if group.startswith("greenhouse_") and color == glass_color:
        return GLASS
    return 0


def visible_surfaces(pieces: list, library: LDrawLibrary, glass_color: int) -> SurfaceView:
    tris, roles = [], []
    for part, color, rot, at, path in pieces:
        geometry = mesh(library, part)
        if not len(geometry):
            raise ValueError(f"Missing mesh in certified model: {part}")
        tris.append(geometry @ rot.T + at)
        roles.append(np.full(len(geometry), surface_role(path, color, glass_color), np.int32))
    return project((np.concatenate(tris), np.concatenate(roles)), TOP, CELL)


def measures(view: SurfaceView) -> dict:
    x = view.coordinate(0)
    y = view.coordinate(1)
    z = view.coordinate(2)
    labels = view.colours
    hood = (labels == HOOD) & (np.abs(x) < 26) & (z >= -128) & (z <= -93)
    fender = (labels == FENDER) & (np.abs(x) >= 42) & (z >= -114) & (z <= -86)
    glass = (labels == GLASS) & (np.abs(x) < 34) & (z >= -105) & (z <= -12)
    if not hood.any() or not fender.any() or not glass.any():
        raise ValueError("Required hood, fender, or front glazing surface is not visible")

    shoulders = []
    for row in range(labels.shape[0]):
        for side in (-1, 1):
            distance = side * x[row]
            lane = (z[row] >= -116) & (z[row] <= -87)
            h = np.flatnonzero((labels[row] == HOOD) & lane & (distance > 0) & (distance < 48))
            f = np.flatnonzero((labels[row] == FENDER) & lane & (distance > 36))
            if h.size and f.size:
                inside = h[np.argmax(distance[h])]
                outside = f[np.argmin(distance[f])]
                shoulders.append((max(0, distance[outside] - distance[inside] - CELL),
                                  y[row, inside] - y[row, outside]))

    cowl = []
    rakes = []
    for col in range(labels.shape[1]):
        window = np.flatnonzero(glass[:, col])
        if not len(window):
            continue
        lead = window[0]
        under = np.flatnonzero((labels[:lead, col] == HOOD) & (z[:lead, col] >= -120))
        if len(under):
            last = under[-1]
            cowl.append((max(0, z[lead, col] - z[last, col] - CELL), y[last, col] - y[lead, col], z[lead, col]))
        front = window[z[window, col] <= z[lead, col] + 20]
        if len(front) >= 4:
            gradient = np.polyfit(z[front, col], y[front, col], 1)[0]
            rakes.append(np.degrees(np.arctan(-gradient)))

    if len(shoulders) < 10 or len(cowl) < 8 or len(rakes) < 8:
        raise ValueError("Insufficient paired pixels to measure the front interfaces")
    shoulder_gap, shoulder_rise = np.median(shoulders, axis=0)
    cowl_gap, cowl_rise, glass_start = np.median(cowl, axis=0)
    return {"hood_height": float(-np.median(y[hood])), "fender_height": float(-np.median(y[fender])),
            "glass_start": float(glass_start), "glass_rake": float(np.median(rakes)),
            "shoulder_gap": float(shoulder_gap), "shoulder_rise": float(shoulder_rise),
            "cowl_gap": float(cowl_gap), "cowl_rise": float(cowl_rise),
            "shoulder_samples": len(shoulders), "cowl_samples": len(cowl)}


LANDMARKS = {"hood_height": 8, "fender_height": 8, "glass_start": 20, "glass_rake": 15}
JOINTS = {"shoulder_gap": 4, "shoulder_rise": 8, "cowl_gap": 4, "cowl_rise": 8}


def score(values: dict, brief: dict, keys: dict) -> float:
    return sum(abs(values[key] - brief[key]) / tolerance for key, tolerance in keys.items())


def compare_brief(brief: dict, candidates: list[dict]) -> dict:
    records = [{"design": row["number"], "landmarks": score(row["geometry"], brief, LANDMARKS),
                "interfaces": score(row["geometry"], brief, JOINTS)} for row in candidates]
    # Subpixel floating point differences are ties on the 2 LDU sampling grid.
    independent = min(records, key=lambda row: (round(row["landmarks"], 8), row["design"]))
    coupled = min(records, key=lambda row: (round(row["landmarks"] + row["interfaces"], 8), row["design"]))
    return {"brief": brief["name"], "independent": independent, "coupled": coupled, "scores": records}


def run(program: VehicleProgram, configuration: dict, output: Path, bm: Path, ldraw: Path) -> dict:
    output.mkdir(parents=True)
    baseline = choice_of(program)
    axes = configuration["choices"]
    names = ("hood_height", "hood_profile", "fender_profile", "glazing_style")
    if any(not isinstance(axes[key], list) or not axes[key] for key in names):
        raise ValueError("Supply a non-empty list for each front assembly choice")
    if math.prod(len(axes[key]) for key in names) > 48:
        raise ValueError("Use no more than 48 combinations")
    grid = (DesignChoice(*values) for values in product(*(axes[key] for key in names)))
    variants = list(dict.fromkeys([baseline, *grid]))
    learned = curve_options() if configuration.get("learned_curves") else []
    variants.extend(replace(choice, learned_curve=part) for choice in tuple(variants)
                    if choice.fender_profile == "curved" and choice.hood_height == baseline.hood_height
                    for part, _ in learned)
    briefs = configuration["briefs"]
    if not 1 <= len(variants) <= 48 or not briefs:
        raise ValueError("Use 1–48 design choices and at least one brief")
    for brief in briefs:
        if not all(type(brief[key]) in (int, float) and np.isfinite(brief[key]) for key in (*LANDMARKS, *JOINTS)):
            raise ValueError("All brief dimensions must be finite")

    def build(record: tuple[int, DesignChoice]) -> dict:
        i, choice = record
        out = output / f"design-{i:02}"
        row = {"number": i, "choice": choice.__dict__, "out": str(out)}
        try:
            brief = with_curve_pair(compile_program(variant(program, choice)), choice.learned_curve)
            result = build_vehicle(brief, out, bm, ldraw)
        except (ValueError, OSError) as exc:
            return {**row, "status": "compile failure", "reason": str(exc)}
        if not result["accepted"]:
            # Preserve the native witness in the candidate's own report.
            return {**row, "status": "rejected", "reason": result["reason"]}
        return {**row, "status": "certified", "parts": result["parts"], "certificate": result["certificate"]}

    with ThreadPoolExecutor(max_workers=3) as pool:
        candidates = list(pool.map(build, enumerate(variants)))
    baseline_model = Path(candidates[0]["out"]) / "vehicle.mpd"
    if candidates[0]["status"] != "certified":
        raise ValueError(f"The authored baseline failed. See {candidates[0]['out']}")
    files, order = read(baseline_model)
    frozen = frozen_parts(flatten(files, order[0]))
    library = LDrawLibrary(str(ldraw))
    for row in candidates:
        if row["status"] != "certified":
            continue
        files, order = read(Path(row["out"]) / "vehicle.mpd")
        pieces = flatten(files, order[0])
        if frozen_parts(pieces) != frozen:
            row["status"] = "frozen sections changed"
            continue
        try:
            row["geometry"] = measures(visible_surfaces(pieces, library, program.palette["glass"]))
        except ValueError as exc:
            row.update(status="not measurable", reason=str(exc))

    accepted = [candidate for candidate in candidates if candidate["status"] == "certified"]
    comparisons = [compare_brief(brief, accepted) for brief in briefs] if accepted else []
    result = {"vehicle": program.name, "proposed": len(candidates), "eligible": len(accepted),
              "learned_curves": dict(learned),
              "case_results": comparisons, "candidates": candidates}
    (output / "report.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("program", type=Path)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    program = parse_program(args.program.read_text(), source=str(args.program))
    result = run(program, json.loads(args.spec.read_text()), args.out.resolve(), DEFAULT_BM_BIN, DEFAULT_LDRAW_DIR)
    print(json.dumps({key: value for key, value in result.items() if key != "candidates"}, indent=2))


if __name__ == "__main__":
    main()
