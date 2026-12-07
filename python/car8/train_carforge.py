#!/usr/bin/env python3
"""BrickMotion CarForge V4 — PyTorch Apple Silicon MPS Trainer for CarForge-Net & CarCritic-Net.

Trains two compact, real PyTorch neural networks locally on Apple Silicon MPS (or CUDA/CPU):
  1. CarForge-Net (`native/data/car8/models/carforge_net.pt`):
     Modality-invariant SwiGLU Residual Network + Hierarchical Chassis-Conditioned Multi-Head Decoder
     mapping ANY 512-d CLIP ViT-B/32 embedding (free-form Text OR uploaded Car Photo/Sketch!)
     to exact V4 CarSpec architecture, styling, tuning & LEGO colour distributions.
  2. CarCritic-Net (`native/data/car8/models/carcritic_net.pt`):
     Contrastive Visual Craftsmanship & Cross-Modal Alignment Critic trained on real high-SNOT
     human MOCs (`cars8`) + verified V4 builds to power closed-loop Neural Dream reranking.

Usage:
  python/.venv/bin/python python/car8/train_carforge.py --epochs 180
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA = Path("/Users/mac/Projects/BrickMotion-Data/car8_neural/dataset_v4.npz")
DEFAULT_META = Path("/Users/mac/Projects/BrickMotion-Data/car8_neural/dataset_v4_meta.json")
DEFAULT_MODEL_DIR = ROOT / "native" / "data" / "car8" / "models"


class SwiGLUResBlock(nn.Module):
    def __init__(self, dim: int, hidden: int, dropout: float = 0.15):
        super().__init__()
        self.norm = nn.LayerNorm(dim)
        self.w12 = nn.Linear(dim, hidden * 2)
        self.w3 = nn.Linear(hidden, dim)
        self.drop = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = self.norm(x)
        a, b = self.w12(h).chunk(2, dim=-1)
        h = F.silu(a) * b
        return x + self.drop(self.w3(self.drop(h)))


class CarForgeNet(nn.Module):
    """Multimodal CLIP (Text OR Photo) -> Hierarchical V4 Vehicle Blueprint Neural Network."""

    def __init__(self, head_dims: dict[str, int], width: int = 512, depth: int = 4, dropout: float = 0.18):
        super().__init__()
        self.head_dims = dict(head_dims)
        self.width = width
        self.depth = depth

        # Project 512-d L2-normalized CLIP vector + 2-d modality tag -> width
        self.in_proj = nn.Sequential(
            nn.Linear(512 + 2, width),
            nn.LayerNorm(width),
            nn.SiLU(),
        )
        self.blocks = nn.ModuleList([SwiGLUResBlock(width, int(width * 1.5), dropout=dropout) for _ in range(depth)])
        self.final_norm = nn.LayerNorm(width)

        # Stage 1: Platform / Stance heads (conditioned directly on latent h)
        self.stage1_keys = ["chassis", "wheelStyle", "wheelbase", "lift", "axles"]
        self.stage1_heads = nn.ModuleDict({k: nn.Linear(width, head_dims[k]) for k in self.stage1_keys})

        # Stage 2: Body Architecture heads (conditioned on h + chassis/wheelStyle context!)
        ctx1_dim = head_dims["chassis"] + head_dims["wheelStyle"]
        self.ctx1_proj = nn.Sequential(nn.Linear(ctx1_dim, 128), nn.SiLU())
        self.stage2_keys = ["front", "cabin", "rear", "wing", "hoodMod", "roofMod"]
        self.stage2_heads = nn.ModuleDict({
            k: nn.Sequential(
                nn.Linear(width + 128, width // 2),
                nn.LayerNorm(width // 2),
                nn.SiLU(),
                nn.Dropout(dropout * 0.5),
                nn.Linear(width // 2, head_dims[k]),
            )
            for k in self.stage2_keys
        })

        # Stage 3: Paint, Livery, Lighting & Interior Style heads (conditioned on h + front/chassis!)
        ctx2_dim = head_dims["chassis"] + head_dims["front"]
        self.ctx2_proj = nn.Sequential(nn.Linear(ctx2_dim, 128), nn.SiLU())
        self.stage3_keys = ["livery", "drive", "glassTint", "headLens", "tailLens", "primary", "secondary", "accent", "rim"]
        self.stage3_heads = nn.ModuleDict({
            k: nn.Sequential(
                nn.Linear(width + 128, width // 2),
                nn.LayerNorm(width // 2),
                nn.SiLU(),
                nn.Dropout(dropout * 0.5),
                nn.Linear(width // 2, head_dims[k]),
            )
            for k in self.stage3_keys
        })

    def forward(
        self,
        clip_emb: torch.Tensor,
        mod_tag: torch.Tensor | None = None,
        teacher_chassis: torch.Tensor | None = None,
        teacher_front: torch.Tensor | None = None,
    ) -> dict[str, torch.Tensor]:
        b = clip_emb.shape[0]
        if mod_tag is None:
            mod_tag = torch.full((b, 2), 0.5, device=clip_emb.device, dtype=clip_emb.dtype)
        x = self.in_proj(torch.cat([clip_emb, mod_tag], dim=-1))
        for blk in self.blocks:
            x = blk(x)
        h = self.final_norm(x)

        out: dict[str, torch.Tensor] = {}
        for k in self.stage1_keys:
            out[k] = self.stage1_heads[k](h)

        # Stage 2 conditioning: blend soft predicted probabilities with teacher forcing during training
        ch_prob = F.softmax(out["chassis"], dim=-1)
        if teacher_chassis is not None:
            ch_oh = F.one_hot(teacher_chassis, self.head_dims["chassis"]).to(h.dtype)
            ch_cond = 0.5 * ch_oh + 0.5 * ch_prob
        else:
            ch_cond = ch_prob
        ws_prob = F.softmax(out["wheelStyle"], dim=-1)
        h2 = torch.cat([h, self.ctx1_proj(torch.cat([ch_cond, ws_prob], dim=-1))], dim=-1)
        for k in self.stage2_keys:
            out[k] = self.stage2_heads[k](h2)

        # Stage 3 conditioning
        fr_prob = F.softmax(out["front"], dim=-1)
        if teacher_front is not None:
            fr_oh = F.one_hot(teacher_front, self.head_dims["front"]).to(h.dtype)
            fr_cond = 0.5 * fr_oh + 0.5 * fr_prob
        else:
            fr_cond = fr_prob
        h3 = torch.cat([h, self.ctx2_proj(torch.cat([ch_cond, fr_cond], dim=-1))], dim=-1)
        for k in self.stage3_keys:
            out[k] = self.stage3_heads[k](h3)

        return out


class CarCriticNet(nn.Module):
    """Contrastive Visual Craftsmanship & Prompt-Alignment Neural Critic."""

    def __init__(self, width: int = 384, dropout: float = 0.15):
        super().__init__()
        # Features: render_emb(512) + target_emb(512) + elementwise_prod(512) + scalar_stats(4) = 1540
        self.net = nn.Sequential(
            nn.Linear(512 * 3 + 4, width),
            nn.LayerNorm(width),
            nn.SiLU(),
            nn.Dropout(dropout),
            SwiGLUResBlock(width, int(width * 1.5), dropout=dropout),
            SwiGLUResBlock(width, int(width * 1.5), dropout=dropout),
            nn.LayerNorm(width),
        )
        self.match_head = nn.Linear(width, 1)  # P(render matches target prompt/photo)
        self.craft_head = nn.Linear(width, 1)  # Predicted master-builder craftsmanship score [0..1]

    def forward(
        self,
        render_emb: torch.Tensor,
        target_emb: torch.Tensor,
        stats: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        x = torch.cat([render_emb, target_emb, render_emb * target_emb, stats], dim=-1)
        h = self.net(x)
        return self.match_head(h).squeeze(-1), torch.sigmoid(self.craft_head(h).squeeze(-1))


WHEELBASE_VALUES = [8, 10, 12, 14, 16]
LIFT_VALUES = [0, 1, 2, 3]
AXLES_VALUES = [2, 3, 4]


def encode_ordinal(arr: np.ndarray, values: list[int]) -> np.ndarray:
    lut = {v: i for i, v in enumerate(values)}
    return np.array([lut.get(int(x), 0) for x in arr], dtype=np.int64)


def compute_head_dims(meta: dict[str, Any]) -> dict[str, int]:
    v = meta["vocabs"]
    return {
        "chassis": len(v["chassis"]),
        "wheelStyle": len(v["wheelStyle"]),
        "wheelbase": len(WHEELBASE_VALUES),
        "lift": len(LIFT_VALUES),
        "axles": len(AXLES_VALUES),
        "front": len(v["front"]),
        "cabin": len(v["cabin"]),
        "rear": len(v["rear"]),
        "wing": len(v["wing"]),
        "hoodMod": len(v["hoodMod"]),
        "roofMod": len(v["roofMod"]),
        "livery": len(v["livery"]),
        "drive": len(v["drive"]),
        "glassTint": len(v["glassTint"]),
        "headLens": len(v["headLens"]),
        "tailLens": len(v["tailLens"]),
        "primary": len(v["bodyColour"]),
        "secondary": len(v["bodyColour"]),
        "accent": len(v["bodyColour"]),
        "rim": len(v["rimColour"]),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Train CarForge-Net + CarCritic-Net locally on Apple Silicon MPS")
    ap.add_argument("--data", type=str, default=str(DEFAULT_DATA))
    ap.add_argument("--meta", type=str, default=str(DEFAULT_META))
    ap.add_argument("--out-dir", type=str, default=str(DEFAULT_MODEL_DIR))
    ap.add_argument("--epochs", type=int, default=180)
    ap.add_argument("--critic-epochs", type=int, default=90)
    ap.add_argument("--batch-size", type=int, default=96)
    ap.add_argument("--lr", type=float, default=1.5e-3)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    device = torch.device("mps" if torch.backends.mps.is_available() else ("cuda" if torch.cuda.is_available() else "cpu"))
    print(f"Training CarForge V4 on device: {device}")

    data = np.load(args.data)
    meta = json.loads(Path(args.meta).read_text())
    head_dims = compute_head_dims(meta)

    img_emb = torch.from_numpy(data["img_emb"].astype(np.float32))
    txt_emb = torch.from_numpy(data["txt_emb"].astype(np.float32))  # (N, 3, 512)
    pieces = torch.from_numpy(data["pieces"].astype(np.float32))
    snot_pct = torch.from_numpy(data["snot_pct"].astype(np.float32))
    is_real = torch.from_numpy(data["is_real"].astype(np.int64))
    quality = torch.from_numpy(data["quality"].astype(np.float32))

    N = img_emb.shape[0]
    targets: dict[str, torch.Tensor] = {}
    for k in head_dims:
        if k == "wheelbase":
            targets[k] = torch.from_numpy(encode_ordinal(data["y_wheelbase"], WHEELBASE_VALUES))
        elif k == "lift":
            targets[k] = torch.from_numpy(encode_ordinal(data["y_lift"], LIFT_VALUES))
        elif k == "axles":
            targets[k] = torch.from_numpy(encode_ordinal(data["y_axles"], AXLES_VALUES))
        else:
            targets[k] = torch.from_numpy(data[f"y_{k}"].astype(np.int64))

    # Stratified 88/12 train/val split (keeping both V4 synth & real cars8 MOCs in validation!)
    perm = np.random.default_rng(args.seed).permutation(N)
    n_val = max(40, int(round(N * 0.12)))
    val_idx = torch.from_numpy(perm[:n_val]).long()
    trn_idx = torch.from_numpy(perm[n_val:]).long()
    print(f"Dataset: {N} vehicles ({int((is_real == 0).sum())} V4 synth + {int((is_real == 1).sum())} real MOCs) -> train={len(trn_idx)}, val={len(val_idx)}")

    # Compute real CLIP modality gap statistics (useful at inference to align real car photos!)
    mean_img = F.normalize(img_emb[trn_idx].mean(dim=0), dim=-1)
    mean_txt = F.normalize(txt_emb[trn_idx].mean(dim=(0, 1)), dim=-1)

    # -----------------------------------------------------------------------
    # 1. Train CarForge-Net (Multimodal Text + Photo -> Full V4 CarSpec)
    # -----------------------------------------------------------------------
    t0 = time.time()
    model = CarForgeNet(head_dims, width=512, depth=4, dropout=0.18).to(device)
    n_params = sum(p.numel() for p in model.parameters())
    print(f"\n[Model 1/2] CarForge-Net: {n_params:,} parameters")

    # Head importance weights (architecture + primary colour matter most!)
    head_weights = {
        "chassis": 2.2, "wheelStyle": 1.6, "wheelbase": 0.6, "lift": 0.8, "axles": 1.0,
        "front": 2.0, "cabin": 1.8, "rear": 1.8, "wing": 1.1, "hoodMod": 1.2, "roofMod": 1.3,
        "livery": 0.9, "drive": 0.5, "glassTint": 0.9, "headLens": 0.8, "tailLens": 0.8,
        "primary": 2.2, "secondary": 1.0, "accent": 0.8, "rim": 0.7,
    }

    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=2.5e-2)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=args.epochs, eta_min=2e-5)

    img_emb_d = img_emb.to(device)
    txt_emb_d = txt_emb.to(device)
    is_real_d = is_real.to(device)
    targets_d = {k: v.to(device) for k, v in targets.items()}
    trn_idx_d = trn_idx.to(device)
    val_idx_d = val_idx.to(device)

    best_val_score = -1.0
    best_state = None
    best_metrics: dict[str, float] = {}

    for epoch in range(1, args.epochs + 1):
        model.train()
        order = trn_idx_d[torch.randperm(len(trn_idx_d), device=device)]
        total_loss = 0.0
        steps = 0

        for start in range(0, len(order), args.batch_size):
            b_idx = order[start : start + args.batch_size]
            B = b_idx.shape[0]
            ie = img_emb_d[b_idx]
            cap_pick = torch.randint(0, 3, (B,), device=device)
            te = txt_emb_d[b_idx, cap_pick]

            # Dual-modality training: 42% Text, 42% Vision, 16% Spherical Vision-Text Bridge!
            u = torch.rand(B, device=device)
            is_v = (u < 0.42).float()
            is_t = ((u >= 0.42) & (u < 0.84)).float()
            alpha = torch.where(is_v > 0.5, torch.ones_like(u), torch.where(is_t > 0.5, torch.zeros_like(u), torch.rand_like(u)))
            z = alpha.unsqueeze(-1) * ie + (1.0 - alpha).unsqueeze(-1) * te
            # Directional cosine-sphere noise augmentation (prevents overfitting & improves unseen photo/prompt generalization!)
            z = F.normalize(z + 0.055 * torch.randn_like(z), dim=-1)

            mod_tag = torch.stack([alpha, 1.0 - alpha], dim=-1)
            drop_tag = (torch.rand(B, device=device) < 0.35).unsqueeze(-1)
            mod_tag = torch.where(drop_tag, torch.full_like(mod_tag, 0.5), mod_tag)

            logits = model(z, mod_tag=mod_tag, teacher_chassis=targets_d["chassis"][b_idx], teacher_front=targets_d["front"][b_idx])

            # Slightly down-weight coarse synthetic-mapped labels on real MOCs for fine add-ons, full weight on core architecture & colour!
            real_mask = (is_real_d[b_idx] == 1)
            loss = torch.tensor(0.0, device=device)
            for k, w in head_weights.items():
                ce = F.cross_entropy(logits[k], targets_d[k][b_idx], reduction="none", label_smoothing=0.05)
                if k in ("wing", "livery", "drive", "hoodMod", "roofMod", "headLens", "tailLens"):
                    ce = torch.where(real_mask, ce * 0.25, ce)
                loss = loss + w * ce.mean()

            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
            opt.step()
            total_loss += float(loss.item())
            steps += 1

        sched.step()

        if epoch % 20 == 0 or epoch == args.epochs:
            model.eval()
            with torch.no_grad():
                v_txt = txt_emb_d[val_idx_d, 0]
                v_img = img_emb_d[val_idx_d]
                out_t = model(v_txt, mod_tag=torch.tensor([[0.0, 1.0]], device=device).expand(len(val_idx_d), 2))
                out_i = model(v_img, mod_tag=torch.tensor([[1.0, 0.0]], device=device).expand(len(val_idx_d), 2))

                def acc(out_d, key):
                    return float((out_d[key].argmax(dim=-1) == targets_d[key][val_idx_d]).float().mean().item())

                def top3(out_d, key):
                    k3 = min(3, out_d[key].shape[-1])
                    preds = out_d[key].topk(k3, dim=-1).indices
                    return float((preds == targets_d[key][val_idx_d].unsqueeze(-1)).any(dim=-1).float().mean().item())

                m = {
                    "txt_chassis": acc(out_t, "chassis"),
                    "txt_front": acc(out_t, "front"),
                    "txt_front_top3": top3(out_t, "front"),
                    "txt_primary": acc(out_t, "primary"),
                    "txt_roof": acc(out_t, "roofMod"),
                    "txt_hood": acc(out_t, "hoodMod"),
                    "img_chassis": acc(out_i, "chassis"),
                    "img_front": acc(out_i, "front"),
                    "img_front_top3": top3(out_i, "front"),
                    "img_primary": acc(out_i, "primary"),
                }
                score = 0.25 * m["txt_chassis"] + 0.20 * m["txt_front"] + 0.15 * m["txt_primary"] + 0.20 * m["img_chassis"] + 0.20 * m["img_front"]
                if score > best_val_score:
                    best_val_score = score
                    best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
                    best_metrics = dict(m)
                print(
                    f"  ep {epoch:3d}/{args.epochs} | loss {total_loss/steps:.3f} | "
                    f"TEXT ch={m['txt_chassis']*100:4.1f}% fr={m['txt_front']*100:4.1f}% (top3 {m['txt_front_top3']*100:4.1f}%) col={m['txt_primary']*100:4.1f}% | "
                    f"PHOTO ch={m['img_chassis']*100:4.1f}% fr={m['img_front']*100:4.1f}% (top3 {m['img_front_top3']*100:4.1f}%) col={m['img_primary']*100:4.1f}%"
                )

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    forge_path = out_dir / "carforge_net.pt"
    torch.save({
        "arch": "CarForgeNet-v4",
        "width": model.width,
        "depth": model.depth,
        "head_dims": head_dims,
        "vocabs": meta["vocabs"],
        "ordinals": {"wheelbase": WHEELBASE_VALUES, "lift": LIFT_VALUES, "axles": AXLES_VALUES},
        "mean_img_emb": mean_img.cpu(),
        "mean_txt_emb": mean_txt.cpu(),
        "val_metrics": best_metrics,
        "state_dict": best_state,
    }, forge_path)
    print(f"Saved CarForge-Net -> {forge_path} ({forge_path.stat().st_size / 1e6:.2f} MB) in {time.time() - t0:.1f}s")

    # -----------------------------------------------------------------------
    # 2. Train CarCritic-Net (Contrastive Visual Craftsmanship & Alignment Critic)
    # -----------------------------------------------------------------------
    t1 = time.time()
    critic = CarCriticNet(width=384, dropout=0.15).to(device)
    c_params = sum(p.numel() for p in critic.parameters())
    print(f"\n[Model 2/2] CarCritic-Net: {c_params:,} parameters")
    c_opt = torch.optim.AdamW(critic.parameters(), lr=1.2e-3, weight_decay=2e-2)
    c_sched = torch.optim.lr_scheduler.CosineAnnealingLR(c_opt, T_max=args.critic_epochs, eta_min=2e-5)

    pieces_d = pieces.to(device)
    snot_d = snot_pct.to(device)
    qual_d = quality.to(device)

    def make_stats(r_emb: torch.Tensor, t_emb: torch.Tensor, pcs: torch.Tensor, snot: torch.Tensor, same_mod: float) -> torch.Tensor:
        cos = (r_emb * t_emb).sum(dim=-1)
        return torch.stack([
            (pcs / 250.0).clamp(0.0, 2.0),
            (snot / 40.0).clamp(0.0, 2.0),
            torch.full_like(cos, same_mod),
            cos,
        ], dim=-1)

    best_c_acc = -1.0
    best_c_state = None
    best_c_metrics: dict[str, float] = {}

    for epoch in range(1, args.critic_epochs + 1):
        critic.train()
        order = trn_idx_d[torch.randperm(len(trn_idx_d), device=device)]
        tot = 0.0
        steps = 0
        for start in range(0, len(order), args.batch_size):
            b_idx = order[start : start + args.batch_size]
            B = b_idx.shape[0]
            if B < 4:
                continue
            r_emb = F.normalize(img_emb_d[b_idx] + 0.03 * torch.randn_like(img_emb_d[b_idx]), dim=-1)
            cap_pick = torch.randint(0, 3, (B,), device=device)
            t_pos = F.normalize(txt_emb_d[b_idx, cap_pick] + 0.03 * torch.randn_like(r_emb), dim=-1)
            # Hard negative: shifted mismatch inside the same batch!
            shift = torch.randint(1, B, (1,), device=device).item()
            neg_idx = torch.roll(b_idx, shifts=shift)
            t_neg = txt_emb_d[neg_idx, cap_pick]

            st_pos = make_stats(r_emb, t_pos, pieces_d[b_idx], snot_d[b_idx], 0.0)
            st_neg = make_stats(r_emb, t_neg, pieces_d[b_idx], snot_d[b_idx], 0.0)
            # Self-photo positive (same-modality photo matching!)
            r_aug = F.normalize(img_emb_d[b_idx] + 0.07 * torch.randn_like(r_emb), dim=-1)
            st_self = make_stats(r_emb, r_aug, pieces_d[b_idx], snot_d[b_idx], 1.0)
            st_self_neg = make_stats(r_emb, img_emb_d[neg_idx], pieces_d[b_idx], snot_d[b_idx], 1.0)

            m_pos, c_pos = critic(r_emb, t_pos, st_pos)
            m_neg, _ = critic(r_emb, t_neg, st_neg)
            m_sp, _ = critic(r_emb, r_aug, st_self)
            m_sn, _ = critic(r_emb, img_emb_d[neg_idx], st_self_neg)

            loss_match = (
                F.binary_cross_entropy_with_logits(m_pos, torch.ones_like(m_pos))
                + F.binary_cross_entropy_with_logits(m_neg, torch.zeros_like(m_neg))
                + 0.5 * F.binary_cross_entropy_with_logits(m_sp, torch.ones_like(m_sp))
                + 0.5 * F.binary_cross_entropy_with_logits(m_sn, torch.zeros_like(m_sn))
            )
            loss_craft = F.smooth_l1_loss(c_pos, qual_d[b_idx])
            loss = loss_match + 1.5 * loss_craft

            c_opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(critic.parameters(), 2.0)
            c_opt.step()
            tot += float(loss.item())
            steps += 1

        c_sched.step()

        if epoch % 15 == 0 or epoch == args.critic_epochs:
            critic.eval()
            with torch.no_grad():
                r_v = img_emb_d[val_idx_d]
                t_v = txt_emb_d[val_idx_d, 0]
                t_vn = torch.roll(t_v, shifts=1, dims=0)
                st_p = make_stats(r_v, t_v, pieces_d[val_idx_d], snot_d[val_idx_d], 0.0)
                st_n = make_stats(r_v, t_vn, pieces_d[val_idx_d], snot_d[val_idx_d], 0.0)
                mp, cp = critic(r_v, t_v, st_p)
                mn, _ = critic(r_v, t_vn, st_n)
                pair_acc = float((mp > mn).float().mean().item())
                craft_mae = float((cp - qual_d[val_idx_d]).abs().mean().item())
                if pair_acc > best_c_acc:
                    best_c_acc = pair_acc
                    best_c_state = {k: v.detach().cpu().clone() for k, v in critic.state_dict().items()}
                    best_c_metrics = {"val_pair_rank_acc": round(pair_acc, 4), "val_craft_mae": round(craft_mae, 4)}
                print(f"  ep {epoch:3d}/{args.critic_epochs} | loss {tot/max(1,steps):.3f} | val pair-rank acc={pair_acc*100:5.1f}% | craft MAE={craft_mae:.4f}")

    critic_path = out_dir / "carcritic_net.pt"
    torch.save({
        "arch": "CarCriticNet-v4",
        "width": 384,
        "val_metrics": best_c_metrics,
        "state_dict": best_c_state,
    }, critic_path)
    print(f"Saved CarCritic-Net -> {critic_path} ({critic_path.stat().st_size / 1e6:.2f} MB) in {time.time() - t1:.1f}s")

    report = {
        "device": str(device),
        "dataset_total": int(N),
        "dataset_v4_synth": int((is_real == 0).sum()),
        "dataset_real_mocs": int((is_real == 1).sum()),
        "carforge_params": n_params,
        "carforge_val": {k: round(v, 4) for k, v in best_metrics.items()},
        "carcritic_params": c_params,
        "carcritic_val": best_c_metrics,
    }
    (out_dir / "training_metrics.json").write_text(json.dumps(report, indent=2) + "\n")
    print("\nTraining complete:", json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
