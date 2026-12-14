#!/usr/bin/env python3
"""
Continuous Analytic CSG Signed Distance Field (SDF) model of Scooby-Doo
with exact LDU geometry, LEGO micro-bevels, and brick-seam edge lines (NO voxels!).

Runs on Apple Silicon MPS (or CPU) via PyTorch sphere-tracing raymarching.
Outputs:
  1. Side-by-side comparison against the reference image
  2. 4-direction turnaround sheet (Front-Left, Front-Right, Rear-Right, Rear-Left)
"""
from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Tuple

import cv2
import numpy as np
import torch
from PIL import Image

DEVICE = torch.device("mps" if torch.backends.mps.is_available() else "cpu")

# LDraw color palette (linear-ish sRGB tuned to match Studio EyeSight render)
PALETTE = torch.tensor(
    [
        [0.41, 0.24, 0.16],  # 0: Reddish Brown (70)
        [0.12, 0.13, 0.14],  # 1: Black (0)
        [0.94, 0.94, 0.95],  # 2: White (15)
        [0.95, 0.72, 0.14],  # 3: Bright Light Orange (191)
        [0.26, 0.68, 0.78],  # 4: Medium Azure (322)
    ],
    dtype=torch.float32,
    device=DEVICE,
)
C_BROWN, C_BLACK, C_WHITE, C_BLO, C_AZURE = 0, 1, 2, 3, 4


# ============================================================================
# Exact Analytic SDF Primitives (all in LDU: +X left, +Y up, +Z front)
# ============================================================================
def sd_box(p: torch.Tensor, c: Tuple[float, float, float], b: Tuple[float, float, float], r: float = 0.45) -> torch.Tensor:
    q = torch.abs(p - torch.tensor(c, device=p.device, dtype=p.dtype)) - (torch.tensor(b, device=p.device, dtype=p.dtype) - r)
    return torch.linalg.norm(torch.clamp(q, min=0.0), dim=-1) + torch.clamp(q.max(dim=-1).values, max=0.0) - r


def sd_cyl_z(p: torch.Tensor, c: Tuple[float, float, float], rad: float, half_h: float, r: float = 0.4) -> torch.Tensor:
    q = p - torch.tensor(c, device=p.device, dtype=p.dtype)
    d_rad = torch.sqrt(q[..., 0] ** 2 + q[..., 1] ** 2 + 1e-12) - (rad - r)
    d_z = torch.abs(q[..., 2]) - (half_h - r)
    w = torch.stack([d_rad, d_z], dim=-1)
    return torch.linalg.norm(torch.clamp(w, min=0.0), dim=-1) + torch.clamp(w.max(dim=-1).values, max=0.0) - r


def sd_cyl_x(p: torch.Tensor, c: Tuple[float, float, float], rad: float, half_h: float, r: float = 0.4) -> torch.Tensor:
    q = p - torch.tensor(c, device=p.device, dtype=p.dtype)
    d_rad = torch.sqrt(q[..., 1] ** 2 + q[..., 2] ** 2 + 1e-12) - (rad - r)
    d_x = torch.abs(q[..., 0]) - (half_h - r)
    w = torch.stack([d_rad, d_x], dim=-1)
    return torch.linalg.norm(torch.clamp(w, min=0.0), dim=-1) + torch.clamp(w.max(dim=-1).values, max=0.0) - r


def sd_ring_x(p: torch.Tensor, c: Tuple[float, float, float], r_out: float, r_in: float, half_h: float, r: float = 0.35) -> torch.Tensor:
    outer = sd_cyl_x(p, c, r_out, half_h, r=r)
    q = p - torch.tensor(c, device=p.device, dtype=p.dtype)
    inner = torch.sqrt(q[..., 1] ** 2 + q[..., 2] ** 2 + 1e-12) - r_in
    return torch.maximum(outer, -inner)


def sd_plane_cut(d: torch.Tensor, p: torch.Tensor, pt: Tuple[float, float, float], normal: Tuple[float, float, float], r: float = 0.45) -> torch.Tensor:
    """Smoothly beveled half-space intersection: keeps side where dot(p - pt, normal) <= 0."""
    n = torch.tensor(normal, device=p.device, dtype=p.dtype)
    n = n / torch.linalg.norm(n)
    dp = torch.sum((p - torch.tensor(pt, device=p.device, dtype=p.dtype)) * n, dim=-1)
    # Smooth max for crisp LEGO bevel edge
    h = torch.clamp(0.5 - 0.5 * (dp - d) / max(r, 1e-4), 0.0, 1.0)
    return torch.lerp(dp, d, h) + r * h * (1.0 - h)


def sd_d_tile_z(p: torch.Tensor, c: Tuple[float, float, float], half_w: float, half_t: float, round_down: bool = True, r: float = 0.4) -> torch.Tensor:
    """24246 half-circle D-tile facing +Z: square on top (or bottom), semicircle on opposite end."""
    box_d = sd_box(p, (c[0], c[1] + (half_w * 0.5 if round_down else -half_w * 0.5), c[2]), (half_w, half_w * 0.5, half_t), r=r)
    cyl_d = sd_cyl_z(p, c, half_w, half_t, r=r)
    return torch.minimum(box_d, cyl_d)


def sd_d_toe_x(p: torch.Tensor, c: Tuple[float, float, float], half_t: float, rad: float = 9.8, r: float = 0.35) -> torch.Tensor:
    """Vertical 24246 toe standing on floor: flat bottom at c[1]-rad, rounded front-top at +Z."""
    # Back-bottom quarter is square, front-top is semicircular arc
    box_bot = sd_box(p, (c[0], c[1] - rad * 0.5, c[2]), (half_t, rad * 0.5, rad), r=r)
    box_back = sd_box(p, (c[0], c[1], c[2] - rad * 0.5), (half_t, rad, rad * 0.5), r=r)
    cyl = sd_cyl_x(p, (c[0], c[1], c[2]), rad, half_t, r=r)
    return torch.minimum(torch.minimum(box_bot, box_back), cyl)


def sd_seam_groove(d: torch.Tensor, coord: torch.Tensor, pos: float, width: float = 0.55, depth: float = 0.45) -> torch.Tensor:
    """Carve a crisp LEGO brick-seam V-groove along coord == pos."""
    groove = depth * torch.clamp(1.0 - torch.abs(coord - pos) / width, min=0.0)
    return d + groove


def op_union(d1: torch.Tensor, c1: torch.Tensor, d2: torch.Tensor, c2_id: int) -> Tuple[torch.Tensor, torch.Tensor]:
    mask = d2 < d1
    d = torch.where(mask, d2, d1)
    c = torch.where(mask, torch.full_like(c1, c2_id), c1)
    return d, c


def op_sub(d_base: torch.Tensor, d_cut: torch.Tensor) -> torch.Tensor:
    return torch.maximum(d_base, -d_cut)


# ============================================================================
# Detailed Scooby-Doo Analytic SDF (exact LDU, bilateral symmetry X <-> -X)
# ============================================================================
def scooby_sdf(p: torch.Tensor) -> Tuple[torch.Tensor, torch.Tensor]:
    """
    Evaluate (signed_distance, color_id) at points p (..., 3) in LDU.
      +X = Scooby's left (symmetric across X = 0)
      +Y = UP (floor is Y = 0)
      +Z = FRONT (nose points toward +Z)
    """
    px = torch.abs(p[..., 0])
    py = p[..., 1]
    pz = p[..., 2]
    ps = torch.stack([px, py, pz], dim=-1)  # bilateral-symmetric coordinates!

    d = torch.full(p.shape[:-1], 1e5, dtype=p.dtype, device=p.device)
    col = torch.zeros(p.shape[:-1], dtype=torch.int64, device=p.device)

    # ------------------------------------------------------------------------
    # 1. TORSO CORE & CURVED CHEST (with vertical centerline & plate seams)
    # ------------------------------------------------------------------------
    # Inner torso block (tucked up above Y=20 so chest/belly has clean clearance over floor!)
    torso = sd_box(ps, (0.0, 48.0, -6.0), (19.6, 26.0, 21.0), r=0.5)
    # Curved chest (2x2 curved slopes side-by-side, curving smoothly down-and-inward)
    chest_box = sd_box(ps, (9.9, 46.0, 14.0), (9.8, 28.0, 14.0), r=0.45)
    chest_cyl = torch.sqrt((py - 68.0) ** 2 + (pz + 18.0) ** 2 + 1e-12) - 44.5
    chest = torch.maximum(chest_box, chest_cyl)
    chest = sd_plane_cut(chest, ps, (0.0, 22.0, 18.0), (0.0, -0.78, 0.62), r=0.5)
    chest = sd_seam_groove(chest, px, 0.0, width=0.5, depth=0.45)
    chest = sd_seam_groove(chest, py, 46.0, width=0.5, depth=0.35)
    d, col = op_union(d, col, torch.minimum(torso, chest), C_BROWN)

    # Upper back / rump curved dome (behind collar, sloping smoothly down toward tail)
    rump_box = sd_box(ps, (0.0, 62.0, -22.0), (19.6, 15.0, 20.0), r=0.45)
    rump_cyl = torch.sqrt((py - 34.0) ** 2 + (pz + 10.0) ** 2 + 1e-12) - 40.0
    rump = torch.maximum(rump_box, rump_cyl)
    rump = sd_seam_groove(rump, px, 0.0, width=0.5, depth=0.35)
    d, col = op_union(d, col, rump, C_BROWN)

    # ------------------------------------------------------------------------
    # 2. FRONT SHOULDERS, BLACK SPOTS & FRONT LEGS (matching zoomed screenshot!)
    # ------------------------------------------------------------------------
    # Diagonal chamfered wing/gusset between chest and front shoulder
    gusset = sd_box(ps, (19.0, 56.0, 14.0), (4.5, 16.0, 8.0), r=0.4)
    gusset = sd_plane_cut(gusset, ps, (21.0, 48.0, 20.0), (0.5, -0.4, 0.76), r=0.4)
    d, col = op_union(d, col, gusset, C_BROWN)

    # Upper front shoulder curved slope (brown, sloping down-and-outward)
    sh_front = sd_box(ps, (24.5, 62.0, 6.0), (6.5, 10.5, 8.0), r=0.45)
    sh_front = sd_plane_cut(sh_front, ps, (28.0, 70.0, 6.0), (0.82, 0.57, 0.0), r=0.5)
    sh_front = sd_seam_groove(sh_front, pz, -1.8, width=0.55, depth=0.45)
    d, col = op_union(d, col, sh_front, C_BROWN)

    # Black sloped spot flush directly behind the brown shoulder slope!
    sh_black = sd_box(ps, (24.5, 62.0, -8.0), (6.5, 10.5, 6.2), r=0.45)
    sh_black = sd_plane_cut(sh_black, ps, (28.0, 70.0, -8.0), (0.82, 0.57, 0.0), r=0.5)
    d, col = op_union(d, col, sh_black, C_BLACK)

    # Lower shoulder & vertical front leg column (with recessed pocket for black round tile)
    leg_col = sd_box(ps, (24.5, 36.0, 5.5), (6.0, 18.0, 10.5), r=0.45)
    # Carve recessed pocket around black 1x1 round spot
    pocket = sd_box(ps, (29.5, 48.0, 3.0), (3.5, 6.2, 6.2), r=0.3)
    leg_col = op_sub(leg_col, pocket)
    # Lower leg curves gently inward toward ankle
    leg_col = sd_plane_cut(leg_col, ps, (28.0, 18.0, 14.0), (0.2, -0.65, 0.73), r=0.5)
    # Crisp horizontal & vertical brick seams on the leg
    leg_col = sd_seam_groove(leg_col, py, 39.0, width=0.5, depth=0.35)
    leg_col = sd_seam_groove(leg_col, py, 24.0, width=0.5, depth=0.35)
    leg_col = sd_seam_groove(leg_col, pz, -3.5, width=0.5, depth=0.4)
    d, col = op_union(d, col, leg_col, C_BROWN)

    # Black 1x1 round tile spot (98138) sitting proudly inside the shoulder pocket!
    spot_round = sd_cyl_x(ps, (30.2, 48.0, 3.0), rad=6.8, half_h=3.6, r=0.4)
    d, col = op_union(d, col, spot_round, C_BLACK)

    # ------------------------------------------------------------------------
    # 3. CIRCULAR HIND HAUNCHES (4x 25269 quarter-round tiles with '+' seam!)
    # ------------------------------------------------------------------------
    # Backing plate behind circular haunch
    haunch_back = sd_cyl_x(ps, (22.5, 36.0, -21.0), rad=18.0, half_h=3.5, r=0.4)
    d, col = op_union(d, col, haunch_back, C_BROWN)

    # Outer 2x2 circular disk (radius 19.8 LDU, 6.5 LDU thick) with crisp '+' cross seam!
    haunch = sd_cyl_x(ps, (27.5, 36.0, -21.0), rad=19.8, half_h=3.8, r=0.45)
    haunch = sd_seam_groove(haunch, py, 36.0, width=0.55, depth=0.5)
    haunch = sd_seam_groove(haunch, pz, -21.0, width=0.55, depth=0.5)
    d, col = op_union(d, col, haunch, C_BROWN)

    # ------------------------------------------------------------------------
    # 4. PAWS (4 paws resting on Y = 0, each with 2 vertical D-toes + gap!)
    # ------------------------------------------------------------------------
    # Front paws at |X| = 24.5, Z = 18
    fp_outer = sd_d_toe_x(ps, (29.8, 9.8, 17.5), half_t=3.5, rad=9.6, r=0.35)
    fp_inner = sd_d_toe_x(ps, (19.2, 9.8, 17.5), half_t=3.5, rad=9.6, r=0.35)
    fp_ankle = sd_box(ps, (24.5, 16.0, 12.0), (8.8, 3.8, 7.0), r=0.35)
    d, col = op_union(d, col, torch.minimum(torch.minimum(fp_outer, fp_inner), fp_ankle), C_BROWN)

    # Rear paws at |X| = 24.5, Z = -20 (tucked under circular haunches)
    rp_outer = sd_d_toe_x(ps, (29.8, 9.8, -19.5), half_t=3.5, rad=9.6, r=0.35)
    rp_inner = sd_d_toe_x(ps, (19.2, 9.8, -19.5), half_t=3.5, rad=9.6, r=0.35)
    rp_ankle = sd_box(ps, (24.5, 16.0, -24.0), (8.8, 3.8, 6.0), r=0.35)
    d, col = op_union(d, col, torch.minimum(torch.minimum(rp_outer, rp_inner), rp_ankle), C_BROWN)

    # ------------------------------------------------------------------------
    # 5. UPRIGHT CURVED TAIL (with hollow recessed front cavity — clearly visible!)
    # ------------------------------------------------------------------------
    tail_box = sd_box(ps, (0.0, 64.0, -45.0), (9.6, 30.0, 10.5), r=0.45)
    # Outer back curve of tail
    tail_arc = torch.sqrt((py - 74.0) ** 2 + (pz + 18.0) ** 2 + 1e-12) - 37.5
    tail = torch.maximum(tail_box, tail_arc)
    # Carve hollow front recess on upper tail (visible in reference image!)
    tail_cav = sd_box(ps, (0.0, 78.0, -38.5), (6.4, 12.5, 5.5), r=0.3)
    tail = op_sub(tail, tail_cav)
    d, col = op_union(d, col, tail, C_BROWN)

    # ------------------------------------------------------------------------
    # 6. COLLAR (Medium Azure 322), SCOOBY TAG (BLO 191) & NECK
    # ------------------------------------------------------------------------
    collar = sd_box(ps, (0.0, 78.0, 2.0), (19.8, 4.0, 19.8), r=0.4)
    collar = sd_seam_groove(collar, pz, 2.0, width=0.5, depth=0.35)
    d, col = op_union(d, col, collar, C_AZURE)

    # Azure clip (11476) protruding in front of collar holding tag top
    clip = sd_box(ps, (0.0, 78.0, 23.5), (6.5, 3.6, 3.5), r=0.4)
    d, col = op_union(d, col, clip, C_AZURE)

    # Bright Light Orange Scooby tag (26047): round top + U-handle with open D-hole!
    tag_top = sd_cyl_z(ps, (0.0, 74.0, 25.0), rad=8.2, half_h=3.6, r=0.45)
    tag_body = sd_d_tile_z(ps, (0.0, 58.0, 25.0), half_w=8.2, half_t=3.6, round_down=True, r=0.45)
    tag_bridge = sd_box(ps, (0.0, 66.0, 25.0), (8.2, 8.0, 3.6), r=0.45)
    tag = torch.minimum(torch.minimum(tag_top, tag_body), tag_bridge)
    # Open D-shaped hole inside the lower U-handle
    tag_hole = sd_d_tile_z(ps, (0.0, 59.0, 25.0), half_w=4.0, half_t=6.0, round_down=True, r=0.3)
    tag = op_sub(tag, tag_hole)
    # Vertical clip slot at top of tag
    tag_slot = sd_box(ps, (0.0, 72.5, 27.5), (2.4, 5.0, 2.2), r=0.2)
    tag = op_sub(tag, tag_slot)
    d, col = op_union(d, col, tag, C_BLO)

    # Neck (2 plates of 2x2 Reddish Brown with horizontal seam)
    neck = sd_box(ps, (0.0, 90.0, 2.0), (19.8, 8.0, 19.8), r=0.4)
    neck = sd_seam_groove(neck, py, 90.0, width=0.5, depth=0.4)
    d, col = op_union(d, col, neck, C_BROWN)

    # ------------------------------------------------------------------------
    # 7. HEAD, SNOUT, CHIN, CHEEKS, EYES, EYEBROW RAIL & SKULL CURVE
    # ------------------------------------------------------------------------
    # Head main block + tapered lower jaw/cheeks
    head_core = sd_box(ps, (0.0, 120.0, 2.0), (20.0, 22.0, 20.0), r=0.45)
    # Slight lower cheek taper into neck
    head_core = sd_plane_cut(head_core, ps, (20.0, 102.0, 2.0), (0.35, -0.94, 0.0), r=0.5)
    # Crisp horizontal plate seam at Y=120 and Y=106
    head_core = sd_seam_groove(head_core, py, 120.0, width=0.5, depth=0.4)
    head_core = sd_seam_groove(head_core, py, 106.0, width=0.5, depth=0.35)
    d, col = op_union(d, col, head_core, C_BROWN)

    # Protruding Snout (2 studs wide, flat top, crisp diagonal chin!)
    snout = sd_box(ps, (0.0, 113.0, 31.0), (19.6, 12.0, 12.5), r=0.45)
    snout = sd_plane_cut(snout, ps, (0.0, 101.0, 41.0), (0.0, -0.76, 0.65), r=0.5)
    snout = sd_seam_groove(snout, py, 120.5, width=0.5, depth=0.35)
    d, col = op_union(d, col, snout, C_BROWN)

    # Black Nose (24246 half-circle D-tile, flat top, rounded bottom)
    nose = sd_d_tile_z(ps, (0.0, 115.5, 46.5), half_w=8.4, half_t=3.8, round_down=True, r=0.45)
    d, col = op_union(d, col, nose, C_BLACK)

    # Cheeks (curved 29120/11477 slopes flanking the eyes on +-X)
    cheek = sd_box(ps, (22.5, 129.0, 6.0), (4.5, 9.0, 11.0), r=0.45)
    cheek = sd_plane_cut(cheek, ps, (25.0, 136.0, 12.0), (0.65, 0.65, 0.4), r=0.5)
    d, col = op_union(d, col, cheek, C_BROWN)

    # Eyes (2x White 98138p2e round tiles at X = +-9.8, Y = 131, Z = 25)
    eye_w = sd_cyl_z(ps, (9.8, 131.0, 25.0), rad=9.4, half_h=3.8, r=0.45)
    d, col = op_union(d, col, eye_w, C_WHITE)

    # Black off-centered pupils (flush on front of white eyes, looking slightly toward nose/center)
    # Left eye (+X): pupil at X=+7.2; Right eye (-X): pupil at X=-7.2 -> symmetric px = 7.2!
    pupil = sd_cyl_z(ps, (7.4, 130.5, 28.9), rad=3.6, half_h=0.35, r=0.1)
    d, col = op_union(d, col, pupil, C_BLACK)

    # Eyebrow Door Rail (32028) projecting over eyes
    brow = sd_box(ps, (0.0, 144.0, 14.0), (19.6, 3.8, 13.5), r=0.4)
    brow = sd_seam_groove(brow, py, 141.0, width=0.45, depth=0.35)
    d, col = op_union(d, col, brow, C_BROWN)

    # Top of Skull Curved Slope (15068) curving smoothly from back down to eyebrow
    skull_box = sd_box(ps, (0.0, 151.0, 1.0), (19.6, 8.0, 19.6), r=0.45)
    skull_cyl = torch.sqrt((py - 122.0) ** 2 + (pz + 6.0) ** 2 + 1e-12) - 35.5
    skull = torch.maximum(skull_box, skull_cyl)
    d, col = op_union(d, col, skull, C_BROWN)

    # ------------------------------------------------------------------------
    # 8. EARS (clip stem + 4081b hollow ring + 54200 pointed cheese tip!)
    # ------------------------------------------------------------------------
    # Lower clip stem on upper-back side of head
    ear_stem = sd_box(ps, (21.5, 134.0, -10.0), (4.5, 7.5, 5.5), r=0.4)
    d, col = op_union(d, col, ear_stem, C_BROWN)

    # 4081b hollow circular ring facing +-X
    ear_ring = sd_ring_x(ps, (23.0, 150.0, -10.0), r_out=9.2, r_in=5.2, half_h=4.3, r=0.35)
    d, col = op_union(d, col, ear_ring, C_BROWN)

    # 54200 pointed cheese slope ear tip on top of ring (tall vertical front edge, slopes down to back)
    ear_tip = sd_box(ps, (23.0, 167.0, -10.0), (4.5, 10.5, 8.2), r=0.4)
    ear_tip = sd_plane_cut(ear_tip, ps, (23.0, 174.0, -6.0), (0.0, 0.56, -0.83), r=0.4)
    # Recessed triangular hollow on inner/back side of ear tip (visible on far ear in photo)
    ear_cav = sd_box(ps, (23.0, 165.0, -15.0), (2.4, 5.5, 3.5), r=0.25)
    ear_tip = op_sub(ear_tip, ear_cav)
    d, col = op_union(d, col, ear_tip, C_BROWN)

    return d, col


# ============================================================================
# GPU Sphere-Tracing Raymarcher (with AO, soft shadows, studio lighting)
# ============================================================================
def estimate_normal(p: torch.Tensor, eps: float = 0.25) -> torch.Tensor:
    ex = torch.tensor([eps, 0.0, 0.0], device=p.device)
    ey = torch.tensor([0.0, eps, 0.0], device=p.device)
    ez = torch.tensor([0.0, 0.0, eps], device=p.device)
    nx = scooby_sdf(p + ex)[0] - scooby_sdf(p - ex)[0]
    ny = scooby_sdf(p + ey)[0] - scooby_sdf(p - ey)[0]
    nz = scooby_sdf(p + ez)[0] - scooby_sdf(p - ez)[0]
    n = torch.stack([nx, ny, nz], dim=-1)
    return n / (torch.linalg.norm(n, dim=-1, keepdim=True) + 1e-8)


def calc_ao(p: torch.Tensor, n: torch.Tensor) -> torch.Tensor:
    ao = torch.zeros(p.shape[:-1], device=p.device, dtype=p.dtype)
    sca = 1.0
    for i in range(1, 6):
        hr = 1.2 + 2.8 * i
        d = scooby_sdf(p + n * hr)[0]
        ao += torch.clamp(hr - d, min=0.0) * sca / hr
        sca *= 0.65
    return torch.clamp(1.0 - 0.55 * ao, 0.25, 1.0)


def soft_shadow(ro: torch.Tensor, rd: torch.Tensor, tmin: float = 2.0, tmax: float = 180.0, k: float = 6.0) -> torch.Tensor:
    res = torch.ones(ro.shape[:-1], device=ro.device, dtype=ro.dtype)
    t = torch.full(ro.shape[:-1], tmin, device=ro.device, dtype=ro.dtype)
    for _ in range(28):
        h = scooby_sdf(ro + rd * t.unsqueeze(-1))[0]
        res = torch.minimum(res, torch.clamp(k * h / t, 0.0, 1.0))
        t = t + torch.clamp(h, min=1.5, max=20.0)
        if torch.all(t > tmax):
            break
    return torch.clamp(res, 0.25, 1.0)


@torch.no_grad()
def render_view(
    azimuth_deg: float,
    elevation_deg: float = 13.0,
    width: int = 560,
    height: int = 420,
    fov_y_deg: float = 28.0,
    distance: float = 470.0,
    target: Tuple[float, float, float] = (0.0, 82.0, 0.0),
) -> np.ndarray:
    """
    azimuth_deg > 0 places camera on Scooby's LEFT (+X) looking at +Z front
    (matches the reference image where Scooby faces left!).
    """
    az = math.radians(azimuth_deg)
    el = math.radians(elevation_deg)
    tgt = torch.tensor(target, device=DEVICE, dtype=torch.float32)
    eye = tgt + distance * torch.tensor(
        [math.sin(az) * math.cos(el), math.sin(el), math.cos(az) * math.cos(el)],
        device=DEVICE,
        dtype=torch.float32,
    )

    fwd = tgt - eye
    fwd = fwd / torch.linalg.norm(fwd)
    up_w = torch.tensor([0.0, 1.0, 0.0], device=DEVICE)
    right = torch.linalg.cross(fwd, up_w)
    right = right / torch.linalg.norm(right)
    up = torch.linalg.cross(right, fwd)

    aspect = width / height
    tan_half = math.tan(math.radians(fov_y_deg) * 0.5)
    ys = torch.linspace(1.0, -1.0, height, device=DEVICE)
    xs = torch.linspace(-aspect, aspect, width, device=DEVICE)
    yy, xx = torch.meshgrid(ys, xs, indexing="ij")

    rd = fwd[None, None, :] + (xx * tan_half)[..., None] * right[None, None, :] + (yy * tan_half)[..., None] * up[None, None, :]
    rd = rd / torch.linalg.norm(rd, dim=-1, keepdim=True)
    ro = eye[None, None, :].expand_as(rd)

    # Background studio warm peach with subtle vignette
    r2 = (xx / aspect) ** 2 + yy ** 2
    bg_center = torch.tensor([0.99, 0.85, 0.68], device=DEVICE)
    bg_edge = torch.tensor([0.92, 0.72, 0.51], device=DEVICE)
    vig = torch.clamp(r2 * 0.55, 0.0, 1.0)[..., None]
    img = torch.lerp(bg_center, bg_edge, vig)

    # Sphere tracing
    t = torch.zeros((height, width), device=DEVICE)
    hit = torch.zeros((height, width), dtype=torch.bool, device=DEVICE)
    for _ in range(96):
        p = ro + rd * t.unsqueeze(-1)
        d, _ = scooby_sdf(p)
        just_hit = (~hit) & (d < 0.12)
        hit |= just_hit
        t = torch.where(hit, t, t + torch.clamp(d, min=0.1, max=35.0))
        if torch.all(hit | (t > 900.0)):
            break

    # Floor plane contact shadow (Y = 0)
    t_floor = -ro[..., 1] / torch.where(torch.abs(rd[..., 1]) > 1e-5, rd[..., 1], torch.ones_like(rd[..., 1]))
    floor_hit = (~hit) & (t_floor > 0.0) & (t_floor < 900.0)
    if torch.any(floor_hit):
        pf = ro[floor_hit] + rd[floor_hit] * t_floor[floor_hit].unsqueeze(-1)
        l_dir = torch.tensor([0.35, 0.85, 0.40], device=DEVICE)
        l_dir = l_dir / torch.linalg.norm(l_dir)
        sh = soft_shadow(pf, l_dir.expand_as(pf), tmin=1.0, tmax=140.0, k=4.5)
        # Soft contact AO on floor
        d_near = scooby_sdf(pf + torch.tensor([0.0, 2.0, 0.0], device=DEVICE))[0]
        contact = torch.clamp(d_near / 14.0, 0.55, 1.0)
        img[floor_hit] = img[floor_hit] * (0.72 + 0.28 * sh * contact).unsqueeze(-1)

    # Shade hit points
    if torch.any(hit):
        ph = ro[hit] + rd[hit] * t[hit].unsqueeze(-1)
        _, cid = scooby_sdf(ph)
        albedo = PALETTE[cid]
        n = estimate_normal(ph)
        v = -rd[hit]

        # Key light (top-front-left), fill light (right), rim light (back)
        l1 = torch.tensor([0.45, 0.80, 0.40], device=DEVICE)
        l1 = l1 / torch.linalg.norm(l1)
        l2 = torch.tensor([-0.65, 0.45, 0.50], device=DEVICE)
        l2 = l2 / torch.linalg.norm(l2)

        diff1 = torch.clamp(torch.sum(n * l1, dim=-1), min=0.0)
        diff2 = torch.clamp(torch.sum(n * l2, dim=-1), min=0.0)
        h1 = l1 + v
        h1 = h1 / (torch.linalg.norm(h1, dim=-1, keepdim=True) + 1e-8)
        spec = torch.clamp(torch.sum(n * h1, dim=-1), min=0.0) ** 48.0

        ao = calc_ao(ph, n)
        sh = soft_shadow(ph + n * 0.6, l1.expand_as(ph), tmin=1.5, tmax=150.0, k=7.0)

        # Edge highlight / seam darkening from normal curvature
        rgb = (
            albedo * (0.28 * ao + 0.72 * diff1 * sh + 0.22 * diff2 * ao).unsqueeze(-1)
            + 0.22 * (spec * sh).unsqueeze(-1)
        )
        # Subtle warm bounce from peach floor
        bounce = torch.clamp(-n[..., 1], min=0.0) * 0.12
        rgb = rgb + albedo * bounce.unsqueeze(-1) * torch.tensor([1.0, 0.82, 0.65], device=DEVICE)
        img[hit] = torch.clamp(rgb, 0.0, 1.0)

    # Gamma correction (sRGB)
    img_np = (torch.clamp(img, 0.0, 1.0).cpu().numpy() ** (1.0 / 1.15) * 255.0).astype(np.uint8)
    return img_np


if __name__ == "__main__":
    t0 = time.time()
    out_dir = Path("/Users/mac/.t3/userdata/providers/antigravity/d4794bb2c85f00c05e8ac4515e106ad040755036d937955d643fcc47453f6a98/antigravity-acp/brain/9aafc52d-b25f-4ed4-bf8a-bf1feecbe7a6/scratch")

    # 1. Render reference-matched angle (+42 deg) and side-by-side compare
    ref = np.array(Image.open("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-f73b3c87-c180-4e36-b4d7-64a98eae1fae.png").convert("RGB"))
    v_fl = render_view(42.0, 13.0, width=600, height=450)
    ref_rs = cv2.resize(ref, (600, 450), interpolation=cv2.INTER_AREA)
    cmp_img = np.concatenate([ref_rs, v_fl], axis=1)
    cmp_path = out_dir / "scooby_sdf_compare.png"
    Image.fromarray(cmp_img).save(cmp_path)

    # 2. Render 4-direction turnaround (Front-Left, Front-Right, Rear-Right, Rear-Left)
    v_fr = render_view(-42.0, 13.0, width=520, height=390)
    v_rr = render_view(-138.0, 13.0, width=520, height=390)
    v_rl = render_view(138.0, 13.0, width=520, height=390)
    v_fl_sm = cv2.resize(v_fl, (520, 390), interpolation=cv2.INTER_AREA)

    def label_img(im: np.ndarray, text: str) -> np.ndarray:
        out = im.copy()
        cv2.putText(out, text, (16, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (60, 40, 25), 2, cv2.LINE_AA)
        return out

    row1 = np.concatenate([label_img(v_fl_sm, "Front-Left (+42 deg)"), label_img(v_fr, "Front-Right (-42 deg)")], axis=1)
    row2 = np.concatenate([label_img(v_rl, "Rear-Left (+138 deg)"), label_img(v_rr, "Rear-Right (-138 deg)")], axis=1)
    grid4 = np.concatenate([row1, row2], axis=0)
    grid_path = out_dir / "scooby_sdf_4views.png"
    Image.fromarray(grid4).save(grid_path)

    print(f"Rendered comparison + 4-view turnaround on {DEVICE} in {time.time() - t0:.2f}s")
    print("Compare:", cmp_path)
    print("4-views:", grid_path)
