#!/usr/bin/env python3
"""Train the learned seam ranker.

Given a native candidate placement at a graft seam, predict whether adding it
reconnects the two modules with zero overlaps. The native engine produced the
labels (`car8.seam_dataset`); this model learns to rank unseen candidates.

Usage:
  python -m brickgen.seam_ranker --data .cache/brickgen/seam_dataset.npz \
      --out .cache/brickgen/seam_ranker.pt --epochs 300
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

DATA_ROOT = Path("/Users/mac/Projects/BrickMotion-Data")
VOCAB_PATH = DATA_ROOT / "brickgen" / "corpus_v3" / "vocab.json"
DEFAULT_DATA = Path(__file__).resolve().parents[2] / ".cache" / "brickgen" / "seam_dataset.npz"
DEFAULT_OUT = Path(__file__).resolve().parents[2] / ".cache" / "brickgen" / "seam_ranker.pt"

# Numeric columns after part_id, color.
NUMERIC = ["cx", "cy", "cz_rel", "sx", "sy", "sz", "mates", "host_side", "dist_a", "dist_b", "base_groups"]


class SeamRanker(nn.Module):
    def __init__(self, n_parts: int, n_colors: int = 256, dim: int = 64):
        super().__init__()
        self.part_emb = nn.Embedding(n_parts + 1, 32)
        self.color_emb = nn.Embedding(n_colors, 16)
        self.mlp = nn.Sequential(
            nn.Linear(32 + 16 + len(NUMERIC), dim),
            nn.LayerNorm(dim),
            nn.SiLU(),
            nn.Dropout(0.10),
            nn.Linear(dim, dim // 2),
            nn.SiLU(),
            nn.Linear(dim // 2, 1),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        part = x[:, 0].long().clamp(0, self.part_emb.num_embeddings - 1)
        color = x[:, 1].long().clamp(0, self.color_emb.num_embeddings - 1)
        num = x[:, 2:]
        h = torch.cat([self.part_emb(part), self.color_emb(color), num], dim=-1)
        return self.mlp(h).squeeze(-1)


def _auc(y: np.ndarray, s: np.ndarray) -> float:
    order = np.argsort(s)
    y = y[order]
    pos = int(y.sum())
    neg = len(y) - pos
    if pos == 0 or neg == 0:
        return 0.5
    ranks = np.arange(1, len(y) + 1)
    return float((ranks[y > 0.5].sum() - pos * (pos + 1) / 2) / (pos * neg))


def train(data: Path, out: Path, epochs: int = 300, lr: float = 1e-3, batch: int = 512, val_frac: float = 0.15) -> dict:
    d = np.load(data)
    X = d["X"].astype(np.float32)
    y = (d["y"] > 0.5).astype(np.float32)
    n = len(X)
    rng = np.random.default_rng(0)
    perm = rng.permutation(n)
    n_val = max(256, int(n * val_frac))
    val_idx, tr_idx = perm[:n_val], perm[n_val:]
    Xtr, ytr = torch.from_numpy(X[tr_idx]), torch.from_numpy(y[tr_idx])
    Xva, yva = torch.from_numpy(X[val_idx]), torch.from_numpy(y[val_idx])

    vocab = json.loads(VOCAB_PATH.read_text())
    model = SeamRanker(len(vocab["parts"]))
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    pos = float(ytr.sum())
    neg = float(len(ytr) - pos)
    pos_weight = torch.tensor([max(neg / max(pos, 1.0), 1.0)])
    loss_fn = nn.BCEWithLogitsLoss(pos_weight=pos_weight)

    best_auc, best_state, history = -1.0, None, []
    for ep in range(epochs):
        model.train()
        idx = torch.randperm(len(Xtr))
        total = 0.0
        for i in range(0, len(idx), batch):
            sel = idx[i : i + batch]
            opt.zero_grad()
            logits = model(Xtr[sel])
            loss = loss_fn(logits, ytr[sel])
            loss.backward()
            opt.step()
            total += float(loss) * len(sel)
        model.eval()
        with torch.no_grad():
            va_logits = model(Xva)
            va_loss = float(F.binary_cross_entropy_with_logits(va_logits, yva).item())
            probs = torch.sigmoid(va_logits).numpy()
        auc = _auc(yva.numpy(), probs)
        acc = float(((probs > 0.5) == (yva.numpy() > 0.5)).mean())
        history.append({"epoch": ep, "train_loss": total / max(len(Xtr), 1), "val_loss": va_loss, "auc": auc, "acc": acc})
        if auc > best_auc:
            best_auc = auc
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
        if ep % 25 == 0 or ep == epochs - 1:
            print(f"ep {ep:3d} train={total/max(len(Xtr),1):.4f} val={va_loss:.4f} auc={auc:.4f} acc={acc:.3f}", flush=True)

    model.load_state_dict(best_state)
    out.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "state": best_state,
            "n_parts": len(vocab["parts"]),
            "numeric": NUMERIC,
            "auc": best_auc,
            "history": history,
        },
        out,
    )
    summary = {"rows": int(n), "positives": int(y.sum()), "val_auc": best_auc, "export": str(out)}
    print(json.dumps(summary, indent=2), flush=True)
    return summary


def load(path: Path = DEFAULT_OUT):
    st = torch.load(path, map_location="cpu", weights_only=False)
    model = SeamRanker(st["n_parts"])
    model.load_state_dict(st["state"])
    model.eval()
    return model, st


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--epochs", type=int, default=300)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--batch", type=int, default=512)
    a = ap.parse_args()
    train(a.data, a.out, a.epochs, a.lr, a.batch)


if __name__ == "__main__":
    main()
