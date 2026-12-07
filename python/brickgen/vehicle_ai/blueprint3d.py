"""Aspect-Matched High-Resolution 3D Vehicle Blueprint `(7, 16, 12, 32)` + Causal Frontier Tracker.

Unlike a generic isotropic 16^3 cube (where an 8-wide car wastes 75% of voxels on empty air
and collapses to 6x4 voxels!), this aspect-matched vehicle grid preserves crisp automotive details:
  Grid shape: `(C=7, GX=16, GY=12, GZ=32)` in canonical Y-up vehicle coordinates:
    - X (width) : 16 voxels -> ~10-12 LDU/voxel (half-stud resolution! resolves SNOT doors & wheels)
    - Y (height): 12 voxels -> ~8-12 LDU/voxel  (1-plate resolution! resolves hood, windscreen, wing)
    - Z (length): 32 voxels -> ~10-13 LDU/voxel (half-stud resolution! resolves nose, arches, tail)

  Channels (`C = 7`):
    0: occ      in {0, 1} — solid vehicle occupancy
    1: R        in [0, 1] — exact LDConfig sRGB red (0 where empty)
    2: G        in [0, 1] — exact LDConfig sRGB green
    3: B        in [0, 1] — exact LDConfig sRGB blue
    4: is_glass in [0, 1] — windscreen / canopy / windows
    5: is_light in [0, 1] — headlights / taillights / indicators
    6: is_wheel in [0, 1] — tyres / rims / wheel hubs

  Physical vehicle proportion vector (`VBP_SCALE_DIM = 8`):
    [span_x, span_y, span_z, wheel_z_front, wheel_z_rear, half_x_box, box_y, half_z_box]
    normalized into log/ratio coordinates for Stage-1 diffusion and Stage-2 conditioning!
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from ..blueprint import load_ldraw_color_rgba
from .canonical import (
    COLOR_ROLE_ACCENT,
    COLOR_ROLE_PRIMARY,
    COLOR_ROLE_SECONDARY,
    is_glass_part,
    is_light_part,
    is_wheel_part,
)

VBP_GX = 16
VBP_GY = 12
VBP_GZ = 32
VBP_CH = 7
VBP_SCALE_DIM = 8
# Causal frontier feature vector per build step:
# [has_bp, cov_all, rem_all, ovf_all,
#  cov_wheel, cov_glass, cov_light,
#  f_cx, f_cy, f_cz, f_sx, f_sy, f_sz,
#  l_occ, l_r, l_g, l_b, l_glass, l_light, l_wheel,
#  stage_progress, piece_progress]
VEHICLE_FRONTIER_DIM = 22


def compute_vehicle_box(
    bboxes_yup: np.ndarray,
    wheel_z_front: float = -100.0,
    wheel_z_rear: float = 100.0,
) -> np.ndarray:
    """Compute tight symmetric vehicle bounding box & physical scale vector (8,) float32:
      [span_x, span_y, span_z, wheel_z_front, wheel_z_rear, box_x, box_y, box_z] in LDU.
    """
    if len(bboxes_yup) == 0:
        return np.array([160.0, 112.0, 360.0, -100.0, 100.0, 180.0, 128.0, 400.0], dtype=np.float32)
    lo = bboxes_yup[:, :3].min(axis=0)
    hi = bboxes_yup[:, 3:6].max(axis=0)
    span_x = max(float(hi[0] - lo[0]), 60.0)
    span_y = max(float(hi[1] - lo[1]), 40.0)
    span_z = max(float(hi[2] - lo[2]), 120.0)

    # Symmetric X box around X=0, ground-aligned Y box [0..box_y], symmetric Z box around Z=0
    max_abs_x = max(abs(float(lo[0])), abs(float(hi[0])), 40.0)
    max_abs_z = max(abs(float(lo[2])), abs(float(hi[2])), 80.0)
    max_y = max(float(hi[1]), 48.0)

    # Slight 6% padding so surface features stay cleanly inside voxel boundaries
    box_x = max(2.0 * max_abs_x * 1.06, 100.0)
    box_y = max(max_y * 1.06, 64.0)
    box_z = max(2.0 * max_abs_z * 1.06, 180.0)

    return np.array(
        [span_x, span_y, span_z, float(wheel_z_front), float(wheel_z_rear), box_x, box_y, box_z],
        dtype=np.float32,
    )


def encode_vehicle_scale(scale_vec: np.ndarray, n_raw_pieces: float | None = None) -> np.ndarray:
    """Normalize 8-d vehicle physical scale vector into O(1) range for neural models."""
    sx, sy, sz, wzf, wzr, bx, by, bz = [float(v) for v in scale_vec]
    n_tok = math.log(max(float(n_raw_pieces), 20.0) / 220.0) if n_raw_pieces is not None else math.log(max(bz, 100.0) / 360.0)
    return np.array(
        [
            math.log(max(sx, 40.0) / 160.0),
            math.log(max(sy, 32.0) / 112.0),
            math.log(max(sz, 80.0) / 360.0),
            float(np.clip(wzf / max(bz * 0.5, 40.0), -1.0, 1.0)),
            float(np.clip(wzr / max(bz * 0.5, 40.0), -1.0, 1.0)),
            math.log(max(bx, 80.0) / 180.0),
            math.log(max(by, 48.0) / 120.0),
            n_tok,
        ],
        dtype=np.float32,
    )


def decode_vehicle_scale(norm_scale: np.ndarray) -> tuple[np.ndarray, int]:
    """Invert Stage-1 normalized 8-d scale token back to `[sx, sy, sz, wzf, wzr, bx, by, bz]` + est_pieces."""
    ns = np.clip(np.asarray(norm_scale, dtype=np.float64), -2.0, 2.0)
    sx = float(np.clip(160.0 * math.exp(ns[0]), 80.0, 560.0))
    sy = float(np.clip(112.0 * math.exp(ns[1]), 48.0, 380.0))
    sz = float(np.clip(360.0 * math.exp(ns[2]), 160.0, 960.0))
    bx = max(float(np.clip(180.0 * math.exp(ns[5]), 100.0, 620.0)), sx * 1.04)
    by = max(float(np.clip(120.0 * math.exp(ns[6]), 60.0, 420.0)), sy * 1.04)
    bz = max(sz * 1.06, 180.0)
    wzf = float(np.clip(ns[3], -0.9, -0.05)) * (bz * 0.5)
    wzr = float(np.clip(ns[4], 0.05, 0.9)) * (bz * 0.5)
    est_pieces = int(round(np.clip(220.0 * math.exp(ns[7]), 60.0, 650.0)))
    return np.array([sx, sy, sz, wzf, wzr, bx, by, bz], dtype=np.float32), est_pieces


def bboxes_to_vehicle_voxel_ranges(
    bboxes_yup: np.ndarray,
    scale_vec: np.ndarray,
    gx: int = VBP_GX,
    gy: int = VBP_GY,
    gz: int = VBP_GZ,
) -> tuple[np.ndarray, np.ndarray]:
    """Map canonical Y-up bboxes `(N, 6)` -> integer voxel bounds `(lo[N,3], hi[N,3])` in `[0, g]`."""
    bx = max(float(scale_vec[5]), 40.0)
    by = max(float(scale_vec[6]), 32.0)
    bz = max(float(scale_vec[7]), 80.0)

    ux0 = (bboxes_yup[:, 0] / bx + 0.5) * gx
    ux1 = (bboxes_yup[:, 3] / bx + 0.5) * gx
    uy0 = (bboxes_yup[:, 1] / by) * gy
    uy1 = (bboxes_yup[:, 4] / by) * gy
    uz0 = (bboxes_yup[:, 2] / bz + 0.5) * gz
    uz1 = (bboxes_yup[:, 5] / bz + 0.5) * gz

    lo_x = np.clip(np.floor(ux0 + 0.12).astype(np.int32), 0, gx - 1)
    lo_y = np.clip(np.floor(uy0 + 0.12).astype(np.int32), 0, gy - 1)
    lo_z = np.clip(np.floor(uz0 + 0.12).astype(np.int32), 0, gz - 1)

    hi_x = np.clip(np.ceil(ux1 - 0.12).astype(np.int32), 1, gx)
    hi_y = np.clip(np.ceil(uy1 - 0.12).astype(np.int32), 1, gy)
    hi_z = np.clip(np.ceil(uz1 - 0.12).astype(np.int32), 1, gz)

    lo = np.stack([lo_x, lo_y, lo_z], axis=-1)
    hi = np.maximum(np.stack([hi_x, hi_y, hi_z], axis=-1), lo + 1)
    hi = np.minimum(hi, np.array([gx, gy, gz], dtype=np.int32))
    return lo, hi


def rasterize_vehicle_blueprint(
    bboxes_yup: np.ndarray,
    stems: list[str],
    colors: np.ndarray,
    color_roles: np.ndarray | None,
    cat_map: dict[str, tuple[str, str]],
    color_rgba_map: dict[int, tuple[float, float, float, float]] | None = None,
    scale_vec: np.ndarray | None = None,
    wheel_z_front: float = -100.0,
    wheel_z_rear: float = 100.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rasterize canonical vehicle bricks into:
      - `grid (7, 16, 12, 32) float32`: [occ, R, G, B, is_glass, is_light, is_wheel]
      - `role_grid (16, 12, 32) int8`: dominant color role per voxel (for fast on-the-fly recoloring!)
      - `scale_vec (8,) float32`
    """
    if color_rgba_map is None:
        color_rgba_map = load_ldraw_color_rgba()
    if scale_vec is None:
        scale_vec = compute_vehicle_box(bboxes_yup, wheel_z_front, wheel_z_rear)

    grid = np.zeros((VBP_CH, VBP_GX, VBP_GY, VBP_GZ), dtype=np.float32)
    role_grid = np.zeros((VBP_GX, VBP_GY, VBP_GZ), dtype=np.int8)
    if len(bboxes_yup) == 0:
        return grid, role_grid, scale_vec

    lo, hi = bboxes_to_vehicle_voxel_ranges(bboxes_yup, scale_vec)
    cnt = np.zeros((VBP_GX, VBP_GY, VBP_GZ), dtype=np.float32)
    rgb_sum = np.zeros((3, VBP_GX, VBP_GY, VBP_GZ), dtype=np.float32)
    sem_max = np.zeros((3, VBP_GX, VBP_GY, VBP_GZ), dtype=np.float32)  # glass, light, wheel
    role_votes = np.zeros((4, VBP_GX, VBP_GY, VBP_GZ), dtype=np.float32)

    for i in range(len(bboxes_yup)):
        x0, y0, z0 = int(lo[i, 0]), int(lo[i, 1]), int(lo[i, 2])
        x1, y1, z1 = int(hi[i, 0]), int(hi[i, 1]), int(hi[i, 2])
        c = int(colors[i])
        r, g, b, _ = color_rgba_map.get(c, (0.55, 0.55, 0.55, 0.0))
        s = stems[i]
        cnt[x0:x1, y0:y1, z0:z1] += 1.0
        rgb_sum[0, x0:x1, y0:y1, z0:z1] += r
        rgb_sum[1, x0:x1, y0:y1, z0:z1] += g
        rgb_sum[2, x0:x1, y0:y1, z0:z1] += b
        if is_glass_part(s, c, cat_map):
            sem_max[0, x0:x1, y0:y1, z0:z1] = 1.0
        if is_light_part(s, c, cat_map):
            sem_max[1, x0:x1, y0:y1, z0:z1] = 1.0
        if is_wheel_part(s, cat_map):
            sem_max[2, x0:x1, y0:y1, z0:z1] = 1.0
        if color_roles is not None:
            rl = int(color_roles[i])
            if 0 <= rl < 4:
                # Give primary/secondary/accent slight priority over hidden neutral backing
                w = 1.4 if rl > 0 else 0.9
                role_votes[rl, x0:x1, y0:y1, z0:z1] += w

    occ = cnt > 0.0
    grid[0] = occ.astype(np.float32)
    inv_cnt = np.where(occ, 1.0 / np.maximum(cnt, 1.0), 0.0)
    grid[1:4] = rgb_sum * inv_cnt[None]
    grid[4:7] = sem_max * occ.astype(np.float32)[None]
    if color_roles is not None:
        role_grid = np.where(occ, np.argmax(role_votes, axis=0), 0).astype(np.int8)
    return grid, role_grid, scale_vec


def recolor_blueprint_grid(
    grid: np.ndarray,
    role_grid: np.ndarray,
    pri_rgb: tuple[float, float, float],
    sec_rgb: tuple[float, float, float] | None = None,
    acc_rgb: tuple[float, float, float] | None = None,
) -> np.ndarray:
    """Instant physics-legal RGB recoloring of a `(7, 16, 12, 32)` vehicle blueprint using its role mask."""
    out = grid.copy()
    m1 = (role_grid == COLOR_ROLE_PRIMARY) & (out[0] > 0.5)
    if m1.any():
        out[1, m1] = pri_rgb[0]
        out[2, m1] = pri_rgb[1]
        out[3, m1] = pri_rgb[2]
    if sec_rgb is not None:
        m2 = (role_grid == COLOR_ROLE_SECONDARY) & (out[0] > 0.5)
        if m2.any():
            out[1, m2] = sec_rgb[0]
            out[2, m2] = sec_rgb[1]
            out[3, m2] = sec_rgb[2]
    if acc_rgb is not None:
        m3 = (role_grid == COLOR_ROLE_ACCENT) & (out[0] > 0.5)
        if m3.any():
            out[1, m3] = acc_rgb[0]
            out[2, m3] = acc_rgb[1]
            out[3, m3] = acc_rgb[2]
    return out


def compute_vehicle_causal_frontier(
    token_bboxes_yup: np.ndarray,
    token_sym_mode: np.ndarray,
    token_stage_id: np.ndarray,
    bp_grid: np.ndarray,
    scale_vec: np.ndarray,
) -> np.ndarray:
    """Compute `(T + 1, VEHICLE_FRONTIER_DIM)` strictly causal vehicle progress features.
    Slot 0 = before any brick (at BOS); slot t+1 = after placing token t (and its mirror if sym_mode=1)."""
    T = len(token_bboxes_yup)
    out = np.zeros((T + 1, VEHICLE_FRONTIER_DIM), dtype=np.float32)

    target_occ = bp_grid[0] > 0.5
    n_target = int(target_occ.sum())
    if n_target == 0:
        return out

    target_wheel = bp_grid[6] > 0.5
    target_glass = bp_grid[4] > 0.5
    target_light = bp_grid[5] > 0.5
    n_wheel = max(int(target_wheel.sum()), 1)
    n_glass = max(int(target_glass.sum()), 1)
    n_light = max(int(target_light.sum()), 1)

    occ_coords = np.argwhere(target_occ)  # (M, 3)
    # Sort ascending by Y so frontier focuses on lowest remaining structural band
    occ_coords = occ_coords[np.argsort(occ_coords[:, 1], kind="stable")]
    coord_to_idx = {(int(x), int(y), int(z)): k for k, (x, y, z) in enumerate(occ_coords)}
    rem_mask = np.ones(len(occ_coords), dtype=bool)
    filled = np.zeros((VBP_GX, VBP_GY, VBP_GZ), dtype=bool)

    bx, by, bz = float(scale_vec[5]), float(scale_vec[6]), float(scale_vec[7])

    def _frontier_stats():
        idx = np.flatnonzero(rem_mask)
        if len(idx) == 0:
            return np.zeros(3, dtype=np.float32), np.zeros(3, dtype=np.float32)
        first_y = int(occ_coords[idx[0], 1])
        band = occ_coords[idx]
        band = band[band[:, 1] <= first_y + 2]
        wx = ((band[:, 0] + 0.5) / VBP_GX - 0.5) * bx
        wy = ((band[:, 1] + 0.5) / VBP_GY) * by
        wz = ((band[:, 2] + 0.5) / VBP_GZ - 0.5) * bz
        c = np.array([wx.mean(), wy.mean(), wz.mean()], dtype=np.float32) / 200.0
        s = np.array(
            [
                wx.max() - wx.min() + bx / VBP_GX,
                wy.max() - wy.min() + by / VBP_GY,
                wz.max() - wz.min() + bz / VBP_GZ,
            ],
            dtype=np.float32,
        ) / 200.0
        return c, s

    def _fill_slot(slot: int, last_feat: np.ndarray, stg: float, prog: float):
        cov = float((filled & target_occ).sum()) / n_target
        ovf = float((filled & ~target_occ).sum()) / n_target
        cw = float((filled & target_wheel).sum()) / n_wheel if target_wheel.any() else 1.0
        cg = float((filled & target_glass).sum()) / n_glass if target_glass.any() else 1.0
        cl = float((filled & target_light).sum()) / n_light if target_light.any() else 1.0
        fc, fs = _frontier_stats()
        out[slot, 0] = 1.0
        out[slot, 1] = cov
        out[slot, 2] = max(0.0, 1.0 - cov)
        out[slot, 3] = min(ovf, 2.0)
        out[slot, 4] = cw
        out[slot, 5] = cg
        out[slot, 6] = cl
        out[slot, 7:10] = fc
        out[slot, 10:13] = fs
        out[slot, 13:20] = last_feat
        out[slot, 20] = stg
        out[slot, 21] = prog

    _fill_slot(0, np.zeros(7, dtype=np.float32), 0.0, 0.0)
    if T == 0:
        return out

    lo, hi = bboxes_to_vehicle_voxel_ranges(token_bboxes_yup, scale_vec)
    # Also compute mirrored ranges for sym_mode == 1 tokens
    mir_bbs = np.stack(
        [
            -token_bboxes_yup[:, 3],
            token_bboxes_yup[:, 1],
            token_bboxes_yup[:, 2],
            -token_bboxes_yup[:, 0],
            token_bboxes_yup[:, 4],
            token_bboxes_yup[:, 5],
        ],
        axis=-1,
    )
    lo_m, hi_m = bboxes_to_vehicle_voxel_ranges(mir_bbs, scale_vec)

    for t in range(T):
        x0, y0, z0 = int(lo[t, 0]), int(lo[t, 1]), int(lo[t, 2])
        x1, y1, z1 = int(hi[t, 0]), int(hi[t, 1]), int(hi[t, 2])
        filled[x0:x1, y0:y1, z0:z1] = True
        for x in range(x0, x1):
            for y in range(y0, y1):
                for z in range(z0, z1):
                    k = coord_to_idx.get((x, y, z))
                    if k is not None:
                        rem_mask[k] = False
        if int(token_sym_mode[t]) == 1:
            mx0, my0, mz0 = int(lo_m[t, 0]), int(lo_m[t, 1]), int(lo_m[t, 2])
            mx1, my1, mz1 = int(hi_m[t, 0]), int(hi_m[t, 1]), int(hi_m[t, 2])
            filled[mx0:mx1, my0:my1, mz0:mz1] = True
            for x in range(mx0, mx1):
                for y in range(my0, my1):
                    for z in range(mz0, mz1):
                        k = coord_to_idx.get((x, y, z))
                        if k is not None:
                            rem_mask[k] = False

        local_patch = bp_grid[:, x0:x1, y0:y1, z0:z1].mean(axis=(1, 2, 3)).astype(np.float32)
        _fill_slot(t + 1, local_patch, float(token_stage_id[t]) / 5.0, float(t + 1) / max(T, 1))

    return out


class VehicleBlueprintTracker:
    """Fast incremental `(7, 16, 12, 32)` blueprint progress & candidate scorer for Stage-2 decoding."""

    def __init__(self, bp_grid: np.ndarray, scale_vec: np.ndarray):
        self.grid = np.asarray(bp_grid, dtype=np.float32)
        self.scale_vec = np.asarray(scale_vec, dtype=np.float32)
        self.target_occ = self.grid[0] > 0.5
        self.target_wheel = self.grid[6] > 0.5
        self.target_glass = self.grid[4] > 0.5
        self.target_light = self.grid[5] > 0.5
        self.n_target = max(int(self.target_occ.sum()), 1)
        self.n_wheel = max(int(self.target_wheel.sum()), 1)
        self.n_glass = max(int(self.target_glass.sum()), 1)
        self.n_light = max(int(self.target_light.sum()), 1)
        self.occ_coords = np.argwhere(self.target_occ)
        if len(self.occ_coords):
            self.occ_coords = self.occ_coords[np.argsort(self.occ_coords[:, 1], kind="stable")]
        self.filled = np.zeros((VBP_GX, VBP_GY, VBP_GZ), dtype=bool)
        self.last_feat = np.zeros(7, dtype=np.float32)
        self.placed_tokens = 0
        self.last_stage = 0

    def add_bbox(self, bbox_yup: np.ndarray, mirror_x: bool = False, stage_id: int = 0) -> None:
        bbs = [bbox_yup]
        if mirror_x:
            bbs.append(
                np.array(
                    [-bbox_yup[3], bbox_yup[1], bbox_yup[2], -bbox_yup[0], bbox_yup[4], bbox_yup[5]],
                    dtype=np.float32,
                )
            )
        arr = np.stack(bbs, axis=0)
        lo, hi = bboxes_to_vehicle_voxel_ranges(arr, self.scale_vec)
        for i in range(len(bbs)):
            x0, y0, z0 = int(lo[i, 0]), int(lo[i, 1]), int(lo[i, 2])
            x1, y1, z1 = int(hi[i, 0]), int(hi[i, 1]), int(hi[i, 2])
            self.filled[x0:x1, y0:y1, z0:z1] = True
            if i == 0:
                self.last_feat = self.grid[:, x0:x1, y0:y1, z0:z1].mean(axis=(1, 2, 3)).astype(np.float32)
        self.placed_tokens += 1
        self.last_stage = int(stage_id)

    @property
    def coverage(self) -> float:
        return float((self.filled & self.target_occ).sum()) / self.n_target

    @property
    def iou(self) -> float:
        inter = int((self.filled & self.target_occ).sum())
        union = int((self.filled | self.target_occ).sum())
        return inter / max(union, 1)

    def frontier_vector(self, est_tokens: int = 180) -> np.ndarray:
        out = np.zeros(VEHICLE_FRONTIER_DIM, dtype=np.float32)
        cov = self.coverage
        ovf = float((self.filled & ~self.target_occ).sum()) / self.n_target
        cw = float((self.filled & self.target_wheel).sum()) / self.n_wheel if self.target_wheel.any() else 1.0
        cg = float((self.filled & self.target_glass).sum()) / self.n_glass if self.target_glass.any() else 1.0
        cl = float((self.filled & self.target_light).sum()) / self.n_light if self.target_light.any() else 1.0

        bx, by, bz = float(self.scale_vec[5]), float(self.scale_vec[6]), float(self.scale_vec[7])
        rem_coords = np.argwhere(self.target_occ & ~self.filled)
        if len(rem_coords):
            first_y = int(rem_coords[:, 1].min())
            band = rem_coords[rem_coords[:, 1] <= first_y + 2]
            wx = ((band[:, 0] + 0.5) / VBP_GX - 0.5) * bx
            wy = ((band[:, 1] + 0.5) / VBP_GY) * by
            wz = ((band[:, 2] + 0.5) / VBP_GZ - 0.5) * bz
            fc = np.array([wx.mean(), wy.mean(), wz.mean()], dtype=np.float32) / 200.0
            fs = np.array(
                [
                    wx.max() - wx.min() + bx / VBP_GX,
                    wy.max() - wy.min() + by / VBP_GY,
                    wz.max() - wz.min() + bz / VBP_GZ,
                ],
                dtype=np.float32,
            ) / 200.0
        else:
            fc = np.zeros(3, dtype=np.float32)
            fs = np.zeros(3, dtype=np.float32)

        out[0] = 1.0
        out[1] = cov
        out[2] = max(0.0, 1.0 - cov)
        out[3] = min(ovf, 2.0)
        out[4] = cw
        out[5] = cg
        out[6] = cl
        out[7:10] = fc
        out[10:13] = fs
        out[13:20] = self.last_feat
        out[20] = float(self.last_stage) / 5.0
        out[21] = min(1.0, float(self.placed_tokens) / max(est_tokens, 20))
        return out

    def score_candidates(
        self,
        bboxes_yup: np.ndarray,
        rgb: tuple[float, float, float],
        is_glass: bool,
        is_light: bool,
        is_wheel: bool,
    ) -> np.ndarray:
        """Vectorized blueprint alignment score for M candidate Y-up bboxes."""
        m = len(bboxes_yup)
        if m == 0:
            return np.zeros(0, dtype=np.float32)
        lo, hi = bboxes_to_vehicle_voxel_ranges(bboxes_yup, self.scale_vec)
        scores = np.zeros(m, dtype=np.float32)
        rem_occ = self.target_occ & ~self.filled
        rgb_arr = np.array(rgb, dtype=np.float32)
        for i in range(m):
            x0, y0, z0 = int(lo[i, 0]), int(lo[i, 1]), int(lo[i, 2])
            x1, y1, z1 = int(hi[i, 0]), int(hi[i, 1]), int(hi[i, 2])
            vol = max((x1 - x0) * (y1 - y0) * (z1 - z0), 1)
            t_slice = self.target_occ[x0:x1, y0:y1, z0:z1]
            r_slice = rem_occ[x0:x1, y0:y1, z0:z1]
            in_frac = float(t_slice.sum()) / vol
            new_cov = float(r_slice.sum()) / vol
            out_frac = 1.0 - in_frac
            sc = 1.6 * new_cov + 0.5 * in_frac - 1.8 * out_frac

            if t_slice.any():
                # Color similarity on occupied target voxels
                g_rgb = self.grid[1:4, x0:x1, y0:y1, z0:z1][:, t_slice].mean(axis=1)
                col_err = float(np.abs(g_rgb - rgb_arr).mean())
                sc += 0.6 * (1.0 - col_err)
                # Semantic channel match (wheels in wheel wells, glass in canopy, lights at ends!)
                g_glass = float(self.grid[4, x0:x1, y0:y1, z0:z1][t_slice].mean())
                g_light = float(self.grid[5, x0:x1, y0:y1, z0:z1][t_slice].mean())
                g_wheel = float(self.grid[6, x0:x1, y0:y1, z0:z1][t_slice].mean())
                if is_wheel:
                    sc += 1.4 * g_wheel - 0.8 * (1.0 - g_wheel)
                elif is_glass:
                    sc += 1.2 * g_glass - 0.5 * (1.0 - g_glass)
                elif is_light:
                    sc += 1.1 * g_light
                else:
                    # Don't block wheel wells or glass canopy with solid opaque body bricks!
                    sc -= 0.7 * g_wheel + 0.4 * g_glass
            scores[i] = sc
        return scores


def render_vehicle_blueprint_sheet(
    grid: np.ndarray,
    title: str = "",
    cell: int = 8,
) -> Image.Image:
    """Render a crisp 3-orthographic (Side, Top, Front) + Semantic visualization of a `(7,16,12,32)` blueprint."""
    occ = grid[0] > 0.5
    rgb = np.clip(grid[1:4], 0.0, 1.0)
    # Side view: (Y_up flipped, Z) — pick first occupied voxel along +X
    side = np.full((VBP_GY, VBP_GZ, 3), 242, dtype=np.uint8)
    for y in range(VBP_GY):
        for z in range(VBP_GZ):
            xs = np.flatnonzero(occ[:, y, z])
            if len(xs):
                x = int(xs[-1])  # outer +X surface
                c = (rgb[:, x, y, z] * 255).astype(np.uint8)
                if grid[4, x, y, z] > 0.4:
                    c = np.array([120, 175, 220], dtype=np.uint8)
                elif grid[5, x, y, z] > 0.4:
                    c = np.array([255, 210, 80], dtype=np.uint8) if z < VBP_GZ // 2 else np.array([230, 50, 40], dtype=np.uint8)
                side[VBP_GY - 1 - y, z] = c

    # Top view: (X, Z) — pick highest occupied voxel along Y
    top = np.full((VBP_GX, VBP_GZ, 3), 242, dtype=np.uint8)
    for x in range(VBP_GX):
        for z in range(VBP_GZ):
            ys = np.flatnonzero(occ[x, :, z])
            if len(ys):
                y = int(ys[-1])
                c = (rgb[:, x, y, z] * 255).astype(np.uint8)
                if grid[4, x, y, z] > 0.4:
                    c = np.array([120, 175, 220], dtype=np.uint8)
                top[x, z] = c

    # Front view: (Y_up flipped, X) — pick front-most occupied voxel along -Z
    front = np.full((VBP_GY, VBP_GX, 3), 242, dtype=np.uint8)
    for y in range(VBP_GY):
        for x in range(VBP_GX):
            zs = np.flatnonzero(occ[x, y, :])
            if len(zs):
                z = int(zs[0])
                c = (rgb[:, x, y, z] * 255).astype(np.uint8)
                if grid[4, x, y, z] > 0.4:
                    c = np.array([120, 175, 220], dtype=np.uint8)
                elif grid[5, x, y, z] > 0.4:
                    c = np.array([255, 225, 110], dtype=np.uint8)
                front[VBP_GY - 1 - y, x] = c

    im_s = Image.fromarray(side).resize((VBP_GZ * cell, VBP_GY * cell), Image.NEAREST)
    im_t = Image.fromarray(top).resize((VBP_GZ * cell, VBP_GX * cell), Image.NEAREST)
    im_f = Image.fromarray(front).resize((VBP_GX * cell, VBP_GY * cell), Image.NEAREST)

    pad = 10
    w = im_s.width + im_f.width + 3 * pad
    h = im_s.height + im_t.height + 3 * pad + (22 if title else 0)
    canvas = Image.new("RGB", (w, h), (248, 249, 251))
    y_off = 22 if title else 0
    if title:
        draw = ImageDraw.Draw(canvas)
        draw.text((pad, 4), title[:68], fill=(30, 35, 45))
    canvas.paste(im_s, (pad, y_off + pad))
    canvas.paste(im_f, (2 * pad + im_s.width, y_off + pad))
    canvas.paste(im_t, (pad, y_off + 2 * pad + im_s.height))
    return canvas
