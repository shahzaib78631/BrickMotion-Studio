#!/usr/bin/env python3
"""
Construct a 4-LDU spatial 3D grid + Colored Signed Distance Field (SDF)
from a reference image using bilateral symmetry (X <-> -X) visual-hull carving.

Because a 3/4-view camera at azimuth +theta combined with bilateral symmetry
acts as TWO orthogonal virtual cameras (+theta and -theta, ~90 deg apart),
a single 3/4 view yields a remarkably tight 3D visual hull + colored SDF!
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Tuple

import cv2
import numpy as np
from PIL import Image
from scipy.ndimage import binary_closing, binary_opening, distance_transform_edt, label

CELL_LDU = 4.0

# Scooby-Doo LDraw palette (approximate rendered sRGB in Studio lighting)
SCOOBY_PALETTE_RGB: Dict[int, Tuple[int, int, int]] = {
    70:  (102, 58, 38),    # Reddish Brown
    0:   (32, 34, 38),     # Black
    15:  (235, 235, 235),  # White
    191: (238, 178, 42),   # Bright Light Orange (collar tag)
    322: (68, 168, 192),   # Medium Azure (collar)
}


@dataclass
class Camera:
    eye: np.ndarray      # (3,) LDU (Y-down, -Z front)
    target: np.ndarray   # (3,) LDU
    fov_y_deg: float
    width: int
    height: int

    def project(self, pts: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Project (N, 3) LDU points -> (u, v, depth) in pixel coordinates."""
        fwd = self.target - self.eye
        fwd = fwd / np.linalg.norm(fwd)
        world_up = np.array([0.0, -1.0, 0.0])  # LDraw -Y is UP
        right = np.cross(fwd, world_up)
        right = right / np.linalg.norm(right)
        up = np.cross(right, fwd)

        rel = pts - self.eye[None, :]
        z = rel @ fwd
        x = rel @ right
        y = rel @ up

        f = (0.5 * self.height) / math.tan(math.radians(self.fov_y_deg) * 0.5)
        u = 0.5 * self.width + f * (x / np.maximum(z, 1e-3))
        v = 0.5 * self.height - f * (y / np.maximum(z, 1e-3))
        return u, v, z


def segment_and_quantize(img_rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """
    Segment foreground LEGO model from the studio vignette backdrop + soft floor shadow,
    and quantize foreground pixels cleanly to the 5 Scooby-Doo LDraw color IDs.
    """
    H, W, _ = img_rgb.shape
    # Fit a smooth 2D quadratic RGB background model from the outer 6% border ring
    # so the studio radial vignette is completely subtracted!
    yy, xx = np.meshgrid(np.linspace(-1.0, 1.0, H), np.linspace(-1.0, 1.0, W), indexing="ij")
    border = (np.abs(xx) > 0.88) | (np.abs(yy) > 0.88)
    X_feat = np.stack([
        np.ones(H * W), xx.ravel(), yy.ravel(),
        (xx * xx).ravel(), (xx * yy).ravel(), (yy * yy).ravel()
    ], axis=-1)
    Xb = X_feat[border.ravel()]
    bg_pred = np.zeros((H, W, 3), dtype=np.float32)
    for ch in range(3):
        yb = img_rgb[:, :, ch].ravel()[border.ravel()].astype(np.float64)
        coef, *_ = np.linalg.lstsq(Xb, yb, rcond=None)
        bg_pred[:, :, ch] = (X_feat @ coef).reshape(H, W)

    img_f = img_rgb.astype(np.float32)
    diff = img_f - bg_pred
    r, g, b = img_f[:, :, 0], img_f[:, :, 1], img_f[:, :, 2]

    # Floor shadow is just darkened peach: R > G > B with high R-B ratio and luminance > 115
    is_peach_shadow = (r > g + 12) & (g > b + 12) & (r > 135) & (b > 85) & ((r - b) < 110)

    # Foreground cues:
    # 1. Dark LEGO bricks (Brown / Black): much darker than peach backdrop
    is_dark = (r < 145) & (g < 125) & (b < 115)
    # 2. Bright White eyes: neutral high luminance (R, G, B all > 180 and low chroma R-B < 28)
    is_white_eye = (r > 180) & (g > 180) & (b > 175) & (np.abs(r - b) < 30)
    # 3. Medium Azure collar: cool blue-cyan (B > R + 5 and G > R + 5)
    is_azure = (b > r + 4) & (g > r + 4)
    # 4. Bright Light Orange tag: saturated yellow-orange (R > 190, G > 130, B < 95)
    is_tag = (r > 185) & (g > 125) & (b < 95) & ((r - b) > 105)
    # 5. Brown highlights (snout/brow specular): clearly darker/redder than backdrop and not peach shadow
    is_brown_hi = (np.linalg.norm(diff, axis=-1) > 48.0) & (~is_peach_shadow)

    fg = is_dark | is_white_eye | is_azure | is_tag | is_brown_hi
    fg = binary_opening(fg, iterations=1)
    fg = binary_closing(fg, iterations=2)
    lbl, n = label(fg)
    if n > 0:
        counts = np.bincount(lbl.ravel())
        counts[0] = 0
        fg = lbl == counts.argmax()

    # Crisp rule + Lab quantization for the 5 Scooby-Doo LDraw colors
    color_map = np.full((H, W), -1, dtype=np.int32)
    # Default foreground is Reddish Brown (70)
    color_map[fg] = 70
    # Bright Light Orange tag (191)
    color_map[fg & (r > 165) & (g > 110) & (b < 90) & ((r - b) > 95)] = 191
    # Medium Azure collar (322): cool cyan where B > R and G > R
    color_map[fg & (b > r + 2) & (g > r + 2)] = 322
    # White eyes (15): bright neutral
    color_map[fg & (r > 160) & (g > 160) & (b > 155) & (np.abs(r - b) < 32)] = 15
    # Black (0): dark neutral (low R-B chroma, unlike warm Reddish Brown which has R >> B)
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    color_map[fg & (lum < 82) & ((r - b) < 16)] = 0

    return fg, color_map


def make_orbit_camera(
    azimuth_deg: float,
    elevation_deg: float,
    distance_ldu: float,
    target_ldu: Tuple[float, float, float],
    fov_y_deg: float,
    width: int,
    height: int,
) -> Camera:
    """
    azimuth_deg > 0 places camera on Scooby's LEFT (+X) looking toward -Z/+Z.
    In LDraw: Scooby faces -Z, left is +X, up is -Y.
    So front-left 3/4 view is eye at (+X, -Y, -Z)!
    """
    az = math.radians(azimuth_deg)
    el = math.radians(elevation_deg)
    t = np.array(target_ldu, dtype=np.float64)
    dx = math.sin(az) * math.cos(el)
    dy = -math.sin(el)
    dz = -math.cos(az) * math.cos(el)
    eye = t + distance_ldu * np.array([dx, dy, dz])
    return Camera(eye=eye, target=t, fov_y_deg=fov_y_deg, width=width, height=height)


def build_target_sdf(
    img_path: str,
    grid_ldu_bounds: Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]] = (
        (-48.0, 48.0),   # X: 4.8 studs wide (±2.4 studs)
        (-184.0, 4.0),   # Y: floor Y=0 up to -184 LDU (23 plates tall)
        (-64.0, 68.0),   # Z: nose (-64) to tail (+68)
    ),
    azimuth_deg: float = 42.0,
    elevation_deg: float = 13.0,
    fov_y_deg: float = 28.0,
    target_height_ldu: float = 168.0,
) -> dict:
    """
    Carve a 4-LDU symmetric visual-hull occupancy + surface color volume + Euclidean SDF.
    Automatically calibrates camera distance & target Y so the silhouette spans
    [Y = -target_height_ldu, Y = 0] cleanly.
    """
    img_rgb = np.array(Image.open(img_path).convert("RGB"))
    H, W, _ = img_rgb.shape
    fg, color_map = segment_and_quantize(img_rgb)

    # Measure silhouette vertical span in pixels to calibrate camera distance
    ys, xs = np.where(fg)
    v_top, v_bot = float(ys.min()), float(ys.max())
    u_mid = 0.5 * (xs.min() + xs.max())
    v_mid = 0.5 * (v_top + v_bot)
    sil_h_px = v_bot - v_top

    # Desired model height in LDU (~21 plates = 168 LDU from paws at Y=0 to ear tips at Y=-168)
    f = (0.5 * H) / math.tan(math.radians(fov_y_deg) * 0.5)
    # Approximate distance from vertical projection: sil_h_px ≈ f * (target_height_ldu * cos(el)) / dist
    dist = f * (target_height_ldu * math.cos(math.radians(elevation_deg))) / max(sil_h_px, 1.0)
    # Shift target_y slightly to match vertical center of silhouette in image
    target_y = -0.5 * target_height_ldu + (v_mid - 0.5 * H) * (dist / f)
    # Center Z slightly forward since head/snout extends forward
    target_z = 0.0

    cam = make_orbit_camera(azimuth_deg, elevation_deg, dist, (0.0, target_y, target_z), fov_y_deg, W, H)

    # Build 4-LDU voxel grid centers
    (x0, x1), (y0, y1), (z0, z1) = grid_ldu_bounds
    nx = int(round((x1 - x0) / CELL_LDU))
    ny = int(round((y1 - y0) / CELL_LDU))
    nz = int(round((z1 - z0) / CELL_LDU))

    xs_g = x0 + (np.arange(nx) + 0.5) * CELL_LDU
    ys_g = y0 + (np.arange(ny) + 0.5) * CELL_LDU
    zs_g = z0 + (np.arange(nz) + 0.5) * CELL_LDU
    XX, YY, ZZ = np.meshgrid(xs_g, ys_g, zs_g, indexing="ij")
    pts = np.stack([XX, YY, ZZ], axis=-1).reshape(-1, 3)

    # Project both (x, y, z) AND its bilateral mirror (-x, y, z)
    u1, v1, d1 = cam.project(pts)
    pts_mir = pts.copy()
    pts_mir[:, 0] = -pts_mir[:, 0]
    u2, v2, d2 = cam.project(pts_mir)

    def _sample_fg(u: np.ndarray, v: np.ndarray) -> np.ndarray:
        ui = np.round(u).astype(np.int32)
        vi = np.round(v).astype(np.int32)
        inb = (ui >= 0) & (ui < W) & (vi >= 0) & (vi < H)
        out = np.zeros(len(u), dtype=bool)
        out[inb] = fg[vi[inb], ui[inb]]
        return out

    # Floor constraint: nothing below Y = 0
    above_floor = pts[:, 1] <= 0.0
    occ_flat = _sample_fg(u1, v1) & _sample_fg(u2, v2) & above_floor
    occ = occ_flat.reshape(nx, ny, nz)

    # Keep largest connected component
    lbl, n = label(occ)
    if n > 0:
        counts = np.bincount(lbl.ravel())
        counts[0] = 0
        occ = lbl == counts.argmax()

    # Exact 3D Euclidean SDF (in 4-LDU cells: < 0 inside, > 0 outside)
    pad = np.pad(occ, 2, mode="constant", constant_values=False)
    sdf = (distance_transform_edt(~pad) - distance_transform_edt(pad))[2:-2, 2:-2, 2:-2].astype(np.float32)

    # Unit outward surface normals from SDF gradient
    gx, gy, gz = np.gradient(sdf)
    grad = np.stack([gx, gy, gz], axis=-1)
    gn = np.linalg.norm(grad, axis=-1, keepdims=True)
    normals = np.where(gn > 1e-6, grad / np.maximum(gn, 1e-6), 0.0).astype(np.float32)

    # Paint visible surface voxels using Z-buffer along camera rays (and mirror color to -X)
    voxel_color = np.full((nx, ny, nz), -1, dtype=np.int32)
    occ_idx = np.argwhere(occ)
    occ_pts = np.stack([xs_g[occ_idx[:, 0]], ys_g[occ_idx[:, 1]], zs_g[occ_idx[:, 2]]], axis=-1)
    uo, vo, do = cam.project(occ_pts)
    ui = np.round(uo).astype(np.int32)
    vi = np.round(vo).astype(np.int32)

    # Sort front-to-back by depth so frontmost voxel claims each pixel
    order = np.argsort(do)
    zbuf = np.full((H, W), 1e9, dtype=np.float64)
    # Allow a 1-voxel front shell (~8 LDU depth tolerance) to receive pixel color
    for idx_i in order:
        px, py, dep = ui[idx_i], vi[idx_i], do[idx_i]
        if 0 <= px < W and 0 <= py < H:
            if dep < zbuf[py, px]:
                zbuf[py, px] = dep
    for idx_i in order:
        px, py, dep = ui[idx_i], vi[idx_i], do[idx_i]
        if 0 <= px < W and 0 <= py < H and dep <= zbuf[py, px] + 8.0:
            cid = color_map[py, px]
            if cid >= 0:
                ix, iy, iz = occ_idx[idx_i]
                voxel_color[ix, iy, iz] = cid
                # Mirror color symmetrically across X = 0
                mx = nx - 1 - ix
                if occ[mx, iy, iz] and voxel_color[mx, iy, iz] < 0:
                    voxel_color[mx, iy, iz] = cid

    # Fill any remaining uncolored interior/back voxels with dominant color (70 Reddish Brown)
    voxel_color[occ & (voxel_color < 0)] = 70

    # Compute 2D reprojection silhouette IoU for verification
    proj_mask = np.zeros((H, W), dtype=bool)
    valid = (ui >= 0) & (ui < W) & (vi >= 0) & (vi < H)
    proj_mask[vi[valid], ui[valid]] = True
    # Dilate by 1px since discrete voxel centers have tiny gaps
    proj_mask = binary_closing(proj_mask, iterations=2)
    inter = (proj_mask & fg).sum()
    union = (proj_mask | fg).sum()
    iou = float(inter) / max(float(union), 1.0)

    return {
        "img_rgb": img_rgb,
        "fg_mask": fg,
        "color_map": color_map,
        "cam": cam,
        "origin_ldu": np.array([x0, y0, z0], dtype=np.float32),
        "cell_ldu": CELL_LDU,
        "occ": occ,
        "sdf": sdf,
        "normals": normals,
        "voxel_color": voxel_color,
        "reproj_iou": iou,
    }


def save_debug_visualization(res: dict, out_path: str) -> None:
    img = res["img_rgb"]
    H, W, _ = img.shape
    cmap = res["color_map"]
    vis_q = np.full_like(img, 245)
    for cid, rgb in SCOOBY_PALETTE_RGB.items():
        vis_q[cmap == cid] = rgb

    # Render colored 4-LDU voxel hull from the calibrated camera
    occ = res["occ"]
    vcol = res["voxel_color"]
    origin = res["origin_ldu"]
    cell = res["cell_ldu"]
    cam: Camera = res["cam"]
    idx = np.argwhere(occ)
    pts = origin[None, :] + (idx + 0.5) * cell
    u, v, d = cam.project(pts)
    ui = np.round(u).astype(np.int32)
    vi = np.round(v).astype(np.int32)

    vis_3d = np.full_like(img, (245, 199, 148))
    # Paint back-to-front with 3x3 splat so voxels look solid
    order = np.argsort(-d)
    for k in order:
        px, py = ui[k], vi[k]
        if 1 <= px < W - 1 and 1 <= py < H - 1:
            cid = int(vcol[idx[k, 0], idx[k, 1], idx[k, 2]])
            rgb = SCOOBY_PALETTE_RGB.get(cid, (102, 58, 38))
            # Simple directional shading using SDF normal
            n = res["normals"][idx[k, 0], idx[k, 1], idx[k, 2]]
            shade = 0.65 + 0.35 * max(0.0, float(np.dot(n, np.array([0.4, -0.8, -0.45]))))
            c = tuple(int(min(255, ch * shade)) for ch in rgb)
            vis_3d[py - 2:py + 3, px - 2:px + 3] = c

    # Side-by-side 3-panel strip
    strip = np.concatenate([img, vis_q, vis_3d], axis=1)
    # Resize to a clean width for viewing
    scale = 1200.0 / strip.shape[1]
    strip_sm = cv2.resize(strip, (1200, int(strip.shape[0] * scale)), interpolation=cv2.INTER_AREA)
    Image.fromarray(strip_sm).save(out_path)


if __name__ == "__main__":
    img_path = "/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-f73b3c87-c180-4e36-b4d7-64a98eae1fae.png"
    res = build_target_sdf(img_path)
    occ = res["occ"]
    vcol = res["voxel_color"]
    print(f"Grid shape: {occ.shape} (4 LDU cells), occupied voxels: {int(occ.sum())}")
    print(f"Reprojection silhouette IoU: {res['reproj_iou']:.3f}")
    for cid in SCOOBY_PALETTE_RGB:
        print(f"  color={cid:3d}: {int((vcol == cid).sum()):5d} voxels")
    out_dbg = "/Users/mac/.t3/userdata/providers/antigravity/d4794bb2c85f00c05e8ac4515e106ad040755036d937955d643fcc47453f6a98/antigravity-acp/brain/9aafc52d-b25f-4ed4-bf8a-bf1feecbe7a6/scratch/target_sdf_debug.png"
    save_debug_visualization(res, out_dbg)
    print("Saved:", out_dbg)
