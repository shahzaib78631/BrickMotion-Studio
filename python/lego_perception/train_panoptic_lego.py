#!/usr/bin/env python3
"""
Phase 2c: Upgraded Multi-Task Panoptic LEGO Perception Network (PyTorch MPS FP16).

Predicts 5 dense pixel-aligned outputs from a single LEGO image:
  1. fg_logit     (1 ch)       : Foreground LEGO mask
  2. seam_logit   (1 ch)       : 1-pixel exact brick-seam edge map
  3. offset_xy    (2 ch)       : Panoptic (dx, dy) vector to brick instance centroid
  4. rot24_logits (24 ch)      : Discrete 3D orientation (one of 24 cube rotations)
  5. part_logits  (N_parts ch) : LDraw Part-ID class (masked to user's .pbg at inference!)

Trained on scaled `bmshot --aov` synthetic data with MPS FP16 autocast, and
evaluated zero-shot on unseen BrickLink Studio renders (Scooby-Doo & Mystery Machine).
"""
from __future__ import annotations

import argparse
import json
import random
import re
import time
from collections import Counter
from pathlib import Path
from typing import Dict, List, Tuple

import cv2
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from PIL import Image
from scipy.ndimage import distance_transform_edt, label as cc_label
from torch.utils.data import DataLoader, Dataset

DEVICE = torch.device("mps" if torch.backends.mps.is_available() else "cpu")

# Approximate Studio sRGB for LDraw colors in MOC-182827 (for .pbg color filtering at inference)
LDRAW_RGB: Dict[int, Tuple[int, int, int]] = {
    0: (28, 30, 34), 1: (25, 85, 165), 4: (196, 40, 28), 5: (185, 95, 155),
    14: (242, 205, 55), 15: (238, 238, 240), 19: (228, 205, 158), 25: (235, 120, 25),
    27: (178, 210, 42), 29: (228, 173, 200), 30: (172, 120, 186), 36: (145, 35, 35),
    47: (180, 205, 215), 70: (102, 58, 38), 71: (165, 169, 172), 72: (108, 110, 112),
    85: (72, 42, 108), 179: (140, 145, 150), 191: (242, 182, 42), 322: (68, 172, 198),
    484: (169, 85, 0),
}


def norm_part(p: str) -> str:
    return p.lower().replace(".dat", "").strip()


def build_part_vocab(sample_dirs: List[Path], max_parts: int = 256) -> Dict[str, int]:
    """Build part_id -> class_idx (1..K, 0 reserved for bg/other) from dataset meta.json files."""
    counts = Counter()
    for d in sample_dirs:
        meta = json.loads((d / "meta.json").read_text())
        for pc in meta.get("pieces", []):
            if pc.get("visible_pixels", 0) > 0:
                counts[norm_part(pc["part"])] += 1
    vocab = {"__other__": 0}
    for pid, _ in counts.most_common(max_parts - 1):
        vocab[pid] = len(vocab)
    return vocab


# ============================================================================
# Fast Multi-Task Dataset
# ============================================================================
class LegoPanopticDataset(Dataset):
    def __init__(
        self,
        sample_dirs: List[Path],
        part_vocab: Dict[str, int],
        size_hw: Tuple[int, int] = (288, 384),
        augment: bool = True,
    ):
        self.dirs = sample_dirs
        self.part_vocab = part_vocab
        self.H, self.W = size_hw
        self.augment = augment
        self.yy, self.xx = np.mgrid[0:self.H, 0:self.W].astype(np.float32)

    def __len__(self) -> int:
        return len(self.dirs)

    def __getitem__(self, idx: int):
        d = self.dirs[idx]
        rgb = np.array(Image.open(d / "rgb.png").convert("RGB"))
        seam = np.array(Image.open(d / "seam_edges.png").convert("L"))
        meta = json.loads((d / "meta.json").read_text())
        mw, mh = meta["width"], meta["height"]
        inst = np.fromfile(d / "instance_id.bin", dtype=np.uint32).reshape(mh, mw)

        if (mh, mw) != (self.H, self.W):
            rgb = cv2.resize(rgb, (self.W, self.H), interpolation=cv2.INTER_AREA)
            seam = cv2.resize(seam, (self.W, self.H), interpolation=cv2.INTER_NEAREST)
            inst = cv2.resize(inst.astype(np.int32), (self.W, self.H), interpolation=cv2.INTER_NEAREST).astype(np.uint32)

        rgb_f = rgb.astype(np.float32) / 255.0
        if self.augment:
            # Color/exposure/channel-permutation jitter (preserves exact 3D rot24!)
            gain = random.uniform(0.85, 1.15)
            bias = random.uniform(-0.06, 0.06)
            rgb_f = np.clip(rgb_f * gain + bias, 0.0, 1.0)
            if random.random() < 0.35:
                perm = list(range(3))
                random.shuffle(perm)
                rgb_f = rgb_f[:, :, perm]

        fg = (inst > 0).astype(np.float32)
        seam_bin = (seam > 127).astype(np.float32)

        # Build fast lookup tables for per-pixel part_id and rot24
        pieces = meta.get("pieces", [])
        n_p = len(pieces)
        lut_part = np.zeros(n_p + 1, dtype=np.int64)
        lut_rot = np.full(n_p + 1, -100, dtype=np.int64)
        for pc in pieces:
            pi = int(pc["index"]) + 1
            if pi <= n_p:
                lut_part[pi] = self.part_vocab.get(norm_part(pc["part"]), 0)
                lut_rot[pi] = int(pc.get("rot24", 0))

        inst_clamped = np.minimum(inst, n_p)
        part_map = lut_part[inst_clamped]
        rot_map = lut_rot[inst_clamped]

        # Vectorized per-instance centroid offset via bincount
        max_id = int(inst.max())
        offset = np.zeros((2, self.H, self.W), dtype=np.float32)
        if max_id > 0:
            flat = inst.ravel()
            cnt = np.bincount(flat, minlength=max_id + 1).astype(np.float32)
            sx = np.bincount(flat, weights=self.xx.ravel(), minlength=max_id + 1).astype(np.float32)
            sy = np.bincount(flat, weights=self.yy.ravel(), minlength=max_id + 1).astype(np.float32)
            cx = np.where(cnt > 0, sx / np.maximum(cnt, 1.0), 0.0)
            cy = np.where(cnt > 0, sy / np.maximum(cnt, 1.0), 0.0)
            fg_b = inst > 0
            offset[0, fg_b] = (cx[inst[fg_b]] - self.xx[fg_b]) / 64.0
            offset[1, fg_b] = (cy[inst[fg_b]] - self.yy[fg_b]) / 64.0

        return (
            torch.from_numpy(rgb_f.transpose(2, 0, 1)),
            torch.from_numpy(fg[None, :, :]),
            torch.from_numpy(seam_bin[None, :, :]),
            torch.from_numpy(offset),
            torch.from_numpy(part_map),
            torch.from_numpy(rot_map),
        )


# ============================================================================
# Multi-Task Residual UNet (Panoptic Seam + Offset + Part-ID + rot24)
# ============================================================================
class ResBlock(nn.Module):
    def __init__(self, cin: int, cout: int):
        super().__init__()
        self.conv1 = nn.Conv2d(cin, cout, 3, padding=1, bias=False)
        self.gn1 = nn.GroupNorm(min(8, cout), cout)
        self.conv2 = nn.Conv2d(cout, cout, 3, padding=1, bias=False)
        self.gn2 = nn.GroupNorm(min(8, cout), cout)
        self.skip = nn.Conv2d(cin, cout, 1, bias=False) if cin != cout else nn.Identity()

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = F.silu(self.gn1(self.conv1(x)))
        h = self.gn2(self.conv2(h))
        return F.silu(h + self.skip(x))


class LegoPanopticNet(nn.Module):
    def __init__(self, num_parts: int, base: int = 32):
        super().__init__()
        self.e1 = ResBlock(3, base)
        self.e2 = ResBlock(base, base * 2)
        self.e3 = ResBlock(base * 2, base * 4)
        self.e4 = ResBlock(base * 4, base * 8)
        self.bot = ResBlock(base * 8, base * 8)

        self.d4 = ResBlock(base * 16, base * 4)
        self.d3 = ResBlock(base * 8, base * 2)
        self.d2 = ResBlock(base * 4, base)
        self.d1 = ResBlock(base * 2, base)

        self.seg_head = nn.Conv2d(base, 2, 1)           # [fg_logit, seam_logit] at full res
        self.off_head = nn.Conv2d(base, 2, 1)           # [dx, dy] at full res
        # Part-ID & rot24 heads run at half-res (u2) -> 4x faster & 4x less VRAM on MPS!
        self.rot_head = nn.Sequential(
            nn.Conv2d(base, base, 3, padding=1, bias=False),
            nn.GroupNorm(8, base),
            nn.SiLU(),
            nn.Conv2d(base, 24, 1),
        )
        self.part_head = nn.Sequential(
            nn.Conv2d(base, base * 2, 3, padding=1, bias=False),
            nn.GroupNorm(8, base * 2),
            nn.SiLU(),
            nn.Conv2d(base * 2, num_parts, 1),
        )

    def forward(self, x: torch.Tensor):
        s1 = self.e1(x)
        s2 = self.e2(F.max_pool2d(s1, 2))
        s3 = self.e3(F.max_pool2d(s2, 2))
        s4 = self.e4(F.max_pool2d(s3, 2))
        b = self.bot(F.max_pool2d(s4, 2))

        u4 = self.d4(torch.cat([F.interpolate(b, size=s4.shape[-2:], mode="bilinear", align_corners=False), s4], dim=1))
        u3 = self.d3(torch.cat([F.interpolate(u4, size=s3.shape[-2:], mode="bilinear", align_corners=False), s3], dim=1))
        u2 = self.d2(torch.cat([F.interpolate(u3, size=s2.shape[-2:], mode="bilinear", align_corners=False), s2], dim=1))
        u1 = self.d1(torch.cat([F.interpolate(u2, size=s1.shape[-2:], mode="bilinear", align_corners=False), s1], dim=1))

        return self.seg_head(u1), self.off_head(u1), self.rot_head(u2), self.part_head(u2)


def soft_dice_loss(logits: torch.Tensor, targets: torch.Tensor, eps: float = 1.0) -> torch.Tensor:
    probs = torch.sigmoid(logits)
    inter = (probs * targets).sum(dim=(1, 2, 3))
    denom = probs.sum(dim=(1, 2, 3)) + targets.sum(dim=(1, 2, 3))
    return (1.0 - (2.0 * inter + eps) / (denom + eps)).mean()


# ============================================================================
# Zero-Shot .pbg-Masked Panoptic Inference
# ============================================================================
def parse_pbg(path: Path) -> Dict[int, Dict[str, int]]:
    by_color: Dict[int, Dict[str, int]] = {}
    for line in path.read_text().splitlines():
        m = re.match(r"^(\S+)\.dat:.*\[color=(\d+)\]\s*\[count=(\d+)\]", line.strip())
        if m:
            by_color.setdefault(int(m.group(2)), {})[norm_part(m.group(1))] = int(m.group(3))
    return by_color


def match_ldraw_color(rgb_pixels: np.ndarray, allowed_colors: List[int]) -> int:
    med = np.median(rgb_pixels, axis=0).astype(np.uint8).reshape(1, 1, 3)
    med_lab = cv2.cvtColor(med, cv2.COLOR_RGB2LAB).astype(np.float32)[0, 0]
    cids = [c for c in allowed_colors if c in LDRAW_RGB]
    pal_rgb = np.array([LDRAW_RGB[c] for c in cids], dtype=np.uint8).reshape(1, -1, 3)
    pal_lab = cv2.cvtColor(pal_rgb, cv2.COLOR_RGB2LAB).astype(np.float32)[0]
    r, g, b = float(med[0, 0, 0]), float(med[0, 0, 1]), float(med[0, 0, 2])
    if 0 in cids and 70 in cids:
        if (0.299 * r + 0.587 * g + 0.114 * b) < 75 and (r - b) < 15:
            return 0
    return cids[int(np.argmin(np.linalg.norm(pal_lab - med_lab[None, :], axis=-1)))]


@torch.no_grad()
def eval_zeroshot(
    model: LegoPanopticNet,
    part_vocab: Dict[str, int],
    pbg_by_color: Dict[int, Dict[str, int]],
    img_path: Path,
    allowed_colors: List[int],
    out_vis: Path,
    out_json: Path,
    size_hw: Tuple[int, int] = (384, 512),
) -> None:
    model.eval()
    idx_to_part = {v: k for k, v in part_vocab.items()}
    H, W = size_hw
    rgb_orig = np.array(Image.open(img_path).convert("RGB"))
    rgb = cv2.resize(rgb_orig, (W, H), interpolation=cv2.INTER_AREA)
    x = torch.from_numpy((rgb.astype(np.float32) / 255.0).transpose(2, 0, 1))[None].to(DEVICE)

    seg_l, off_p, rot_l, part_l = model(x)
    # Upsample half-res rot_l and part_l cleanly to full (H, W) for per-instance pooling
    rot_l = F.interpolate(rot_l, size=(H, W), mode="bilinear", align_corners=False)
    part_l = F.interpolate(part_l, size=(H, W), mode="bilinear", align_corners=False)
    fg_p = torch.sigmoid(seg_l[0, 0]).cpu().numpy()
    seam_p = torch.sigmoid(seg_l[0, 1]).cpu().numpy()
    off_np = off_p[0].cpu().numpy()        # (2, H, W)
    rot_np = rot_l[0].cpu().numpy()        # (24, H, W)
    part_np = part_l[0].cpu().numpy()      # (K, H, W)

    # Panoptic barrier: sealed predicted seams + Lab color edges + centroid-offset jumps!
    fg = fg_p > 0.50
    k3 = np.ones((3, 3), dtype=np.uint8)
    seam_sealed = cv2.morphologyEx((seam_p >= 0.24).astype(np.uint8), cv2.MORPH_CLOSE, k3) > 0

    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    dx_c = np.zeros((H, W), dtype=np.float32)
    dy_c = np.zeros((H, W), dtype=np.float32)
    dx_c[:, :-1] = np.linalg.norm(lab[:, 1:] - lab[:, :-1], axis=-1)
    dy_c[:-1, :] = np.linalg.norm(lab[1:, :] - lab[:-1, :], axis=-1)
    color_edge = (dx_c > 22.0) | (dy_c > 22.0)

    # Panoptic offset gradient jump (detects where adjacent same-color bricks point to different centers!)
    dx_o = np.zeros((H, W), dtype=np.float32)
    dy_o = np.zeros((H, W), dtype=np.float32)
    dx_o[:, :-1] = np.linalg.norm(off_np[:, :, 1:] - off_np[:, :, :-1], axis=0)
    dy_o[:-1, :] = np.linalg.norm(off_np[:, 1:, :] - off_np[:, :-1, :], axis=0)
    off_edge = (dx_o > 0.28) | (dy_o > 0.28)

    interior = fg & (~(seam_sealed | color_edge | off_edge))
    lbl, n = cc_label(interior)
    counts = np.bincount(lbl.ravel()) if n > 0 else np.zeros(1)
    keep = counts >= 24
    keep[0] = False
    remap = np.zeros(n + 1, dtype=np.int32)
    nid = 1
    for i in range(1, n + 1):
        if keep[i]:
            remap[i] = nid
            nid += 1
    markers = remap[lbl]
    unassigned = fg & (markers == 0)
    if np.any(unassigned) and nid > 1:
        _, nidx = distance_transform_edt(markers == 0, return_indices=True)
        markers[unassigned] = markers[nidx[0][unassigned], nidx[1][unassigned]]

    # Pool neural Part-ID (masked to .pbg!) and rot24 per 2D brick instance
    inst_vis = np.zeros_like(rgb)
    annot = rgb.copy()
    detections = []

    for iid in range(1, nid):
        m = markers == iid
        area = int(m.sum())
        if area < 24:
            continue
        ys, xs = np.where(m)
        cx, cy = int(round(xs.mean())), int(round(ys.mean()))
        cid = match_ldraw_color(rgb[m], allowed_colors)

        # Pool neural logits over brick instance
        mean_part_l = part_np[:, m].mean(axis=1)  # (K,)
        mean_rot_l = rot_np[:, m].mean(axis=1)    # (24,)
        rot24_pred = int(np.argmax(mean_rot_l))

        # Strictly mask Part-ID logits to parts available in .pbg for this color!
        pbg_cands = [part_vocab[p] for p in pbg_by_color.get(cid, {}) if p in part_vocab]
        if pbg_cands:
            masked = np.full_like(mean_part_l, -1e9)
            masked[pbg_cands] = mean_part_l[pbg_cands]
            probs = np.exp(masked - masked.max())
            probs /= probs.sum()
            top_idx = np.argsort(-probs)[:3]
            top3 = [(idx_to_part[int(i)], float(probs[int(i)])) for i in top_idx if masked[int(i)] > -1e8]
        else:
            # Fallback to single unique .pbg part of that color if outside training vocab (e.g. 26047, 98138p2e)
            raw_cands = list(pbg_by_color.get(cid, {}).keys())
            top3 = [(raw_cands[0], 1.0)] if len(raw_cands) == 1 else [("?", 0.0)]

        h = iid * 2654435761
        inst_vis[m] = (50 + ((h >> 0) & 0xFF) * 200 // 255, 50 + ((h >> 8) & 0xFF) * 200 // 255, 50 + ((h >> 16) & 0xFF) * 200 // 255)

        best_pid, best_conf = top3[0] if top3 else ("?", 0.0)
        detections.append({
            "instance_id": iid,
            "color": cid,
            "area_px": area,
            "centroid": [cx, cy],
            "bbox": [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())],
            "rot24": rot24_pred,
            "top3_parts": [{"part": p, "prob": round(pr, 3)} for p, pr in top3],
        })

        if area >= 65 and best_pid != "?":
            txt = f"{best_pid} r{rot24_pred}"
            cv2.putText(annot, txt, (cx - 22, cy + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.34, (0, 0, 0), 2, cv2.LINE_AA)
            cv2.putText(annot, txt, (cx - 22, cy + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.34, (255, 255, 110), 1, cv2.LINE_AA)

    annot[(seam_p > 0.38) & fg] = (0, 240, 210)
    seam_rgb = np.stack([np.clip(seam_p * fg, 0, 1) * 255] * 3, axis=-1).astype(np.uint8)

    def lbl_bar(im: np.ndarray, text: str) -> np.ndarray:
        out = im.copy()
        cv2.rectangle(out, (8, 8), (330, 36), (20, 20, 20), -1)
        cv2.putText(out, text, (14, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.60, (255, 255, 255), 2, cv2.LINE_AA)
        return out

    strip = np.concatenate([
        lbl_bar(seam_rgb, "Predicted Brick Seams"),
        lbl_bar(inst_vis, f"Panoptic Instances ({len(detections)})"),
        lbl_bar(annot, "Neural Part-ID + rot24 (.pbg)"),
    ], axis=1)
    out_vis.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(strip).save(out_vis)
    out_json.write_text(json.dumps({"image": str(img_path), "num_instances": len(detections), "detections": detections}, indent=2))
    print(f"Zero-shot Panoptic eval -> {out_vis} ({len(detections)} instances)", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dirs", nargs="+", required=True)
    ap.add_argument("--epochs", type=int, default=16)
    ap.add_argument("--batch-size", type=int, default=12)
    ap.add_argument("--lr", type=float, default=2e-3)
    ap.add_argument("--max-parts", type=int, default=256)
    ap.add_argument("--ckpt-out", default="output/lego_panoptic_net.pt")
    args = ap.parse_args()

    sample_dirs: List[Path] = []
    for dd in args.data_dirs:
        p = Path(dd)
        manifest = p / "dataset_manifest.jsonl"
        if manifest.exists():
            for line in manifest.read_text().splitlines():
                if line.strip():
                    sd = Path(json.loads(line)["sample_dir"])
                    if (sd / "instance_id.bin").exists():
                        sample_dirs.append(sd)

    random.seed(42)
    random.shuffle(sample_dirs)
    part_vocab = build_part_vocab(sample_dirs, max_parts=args.max_parts)
    vocab_path = Path(args.ckpt_out).with_suffix(".vocab.json")
    vocab_path.parent.mkdir(parents=True, exist_ok=True)
    vocab_path.write_text(json.dumps(part_vocab, indent=2))

    n_val = max(16, int(0.08 * len(sample_dirs)))
    val_dirs = sample_dirs[:n_val]
    train_dirs = sample_dirs[n_val:]
    print(f"Panoptic Dataset: {len(train_dirs)} train, {len(val_dirs)} val | {len(part_vocab)} part classes on {DEVICE}", flush=True)

    train_dl = DataLoader(LegoPanopticDataset(train_dirs, part_vocab, size_hw=(192, 256), augment=True), batch_size=args.batch_size, shuffle=True, num_workers=0)
    val_dl = DataLoader(LegoPanopticDataset(val_dirs, part_vocab, size_hw=(192, 256), augment=False), batch_size=args.batch_size, shuffle=False, num_workers=0)

    model = LegoPanopticNet(num_parts=len(part_vocab), base=32).to(DEVICE)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=args.epochs)
    pos_w = torch.tensor([6.0], device=DEVICE)
    use_amp = False  # FP16 without GradScaler underflows on MPS; FP32 at 192x256 is fast & rock-solid!

    t0 = time.time()
    best_score = -1.0
    for ep in range(1, args.epochs + 1):
        model.train()
        tr_loss = 0.0
        for rgb, fg, seam, off, part_map, rot_map in train_dl:
            rgb, fg, seam, off = rgb.to(DEVICE), fg.to(DEVICE), seam.to(DEVICE), off.to(DEVICE)
            # Downsample part_map and rot_map 2x (nearest) to match half-res part_head & rot_head
            part_half = part_map[:, ::2, ::2].to(DEVICE)
            rot_half = rot_map[:, ::2, ::2].to(DEVICE)

            opt.zero_grad(set_to_none=True)
            with torch.autocast(device_type=DEVICE.type, dtype=torch.float16, enabled=use_amp):
                seg_l, off_p, rot_l, part_l = model(rgb)
                loss_fg = F.binary_cross_entropy_with_logits(seg_l[:, 0:1], fg) + soft_dice_loss(seg_l[:, 0:1], fg)
                loss_seam = F.binary_cross_entropy_with_logits(seg_l[:, 1:2], seam, pos_weight=pos_w) + 1.5 * soft_dice_loss(seg_l[:, 1:2], seam)
                fg_m = fg.expand_as(off)
                loss_off = (F.smooth_l1_loss(off_p, off, reduction="none") * fg_m).sum() / fg_m.sum().clamp(min=1.0)
                loss_rot = F.cross_entropy(rot_l.float(), rot_half, ignore_index=-100)
                loss_part = F.cross_entropy(part_l.float(), part_half, ignore_index=0)
                loss = loss_fg + 2.0 * loss_seam + 1.0 * loss_off + 0.6 * loss_rot + 0.8 * loss_part

            loss.backward()
            opt.step()
            tr_loss += float(loss.item())
        sched.step()
        tr_loss /= max(1, len(train_dl))

        # Validation metrics: seam Dice + Part-ID top-1 accuracy + rot24 top-1 accuracy
        model.eval()
        v_dice = 0.0
        part_ok, part_tot = 0, 0
        rot_ok, rot_tot = 0, 0
        with torch.no_grad():
            for rgb, fg, seam, off, part_map, rot_map in val_dl:
                rgb, seam = rgb.to(DEVICE), seam.to(DEVICE)
                part_half = part_map[:, ::2, ::2].to(DEVICE)
                rot_half = rot_map[:, ::2, ::2].to(DEVICE)
                with torch.autocast(device_type=DEVICE.type, dtype=torch.float16, enabled=use_amp):
                    seg_l, _, rot_l, part_l = model(rgb)
                v_dice += float(1.0 - soft_dice_loss(seg_l[:, 1:2].float(), seam).item())
                pm = part_half > 0
                if pm.any():
                    part_ok += int((part_l.argmax(dim=1)[pm] == part_half[pm]).sum().item())
                    part_tot += int(pm.sum().item())
                rm = rot_half >= 0
                if rm.any():
                    rot_ok += int((rot_l.argmax(dim=1)[rm] == rot_half[rm]).sum().item())
                    rot_tot += int(rm.sum().item())
        v_dice /= max(1, len(val_dl))
        p_acc = part_ok / max(1, part_tot)
        r_acc = rot_ok / max(1, rot_tot)
        combo = v_dice + 0.5 * p_acc + 0.5 * r_acc
        print(f"Ep {ep:2d}/{args.epochs} | loss={tr_loss:.3f} | seam_dice={v_dice:.3f} | part_acc={p_acc:.1%} | rot24_acc={r_acc:.1%} | {time.time()-t0:.1f}s", flush=True)
        if combo > best_score:
            best_score = combo
            torch.save(model.state_dict(), args.ckpt_out)

    print(f"Saved best multi-task checkpoint -> {args.ckpt_out}", flush=True)

    # Zero-shot evaluation on Scooby-Doo & Mystery Machine with .pbg masking
    model.load_state_dict(torch.load(args.ckpt_out, map_location=DEVICE, weights_only=True))
    pbg_by_color = parse_pbg(Path("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-a33310c4-9c49-4b68-b8ac-48195c62df8e-pbg.pbg"))

    eval_zeroshot(
        model, part_vocab, pbg_by_color,
        Path("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-f73b3c87-c180-4e36-b4d7-64a98eae1fae.png"),
        [70, 0, 15, 191, 322],
        Path("output/phase2c_scooby_panoptic.png"),
        Path("output/phase2c_scooby_panoptic.json"),
    )
    eval_zeroshot(
        model, part_vocab, pbg_by_color,
        Path("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-e34734dc-ee9a-4b19-9d95-3d9fc1ea84ee.png"),
        [322, 27, 0, 5, 25, 71, 179, 47, 36],
        Path("output/phase2c_van_panoptic.png"),
        Path("output/phase2c_van_panoptic.json"),
    )


if __name__ == "__main__":
    main()
