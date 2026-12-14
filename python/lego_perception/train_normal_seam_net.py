#!/usr/bin/env python3
"""
Phase 2d (Part A): Camera-Space Stud-Normal + Panoptic Seam Network.

Replaces the ambiguous world-frame `rot24` head with an exact, camera-invariant
3D Camera-Space Stud-Normal head `n_cam = (nx, ny, nz)` (unit vector in camera space:
  +X = image right, +Y = image up, +Z = toward camera).

Transfer-learns from the already-trained `output/lego_panoptic_net.pt` backbone so
seam Dice starts near 0.60 and camera-space stud normals converge in just 6 epochs!
"""
from __future__ import annotations

import argparse
import json
import math
import random
import time
from pathlib import Path
from typing import List, Tuple

import cv2
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from PIL import Image
from torch.utils.data import DataLoader, Dataset

DEVICE = torch.device("mps" if torch.backends.mps.is_available() else "cpu")


def compute_camera_basis(cam: dict) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (right, up, toward_cam) unit vectors in LDraw world coords (-Y is up)."""
    eye = np.array(cam["eye"], dtype=np.float64)
    tgt = np.array(cam["target"], dtype=np.float64)
    fwd = tgt - eye
    fwd /= max(np.linalg.norm(fwd), 1e-8)
    world_up = np.array([0.0, -1.0, 0.0], dtype=np.float64)
    right = np.cross(fwd, world_up)
    rn = np.linalg.norm(right)
    if rn < 1e-6:
        right = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    else:
        right /= rn
    up = np.cross(right, fwd)
    up /= max(np.linalg.norm(up), 1e-8)
    return right, up, -fwd


class LegoNormalSeamDataset(Dataset):
    def __init__(self, sample_dirs: List[Path], size_hw: Tuple[int, int] = (192, 256), augment: bool = True):
        self.dirs = sample_dirs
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

        # Compute exact per-piece camera-space stud-normal n_cam = [dot(n_w, right), dot(n_w, up), dot(n_w, -fwd)]
        right, up, to_cam = compute_camera_basis(meta["camera"])
        cam_basis = np.stack([right, up, to_cam], axis=0)  # (3, 3)

        pieces = meta.get("pieces", [])
        n_p = len(pieces)
        lut_n = np.zeros((n_p + 1, 3), dtype=np.float32)
        for pc in pieces:
            pi = int(pc["index"]) + 1
            if pi <= n_p:
                R = np.array(pc["rot"], dtype=np.float64).reshape(3, 3)
                # Local -Y is the stud/top axis of every LDraw brick!
                n_world = R @ np.array([0.0, -1.0, 0.0], dtype=np.float64)
                n_cam = cam_basis @ n_world
                n_len = np.linalg.norm(n_cam)
                if n_len > 1e-6:
                    n_cam /= n_len
                lut_n[pi] = n_cam.astype(np.float32)

        inst_clamped = np.minimum(inst, n_p)
        normal_map = lut_n[inst_clamped].transpose(2, 0, 1)  # (3, H, W)

        # Horizontal flip augmentation: flips X component of camera-space stud normal cleanly!
        if self.augment and random.random() < 0.5:
            rgb = np.ascontiguousarray(rgb[:, ::-1, :])
            seam = np.ascontiguousarray(seam[:, ::-1])
            inst = np.ascontiguousarray(inst[:, ::-1])
            normal_map = np.ascontiguousarray(normal_map[:, :, ::-1])
            normal_map[0] = -normal_map[0]

        rgb_f = rgb.astype(np.float32) / 255.0
        if self.augment:
            gain = random.uniform(0.85, 1.15)
            bias = random.uniform(-0.06, 0.06)
            rgb_f = np.clip(rgb_f * gain + bias, 0.0, 1.0)
            if random.random() < 0.35:
                perm = list(range(3))
                random.shuffle(perm)
                rgb_f = rgb_f[:, :, perm]

        fg = (inst > 0).astype(np.float32)
        seam_bin = (seam > 127).astype(np.float32)

        # Vectorized centroid offsets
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
            torch.from_numpy(normal_map),
        )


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


class LegoNormalSeamNet(nn.Module):
    """Predicts [fg, seam], [dx, dy], and camera-space stud-normal [nx, ny, nz] at full resolution."""
    def __init__(self, base: int = 32):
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

        self.seg_head = nn.Conv2d(base, 2, 1)           # [fg_logit, seam_logit]
        self.off_head = nn.Conv2d(base, 2, 1)           # [dx, dy]
        self.norm_head = nn.Sequential(
            nn.Conv2d(base, base, 3, padding=1, bias=False),
            nn.GroupNorm(8, base),
            nn.SiLU(),
            nn.Conv2d(base, 3, 1),                      # camera-space stud normal (nx, ny, nz)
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

        n_pred = F.normalize(self.norm_head(u1), dim=1, eps=1e-6)
        return self.seg_head(u1), self.off_head(u1), n_pred


def soft_dice_loss(logits: torch.Tensor, targets: torch.Tensor, eps: float = 1.0) -> torch.Tensor:
    probs = torch.sigmoid(logits)
    inter = (probs * targets).sum(dim=(1, 2, 3))
    denom = probs.sum(dim=(1, 2, 3)) + targets.sum(dim=(1, 2, 3))
    return (1.0 - (2.0 * inter + eps) / (denom + eps)).mean()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dirs", nargs="+", required=True)
    ap.add_argument("--max-per-dir", type=int, default=0, help="Optional cap per data-dir for balanced 50/50 mixing")
    ap.add_argument("--init-from", default="output/lego_panoptic_net.pt")
    ap.add_argument("--epochs", type=int, default=6)
    ap.add_argument("--batch-size", type=int, default=16)
    ap.add_argument("--lr", type=float, default=1.5e-3)
    ap.add_argument("--ckpt-out", default="output/lego_normal_seam_net.pt")
    args = ap.parse_args()

    rng_mix = random.Random(42)
    sample_dirs: List[Path] = []
    for dd in args.data_dirs:
        manifest = Path(dd) / "dataset_manifest.jsonl"
        dir_samples: List[Path] = []
        if manifest.exists():
            for line in manifest.read_text().splitlines():
                if line.strip():
                    sd = Path(json.loads(line)["sample_dir"])
                    if (sd / "instance_id.bin").exists():
                        dir_samples.append(sd)
        if args.max_per_dir > 0 and len(dir_samples) > args.max_per_dir:
            rng_mix.shuffle(dir_samples)
            dir_samples = dir_samples[:args.max_per_dir]
        sample_dirs.extend(dir_samples)

    random.seed(42)
    random.shuffle(sample_dirs)
    n_val = max(16, int(0.08 * len(sample_dirs)))
    val_dirs = sample_dirs[:n_val]
    train_dirs = sample_dirs[n_val:]

    train_dl = DataLoader(LegoNormalSeamDataset(train_dirs, augment=True), batch_size=args.batch_size, shuffle=True, num_workers=0)
    val_dl = DataLoader(LegoNormalSeamDataset(val_dirs, augment=False), batch_size=args.batch_size, shuffle=False, num_workers=0)

    model = LegoNormalSeamNet(base=32).to(DEVICE)
    if args.init_from and Path(args.init_from).exists():
        old_sd = torch.load(args.init_from, map_location=DEVICE, weights_only=True)
        cur_sd = model.state_dict()
        loaded = {k: v for k, v in old_sd.items() if k in cur_sd and cur_sd[k].shape == v.shape}
        cur_sd.update(loaded)
        model.load_state_dict(cur_sd)
        print(f"Transfer-loaded {len(loaded)} backbone tensors from {args.init_from}", flush=True)

    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=args.epochs)
    pos_w = torch.tensor([6.0], device=DEVICE)

    t0 = time.time()
    best_score = -1.0
    for ep in range(1, args.epochs + 1):
        model.train()
        tr_loss = 0.0
        for rgb, fg, seam, off, n_gt in train_dl:
            rgb, fg, seam, off, n_gt = rgb.to(DEVICE), fg.to(DEVICE), seam.to(DEVICE), off.to(DEVICE), n_gt.to(DEVICE)
            seg_l, off_p, n_p = model(rgb)

            loss_fg = F.binary_cross_entropy_with_logits(seg_l[:, 0:1], fg) + soft_dice_loss(seg_l[:, 0:1], fg)
            loss_seam = F.binary_cross_entropy_with_logits(seg_l[:, 1:2], seam, pos_weight=pos_w) + 1.5 * soft_dice_loss(seg_l[:, 1:2], seam)
            fg_m = fg.expand_as(off)
            loss_off = (F.smooth_l1_loss(off_p, off, reduction="none") * fg_m).sum() / fg_m.sum().clamp(min=1.0)
            # Cosine similarity loss on camera-space stud-normal (valid on foreground pixels)
            cos_sim = (n_p * n_gt).sum(dim=1, keepdim=True).clamp(-1.0, 1.0)
            loss_norm = ((1.0 - cos_sim) * fg).sum() / fg.sum().clamp(min=1.0)

            loss = loss_fg + 2.0 * loss_seam + 1.0 * loss_off + 2.5 * loss_norm
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
            tr_loss += float(loss.item())
        sched.step()
        tr_loss /= max(1, len(train_dl))

        # Validation: Seam Dice + Overall & SNOT-only Stud-Normal Angular Error (deg) + % within 20°
        model.eval()
        v_dice = 0.0
        ang_sum, ok20, pix_tot = 0.0, 0, 0
        snot_ok20, snot_tot = 0, 0
        with torch.no_grad():
            for rgb, fg, seam, off, n_gt in val_dl:
                rgb, fg, seam, n_gt = rgb.to(DEVICE), fg.to(DEVICE), seam.to(DEVICE), n_gt.to(DEVICE)
                seg_l, _, n_p = model(rgb)
                v_dice += float(1.0 - soft_dice_loss(seg_l[:, 1:2], seam).item())
                cos_sim = (n_p * n_gt).sum(dim=1).clamp(-1.0, 1.0)
                ang = torch.acos(cos_sim) * (180.0 / math.pi)
                m = fg[:, 0] > 0.5
                if m.any():
                    ang_m = ang[m]
                    ang_sum += float(ang_m.sum().item())
                    ok20 += int((ang_m < 20.0).sum().item())
                    pix_tot += int(m.sum().item())
                    # Non-upright SNOT pixels: |n_gt.y| < 0.75 (studs pointing sideways/front/back!)
                    sm = m & (n_gt[:, 1].abs() < 0.75)
                    if sm.any():
                        snot_ok20 += int((ang[sm] < 20.0).sum().item())
                        snot_tot += int(sm.sum().item())
        v_dice /= max(1, len(val_dl))
        mean_ang = ang_sum / max(1, pix_tot)
        acc20 = ok20 / max(1, pix_tot)
        snot_acc20 = snot_ok20 / max(1, snot_tot)
        print(f"Ep {ep:2d}/{args.epochs} | loss={tr_loss:.3f} | seam_dice={v_dice:.3f} | err={mean_ang:.1f}° | acc@20°={acc20:.1%} | SNOT_acc@20°={snot_acc20:.1%} | {time.time()-t0:.1f}s", flush=True)
        score = v_dice + 0.5 * acc20 + 0.5 * snot_acc20
        if score > best_score:
            best_score = score
            Path(args.ckpt_out).parent.mkdir(parents=True, exist_ok=True)
            torch.save(model.state_dict(), args.ckpt_out)

    print(f"Saved best Camera-Space Normal+Seam checkpoint -> {args.ckpt_out}", flush=True)


if __name__ == "__main__":
    main()
