"""Panels: built flat like a real sub-assembly (plates bridging the mounts,
tiles over every plate seam), then posed onto hinge tops with one rigid
transform (tilt.place_panel). Colour regions, grille louvres, chamfered
corners (26601 plate + 27263 tile), and collision-probed outlines.
"""
from __future__ import annotations

import numpy as np

from . import tilt as TL
from .packer import PLATES, TILES, cover_layer
from ..bricklayer import BrickBuild, ldraw_bbox_to_yup
from ..geometry import world_bbox_from_local

GRILLE = {(1, 2): "2412b"}
TILES_1W = {k: v for k, v in TILES.items() if k[0] == 1}  # 1-wide tiles always cross plate seams
# cut corner of each chamfer part in its own LDraw frame (measured from the .dat hull)
CHAMFER = {"26601": (1, -1), "27263": (-1, -1)}


def chamfer_yaw(scratch: BrickBuild, part: str, want: tuple[int, int]) -> int:
    """Yaw that puts the part's cut corner toward world (sx, sz)."""
    cx, cz = CHAMFER[part]
    for yaw in (0, 90, 180, 270):
        e = scratch.place(part, 0, x=0, z=0, y=0, yaw=yaw, check_collision=False)
        d = e.matrix[:3, :3] @ np.array([cx, 0.0, cz])
        scratch.pop() if hasattr(scratch, "pop") else None
        if np.sign(round(d[0], 3)) == want[0] and np.sign(round(d[2], 3)) == want[1]:
            return yaw
    raise RuntimeError(f"no yaw puts {part}'s corner at {want}")


def pack(mounts: dict, plate_regions: list, tile_regions: list, extras: list = ()):
    """mounts: (ix, iz) -> mount id under layer 0.
    plate_regions: [(cells, colour)]; tile_regions: [(cells, colour, grille)].
    Returns items [(part, colour, x, z, yaw, layer)]."""
    items, under = list(extras), {}
    for cells, col in plate_regions:
        for r in cover_layer(set(cells), 0, mounts, PLATES, prefer_x=False, bridge_w=6.0):
            items.append((PLATES[tuple(sorted((r.w, r.l)))], col, r.x, r.z, r.yaw, 0))
            for c in r.cells:
                under[c] = len(items) - 1
    for cells, col, grille in tile_regions:
        sizes = GRILLE if grille else TILES_1W
        for r in cover_layer(set(cells), 1, under, sizes, prefer_x=True, bridge_w=6.0):
            part = "2412b" if grille else TILES[tuple(sorted((r.w, r.l)))]
            items.append((part, col, r.x, r.z, r.yaw, 1))
    return items


def mount_cells(b: BrickBuild, M0s) -> dict:
    """Flat-pose hinge tops -> the panel cells each one sits under."""
    out = {}
    for j, M in enumerate(M0s):
        bb = ldraw_bbox_to_yup(world_bbox_from_local(b.native.part_info(TL.HINGE_TOP)[0], M)) / np.array([20, 8, 20, 20, 8, 20.0])
        for ix in range(int(round(bb[0])), int(round(bb[3]))):
            for iz in range(int(round(bb[2])), int(round(bb[5]))):
                out[(ix, iz)] = j
    return out


class Probe:
    """Which flat cells can hold a plate + tile once the panel is posed."""

    def __init__(self, b: BrickBuild, scratch: BrickBuild, y_flat: float, T):
        self.b, self.scratch, self.y, self.T = b, scratch, y_flat, T

    def free(self, cells) -> set:
        out = set()
        for (ix, iz) in cells:
            ok = True
            for part, dy in (("3024", 0), ("3070b", 1)):
                e = self.scratch.place(part, 0, x=ix + 0.5, y=self.y + dy, z=iz + 0.5, yaw=0, check_collision=False)
                if self.b.native.hits(part, self.T @ e.matrix):
                    ok = False
                    break
            if ok:
                out.add((ix, iz))
        return out


def hinged_panel(b: BrickBuild, bases: list, tilt: float, descend: str, y_flat: float,
                 build_items, tag: str, overhang: str | None = None, colour: int = 72):
    """Hinge tops on every base (all on one axis), then the panel from
    build_items(mounts, probe, scratch)."""
    poses = [TL.hinge_poses(b, bases[0], tilt, descend=descend, overhang=overhang)]
    T0 = poses[0][1] @ np.linalg.inv(poses[0][0])
    poses += [TL.hinge_poses(b, e, tilt, descend=descend, overhang=overhang, match_T=T0) for e in bases[1:]]
    for M0, Mt in poses:
        b._commit(TL.HINGE_TOP, colour, Mt, tag=f"{tag}_hinge", check_collision=True)
    mounts = mount_cells(b, [p[0] for p in poses])
    with BrickBuild(f"{tag}_probe") as ps, BrickBuild(f"{tag}_flat") as scratch:
        items = build_items(mounts, Probe(b, ps, y_flat, T0), scratch)
        return TL.place_panel(b, scratch, items, y_flat, poses[0][0], poses[0][1], tag)
