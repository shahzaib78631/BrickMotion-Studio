#!/usr/bin/env python3
"""
LDraw .dat mesh loader and 4-LDU voxel/SDF/normal precomputer.

LEGO geometry has an exact GCD of 4 LDU:
  1 stud = 20 LDU = 5 cells
  1 plate = 8 LDU = 2 cells
  1 bracket flange = 4 LDU = 1 cell
"""
from __future__ import annotations

import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from scipy.ndimage import binary_fill_holes, distance_transform_edt

LDRAW_ROOT = Path("/Users/mac/Projects/BrickMotion-Studio/public/ldraw")
CELL_LDU = 4.0  # 4 LDU per voxel


def find_ldraw_file(name: str) -> Optional[Path]:
    """Resolve an LDraw part/subpart/primitive filename."""
    clean = name.replace("\\", "/").lower()
    for base in (LDRAW_ROOT / "parts", LDRAW_ROOT / "p", LDRAW_ROOT / "parts" / "s"):
        p = base / clean
        if p.exists():
            return p
    return None


def load_part_triangles(
    part_id: str,
    skip_studs: bool = True,
    max_depth: int = 8,
) -> np.ndarray:
    """
    Recursively load all triangles (N, 3, 3) in local LDU coordinates for an LDraw part.
    Quads are split into 2 triangles. Stud primitives are optionally skipped so
    collision/body volumes match the physical body (not protruding stud cylinders).
    """
    tris: List[np.ndarray] = []

    def _recurse(fname: str, M: np.ndarray, depth: int) -> None:
        if depth > max_depth:
            return
        low = fname.replace("\\", "/").lower()
        if skip_studs and (low.startswith("stud") or "/stud" in low):
            return
        path = find_ldraw_file(low)
        if path is None:
            return
        try:
            text = path.read_text(errors="ignore")
        except OSError:
            return
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line[0] not in ("1", "3", "4"):
                continue
            toks = line.split()
            kind = toks[0]
            if kind == "1" and len(toks) >= 15:
                vals = [float(v) for v in toks[2:14]]
                sub_M = np.array(
                    [
                        [vals[3], vals[4], vals[5], vals[0]],
                        [vals[6], vals[7], vals[8], vals[1]],
                        [vals[9], vals[10], vals[11], vals[2]],
                        [0.0, 0.0, 0.0, 1.0],
                    ],
                    dtype=np.float64,
                )
                sub_name = " ".join(toks[14:])
                _recurse(sub_name, M @ sub_M, depth + 1)
            elif kind == "3" and len(toks) >= 11:
                pts = np.array([float(v) for v in toks[2:11]], dtype=np.float64).reshape(3, 3)
                pts_h = np.hstack([pts, np.ones((3, 1))])
                pts_w = (M @ pts_h.T).T[:, :3]
                tris.append(pts_w)
            elif kind == "4" and len(toks) >= 14:
                pts = np.array([float(v) for v in toks[2:14]], dtype=np.float64).reshape(4, 3)
                pts_h = np.hstack([pts, np.ones((4, 1))])
                pts_w = (M @ pts_h.T).T[:, :3]
                tris.append(pts_w[[0, 1, 2]])
                tris.append(pts_w[[0, 2, 3]])

    fname = part_id if part_id.lower().endswith(".dat") else f"{part_id}.dat"
    _recurse(fname, np.eye(4, dtype=np.float64), 0)
    if not tris:
        return np.zeros((0, 3, 3), dtype=np.float64)
    return np.stack(tris, axis=0)


def voxelize_triangles_4ldu(
    tris: np.ndarray,
    cell: float = CELL_LDU,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Rasterize triangle mesh onto a 4-LDU grid.
    Returns:
      origin_idx: int[3] grid index of (0,0,0) corner of the local voxel array
      occ: bool[nx, ny, nz] solid voxel occupancy
      normals: float32[nx, ny, nz, 3] unit outward surface normals on occupied voxels
    """
    if len(tris) == 0:
        return np.zeros(3, dtype=np.int32), np.zeros((1, 1, 1), dtype=bool), np.zeros((1, 1, 1, 3), dtype=np.float32)

    pts = tris.reshape(-1, 3)
    pmin = pts.min(axis=0)
    pmax = pts.max(axis=0)
    # Exact cell count without half-cell bloat (e.g. 20 LDU = 5 cells, 8 LDU = 2 cells)
    shape = np.maximum(np.round((pmax - pmin) / cell).astype(np.int32), 1)
    # Exact LDU origin of voxel (0,0,0) corner
    origin_ldu = pmin.copy()

    occ = np.zeros(tuple(shape), dtype=bool)

    # Dense barycentric sampling over each triangle (step ~ 1.5 LDU)
    v0 = tris[:, 0]
    v1 = tris[:, 1]
    v2 = tris[:, 2]
    e1 = v1 - v0
    e2 = v2 - v0
    lens = np.maximum(np.linalg.norm(e1, axis=1), np.linalg.norm(e2, axis=1))

    all_samples = []
    for i in range(len(tris)):
        steps = max(2, int(math.ceil(lens[i] / 1.5)))
        u = np.linspace(0.0, 1.0, steps + 1)
        uu, vv = np.meshgrid(u, u, indexing="ij")
        mask = (uu + vv) <= 1.0 + 1e-9
        u_f = uu[mask][:, None]
        v_f = vv[mask][:, None]
        s = v0[i] + u_f * e1[i] + v_f * e2[i]
        all_samples.append(s)

    samples = np.vstack(all_samples)
    center = 0.5 * (pmin + pmax)
    nudged = samples + 0.15 * np.sign(center - samples)
    idx = np.floor((nudged - origin_ldu) / cell).astype(np.int32)
    idx = np.clip(idx, 0, shape - 1)
    occ[idx[:, 0], idx[:, 1], idx[:, 2]] = True

    # Fill enclosed interior holes
    padded = np.pad(occ, 1, mode="constant", constant_values=False)
    filled = binary_fill_holes(padded)[1:-1, 1:-1, 1:-1]
    occ = occ | filled

    # Estimate outward surface normals via gradient of EDT on padded occupancy
    pad2 = np.pad(occ, 2, mode="constant", constant_values=False)
    sdf = distance_transform_edt(~pad2) - distance_transform_edt(pad2)
    gx, gy, gz = np.gradient(sdf)
    grad = np.stack([gx, gy, gz], axis=-1)[2:-2, 2:-2, 2:-2]
    norm = np.linalg.norm(grad, axis=-1, keepdims=True)
    normals = np.where(norm > 1e-6, grad / np.maximum(norm, 1e-6), 0.0).astype(np.float32)

    return origin_ldu.astype(np.float32), occ, normals


# 24 proper cube rotations (det = +1)
def _build_24_rotations() -> List[np.ndarray]:
    rots: List[np.ndarray] = []
    axes = [
        np.array([1, 0, 0]), np.array([-1, 0, 0]),
        np.array([0, 1, 0]), np.array([0, -1, 0]),
        np.array([0, 0, 1]), np.array([0, 0, -1]),
    ]
    for a in axes:
        for b in axes:
            if np.dot(a, b) != 0:
                continue
            c = np.cross(a, b)
            M = np.stack([a, b, c], axis=1).astype(np.float64)
            if round(np.linalg.det(M)) == 1:
                rots.append(M)
    return rots


ROTATIONS_24 = _build_24_rotations()


@lru_cache(maxsize=256)
def get_part_base(part_id: str) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    tris = load_part_triangles(part_id, skip_studs=True)
    return voxelize_triangles_4ldu(tris)


def get_part_oriented(
    part_id: str,
    rot_idx: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """
    Returns (origin_idx, occ, normals, R3x3) for part_id under rotation ROTATIONS_24[rot_idx].
    Computes exact rotated voxel grid by transforming the base triangles (so half-cell offsets
    are exact).
    """
    R = ROTATIONS_24[rot_idx]
    tris = load_part_triangles(part_id, skip_studs=True)
    if len(tris) == 0:
        return np.zeros(3, dtype=np.int32), np.zeros((1, 1, 1), dtype=bool), np.zeros((1, 1, 1, 3), dtype=np.float32), R
    rtris = np.einsum("ij,nkj->nki", R, tris)
    bmin, occ, normals = voxelize_triangles_4ldu(rtris)
    return bmin, occ, normals, R


if __name__ == "__main__":
    for pid in ["3022", "11477", "15068", "25269", "24246", "54200", "26047", "98138p2e"]:
        bmin, occ, _ = get_part_base(pid)
        print(f"{pid:10s} origin={bmin.tolist()} shape={list(occ.shape)} voxels={int(occ.sum())}")
