#!/usr/bin/env python3
"""
Phase 2e: Procedural Balanced SNOT Cluster Generator for `bmshot --aov`.

Eliminates the ~90% upright-brick bias in `dist/data/bricknet` by generating
diverse BrickHeadz/Vehicle-style SNOT assemblies with equal exterior surface area
in all 5 visible stud directions (TOP -Y, FRONT -Z, BACK +Z, LEFT +X, RIGHT -X),
covered with realistic SNOT tiles, curved slopes, cheese slopes, quarter-rounds,
round tiles, flowers, and same-color/multi-color seams.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np

REPO_ROOT = Path("/Users/mac/Projects/BrickMotion-Studio")
BMSHOT = REPO_ROOT / "native/build/render/bmshot"
sys.path.insert(0, str(REPO_ROOT / "python/lego_perception"))
from generate_dataset import STUDIO_BGS, nearest_rot24

# Rich SNOT-relevant LDraw colors (including Scooby/Mystery Machine + general MOC colors)
COLORS = [0, 1, 4, 5, 14, 15, 19, 25, 27, 70, 71, 72, 191, 322, 484]

# Rotation matrices (3x3 row-major) mapping local -Y (stud/top face) to each face normal:
#   UP    (-Y): identity
#   FRONT (-Z): rx(90)   -> (1,0,0, 0,0,-1, 0,1,0)
#   BACK  (+Z): rx(-90)  -> (1,0,0, 0,0,1, 0,-1,0)
#   LEFT  (+X): rz(90)   -> (0,-1,0, 1,0,0, 0,0,1)
#   RIGHT (-X): rz(-90)  -> (0,1,0, -1,0,0, 0,0,1)
def mmul(A, B):
    return tuple(
        A[r*3 + 0]*B[0 + c] + A[r*3 + 1]*B[3 + c] + A[r*3 + 2]*B[6 + c]
        for r in range(3) for c in range(3)
    )

def ry(deg):
    r = math.radians(deg)
    c, s = round(math.cos(r), 6), round(math.sin(r), 6)
    return (c, 0, s, 0, 1, 0, -s, 0, c)

M_UP    = (1, 0, 0,  0, 1, 0,  0, 0, 1)
M_FRONT = (1, 0, 0,  0, 0, -1, 0, 1, 0)
M_BACK  = (1, 0, 0,  0, 0, 1,  0, -1, 0)
M_LEFT  = (0, -1, 0, 1, 0, 0,  0, 0, 1)
M_RIGHT = (0, 1, 0, -1, 0, 0,  0, 0, 1)


def fmt(v: float) -> str:
    return str(int(round(v))) if abs(v - round(v)) < 1e-5 else f"{v:g}"


def line(part: str, color: int, x: float, y: float, z: float, m) -> str:
    return f"1 {color} {fmt(x)} {fmt(y)} {fmt(z)} " + " ".join(fmt(v) for v in m) + f" {part}.dat"


def tile_face_grid(
    rng: random.Random,
    base_mat,
    u_cells: int,
    v_cells: int,
    to_world,
    palette: List[int],
    allow_slopes: bool = True,
) -> List[str]:
    """
    Tile a (u_cells x v_cells) stud-grid face with a rich mix of SNOT tiles, plates,
    quarter-round circles (25269), D-tiles (24246), round tiles (98138), curved slopes
    (11477, 15068), cheese slopes (54200, 85984), and flowers (3742).
    """
    used = np.zeros((u_cells, v_cells), dtype=bool)
    out: List[str] = []

    def pick_col():
        # 70% primary color (teaches same-color SNOT seams!), 30% accent color
        return palette[0] if rng.random() < 0.70 else rng.choice(palette)

    # Optionally place a 2x2 circular quarter-round motif (4x 25269) or 2x2 curved slope (15068)
    if u_cells >= 2 and v_cells >= 2 and rng.random() < 0.55:
        u0 = rng.randint(0, u_cells - 2)
        v0 = rng.randint(0, v_cells - 2)
        used[u0:u0 + 2, v0:v0 + 2] = True
        c = pick_col()
        style = rng.choice(["circle25269", "slope15068", "plate3022", "round15535"])
        if style == "circle25269":
            # 4 quarter-round tiles forming a closed 2x2 circle with '+' seam
            for du, dv, ang in [(0, 0, 90), (1, 0, 0), (1, 1, 270), (0, 1, 180)]:
                wx, wy, wz = to_world(u0 + du + 0.5, v0 + dv + 0.5, 0.0)
                out.append(line("25269", c, wx, wy, wz, mmul(base_mat, ry(ang))))
        elif style == "slope15068" and allow_slopes:
            ang = rng.choice([0, 90, 180, 270])
            # 15068 local Y in [-16, 0] -> shift outward by 8 LDU so bottom sits flush on face
            wx, wy, wz = to_world(u0 + 1.0, v0 + 1.0, 8.0)
            out.append(line("15068", c, wx, wy, wz, mmul(base_mat, ry(ang))))
        elif style == "round15535":
            wx, wy, wz = to_world(u0 + 1.0, v0 + 1.0, 0.0)
            out.append(line("15535", c, wx, wy, wz, base_mat))
            if rng.random() < 0.6:
                wx2, wy2, wz2 = to_world(u0 + 1.0, v0 + 1.0, 8.0)
                out.append(line("24866", rng.choice(palette), wx2, wy2, wz2, base_mat))
        else:
            wx, wy, wz = to_world(u0 + 1.0, v0 + 1.0, 0.0)
            out.append(line("3022", c, wx, wy, wz, base_mat))

    # Fill remaining cells with 1x2, 2x1, and 1x1 SNOT parts
    for u in range(u_cells):
        for v in range(v_cells):
            if used[u, v]:
                continue
            c = pick_col()
            # Try 1x2 horizontal
            if u + 1 < u_cells and not used[u + 1, v] and rng.random() < 0.50:
                used[u:u + 2, v] = True
                kind = rng.choice(["3069b", "3023b", "11477", "85984", "15573"])
                if kind == "11477" and allow_slopes:
                    wx, wy, wz = to_world(u + 1.0, v + 0.5, 8.0)
                    out.append(line("11477", c, wx, wy, wz, mmul(base_mat, ry(rng.choice([90, 270])))))
                elif kind == "85984" and allow_slopes:
                    wx, wy, wz = to_world(u + 1.0, v + 0.5, 8.0)
                    out.append(line("85984", c, wx, wy, wz, mmul(base_mat, ry(rng.choice([0, 180])))))
                else:
                    wx, wy, wz = to_world(u + 1.0, v + 0.5, 0.0)
                    out.append(line(kind if kind not in ("11477", "85984") else "3069b", c, wx, wy, wz, base_mat))
                continue
            # Try 1x2 vertical
            if v + 1 < v_cells and not used[u, v + 1] and rng.random() < 0.50:
                used[u, v:v + 2] = True
                kind = rng.choice(["3069b", "3023b", "11477"])
                if kind == "11477" and allow_slopes:
                    wx, wy, wz = to_world(u + 0.5, v + 1.0, 8.0)
                    out.append(line("11477", c, wx, wy, wz, mmul(base_mat, ry(rng.choice([0, 180])))))
                else:
                    wx, wy, wz = to_world(u + 0.5, v + 1.0, 0.0)
                    out.append(line(kind if kind != "11477" else "3069b", c, wx, wy, wz, mmul(base_mat, ry(90))))
                continue
            # Single 1x1 part
            used[u, v] = True
            kind = rng.choice(["3070b", "3024", "98138", "24246", "25269", "54200", "3742"])
            ang = rng.choice([0, 90, 180, 270])
            if kind == "54200" and allow_slopes:
                wx, wy, wz = to_world(u + 0.5, v + 0.5, 8.0)
                out.append(line("54200", c, wx, wy, wz, mmul(base_mat, ry(ang))))
            elif kind == "3742":
                wx, wy, wz = to_world(u + 0.5, v + 0.5, 4.0)
                out.append(line("3742", c, wx, wy, wz, base_mat))
            else:
                wx, wy, wz = to_world(u + 0.5, v + 0.5, 0.0)
                out.append(line(kind if kind != "54200" else "3070b", c, wx, wy, wz, mmul(base_mat, ry(ang))))
    return out


def generate_snot_ldr(seed: int, out_ldr: Path) -> None:
    """Create a realistic BrickHeadz/Vehicle-proportioned multi-orientation SNOT cluster."""
    rng = random.Random(seed)
    # Random compact SNOT core size in studs: W in [3..5], H in [3..5], D in [3..5]
    W = rng.randint(3, 5)
    H = rng.randint(3, 5)
    D = rng.randint(3, 5)
    palette = rng.sample(COLORS, k=rng.randint(2, 4))

    lines = [f"0 FILE {out_ldr.name}", f"0 Procedural SNOT cluster seed={seed}", ""]

    # Inner solid core box (in studs: X in [0..W], Y in [-H*20..0], Z in [0..D])
    # Fill core with 2x2 / 1x2 upright bricks so there are never hollow gaps between SNOT faces
    core_c = palette[0]
    y_top = -H * 20
    # Use 20 LDU vertical layers (2.5 plates = standard SNOT brick height)
    for ix in range(W):
        for iz in range(D):
            for iy in range(H):
                # 1x1x1.67 SNOT core filler (32952 or stacked plates)
                lines.append(line("3005", core_c, ix * 20 + 10, -(iy + 1) * 20, iz * 20 + 10, M_UP))

    # 1. TOP face (studs UP, -Y): u=X [0..W], v=Z [0..D]
    lines += tile_face_grid(
        rng, M_UP, W, D,
        lambda u, v, h: (u * 20.0, y_top - 8.0 - h, v * 20.0),
        palette,
    )
    # 2. FRONT face (studs -Z): u=X [0..W], v=Y [0..H]
    lines += tile_face_grid(
        rng, M_FRONT, W, H,
        lambda u, v, h: (u * 20.0, -v * 20.0, -8.0 - h),
        palette,
    )
    # 3. BACK face (studs +Z): u=X [0..W], v=Y [0..H]
    lines += tile_face_grid(
        rng, M_BACK, W, H,
        lambda u, v, h: (u * 20.0, -v * 20.0, D * 20.0 + 8.0 + h),
        palette,
    )
    # 4. LEFT face (studs +X): u=Z [0..D], v=Y [0..H]
    lines += tile_face_grid(
        rng, M_LEFT, D, H,
        lambda u, v, h: (W * 20.0 + 8.0 + h, -v * 20.0, u * 20.0),
        palette,
    )
    # 5. RIGHT face (studs -X): u=Z [0..D], v=Y [0..H]
    lines += tile_face_grid(
        rng, M_RIGHT, D, H,
        lambda u, v, h: (-8.0 - h, -v * 20.0, u * 20.0),
        palette,
    )

    out_ldr.parent.mkdir(parents=True, exist_ok=True)
    out_ldr.write_text("\n".join(lines) + "\n")


def render_task(task: dict) -> Optional[dict]:
    ldr_path = Path(task["ldr_path"])
    sample_dir = Path(task["sample_dir"])
    sample_dir.mkdir(parents=True, exist_ok=True)
    rgb_path = sample_dir / "rgb.png"
    bg = task["bg"]

    cmd = [
        str(BMSHOT), str(ldr_path),
        "--out", str(rgb_path),
        "--aov", str(sample_dir),
        "--size", task["size"],
        "--azimuth", f"{task['azimuth']:.4f}",
        "--elevation", f"{task['elevation']:.4f}",
        "--fov", f"{task['fov']:.1f}",
        "--background", f"{bg[0]},{bg[1]},{bg[2]}",
        "--studio",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    meta_path = sample_dir / "meta.json"
    if res.returncode != 0 or not rgb_path.exists() or not meta_path.exists():
        return None

    meta = json.loads(meta_path.read_text())
    pieces = meta.get("pieces", [])
    if not pieces:
        return None
    for pc in pieces:
        ridx, rerr = nearest_rot24(pc["rot"])
        pc["rot24"] = ridx
        pc["rot24_err"] = round(rerr, 5)
        pc["pos_4ldu"] = [int(round(v / 4.0)) for v in pc["pos"]]
    meta_path.write_text(json.dumps(meta))
    return {"sample_dir": str(sample_dir), "model": ldr_path.name, "num_pieces": len(pieces)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=str(REPO_ROOT / "data/lego_snot_clusters"))
    ap.add_argument("--num-clusters", type=int, default=250)
    ap.add_argument("--views-per-cluster", type=int, default=4)
    ap.add_argument("--size", default="512x384")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seed", type=int, default=777)
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    ldr_dir = out_dir / "_ldrs"
    ldr_dir.mkdir(parents=True, exist_ok=True)

    rng = random.Random(args.seed)
    tasks = []
    for ci in range(args.num_clusters):
        ldr_path = ldr_dir / f"snot_{ci:04d}.ldr"
        generate_snot_ldr(args.seed + ci * 31, ldr_path)
        for vi in range(args.views_per_cluster):
            az = (2.0 * math.pi * vi / max(1, args.views_per_cluster)) + rng.uniform(-0.4, 0.4)
            el = rng.uniform(0.14, 0.48)
            fov = rng.uniform(26.0, 35.0)
            bg = rng.choice(STUDIO_BGS)
            tasks.append({
                "ldr_path": str(ldr_path),
                "sample_dir": str(out_dir / f"snot_{ci:04d}_v{vi:02d}"),
                "azimuth": az,
                "elevation": el,
                "fov": fov,
                "bg": bg,
                "size": args.size,
            })

    t0 = time.time()
    ok = []
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        for f in as_completed([ex.submit(render_task, t) for t in tasks]):
            rec = f.result()
            if rec is not None:
                ok.append(rec)

    ok.sort(key=lambda r: r["sample_dir"])
    manifest = out_dir / "dataset_manifest.jsonl"
    with open(manifest, "w") as mf:
        for r in ok:
            mf.write(json.dumps(r) + "\n")

    dt = time.time() - t0
    print(f"Generated {len(ok)}/{len(tasks)} balanced SNOT AOV samples in {dt:.1f}s ({len(ok)/max(dt,1e-3):.1f} samples/sec)")
    print(f"Manifest: {manifest}")


if __name__ == "__main__":
    main()
