#!/usr/bin/env python3
"""Evaluate pose-conditioned heuristic label prediction on untouched part identities."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from .affordance import CAPABILITIES
from .affordance_experiments import DEFAULT_OUT as DATA_DIR, EXPERIMENT_SCHEMA, HELDOUT

CAPS = CAPABILITIES
DEFAULT_DATA = DATA_DIR / "experiments.npz"
DEFAULT_OUT = DATA_DIR / "affordance_net.pt"


class AffordanceNet(nn.Module):
    def __init__(self, n_in: int, n_out: int = len(CAPS), dim: int = 128):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(n_in, dim), nn.LayerNorm(dim), nn.SiLU(), nn.Dropout(0.15),
            nn.Linear(dim, dim), nn.LayerNorm(dim), nn.SiLU(), nn.Dropout(0.15),
            nn.Linear(dim, dim // 2), nn.SiLU(),
            nn.Linear(dim // 2, n_out),
        )

    def forward(self, x):
        return self.net(x)


def _fit(Xtr, Ytr, Xva, Yva, epochs, lr=1e-3, batch=256):
    model = AffordanceNet(Xtr.shape[1])
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    pos = Ytr.sum(0)
    weight = ((len(Ytr) - pos) / pos.clamp(min=1)).clamp(0.5, 8.0)
    best, best_state = -1.0, None
    for _ in range(epochs):
        model.train()
        idx = torch.randperm(len(Xtr))
        for i in range(0, len(idx), batch):
            sel = idx[i:i + batch]
            opt.zero_grad()
            loss = F.binary_cross_entropy_with_logits(model(Xtr[sel]), Ytr[sel], pos_weight=weight)
            loss.backward()
            opt.step()
        model.eval()
        with torch.no_grad():
            p = torch.sigmoid(model(Xva)).numpy()
            f1 = _report(p, Yva.numpy())["macro_f1"]
        if f1 > best:
            best, best_state = f1, {k: v.detach().clone() for k, v in model.state_dict().items()}
    model.load_state_dict(best_state)
    return model


def _report(pred: np.ndarray, y: np.ndarray) -> dict:
    predicted, expected = pred > 0.5, y > 0.5
    support = expected.sum(axis=0)
    tp = (predicted & expected).sum(axis=0)
    denominator = support + predicted.sum(axis=0)
    scores = [float(2 * correct / total) if actual else None
              for actual, correct, total in zip(support, tp, denominator)]
    supported = [score for score in scores if score is not None]
    return {
        **dict(zip(CAPS, [round(score, 3) if score is not None else None for score in scores])),
        "label_support": dict(zip(CAPS, support.tolist())),
        "macro_f1": float(np.mean(supported)) if supported else 0.0,
        "exact_match": float((predicted == expected).all(axis=1).mean()),
    }


def _baseline(ytr: np.ndarray, yte: np.ndarray) -> dict:
    patterns, counts = np.unique(ytr, axis=0, return_counts=True)
    return _report(np.broadcast_to(patterns[counts.argmax()], yte.shape), yte)


def _nearest_descriptor(Xtr: np.ndarray, Ytr: np.ndarray, Xte: np.ndarray) -> np.ndarray:
    center = Xtr.mean(axis=0)
    scale = Xtr.std(axis=0)
    scale[scale < 1e-6] = 1
    reference = (Xtr - center) / scale
    query = (Xte - center) / scale
    reference_square = np.square(reference).sum(axis=1)
    nearest = []
    for start in range(0, len(query), 128):
        block = query[start:start + 128]
        # The query norm is constant across the reference rows for each query.
        distance = reference_square - 2 * (block @ reference.T)
        nearest.extend(distance.argmin(axis=1))
    return Ytr[nearest]


def split_parts(parts: list[str], candidate: np.ndarray, host: np.ndarray, heldout: list[str]):
    """Exclude test and validation identities from training in both connector roles."""
    test_ids = [parts.index(part) for part in heldout]
    remaining = sorted(set(range(len(parts))) - set(test_ids))
    if not test_ids or len(remaining) < 2:
        raise ValueError("The split needs held-out identities and at least two development identities")
    rng = np.random.default_rng(0)
    validation_ids = rng.permutation(remaining)[:max(1, len(remaining) // 5)]
    test = np.isin(candidate, test_ids) | np.isin(host, test_ids)
    validation = ~test & (np.isin(candidate, validation_ids) | np.isin(host, validation_ids))
    training = ~(test | validation)
    if not (training.any() and validation.any() and test.any()):
        raise ValueError("The selected identities leave an empty train, validation or test partition")
    return training, validation, test, [parts[i] for i in validation_ids]


def run(data: Path, out: Path, heldout: list[str] | None = None, *, epochs: int = 250) -> dict:
    if epochs < 1:
        raise ValueError("The number of epochs must be positive")
    with np.load(data, allow_pickle=False) as dataset:
        if ("schema" not in dataset.files or dataset["schema"].item() != EXPERIMENT_SCHEMA
                or dataset["capabilities"].tolist() != CAPS):
            raise ValueError("Dataset schema differs from the current experiment collector")
        X, Y = dataset["X"], dataset["Y"]
        parts, candidate, host = dataset["parts"].tolist(), dataset["cand"], dataset["host"]

    heldout = [part for part in HELDOUT if part in parts] if heldout is None else sorted(set(heldout))
    if missing := sorted(set(heldout) - set(parts)):
        raise ValueError(f"Held-out parts absent from dataset {missing}")
    tr, va, te, validation_parts = split_parts(parts, candidate, host, heldout)
    torch.manual_seed(0)
    model = _fit(torch.from_numpy(X[tr]), torch.from_numpy(Y[tr]),
                 torch.from_numpy(X[va]), torch.from_numpy(Y[va]), epochs=epochs)
    with torch.no_grad():
        predictions = torch.sigmoid(model(torch.from_numpy(X[te]))).numpy()
    held = _report(predictions, Y[te])
    held["baseline_majority"] = _baseline(Y[tr], Y[te])["macro_f1"]
    nearest = _nearest_descriptor(X[tr], Y[tr], X[te])
    held["baseline_nearest_shape_pose"] = _report(nearest, Y[te])["macro_f1"]
    unseen_candidates = np.isin(candidate[te], [parts.index(part) for part in heldout])
    if unseen_candidates.any():
        held["unseen_candidates"] = _report(predictions[unseen_candidates], Y[te][unseen_candidates])

    out.parent.mkdir(parents=True, exist_ok=True)
    torch.save({"state": model.state_dict(), "n_in": X.shape[1], "caps": CAPS, "schema": EXPERIMENT_SCHEMA}, out)
    summary = {
        "schema": EXPERIMENT_SCHEMA,
        "epochs": epochs, "seed": 0,
        "rows": {"train": int(tr.sum()), "validation": int(va.sum()), "test": int(te.sum())},
        "validation_parts": validation_parts, "heldout_parts": heldout,
        "heldout_part": held, "export": str(out),
    }
    (out.parent / "results.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--heldout", nargs="+", help="Dedicated test part IDs")
    ap.add_argument("--epochs", type=int, default=250)
    a = ap.parse_args()
    try:
        run(a.data, a.out, a.heldout, epochs=a.epochs)
    except (OSError, ValueError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
