#!/usr/bin/env python3
"""Learn the graft: use the trained seam ranker to stitch two modules.

This is the inference half of `brickgen.seam_ranker`. It never hard-codes a bridge:
it asks the native solver for legal placements at the seam, scores each one with the
learned model, adds the best candidates that reconnect the halves, and re-checks with
the native engine until the assembly is one group or no candidate helps.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import torch

from brickgen.corpus import strip_stem
from brickgen.geometry import canonicalize_poses
from brickgen.native import BrickGenNative
from brickgen.seam_ranker import load as load_ranker
from car8.seam_dataset import BRIDGE_PARTS, VOCAB_PATH, _bbox_dist
from moc_architect.motifs import detect_model_canonical_axes

RESTORE_X = np.array(
    [[0.0, 0.0, 1.0, 0.0], [0.0, 1.0, 0.0, 0.0], [-1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]]
)


def _load(path: Path, eng: BrickGenNative):
    d = eng.load_model(path, check_overlaps=False, check_stability=False)
    if not d.get("ok") or not d.get("pieces"):
        raise RuntimeError(f"could not load {path}")
    ps = d["pieces"]
    names = [strip_stem(p["part"]) for p in ps]
    colors = [int(p["color"]) for p in ps]
    mats = np.array([p["matrix"] for p in ps], dtype=np.float64).reshape(-1, 4, 4)
    lbs = np.array([p["local_bbox"] for p in ps], dtype=np.float32)
    long_axis, _ = detect_model_canonical_axes(names, colors, mats)
    cmats, wb = canonicalize_poses(mats, lbs, force_upright=True)
    la2, fs2 = detect_model_canonical_axes(names, colors, cmats)
    if la2 == 2 and fs2 > 0:
        flip = np.diag([-1.0, 1.0, -1.0, 1.0])
        cmats = flip[None] @ cmats
        cmats, wb = canonicalize_poses(cmats, lbs, force_upright=True)
    from collections import Counter
    body = Counter(c for c in colors if c not in (36, 46, 47, 57, 41, 42) and c != 40)
    return names, colors, cmats, wb, (body.most_common(1)[0][0] if body else 0), long_axis


def _world(eng: BrickGenNative, names, colors, mats):
    eng.reset()
    idx = [eng.add(n, c, m) for n, c, m in zip(names, colors, mats)]
    return idx


def _seam_plane(bbox: np.ndarray) -> float:
    order = np.argsort(bbox[:, 2])
    lo = bbox[order, 2]
    hi = bbox[order, 5]
    best_gap, best_plane = -1.0, 0.0
    run_hi = hi[order[0]]
    for k in range(1, len(order)):
        gap = lo[k] - run_hi
        if gap > best_gap:
            best_gap = gap
            best_plane = 0.5 * (run_hi + lo[k])
        run_hi = max(run_hi, hi[order[k]])
    if best_gap < 4.0:
        best_plane = float(np.median(bbox[:, 2:6:3]))
    return best_plane


def graft(path: Path, out: Path, ckpt: Path, max_add: int = 40, max_hosts: int = 36, max_cand: int = 192, restore_x: bool = True, plane_override: float | None = None):
    model, st = load_ranker(ckpt)
    vocab = json.loads(VOCAB_PATH.read_text())
    part_to_id = {p: i for i, p in enumerate(vocab["parts"])}
    eng = BrickGenNative(use_studio=True)
    names, colors, mats, bb, body, long_axis = _load(path, eng)
    plane = float(plane_override) if plane_override is not None else _seam_plane(bb)
    idx = _world(eng, names, colors, mats)
    base = eng.check()
    print(f"loaded {len(names)} parts | groups={base.groups} overlaps={base.overlaps} | seam plane z={plane:.1f}", flush=True)
    if base.groups == 1:
        print("already one group")
        return

    added = []
    for step in range(max_add):
        a_boxes = np.array([b for b in bb if 0.5 * (b[2] + b[5]) < plane], dtype=np.float32)
        b_boxes = np.array([b for b in bb if 0.5 * (b[2] + b[5]) >= plane], dtype=np.float32)
        host_rows = sorted(((abs(0.5 * (b[2] + b[5]) - plane), i) for i, b in enumerate(bb)))
        hosts = np.array([idx[i] for _, i in host_rows[:max_hosts]], dtype=np.int32)

        scored = []
        for stem in BRIDGE_PARTS:
            pid = part_to_id.get(stem)
            if pid is None:
                continue
            cand = eng.candidates(stem, hosts=hosts, max_out=max_cand, filter_collisions=True)
            mats_c = cand.get("matrices")
            if mats_c is None or len(mats_c) == 0:
                continue
            bbs = cand["bboxes"]
            for k in range(len(mats_c)):
                b = bbs[k]
                if b[4] > 0.5:
                    continue
                cx, cy, cz = 0.5 * (b[0] + b[3]), 0.5 * (b[1] + b[4]), 0.5 * (b[2] + b[5])
                host_wi = int(cand["hosts"][k])
                host_side = 0.0 if host_wi < len(bb) and bb[host_wi][2] < plane else 1.0
                feats = [
                    float(pid), float(body),
                    cx / 20.0, cy / 20.0, (cz - plane) / 20.0,
                    (b[3] - b[0]) / 20.0, (b[4] - b[1]) / 20.0, (b[5] - b[2]) / 20.0,
                    float(cand["mates"][k]) / 8.0, host_side,
                    _bbox_dist(b, a_boxes) / 100.0, _bbox_dist(b, b_boxes) / 100.0,
                    float(base.groups) / 10.0,
                ]
                scored.append((stem, b, mats_c[k], feats))
        if not scored:
            print("no candidates")
            break
        X = torch.tensor([s[3] for s in scored], dtype=torch.float32)
        with torch.no_grad():
            probs = torch.sigmoid(model(X)).numpy()
        order = np.argsort(-probs)
        improved = False
        for j in order[:60]:
            stem, b, mat, _ = scored[int(j)]
            eng.add(stem, body, mat)
            chk = eng.check()
            if chk.groups < base.groups and chk.overlaps == 0:
                base = chk
                names.append(stem)
                colors.append(body)
                mats = np.concatenate([mats, mat[None]], axis=0)
                bb = np.concatenate([bb, b[None]], axis=0)
                idx = list(range(len(names)))
                added.append((stem, float(probs[int(j)])))
                print(f"  + {stem} p={probs[int(j)]:.3f} -> groups={base.groups} overlaps={base.overlaps}", flush=True)
                improved = True
                break
            eng.pop()
        if not improved:
            print("no candidate improved connectivity")
            break
        if base.groups == 1:
            break

    # Rebuild the final world from the kept parts for a clean write.
    final_mats = mats.copy()
    if restore_x and long_axis == 0:
        for i in range(len(final_mats)):
            final_mats[i] = RESTORE_X @ final_mats[i]
        lo = np.array([0.0, 0.0, 0.0])
        hi = np.array([0.0, 0.0, 0.0])
        # recompute extents for recentering from the rotated translations
        pts = final_mats[:, :3, 3]
        lo, hi = pts.min(0), pts.max(0)
        dx = -0.5 * (round((lo[0] + hi[0]) / 20.0) * 20.0)
        dz = -0.5 * (round((lo[2] + hi[2]) / 20.0) * 20.0)
        for i in range(len(final_mats)):
            final_mats[i][0, 3] += dx
            final_mats[i][2, 3] += dz

    lines = [f"0 FILE {out.stem}", "0 Name: learned_graft", "0 Author: BrickMotion", ""]
    for n, c, m in zip(names, colors, final_mats):
        vals = " ".join(f"{v:.6f}" for v in (m[0, 3], m[1, 3], m[2, 3], m[0, 0], m[0, 1], m[0, 2], m[1, 0], m[1, 1], m[1, 2], m[2, 0], m[2, 1], m[2, 2]))
        lines.append(f"1 {c} {vals} {n}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n")

    chk = BrickGenNative(use_studio=True).load_model(out, check_overlaps=True, check_stability=True)
    report = {k: chk.get(k) for k in ("n_pieces", "overlaps", "groups", "stands", "unsupported", "tipping", "margin")}
    report["added"] = added
    print(json.dumps(report, indent=2)[:1500], flush=True)
    return report


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--ckpt", type=Path, default=Path(__file__).resolve().parents[2] / ".cache" / "brickgen" / "seam_ranker.pt")
    ap.add_argument("--max-add", type=int, default=40)
    ap.add_argument("--no-restore-x", action="store_true")
    ap.add_argument("--plane", type=float, default=None, help="Seam plane along the canonical Z axis (default: largest gap)")
    a = ap.parse_args()
    graft(a.input, a.out, a.ckpt, a.max_add, restore_x=not a.no_restore_x, plane_override=a.plane)


if __name__ == "__main__":
    main()
