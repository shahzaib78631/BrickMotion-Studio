#!/usr/bin/env python3
"""Record experimental shape descriptors and heuristic labels per native placement."""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path

import numpy as np

from moc_architect.catalog import PartCatalog
from brickgen.affordance import CAPABILITIES, Phi, classify, mesh_volume, surface_stats
from brickgen.native import BrickGenNative

REPO = Path(__file__).resolve().parents[2]
DEFAULT_OUT = REPO / ".cache" / "affordance" / "pose-v2"
EXPERIMENT_SCHEMA = "brickmotion.affordance-labels.v2"

DEFAULT_PARTS = [
    "3005", "3004", "3001", "3009", "3010", "3622", "2456",
    "3024", "3023", "3020", "3021", "3710", "3460",
    "3069b", "2431", "87079", "6636", "3070b",
    "54200", "85984", "3040b", "11477", "15068", "50950",
    "2412b", "15712", "36841", "99207", "99780", "87087", "4070",
    "3679", "30374", "63965", "20482", "85861", "18674", "2599",
    "3031", "3032", "3034", "3958", "91988", "4073", "6141", "98138", "4519",
]

# Held-out identities: never seen in training, evaluated only.
HELDOUT = ["2412b", "15068", "87087", "63965", "98138", "3958", "4519", "50950", "20482", "11477"]


def _local_tris(catalog, part: str) -> np.ndarray | None:
    try:
        t = catalog.local_triangles(part)
    except Exception:
        return None
    if t is None or not len(t):
        return None
    return np.asarray(t, dtype=np.float64).reshape(-1, 3, 3)


def _world(tris_local: np.ndarray, M: np.ndarray) -> np.ndarray:
    flat = tris_local.reshape(-1, 3)
    w = (M[:3, :3] @ flat.T).T + M[:3, 3]
    return w.reshape(-1, 3, 3)


def shape_features(catalog, part: str) -> np.ndarray:
    """Category-free shape descriptor: bbox ratios, volume, area, normal histogram."""
    bb = catalog.local_bbox(part)
    dims = np.maximum(bb[3:] - bb[:3], 1.0)
    t = _local_tris(catalog, part)
    if t is None:
        return np.zeros(13, dtype=np.float32)
    n, a, _ = surface_stats(t)
    tot = max(a.sum(), 1.0)
    hist = []
    for axis, sign in ((0, -1), (0, 1), (1, -1), (1, 1), (2, -1), (2, 1)):
        hist.append(float(a[(n[:, axis] * sign > 0.8)].sum()) / tot)
    vol = mesh_volume(t)
    area = float(a.sum())
    return np.array([
        dims[0] / 20.0, dims[1] / 8.0, dims[2] / 20.0,
        float(np.prod(dims)) / 20000.0,
        vol / 20000.0,
        area / 5000.0,
        vol / max(float(np.prod(dims)), 1.0),
        *hist,
    ], dtype=np.float32)


def placement_features(candidate_shape, host_shape, context, host_pose, candidate_pose) -> np.ndarray:
    """Include orientation and translation in the context's LDraw world axes."""
    return np.concatenate([
        candidate_shape, host_shape, context,
        host_pose[:3, :3].ravel(), candidate_pose[:3, :3].ravel(),
        (candidate_pose[:3, 3] - host_pose[:3, 3]) / 20.0,
    ]).astype(np.float32)


def _poses(catalog, host: str) -> list[np.ndarray]:
    bb = catalog.local_bbox(host)
    cx, cz = -0.5 * (bb[0] + bb[3]), -0.5 * (bb[2] + bb[5])
    out = []
    for yaw in (0, 90, 180, 270):
        c, s = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
        M = np.eye(4)
        M[0, 0], M[0, 2], M[2, 0], M[2, 2] = c, s, -s, c
        M[:3, 3] = M[:3, :3] @ np.array([cx, -float(bb[4]), cz])
        out.append(M)
    return out


def run(out_dir: Path, parts: list[str], max_cand: int = 6, max_experiments: int = 12000) -> dict:
    if max_cand < 1 or max_experiments < 1:
        raise ValueError("Candidate and experiment budgets must be positive")
    with closing(BrickGenNative(use_studio=True)) as eng:
        return _collect(eng, out_dir, parts, max_cand, max_experiments)


def _collect(eng, out_dir, parts, max_cand, max_experiments):
    catalog = PartCatalog(engine=eng)
    out_dir.mkdir(parents=True, exist_ok=True)

    local = {}
    feats = {}
    for p in parts:
        t = _local_tris(catalog, p)
        if t is None:
            continue
        local[p] = t
        feats[p] = shape_features(catalog, p)
    parts = list(dict.fromkeys(p for p in parts if p in local))
    print(f"usable parts: {len(parts)}", flush=True)

    X, Y = [], []
    cand_idx, host_idx = [], []
    dvol = []
    n_exp = 0
    contexts = {}
    # Interleave candidate order so an experiment cap spreads across all parts instead
    # of exhausting the first candidate (that made every shape feature constant).
    rng = np.random.default_rng(0)
    order = list(range(len(parts)))
    rng.shuffle(order)
    per_cand_cap = max(1, max_experiments // max(len(parts), 1))
    for ci in order:
        cand = parts[ci]
        candidate_volume = mesh_volume(local[cand])
        spent = 0
        for hi in rng.permutation(len(parts)):
            host = parts[hi]
            if host == cand or spent >= per_cand_cap:
                continue
            for yaw, pose in enumerate(_poses(catalog, host)):
                if n_exp >= max_experiments:
                    break
                eng.reset()
                eng.add(host, 0, pose)
                got = eng.candidates(cand, hosts=None, max_out=max_cand, filter_collisions=True)
                mats = got.get("matrices")
                if mats is None or len(mats) == 0:
                    continue
                if (host, yaw) not in contexts:
                    host_tris = _world(local[host], pose)
                    contexts[host, yaw] = (host_tris, Phi(host_tris, groups=1, overlaps=0))
                host_tris, base = contexts[host, yaw]
                for k in range(min(len(mats), max_cand)):
                    if n_exp >= max_experiments or spent >= per_cand_cap:
                        break
                    cand_tris = _world(local[cand], mats[k])
                    together = np.concatenate([host_tris, cand_tris], axis=0)
                    eng.reset()
                    eng.add(host, 0, pose)
                    eng.add(cand, 0, mats[k])
                    chk = eng.check()
                    if chk.pieces != 2 or chk.overlaps != 0 or chk.groups != 1:
                        continue
                    after = Phi(together, groups=chk.groups, overlaps=chk.overlaps, stands=chk.stands)
                    lab = classify(base, after, cand_volume=candidate_volume)
                    ctx = base.vector()
                    X.append(placement_features(feats[cand], feats[host], ctx, pose, mats[k]))
                    Y.append([lab[c] for c in CAPABILITIES])
                    dvol.append(lab["_d_vol"])
                    cand_idx.append(ci)
                    host_idx.append(hi)
                    n_exp += 1
                    spent += 1
        print(f"  cand {cand} | experiments={n_exp}", flush=True)

    if not X:
        raise ValueError("No connected, non-overlapping experiments were collected")
    Xa = np.array(X, dtype=np.float32)
    Ya = np.array(Y, dtype=np.float32)
    dv = np.array(dvol, dtype=np.float32)
    np.savez_compressed(
        out_dir / "experiments.npz", X=Xa, Y=Ya,
        schema=np.array(EXPERIMENT_SCHEMA), capabilities=np.array(CAPABILITIES),
        parts=np.array(parts), cand=np.array(cand_idx), host=np.array(host_idx),
        d_vol=dv,
    )
    summary = {
        "schema": EXPERIMENT_SCHEMA,
        "experiments": int(len(Xa)),
        "parts": len(parts),
        "heldout": [p for p in HELDOUT if p in parts],
        "label_rate": {c: round(float(Ya[:, i].mean()), 3) for i, c in enumerate(CAPABILITIES)},
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2), flush=True)
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--max-cand", type=int, default=6)
    ap.add_argument("--max-experiments", type=int, default=12000)
    a = ap.parse_args()
    run(a.out, DEFAULT_PARTS, a.max_cand, a.max_experiments)


if __name__ == "__main__":
    main()
