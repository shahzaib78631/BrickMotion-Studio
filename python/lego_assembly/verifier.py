#!/usr/bin/env python3
"""
Phase 3 Core Oracle: Native C++ `bm` Structural Verifier + `bmshot --aov` Visual & Seam-Edge Scorer.

Combines:
  1. `bm joints`    -> exact connector-graph connectivity (attached %, groups, unjoined parts)
  2. `bm overlaps`  -> exact mesh-level triangle collision audit
  3. `bm stability` -> exact physical stability (stands, tipping margin, unsupported pieces)
  4. `bmshot --aov` -> ~0.5s Metal Studio render + exact rendered brick-seam map, scored against
                       the reference photo's silhouette, Lab color, and Phase 2f predicted brick seams!
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
import torch
from PIL import Image

REPO_ROOT = Path("/Users/mac/Projects/BrickMotion-Studio")
BM_BIN = REPO_ROOT / "native/build/tools/bm/bm"
BMSHOT_BIN = REPO_ROOT / "native/build/render/bmshot"

sys.path.insert(0, str(REPO_ROOT / "python/lego_perception"))
from train_normal_seam_net import DEVICE, LegoNormalSeamNet


@dataclass
class StructuralReport:
    num_pieces: int
    attached_pieces: int
    attached_pct: float
    num_groups: int
    num_overlaps: int
    stands: bool
    unsupported_count: int
    raw_overlaps: List[str]
    raw_unjoined: List[str]


def verify_structure(mpd_path: Path) -> StructuralReport:
    """Run native `bm joints`, `bm overlaps`, and `bm stability` on an .mpd/.ldr file."""
    mpd_str = str(mpd_path)
    j_out = subprocess.run([str(BM_BIN), "joints", mpd_str], capture_output=True, text=True, timeout=30).stdout
    o_out = subprocess.run([str(BM_BIN), "overlaps", mpd_str], capture_output=True, text=True, timeout=30).stdout
    s_out = subprocess.run([str(BM_BIN), "stability", mpd_str], capture_output=True, text=True, timeout=30).stdout

    def _int(text: str, pat: str, default: int = 0) -> int:
        m = re.search(pat, text)
        return int(m.group(1)) if m else default

    def _float(text: str, pat: str, default: float = 0.0) -> float:
        m = re.search(pat, text)
        return float(m.group(1)) if m else default

    num_pieces = _int(s_out, r"pieces\s+(\d+)")
    num_groups = _int(j_out, r"groups\s+(\d+)")
    attached = _int(j_out, r"attached\s+(\d+)")
    attached_pct = _float(j_out, r"attached\s+\d+\s+\(([\d.]+)%\)")
    num_overlaps = _int(o_out, r"overlaps\s+(\d+)")
    stands = bool(re.search(r"stands\s+yes", s_out))
    unsupported = _int(s_out, r"unsupported\s+(\d+)")

    raw_overlaps = [ln.strip() for ln in o_out.splitlines()[1:12] if ln.strip()]
    raw_unjoined = []
    in_unj = False
    for ln in j_out.splitlines():
        if "unjoined" in ln:
            in_unj = True
            continue
        if in_unj and ln.strip():
            raw_unjoined.append(ln.strip())

    return StructuralReport(
        num_pieces=num_pieces,
        attached_pieces=attached,
        attached_pct=attached_pct,
        num_groups=num_groups,
        num_overlaps=num_overlaps,
        stands=stands,
        unsupported_count=unsupported,
        raw_overlaps=raw_overlaps,
        raw_unjoined=raw_unjoined[:12],
    )


def _crop_to_bbox(im: np.ndarray, mask: np.ndarray, out_hw: Tuple[int, int] = (256, 320)) -> Tuple[np.ndarray, np.ndarray]:
    """Tightly crop RGB and binary mask to foreground bbox and pad symmetrically to out_hw."""
    ys, xs = np.where(mask)
    H, W = out_hw
    if len(ys) == 0:
        return np.zeros((H, W, 3), dtype=np.uint8), np.zeros((H, W), dtype=bool)
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    ch, cw = y1 - y0, x1 - x0
    scale = min((H - 24) / max(ch, 1), (W - 24) / max(cw, 1))
    nh, nw = max(1, int(round(ch * scale))), max(1, int(round(cw * scale)))

    rgb_c = cv2.resize(im[y0:y1, x0:x1], (nw, nh), interpolation=cv2.INTER_AREA)
    msk_c = cv2.resize(mask[y0:y1, x0:x1].astype(np.uint8), (nw, nh), interpolation=cv2.INTER_NEAREST) > 0

    out_rgb = np.full((H, W, 3), (245, 199, 148), dtype=np.uint8)
    out_msk = np.zeros((H, W), dtype=bool)
    oy = (H - nh) // 2
    ox = (W - nw) // 2
    out_rgb[oy:oy + nh, ox:ox + nw] = np.where(msk_c[:, :, None], rgb_c, out_rgb[oy:oy + nh, ox:ox + nw])
    out_msk[oy:oy + nh, ox:ox + nw] = msk_c
    return out_rgb, out_msk


@torch.no_grad()
def score_visual_and_seams(
    mpd_path: Path,
    ref_img_path: Path,
    azimuth_rad: float,
    elevation_rad: float,
    fov_deg: float = 28.0,
    seam_net: Optional[LegoNormalSeamNet] = None,
    compare_out: Optional[Path] = None,
) -> Dict[str, float]:
    """
    Render `mpd_path` with `bmshot --studio --aov` and score against `ref_img_path`:
      - silhouette_iou : scale-normalized foreground mask IoU
      - lab_color_err  : mean perceptual CIE Lab color delta on overlapping foreground
      - seam_f1        : F1/Dice agreement between rendered brick seams and predicted reference seams
    """
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        rgb_out = tdp / "render.png"
        aov_dir = tdp / "aov"
        cmd = [
            str(BMSHOT_BIN), str(mpd_path),
            "--out", str(rgb_out),
            "--aov", str(aov_dir),
            "--size", "512x384",
            "--azimuth", f"{azimuth_rad:.4f}",
            "--elevation", f"{elevation_rad:.4f}",
            "--fov", f"{fov_deg:.1f}",
            "--studio",
            "--background", "245,199,148",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if res.returncode != 0 or not rgb_out.exists():
            return {"silhouette_iou": 0.0, "lab_color_err": 100.0, "seam_f1": 0.0}

        ren_rgb = np.array(Image.open(rgb_out).convert("RGB"))
        ren_inst = np.fromfile(aov_dir / "instance_id.bin", dtype=np.uint32).reshape(384, 512)
        ren_fg = ren_inst > 0
        ren_seams = np.array(Image.open(aov_dir / "seam_edges.png").convert("L")) > 127

        ref_orig = np.array(Image.open(ref_img_path).convert("RGB"))
        ref_rgb = cv2.resize(ref_orig, (512, 384), interpolation=cv2.INTER_AREA)

        # Use our trained LegoNormalSeamNet to get clean foreground + brick seams of the reference photo
        if seam_net is not None:
            x = torch.from_numpy((ref_rgb.astype(np.float32) / 255.0).transpose(2, 0, 1))[None].to(DEVICE)
            seg_l, _, _ = seam_net(x)
            ref_fg = torch.sigmoid(seg_l[0, 0]).cpu().numpy() > 0.50
            ref_seams = (torch.sigmoid(seg_l[0, 1]).cpu().numpy() > 0.35) & ref_fg
        else:
            ref_fg = np.linalg.norm(ref_rgb.astype(np.float32) - np.array([245, 199, 148]), axis=-1) > 40
            ref_seams = np.zeros_like(ref_fg)

        # Normalize both to identical centered bounding box for scale-invariant comparison
        ref_c, ref_m = _crop_to_bbox(ref_rgb, ref_fg)
        ren_c, ren_m = _crop_to_bbox(ren_rgb, ren_fg)

        inter = float((ref_m & ren_m).sum())
        union = float((ref_m | ren_m).sum())
        sil_iou = inter / max(union, 1.0)

        overlap = ref_m & ren_m
        if np.any(overlap):
            lab_ref = cv2.cvtColor(ref_c, cv2.COLOR_RGB2LAB).astype(np.float32)
            lab_ren = cv2.cvtColor(ren_c, cv2.COLOR_RGB2LAB).astype(np.float32)
            lab_err = float(np.linalg.norm(lab_ref[overlap] - lab_ren[overlap], axis=-1).mean())
        else:
            lab_err = 100.0

        # Soft seam-edge F1 (with 2px tolerance dilation for sub-pixel alignment)
        ref_s_c, _ = _crop_to_bbox(np.stack([ref_seams * 255] * 3, axis=-1).astype(np.uint8), ref_fg)
        ren_s_c, _ = _crop_to_bbox(np.stack([ren_seams * 255] * 3, axis=-1).astype(np.uint8), ren_fg)
        s_ref = ref_s_c[:, :, 0] > 127
        s_ren = ren_s_c[:, :, 0] > 127
        k5 = np.ones((5, 5), dtype=np.uint8)
        s_ref_d = cv2.dilate(s_ref.astype(np.uint8), k5) > 0
        s_ren_d = cv2.dilate(s_ren.astype(np.uint8), k5) > 0
        prec = float((s_ren & s_ref_d).sum()) / max(float(s_ren.sum()), 1.0)
        rec = float((s_ref & s_ren_d).sum()) / max(float(s_ref.sum()), 1.0)
        seam_f1 = 2.0 * prec * rec / max(prec + rec, 1e-6)

        if compare_out is not None:
            def lbl(im: np.ndarray, txt: str) -> np.ndarray:
                o = im.copy()
                cv2.rectangle(o, (6, 6), (310, 30), (20, 20, 20), -1)
                cv2.putText(o, txt, (12, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (255, 255, 255), 1, cv2.LINE_AA)
                return o

            # Panel 3: Seam overlay (Green = ref seams, Red = rendered seams, Yellow = exact match!)
            seam_cmp = np.zeros_like(ref_c)
            seam_cmp[s_ref, 1] = 255
            seam_cmp[s_ren, 0] = 255
            strip = np.concatenate([
                lbl(ref_c, "Reference Photo"),
                lbl(ren_c, f"Built MPD (IoU={sil_iou:.2f}, Lab={lab_err:.1f})"),
                lbl(seam_cmp, f"Seam Match (F1={seam_f1:.2f})"),
            ], axis=1)
            compare_out.parent.mkdir(parents=True, exist_ok=True)
            Image.fromarray(strip).save(compare_out)

        return {"silhouette_iou": round(sil_iou, 3), "lab_color_err": round(lab_err, 2), "seam_f1": round(seam_f1, 3)}
