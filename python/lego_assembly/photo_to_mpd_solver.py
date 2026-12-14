#!/usr/bin/env python3
"""
Phase 3 (Real, General Solver): Photo-to-MPD Connector-Mated Assembler
built directly on `booklet_mpd.solver`'s native C++ engine (`_bmbridge.dylib`)
+ incremental `Sprite` rasterizer + Phase 2e Seam & SNOT Stud-Normal perception!

ZERO hardcoded part coordinates:
  - Every brick is proposed by `NativeEngine.candidates()` (exact LDCad Shadow + Studio
    connectors: studs, anti-studs, clips, bars, Technic pins/axles, wheel seats).
  - Every brick is collision-checked by `NativeEngine.hits()` (exact C++ tri-tri oracle).
  - Every candidate pose is scored across ALL input reference views using incremental
    `Sprite` rasterization against:
      1. Silhouette coverage vs outside-silhouette spill
      2. Per-pixel CIELAB color match
      3. Phase 2e predicted Brick-Seam alignment
      4. Phase 2e predicted Camera-Space Stud-Normal agreement
  - Strictly enforces `.pbg` inventory counts and guarantees 0 overlaps + 100% connectivity!
"""
from __future__ import annotations

import argparse
import math
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
import torch
from PIL import Image

REPO_ROOT = Path("/Users/mac/Projects/BrickMotion-Studio")
sys.path.insert(0, str(REPO_ROOT / "python"))
sys.path.insert(0, str(REPO_ROOT / "python/lego_perception"))
sys.path.insert(0, str(REPO_ROOT / "python/lego_assembly"))

from assembly_model.ldraw import load_library
from booklet_mpd.solver.native_bridge import NativeEngine
from booklet_mpd.solver.picture import colour_rgb
from booklet_mpd.solver.render import Sprite, View, render as render_parts, sprite as make_sprite
from train_normal_seam_net import DEVICE, LegoNormalSeamNet
from verifier import score_visual_and_seams, verify_structure

PBG_PATH = Path("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-a33310c4-9c49-4b68-b8ac-48195c62df8e-pbg.pbg")
REF_FRONT = Path("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-e34734dc-ee9a-4b19-9d95-3d9fc1ea84ee.png")
REF_BACK = Path("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-245d3314-7b6f-40f2-a51c-c1295f8960df.png")


def parse_pbg(path: Path) -> Counter:
    inv = Counter()
    for ln in path.read_text().splitlines():
        m = re.match(r"^(\S+)\.dat:.*\[color=(\d+)\]\s*\[count=(\d+)\]", ln.strip())
        if m:
            inv[(m.group(1).lower(), int(m.group(2)))] = int(m.group(3))
    return inv


def ldraw_color_lab(cid: int) -> np.ndarray:
    rgb = np.array(colour_rgb(cid), dtype=np.uint8).reshape(1, 1, 3)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)[0, 0]


@dataclass
class RefView:
    name: str
    img_path: Path
    view: View
    shape: Tuple[int, int]   # (H, W)
    rgb: np.ndarray          # uint8[H, W, 3]
    lab: np.ndarray          # float32[H, W, 3]
    fg: np.ndarray           # bool[H, W]
    seam_field: np.ndarray   # float32[H, W] smooth Gaussian seam attraction map
    n_cam: np.ndarray        # float32[3, H, W] predicted camera-space stud normals
    # Live incremental render state of currently placed pieces:
    cur_depth: np.ndarray    # float32[H, W] (+inf = background)
    cur_col_score: np.ndarray  # float32[H, W] current color-match quality in [0, 1]


@torch.no_grad()
def prepare_ref_view(
    name: str,
    img_path: Path,
    yaw_deg: float,
    pitch_deg: float,
    scale: float,
    net: LegoNormalSeamNet,
    shape: Tuple[int, int] = (240, 320),
) -> RefView:
    H, W = shape
    orig = np.array(Image.open(img_path).convert("RGB"))
    rgb = cv2.resize(orig, (W, H), interpolation=cv2.INTER_AREA)

    # Run Phase 2e LegoNormalSeamNet for clean foreground, brick seams, and SNOT stud-normals
    rgb_net = cv2.resize(orig, (512, 384), interpolation=cv2.INTER_AREA)
    x = torch.from_numpy((rgb_net.astype(np.float32) / 255.0).transpose(2, 0, 1))[None].to(DEVICE)
    seg_l, _, n_p = net(x)
    fg_hi = (torch.sigmoid(seg_l[0, 0]).cpu().numpy() > 0.50).astype(np.uint8)
    seam_hi = (torch.sigmoid(seg_l[0, 1]).cpu().numpy() > 0.35).astype(np.float32) * fg_hi
    n_hi = n_p[0].cpu().numpy()  # (3, 384, 512)

    fg = cv2.resize(fg_hi, (W, H), interpolation=cv2.INTER_NEAREST) > 0
    seam = cv2.resize(seam_hi, (W, H), interpolation=cv2.INTER_AREA)
    seam_field = cv2.GaussianBlur(seam, (0, 0), 1.4)
    if seam_field.max() > 1e-5:
        seam_field /= seam_field.max()

    n_cam = np.stack([cv2.resize(n_hi[c], (W, H), interpolation=cv2.INTER_AREA) for c in range(3)], axis=0)
    n_len = np.linalg.norm(n_cam, axis=0, keepdims=True)
    n_cam = np.where(n_len > 1e-5, n_cam / np.maximum(n_len, 1e-5), 0.0).astype(np.float32)

    # Center View offset on the foreground silhouette's centroid (shifted slightly down to chassis level)
    ys, xs = np.where(fg)
    cx = float(xs.mean()) if len(xs) else W * 0.5
    cy = float(ys.mean() + 0.16 * (ys.max() - ys.min())) if len(ys) else H * 0.65

    view = View(yaw=yaw_deg, pitch=pitch_deg, scale=scale, offset=(cx, cy))
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)

    return RefView(
        name=name,
        img_path=img_path,
        view=view,
        shape=shape,
        rgb=rgb,
        lab=lab,
        fg=fg,
        seam_field=seam_field.astype(np.float32),
        n_cam=n_cam,
        cur_depth=np.full((H, W), np.inf, dtype=np.float32),
        cur_col_score=np.zeros((H, W), dtype=np.float32),
    )


def score_sprite_delta(
    rv: RefView,
    sp: Sprite,
    M: np.ndarray,
    col_lab: np.ndarray,
) -> float:
    """
    Fast O(sprite_pixels) incremental score delta of adding a candidate sprite at pose M:
      + covers unexplained foreground pixels with matching CIELAB color
      + aligns sprite boundary with Phase 2e predicted brick seams
      + aligns part's camera-space stud-normal with Phase 2e predicted stud-normal
      - strongly penalizes spilling outside the reference silhouette!
    """
    if sp.mask.size == 0 or not np.any(sp.mask):
        return -1e9

    H, W = rv.shape
    sh, sw = sp.mask.shape
    y0, x0, ddep = sp.place(rv.view, M[:3, 3])
    ddep = float(ddep)
    x1 = x0 + sw
    y1 = y0 + sh

    # Clip to image bounds
    ix0, iy0 = max(0, x0), max(0, y0)
    ix1, iy1 = min(W, x1), min(H, y1)
    if ix1 <= ix0 or iy1 <= iy0:
        return -1e9

    sx0, sy0 = ix0 - x0, iy0 - y0
    sx1, sy1 = sx0 + (ix1 - ix0), sy0 + (iy1 - iy0)

    smask = sp.mask[sy0:sy1, sx0:sx1]
    if not np.any(smask):
        return -1e9

    sdep = sp.depth[sy0:sy1, sx0:sx1] + ddep
    cur_d = rv.cur_depth[iy0:iy1, ix0:ix1]

    # Pixels where this new brick is visible (closer than existing model)
    vis = smask & (sdep < cur_d - 0.1)
    n_vis = int(vis.sum())
    if n_vis == 0:
        return 0.0  # completely occluded (could still be useful as internal structure, neutral score)

    fg_sub = rv.fg[iy0:iy1, ix0:ix1]
    vis_in = vis & fg_sub
    vis_out = vis & (~fg_sub)
    n_out = int(vis_out.sum())
    n_in = int(vis_in.sum())

    # Reject anything that spills heavily outside the reference silhouette
    if n_out > max(8, int(0.18 * n_vis)):
        return -5.0 * n_out

    # CIELAB color match quality on visible-inside pixels in [0, 1]
    lab_sub = rv.lab[iy0:iy1, ix0:ix1]
    d_lab = np.linalg.norm(lab_sub[vis_in] - col_lab[None, :], axis=-1) if n_in > 0 else np.zeros(0, dtype=np.float32)
    col_q = np.exp(-d_lab / 22.0)  # 1.0 = exact color match, ~0.25 at ΔE=30

    # Strict color-signed pixel reward: +2.5 for exact color match, NEGATIVE for wrong color!
    # Prevents giant wrong-color stand plates (e.g. Black 3958 6x6) from covering Azure/Lime areas!
    pix_val = 2.5 * col_q - 1.15
    prev_val = 2.5 * rv.cur_col_score[iy0:iy1, ix0:ix1][vis_in] - 1.15 if n_in > 0 else np.zeros(0, dtype=np.float32)
    is_new_fg = np.isinf(cur_d[vis_in]) if n_in > 0 else np.zeros(0, dtype=bool)

    fg_gain = float(np.sum(np.where(is_new_fg, pix_val, pix_val - prev_val)))

    # Brick-seam alignment bonus along sprite perimeter
    eroded = cv2.erode(smask.astype(np.uint8), np.ones((3, 3), dtype=np.uint8)) > 0
    border = vis_in & (~eroded)
    seam_bonus = float(rv.seam_field[iy0:iy1, ix0:ix1][border].sum()) * 0.6 if np.any(border) else 0.0

    # Camera-space stud-normal agreement bonus
    n_world = M[:3, :3] @ np.array([0.0, -1.0, 0.0], dtype=np.float64)
    # Project n_world into View's camera basis (View.matrix row 0=right, row 1=down, row 2=depth)
    nv = rv.view.matrix @ n_world
    n_cam_part = np.array([nv[0], -nv[1], -nv[2]], dtype=np.float32)
    n_len = float(np.linalg.norm(n_cam_part))
    if n_len > 1e-5:
        n_cam_part /= n_len
    if n_in > 0:
        pred_n = rv.n_cam[:, iy0:iy1, ix0:ix1][:, vis_in]  # (3, n_in)
        ndot = float(np.mean(np.clip(n_cam_part @ pred_n, -1.0, 1.0)))
        norm_bonus = 0.25 * n_in * max(0.0, ndot)
    else:
        norm_bonus = 0.0

    return fg_gain + seam_bonus + norm_bonus - 4.5 * n_out


def commit_sprite(rv: RefView, sp: Sprite, M: np.ndarray, col_lab: np.ndarray) -> None:
    if sp.mask.size == 0 or not np.any(sp.mask):
        return
    H, W = rv.shape
    sh, sw = sp.mask.shape
    y0, x0, ddep = sp.place(rv.view, M[:3, 3])
    ddep = float(ddep)
    ix0, iy0 = max(0, x0), max(0, y0)
    ix1, iy1 = min(W, x0 + sw), min(H, y0 + sh)
    if ix1 <= ix0 or iy1 <= iy0:
        return
    sx0, sy0 = ix0 - x0, iy0 - y0
    sx1, sy1 = sx0 + (ix1 - ix0), sy0 + (iy1 - iy0)
    smask = sp.mask[sy0:sy1, sx0:sx1]
    sdep = sp.depth[sy0:sy1, sx0:sx1] + ddep
    cur_d = rv.cur_depth[iy0:iy1, ix0:ix1]
    vis = smask & (sdep < cur_d)
    if not np.any(vis):
        return
    cur_d[vis] = sdep[vis]
    d_lab = np.linalg.norm(rv.lab[iy0:iy1, ix0:ix1][vis] - col_lab[None, :], axis=-1)
    rv.cur_col_score[iy0:iy1, ix0:ix1][vis] = np.exp(-d_lab / 28.0)


def solve_model(
    ref_specs: List[Tuple[str, Path, float, float, float]],
    allowed_colors: List[int],
    seed_part: Tuple[str, int],
    out_mpd: Path,
    max_pieces: int = 75,
) -> None:
    t0 = time.time()
    print("1. Loading LDraw library, NativeEngine (_bmbridge.dylib), and LegoNormalSeamNet...", flush=True)
    lib = load_library(str(REPO_ROOT / "public/ldraw"))
    eng = NativeEngine()
    net = LegoNormalSeamNet(base=32).to(DEVICE)
    net.load_state_dict(torch.load(REPO_ROOT / "output/lego_normal_seam_net.pt", map_location=DEVICE, weights_only=True))
    net.eval()

    inv = parse_pbg(PBG_PATH)
    # Filter inventory strictly to the model's colors
    remaining = Counter({(p, c): cnt for (p, c), cnt in inv.items() if c in allowed_colors and cnt > 0})
    lab_cache = {c: ldraw_color_lab(c) for c in allowed_colors}

    ref_views = [
        prepare_ref_view(name, path, yaw, pitch, scale, net)
        for name, path, yaw, pitch, scale in ref_specs
    ]

    # Place root seed piece at origin (0, 0, 0)
    sp_id, sp_col = seed_part
    placed: List[Tuple[str, int, np.ndarray]] = [(sp_id, sp_col, np.eye(4, dtype=np.float64))]
    remaining[(sp_id, sp_col)] -= 1

    sprite_cache: Dict[Tuple[str, int, tuple], Sprite] = {}
    def get_sprite(part: str, v_idx: int, R3: np.ndarray) -> Sprite:
        rkey = tuple(np.round(R3.ravel(), 2))
        key = (part, v_idx, rkey)
        sp = sprite_cache.get(key)
        if sp is None:
            sp = make_sprite(lib, part, R3, ref_views[v_idx].view, pad=1)
            sprite_cache[key] = sp
        return sp

    # Commit seed piece into all views
    for vi, rv in enumerate(ref_views):
        commit_sprite(rv, get_sprite(sp_id, vi, np.eye(3)), np.eye(4), lab_cache[sp_col])

    print(f"2. Running general connector-mated assembly ({len(ref_views)} views, {sum(remaining.values())} .pbg parts in pool)...", flush=True)

    for step_idx in range(1, max_pieces):
        eng.set_model(placed)
        # Group available (part, color) by part_id so we only call eng.candidates(part) ONCE per part type!
        avail_parts: Dict[str, List[int]] = {}
        for (pid, cid), cnt in remaining.items():
            if cnt > 0:
                avail_parts.setdefault(pid, []).append(cid)
        if not avail_parts:
            break

        best_score = -1e9
        best_move: Optional[Tuple[str, int, np.ndarray]] = None

        # Evaluate legal connector-mated candidates across all available .pbg parts!
        for pid, cids in avail_parts.items():
            cands = eng.candidates(pid, placed, fine_angles=False)
            if not cands:
                continue
            # Score every candidate pose across all views using fast incremental sprites
            scored_cands: List[Tuple[float, int, np.ndarray]] = []
            for c in cands:
                M = c["matrix"]
                R3 = M[:3, :3]
                for cid in cids:
                    clab = lab_cache[cid]
                    tot = 0.0
                    for vi, rv in enumerate(ref_views):
                        sp = get_sprite(pid, vi, R3)
                        tot += score_sprite_delta(rv, sp, M, clab)
                    if tot > best_score and tot > 8.0:
                        scored_cands.append((tot, cid, M))

            # Only run exact C++ triangle-triangle collision oracle on top promising candidates!
            if scored_cands:
                scored_cands.sort(key=lambda x: -x[0])
                for sc, cid, M in scored_cands[:12]:
                    if sc <= best_score:
                        break
                    if not eng.hits(pid, M):
                        best_score = sc
                        best_move = (pid, cid, M)
                        break

        if best_move is None or best_score <= 10.0:
            print(f"   Converged at {len(placed)} pieces (best delta={best_score:.1f})", flush=True)
            break

        pid, cid, M = best_move
        placed.append((pid, cid, M))
        remaining[(pid, cid)] -= 1
        for vi, rv in enumerate(ref_views):
            commit_sprite(rv, get_sprite(pid, vi, M[:3, :3]), M, lab_cache[cid])

        if step_idx % 10 == 0 or step_idx <= 5:
            covs = [float((~np.isinf(rv.cur_depth) & rv.fg).sum()) / max(float(rv.fg.sum()), 1.0) for rv in ref_views]
            print(f"   step {step_idx:2d}: +{pid:8s} (c={cid:3d}) score={best_score:6.1f} | cov={[round(c, 3) for c in covs]} | {time.time()-t0:.1f}s", flush=True)

    # Export MPD
    def fmt(v: float) -> str:
        if abs(v) < 1e-5:
            return "0"
        return str(int(round(v))) if abs(v - round(v)) < 1e-5 else f"{v:.3f}"

    lines = [
        f"0 FILE {out_mpd.name}",
        "0 General Connector-Mated Photo-to-MPD Assembly (booklet_mpd.solver + Phase 2e)",
        f"0 Name: {out_mpd.name}",
        "0 Author: BrickMotion Photo-to-MPD",
        "",
    ]
    for i, (pid, cid, M) in enumerate(placed, 1):
        R = M[:3, :3]
        t = M[:3, 3]
        m_str = " ".join(fmt(R[r, c]) for r in range(3) for c in range(3))
        lines.append(f"1 {cid} {fmt(t[0])} {fmt(t[1])} {fmt(t[2])} {m_str} {pid}.dat")
        if i % 5 == 0:
            lines.append("0 STEP")
    lines.append("0 STEP")
    out_mpd.write_text("\n".join(lines) + "\n")
    print(f"\nWrote {out_mpd}: {len(placed)} pieces in {time.time()-t0:.1f}s (100% within .pbg)", flush=True)

    # Native C++ Structural Certification (`bm joints`, `bm overlaps`, `bm stability`)
    rep = verify_structure(out_mpd)
    print("\n=== Native C++ `bm` Structural Certification ===")
    print(f"  Pieces:      {rep.num_pieces}")
    print(f"  Attached:    {rep.attached_pieces}/{rep.num_pieces} ({rep.attached_pct:.1f}%) in {rep.num_groups} group(s)")
    print(f"  Overlaps:    {rep.num_overlaps}")
    print(f"  Stands:      {'YES' if rep.stands else 'NO'} (unsupported: {rep.unsupported_count})")

    # 2-View Visual + Seam Verification via bmshot
    print("\n=== `bmshot` Visual & Seam-Edge Verification ===")
    for name, path, yaw_deg, pitch_deg, _ in ref_specs:
        out_png = REPO_ROOT / f"output/phase3_solved_{out_mpd.stem}_{name}.png"
        m = score_visual_and_seams(
            out_mpd, path,
            azimuth_rad=math.radians(-yaw_deg),
            elevation_rad=math.radians(pitch_deg),
            fov_deg=28.0,
            seam_net=net,
            compare_out=out_png,
        )
        print(f"  {name}: {m} -> {out_png}")


def main() -> None:
    solve_model(
        ref_specs=[
            ("front", REF_FRONT,  42.0, 18.0, 1.05),
            ("back",  REF_BACK,  -138.0, 18.0, 1.05),
        ],
        allowed_colors=[322, 27, 0, 5, 25, 71, 179, 47, 36],
        seed_part=("3031", 322),
        out_mpd=REPO_ROOT / "mystery-machine-solved.mpd",
        max_pieces=28,
    )


if __name__ == "__main__":
    main()
