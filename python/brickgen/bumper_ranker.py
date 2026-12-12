#!/usr/bin/env python3
"""Train the learned front-bumper graft ranker.

Scores a rigid bumper placement (driven by a native mount pose) as valid when the
whole module attaches without adding overlaps or disconnected groups. Labels come
from `car8.bumper_dataset`; inference is `car8.learned_bumper_graft`.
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
DEFAULT_DATA = Path(__file__).resolve().parents[2] / ".cache" / "brickgen" / "bumper_dataset.npz"
DEFAULT_OUT = Path(__file__).resolve().parents[2] / ".cache" / "brickgen" / "bumper_ranker.pt"

NUMERIC = ["tx", "ty", "tz", "rot24", "module_size", "mates", "body_span", "module_n", "palette_match"]


class BumperRanker(nn.Module):
    def __init__(self, n_parts: int = 5536, dim: int = 64):
        super().__init__()
        self.part_emb = nn.Embedding(n_parts + 1, 32)
        self.color_emb = nn.Embedding(256, 16)
        self.trunk = nn.Sequential(
            nn.Linear(32 + 16 + 16 + len(NUMERIC), dim),
            nn.LayerNorm(dim),
            nn.SiLU(),
            nn.Dropout(0.10),
            nn.Linear(dim, dim // 2),
            nn.SiLU(),
        )
        self.head_valid = nn.Linear(dim // 2, 1)
        self.head_fit = nn.Linear(dim // 2, 1)
        self.head_shift = nn.Linear(dim // 2, 9)

    def forward(self, x: torch.Tensor):
        part = x[:, 0].long().clamp(0, self.part_emb.num_embeddings - 1)
        module_color = x[:, 1].long().clamp(0, 255)
        body_color = x[:, 2].long().clamp(0, 255)
        num = x[:, 3:]
        h = torch.cat([self.part_emb(part), self.color_emb(module_color), self.color_emb(body_color), num], dim=-1)
        z = self.trunk(h)
        return self.head_valid(z).squeeze(-1), self.head_fit(z).squeeze(-1), self.head_shift(z)


def _auc(y: np.ndarray, s: np.ndarray) -> float:
    order = np.argsort(s)
    y = y[order]
    pos, neg = int(y.sum()), int(len(y) - y.sum())
    if pos == 0 or neg == 0:
        return 0.5
    ranks = np.arange(1, len(y) + 1)
    return float((ranks[y > 0.5].sum() - pos * (pos + 1) / 2) / (pos * neg))


def train(data: Path, out: Path, epochs: int = 400, lr: float = 1e-3, batch: int = 128, val_frac: float = 0.2) -> dict:
    d = np.load(data)
    X = d["X"].astype(np.float32)
    y = (d["y"] > 0.5).astype(np.float32)
    fit = d["fit"].astype(np.float32) if "fit" in d.files else np.zeros(len(X), dtype=np.float32)
    shift = d["shift"].astype(np.int64) if "shift" in d.files else np.full(len(X), 4, dtype=np.int64)
    n = len(X)
    rng = np.random.default_rng(0)
    perm = rng.permutation(n)
    n_val = max(16, int(n * val_frac))
    val_idx, tr_idx = perm[:n_val], perm[n_val:]
    Xtr, ytr = torch.from_numpy(X[tr_idx]), torch.from_numpy(y[tr_idx])
    Xva, yva = torch.from_numpy(X[val_idx]), torch.from_numpy(y[val_idx])
    ftr, str_ = torch.from_numpy(fit[tr_idx]), torch.from_numpy(shift[tr_idx])
    fva = torch.from_numpy(fit[val_idx])
    vocab = json.loads(VOCAB_PATH.read_text())
    model = BumperRanker(len(vocab["parts"]))
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    pos, neg = float(ytr.sum()), float(len(ytr) - ytr.sum())
    loss_fn = nn.BCEWithLogitsLoss(pos_weight=torch.tensor([max(neg / max(pos, 1.0), 1.0)]))
    best_auc, best_state, history = -1.0, None, []
    for ep in range(epochs):
        model.train()
        idx = torch.randperm(len(Xtr))
        total = 0.0
        for i in range(0, len(idx), batch):
            sel = idx[i : i + batch]
            opt.zero_grad()
            valid, fit_pred, shift_logits = model(Xtr[sel])
            loss = loss_fn(valid, ytr[sel]) + 0.5 * F.mse_loss(fit_pred, ftr[sel]) + 0.3 * F.cross_entropy(shift_logits, str_[sel])
            loss.backward()
            opt.step()
            total += float(loss.detach()) * len(sel)
        model.eval()
        with torch.no_grad():
            valid, fit_pred, shift_logits = model(Xva)
            probs = torch.sigmoid(valid).numpy()
        auc = _auc(yva.numpy(), probs)
        acc = float(((probs > 0.5) == (yva.numpy() > 0.5)).mean())
        fit_mae = float(torch.abs(fit_pred - fva).mean().item())
        shift_acc = float((shift_logits.argmax(-1) == torch.from_numpy(shift[val_idx])).float().mean().item())
        history.append({"epoch": ep, "train_loss": total / max(len(Xtr), 1), "auc": auc, "acc": acc, "fit_mae": fit_mae, "shift_acc": shift_acc})
        if auc > best_auc:
            best_auc = auc
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
        if ep % 50 == 0 or ep == epochs - 1:
            print(f"ep {ep:3d} train={total/max(len(Xtr),1):.4f} auc={auc:.4f} acc={acc:.3f} fit_mae={fit_mae:.3f} shift={shift_acc:.3f}", flush=True)
    model.load_state_dict(best_state)
    out.parent.mkdir(parents=True, exist_ok=True)
    torch.save({"state": best_state, "n_parts": len(vocab["parts"]), "numeric": NUMERIC, "auc": best_auc, "history": history}, out)
    summary = {"rows": int(n), "positives": int(y.sum()), "val_auc": best_auc, "fit_mae": fit_mae, "shift_acc": shift_acc, "export": str(out)}
    print(json.dumps(summary, indent=2), flush=True)
    return summary


def load(path: Path = DEFAULT_OUT):
    st = torch.load(path, map_location="cpu", weights_only=False)
    model = BumperRanker(st["n_parts"])
    model.load_state_dict(st["state"])
    model.eval()
    return model, st


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--epochs", type=int, default=400)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--batch", type=int, default=128)
    a = ap.parse_args()
    train(a.data, a.out, a.epochs, a.lr, a.batch)


if __name__ == "__main__":
    main()
