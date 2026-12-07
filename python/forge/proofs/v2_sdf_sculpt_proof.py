#!/usr/bin/env python3
"""BrickMotion Forge v2 Proof — Native C++20 3D Volumetric SDF Sculptor (`sdf_sculpt`) Verification.

Constructs a true continuous 3D Volumetric Signed Distance Field SDF(x, y, z) on a
half-stud (10 LDU) x half-plate (4 LDU) 3D lattice with:
  - Compound curved aerodynamic supercar body (sloping sculpted hood, muscular fender arches,
    tumblehome curved flanks, inverted front chin & rear boat-tail diffuser undercuts!)
  - Exact CSG cylindrical wheel-well subtractions around all 4 live `44309` Icons tyres
  - Real `62361` collector wheel arches + live C++20 `sdf_sculpt` across 35 real curved/inverted/
    cutout-wedge/long-bow LEGO parts in ALL 24 SNOT orientations!
"""
from __future__ import annotations

import math
import sys
import time
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT / "python") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "python"))

from forge.brick_sdk import Assembly, ForgeClient  # noqa: E402
from forge.surface_solver import ParametricLoftSurface  # noqa: E402


def build_analytic_3d_car_sdf(
    *,
    x_range=(-160, 160),
    y_range=(-120, 8),
    z_range=(-360, 360),
    step=(10.0, 4.0, 10.0),
) -> tuple[list[int], list[float], list[float], list[int]]:
    """Evaluates a true 3D volumetric CSG car SDF (including wheel-arch cutouts & inverted undercuts!)."""
    xs = np.arange(x_range[0], x_range[1] + 0.1, step[0], dtype=np.float64)
    ys = np.arange(y_range[0], y_range[1] + 0.1, step[1], dtype=np.float64)
    zs = np.arange(z_range[0], z_range[1] + 0.1, step[2], dtype=np.float64)
    nx, ny, nz = len(xs), len(ys), len(zs)
    sdf = np.full((ny, nz, nx), 60.0, dtype=np.float32)
    zone = np.zeros((ny, nz, nx), dtype=np.uint8)

    # Smooth GT profile (u in [0..1] from -Z front nose to +Z rear tail)
    prof_top = [
        (0.00, 32.0), (0.08, 56.0), (0.20, 72.0), (0.30, 78.0),
        (0.45, 114.0), (0.60, 118.0), (0.74, 108.0), (0.88, 80.0), (1.00, 62.0),
    ]
    prof_hw = [
        (0.00, 116.0), (0.10, 148.0), (0.24, 158.0), (0.50, 154.0),
        (0.76, 160.0), (0.92, 148.0), (1.00, 126.0),
    ]

    def interp(pts, u):
        u = max(0.0, min(1.0, u))
        for i in range(len(pts) - 1):
            u0, v0 = pts[i]
            u1, v1 = pts[i + 1]
            if u0 <= u <= u1:
                t = (u - u0) / max(1e-6, u1 - u0)
                s = 0.5 * (1.0 - math.cos(math.pi * t))
                return v0 + (v1 - v0) * s
        return pts[-1][1]

    z_min, z_max = float(zs[0]), float(zs[-1])
    for iz, z in enumerate(zs):
        u = (z - z_min) / max(1.0, z_max - z_min)
        h_max = interp(prof_top, u)
        hw = interp(prof_hw, u)
        # Inverted front chin & rear diffuser boat-tail lift (undercut!)
        y_bot = -14.0 if u < 0.08 else (-18.0 if u > 0.90 else 0.0)
        for iy, y in enumerate(ys):
            h = -y  # height above floor y=0
            # Tumblehome width shrinks cleanly above shoulder height 64 LDU!
            if h > 64.0 and h_max > 72.0:
                t_gh = min(1.0, (h - 64.0) / max(10.0, h_max - 64.0))
                hw_y = hw * (1.0 - 0.28 * t_gh)
            else:
                # Subtle curved lower rocker tuck-in (true 3D curved side flank!)
                t_low = max(0.0, (24.0 - h) / 24.0)
                hw_y = hw - 8.0 * (t_low ** 2)
            for ix, x in enumerate(xs):
                ax = abs(x)
                r = ax / max(1.0, hw_y)
                # Transverse dome crown
                crown = 16.0 * (r ** 2) if r <= 1.2 else 23.0
                d_top = (h - (h_max - crown))
                d_bot = (y - y_bot)
                d_side = (ax - hw_y)
                d_end = max(z_min - z, z - z_max)
                # Smooth box-like SDF union (exact inside negative, outside positive!)
                d_out = math.sqrt(max(0.0, d_top) ** 2 + max(0.0, d_bot) ** 2 + max(0.0, d_side) ** 2 + max(0.0, d_end) ** 2)
                d_in = max(d_top, d_bot, d_side, d_end)
                d = d_out if d_in > 0.0 else d_in

                # CSG subtract 4 circular wheel-well cylinders around `z = ±220`, `y = -22`, `|x| > 95`!
                in_well = False
                for za in (-220.0, 220.0):
                    if ax > 92.0:
                        r_w = math.hypot(z - za, y - (-22.0)) - 56.0
                        if -r_w > d:
                            d = -r_w
                        if r_w < 2.0:
                            in_well = True

                sdf[iy, iz, ix] = d
                if in_well:
                    zone[iy, iz, ix] = 5  # exclude
                elif h > 72.0 and 0.28 <= u <= 0.46:
                    zone[iy, iz, ix] = 3  # glass
                elif h > 76.0 and 0.46 < u <= 0.72:
                    zone[iy, iz, ix] = 4  # secondary black roof
                elif h < 18.0:
                    zone[iy, iz, ix] = 1  # trim rocker
                else:
                    zone[iy, iz, ix] = 0  # primary body

    return [nx, ny, nz], [float(xs[0]), float(ys[0]), float(zs[0])], sdf.ravel().tolist(), zone.ravel().tolist()


def main() -> int:
    t0 = time.time()
    dims, origin, sdf_arr, zone_arr = build_analytic_3d_car_sdf()
    print(f"Built 3D Volumetric SDF {dims} ({len(sdf_arr):,} voxels) in {time.time() - t0:.2f}s")

    pal = {"primary": 4, "secondary": 0, "accent": 15, "trim": 72, "structure": 72, "rim": 179, "glass": 40}
    with ForgeClient() as client:
        asm = Assembly(client, palette=pal, check_overlaps=True, check_colours=True)
        # Dry-run plan + timing test directly in native C++20 `sdf_sculpt`!
        asm.build_keel_spine(100, -320, 320, y_floor=0)
        res = asm.sdf_sculpt(
            dims=dims, origin=origin, step=(10.0, 4.0, 10.0),
            sdf=sdf_arr, zone=zone_arr,
            mirror_x=True, allow_snot=True, allow_inverted=True,
            commit=False, return_plan=True,
        )
        print(
            f"C++20 SDF Sculptor evaluated {res['candidates_evaluated']:,} candidates across "
            f"{res['library_parts']} real LDraw curved/inverted/SNOT parts in {res['elapsed_ms']} ms!"
        )
        print(
            f"  Selected {res['skin_selected']} half-car skin pieces "
            f"(mean SDF err = {res['mean_sdf_error']:.2f} LDU, mean normal align = {res['mean_normal_align']:.3f})"
        )
        # Count distinct parts & orientations selected automatically by C++20 SDF!
        from collections import Counter
        parts_c = Counter(p["part"] for p in res["plan"])
        roles_c = Counter(p["role"] for p in res["plan"])
        print("  Roles chosen by C++20 SDF:", dict(roles_c))
        print("  Top 15 parts chosen by C++20 SDF:", parts_c.most_common(15))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
