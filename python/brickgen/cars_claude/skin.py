"""SNOT side skin: smooth tiled body sides, the way real car MOCs are built.

Measured in the native checker (2026-12-05):
  - 87087 at yaw 270 has its side stud facing +x (yaw 90 -> -x). With the brick
    in core column x[6, 7] and bottom at layer y_b, the stud centre is y_b + 1.75.
  - A plate turned studs-out (place(..., studs_dir='+x', yaw=90)) is long along z;
    x=7.4 puts its body at x[7.0, 7.4]; a tile on it at x=7.8 -> x[7.4, 7.8].
  - Bands are 1 stud = 2.5 plates tall: band k covers y [Y0 + 2.5k, Y0 + 2.5(k+1)],
    Y0 = 3.5. Carriers sit on integer layers only for even k (y_b = 3 + 2.5k).

Two skin layers, like the core: sideways plates hung on carriers, then tiles
laid across the plate seams so every panel is locked to its neighbours.
"""
from __future__ import annotations

import math

from . import shape as S
from .packer import PLATES, TILES, Rect, cover_layer

Y0 = 3.5
BANDS = 7            # up to y = 21
CARRIER = "87087"
CORE_X = 6           # carrier column (cell ix)
SKIN_X = 7           # removed core column (cell ix) where the skin sits


def band_y(k: int) -> tuple[float, float]:
    return Y0 + 2.5 * k, Y0 + 2.5 * (k + 1)


def band_layers(k: int) -> range:
    lo, hi = band_y(k)
    return range(int(math.floor(lo)), int(math.ceil(hi)))


def skin_cells(vox: dict) -> set:
    """(k, iz) where the whole band is body at the outer column."""
    out = set()
    for iz in range(S.Z0, S.Z1):
        for k in range(BANDS):
            if all(vox.get((SKIN_X, y, iz)) == "body" for y in band_layers(k)):
                out.add((k, iz))
    return out


def colour(k: int, body: int) -> int:
    return 0 if k == 0 else body  # black sill band


def carve(vox: dict, cells: set) -> dict:
    """Remove the outer core column wherever the skin covers it (both sides)."""
    out = dict(vox)
    for (k, iz) in cells:
        for y in band_layers(k):
            out.pop((SKIN_X, y, iz), None)
            out.pop((-1 - SKIN_X, y, iz), None)
    # outer-column cells left hanging over the carved band are dropped
    for ix in (SKIN_X, -1 - SKIN_X):
        for iz in range(S.Z0, S.Z1):
            ys = sorted(y for (x, y, z) in out if x == ix and z == iz)
            for y in ys:
                if y > S.FLOOR and (ix, y - 1, iz) not in out:
                    out.pop((ix, y, iz), None)
    return out


def carriers(vox: dict, cells: set) -> list[Rect]:
    """87087 bricks in the core column, every other stud along z, on even bands."""
    out = []
    for (k, iz) in sorted(cells):
        if k % 2 or iz % 2:
            continue
        y_b = int(3 + 2.5 * k)
        if not all(vox.get((CORE_X, y, iz)) == "body" for y in range(y_b, y_b + 3)):
            continue
        r = Rect(CORE_X, iz, 1, 1, y_b, h=3, part=CARRIER, color=72, kind="carrier", rot=270)
        r.cells = [(CORE_X, iz)]
        r.band = k
        out.append(r)
    return out


def panels(cells: set, carrier_rects: list[Rect], body: int) -> tuple[list[Rect], list[Rect], list[tuple]]:
    """Plate layer + tile layer on the right side, and connection edges (a, b) by index:
    ('p', i, 'c', j) plate i on carrier j, ('t', i, 'p', j) tile i on plate j."""
    stud = {(c.band, c.iz): j for j, c in enumerate(carrier_rects)}
    plates = cover_layer(cells, 0, stud, PLATES, prefer_x=False, bridge_w=6.0)
    for r in plates:
        r.part = PLATES[tuple(sorted((r.w, r.l)))]
        r.color = colour(r.ix, body)
        r.kind = "skin_plate"
    under = {}
    for i, r in enumerate(plates):
        for c in r.cells:
            under[c] = i
    # the black sill band is tiled on its own so no tile straddles two colours
    sill = {c for c in cells if c[0] == 0}
    tiles = cover_layer(sill, 1, under, TILES, prefer_x=False, bridge_w=6.0)
    tiles += cover_layer(cells - sill, 1, under, TILES, prefer_x=True, bridge_w=6.0)
    for r in tiles:
        r.part = TILES[tuple(sorted((r.w, r.l)))]
        r.color = colour(r.ix, body)
        r.kind = "skin_tile"
    edges = []
    for i, r in enumerate(plates):
        for c in r.cells:
            if c in stud:
                edges.append(("p", i, "c", stud[c]))
    for i, r in enumerate(tiles):
        for j in {under[c] for c in r.cells}:
            edges.append(("t", i, "p", j))
    return plates, tiles, edges


def place_panel(b, r: Rect, side: int, layer: str):
    """r.ix = first band, r.w = bands tall, r.iz/r.l along z."""
    x = side * (7.4 if layer == "plate" else 7.8)
    y = band_y(r.ix)[0]
    yaw = 90 if r.l >= r.w else 0
    return b.place(r.part, r.color, x=x, y=y, z=r.z, yaw=yaw,
                   studs_dir="+x" if side > 0 else "-x", tag=r.kind)


def panels_connected(cells: set, carrier_rects: list[Rect], body: int):
    """panels(), repeated after dropping the cells of any panel that cannot reach a carrier."""
    from .packer import UF

    cells = set(cells)
    for _ in range(6):
        plates, tiles, edges = panels(cells, carrier_rects, body)
        uf = UF()
        for a, i, b2, j in edges:
            uf.union((a, i), (b2, j))
        anchored = {uf.find(("c", j)) for j in range(len(carrier_rects))}
        bad = set()
        for i, r in enumerate(plates):
            if uf.find(("p", i)) not in anchored:
                bad.update(r.cells)
        for i, r in enumerate(tiles):
            if uf.find(("t", i)) not in anchored:
                bad.update(r.cells)
        if not bad:
            return plates, tiles, edges, cells
        cells -= bad
    raise RuntimeError("skin: could not anchor every panel")
