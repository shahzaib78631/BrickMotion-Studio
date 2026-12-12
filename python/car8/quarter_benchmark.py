"""Compare GT surface ranking against outline ranking on existing LEGO CAD models."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import tempfile

import numpy as np

from assembly_model.ldraw import LDrawLibrary
from car8.dna_extractor import flatten_ldraw, read_ldraw_text
from car8.front_quarter import ROOT, build_candidates, reference_error
from car8.quarter_views import CAMERAS, Camera, SurfaceView, capture


# View withheld from both rankings. It reveals the opposite front flank and
# uses a lower elevation than the scoring cameras.
VALIDATION_VIEW = Camera("Low left three-quarter", (-0.65, -0.20, -0.74), (0, 1, 0),
                         (-240, 240, -130, 90))


def align_reference(source: Path, turn: bool, aligned: Path) -> None:
    text = read_ldraw_text(source)
    if not text:
        raise ValueError(f"cannot read LDraw geometry from {source.name}")
    parts = flatten_ldraw(text)
    bases = [part for part in parts if part[0] == "65634"]
    if len(bases) != 1:
        raise ValueError(f"{source.name} needs exactly one 65634 chassis")

    origin = np.array(bases[0][2:5])
    basis = np.array(bases[0][5]).reshape(3, 3)
    if not np.allclose(basis.T @ basis, np.eye(3), atol=1e-4) or np.linalg.det(basis) < 0:
        raise ValueError(f"{source.name} has a non-rigid or reflected chassis transform")
    if turn:
        basis = basis @ np.diag([-1, 1, -1])

    lines = ["0 FILE aligned.ldr"]
    for part, colour, x, y, z, matrix in parts:
        location = basis.T @ (np.array([x, y, z]) - origin)
        orientation = basis.T @ np.array(matrix).reshape(3, 3)
        values = " ".join(f"{value:.6f}" for value in (*location, *orientation.flat))
        lines.append(f"1 {colour} {values} {part}.dat")
    aligned.write_text("\n".join(lines) + "\n")


def compare(pool: dict[str, dict[str, SurfaceView]], target: dict[str, SurfaceView]) -> dict:
    fit_target = {camera.name: target[camera.name] for camera in CAMERAS}
    test_name = VALIDATION_VIEW.name
    holdout = {test_name: target[test_name]}
    rows = []
    for name, views in pool.items():
        match = reference_error({camera.name: views[camera.name] for camera in CAMERAS}, fit_target)
        validation = reference_error({test_name: views[test_name]}, holdout)
        rows.append({"candidate": name, "fit": match, "heldout": validation})

    outline = min(rows, key=lambda row: row["fit"]["outlines"])
    surface = min(rows, key=lambda row: sum(row["fit"].values()))
    return {"outline_choice": outline, "surface_choice": surface, "candidates": rows}


def benchmark(references: list[tuple[Path, bool]], output: Path, bm: Path) -> dict:
    ldraw = Path(os.environ.get("BM_LDRAW_DIR", ROOT / "public/ldraw")).resolve()
    env = dict(os.environ, BM_LDRAW_DIR=str(ldraw))
    library = LDrawLibrary(str(ldraw))
    cameras = (*CAMERAS, VALIDATION_VIEW)
    cases = []
    with tempfile.TemporaryDirectory(prefix="car8-gt-benchmark-") as directory:
        stage = Path(directory)
        _, _, candidates, reports = build_candidates(stage, bm.resolve(), env, library)
        pool = {candidate.name: capture(candidate.model, library, cameras=cameras)
                for candidate, report in zip(candidates, reports) if "rejected" not in report}
        if not pool:
            raise ValueError("no verified candidates for the reference benchmark")
        for source, turn in references:
            case = {"source": source.name, "chassis_turned_180": turn}
            try:
                # The donor geometry is used for measurement inside the temporary directory.
                aligned = stage / "reference.mpd"
                align_reference(source, turn, aligned)
                case.update(compare(pool, capture(aligned, library, cameras=cameras)))
            except ValueError as error:
                case["error"] = str(error)
            cases.append(case)

    results = {"candidate_count": len(pool), "fitting_views": [c.name for c in CAMERAS],
               "heldout_view": VALIDATION_VIEW.name, "cases": cases}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as stream:
        json.dump(results, stream, indent=2, allow_nan=False)
        stream.write("\n")
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--front-negative", type=Path, action="append", default=[],
                        help="reference with front toward -Z in its 65634 chassis frame")
    parser.add_argument("--front-positive", type=Path, action="append", default=[],
                        help="reference with front toward +Z in its 65634 chassis frame")
    parser.add_argument("--out", type=Path, required=True, help="new JSON report path")
    parser.add_argument("--bm", type=Path, default=ROOT / "native/build/tools/bm/bm")
    args = parser.parse_args()
    refs = [(path, False) for path in args.front_negative] + [(path, True) for path in args.front_positive]
    if not refs:
        parser.error("supply at least one reference")
    if args.out.exists():
        parser.error("choose a new output path")
    try:
        report = benchmark(refs, args.out, args.bm)
    except (OSError, ValueError) as error:
        parser.exit(1, f"car8 reference benchmark: {error}\n")
    evaluated = sum("error" not in case for case in report["cases"])
    print(f"Compared {report['candidate_count']} designs on {evaluated}/{len(refs)} references. Report at {args.out}")
    if evaluated != len(refs):
        parser.exit(1, "see the report for references that could not be evaluated\n")


if __name__ == "__main__":
    main()
