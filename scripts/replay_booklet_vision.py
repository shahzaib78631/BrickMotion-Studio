"""Export and score the four opening steps of the Snowman vision pilot.

Give the model inputs.json and the PNGs named by each example. Keep labels.json
private during inference. Predictions map each example ID to {"action": "accept"},
{"action": "choose", "candidate": "candidate-01"}, or
{"action": "revise", "placements": [[part, colour, matrix], ...]}.
A revision replaces all new placements. Matrices are 4×4 rigid transforms in LDraw
units in the frame of the supplied assembly.
"""

from __future__ import annotations

import argparse
from hashlib import file_digest
import json
from pathlib import Path

import cv2
import numpy as np
import pymupdf

from teach_booklet import as_parts, as_rows, collider, lib
from booklet_mpd.rawimages import main_model_image_info
from booklet_mpd.score import exact_flags
from booklet_mpd.solver.candidates import candidates
from booklet_mpd.solver.comparator import npr_drawing
from booklet_mpd.solver.evaluate import aligned, canonical
from booklet_mpd.solver.picture import Picture
from booklet_mpd.solver.step import solve
from booklet_mpd.truth import build_scoped_steps
from booklet_mpd.viewfit import BOOKLET_SCALE


def sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def save_image(path, rgb):
    if not cv2.imwrite(str(path), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)):
        raise OSError(f"Could not write {path}")


def exact(library, placed, expected, opening):
    if opening:
        return aligned(library, placed, expected)[1]
    return sum(exact_flags(library, canonical(library, placed, expected), expected))


def replay(args):
    extract = json.loads(args.extract.read_text())
    steps = build_scoped_steps(str(args.key))
    panels = extract["steps"]
    pdf_hash = sha256(args.pdf)
    if extract["sourceHash"] != pdf_hash:
        raise ValueError("The extract belongs to a different PDF")
    numbers = list(range(1, 32)) * 2
    if [panel["number"] for panel in panels] != numbers or len(steps) != len(numbers):
        raise ValueError("Expected two 31-step Snowman builds")
    scopes = [step["file"] for step in steps]
    if len(set(scopes)) != 2 or scopes != [scopes[0]] * 31 + [scopes[31]] * 31:
        raise ValueError("Expected two distinct MPD submodels in booklet order")

    library = lib()
    collision = collider()
    args.out.mkdir(parents=True, exist_ok=True)
    examples, labels = [], []
    with pymupdf.open(args.pdf) as pdf:
        for start, name in [(0, "top-hat"), (31, "night-cap")]:
            # The MPD's decorative root transform is arbitrary. Use the opening
            # plate as the local frame, as the solver does at an empty step.
            local = np.linalg.inv(steps[start]["added"][0][2])
            for index in range(start, start + 2):
                panel, step = panels[index], steps[index]
                opening = index == start
                base = [(p, c, local @ m) for p, c, m in step["visible"]]
                expected = [(p, c, local @ m) for p, c, m in step["added"]]
                parts = [(p, c) for p, c, _ in expected]
                page = pdf[panel["page"] - 1]
                box = pymupdf.Rect(panel["pictureBox"])
                rgb, pts = main_model_image_info(page, box)
                if rgb is None or pts is None:
                    raise ValueError(f"Missing picture on PDF page {panel['page']}")
                result = solve(library, base, parts, rgb, pts, collider=collision)
                if result.view is None:
                    raise RuntimeError(f"No solver camera on PDF page {panel['page']}")
                n = exact(library, result.placed, expected, opening)
                complete = n == len(expected) == len(result.placed)
                picture = Picture.from_rgb(rgb, pts, BOOKLET_SCALE / pts)
                view = result.view.replace(
                    scale=result.view.scale / picture.factor,
                    offset=tuple(o / picture.factor for o in result.view.offset),
                )
                shape = rgb.shape[:2]
                example_id = f"{name}-{panel['number']:02}"
                images = {
                    "panel": rgb,
                    "base": npr_drawing(library, base, view, shape)[0],
                    "proposal": npr_drawing(library, base + result.placed, view, shape)[0],
                }
                files = {role: f"{example_id}-{role}.png" for role in images}
                for role, image in images.items():
                    save_image(args.out / files[role], image)
                seed = result.placed[:1] if opening else []
                alternatives = [(seed + list(state.placed), result.view) for state in result.alternatives]
                alternatives.extend((branch[0], branch[2]) for branch in result.early_branches)
                proposal = as_rows(result.placed)
                shortlist, candidate_scores, correct = [], {}, []
                seen = {json.dumps(sorted(proposal))}
                for placed, candidate_view in alternatives:
                    rows = as_rows(placed)
                    signature = json.dumps(sorted(rows))
                    if signature in seen:
                        continue
                    seen.add(signature)
                    candidate_id = f"candidate-{len(shortlist) + 1:02}"
                    image_path = f"{example_id}-{candidate_id}.png"
                    candidate_view = candidate_view.replace(
                        scale=candidate_view.scale / picture.factor,
                        offset=tuple(o / picture.factor for o in candidate_view.offset),
                    )
                    save_image(args.out / image_path, npr_drawing(library, base + placed, candidate_view, shape)[0])
                    shortlist.append({"id": candidate_id, "image": image_path, "placements": rows})
                    count = exact(library, placed, expected, opening)
                    candidate_scores[candidate_id] = count
                    if count == len(expected) == len(placed):
                        correct.append(candidate_id)
                examples.append({
                    "id": example_id, "page": panel["page"], "images": files,
                    "base": as_rows(base), "new_parts": parts,
                    "proposal": proposal, "candidates": shortlist,
                })
                anchor = base or expected[:1]
                coverage = []
                for p, c, m in expected[1 if opening else 0:]:
                    poses = [(p, c, candidate["matrix"]) for candidate in candidates(library, p, anchor)]
                    coverage.append({
                        "part": p, "colour": c, "count": len(poses),
                        "contains_expected": any(exact_flags(library, [pose], [(p, c, m)])[0] for pose in poses),
                    })
                labels.append({
                    "id": example_id, "opening": opening, "expected": as_rows(expected),
                    "expected_action": "accept" if complete else "choose" if correct else "revise",
                    "proposal_exact": n, "proposal_count": len(result.placed),
                    "solver_status": result.status, "connector_candidate_coverage": coverage,
                    "candidate_exact": candidate_scores, "correct_candidates": correct,
                    "best_retained_exact": max([n, *candidate_scores.values()]),
                })
                print(f"{example_id}: {n}/{len(expected)} exact, {result.status}", flush=True)
    write_json(args.out / "inputs.json", examples)
    write_json(args.out / "labels.json", labels)
    write_json(args.out / "provenance.json", {
        "set": "40812", "split": "development only", "teacher_forced": True,
        "pdf_sha256": pdf_hash, "extract_sha256": sha256(args.extract),
        "hand_key_sha256": sha256(args.key), "key_source": "Claude's booklet reconstruction",
    })


def score(folder, predictions_path):
    examples = {row["id"]: row for row in json.loads((folder / "inputs.json").read_text())}
    labels = {row["id"]: row for row in json.loads((folder / "labels.json").read_text())}
    predictions = json.loads(predictions_path.read_text())
    if not labels or examples.keys() != labels.keys() or predictions.keys() != labels.keys():
        raise ValueError("Predictions must contain exactly one action per example ID")
    total = complete = 0
    for name, label in labels.items():
        reply = predictions[name]
        if reply["action"] == "accept":
            rows = examples[name]["proposal"]
        elif reply["action"] == "choose":
            alternatives = {option["id"]: option["placements"] for option in examples[name]["candidates"]}
            if reply["candidate"] not in alternatives:
                raise ValueError(f"{name}: unknown candidate {reply['candidate']}")
            rows = alternatives[reply["candidate"]]
        elif reply["action"] == "revise":
            rows = reply["placements"]
        else:
            raise ValueError(f"{name}: expected accept, choose or revise")
        placed, expected = as_parts(rows), as_parts(label["expected"])
        for part, colour, matrix in placed:
            if matrix.shape != (4, 4) or not np.isfinite(matrix).all():
                raise ValueError(f"{name}: invalid matrix for {part}/{colour}")
            rotation = matrix[:3, :3]
            if (not np.allclose(matrix[3], [0, 0, 0, 1]) or
                    not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-4) or
                    not np.isclose(np.linalg.det(rotation), 1, atol=1e-4)):
                raise ValueError(f"{name}: placement for {part}/{colour} is not rigid")
        count = exact(lib(), placed, expected, label["opening"])
        total += count
        complete += count == len(expected) == len(placed)
        print(f"{name}: {count}/{len(expected)} exact, {len(placed)} submitted")
    expected_count = sum(len(row["expected"]) for row in labels.values())
    print(f"{total}/{expected_count} exact placements, {complete}/{len(labels)} exact steps")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export")
    for name in ("pdf", "extract", "key", "out"):
        export.add_argument(f"--{name}", type=Path, required=True)
    evaluate = commands.add_parser("score")
    evaluate.add_argument("folder", type=Path)
    evaluate.add_argument("predictions", type=Path)
    args = parser.parse_args()
    if args.command == "export":
        replay(args)
    else:
        score(args.folder, args.predictions)


if __name__ == "__main__":
    main()
