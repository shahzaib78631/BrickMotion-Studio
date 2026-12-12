"""Fit a listwise placement ranker on real booklet crops, splitting by complete set."""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
from scipy.optimize import minimize
from scipy.special import logsumexp, softmax

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from booklet_mpd.solver.layout_ranker import design
from train_comparator_v2 import OUT_DIR, eligible_train_pool


def load(names):
    groups = []
    for name in names:
        path = OUT_DIR / f"{name}.npz"
        if not path.exists():
            continue
        with np.load(path) as data:
            patches, ids, scores, labels = (data[k] for k in ("X", "group", "score", "label"))
        for group in np.unique(ids):
            idx = ids == group
            target, = np.flatnonzero(labels[idx])
            groups.append((name, design(patches[idx], scores[idx]), target))
    return groups


def evaluate(groups, w):
    # Give tied candidates fractional credit irrespective of storage order.
    def hit(s, y):
        tied = np.isclose(s, s.max(), atol=1e-9, rtol=0)
        return float(tied[y]) / tied.sum()
    return {"sets": sorted({s for s, _, _ in groups}), "groups": len(groups),
            "geometry_top1": np.mean([hit(x[:, 0], y) for _, x, y in groups]),
            "trained_top1": np.mean([hit(x @ w, y) for _, x, y in groups])}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    tr, dv = eligible_train_pool()
    train, dev = load(tr), load(dv)
    if not train or not dev:
        raise ValueError("Harvest layout crops with train_comparator_v2.py first")
    scale = np.maximum(np.vstack([x - x.mean(axis=0) for _, x, _ in train]).std(axis=0), .01)
    rows = [(x / scale, y) for _, x, y in train]

    def objective(w):
        loss, grad = .5 * (w @ w), w.copy()
        for x, y in rows:
            logits = x @ w
            loss += logsumexp(logits) - logits[y]
            grad += softmax(logits) @ x - x[y]
        return loss, grad

    fit = minimize(objective, np.zeros_like(scale), jac=True, method="L-BFGS-B")
    if not fit.success:
        raise RuntimeError(fit.message)
    weights = fit.x / scale
    result = {"version": 1, "weights": weights.tolist(), "train": evaluate(train, weights),
              "dev": evaluate(dev, weights)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result["dev"]))


if __name__ == "__main__":
    main()
