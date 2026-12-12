"""Independently compare an exported MPD with an LDraw reference after inference."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from assembly_model.ldraw import load_library
from booklet_mpd.solver.evaluate import aligned
from booklet_mpd.solver.mepnet import flatten, parse_mpd


def pieces(path, set_number):
    files = parse_mpd(path.read_text())
    root = next(iter(files))
    # OMR can embed a complete part as '<set> - <part>.dat'. Preserve its
    # identity instead of recursively counting its constituent primitives.
    assemblies = {name: body for name, body in files.items() if not name.endswith(".dat")}
    return [(p.removeprefix(set_number + " - "), c, m)
            for p, c, m in flatten(assemblies, root, np.eye(4))]


def puzzle_stacks(model):
    stacks = defaultdict(list)
    for part, colour, matrix in model:
        stacks[tuple(np.round(matrix[[0, 2], 3], 3))].append((part, colour, matrix))
    result = Counter()
    for group in stacks.values():
        group.sort(key=lambda item: -item[2][1, 3])
        inverse = np.linalg.inv(group[0][2])
        # Preserve the entire relative rotation and position of every member.
        key = tuple((p, c, tuple(np.round((inverse @ m)[:3].ravel(), 3))) for p,c,m in group)
        result[key] += 1
    return result


def verify(pred_path, ref_path, number):
    pred, ref = (pieces(p, number) for p in (pred_path, ref_path))
    if number == "10885":
        matches = puzzle_stacks(pred) & puzzle_stacks(ref)
        correct = sum(len(stack)*count for stack, count in matches.items())
        detail = {"complete_animals": sum(matches.values()), "comparison": "relative poses within each independent animal"}
    else:
        lib = load_library(str(ROOT / "public/ldraw"))
        _, correct = aligned(lib, pred, ref)
        detail = {"comparison": "whole-model rigid registration and mesh comparison"}
    return {"set": number, "predicted_parts": len(pred), "reference_parts": len(ref),
            "correct_parts": int(correct), "pass": bool(pred) and len(pred) == len(ref) == correct,
            "model_sha256": hashlib.sha256(pred_path.read_bytes()).hexdigest(),
            "reference_sha256": hashlib.sha256(ref_path.read_bytes()).hexdigest(), **detail}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--set", required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    result = verify(args.model, args.reference, args.set)
    body = json.dumps(result, indent=2)
    if args.report:
        args.report.write_text(body + "\n")
    print(body)
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
