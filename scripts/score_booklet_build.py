"""Grade an independently solved booklet MPD against a reviewed MPD.

Each completed item is moved once into its reference frame. Optional independent
sections are for booklets with separate builds, such as a pair of ornaments.
The reference is used exclusively in this scorer.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from assembly_model.ldraw import load_library
from booklet_mpd.score import exact_flags
from booklet_mpd.solver.evaluate import aligned
from booklet_mpd.solver.mepnet import flatten, parse_mpd
from booklet_mpd.truth import build_scoped_steps


def predicted_groups(path):
    """Use the explicit STEP boundaries of flat solver exports, including empty steps."""
    source = path.read_text()
    files = parse_mpd(source)
    root = next(iter(files), None)
    if root is None:
        raise ValueError(f"{path} has no MPD root")
    if len(files) > 1:
        numbered = {}
        current = None
        for line in source.splitlines():
            if line.startswith("0 FILE "):
                current = line[7:].strip().lower()
            elif line.startswith("0 // BRICKMOTION BOOKLET_STEP "):
                numbered.setdefault(current, []).append(int(line.split()[-1]))
        if numbered:
            groups = [[] for _ in range(max(n for rows in numbered.values() for n in rows))]
            for root_step in files[root]:
                for ref, colour, transform in root_step:
                    for i, number in enumerate(numbered[ref]):
                        step = files[ref][i] if i < len(files[ref]) else []
                        for part, c, matrix in step:
                            groups[number - 1].extend(flatten(files, part, transform @ matrix, colour if c == 16 else c))
            return groups
        return [case["added"] for case in build_scoped_steps(str(path))]
    groups = [
        [(part.removesuffix(".dat"), colour, matrix) for part, colour, matrix in step]
        for step in files[root]
    ]
    written_steps = sum(line.strip() == "0 STEP" for line in source.splitlines())
    groups.extend([] for _ in range(max(0, written_steps - len(groups))))
    return groups


def score_sections(library, predicted, reference, independent=False, by_step=False):
    sections = {}
    for index, step in enumerate(reference):
        name = step["file"] if independent else "complete assembly"
        sections.setdefault(name, []).append((index, step["added"]))
    if independent and len(predicted) > len(reference):
        raise ValueError("Independent-section scoring needs aligned step indexes")
    results = []
    for name, steps in sections.items():
        if independent or by_step:
            predicted_steps = [predicted[index] if index < len(predicted) else [] for index, _ in steps]
        else:
            predicted_steps = predicted
        expected = [part for _, step in steps for part in step]
        parts = [part for step in predicted_steps for part in step]
        moved, _ = aligned(library, parts, expected)
        flags = exact_flags(library, moved, expected)
        result = {"name": name, "parts": len(expected), "placed": len(parts), "exact": int(sum(flags))}
        if by_step:
            consumed = 0
            rows = []
            for (index, target), group in zip(steps, predicted_steps, strict=True):
                proposal = moved[consumed:consumed + len(group)]
                consumed += len(group)
                rows.append({
                    "step": index + 1, "parts": len(target), "placed": len(group),
                    "exact": int(sum(exact_flags(library, proposal, target))),
                })
            result["steps"] = rows
            result["first_divergence"] = next((r for r in rows if r["parts"] != r["placed"] or r["parts"] != r["exact"]), None)
        results.append(result)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mpd", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--independent-models", action="store_true")
    parser.add_argument("--by-step", action="store_true", help="the MPDs use the same booklet step indexes")
    parser.add_argument("--prefix", type=int, help="compare a published partial run with the same reference prefix")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.prefix is not None and (args.prefix < 1 or not args.by_step):
        parser.error("--prefix requires a positive count and --by-step")
    reference = build_scoped_steps(str(args.reference))
    predicted = predicted_groups(args.mpd)
    if args.prefix is not None:
        reference, predicted = reference[:args.prefix], predicted[:args.prefix]
    library = load_library(str(ROOT / "public/ldraw"))
    sections = score_sections(library, predicted, reference, args.independent_models, args.by_step)
    report = {
        "sections": sections, "exact": sum(s["exact"] for s in sections),
        "parts": sum(s["parts"] for s in sections), "placed": sum(len(step) for step in predicted),
    }
    exact = report["exact"] == report["parts"] == report["placed"] and bool(reference)
    report["exact_build"] = exact and args.prefix is None
    if args.prefix is not None:
        report["prefix_steps"] = args.prefix
        report["exact_prefix"] = exact and len(reference) == args.prefix
    output = json.dumps(report, indent=2) + "\n"
    if args.out:
        args.out.write_text(output)
    print(output, end="")


if __name__ == "__main__":
    main()
