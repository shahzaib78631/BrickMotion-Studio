"""Deterministic blueprint ingestion: side-view silhouette -> brick station sheet.

Takes a scanned 4-view car blueprint PNG (e.g. the CC-licensed Countach sheet
from getoutlines.com) and extracts the side-view top profile, ground line,
wheel positions and key stations (nose, windshield base, roof peak, deck,
tail) with pure NumPy/scipy. No neural anything.

The extraction is a *visual calibration* for the body sculpting; the real
millimetre dimensions in `CarDesign` remain the ground truth for the grid.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

from .design import CarDesign


@dataclass
class SideSilhouette:
    """Normalized side-view measurements (0..1 in x across the car, 0..1 in y above ground)."""

    src: str = ""
    width_px: int = 0
    height_px: int = 0
    x0_px: int = 0
    x1_px: int = 0
    ground_y_px: int = 0
    car_h_px: int = 0
    top_norm: np.ndarray = field(default_factory=lambda: np.zeros(0))  # per-column normalized top edge
    wheels: list[dict] = field(default_factory=list)  # {x_norm, y_norm, r_norm} each

    # Key stations (normalized x, and normalized height above ground)
    nose_x: float = 0.0
    tail_x: float = 1.0
    roof_peak_x: float = 0.5
    roof_peak_y: float = 1.0
    windshield_base_x: float = 0.6  # A-pillar / cowl
    deck_x: float = 0.4  # rear-deck start behind cabin
    nose_y: float = 0.3  # hood height at the nose tip

    def stations_dict(self) -> dict:
        return {
            "src": self.src,
            "nose_x": round(self.nose_x, 4),
            "tail_x": round(self.tail_x, 4),
            "roof_peak_x": round(self.roof_peak_x, 4),
            "roof_peak_y": round(self.roof_peak_y, 4),
            "windshield_base_x": round(self.windshield_base_x, 4),
            "deck_x": round(self.deck_x, 4),
            "nose_y": round(self.nose_y, 4),
            "wheels": self.wheels,
        }


def load_gray(path: str | Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("L"))


def _smoothed_top_profile(dark: np.ndarray, k: int = 7) -> np.ndarray:
    """Per-column topmost dark pixel (smoothed with a median) or -1 where empty."""
    n = dark.shape[1]
    top = np.full(n, -1, dtype=np.int32)
    for c in range(n):
        ys = np.flatnonzero(dark[:, c])
        if len(ys) >= 2:
            top[c] = int(ys.min())
    if (top < 0).all():
        raise ValueError("No dark pixels found in band")
    valid = top >= 0
    top_f = np.where(valid, top, np.median(top[valid]))
    return ndimage.median_filter(top_f.astype(np.float32), size=k).astype(np.int32)


def _detect_wheels(dark: np.ndarray, min_area: int = 60, max_area: int = 4000) -> list[dict]:
    """Find round components (wheels) in the lower half of the band."""
    lab, n = ndimage.label(dark)
    out: list[dict] = []
    for i in range(1, n + 1):
        ys, xs = np.nonzero(lab == i)
        if len(xs) < min_area or len(xs) > max_area:
            continue
        w = xs.max() - xs.min() + 1
        h = ys.max() - ys.min() + 1
        if w < 5 or h < 5:
            continue
        if not (0.55 <= w / max(h, 1) <= 1.9):
            continue
        cy = float(ys.mean())
        if cy < dark.shape[0] * 0.45:  # wheels live low in the side view
            continue
        out.append((float(xs.mean()), cy, 0.5 * float(w + h) / 2.0))
    out.sort(key=lambda t: t[0])
    return out


def extract_side_silhouette(
    img: np.ndarray,
    band_rows: tuple[int, int] | None = None,
    src: str = "",
    wheel_detect: bool = True,
) -> SideSilhouette:
    """Extract the normalized side-view profile from a 4-view blueprint sheet.

    Args:
        img: 2D grayscale uint8 array.
        band_rows: (row_start, row_end) of the side-view band. If None, the
            middle third of the sheet is used (works for the standard
            top / side / front+rear layout).
    """
    if band_rows is None:
        h = img.shape[0]
        band_rows = (int(h * 0.52), int(h * 0.76))
    band = img[band_rows[0] : band_rows[1], :]
    dark = band < 128

    # Column occupancy -> car extent (columns with >= 3 dark pixels)
    col_cnt = dark.sum(axis=0)
    cols = np.flatnonzero(col_cnt >= 3)
    if len(cols) < 40:
        raise ValueError("Side-view band too sparse; wrong band_rows?")
    x0, x1 = int(cols.min()), int(cols.max())

    top = _smoothed_top_profile(dark)
    ground_px = int(np.median([top.max()] * 0 + [np.max(np.flatnonzero(dark[:, c])) for c in range(x0, x1 + 1, 8) if dark[:, c].any()]))
    # robust ground: median of bottommost dark pixel per sampled column
    bottoms = [int(np.flatnonzero(dark[:, c]).max()) for c in range(x0, x1 + 1, 8) if dark[:, c].any()]
    ground_px = int(np.median(bottoms)) if bottoms else dark.shape[0] - 1

    # Car height = ground - roof peak top
    band_top = int(top[x0 : x1 + 1].min())
    car_h_px = max(ground_px - band_top, 8)

    # Top profile as normalized (x: 0=nose left, 1=tail right; y: 0=ground, 1=roof peak)
    xs_all = np.arange(x0, x1 + 1, dtype=np.float64)
    top_norm = np.zeros(x1 - x0 + 1, dtype=np.float64)
    for i, c in enumerate(range(x0, x1 + 1)):
        t = top[c]
        top_norm[i] = (ground_px - t) / car_h_px

    sil = SideSilhouette(
        src=src,
        width_px=x1 - x0 + 1,
        height_px=car_h_px,
        x0_px=x0,
        x1_px=x1,
        ground_y_px=ground_px,
        car_h_px=car_h_px,
        top_norm=top_norm,
    )

    # Stations
    sil.nose_x = 0.0
    sil.tail_x = 1.0
    peak_i = int(np.argmax(top_norm))
    sil.roof_peak_x = peak_i / (x1 - x0)
    sil.roof_peak_y = float(top_norm[peak_i])
    sil.nose_y = float(np.median(top_norm[: max(6, len(top_norm) // 12)]))

    # Windshield base = strongest positive rise between nose and roof peak
    front = top_norm[: peak_i + 1]
    grad = np.gradient(front)
    sil.windshield_base_x = float(np.argmax(grad) / (x1 - x0))
    # Rear deck start = strongest negative fall between roof peak and tail
    rear = top_norm[peak_i:]
    grad_r = np.gradient(rear)
    deck_rel = int(np.argmin(grad_r))
    sil.deck_x = float((peak_i + deck_rel) / (x1 - x0))

    if wheel_detect:
        sil.wheels = _detect_wheels(dark)
        n = x1 - x0
        for w in sil.wheels:
            w[0] = (w[0] - x0) / n  # normalize x
            w[1] = (ground_px - w[1]) / car_h_px  # height above ground
            w[2] = w[2] / car_h_px

    return sil


def stations_for_design(sil: SideSilhouette, d: CarDesign) -> dict:
    """Map normalized stations onto the brick design sheet (studs/plates)."""

    def z_studs(x_norm: float) -> float:
        return round(d.z_front - x_norm * d.length_studs, 2)

    def y_plates(y_norm: float) -> float:
        return round(y_norm / max(sil.roof_peak_y, 1e-3) * d.height_plates, 2)

    out = {
        "car": d.name,
        "nose_z": z_studs(sil.nose_x),
        "tail_z": z_studs(sil.tail_x),
        "roof_peak_z": z_studs(sil.roof_peak_x),
        "roof_peak_y": y_plates(sil.roof_peak_y),
        "nose_y": y_plates(sil.nose_y),
        "windshield_base_z": z_studs(sil.windshield_base_x),
        "deck_z": z_studs(sil.deck_x),
        "wheel_centers": [
            {"z": z_studs(w[0]), "y_above_ground": round(w[1] / max(sil.roof_peak_y, 1e-3) * d.height_plates, 2), "r_plates": round(w[2] / max(sil.roof_peak_y, 1e-3) * d.height_plates, 2)}
            for w in sil.wheels
        ],
    }
    return out


def extract_blueprint_stations(
    png_path: str | Path,
    design: CarDesign,
    band_rows: tuple[int, int] | None = None,
    out_json: str | Path | None = None,
) -> dict:
    """Full convenience: PNG -> stations JSON (and optionally write it)."""
    img = load_gray(png_path)
    sil = extract_side_silhouette(img, band_rows=band_rows, src=str(png_path))
    stations = stations_for_design(sil, design)
    if out_json is not None:
        p = Path(out_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({**stations, "silhouette": sil.stations_dict()}, indent=2))
    return stations
