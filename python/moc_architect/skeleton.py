"""Transactional Native BrickWorld, Hero-Part Locking & Recessed SNOT-Ready Skeleton Builder.

Maintains an exact live synchronized `libbmcore` assembly state where every brick belongs
to a named semantic region (`chassis`, `wheels`, `windscreen`, `interior`, `hood`,
`front_fascia`, `doors_flank`, `roof`, `rear_deck`, `rear_fascia`, `rear_wing`, etc.).

Supports:
  - Instant C++ triangle-triangle collision rejection and atomic multi-part rollback
  - Atomic bilateral X-mirroring with automatic chiral L/R wedge/slope swaps
  - Exact native connector snapping (`snap_near`)
  - Surgical single-region unlock & rebuild (`remove_region`) for Stage-4 VLM repair
  - Void-respecting recessed core & SNOT bracket rail installation for ANY domain!
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Iterable

import numpy as np

from brickgen.native import BrickGenNative, CheckResult
from brickgen.part_knowledge import part_id

from .catalog import (
    PartCatalog,
    ROT_Y0,
    ROT_Y90,
    ROT_Y180,
    ROT_Y270,
    pose_matrix,
)
from .target import DesignTarget, VoidBox


@dataclass
class PlacedBrick:
    part: str
    color: int
    matrix: np.ndarray  # (4, 4) float64 in native LDraw Y-down
    region: str

    def ldraw_line(self) -> str:
        m = self.matrix
        vals = [
            m[0, 3], m[1, 3], m[2, 3],
            m[0, 0], m[0, 1], m[0, 2],
            m[1, 0], m[1, 1], m[1, 2],
            m[2, 0], m[2, 1], m[2, 2],
        ]
        fmt = " ".join(f"{0.0 if abs(v) < 1e-6 else v:.4f}".rstrip("0").rstrip(".") for v in vals)
        return f"1 {self.color} {fmt} {self.part}.dat"


class BrickWorld:
    """Live transactional LEGO assembly workspace backed by `libbmcore`."""

    def __init__(self, catalog: PartCatalog):
        self.catalog = catalog
        self.engine: BrickGenNative = catalog.engine
        self.bricks: list[PlacedBrick] = []
        self.grafted_motifs: list[dict[str, str]] = []
        self.engine.reset()

    def clear(self) -> None:
        self.bricks.clear()
        self.grafted_motifs.clear()
        self.engine.reset()

    def checkpoint(self) -> int:
        return len(self.bricks)

    def rollback(self, cp: int) -> None:
        while len(self.bricks) > cp:
            self.bricks.pop()
            self.engine.pop()

    def _reload_engine(self) -> None:
        self.engine.reset()
        for b in self.bricks:
            self.engine.add(b.part, b.color, b.matrix)

    def region_indices(self, region: str) -> list[int]:
        return [i for i, b in enumerate(self.bricks) if b.region == region]

    def remove_region(self, region: str) -> int:
        """Surgically remove ONLY bricks owned by `region`, keeping all other regions pinned."""
        before = len(self.bricks)
        self.bricks = [b for b in self.bricks if b.region != region]
        self.grafted_motifs = [g for g in self.grafted_motifs if g.get("region") != region]
        removed = before - len(self.bricks)
        if removed:
            self._reload_engine()
        return removed

    def remove_regions(self, regions: Iterable[str]) -> int:
        target_set = set(regions)
        before = len(self.bricks)
        self.bricks = [b for b in self.bricks if b.region not in target_set]
        self.grafted_motifs = [g for g in self.grafted_motifs if g.get("region") not in target_set]
        removed = before - len(self.bricks)
        if removed:
            self._reload_engine()
        return removed

    def clone_state(self) -> list[PlacedBrick]:
        return [PlacedBrick(b.part, b.color, b.matrix.copy(), b.region) for b in self.bricks]

    def restore_state(self, state: list[PlacedBrick]) -> None:
        self.bricks = [PlacedBrick(b.part, b.color, b.matrix.copy(), b.region) for b in state]
        self._reload_engine()

    def hits(self, part: str, matrix: np.ndarray) -> bool:
        return bool(self.engine.hits(part_id(part), np.asarray(matrix, dtype=np.float64)))

    def try_place(
        self,
        part: str,
        color: int,
        matrix: np.ndarray,
        region: str,
        *,
        voids: Iterable[VoidBox] = (),
        require_connected: bool = False,
    ) -> int | None:
        pid = part_id(part)
        mat = np.asarray(matrix, dtype=np.float64)
        if voids:
            wb = self.catalog.world_bbox(pid, mat)
            for v in voids:
                if v.intersects_bbox(wb, margin=1.5):
                    return None
        if self.engine.hits(pid, mat):
            return None
        prev_groups = self.engine.check().groups if (require_connected and self.bricks) else 1
        idx = self.engine.add(pid, int(color), mat)
        if idx < 0:
            return None
        self.bricks.append(PlacedBrick(pid, int(color), mat.copy(), region))
        if require_connected and len(self.bricks) > 1:
            chk = self.engine.check()
            if chk.groups > prev_groups:
                self.bricks.pop()
                self.engine.pop()
                return None
        return idx

    def try_place_sym(
        self,
        part: str,
        color: int,
        matrix: np.ndarray,
        region: str,
        *,
        voids: Iterable[VoidBox] = (),
        require_connected: bool = False,
        center_tol: float = 2.0,
    ) -> tuple[int, ...] | None:
        """Atomically place a brick AND its chiral-swapped bilateral X=0 mirror."""
        pid = part_id(part)
        mat = np.asarray(matrix, dtype=np.float64)
        wb = self.catalog.world_bbox(pid, mat)
        cx = 0.5 * (wb[0] + wb[3])
        if abs(cx) <= center_tol:
            idx = self.try_place(pid, color, mat, region, voids=voids, require_connected=require_connected)
            return (idx,) if idx is not None else None
        mpart, mmat = self.catalog.mirror_pose(pid, mat)
        cp = self.checkpoint()
        i1 = self.try_place(pid, color, mat, region, voids=voids, require_connected=require_connected)
        if i1 is None:
            return None
        i2 = self.try_place(mpart, color, mmat, region, voids=voids, require_connected=require_connected)
        if i2 is None:
            self.rollback(cp)
            return None
        return (i1, i2)

    def try_place_group(
        self,
        items: list[tuple[str, int, np.ndarray]],
        region: str,
        *,
        voids: Iterable[VoidBox] = (),
        require_connected: bool = False,
    ) -> list[int] | None:
        """Atomically place a multi-part subassembly; rolls back completely if any part fails."""
        if not items:
            return []
        cp = self.checkpoint()
        prev_groups = self.engine.check().groups if (require_connected and self.bricks) else 1
        placed: list[int] = []
        for p, col, mat in items:
            idx = self.try_place(p, col, mat, region, voids=voids, require_connected=False)
            if idx is None:
                self.rollback(cp)
                return None
            placed.append(idx)
        if require_connected and cp > 0:
            chk = self.engine.check()
            if chk.groups > prev_groups:
                self.rollback(cp)
                return None
        return placed

    def snap_near(
        self,
        part: str,
        color: int,
        desired_matrix: np.ndarray,
        region: str,
        *,
        host_ids: list[int] | None = None,
        max_pos_err: float = 16.0,
        rot_weight: float = 18.0,
        voids: Iterable[VoidBox] = (),
        symmetric: bool = False,
    ) -> tuple[int, ...] | None:
        """Snap `part` onto an exact native connector pose closest to `desired_matrix`."""
        pid = part_id(part)
        if not self.bricks:
            return None
        if host_ids is None:
            # Find nearby bricks within 100 LDU as candidate hosts
            dpos = desired_matrix[:3, 3]
            scored = []
            for i, b in enumerate(self.bricks):
                dist = float(np.linalg.norm(b.matrix[:3, 3] - dpos))
                if dist <= 130.0:
                    scored.append((dist, i))
            scored.sort()
            host_ids = [i for _, i in scored[:18]]
        if not host_ids:
            return None

        cands = self.engine.candidates(pid, host_ids, max_out=512, filter_collisions=True)
        mats = cands["matrices"]
        if not len(mats):
            return None
        dpos = desired_matrix[:3, 3]
        drot = desired_matrix[:3, :3]
        best_order = []
        for k in range(len(mats)):
            m = mats[k]
            pos_err = float(np.linalg.norm(m[:3, 3] - dpos))
            if pos_err > max_pos_err:
                continue
            # Rotation similarity via Frobenius distance on R
            rot_err = float(np.linalg.norm(m[:3, :3] - drot))
            score = pos_err + rot_weight * rot_err
            best_order.append((score, k))
        best_order.sort()
        for _, k in best_order[:12]:
            m = mats[k]
            if symmetric:
                res = self.try_place_sym(pid, color, m, region, voids=voids)
            else:
                idx = self.try_place(pid, color, m, region, voids=voids)
                res = (idx,) if idx is not None else None
            if res is not None:
                return res
        return None

    def check(self) -> CheckResult:
        return self.engine.check()

    def prune_disconnected(self, protected_regions: set[str] | None = None) -> int:
        """Remove any floating pieces not connected to the main structural component (`groups == 1`)."""
        chk = self.engine.check()
        if chk.groups <= 1:
            return 0
        prot = protected_regions or set()
        removed = 0
        # Fast pass: identify pieces belonging to minor groups reported by free_connectors
        fc = self.engine.free_connectors()
        by_group: dict[int, set[int]] = {}
        for c in fc.get("connectors", []):
            by_group.setdefault(int(c["group"]), set()).add(int(c["piece"]))
        if by_group:
            main_g = max(by_group, key=lambda g: len(by_group[g]))
            drop_ids = {
                pid for g, pset in by_group.items() if g != main_g for pid in pset
                if self.bricks[pid].region not in prot
            }
            if drop_ids:
                self.bricks = [b for i, b in enumerate(self.bricks) if i not in drop_ids]
                self._reload_engine()
                removed += len(drop_ids)
                chk = self.engine.check()
        # Exact cleanup pass for any remaining minor detached pieces (1-piece OR multi-piece islands!)
        # Mathematical invariant: removing ANY piece outside the giant component leaves `largest_group` unchanged,
        # whereas removing ANY piece inside the giant component strictly decreases `largest_group`.
        if chk.groups > 1 and chk.largest_group > 1:
            base_lg = chk.largest_group
            i = len(self.bricks) - 1
            while i >= 0 and chk.groups > 1:
                if self.bricks[i].region in prot:
                    i -= 1
                    continue
                saved = self.bricks.pop(i)
                self._reload_engine()
                new_chk = self.engine.check()
                if new_chk.largest_group == base_lg:
                    chk = new_chk
                    removed += 1
                else:
                    self.bricks.insert(i, saved)
                    self._reload_engine()
                i -= 1
        return removed

    def export_ldr(self, path: Path, title: str = "BrickArchitect MOC") -> Path:
        """Export clean flat LDraw .ldr/.mpd with semantic region comments."""
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            f"0 {title}",
            f"0 Name: {path.name}",
            "0 Author: BrickArchitect (BrickMotion Studio)",
            "0 !LDRAW_ORG Unofficial_Model",
            "",
        ]
        # Group cleanly by semantic region in build order
        seen_regions: list[str] = []
        for b in self.bricks:
            if b.region not in seen_regions:
                seen_regions.append(b.region)
        for reg in seen_regions:
            lines.append(f"0 // === REGION: {reg} ===")
            for b in self.bricks:
                if b.region == reg:
                    lines.append(b.ldraw_line())
            lines.append("0 STEP")
        lines.append("0 NOFILE")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def world_bbox_all(self) -> tuple[np.ndarray, np.ndarray]:
        if not self.bricks:
            return np.zeros(3), np.zeros(3)
        boxes = np.array([self.catalog.world_bbox(b.part, b.matrix) for b in self.bricks])
        return boxes[:, :3].min(axis=0), boxes[:, 3:].max(axis=0)


# ---------------------------------------------------------------------------
# General Plate Spanning & Void-Aware Structural Core Helpers
# ---------------------------------------------------------------------------

PLATE_LENGTHS_1W: tuple[tuple[int, str], ...] = (
    (8, "3460"),
    (6, "3666"),
    (4, "3710"),
    (3, "3623"),
    (2, "3023"),
    (1, "3024"),
)

PLATE_LENGTHS_2W: tuple[tuple[int, str], ...] = (
    (8, "3034"),
    (6, "3795"),
    (4, "3020"),
    (3, "3021"),
    (2, "3022"),
    (1, "3023"),
)

TILE_LENGTHS_1W: tuple[tuple[int, str], ...] = (
    (6, "6636"),
    (4, "2431"),
    (3, "63864"),
    (2, "3069b"),
    (1, "3070b"),
)

TILE_LENGTHS_2W: tuple[tuple[int, str], ...] = (
    (4, "87079"),
    (2, "3068b"),
    (1, "3069b"),
)


def decompose_stud_span(n_studs: int, table: tuple[tuple[int, str], ...]) -> list[tuple[float, int, str]]:
    """Decompose an integer stud span into clean contiguous pieces: returns (offset_studs_center, len_studs, part_id)."""
    out: list[tuple[float, int, str]] = []
    cur = 0
    while cur < n_studs:
        rem = n_studs - cur
        for length, pid in table:
            if length <= rem:
                out.append((cur + 0.5 * length, length, pid))
                cur += length
                break
    return out


def fill_plate_layer(
    world: BrickWorld,
    x_min: float,
    x_max: float,
    z_min: float,
    z_max: float,
    bottom_y: float,
    color: int,
    region: str,
    *,
    voids: Iterable[VoidBox] = (),
    stagger: bool = False,
) -> int:
    """Fill a rectangular 20-LDU stud-grid plate layer cleanly while respecting voids and collisions."""
    placed = 0
    # Snap ranges to 20-LDU stud cells (centers at ... -50, -30, -10, +10, +30, +50 ...)
    x_cells = []
    x = math.floor((x_min + 10.0) / 20.0) * 20.0 - 10.0
    while x < x_max - 1.0:
        if x >= x_min + 1.0:
            x_cells.append(x)
        x += 20.0
    z_cells = []
    z = math.floor((z_min + 10.0) / 20.0) * 20.0 - 10.0
    while z < z_max - 1.0:
        if z >= z_min + 1.0:
            z_cells.append(z)
        z += 20.0
    if not x_cells or not z_cells:
        return 0

    # Mark valid (ix, iz) cells outside all voids
    nx, nz = len(x_cells), len(z_cells)
    occ = np.zeros((nx, nz), dtype=bool)
    for ix, cx in enumerate(x_cells):
        for iz, cz in enumerate(z_cells):
            cell_box = np.array([cx - 9.0, bottom_y - 7.5, cz - 9.0, cx + 9.0, bottom_y - 0.5, cz + 9.0])
            if any(v.intersects_bbox(cell_box, margin=0.0) for v in voids):
                occ[ix, iz] = True

    # Greedy large-plate tiling (alternate primary orientation by `stagger` for rock-solid interlocking!)
    # Note: In LDraw, ALL rectangular plates (3032, 3034, 3795, 3020, ...) have their LONG axis along X at ROT_Y0!
    candidates = [
        (4, 6, "3032", ROT_Y90),
        (6, 4, "3032", ROT_Y0),
        (4, 4, "3031", ROT_Y0),
        (2, 8, "3034", ROT_Y90),
        (8, 2, "3034", ROT_Y0),
        (2, 6, "3795", ROT_Y90),
        (6, 2, "3795", ROT_Y0),
        (2, 4, "3020", ROT_Y90),
        (4, 2, "3020", ROT_Y0),
        (2, 3, "3021", ROT_Y90),
        (3, 2, "3021", ROT_Y0),
        (2, 2, "3022", ROT_Y0),
        (1, 6, "3666", ROT_Y90),
        (6, 1, "3666", ROT_Y0),
        (1, 4, "3710", ROT_Y90),
        (4, 1, "3710", ROT_Y0),
        (1, 3, "3623", ROT_Y90),
        (3, 1, "3623", ROT_Y0),
        (1, 2, "3023", ROT_Y90),
        (2, 1, "3023", ROT_Y0),
        (1, 1, "3024", ROT_Y0),
    ]
    if stagger:
        # Swap X-wide vs Z-long preference on odd layers to interlock seams!
        candidates = sorted(
            candidates,
            key=lambda c: (-(c[0] * c[1]), 0 if c[0] >= c[1] else 1),
        )
    else:
        candidates = sorted(
            candidates,
            key=lambda c: (-(c[0] * c[1]), 0 if c[1] >= c[0] else 1),
        )

    for ix in range(nx):
        for iz in range(nz):
            if occ[ix, iz]:
                continue
            for wx, wz, pid, rot in candidates:
                if ix + wx > nx or iz + wz > nz:
                    continue
                if occ[ix : ix + wx, iz : iz + wz].any():
                    continue
                cx = 0.5 * (x_cells[ix] + x_cells[ix + wx - 1])
                cz = 0.5 * (z_cells[iz] + z_cells[iz + wz - 1])
                mat = world.catalog.place_bottom_at(pid, cx, bottom_y, cz, rot)
                if world.try_place(pid, color, mat, region, voids=voids) is not None:
                    occ[ix : ix + wx, iz : iz + wz] = True
                    placed += 1
                    break
    return placed
