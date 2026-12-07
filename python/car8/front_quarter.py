"""Synthesize and certify the front quarter of the stock eight-wide GT."""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from itertools import product
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

import numpy as np

from assembly_model.ldraw import LDrawLibrary
from car8.flatten import flatten, read
from car8.quarter_views import CAMERAS, SurfaceView, capture


ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "native/data/car8"
MODULE_SLOTS = {"gt_front": ("headlights", "shoulder"),
                "gt_cabin": ("dashboard", "intake", "beltline"), "gt_rear": ()}
OPTIONS = {
    "headlights": ("stock", "blade", "projector"),
    "intake": ("stock", "recessed"),
    "shoulder": ("stock", "chamfer"),
}
RIGHT_SIDE = CAMERAS[1]
LEFT_SIDE = replace(RIGHT_SIDE, name="Left side", eye=(-1, 0, 0))


@dataclass(frozen=True)
class Dimensions:
    lamp_width: float = 40
    lamp_height: float = 10
    intake_depth: float = 8
    shoulder_inset: float = 6


@dataclass(frozen=True)
class Candidate:
    styles: dict[str, str]
    folder: Path
    backed: bool = True

    @property
    def name(self) -> str:
        return "-".join(self.styles.values())

    @property
    def model(self) -> Path:
        return self.folder / "car.mpd"


def compile_recipe(source: str, slot: str, replacement: str) -> str:
    lines = list(re.finditer(rf"^([ ]*)# front-quarter (begin|end) {re.escape(slot)}\n", source, re.MULTILINE))
    if len(lines) != 2 or [line[2] for line in lines] != ["begin", "end"] or lines[0][1] != lines[1][1]:
        raise ValueError(f"expected one ordered front-quarter slot for {slot}")
    begin, end = lines
    body = "".join(f"{begin[1]}{line}\n" for line in replacement.splitlines())
    return source[:begin.start()] + body + source[end.end():]


def native_check(log: str) -> tuple[int, int, str | None]:
    """Read the production CLI results, including its advisory certification gate."""
    gates = {name: (status, int(suppressed), detail) for name, status, suppressed, detail in re.findall(
        r"^(\w+)\s+(?:hard|soft)\s+(PASS|FAIL)\s+faults\s+\d+\s+suppressed\s+(\d+)\s+(.*)$",
        log, re.MULTILINE,
    )}
    pieces = re.search(r"^built\s+(\d+) pieces", log, re.MULTILINE)
    moves = re.search(r"^certify\s+.*?\b(\d+) of (\d+) moves certified", log, re.MULTILINE)
    if pieces is None or moves is None:
        return 0, 0, "build or assembly report missing"
    count, total = int(pieces[1]), int(moves[2])
    for gate in ("connected", "overlaps", "pivots", "keepout", "craft", "stability", "certify"):
        if gate not in gates or gates[gate][0] != "PASS":
            return count, total, f"{gate} did not pass"
    if gates["connected"][1] or gates["overlaps"][1]:
        return count, total, "unexpected connectivity or collision suppression"
    if gates["keepout"][2] != "4 volumes" or not total or int(moves[1]) != total:
        return count, total, "require four wheel keep-outs and a complete assembly certificate"
    return count, total, None


def assemble(candidate: Candidate, bm: Path, env: dict[str, str]) -> dict:
    modules = candidate.folder / "modules"
    modules.mkdir(parents=True)
    for module, slots in MODULE_SLOTS.items():
        filename = f"{module}.car8"
        recipe = (DATA / "modules" / filename).read_text()
        for slot in slots:
            style = candidate.styles.get(slot, "backed" if candidate.backed else "stock")
            if style != "stock":
                fragment = (DATA / "gt-front-quarter" / f"{slot}-{style}.car8").read_text()
                recipe = compile_recipe(recipe, slot, fragment)
        (modules / filename).write_text(recipe)

    bom = candidate.folder / "parts.xml"
    run = subprocess.run(
        [str(bm), "car8", "build", "--preset", "gt", "--check-colours", "--certify",
         "--modules", str(modules), "--out", str(candidate.model), "--bricklink", str(bom)],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120,
    )
    (candidate.folder / "verification.txt").write_text((run.stdout + run.stderr).replace(str(candidate.folder) + "/", ""))
    count, moves, reason = native_check(run.stdout)
    if run.returncode and reason is None:
        reason = f"native build exited with status {run.returncode}"
    if reason is None:
        lots = ET.parse(bom).findall("ITEM")
        if any(int(item.findtext("COLOR", "0")) == 0 for item in lots):
            reason = "BOM contains an unresolved colour"
        elif sum(int(item.findtext("MINQTY", "0")) for item in lots) != count:
            reason = "BOM quantity differs from the built part count"
    report = {"candidate": candidate.name, "styles": candidate.styles, "parts": count, "moves": moves}
    if reason:
        faults = [line.strip() for line in (run.stderr + run.stdout).splitlines()
                  if line.startswith(("bm:", "  "))]
        report.update(rejected=reason, faults=faults)
    return report


def fixed_sections(model: Path) -> Counter:
    files, order = read(model)
    rows = flatten(files, order[0])
    return Counter((p, c, tuple(r.flat), tuple(t), submodels) for p, c, r, t, submodels in rows
                   if submodels and submodels[0] in ("chassis.ldr", "rear_assembly.ldr"))


def measure_beltline(model: Path, library: LDrawLibrary) -> dict[str, dict[str, int]]:
    views = capture(model, library, cell=1, cameras=(RIGHT_SIDE, LEFT_SIDE))
    counts = {}
    for side, view in zip(("right", "left"), views.values()):
        y, z = view.coordinate(1), view.coordinate(2)
        window = (y >= -24) & (y < -20) & (z >= -60) & (z < 40)
        counts[side] = {"rays": int(window.sum()), "backed": int((window & (view.depth <= -48)).sum()),
                        "through": int((window & ~view.visible).sum())}
    return counts


def build_candidates(stage: Path, bm: Path, env: dict[str, str], library: LDrawLibrary
                     ) -> tuple[Candidate, dict, list[Candidate], list[dict]]:
    combinations = product(*OPTIONS.values())
    candidates = [Candidate(dict(zip(OPTIONS, values)), stage / str(i)) for i, values in enumerate(combinations)]
    baseline = Candidate(candidates[0].styles, stage / "baseline", backed=False)
    with ThreadPoolExecutor(max_workers=3) as pool:
        baseline_report, *reports = pool.map(lambda c: assemble(c, bm, env), [baseline, *candidates])
    if "rejected" in baseline_report:
        raise ValueError(f"the stock GT baseline failed: {baseline_report}")
    baseline_report["beltline"] = measure_beltline(baseline.model, library)
    fixed = fixed_sections(baseline.model)
    for candidate, report in zip(candidates, reports):
        if "rejected" in report:
            continue
        if fixed_sections(candidate.model) != fixed:
            report["rejected"] = "chassis, wheels, or rear changed"
            continue
        beltline = measure_beltline(candidate.model, library)
        report["beltline"] = beltline
        if any(side["backed"] != side["rays"] for side in beltline.values()):
            report["rejected"] = "unbacked beltline seam"
    return baseline, baseline_report, candidates, reports


def measure(views: dict[str, SurfaceView]) -> Dimensions:
    front = views["Front"]
    lens = ((front.u[None, :] > 39) & (front.u[None, :] < 81) & (front.v[:, None] < -20)
            & (front.v[:, None] > -55) & np.isin(front.colours, [47, 57]))
    rows, cols = np.where(lens)
    if not len(rows):
        raise ValueError("no upper headlight lens in the GT right-front aperture")

    side = views["Side"]
    opening = ((side.u[None, :] > -59) & (side.u[None, :] < -22)
               & (side.v[:, None] > -19) & (side.v[:, None] < -5))
    backed = opening & side.visible & (side.depth <= -60)
    if np.count_nonzero(backed) < 0.95 * np.count_nonzero(opening):
        raise ValueError("intake is missing a backing surface near the outer body")

    top = views["Top"]
    # Exclude the mudguard below the shoulder cap. Sample across its rear taper.
    cap = (top.visible & (top.depth < -43) & (top.u[None, :] < -35))
    cap_rows = cap[(top.v > -94) & (top.v < -82)]
    if not cap_rows.any(axis=1).all():
        raise ValueError("upper shoulder does not span the rear of the front arch")
    shoulder = (-np.where(cap_rows, top.u[None, :], np.inf).min(axis=1)).mean()
    cell = front.u[1] - front.u[0]
    return Dimensions(float(np.ptp(front.u[cols]) + cell), float(np.ptp(front.v[rows]) + cell),
                      float(80 + np.median(side.depth[backed])), float(79 - shoulder))


def reference_error(actual: dict[str, SurfaceView], target: dict[str, SurfaceView]) -> dict[str, float]:
    outlines, depths, normals = [], [], []
    for name, a in actual.items():
        b = target[name]
        include = ((a.visible & (a.coordinate(2) < -24)) | (b.visible & (b.coordinate(2) < -24)))
        overlap = a.visible & b.visible & include
        outlines.append(np.count_nonzero((a.visible ^ b.visible) & include) / max(1, np.count_nonzero(include)))
        if overlap.any():
            depths.append(float(np.minimum(abs(a.depth[overlap] - b.depth[overlap]) / 8, 1).mean()))
            dot = np.sum(a.normals[overlap] * b.normals[overlap], axis=-1)
            normals.append(float(np.clip(1 - dot, 0, 2).mean() / 2))
        else:
            depths.append(1.0)
            normals.append(1.0)
    return {"outlines": float(np.mean(outlines)), "depth": float(np.mean(depths)), "normals": float(np.mean(normals))}


def rank(views: dict[str, SurfaceView], target: Dimensions, reference: dict[str, SurfaceView] | None) -> dict:
    measured = asdict(measure(views))
    error = {field: abs(value - measured[field]) for field, value in asdict(target).items()}
    # One dimensionless error unit is one plate of deviation.
    landmarks = sum(error.values()) / (8 * len(error))
    result = {"measured_ldu": measured, "error_ldu": error, "outline_score": landmarks, "surface_score": landmarks}
    if reference is not None:
        features = reference_error(views, reference)
        result["reference_error"] = features
        result["outline_score"] += features["outlines"]
        result["surface_score"] += sum(features.values())
    return result


def export_plan(bm: Path, out: Path, env: dict[str, str], moves: int) -> None:
    run = subprocess.run(
        [str(bm), "plan", str(out / "selected.mpd"), "--out", str(out / "assembly-plan.json"), "--threads", "2"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120,
    )
    found = re.search(r"^certified\s+(\d+) of (\d+) moves", run.stdout, re.MULTILINE)
    if run.returncode or found is None or (int(found[1]), int(found[2])) != (moves, moves):
        raise ValueError(f"exported plan did not reproduce the assembly certificate\n{run.stdout}{run.stderr}")
    (out / "assembly-check.txt").write_text((run.stdout + run.stderr).replace(str(out) + "/", ""))


def design(args: argparse.Namespace) -> dict:
    out = args.out.resolve()
    if out.exists():
        raise FileExistsError(f"choose a new output directory: {out}")
    out.parent.mkdir(parents=True, exist_ok=True)
    ldraw = Path(os.environ.get("BM_LDRAW_DIR", ROOT / "public/ldraw")).resolve()
    env = dict(os.environ, BM_LDRAW_DIR=str(ldraw))
    bm = args.bm.resolve()
    library = LDrawLibrary(str(ldraw))
    reference = capture(args.reference, library) if args.reference else None
    defaults = asdict(measure(reference) if reference is not None else Dimensions())
    target = Dimensions(**{key: defaults[key] if getattr(args, key) is None else getattr(args, key) for key in defaults})
    score_type = "surface_score" if reference is not None else "outline_score"

    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".car8-front-quarter-") as scratch:
        temp = Path(scratch)
        baseline, baseline_report, candidates, reports = build_candidates(temp, bm, env, library)
        eligible = []
        for candidate, report in zip(candidates, reports):
            if "rejected" in report:
                continue
            views = capture(candidate.model, library)
            try:
                report.update(rank(views, target, reference))
            except ValueError as error:
                report["rejected"] = str(error)
                continue
            eligible.append((candidate, report))
        if not eligible:
            raise ValueError(f"no verified GT candidate can meet the brief: {reports}")

        outline, _ = min(eligible, key=lambda item: item[1]["outline_score"])
        selected, result = min(eligible, key=lambda item: item[1][score_type])
        output = temp / "publish"
        output.mkdir()
        shutil.copyfile(baseline.model, output / "baseline.mpd")
        shutil.copyfile(selected.model, output / "selected.mpd")
        shutil.copyfile(selected.folder / "parts.xml", output / "parts.xml")
        shutil.copyfile(selected.folder / "verification.txt", output / "verification.txt")
        shutil.copytree(selected.folder / "modules", output / "modules")
        export_plan(bm, output, env, result["moves"])

        report = {"target_ldu": asdict(target), "reference": str(args.reference) if args.reference else None,
                  "outline_choice": outline.name, "selected": selected.name, "accepted": len(eligible),
                  "total": len(candidates), "baseline": baseline_report, "candidates": reports}
        if not args.skip_shots:
            rows = [("Stock GT", baseline.model)]
            if outline != selected:
                rows.append((f"Outline selection · {outline.name}", outline.model))
            rows.append((f"Selected · {selected.name}", selected.model))
            try:
                from car8.render_sheet import render_matched_sheet

                render_matched_sheet(rows, output / "comparison.png")
            except (ImportError, OSError, ValueError, subprocess.SubprocessError) as error:
                report["shots_error"] = str(error)
        (output / "selection.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        output.rename(out)
    return report


def finite_distance(value: str) -> float:
    distance = float(value)
    if not math.isfinite(distance) or distance < 0:
        raise argparse.ArgumentTypeError("use a finite, nonnegative LDraw distance")
    return distance


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new directory for the verified build and comparison")
    parser.add_argument("--bm", type=Path, default=ROOT / "native/build/tools/bm/bm")
    parser.add_argument("--reference", type=Path, help="optional chassis-aligned eight-wide GT MPD")
    parser.add_argument("--skip-shots", action="store_true", help="export the CAD and assembly plan without invoking bmshot")
    parser.add_argument("--lamp-width", type=finite_distance, help="target visible lens width, in LDU")
    parser.add_argument("--lamp-height", type=finite_distance, help="target visible lens height, in LDU")
    parser.add_argument("--intake-depth", type=finite_distance, help="target recess behind the sill, in LDU")
    parser.add_argument("--shoulder-inset", type=finite_distance, help="target taper at the arch-to-door transition, in LDU")
    args = parser.parse_args()
    try:
        report = design(args)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"car8 front quarter: {error}\n")
    print(f"Selected {report['selected']} from {report['accepted']}/{report['total']} eligible designs")
    print(args.out.resolve())
    if "shots_error" in report:
        print(f"bmshot images unavailable: {report['shots_error']}")


if __name__ == "__main__":
    main()
