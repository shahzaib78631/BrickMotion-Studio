"""Compare an exported portrait against an OMR model, registering on the round plates."""
import argparse
from collections import Counter
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from booklet_mpd.solver.mepnet import flatten, parse_mpd
from booklet_mpd.solver.render import mesh
from assembly_model.ldraw import load_library


def pieces(path):
    # OMR embeds some parts as .dat subfiles. Treat these as physical parts.
    files = {k:v for k,v in parse_mpd(path.read_text()).items() if k.endswith(".ldr")}
    return [(p.split(" - ")[-1], c, m) for p,c,m in flatten(files, next(iter(files)), np.eye(4))]


def compare(predicted, expected):
    face = {"6141", "98138"}
    def face_entries(model):
        selected = [(c, m[:3, 3]) for p,c,m in model if p in face]
        return np.array([c for c,_ in selected]), np.array([pos for _,pos in selected])

    colours, xyz = face_entries(predicted)
    ref_colours, ref_xyz = face_entries(expected)
    # Some reference authors mirror the chart. Record that explicitly and
    # report the best proper rotation separately from a mirrored comparison.
    centre = (xyz.min(axis=0) + xyz.max(axis=0)) / 2
    ref_centre = (ref_xyz.min(axis=0) + ref_xyz.max(axis=0)) / 2
    targets = {tuple(np.round(pos, 3)): c for pos,c in zip(ref_xyz, ref_colours)}
    turn = np.array([[0,0,-1],[0,1,0],[1,0,0]])
    frames = []
    for flip in (1, -1):
        for k in range(4):
            transform = np.linalg.matrix_power(turn, k) @ np.diag([1,1,flip])
            placed = (xyz - centre) @ transform.T + ref_centre
            hits = sum(targets.get(tuple(pos)) == c for pos,c in zip(np.round(placed,3), colours))
            frames.append((int(hits), flip, transform))
    hits, flip, transform = max(frames, key=lambda item: item[0])
    delta = ref_centre - transform @ centre
    truth = {(p, c, tuple(np.round(m[:3,3], 3))): m for p,c,m in expected}
    lib = load_library(str(ROOT / "public/ldraw"))
    centres_matched = 0
    misses = Counter()
    shapes = {}

    def shape(part, matrix):
        key = (part, tuple(matrix[:3,:3].ravel()))
        if key not in shapes:
            points = mesh(lib, part).reshape(-1, 3) @ matrix[:3,:3].T
            shapes[key] = np.unique(np.round(points, 3), axis=0)
        return shapes[key]

    for p,c,m in predicted:
        other = truth.pop((p, c, tuple(np.round(transform @ m[:3,3] + delta, 3))), None)
        centres_matched += other is not None
        aligned = m.copy()
        aligned[:3,:3] = transform @ m[:3,:3]
        if other is None or not np.array_equal(shape(p, aligned), shape(p, other)):
            misses[p] += 1
    return {"predicted": len(predicted), "reference": len(expected),
            "part_colour_and_centre_matches": centres_matched, "face_colours_matched": hits, "mirrored_reference": flip == -1,
            "proper_rotation_face_matches": max(n for n,f,_ in frames if f == 1),
            "matched": len(predicted) - sum(misses.values()), "misses": dict(misses)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    import json
    print(json.dumps(compare(pieces(args.model), pieces(args.reference))))
