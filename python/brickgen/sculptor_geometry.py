"""Aligned mesh regions, multiview measurements, and CAD previews for SculptorAI."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from booklet_mpd.solver.render import rasterize
from moc_architect.catalog import LDRAW_RGB
from moc_architect.target import load_mesh_any

from .part_search import TargetView, target_from_mesh
from .sculptor_patch import PatchView


def aligned_mesh(path: Path, coordinates: str, height: float | None) -> np.ndarray:
    """Align a front-facing input mesh (+Y up or LDraw axes, with -Z forward)."""
    triangles = load_mesh_any(path)
    if not len(triangles) or not np.isfinite(triangles).all():
        raise ValueError("The reference mesh needs finite triangles")
    if coordinates == "ldraw" and height is None:
        return triangles
    if coordinates not in ("ldraw", "y-up"):
        raise ValueError("coordinates must be ldraw or y-up")
    triangles = triangles.copy()
    if coordinates == "y-up":
        triangles[:, :, 1] *= -1
        triangles = triangles[:, [0, 2, 1], :]
    lo, hi = triangles.min(axis=(0, 1)), triangles.max(axis=(0, 1))
    if hi[1] - lo[1] <= 0:
        raise ValueError("The reference mesh needs vertical extent")
    scale = height / (hi[1] - lo[1]) if height is not None else 1
    return (triangles - [(lo[0] + hi[0]) / 2, hi[1], (lo[2] + hi[2]) / 2]) * scale


def crop_mesh(triangles: np.ndarray, bounds: np.ndarray) -> np.ndarray:
    """Clip crossing triangles to an axis-aligned region instead of dropping their edges."""
    inside = np.all((triangles >= bounds[0]) & (triangles <= bounds[1]), axis=(1, 2))
    intersects = np.all(triangles.max(axis=1) >= bounds[0], axis=1)
    intersects &= np.all(triangles.min(axis=1) <= bounds[1], axis=1)
    clipped = list(triangles[inside])
    for triangle in triangles[intersects & ~inside]:
        polygon = list(triangle)
        for axis in range(3):
            for boundary, sign in ((bounds[0, axis], 1), (bounds[1, axis], -1)):
                if not polygon:
                    break
                edge = []
                previous = polygon[-1]
                d0 = sign * (previous[axis] - boundary)
                for point in polygon:
                    d1 = sign * (point[axis] - boundary)
                    if (d0 >= 0) != (d1 >= 0):
                        edge.append(previous + (point - previous) * (d0 / (d0 - d1)))
                    if d1 >= 0:
                        edge.append(point)
                    previous, d0 = point, d1
                polygon = edge
        clipped += [[polygon[0], a, b] for a, b in zip(polygon[1:], polygon[2:])]
    output = np.asarray(clipped, dtype=float).reshape(-1, 3, 3)
    return output[np.linalg.norm(np.cross(output[:, 1] - output[:, 0], output[:, 2] - output[:, 0]), axis=1) > 1e-8]


def regional_fit(targets: list[TargetView], assembly: np.ndarray, tolerance: float) -> list[dict]:
    """Measure the completed exterior, including occlusion from adjoining regions."""
    scores = []
    for target in targets:
        depth = PatchView.depths(target, assembly)
        finite = np.isfinite(depth)
        common = target.mask & finite
        error = np.abs(depth[common] - target.depth[common])
        count = int(target.mask.sum())
        scores.append({
            "view": target.name,
            "coverage": float(common.sum() / count),
            "mean_depth_error_ldu": float(error.mean()) if len(error) else None,
            "score": float(np.exp(-error / tolerance).sum() / count),
        })
    return scores


def whole_views(reference: np.ndarray, assembly: np.ndarray, tolerance: float) -> list[dict]:
    combined = np.concatenate((reference, assembly))
    cell = max(float(np.ptp(combined.reshape(-1, 3), axis=0).max()) / 180, 1)
    scores = []
    for name in ("front", "right", "rear", "top"):
        frame = target_from_mesh(combined, name, cell)
        expected = PatchView.depths(frame, reference)
        produced = PatchView.depths(frame, assembly)
        truth, result = np.isfinite(expected), np.isfinite(produced)
        common = truth & result
        errors = np.abs(expected[common] - produced[common])
        scores.append({
            "view": name, "silhouette_iou": float(common.sum() / (truth | result).sum()),
            "mean_depth_error_ldu": float(errors.mean()) if len(errors) else None,
            "fit": float(np.exp(-errors / tolerance).sum() / (truth | result).sum()),
        })
    return scores


def landmark_depths(reference: np.ndarray, assembly: np.ndarray, landmarks: dict[str, np.ndarray]) -> dict:
    if not landmarks:
        return {}
    frame = target_from_mesh(reference, "front", max(float(np.ptp(reference[:, :, 1])) / 250, 0.5))
    depth = PatchView.depths(frame, assembly)
    h, w = depth.shape
    result = {}
    for name, point in landmarks.items():
        u, v, expected = frame.axes @ point
        col, row = np.rint((np.array([u, v]) - frame.origin) / frame.cell).astype(int)
        observed = depth[row, col] if 0 <= row < h and 0 <= col < w else np.inf
        result[name] = {"reference_depth_ldu": float(expected),
                        "depth_error_ldu": float(abs(observed - expected)) if np.isfinite(observed) else None}
    return result


def _render(tris, colors, eye, pixel_size):
    eye = np.asarray(eye, dtype=float)
    eye /= np.linalg.norm(eye)
    u = np.cross(eye, [0, 1, 0])
    u /= np.linalg.norm(u)
    axes = np.stack((u, np.cross(u, eye), -eye))
    projected = tris @ axes.T
    xy = projected[:, :, :2]
    lo, hi = xy.min(axis=(0, 1)), xy.max(axis=(0, 1))
    scale = (pixel_size - 38) / max(hi - lo)
    projected[:, :, :2] = (xy - (hi + lo) / 2) * scale + pixel_size / 2
    _, owners = rasterize(projected, np.arange(len(projected)), (pixel_size, pixel_size))
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    n = np.where((n @ eye < 0)[:, None], -n, n)
    light = u * -0.42 + axes[1] * -0.6 + eye * 0.65
    shade = 0.45 + 0.55 * np.clip(n @ light, 0, 1)
    palette = np.array([LDRAW_RGB.get(int(color), (218, 171, 125)) for color in colors])
    pixels = np.full((pixel_size, pixel_size, 3), (243, 241, 235), dtype=np.uint8)
    mask = owners >= 0
    pixels[mask] = np.round((palette * shade[:, None])[owners[mask]]).astype(np.uint8)
    return Image.fromarray(pixels)


def preview(path: Path, reference: np.ndarray, assembly: np.ndarray, colors: np.ndarray) -> None:
    panels = [(reference, np.full(len(reference), 19), (0.45, -0.25, -1), "Reference mesh"),
              (assembly, colors, (0, -0.03, -1), "Front"),
              (assembly, colors, (0.65, -0.30, -1), "Three-quarter")]
    size = 320
    sheet = Image.new("RGB", (size * len(panels), size + 30), (243, 241, 235))
    labels = ImageDraw.Draw(sheet)
    for i, (triangles, palette, eye, caption) in enumerate(panels):
        sheet.paste(_render(triangles, palette, eye, size), (i * size, 0))
        labels.text((i * size + 18, size + 4), caption, fill=(53, 46, 41))
    sheet.save(path)
