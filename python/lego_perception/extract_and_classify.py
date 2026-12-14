#!/usr/bin/env python3
"""
Phase 2b: 2D Brick-Instance Extraction + .pbg-Masked Part-ID & Orientation Matcher.

Given an input LEGO render + trained LegoSeamUNet checkpoint + .pbg parts bin:
  1. Predicts (fg_prob, seam_prob, centroid_offsets) with LegoSeamUNet.
  2. Segments the foreground into discrete 2D brick instances via seam-barrier watershed
     + centroid-offset refinement.
  3. Quantizes each instance's dominant color to the .pbg LDraw color palette.
  4. Renders a fast camera-aligned template bank of candidate .pbg parts (using LDraw
     geometry projected from the estimated camera) and matches each 2D brick instance
     to its top-K (part_id, rot24) candidates strictly within the .pbg inventory!
  5. Saves an annotated visualization + `detected_instances.json` for Phase 3 (4-LDU lock).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
import torch
from PIL import Image
from scipy.ndimage import distance_transform_edt, label as cc_label

REPO_ROOT = Path("/Users/mac/Projects/BrickMotion-Studio")
sys.path.insert(0, str(REPO_ROOT / "python/lego_perception"))
sys.path.insert(0, str(REPO_ROOT / "python/sdf_solver"))

from train_seam_net import DEVICE, LegoSeamUNet
from ldraw_voxel import ROTATIONS_24, load_part_triangles

# Approximate Studio sRGB for LDraw colors in MOC-182827
LDRAW_RGB: Dict[int, Tuple[int, int, int]] = {
    0:   (28, 30, 34),     # Black
    1:   (25, 85, 165),    # Blue
    4:   (196, 40, 28),    # Red
    5:   (185, 95, 155),   # Dark Pink (flowers)
    14:  (242, 205, 55),   # Yellow
    15:  (238, 238, 240),  # White
    19:  (228, 205, 158),  # Tan
    25:  (235, 120, 25),   # Orange
    27:  (178, 210, 42),   # Lime
    29:  (228, 173, 200),  # Bright Pink
    30:  (172, 120, 186),  # Medium Lavender
    36:  (145, 35, 35),    # Trans-Red
    47:  (180, 205, 215),  # Trans-Clear
    70:  (102, 58, 38),    # Reddish Brown
    71:  (165, 169, 172),  # Light Bluish Gray
    72:  (108, 110, 112),  # Dark Bluish Gray
    85:  (72, 42, 108),    # Dark Purple
    179: (140, 145, 150),  # Flat Silver
    191: (242, 182, 42),   # Bright Light Orange
    322: (68, 172, 198),   # Medium Azure
    484: (169, 85, 0),     # Dark Orange
}


def parse_pbg(path: Path) -> Dict[int, Dict[str, int]]:
    """Returns color -> {part_id: count} from a .pbg file."""
    by_color: Dict[int, Dict[str, int]] = {}
    for line in path.read_text().splitlines():
        m = re.match(r"^(\S+)\.dat:.*\[color=(\d+)\]\s*\[count=(\d+)\]", line.strip())
        if m:
            pid, col, cnt = m.group(1), int(m.group(2)), int(m.group(3))
            by_color.setdefault(col, {})[pid] = cnt
    return by_color


@torch.no_grad()
def predict_seams(model: LegoSeamUNet, img_rgb: np.ndarray, size_hw: Tuple[int, int] = (384, 512)):
    H, W = size_hw
    rgb = cv2.resize(img_rgb, (W, H), interpolation=cv2.INTER_AREA)
    x = torch.from_numpy((rgb.astype(np.float32) / 255.0).transpose(2, 0, 1))[None].to(DEVICE)
    seg_l, off_p = model(x)
    fg_p = torch.sigmoid(seg_l[0, 0]).cpu().numpy()
    seam_p = torch.sigmoid(seg_l[0, 1]).cpu().numpy()
    off = off_p[0].cpu().numpy()  # (2, H, W)
    return rgb, fg_p, seam_p, off


def extract_2d_instances(
    rgb: np.ndarray,
    fg_p: np.ndarray,
    seam_p: np.ndarray,
    seam_thresh: float = 0.22,
    min_area: int = 24,
) -> np.ndarray:
    """
    Convert (rgb, fg_prob, seam_prob) into clean discrete 2D brick instances (int32[H, W], 0=bg):
      1. Seal 1-pixel breaks in predicted seam lines via morphological closing + 3x3 dilation.
      2. Combine with strong perceptual Lab color jumps (separates adjacent different-color bricks).
      3. Run connected components on sealed brick interiors, then reclaim seam pixels via EDT.
    """
    H, W = fg_p.shape
    fg = fg_p > 0.50

    # Seal tiny 1px breaks in predicted brick seams
    seam_raw = (seam_p >= seam_thresh).astype(np.uint8)
    k3 = np.ones((3, 3), dtype=np.uint8)
    seam_sealed = cv2.morphologyEx(seam_raw, cv2.MORPH_CLOSE, k3) > 0

    # Also mark strong Lab color discontinuities (e.g. black spot on brown, yellow tag on azure)
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    d_x = np.zeros((H, W), dtype=np.float32)
    d_y = np.zeros((H, W), dtype=np.float32)
    d_x[:, :-1] = np.linalg.norm(lab[:, 1:] - lab[:, :-1], axis=-1)
    d_y[:-1, :] = np.linalg.norm(lab[1:, :] - lab[:-1, :], axis=-1)
    color_edge = (d_x > 22.0) | (d_y > 22.0)

    barrier = seam_sealed | color_edge
    interior = fg & (~barrier)

    lbl, n = cc_label(interior)
    if n == 0:
        return np.zeros((H, W), dtype=np.int32)

    counts = np.bincount(lbl.ravel())
    keep = counts >= min_area
    keep[0] = False
    remap = np.zeros(n + 1, dtype=np.int32)
    new_id = 1
    for i in range(1, n + 1):
        if keep[i]:
            remap[i] = new_id
            new_id += 1
    markers = remap[lbl]

    # Reclaim seam-barrier foreground pixels via Euclidean distance to nearest seed
    unassigned = fg & (markers == 0)
    if np.any(unassigned) and new_id > 1:
        _, nearest_idx = distance_transform_edt(markers == 0, return_indices=True)
        markers[unassigned] = markers[nearest_idx[0][unassigned], nearest_idx[1][unassigned]]

    return markers


def match_ldraw_color(rgb_pixels: np.ndarray, allowed_colors: List[int]) -> int:
    """Match a brick instance's median RGB to the closest allowed LDraw color in Lab space."""
    med = np.median(rgb_pixels, axis=0).astype(np.uint8).reshape(1, 1, 3)
    med_lab = cv2.cvtColor(med, cv2.COLOR_RGB2LAB).astype(np.float32)[0, 0]

    cids = [c for c in allowed_colors if c in LDRAW_RGB]
    pal_rgb = np.array([LDRAW_RGB[c] for c in cids], dtype=np.uint8).reshape(1, -1, 3)
    pal_lab = cv2.cvtColor(pal_rgb, cv2.COLOR_RGB2LAB).astype(np.float32)[0]

    dists = np.linalg.norm(pal_lab - med_lab[None, :], axis=-1)
    # Tie-break warm brown vs neutral black when luminance is low
    r, g, b = float(med[0, 0, 0]), float(med[0, 0, 1]), float(med[0, 0, 2])
    if 0 in cids and 70 in cids:
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        if lum < 75 and (r - b) < 15:
            return 0
    return cids[int(np.argmin(dists))]


def render_part_silhouette_2d(
    tris: np.ndarray,
    R: np.ndarray,
    azimuth_deg: float,
    elevation_deg: float,
    out_size: int = 48,
) -> Optional[Tuple[np.ndarray, float, float]]:
    """
    Fast orthographic projection of an LDraw part mesh under rotation R from (azimuth, elevation)
    into a centered, tightly cropped binary silhouette (out_size x out_size), plus its
    projected aspect ratio and projected area in LDU^2.
    """
    if len(tris) == 0:
        return None
    rtris = np.einsum("ij,nkj->nki", R, tris)
    az = math.radians(azimuth_deg)
    el = math.radians(elevation_deg)
    # Camera basis in LDraw coords (-Y up, -Z front, +X left)
    fwd = np.array([-math.sin(az) * math.cos(el), math.sin(el), math.cos(az) * math.cos(el)])
    up_w = np.array([0.0, -1.0, 0.0])
    right = np.cross(fwd, up_w)
    right /= np.linalg.norm(right)
    up = np.cross(right, fwd)

    pts = rtris.reshape(-1, 3)
    u = pts @ right
    v = -(pts @ up)
    umin, umax = float(u.min()), float(u.max())
    vmin, vmax = float(v.min()), float(v.max())
    du = max(umax - umin, 1e-3)
    dv = max(vmax - vmin, 1e-3)
    span = max(du, dv)

    # Rasterize triangles onto out_size x out_size canvas
    pad = 4
    scale = (out_size - 2 * pad) / span
    ox = 0.5 * (umin + umax)
    oy = 0.5 * (vmin + vmax)
    px = np.round((u - ox) * scale + 0.5 * out_size).astype(np.int32)
    py = np.round((v - oy) * scale + 0.5 * out_size).astype(np.int32)
    poly = np.stack([px, py], axis=-1).reshape(-1, 3, 2)

    canvas = np.zeros((out_size, out_size), dtype=np.uint8)
    cv2.fillPoly(canvas, list(poly), 255)
    mask = canvas > 0
    area_ldu2 = float(mask.sum()) / (scale * scale)
    return mask, du / dv, area_ldu2


def build_pbg_template_bank(
    pbg_by_color: Dict[int, Dict[str, int]],
    allowed_colors: List[int],
    azimuth_deg: float = 42.0,
    elevation_deg: float = 13.0,
) -> Dict[int, List[Tuple[str, int, np.ndarray, float, float]]]:
    """
    Precompute projected 2D silhouette templates for every candidate .pbg part in allowed_colors
    across its unique orientations (deduplicated to keep matching fast).
    """
    bank: Dict[int, List[Tuple[str, int, np.ndarray, float, float]]] = {}
    part_cache: Dict[str, List[Tuple[int, np.ndarray, float, float]]] = {}

    for cid in allowed_colors:
        bank[cid] = []
        for pid in pbg_by_color.get(cid, {}):
            if pid not in part_cache:
                tris = load_part_triangles(pid, skip_studs=True)
                seen_hashes = set()
                entries = []
                # Sample 12 representative rotations (all 6 face-ups x 2 twists) for speed
                for ridx in range(len(ROTATIONS_24)):
                    res = render_part_silhouette_2d(tris, ROTATIONS_24[ridx], azimuth_deg, elevation_deg, out_size=48)
                    if res is None:
                        continue
                    mask, aspect, area_ldu2 = res
                    # Deduplicate near-identical silhouettes
                    h = cv2.resize(mask.astype(np.uint8), (12, 12), interpolation=cv2.INTER_AREA) > 0
                    key = h.tobytes()
                    if key in seen_hashes:
                        continue
                    seen_hashes.add(key)
                    entries.append((ridx, mask, aspect, area_ldu2))
                part_cache[pid] = entries
            for ridx, mask, aspect, area_ldu2 in part_cache[pid]:
                bank[cid].append((pid, ridx, mask, aspect, area_ldu2))
    return bank


def match_instance_to_pbg(
    inst_mask: np.ndarray,
    cid: int,
    bank: Dict[int, List[Tuple[str, int, np.ndarray, float, float]]],
    px_per_ldu: float,
) -> List[Tuple[str, int, float]]:
    """
    Match a 2D brick instance mask against all .pbg templates of the same LDraw color `cid`.
    Scores by: Silhouette IoU + Area Consistency (in LDU^2) + Aspect Ratio Match.
    """
    ys, xs = np.where(inst_mask)
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    bw, bh = x1 - x0, y1 - y0
    crop = inst_mask[y0:y1, x0:x1].astype(np.uint8)

    # Fit crop centered into 48x48 preserving aspect ratio (same normalization as template bank!)
    out_size, pad = 48, 4
    span = max(bw, bh)
    scale = (out_size - 2 * pad) / max(span, 1)
    nw, nh = max(1, int(round(bw * scale))), max(1, int(round(bh * scale)))
    rs = cv2.resize(crop, (nw, nh), interpolation=cv2.INTER_AREA) > 0
    obs = np.zeros((out_size, out_size), dtype=bool)
    ox = (out_size - nw) // 2
    oy = (out_size - nh) // 2
    obs[oy:oy + nh, ox:ox + nw] = rs

    obs_area_ldu2 = float(inst_mask.sum()) / max(px_per_ldu * px_per_ldu, 1e-4)
    obs_aspect = bw / max(bh, 1.0)

    best_by_part: Dict[str, Tuple[int, float]] = {}
    for pid, ridx, tmpl_mask, tmpl_aspect, tmpl_area_ldu2 in bank.get(cid, []):
        inter = float((obs & tmpl_mask).sum())
        union = float((obs | tmpl_mask).sum())
        iou = inter / max(union, 1.0)
        # Log-ratio area penalty (soft, because partial occlusion reduces observed area <= true area)
        area_ratio = obs_area_ldu2 / max(tmpl_area_ldu2, 1.0)
        if area_ratio > 1.35:
            # Observed instance is MUCH bigger than candidate part -> strong penalty!
            area_score = max(0.0, 1.0 - 0.8 * (area_ratio - 1.35))
        elif area_ratio < 0.25:
            area_score = max(0.0, area_ratio / 0.25)
        else:
            area_score = 1.0 - 0.25 * abs(math.log(max(area_ratio, 0.1)))
        aspect_score = math.exp(-0.6 * abs(math.log(max(obs_aspect / max(tmpl_aspect, 0.1), 0.1))))
        score = 0.65 * iou + 0.25 * area_score + 0.10 * aspect_score

        if pid not in best_by_part or score > best_by_part[pid][1]:
            best_by_part[pid] = (ridx, score)

    ranked = [(pid, ridx, sc) for pid, (ridx, sc) in best_by_part.items()]
    ranked.sort(key=lambda t: -t[2])
    return ranked[:3]


def process_image(
    model: LegoSeamUNet,
    img_path: Path,
    pbg_by_color: Dict[int, Dict[str, int]],
    allowed_colors: List[int],
    azimuth_deg: float,
    elevation_deg: float,
    approx_height_ldu: float,
    out_vis: Path,
    out_json: Path,
) -> None:
    t0 = time.time()
    img_rgb = np.array(Image.open(img_path).convert("RGB"))
    rgb, fg_p, seam_p, off = predict_seams(model, img_rgb)
    markers = extract_2d_instances(rgb, fg_p, seam_p, seam_thresh=0.22, min_area=24)

    # Estimate rough pixels-per-LDU scale from foreground silhouette height
    ys_fg, _ = np.where(markers > 0)
    sil_h_px = float(ys_fg.max() - ys_fg.min()) if len(ys_fg) else 200.0
    px_per_ldu = sil_h_px / approx_height_ldu

    bank = build_pbg_template_bank(pbg_by_color, allowed_colors, azimuth_deg, elevation_deg)

    n_inst = int(markers.max())
    inst_vis = np.zeros_like(rgb)
    annot = rgb.copy()
    detections = []

    for iid in range(1, n_inst + 1):
        m = markers == iid
        area = int(m.sum())
        if area < 28:
            continue
        ys, xs = np.where(m)
        cx, cy = int(round(xs.mean())), int(round(ys.mean()))
        x0, y0, x1, y1 = int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())
        cid = match_ldraw_color(rgb[m], allowed_colors)
        top3 = match_instance_to_pbg(m, cid, bank, px_per_ldu)

        # Deterministic pastel color per instance
        h = iid * 2654435761
        inst_vis[m] = (50 + ((h >> 0) & 0xFF) * 200 // 255, 50 + ((h >> 8) & 0xFF) * 200 // 255, 50 + ((h >> 16) & 0xFF) * 200 // 255)

        best_pid = top3[0][0] if top3 else "?"
        best_sc = top3[0][2] if top3 else 0.0
        detections.append({
            "instance_id": iid,
            "color": cid,
            "area_px": area,
            "centroid": [cx, cy],
            "bbox": [x0, y0, x1, y1],
            "top3_parts": [{"part": p, "rot24": r, "score": round(s, 3)} for p, r, s in top3],
        })

        # Draw crisp seam contour + top-1 part ID label on larger/confident instances
        if area >= 65 and best_sc >= 0.35:
            cv2.putText(annot, best_pid, (cx - 18, cy + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (0, 0, 0), 2, cv2.LINE_AA)
            cv2.putText(annot, best_pid, (cx - 18, cy + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (255, 255, 100), 1, cv2.LINE_AA)

    # Overlay seam boundaries on annot
    seam_edge = (seam_p > 0.42) & (fg_p > 0.40)
    annot[seam_edge] = (0, 240, 210)

    def lbl(im: np.ndarray, text: str) -> np.ndarray:
        out = im.copy()
        cv2.rectangle(out, (8, 8), (320, 36), (20, 20, 20), -1)
        cv2.putText(out, text, (14, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 255, 255), 2, cv2.LINE_AA)
        return out

    strip = np.concatenate([
        lbl(rgb, "Input Photo"),
        lbl(inst_vis, f"2D Brick Instances ({len(detections)})"),
        lbl(annot, "PBG-Masked Part IDs"),
    ], axis=1)
    out_vis.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(strip).save(out_vis)
    out_json.write_text(json.dumps({
        "image": str(img_path),
        "px_per_ldu": round(px_per_ldu, 3),
        "num_instances": len(detections),
        "detections": detections,
    }, indent=2))
    print(f"Processed {img_path.name}: {len(detections)} 2D brick instances matched to .pbg in {time.time()-t0:.2f}s -> {out_vis}")


def main() -> None:
    pbg_path = Path("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-a33310c4-9c49-4b68-b8ac-48195c62df8e-pbg.pbg")
    pbg_by_color = parse_pbg(pbg_path)

    model = LegoSeamUNet(base=32).to(DEVICE)
    model.load_state_dict(torch.load(REPO_ROOT / "output/lego_seam_unet.pt", map_location=DEVICE, weights_only=True))
    model.eval()

    # 1. Scooby-Doo
    process_image(
        model=model,
        img_path=Path("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-f73b3c87-c180-4e36-b4d7-64a98eae1fae.png"),
        pbg_by_color=pbg_by_color,
        allowed_colors=[70, 0, 15, 191, 322],
        azimuth_deg=42.0,
        elevation_deg=13.0,
        approx_height_ldu=170.0,
        out_vis=REPO_ROOT / "output/phase2b_scooby_parts.png",
        out_json=REPO_ROOT / "output/phase2b_scooby_parts.json",
    )

    # 2. Mystery Machine
    process_image(
        model=model,
        img_path=Path("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-e34734dc-ee9a-4b19-9d95-3d9fc1ea84ee.png"),
        pbg_by_color=pbg_by_color,
        allowed_colors=[322, 27, 0, 5, 25, 71, 179, 47, 36],
        azimuth_deg=42.0,
        elevation_deg=16.0,
        approx_height_ldu=135.0,
        out_vis=REPO_ROOT / "output/phase2b_van_parts.png",
        out_json=REPO_ROOT / "output/phase2b_van_parts.json",
    )


if __name__ == "__main__":
    main()
