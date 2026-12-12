#!/usr/bin/env python3
"""Heuristic triangle descriptors for exploratory affordance learning."""
from __future__ import annotations

import numpy as np

# LDraw uses +Y down. The vertical descriptor therefore uses the negative Y axis for up.
AXES = {
    "up": (1, -1),    # -Y is up in LDraw
    "down": (1, 1),
    "x+": (0, 1),
    "x-": (0, -1),
    "z+": (2, 1),
    "z-": (2, -1),
}


def mesh_volume(tris: np.ndarray) -> float:
    """Absolute signed tetrahedral sum. It estimates volume for closed, oriented meshes."""
    if len(tris) == 0:
        return 0.0
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    return float(abs(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) / 6.0)


def surface_stats(tris: np.ndarray):
    """Per-triangle normals, areas and upward-facing surface heights."""
    if len(tris) == 0:
        return np.zeros((0, 3)), np.zeros(0), np.zeros(0)
    e1 = tris[:, 1] - tris[:, 0]
    e2 = tris[:, 2] - tris[:, 0]
    cr = np.cross(e1, e2)
    area = 0.5 * np.linalg.norm(cr, axis=1)
    ok = area > 1e-6
    if not np.any(ok):
        return np.zeros((0, 3)), np.zeros(0), np.zeros(0)
    n = cr[ok] / np.maximum(np.linalg.norm(cr[ok], axis=1, keepdims=True), 1e-9)
    a = area[ok]
    cen = tris[ok].mean(axis=1)
    return n, a, cen


def _exposed_area(n: np.ndarray, a: np.ndarray, cen: np.ndarray) -> dict:
    """Estimate directional area with a short-range triangle-centroid occlusion heuristic."""
    out = {k: 0.0 for k in AXES}
    if len(n) == 0:
        return out
    keys = list(AXES)
    axis = np.array([AXES[k][0] for k in keys])
    sign = np.array([AXES[k][1] for k in keys], dtype=float)

    # Group triangles by their normal, then look for nearby centroids ahead of each face.
    for j, key in enumerate(keys):
        m = n[:, axis[j]] * sign[j] > 0.8
        if not m.any():
            continue
        sel = np.flatnonzero(m)
        origins = cen[sel]
        dirs = n[sel]
        # Count triangles whose own surface lies ahead of each origin along its normal.
        # Vectorised: for each origin, how many centroids are within 3 LDU ahead?
        diff = cen[None, :, :] - origins[:, None, :]          # (S, T, 3)
        proj = np.einsum("stk,sk->st", diff, dirs)            # distance along normal
        lateral = np.linalg.norm(diff - proj[..., None] * dirs[:, None, :], axis=-1)
        ahead = (proj > 0.5) & (proj < 3.0) & (lateral < 2.5)
        blocked = ahead.any(axis=1)
        out[key] = float(a[sel][~blocked].sum())
    return out


class Phi:
    """Descriptors of an assembly state computed from LDraw triangles."""

    __slots__ = ("volume", "faces", "heights", "bbox", "groups", "overlaps", "stands",
                 "area", "cavities", "_n", "_a")

    def __init__(self, tris, groups=0, overlaps=0, stands=False):
        self.volume = mesh_volume(tris)
        n, a, cen = surface_stats(tris)
        self._n, self._a = n, a
        self.faces = _exposed_area(n, a, cen)
        self.area = float(a.sum())
        up = n[:, 1] < -0.80
        self.heights = np.unique(np.round(cen[up, 1], 1)) if up.any() else np.zeros(0)
        if len(tris):
            pts = tris.reshape(-1, 3)
            self.bbox = np.concatenate([pts.min(0), pts.max(0)])
        else:
            self.bbox = np.zeros(6)
        self.groups, self.overlaps, self.stands = groups, overlaps, stands
        self.cavities = self._low_fill()

    def _low_fill(self) -> int:
        """Flag a thick, low-fill bounding box as a coarse shape descriptor."""
        dimensions = self.bbox[3:] - self.bbox[:3]
        if min(dimensions) < 8.0:
            return 0
        return int(self.volume / np.prod(dimensions) < 0.55)

    def vector(self) -> np.ndarray:
        f = self.faces
        tot = max(self.area, 1.0)
        return np.array([
            f["up"] / tot, f["down"] / tot, f["x+"] / tot, f["x-"] / tot,
            f["z+"] / tot, f["z-"] / tot,
            min(self.volume / 8000.0, 6.0),
            min(tot / 4000.0, 8.0),
            float(len(self.heights)) / 10.0,
            (self.bbox[4] - self.bbox[1]) / 40.0,
        ], dtype=np.float32)

    def to_dict(self) -> dict:
        return {
            "volume": round(self.volume, 1),
            "area": round(self.area, 1),
            "faces": {k: round(v, 1) for k, v in self.faces.items()},
            "heights": [float(h) for h in self.heights],
            "bbox": [round(float(x), 1) for x in self.bbox],
            "groups": self.groups, "overlaps": self.overlaps, "stands": self.stands,
        }


# Capability labels, derived by DOMINANCE rather than by thresholding each axis
# independently. The first version asked "did area in direction D increase", which
# made the labels near-duplicates of each other (`add_up_surface -> offset_plane`
# co-occurred 0.99, and `extend_flank` fired on 100% of large parts). A piece
# "does" the thing it does *most*, relative to its own added volume.
CAPABILITIES = [
    "surface_inverter",   # its added down-facing area dominates its up-facing area
    "plane_raiser",       # it raises the top without adding usable deck area
    "flank_widener",      # its added side area dominates
    "length_extender",    # it extends the longitudinal span and little else
    "deck_builder",       # its added up-facing area dominates
    "end_facer",          # its added front/rear area dominates
]

# Normalisation reference: capabilities are expressed per 1000 LDU^3 of added volume, so
# a 4x8 plate cannot "do everything" simply by being large.
VOL_UNIT = 1000.0


def classify(before: "Phi", after: "Phi", cand_volume: float = 0.0) -> dict:
    """Return a dominant legacy label as an exploratory training target."""
    lab = {c: 0.0 for c in CAPABILITIES}
    fa, fb = after.faces, before.faces
    # Normalise by the CANDIDATE's own volume, not by (after - before).
    # Volumes are summed per part, and mated parts interpenetrate, so the difference is
    # unreliable as a scale. The candidate's standalone descriptor is more consistent.
    d_vol = float(cand_volume) if cand_volume else max(after.volume - before.volume, 1.0)
    unit = max(d_vol, 1.0) / VOL_UNIT

    def d(key):
        return max(fa[key] - fb[key], 0.0) / unit

    rates = {
        "deck_builder": d("up"),
        "surface_inverter": d("down"),
        "flank_widener": d("x+") + d("x-"),
        "end_facer": d("z+") + d("z-"),
    }
    span_b = before.bbox[5] - before.bbox[2]
    span_a = after.bbox[5] - after.bbox[2]
    grew_length = (span_a - span_b) > 10.0
    raised = (before.bbox[1] - after.bbox[1]) > 8.0

    if grew_length:
        rates["length_extender"] = rates["end_facer"] * 1.15
    other_rate = max(rates["surface_inverter"], rates["flank_widener"], rates["end_facer"])
    if raised and d("up") <= 0.35 * other_rate:
        rates["plane_raiser"] = 1.1 * max(rates.values())

    primary = max(rates, key=rates.get)
    if max(rates.values()) <= 0.0:
        primary = None
    if primary is not None:
        lab[primary] = 1.0

    lab["valid"] = float(after.overlaps == 0 and after.groups == 1)
    lab["_d_vol"] = float(d_vol)
    return lab
