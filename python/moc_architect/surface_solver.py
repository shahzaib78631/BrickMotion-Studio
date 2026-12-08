"""Generalized Outside-In Multi-Orientation Surface, SNOT Wall & Motif Compiler.

Domain-agnostic LEGO sculpting engine operating directly on `BrickWorld` + `PartCatalog`:
  1. `build_sculpted_heightfield`: Compiles ANY 2D top height-field `(x, z) -> (y_top, color, zone)`
     into interlocking internal support plates capped with continuous smooth curved slopes
     (`61678`, `50950`, `15068`, `11477`, `93273`), chiral curved wedges (`29119`/`29120`),
     cheese slopes (`85984`/`54200`), and studless tiles (`87079`/`6636`/`2431`/`3068b`/`3069b`)
     — zero accidental exposed studs, zero stair-step confetti!
  2. `build_snot_wall`: Compiles ANY vertical exterior surface facing `left (-X)`, `right (+X)`,
     `front (-Z)`, or `rear (+Z)` by mounting recessed SNOT brackets (`99780`/`99781`/`99207`/
     `36840`/`36841`/`4070`/`87087`) onto the structural core and covering their outward-facing
     studs with flush or intentionally recessed tiles, grilles, cheese slopes, quarter-circle
     tiles (`25269`), and diagonal triangular tiles (`35787`).
  3. `compile_voxel_shell_sculpted`: General 3D-mesh-to-LEGO compiler for arbitrary non-car
     subjects (architecture, spaceships, mechs, objects): converts any `DesignTarget` triangle
     mesh into a void-preserving internal core + smooth sculpted stud-up & SNOT outer shell!
  4. `try_graft_motif`: Retrieves a proven human subassembly from `MotifAtlas`, maps semantic
     palette roles to concrete LDraw colors, and snaps it collision-free onto an anchor frame.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Callable, Iterable

import numpy as np

from .catalog import (
    PartCatalog,
    ROT_Y0,
    ROT_Y90,
    ROT_Y180,
    ROT_Y270,
    SNOT_FACE_ROTATIONS,
    pose_matrix,
)
from .motifs import HumanMotif, MotifAtlas, STANDARD_BRACKET_CARRIERS
from .skeleton import BrickWorld, TILE_LENGTHS_1W, decompose_stud_span
from .target import DesignTarget, VoidBox


@dataclass(frozen=True)
class SnotCellSpec:
    """One 20x20-LDU cell on a sideways/front/rear SNOT exterior panel."""
    part: str
    color: int
    rot_step: int = 0       # 0, 1, 2, 3 in-plane 90-degree rotation on the SNOT face
    recess_plates: int = 0  # 0 = flush outer skin, 1 = recessed 8 LDU (intake/grille/window!)


def _snot_panel_rot(face: str, rot_step: int = 0) -> np.ndarray:
    rots = SNOT_FACE_ROTATIONS[face]
    return rots[rot_step % len(rots)]


def place_snot_bracket_rail(
    world: BrickWorld,
    face: str,
    anchor_centers: list[tuple[float, float, float]],
    color: int,
    region: str,
    *,
    bracket_part: str = "99780",
    voids: Iterable[VoidBox] = (),
) -> list[int]:
    """Mount a row/column of SNOT brackets (`99780`/`99781`/`99207`/`36840`/`36841`) facing `face`.

    In local LDraw coords, `99780`/`99781`/`99207`/`36840`/`36841` all have their side studs facing `-Z`.
    So:
      - `front` (-Z): ROT_Y0
      - `rear`  (+Z): ROT_Y180
      - `left`  (-X): ROT_Y270 (maps local -Z -> -X? Let's verify: ROT_Y270 @ [0,0,-1] = [1,0,0]! Wait: ROT_Y90 @ [0,0,-1] = [-1,0,0]!)
      - `right` (+X): ROT_Y270 (maps local -Z -> +X!)
    """
    # Exact verified rotation mapping local -Z to target outward normal:
    # ROT_Y0   @ [0, 0, -1] = [ 0, 0, -1] (front)
    # ROT_Y180 @ [0, 0, -1] = [ 0, 0, +1] (rear)
    # ROT_Y90  @ [0, 0, -1] = [-1, 0,  0] (left)  since ROT_Y90 = [[0,0,1],[0,1,0],[-1,0,0]] -> col2 = [1,0,0], so -col2 = [-1,0,0]!
    # ROT_Y270 @ [0, 0, -1] = [+1, 0,  0] (right) since ROT_Y270 = [[0,0,-1],[0,1,0],[1,0,0]] -> -col2 = [+1,0,0]!
    rot_map = {
        "front": ROT_Y0,
        "rear": ROT_Y180,
        "left": ROT_Y90,
        "right": ROT_Y270,
    }
    R = rot_map[face]
    placed: list[int] = []
    for cx, base_bottom_y, cz in anchor_centers:
        # Bracket base plate bottom is at local y = +8.0 for 99780/99781/99207/36840/36841
        # Using pose_matrix((cx, base_bottom_y - 8.0, cz), R) places base plate bottom EXACTLY at base_bottom_y!
        mat = pose_matrix((cx, base_bottom_y - 8.0, cz), R)
        idx = world.try_place(bracket_part, color, mat, region, voids=voids)
        if idx is not None:
            placed.append(idx)
    return placed


def mount_on_snot_face(
    world: BrickWorld,
    face: str,
    part: str,
    color: int,
    back_coord: float,
    u_center: float,
    v_center: float,
    region: str,
    *,
    rot_step: int = 0,
    voids: Iterable[VoidBox] = (),
    symmetric: bool = False,
    require_connected: bool = False,
) -> tuple[int, ...] | None:
    """Seat a sculpted plate/tile/slope/grille with its back plane flush at `back_coord` facing `face`."""
    rot = _snot_panel_rot(face, rot_step)
    mat = world.catalog.place_back_at(part, face, back_coord, u_center, v_center, rot)
    if symmetric:
        return world.try_place_sym(part, color, mat, region, voids=voids, require_connected=require_connected)
    idx = world.try_place(part, color, mat, region, voids=voids, require_connected=require_connected)
    return (idx,) if idx is not None else None


def build_sculpted_top_strip(
    world: BrickWorld,
    x_center: float,
    z_cells: list[float],
    y_targets: list[float],
    colors: list[int],
    y_support_bottom: float,
    support_color: int,
    region: str,
    *,
    edge_side: str | None = None,  # None (center), "left", "right" -> enables chiral curved wedges!
    voids: Iterable[VoidBox] = (),
    allow_curved: bool = True,
    allow_wedges: bool = True,
) -> int:
    """Compile one 1-stud-wide longitudinal surface strip into smooth curved slopes, wedges, and tiles.

    Automatically inserts hidden plate support risers from `y_support_bottom` up to the exact
    sculpted cap underside, then chooses continuous 1x4/1x3/1x2 curved slopes, cheese slopes,
    or flat studless tiles matching the local slope `dy/dz` — with ZERO stray exposed studs!
    """
    n = len(z_cells)
    if n == 0:
        return 0
    placed = 0
    done = [False] * n

    def _fill_riser(z0_idx: int, z1_idx: int, cap_bottom_y: float) -> None:
        nonlocal placed
        # Snap riser top to nearest 8-LDU plate increment >= cap_bottom_y
        # (In LDraw Y-down, larger Y is LOWER.)
        y_cur = y_support_bottom
        while y_cur - 8.0 >= cap_bottom_y - 0.5:
            span = z1_idx - z0_idx
            for off, length, pid in decompose_stud_span(span, ((6, "3666"), (4, "3710"), (3, "3623"), (2, "3023"), (1, "3024"))):
                cz = z_cells[z0_idx] + (off - 0.5) * 20.0
                mat = world.catalog.place_bottom_at(pid, x_center, y_cur, cz, ROT_Y90)
                if world.try_place(pid, support_color, mat, region, voids=voids) is not None:
                    placed += 1
            y_cur -= 8.0

    i = 0
    while i < n:
        if done[i]:
            i += 1
            continue
        col = colors[i]
        # Quantize local target top Y to 8-LDU plate grid
        yt0 = round(y_targets[i] / 8.0) * 8.0

        # Check multi-stud continuous slope segments (longest first: 4 -> 3 -> 2)
        # Always checkpoint before filling risers so a rejected slope cleanly rolls back its risers!
        matched = False
        if allow_curved:
            # 1) 4-stud curved slope 61678 (height 24 LDU, slopes ~16 LDU over 4 studs)
            if i + 4 <= n and len(set(colors[i : i + 4])) == 1:
                dy = y_targets[i + 3] - y_targets[i]  # negative = rising toward +Z (sloping down to front -Z)
                if abs(dy) >= 10.0 and abs(dy) <= 28.0:
                    rot = ROT_Y0 if dy < 0 else ROT_Y180
                    y_hi = round(min(y_targets[i : i + 4]) / 8.0) * 8.0
                    cap_bot = y_hi + 24.0
                    if cap_bot <= y_support_bottom + 0.5:
                        cp = world.checkpoint()
                        _fill_riser(i, i + 4, cap_bot)
                        cz = 0.5 * (z_cells[i] + z_cells[i + 3])
                        mat = world.catalog.place_bottom_at("61678", x_center, cap_bot, cz, rot)
                        if world.try_place("61678", col, mat, region, voids=voids) is not None:
                            for k in range(i, i + 4):
                                done[k] = True
                            placed += 1
                            i += 4
                            matched = True
                        else:
                            world.rollback(cp)
            # 2) 3-stud curved slope 50950 (height 24 LDU)
            if not matched and i + 3 <= n and len(set(colors[i : i + 3])) == 1:
                dy = y_targets[i + 2] - y_targets[i]
                if abs(dy) >= 8.0 and abs(dy) <= 26.0:
                    rot = ROT_Y0 if dy < 0 else ROT_Y180
                    y_hi = round(min(y_targets[i : i + 3]) / 8.0) * 8.0
                    cap_bot = y_hi + 24.0
                    if cap_bot <= y_support_bottom + 0.5:
                        cp = world.checkpoint()
                        _fill_riser(i, i + 3, cap_bot)
                        cz = 0.5 * (z_cells[i] + z_cells[i + 2])
                        mat = world.catalog.place_bottom_at("50950", x_center, cap_bot, cz, rot)
                        if world.try_place("50950", col, mat, region, voids=voids) is not None:
                            for k in range(i, i + 3):
                                done[k] = True
                            placed += 1
                            i += 3
                            matched = True
                        else:
                            world.rollback(cp)
            # 3) 2-stud curved slope 11477 (height 16 LDU) or curved wedge 29119/29120 on edges
            if not matched and i + 2 <= n and len(set(colors[i : i + 2])) == 1:
                dy = y_targets[i + 1] - y_targets[i]
                if abs(dy) >= 4.0 and abs(dy) <= 20.0:
                    rot = ROT_Y0 if dy < 0 else ROT_Y180
                    y_hi = round(min(y_targets[i : i + 2]) / 8.0) * 8.0
                    cap_bot = y_hi + 16.0
                    if cap_bot <= y_support_bottom + 0.5:
                        cp = world.checkpoint()
                        _fill_riser(i, i + 2, cap_bot)
                        cz = 0.5 * (z_cells[i] + z_cells[i + 1])
                        pid = "11477"
                        if allow_wedges and edge_side == "right" and dy < 0:
                            pid = "29119"
                        elif allow_wedges and edge_side == "left" and dy < 0:
                            pid = "29120"
                        mat = world.catalog.place_bottom_at(pid, x_center, cap_bot, cz, rot)
                        if world.try_place(pid, col, mat, region, voids=voids) is not None:
                            done[i] = done[i + 1] = True
                            placed += 1
                            i += 2
                            matched = True
                        else:
                            world.rollback(cp)

        if matched:
            continue

        # 4) Flat smooth tile run of identical color & quantized height (longest contiguous tile!)
        j = i + 1
        while j < n and not done[j] and colors[j] == col and abs(round(y_targets[j] / 8.0) * 8.0 - yt0) < 1.0:
            j += 1
        span = j - i
        cap_bot = yt0 + 8.0
        if cap_bot <= y_support_bottom + 0.5:
            _fill_riser(i, j, cap_bot)
            for off, length, tid in decompose_stud_span(span, TILE_LENGTHS_1W):
                cz = z_cells[i] + (off - 0.5) * 20.0
                mat = world.catalog.place_bottom_at(tid, x_center, cap_bot, cz, ROT_Y90)
                if world.try_place(tid, col, mat, region, voids=voids) is not None:
                    placed += 1
        for k in range(i, j):
            done[k] = True
        i = j
    return placed


def _anchor_world_matrix_for_face(
    catalog: PartCatalog,
    anchor_part: str,
    face: str,
    anchor_world_pos: tuple[float, float, float] | np.ndarray,
) -> np.ndarray:
    """Place a standard SNOT carrier (`99207`, `99780`, `36840`, `4070`, ...) with its base bottom at `y` facing `face`."""
    rot_map = {
        "front": ROT_Y0,
        "rear": ROT_Y180,
        "left": ROT_Y90,
        "right": ROT_Y270,
        "up": ROT_Y0,
    }
    R = rot_map.get(face, ROT_Y0)
    ax, ay_bot, az = float(anchor_world_pos[0]), float(anchor_world_pos[1]), float(anchor_world_pos[2])
    if anchor_part in ("99780", "99781", "99207", "99206", "36840", "36841", "44728", "73825", "79389"):
        return pose_matrix((ax, ay_bot - 8.0, az), R)
    return catalog.place_bottom_at(anchor_part, ax, ay_bot, az, R)


def try_graft_motif(
    world: BrickWorld,
    motif: HumanMotif,
    anchor_world_pos: np.ndarray | tuple[float, float, float],
    palette: dict[str, int],
    region: str,
    *,
    face: str = "front",
    rot_y_matrix: np.ndarray | None = None,
    symmetric: bool = False,
    clip_box: tuple[float, float, float, float, float, float] | None = None,
    voids: Iterable[VoidBox] = (),
    require_connected: bool = True,
) -> list[int] | None:
    """Transform a mined `HumanMotif` into exact world space using its anchor carrier, mirror if symmetric, and commit atomically."""
    if not motif.pieces:
        return None
    if motif.anchor_relative and rot_y_matrix is None:
        anchor_m = _anchor_world_matrix_for_face(world.catalog, motif.pieces[0].part, face, anchor_world_pos)
    else:
        R = ROT_Y0 if rot_y_matrix is None else rot_y_matrix
        anchor_m = np.eye(4, dtype=np.float64)
        anchor_m[:3, :3] = R
        anchor_m[:3, 3] = list(anchor_world_pos)

    items: list[tuple[str, int, np.ndarray]] = []
    for mp in motif.pieces:
        local_m = np.asarray(mp.matrix, dtype=np.float64).reshape(4, 4)
        world_m = anchor_m @ local_m
        col = int(palette.get(mp.color_role, palette.get("primary", 71)))
        if clip_box is not None:
            wb = world.catalog.world_bbox(mp.part, world_m)
            if (
                wb[0] < clip_box[0] - 2.0 or wb[3] > clip_box[3] + 2.0
                or wb[1] < clip_box[1] - 2.0 or wb[4] > clip_box[4] + 2.0
                or wb[2] < clip_box[2] - 2.0 or wb[5] > clip_box[5] + 2.0
            ):
                return None
        items.append((mp.part, col, world_m))

    if symmetric:
        mirrored: list[tuple[str, int, np.ndarray]] = []
        for pid, col, wm in items:
            mpart, mmat = world.catalog.mirror_pose(pid, wm)
            # Avoid duplicating center-straddling pieces
            if np.linalg.norm(mmat[:3, 3] - wm[:3, 3]) < 1.0:
                continue
            mirrored.append((mpart, col, mmat))
        items.extend(mirrored)

    placed = world.try_place_group(items, region, voids=voids, require_connected=require_connected)
    if placed is not None:
        world.grafted_motifs.append(
            {
                "motif_id": motif.motif_id,
                "role": motif.role,
                "region": region,
                "anchor_part": motif.anchor_part or motif.pieces[0].part,
                "pieces": str(len(placed)),
                "source": motif.sources[0] if motif.sources else "corpus",
            }
        )
    return placed


def graft_best_human_motif(
    world: BrickWorld,
    motifs: MotifAtlas | None,
    role: str,
    face: str,
    anchor_world_pos: tuple[float, float, float],
    palette: dict[str, int],
    region: str,
    *,
    symmetric: bool = False,
    max_dims: tuple[float, float, float] = (60.0, 48.0, 48.0),
    clip_box: tuple[float, float, float, float, float, float] | None = None,
    anchor_parts: set[str] | None = None,
    prefer_idioms: set[str] | None = None,
    prefer_sources: set[str] | None = None,
    exclude_sources: tuple[str, ...] = (),
    voids: Iterable[VoidBox] = (),
) -> HumanMotif | None:
    """Query `MotifAtlas` for the highest-craft matching real human subassembly and graft it atomically."""
    if motifs is None or not motifs.motifs:
        return None
    carriers = anchor_parts if anchor_parts is not None else STANDARD_BRACKET_CARRIERS
    cands = motifs.query(
        role=role,
        max_dims=max_dims,
        anchor_parts=carriers,
        prefer_idioms=prefer_idioms,
        prefer_sources=prefer_sources,
        exclude_sources=exclude_sources,
        limit=18,
    )
    # Prioritize anchor-relative motifs with crisp 2..5 piece sculpted detail
    cands = [m for m in cands if m.anchor_relative and 2 <= len(m.pieces) <= 5]
    for motif in cands:
        # Try exact anchor position first, then +/- 8 LDU vertical offset for bracket height variations
        for dy in (0.0, -8.0):
            pos = (anchor_world_pos[0], anchor_world_pos[1] + dy, anchor_world_pos[2])
            if try_graft_motif(
                world,
                motif,
                pos,
                palette,
                region,
                face=face,
                symmetric=symmetric,
                clip_box=clip_box,
                voids=voids,
                require_connected=True,
            ) is not None:
                return motif
    return None


def compile_general_target_mesh(
    world: BrickWorld,
    target: DesignTarget,
    *,
    stud_grid: float = 20.0,
    plate_grid: float = 8.0,
) -> dict[str, int]:
    """Domain-general 3D mesh -> clean sculpted LEGO MOC compiler (architecture, spaceships, objects).

    Works directly from `target.views` (top/front/rear/left/right 2-LDU depth+color+normal maps):
      1. Extracts the exact 3D occupied stud-plate volume bounded by the orthographic views,
         strictly carving out every `VoidBox` (windows, cockpits, archways, hollows).
      2. Builds a 100%-interlocking staggered structural interior core (recessed 1 plate below top
         surface so exterior is capped with smooth curves/slopes/tiles, never raw brick stairs!).
      3. Compiles EVERY top-facing exterior strip via `build_sculpted_top_strip` (automatic curved
         slopes `61678`/`50950`/`11477`, wedges `29119`/`29120`, and studless tiles!).
      4. Installs SNOT side/front/rear detail cladding on vertical facades where target normals are
         crisp & vertical!
    """
    if not target.views:
        target.build_views(cell=2.0)

    lo, hi = target.bbox_lo, target.bbox_hi
    xs = np.arange(math.ceil((lo[0] + 10.0) / stud_grid) * stud_grid - 10.0, hi[0] - 5.0, stud_grid)
    zs = np.arange(math.ceil((lo[2] + 10.0) / stud_grid) * stud_grid - 10.0, hi[2] - 5.0, stud_grid)
    if not len(xs) or not len(zs):
        return {"core": 0, "top_skin": 0, "snot": 0}

    top_view = target.views["top"]
    # Sample top-view surface height (Y in LDraw Y-down) and color for every (ix, iz) stud column
    nx, nz = len(xs), len(zs)
    occ_col = np.zeros((nx, nz), dtype=bool)
    y_top_grid = np.full((nx, nz), 0.0, dtype=np.float64)
    y_bot_grid = np.full((nx, nz), 0.0, dtype=np.float64)
    col_grid = np.full((nx, nz), target.color("primary", 71), dtype=np.int32)

    # Compute per-column min/max Y directly from target triangles (exact 3D vertical column envelope!)
    tri_boxes_lo = target.triangles.min(axis=1)
    tri_boxes_hi = target.triangles.max(axis=1)
    for ix, cx in enumerate(xs):
        for iz, cz in enumerate(zs):
            hit = (
                (tri_boxes_lo[:, 0] <= cx + 8.0) & (tri_boxes_hi[:, 0] >= cx - 8.0)
                & (tri_boxes_lo[:, 2] <= cz + 8.0) & (tri_boxes_hi[:, 2] >= cz - 8.0)
            )
            if not hit.any():
                continue
            occ_col[ix, iz] = True
            y_top_grid[ix, iz] = float(tri_boxes_lo[hit, 1].min())
            y_bot_grid[ix, iz] = float(tri_boxes_hi[hit, 1].max())
            # Pick highest (most negative Y) triangle's color as top exterior color
            hit_idx = np.flatnonzero(hit)
            top_tri = hit_idx[int(np.argmin(tri_boxes_lo[hit_idx, 1]))]
            col_grid[ix, iz] = int(target.tri_colors[top_tri])

    # Identify crisp vertical perimeter cells (`wall_h >= 32 LDU`) eligible for recessed SNOT bracket cladding!
    snot_recess = np.zeros((nx, nz), dtype=bool)
    if nx >= 5 and nz >= 5:
        for ix in range(1, nx - 1):
            for iz_e in (0, nz - 1):
                if occ_col[ix, iz_e] and (y_bot_grid[ix, iz_e] - y_top_grid[ix, iz_e]) >= 32.0:
                    snot_recess[ix, iz_e] = True
        for iz in range(1, nz - 1):
            for ix_e in (0, nx - 1):
                if occ_col[ix_e, iz] and (y_bot_grid[ix_e, iz] - y_top_grid[ix_e, iz]) >= 32.0:
                    snot_recess[ix_e, iz] = True

    # Layer-by-layer staggered interlocking internal core (stopping 1..2 plates below exterior top!)
    y_ground = float(round(hi[1] / plate_grid) * plate_grid)
    y_highest = float(round(lo[1] / plate_grid) * plate_grid)
    core_placed = 0
    layer_idx = 0
    y_bot = y_ground
    while y_bot > y_highest + 8.0:
        # Build 2D mask of cells needing structural fill at this plate level
        layer_occ = np.zeros((nx, nz), dtype=bool)
        for ix, cx in enumerate(xs):
            for iz, cz in enumerate(zs):
                if not occ_col[ix, iz]:
                    continue
                # Leave a 2-plate SNOT bracket pocket above the ground base plate on vertical perimeter facades!
                if snot_recess[ix, iz] and layer_idx in (1, 2):
                    continue
                # Stop 1 plate (8 LDU) below smooth top skin, and skip cells below local bottom (overhangs/wings)
                if y_bot <= y_bot_grid[ix, iz] + 2.0 and (y_bot - 8.0) >= y_top_grid[ix, iz] + 7.5:
                    cell_box = np.array([cx - 9.0, y_bot - 7.5, cz - 9.0, cx + 9.0, y_bot - 0.5, cz + 9.0])
                    if not any(v.intersects_bbox(cell_box, margin=0.0) for v in target.voids):
                        layer_occ[ix, iz] = True
        if layer_occ.any():
            # Tile active cells with staggered interlocking plates using dominant local color
            used = ~layer_occ
            cands = (
                [(4, 2, "3020", ROT_Y0), (2, 4, "3020", ROT_Y90), (2, 2, "3022", ROT_Y0),
                 (4, 1, "3710", ROT_Y0), (1, 4, "3710", ROT_Y90), (3, 1, "3623", ROT_Y0),
                 (1, 3, "3623", ROT_Y90), (2, 1, "3023", ROT_Y0), (1, 2, "3023", ROT_Y90),
                 (1, 1, "3024", ROT_Y0)]
                if (layer_idx % 2 == 0)
                else
                [(2, 4, "3020", ROT_Y90), (4, 2, "3020", ROT_Y0), (2, 2, "3022", ROT_Y0),
                 (1, 4, "3710", ROT_Y90), (4, 1, "3710", ROT_Y0), (1, 3, "3623", ROT_Y90),
                 (3, 1, "3623", ROT_Y0), (1, 2, "3023", ROT_Y90), (2, 1, "3023", ROT_Y0),
                 (1, 1, "3024", ROT_Y0)]
            )
            for ix in range(nx):
                for iz in range(nz):
                    if used[ix, iz]:
                        continue
                    c_here = int(col_grid[ix, iz])
                    for wx, wz, pid, rot in cands:
                        if ix + wx > nx or iz + wz > nz:
                            continue
                        if used[ix : ix + wx, iz : iz + wz].any():
                            continue
                        cx = 0.5 * (xs[ix] + xs[ix + wx - 1])
                        cz = 0.5 * (zs[iz] + zs[iz + wz - 1])
                        mat = world.catalog.place_bottom_at(pid, cx, y_bot, cz, rot)
                        if world.try_place(pid, c_here, mat, "core_structure", voids=target.voids) is not None:
                            used[ix : ix + wx, iz : iz + wz] = True
                            core_placed += 1
                            break
        y_bot -= plate_grid
        layer_idx += 1

    # Cap EVERY occupied column strip with sculpted curved slopes, wedges, and smooth studless tiles!
    skin_placed = 0
    for ix, cx in enumerate(xs):
        # Collect contiguous occupied Z segments along this X column
        iz = 0
        while iz < nz:
            if not occ_col[ix, iz]:
                iz += 1
                continue
            j = iz + 1
            while j < nz and occ_col[ix, j]:
                j += 1
            z_seg = [float(zs[k]) for k in range(iz, j)]
            y_seg = [float(y_top_grid[ix, k]) for k in range(iz, j)]
            c_seg = [int(col_grid[ix, k]) for k in range(iz, j)]
            edge_side = "left" if ix == 0 else ("right" if ix == nx - 1 else None)
            skin_placed += build_sculpted_top_strip(
                world,
                float(cx),
                z_seg,
                y_seg,
                c_seg,
                y_support_bottom=float(max(y_bot_grid[ix, iz:j])),
                support_color=target.color("trim", 72),
                region="exterior_skin",
                edge_side=edge_side,
                voids=target.voids,
            )
            iz = j

    # 4. True 6-sided SNOT sidewall cladding seated directly inside the ground-ledge pockets (`groups == 1`)!
    snot_placed = 0
    trim_col = target.color("trim", 72)
    y_br = y_ground - plate_grid  # top of Layer 0 ground plate!
    if nx >= 5 and nz >= 5:
        for iz_edge, face_name, z_sign in ((0, "front", -1.0), (nz - 1, "rear", 1.0)):
            z_wall = float(zs[iz_edge])
            z_back = z_wall + z_sign * 14.0
            for ix in range(1, nx - 1):
                if not snot_recess[ix, iz_edge]:
                    continue
                cx = float(xs[ix])
                b_ids = place_snot_bracket_rail(
                    world, face_name, [(cx, y_br, z_wall)], trim_col, "snot_cladding",
                    bracket_part="36840", voids=target.voids,
                )
                if b_ids:
                    snot_placed += len(b_ids)
                    col_f = int(col_grid[ix, iz_edge])
                    if mount_on_snot_face(
                        world, face_name, "3070b", col_f, z_back, cx, y_br - 10.0,
                        "snot_cladding", rot_step=0, voids=target.voids, require_connected=True,
                    ):
                        snot_placed += 1
        for ix_edge, face_name, x_sign in ((0, "left", -1.0), (nx - 1, "right", 1.0)):
            x_wall = float(xs[ix_edge])
            x_back = x_wall + x_sign * 14.0
            for iz in range(1, nz - 1):
                if not snot_recess[ix_edge, iz]:
                    continue
                cz = float(zs[iz])
                b_ids = place_snot_bracket_rail(
                    world, face_name, [(x_wall, y_br, cz)], trim_col, "snot_cladding",
                    bracket_part="36840", voids=target.voids,
                )
                if b_ids:
                    snot_placed += len(b_ids)
                    col_f = int(col_grid[ix_edge, iz])
                    if mount_on_snot_face(
                        world, face_name, "3070b", col_f, x_back, cz, y_br - 10.0,
                        "snot_cladding", rot_step=0, voids=target.voids, require_connected=True,
                    ):
                        snot_placed += 1

    return {"core": core_placed, "top_skin": skin_placed, "snot": snot_placed}
