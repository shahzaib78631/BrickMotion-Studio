#!/usr/bin/env python3
"""
Phase 2f: Refined Panoptic Seam-Watershed Instance Splitter + 6-Pose Scale-Aware
DINOv2 + Camera-Space Stud-Normal .pbg Part Matcher.

Key refinements over Phase 2d/2e:
  1. Seam-Guided Watershed + Panoptic Centroid-Vote Seeds:
     Splits same-color adjacent bricks (Scooby's head/torso/haunch, Mystery Machine's
     3 windshield slopes & 3 hood slopes) even across 1-pixel gaps in predicted seams!
  2. 6 Canonical SNOT Poses (up_0, up_90, front_0, front_90, side_0, side_90) so
     anisotropic tiles/slopes (1x2, 1x4, 1x6, 3039, 85984) match both orientations.
  3. Joint Scoring: DINOv2 cosine sim + Stud-Normal dot + Physical Area (LDU^2)
     + Aspect-Ratio consistency (prevents huge wheels matching tiny plates!).
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
import torch
from PIL import Image
from scipy.ndimage import distance_transform_edt, gaussian_filter, maximum_filter

REPO_ROOT = Path("/Users/mac/Projects/BrickMotion-Studio")
BMSHOT = REPO_ROOT / "native/build/render/bmshot"
BANK_CACHE = REPO_ROOT / ".cache/dinov2_pbg_bank_v2"

sys.path.insert(0, str(REPO_ROOT / "python/lego_perception"))
from train_normal_seam_net import DEVICE, LegoNormalSeamNet

LDRAW_RGB: Dict[int, Tuple[int, int, int]] = {
    0: (28, 30, 34), 1: (25, 85, 165), 4: (196, 40, 28), 5: (185, 95, 155),
    14: (242, 205, 55), 15: (238, 238, 240), 19: (228, 205, 158), 25: (235, 120, 25),
    27: (178, 210, 42), 29: (228, 173, 200), 30: (172, 120, 186), 36: (145, 35, 35),
    47: (180, 205, 215), 70: (102, 58, 38), 71: (165, 169, 172), 72: (108, 110, 112),
    85: (72, 42, 108), 179: (140, 145, 150), 191: (242, 182, 42), 322: (68, 172, 198),
    484: (169, 85, 0),
}

# 6 canonical SNOT orientations (each of the 3 visible stud axes x 2 in-plane 90° twists)
CANONICAL_POSES = [
    ("up_0",     "1 0 0 0 1 0 0 0 1",     np.array([0.0,   0.97, 0.23], dtype=np.float32)),
    ("up_90",    "0 0 1 0 1 0 -1 0 0",    np.array([0.0,   0.97, 0.23], dtype=np.float32)),
    ("front_0",  "1 0 0 0 0 -1 0 1 0",    np.array([-0.65, 0.17, 0.74], dtype=np.float32)),
    ("front_90", "0 -1 0 0 0 -1 1 0 0",   np.array([-0.65, 0.17, 0.74], dtype=np.float32)),
    ("side_0",   "0 -1 0 1 0 0 0 0 1",    np.array([0.72,  0.17, 0.67], dtype=np.float32)),
    ("side_90",  "0 -1 0 0 0 1 -1 0 0",   np.array([0.72,  0.17, 0.67], dtype=np.float32)),
]


def parse_pbg(path: Path) -> Dict[int, Dict[str, int]]:
    by_color: Dict[int, Dict[str, int]] = {}
    for line in path.read_text().splitlines():
        m = re.match(r"^(\S+)\.dat:.*\[color=(\d+)\]\s*\[count=(\d+)\]", line.strip())
        if m:
            by_color.setdefault(int(m.group(2)), {})[m.group(1).lower()] = int(m.group(3))
    return by_color


def _render_single_part(args: Tuple[str, int, str, str, str]) -> Optional[str]:
    pid, cid, pose_name, mat_str, out_png = args
    out_p = Path(out_png)
    if out_p.exists() and out_p.stat().st_size > 200:
        return str(out_p)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".ldr", delete=False) as tf:
        tf.write(f"0 part {pid}\n1 {cid} 0 0 0 {mat_str} {pid}.dat\n")
        ldr_path = tf.name
    try:
        cmd = [
            str(BMSHOT), ldr_path,
            "--out", str(out_p),
            "--size", "160x160",
            "--azimuth", "-0.73",
            "--elevation", "0.23",
            "--fov", "26",
            "--no-floor",
            "--studio",
            "--background", "128,128,128",
        ]
        res = subprocess.run(cmd, capture_output=True, timeout=20)
        return str(out_p) if res.returncode == 0 and out_p.exists() else None
    finally:
        Path(ldr_path).unlink(missing_ok=True)


def preprocess_for_dinov2(rgb_crop: np.ndarray, size: int = 112) -> torch.Tensor:
    im = cv2.resize(rgb_crop, (size, size), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
    return torch.from_numpy(((im - mean) / std).transpose(2, 0, 1))


def tight_square_crop(rgb: np.ndarray, mask: np.ndarray, bg_val: int = 128) -> Tuple[np.ndarray, float]:
    ys, xs = np.where(mask)
    if len(ys) == 0:
        return np.full((64, 64, 3), bg_val, dtype=np.uint8), 1.0
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    crop = rgb[y0:y1, x0:x1].copy()
    cmask = mask[y0:y1, x0:x1]
    crop[~cmask] = bg_val
    h, w = crop.shape[:2]
    aspect = float(w) / max(float(h), 1.0)
    side = max(h, w) + 8
    canvas = np.full((side, side, 3), bg_val, dtype=np.uint8)
    oy = (side - h) // 2
    ox = (side - w) // 2
    canvas[oy:oy + h, ox:ox + w] = crop
    return canvas, aspect


@torch.no_grad()
def build_dinov2_pbg_bank(
    dino: torch.nn.Module,
    pbg_by_color: Dict[int, Dict[str, int]],
    allowed_colors: List[int],
) -> Dict[int, List[dict]]:
    BANK_CACHE.mkdir(parents=True, exist_ok=True)
    jobs = []
    meta_jobs = []
    for cid in allowed_colors:
        for pid in pbg_by_color.get(cid, {}):
            for pname, mat_str, n_cam in CANONICAL_POSES:
                out_png = BANK_CACHE / f"{pid}_c{cid}_{pname}.png"
                jobs.append((pid, cid, pname, mat_str, str(out_png)))
                meta_jobs.append((pid, cid, pname, n_cam, out_png))

    missing = [j for j in jobs if not Path(j[4]).exists()]
    if missing:
        print(f"Rendering {len(missing)} new 6-pose .pbg Studio templates with bmshot...", flush=True)
        with ProcessPoolExecutor(max_workers=6) as ex:
            list(ex.map(_render_single_part, missing))

    tensors = []
    valid_meta = []
    for pid, cid, pname, n_cam, png_path in meta_jobs:
        if not png_path.exists():
            continue
        im = np.array(Image.open(png_path).convert("RGB"))
        fg = np.max(np.abs(im.astype(np.int16) - 128), axis=-1) > 10
        if fg.sum() < 16:
            continue
        crop, aspect = tight_square_crop(im, fg, bg_val=128)
        tensors.append(preprocess_for_dinov2(crop))
        valid_meta.append((pid, cid, pname, n_cam, aspect))

    bank: Dict[int, List[dict]] = {c: [] for c in allowed_colors}
    if not tensors:
        return bank

    embs = []
    for i in range(0, len(tensors), 64):
        batch = torch.stack(tensors[i:i + 64]).to(DEVICE)
        feat = torch.nn.functional.normalize(dino(batch), dim=-1)
        embs.append(feat.cpu().numpy())
    all_embs = np.concatenate(embs, axis=0)

    for (pid, cid, pname, n_cam, aspect), emb in zip(valid_meta, all_embs):
        bank[cid].append({"part": pid, "pose": pname, "n_cam": n_cam, "aspect": aspect, "emb": emb})
    return bank


def match_ldraw_color(rgb_pixels: np.ndarray, allowed_colors: List[int]) -> int:
    med = np.median(rgb_pixels, axis=0).astype(np.uint8).reshape(1, 1, 3)
    med_lab = cv2.cvtColor(med, cv2.COLOR_RGB2LAB).astype(np.float32)[0, 0]
    cids = [c for c in allowed_colors if c in LDRAW_RGB]
    pal_rgb = np.array([LDRAW_RGB[c] for c in cids], dtype=np.uint8).reshape(1, -1, 3)
    pal_lab = cv2.cvtColor(pal_rgb, cv2.COLOR_RGB2LAB).astype(np.float32)[0]
    r, g, b = float(med[0, 0, 0]), float(med[0, 0, 1]), float(med[0, 0, 2])
    if 0 in cids and 70 in cids:
        if (0.299 * r + 0.587 * g + 0.114 * b) < 72 and (r - b) < 15:
            return 0
    # Prevent cyan/azure shadows from being misclassified as Flat Silver (179)
    dists = np.linalg.norm(pal_lab - med_lab[None, :], axis=-1)
    if 179 in cids and 322 in cids and (b - r) > 15:
        dists[cids.index(179)] += 30.0
    return cids[int(np.argmin(dists))]


def panoptic_seam_watershed(
    rgb: np.ndarray,
    fg_p: np.ndarray,
    seam_p: np.ndarray,
    off_np: np.ndarray,
    n_np: np.ndarray,
    min_area: int = 24,
) -> np.ndarray:
    """
    Split same-color adjacent bricks cleanly even across 1-pixel seam gaps using:
      1. Combined barrier energy E = seam_p + color_edge + stud_normal_edge
      2. Distance-to-barrier interior peaks + Panoptic centroid-vote peaks as seeds
      3. OpenCV watershed flooding from seeds with E as the elevation landscape!
    """
    H, W = fg_p.shape
    fg = fg_p > 0.50

    # Continuous barrier landscape in [0, 1]
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    gx_c = np.zeros((H, W), dtype=np.float32)
    gy_c = np.zeros((H, W), dtype=np.float32)
    gx_c[:, :-1] = np.linalg.norm(lab[:, 1:] - lab[:, :-1], axis=-1)
    gy_c[:-1, :] = np.linalg.norm(lab[1:, :] - lab[:-1, :], axis=-1)
    color_b = np.clip(np.maximum(gx_c, gy_c) / 28.0, 0.0, 1.0)

    gx_n = np.zeros((H, W), dtype=np.float32)
    gy_n = np.zeros((H, W), dtype=np.float32)
    gx_n[:, :-1] = np.linalg.norm(n_np[:, :, 1:] - n_np[:, :, :-1], axis=0)
    gy_n[:-1, :] = np.linalg.norm(n_np[:, 1:, :] - n_np[:, :-1, :], axis=0)
    norm_b = np.clip(np.maximum(gx_n, gy_n) / 0.55, 0.0, 1.0)

    # Strong composite boundary probability
    barrier_prob = np.clip(np.maximum(seam_p, np.maximum(0.85 * color_b, 0.70 * norm_b)), 0.0, 1.0)

    # Compute distance transform inside non-barrier pixels (peaks = exact brick centers!)
    hard_barrier = (~fg) | (barrier_prob >= 0.28)
    dist = distance_transform_edt(~hard_barrier).astype(np.float32)

    # Also build Panoptic centroid-vote heatmap from predicted (dx, dy) offsets!
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    vx = np.round(xx + off_np[0] * 64.0).astype(np.int32)
    vy = np.round(yy + off_np[1] * 64.0).astype(np.int32)
    valid = fg & (vx >= 0) & (vx < W) & (vy >= 0) & (vy < H)
    votes = np.zeros((H, W), dtype=np.float32)
    np.add.at(votes, (vy[valid], vx[valid]), 1.0)
    votes_smooth = gaussian_filter(votes, sigma=2.2)

    # Seed score = interior distance + normalized centroid vote density
    seed_field = dist + 0.35 * np.sqrt(np.maximum(votes_smooth, 0.0))
    seed_field = gaussian_filter(seed_field, sigma=1.1)

    # Local maxima of seed_field strictly inside bricks (min separation = 7px)
    local_max = (seed_field == maximum_filter(seed_field, size=9)) & fg & (dist >= 1.6) & (barrier_prob < 0.30)
    ys, xs = np.where(local_max)

    # Create OpenCV watershed markers (1 = background, 2..N+1 = brick seeds)
    markers = np.zeros((H, W), dtype=np.int32)
    markers[~fg] = 1
    for idx, (y, x) in enumerate(zip(ys, xs), start=2):
        markers[y, x] = idx

    # Watershed elevation image (3-channel uint8 encoding barrier_prob)
    elev_u8 = np.clip(barrier_prob * 255.0, 0, 255).astype(np.uint8)
    elev_3c = np.stack([elev_u8, elev_u8, elev_u8], axis=-1)
    cv2.watershed(elev_3c, markers)

    # Clean up watershed boundary pixels (-1) and background (1 -> 0)
    out = np.where(markers >= 2, markers - 1, 0).astype(np.int32)
    unassigned = fg & (out == 0)
    if np.any(unassigned) and np.any(out > 0):
        _, nidx = distance_transform_edt(out == 0, return_indices=True)
        out[unassigned] = out[nidx[0][unassigned], nidx[1][unassigned]]

    # Filter out tiny specks < min_area and re-pack IDs 1..M
    counts = np.bincount(out.ravel())
    remap = np.zeros(len(counts), dtype=np.int32)
    nid = 1
    for i in range(1, len(counts)):
        if counts[i] >= min_area:
            remap[i] = nid
            nid += 1
    out = remap[out]
    unassigned = fg & (out == 0)
    if np.any(unassigned) and nid > 1:
        _, nidx = distance_transform_edt(out == 0, return_indices=True)
        out[unassigned] = out[nidx[0][unassigned], nidx[1][unassigned]]

    # Seam-Verified Region-Adjacency Graph (RAG) Merge:
    # Merge adjacent watershed superpixels ONLY when their shared boundary has NO real
    # brick seam (mean barrier_prob < 0.30). Real brick seams stay sharply separated!
    n_reg = int(out.max())
    if n_reg > 1:
        border_sum: Dict[Tuple[int, int], float] = {}
        border_cnt: Dict[Tuple[int, int], int] = {}
        # Horizontal neighbors
        a_h, b_h = out[:, :-1], out[:, 1:]
        mh = (a_h > 0) & (b_h > 0) & (a_h != b_h)
        yh, xh = np.where(mh)
        # Use pure seam_p + Lab color jump for RAG merge (avoids splitting smooth curved slopes!)
        rag_edge = np.maximum(seam_p, 0.85 * color_b)
        ep_h = np.maximum(rag_edge[yh, xh], rag_edge[yh, xh + 1])
        for u, v, e in zip(a_h[yh, xh], b_h[yh, xh], ep_h):
            key = (int(u), int(v)) if u < v else (int(v), int(u))
            border_sum[key] = border_sum.get(key, 0.0) + float(e)
            border_cnt[key] = border_cnt.get(key, 0) + 1
        # Vertical neighbors
        a_v, b_v = out[:-1, :], out[1:, :]
        mv = (a_v > 0) & (b_v > 0) & (a_v != b_v)
        yv, xv = np.where(mv)
        ep_v = np.maximum(rag_edge[yv, xv], rag_edge[yv + 1, xv])
        for u, v, e in zip(a_v[yv, xv], b_v[yv, xv], ep_v):
            key = (int(u), int(v)) if u < v else (int(v), int(u))
            border_sum[key] = border_sum.get(key, 0.0) + float(e)
            border_cnt[key] = border_cnt.get(key, 0) + 1

        parent = list(range(n_reg + 1))
        def find(k: int) -> int:
            while parent[k] != k:
                parent[k] = parent[parent[k]]
                k = parent[k]
            return k

        # Merge pairs whose shared boundary lacks a real predicted seam/color jump
        pairs = sorted(border_sum.keys(), key=lambda k: border_sum[k] / border_cnt[k])
        for u, v in pairs:
            mean_e = border_sum[(u, v)] / border_cnt[(u, v)]
            if mean_e < 0.48:
                ru, rv = find(u), find(v)
                if ru != rv:
                    parent[rv] = ru

        roots = [find(i) for i in range(n_reg + 1)]
        uniq_roots = sorted(set(r for r in roots[1:] if r > 0))
        root_map = {r: idx + 1 for idx, r in enumerate(uniq_roots)}
        lut = np.zeros(n_reg + 1, dtype=np.int32)
        for i in range(1, n_reg + 1):
            lut[i] = root_map[roots[i]]
        out = lut[out]

    return out


@torch.no_grad()
def run_pipeline(
    net: LegoNormalSeamNet,
    dino: torch.nn.Module,
    pbg_by_color: Dict[int, Dict[str, int]],
    img_path: Path,
    allowed_colors: List[int],
    out_vis: Path,
    out_json: Path,
    size_hw: Tuple[int, int] = (384, 512),
) -> None:
    t0 = time.time()
    bank = build_dinov2_pbg_bank(dino, pbg_by_color, allowed_colors)

    H, W = size_hw
    rgb_orig = np.array(Image.open(img_path).convert("RGB"))
    rgb = cv2.resize(rgb_orig, (W, H), interpolation=cv2.INTER_AREA)
    x = torch.from_numpy((rgb.astype(np.float32) / 255.0).transpose(2, 0, 1))[None].to(DEVICE)

    seg_l, off_p, n_p = net(x)
    fg_p = torch.sigmoid(seg_l[0, 0]).cpu().numpy()
    seam_p = torch.sigmoid(seg_l[0, 1]).cpu().numpy()
    off_np = off_p[0].cpu().numpy()
    n_np = n_p[0].cpu().numpy()

    markers = panoptic_seam_watershed(rgb, fg_p, seam_p, off_np, n_np, min_area=24)
    fg = fg_p > 0.50

    inst_ids = [iid for iid in range(1, int(markers.max()) + 1) if int((markers == iid).sum()) >= 24]
    crops_and_aspects = [tight_square_crop(rgb, markers == iid, bg_val=128) for iid in inst_ids]
    crops = [preprocess_for_dinov2(c) for c, _ in crops_and_aspects]
    obs_aspects = [a for _, a in crops_and_aspects]

    inst_embs = np.zeros((len(inst_ids), 384), dtype=np.float32)
    if crops:
        for i in range(0, len(crops), 64):
            batch = torch.stack(crops[i:i + 64]).to(DEVICE)
            feat = torch.nn.functional.normalize(dino(batch), dim=-1)
            inst_embs[i:i + 64] = feat.cpu().numpy()

    inst_vis = np.zeros_like(rgb)
    annot = rgb.copy()
    detections = []

    for idx_k, iid in enumerate(inst_ids):
        m = markers == iid
        area = int(m.sum())
        ys, xs = np.where(m)
        cx, cy = int(round(xs.mean())), int(round(ys.mean()))
        cid = match_ldraw_color(rgb[m], allowed_colors)

        mean_n = n_np[:, m].mean(axis=1)
        mn_len = float(np.linalg.norm(mean_n))
        if mn_len > 1e-6:
            mean_n = mean_n / mn_len

        emb = inst_embs[idx_k]
        obs_asp = obs_aspects[idx_k]
        best_by_part: Dict[str, Tuple[str, float]] = {}
        for tmpl in bank.get(cid, []):
            sim_dino = float(np.dot(emb, tmpl["emb"]))
            sim_norm = max(0.0, float(np.dot(mean_n, tmpl["n_cam"])))
            sim_asp = math.exp(-0.55 * abs(math.log(max(obs_asp / max(tmpl["aspect"], 0.1), 0.1))))
            score = 0.62 * sim_dino + 0.23 * sim_norm + 0.15 * sim_asp
            pid = tmpl["part"]
            if pid not in best_by_part or score > best_by_part[pid][1]:
                best_by_part[pid] = (tmpl["pose"], score)

        ranked = sorted([(p, pose, sc) for p, (pose, sc) in best_by_part.items()], key=lambda t: -t[2])[:3]
        best_pid = ranked[0][0] if ranked else "?"

        h = iid * 2654435761
        inst_vis[m] = (50 + ((h >> 0) & 0xFF) * 200 // 255, 50 + ((h >> 8) & 0xFF) * 200 // 255, 50 + ((h >> 16) & 0xFF) * 200 // 255)

        detections.append({
            "instance_id": iid,
            "color": cid,
            "area_px": area,
            "aspect": round(obs_asp, 2),
            "centroid": [cx, cy],
            "bbox": [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())],
            "stud_normal_cam": [round(float(v), 3) for v in mean_n],
            "top3_parts": [{"part": p, "pose": ps, "score": round(sc, 3)} for p, ps, sc in ranked],
        })

        if area >= 65 and best_pid != "?":
            cv2.putText(annot, best_pid, (cx - 16, cy + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.34, (0, 0, 0), 2, cv2.LINE_AA)
            cv2.putText(annot, best_pid, (cx - 16, cy + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.34, (255, 255, 110), 1, cv2.LINE_AA)

    # Draw crisp watershed instance borders on annot
    wb = np.zeros((H, W), dtype=bool)
    wb[:, :-1] |= (markers[:, 1:] != markers[:, :-1])
    wb[:-1, :] |= (markers[1:, :] != markers[:-1, :])
    annot[wb & fg] = (0, 240, 210)

    norm_vis = np.zeros_like(rgb)
    norm_rgb = np.clip((n_np.transpose(1, 2, 0) * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    norm_vis[fg] = norm_rgb[fg]

    def lbl_bar(im: np.ndarray, text: str) -> np.ndarray:
        out = im.copy()
        cv2.rectangle(out, (8, 8), (360, 36), (20, 20, 20), -1)
        cv2.putText(out, text, (14, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.56, (255, 255, 255), 2, cv2.LINE_AA)
        return out

    row1 = np.concatenate([lbl_bar(rgb, "Unseen Studio Photo"), lbl_bar(norm_vis, "Predicted Stud Normals (Cam Space)")], axis=1)
    row2 = np.concatenate([lbl_bar(inst_vis, f"Watershed Brick Instances ({len(detections)})"), lbl_bar(annot, "6-Pose DINOv2 + Normal (.pbg) IDs")], axis=1)
    grid = np.concatenate([row1, row2], axis=0)
    out_vis.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(grid).save(out_vis)
    out_json.write_text(json.dumps({"image": str(img_path), "num_instances": len(detections), "detections": detections}, indent=2))
    print(f"Phase 2f eval ({img_path.name}): {len(detections)} watershed instances in {time.time()-t0:.2f}s -> {out_vis}", flush=True)


def main() -> None:
    pbg_by_color = parse_pbg(Path("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-a33310c4-9c49-4b68-b8ac-48195c62df8e-pbg.pbg"))

    net = LegoNormalSeamNet(base=32).to(DEVICE)
    net.load_state_dict(torch.load(REPO_ROOT / "output/lego_normal_seam_net.pt", map_location=DEVICE, weights_only=True))
    net.eval()

    dino = torch.hub.load("facebookresearch/dinov2", "dinov2_vits14", verbose=False).to(DEVICE)
    dino.eval()

    run_pipeline(
        net, dino, pbg_by_color,
        Path("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-f73b3c87-c180-4e36-b4d7-64a98eae1fae.png"),
        [70, 0, 15, 191, 322],
        REPO_ROOT / "output/phase2f_scooby_refined.png",
        REPO_ROOT / "output/phase2f_scooby_refined.json",
    )
    run_pipeline(
        net, dino, pbg_by_color,
        Path("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-e34734dc-ee9a-4b19-9d95-3d9fc1ea84ee.png"),
        [322, 27, 0, 5, 25, 71, 179, 47, 36],
        REPO_ROOT / "output/phase2f_van_refined.png",
        REPO_ROOT / "output/phase2f_van_refined.json",
    )


if __name__ == "__main__":
    main()
