"""Tilted panels on hinges: design a panel flat, then move it onto the hinge's
real tilted pose with one rigid transform.

Measured (2026-12-05): hinge brick base 3937 + top 6134 reach 15 / 22.5 / 30 deg...
in the native connector solver. At 22.5 deg the top's studs point (0, -0.92, -0.38)
in LDraw, i.e. the panel descends toward +z.

How it works: every hinge top has a flat candidate (tilt 0) M0 and a tilted
candidate Mt. A part designed in the flat world at matrix P sits, once tilted,
at Mt @ inv(M0) @ P. The panel is packed like the body (plates bridging the
hinge tops, then tiles across the plate seams), so it is one rigid piece.
"""
from __future__ import annotations

import numpy as np

from .packer import PLATES, TILES, cover_layer
from ..bricklayer import BrickBuild, ldraw_bbox_to_yup

HINGE_BASE = "3937"
HINGE_TOP = "6134"


_AX = {"+x": (0, 1), "-x": (0, -1), "+z": (2, 1), "-z": (2, -1)}


def hinge_poses(b: BrickBuild, base_entry, tilt_deg: float, descend: str = "+z", overhang: str | None = None,
                match_T=None):
    """(M_flat, M_tilt) for the 6134 top on one 3937 base.

    descend: the side the tilted plane falls toward (its studs lean that way).
    overhang: the side the flat top sticks out past the base (default: descend).
    The base may run along x or z; the top must stay centred on it."""
    overhang = overhang or descend
    c = b.native.candidates(HINGE_TOP, hosts=[base_entry.idx], max_out=4096, fine_angles=True, filter_collisions=True)
    M = c["matrices"]
    if len(M) == 0:
        raise RuntimeError("hinge top: no candidates")
    bb = ldraw_bbox_to_yup(c["bboxes"]) / np.array([20, 8, 20, 20, 8, 20.0])
    tilt = np.degrees(np.arccos(np.clip(M[:, 1, 1], -1, 1)))
    base_bb = base_entry.bbox_yup / np.array([20, 8, 20, 20, 8, 20.0])
    long_ax = 0 if base_bb[3] - base_bb[0] >= base_bb[5] - base_bb[2] else 2
    centre = 0.5 * (base_bb[long_ax] + base_bb[long_ax + 3])
    centred = [abs(0.5 * (bb[i][long_ax] + bb[i][long_ax + 3]) - centre) < 0.01 for i in range(len(M))]
    oa, os_ = _AX[overhang]
    da, ds = _AX[descend]

    def sticks_out(i, slack):
        return (bb[i][oa + 3] > base_bb[oa + 3] + slack) if os_ > 0 else (bb[i][oa] < base_bb[oa] - slack)

    flat = [i for i in range(len(M)) if tilt[i] < 0.5 and centred[i] and sticks_out(i, 0.3)]
    # studs lean toward the downhill side: -M[:, axis, 1] is the stud direction (LDraw x/z = world x/z)
    tilted = [i for i in range(len(M)) if abs(tilt[i] - tilt_deg) < 0.6 and centred[i]
              and ds * -M[i, da, 1] > 0.05 and sticks_out(i, -0.3)]
    if not flat or not tilted:
        raise RuntimeError(f"hinge: flat {len(flat)} tilted {len(tilted)}")
    tilted.sort(key=lambda i: bb[i][4])
    if match_T is not None:
        # same rigid move as the first hinge on this axis (pose translations differ by the base offset)
        for t in tilted:
            for f in flat:
                if np.allclose(M[t] @ np.linalg.inv(M[f]), match_T, atol=1e-3):
                    return M[f], M[t]
        raise RuntimeError("hinge: no pose on the shared axis")
    # the flat reference must be the same joint branch: flat -> tilted is a pure turn
    # about the hinge axis (the base's long axis), with nothing moving along it
    axis = np.eye(3)[long_ax]
    for t in tilted:
        best = None
        for f in flat:
            T = M[t] @ np.linalg.inv(M[f])
            if np.linalg.norm(T[:3, :3] @ axis - axis) > 1e-3 or abs(T[:3, 3] @ axis) > 0.5:
                continue
            if best is None or np.linalg.norm(T[:3, 3]) < best[0]:
                best = (np.linalg.norm(T[:3, 3]), f)
        if best is not None:
            return M[best[1]], M[t]
    raise RuntimeError("hinge: no flat/tilted pair turns about the hinge axis")


def flat_panel(top_cells: dict, cells: set, colour: int, tile_colour: int | None = None):
    """Plates over `cells` ({(ix, iz)} in flat studs) bridging the hinge tops
    (`top_cells`: (ix, iz) -> hinge index), then tiles across the plate seams.
    Returns [(part, colour, x, z, yaw, layer)] with layer 0 = plates, 1 = tiles."""
    plates = cover_layer(cells, 0, top_cells, PLATES, prefer_x=True, bridge_w=6.0)
    under = {}
    for i, r in enumerate(plates):
        for c in r.cells:
            under[c] = i
    tiles = cover_layer(cells, 1, under, TILES, prefer_x=False, bridge_w=6.0)
    out = []
    for r in plates:
        out.append((PLATES[tuple(sorted((r.w, r.l)))], colour, r.x, r.z, r.yaw, 0))
    for r in tiles:
        out.append((TILES[tuple(sorted((r.w, r.l)))], tile_colour if tile_colour is not None else colour, r.x, r.z, r.yaw, 1))
    return out


def place_panel(b: BrickBuild, scratch: BrickBuild, items, y_flat: float, M0, Mt, tag: str):
    """Place flat-designed items (bottom of layer 0 at y_flat in the flat world) onto the tilted pose."""
    T = Mt @ np.linalg.inv(M0)
    placed = []
    for part, col, x, z, yaw, layer in items:
        e = scratch.place(part, col, x=x, y=y_flat + layer, z=z, yaw=yaw, check_collision=False)
        placed.append(b._commit(part, col, T @ e.matrix, tag=tag, check_collision=True))
    return placed
