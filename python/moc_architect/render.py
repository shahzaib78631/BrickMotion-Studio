"""Photorealistic Multi-View Apple Metal `bmshot` Studio Sheet & Comparison Renderer.

Uses explicit LDraw Y-down `--eye` / `--target` studio cameras auto-framed to the model's
exact bounding box so Front 3/4, Rear 3/4, Side Profile, Front Elevation, Rear Elevation,
and Top 3/4 views are always crisply composed for vehicles, starfighters, and buildings alike.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess

import cv2
import numpy as np
from PIL import Image

from brickgen.native import ROOT

BMSHOT = ROOT / "native/build/render/bmshot"
LDRAW_DIR = ROOT / "public/ldraw"

# Unit-scaled camera directions in LDraw Y-down (-Y up, -Z front, +X right)
# Eye = target + radius * dir_vec
STUDIO_VIEW_DIRS: tuple[tuple[str, tuple[float, float, float]], ...] = (
    ("Front 3/4", (1.65, -0.85, -1.80)),
    ("Rear 3/4",  (1.65, -0.90,  1.80)),
    ("Side Profile", (2.55, -0.35, 0.0)),
    ("Front Elevation", (0.0, -0.38, -2.35)),
    ("Rear Elevation", (0.0, -0.42, 2.35)),
    ("Top 3/4", (1.15, -1.95, -1.35)),
)


def _model_bounds_from_ldr(model_path: Path) -> tuple[np.ndarray, float]:
    """Quickly compute model center & framing radius from LDraw part translations."""
    pts = []
    for line in model_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if s.startswith("1 "):
            toks = s.split()
            if len(toks) >= 5:
                try:
                    pts.append([float(toks[2]), float(toks[3]), float(toks[4])])
                except ValueError:
                    pass
    if not pts:
        return np.array([0.0, -40.0, 0.0]), 220.0
    arr = np.asarray(pts, dtype=np.float64)
    lo = arr.min(axis=0) - 20.0
    hi = arr.max(axis=0) + 20.0
    center = 0.5 * (lo + hi)
    # Slight upward center bias for grounded subjects
    center[1] = min(center[1], -24.0)
    span = hi - lo
    radius = max(float(np.linalg.norm(span)) * 0.52, 160.0)
    return center, radius


def render_single_view(
    model_path: Path,
    out_png: Path,
    *,
    view_dir: tuple[float, float, float] = (1.65, -0.85, -1.80),
    width: int = 560,
    height: int = 380,
    detail: int = 0,
    azimuth: float | None = None,
    elevation: float | None = None,
) -> Path:
    """Render one photorealistic studio shot via Apple Metal `bmshot`."""
    del azimuth, elevation  # kept for backward-compatible signature
    out_png.parent.mkdir(parents=True, exist_ok=True)
    center, radius = _model_bounds_from_ldr(model_path)
    eye = center + radius * np.asarray(view_dir, dtype=np.float64)
    eye_s = f"{eye[0]:.1f},{eye[1]:.1f},{eye[2]:.1f}"
    tgt_s = f"{center[0]:.1f},{center[1]:.1f},{center[2]:.1f}"
    env = {**os.environ, "BM_LDRAW_DIR": os.environ.get("BM_LDRAW_DIR", str(LDRAW_DIR))}
    cmd = [
        str(BMSHOT),
        str(model_path),
        "--out", str(out_png),
        "--size", f"{width}x{height}",
        "--eye", eye_s,
        "--target", tgt_s,
        "--detail", str(detail),
        "--lights-fixed",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, env=env)
    if proc.returncode != 0 or not out_png.exists():
        raise RuntimeError(f"bmshot failed ({proc.returncode}): {proc.stderr.strip()[:300]}")
    return out_png


def render_studio_sheet(
    model_path: Path,
    out_sheet: Path,
    *,
    header: str = "",
    footer: str = "",
    panel_w: int = 500,
    panel_h: int = 340,
    reference_image: Path | None = None,
) -> Path:
    """Render a crisp 3x2 (6-view) Apple Metal studio inspection sheet for human & VLM visual review."""
    tmp_dir = out_sheet.parent / f"_{out_sheet.stem}_views"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    panels: list[np.ndarray] = []
    for idx, (label, vdir) in enumerate(STUDIO_VIEW_DIRS):
        vp = tmp_dir / f"v{idx}.png"
        render_single_view(model_path, vp, view_dir=vdir, width=panel_w, height=panel_h, detail=0)
        im = np.asarray(Image.open(vp).convert("RGB"))
        strip = np.full((26, panel_w, 3), (30, 36, 46), dtype=np.uint8)
        cv2.putText(strip, label, (10, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (235, 240, 248), 1, cv2.LINE_AA)
        panels.append(np.vstack([strip, im]))

    row1 = np.hstack(panels[:3])
    row2 = np.hstack(panels[3:6])
    grid = np.vstack([row1, row2])

    if reference_image is not None and reference_image.exists():
        ref = Image.open(reference_image).convert("RGB")
        ref.thumbnail((panel_w, grid.shape[0] - 26))
        ref_canvas = np.full((grid.shape[0], panel_w, 3), 245, dtype=np.uint8)
        strip = np.full((26, panel_w, 3), (20, 62, 52), dtype=np.uint8)
        cv2.putText(strip, "Input Reference", (10, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (235, 250, 242), 1, cv2.LINE_AA)
        ref_canvas[:26, :] = strip
        ra = np.asarray(ref)
        rh, rw, _ = ra.shape
        oy = 26 + (grid.shape[0] - 26 - rh) // 2
        ox = (panel_w - rw) // 2
        ref_canvas[oy : oy + rh, ox : ox + rw] = ra
        grid = np.hstack([ref_canvas, grid])

    total_w = grid.shape[1]
    parts = []
    if header:
        hbar = np.full((34, total_w, 3), (18, 22, 29), dtype=np.uint8)
        cv2.putText(hbar, header[:150], (14, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (240, 245, 252), 1, cv2.LINE_AA)
        parts.append(hbar)
    parts.append(grid)
    if footer:
        fbar = np.full((28, total_w, 3), (24, 29, 38), dtype=np.uint8)
        cv2.putText(fbar, footer[:165], (14, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.46, (165, 220, 185), 1, cv2.LINE_AA)
        parts.append(fbar)
    out = np.vstack(parts)
    out_sheet.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(out).save(out_sheet)
    return out_sheet


def render_gallery_grid(
    entries: list[tuple[str, str, Path]],
    out_png: Path,
    *,
    cols: int = 4,
    tile_w: int = 520,
    tile_h: int = 360,
    title: str = "BrickArchitect Multi-Subject MOC Gallery",
) -> Path:
    """Compose a publication-grade multi-model comparison gallery from rendered 3/4 views."""
    tiles: list[np.ndarray] = []
    for name, subtitle, img_path in entries:
        im = Image.open(img_path).convert("RGB").resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        arr = np.asarray(im)
        bar = np.full((42, tile_w, 3), (24, 30, 39), dtype=np.uint8)
        cv2.putText(bar, name[:55], (10, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (242, 246, 252), 1, cv2.LINE_AA)
        cv2.putText(bar, subtitle[:75], (10, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (140, 225, 175), 1, cv2.LINE_AA)
        tiles.append(np.vstack([bar, arr]))
    while len(tiles) % cols != 0:
        tiles.append(np.full_like(tiles[0], 242))
    rows = [np.hstack(tiles[i : i + cols]) for i in range(0, len(tiles), cols)]
    grid = np.vstack(rows)
    hbar = np.full((44, grid.shape[1], 3), (15, 19, 26), dtype=np.uint8)
    cv2.putText(hbar, title, (16, 29), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (245, 248, 255), 2, cv2.LINE_AA)
    out = np.vstack(parts if False else [hbar, grid])
    out_png.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(out).save(out_png)
    return out_png
