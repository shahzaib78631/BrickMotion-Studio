"""Lamborghini Countach LP400 at 1 stud = 120 mm (16 wide, 34 long), generated
from the blueprint section table (shape.py), not hand-placed coordinates.

Pipeline:
  1. shape.voxels(): body / glass cells from the measured side profile, plan,
     tumblehome, wheel wells, interior tub, lowered engine deck.
  2. Hollow shell: cells deeper than 2 studs from any surface are dropped
     (the floor stays solid), like a real MOC.
  3. Technic bricks are reserved first where the axles go through.
  4. packer.cover_layer() packs every layer with plates that bridge the
     plates below (running bond); packer.components() proves the whole
     structure is one piece before anything is placed.
  5. Tiles cover every upward face (studs hidden), grille tiles on the deck.
  6. Wheels: axle through the Technic bricks, 44292 rim, 44309 tyre (snapped).
  7. Native check + require_connected names any loose part.
"""
from __future__ import annotations

from collections import Counter

from . import shape as S
from . import skin as K
from . import panels as P
from .audit import require_connected
from .design import CarDesign
from .kit import CarKit
from .packer import PLATES, TILES, Rect, components, cover_layer, cover_sym
from ..bricklayer import BrickBuild

TECHNIC_BRICK = "3700"  # 1x2 with hole
AXLE = "3705"           # 4L
RIM = "44292"
TYRE = "44309"


def _hollow(vox: dict) -> dict:
    """Keep a 2-stud shell plus the 2-plate floor; drop the deep inside."""
    keep = {}
    for (ix, iy, iz), m in vox.items():
        if iy < S.FLOOR + 2 or m != "body":
            keep[(ix, iy, iz)] = m
            continue
        near_surface = any(
            (ix + dx, iy, iz + dz) not in vox
            for dx in range(-2, 3) for dz in range(-2, 3)
        ) or any((ix, iy + dy, iz) not in vox for dy in (1, 2))
        if near_surface:
            keep[(ix, iy, iz)] = m
    return keep


def _fill_gaps(vox: dict, max_gap: int = 2) -> dict:
    """Fill thin vertical gaps (<= max_gap plates) so nothing rests on a tile."""
    cols: dict = {}
    for (ix, iy, iz) in vox:
        cols.setdefault((ix, iz), []).append(iy)
    out = dict(vox)
    for (ix, iz), ys in cols.items():
        ys.sort()
        for a, b2 in zip(ys, ys[1:]):
            if 1 < b2 - a <= max_gap + 1:
                for y in range(a + 1, b2):
                    out[(ix, y, iz)] = "body"
    return out


def plan(d: CarDesign, exclude: frozenset = frozenset()) -> tuple[list[Rect], list[tuple[int, int]]]:
    vox = _hollow(_fill_gaps(S.voxels()))
    for c in exclude:
        vox.pop(c, None)
    skin_cells = K.skin_cells(vox)
    carriers = K.carriers(vox, skin_cells)
    vox = K.carve(vox, skin_cells)
    parts: list[Rect] = []
    occ: dict = {}
    edges: list[tuple[int, int]] = []

    def add(r: Rect) -> None:
        r.pid = len(parts)
        parts.append(r)
        for (ix, iz) in r.cells:
            for yy in range(r.y, r.y + r.h):
                occ[(ix, yy, iz)] = r.pid

    # axle carriers: Technic 1x2 brick, hole along x, hole centre at AXLE_Y
    y_tb = int(S.AXLE_Y - 1.75)
    for az in (S.AF, S.AR):
        for ix in (3, -4):
            r = Rect(ix, az - 1, 1, 2, y_tb, h=3, part=TECHNIC_BRICK, color=72, kind="technic")
            r.cells = [(ix, az - 1), (ix, az)]
            add(r)

    # panel hinge bases (3937, 1x2 along x), reserved so nothing is tiled there.
    # base turned 180 -> the top descends toward +z (hood); unturned -> toward -z (deck)
    for kind, z0, y0, rot in (("hinge_hood", S.HOOD_Z0, S.HOOD_HINGE_Y, 180),
                              ("hinge_deck", S.DECK_Z0, S.DECK_HINGE_Y, 0)):
        for hx in HINGE_X:
            r = Rect(hx - 1, z0, 2, 1, y0, h=3, part="3937", color=72, kind=kind, rot=rot)
            r.cells = [(hx - 1, z0), (hx, z0)]
            add(r)

    # side-glass hinge bases on the door tops (1x2 along z): right turned 270, left 90
    for z0 in GLASS_HINGE_Z:
        for side, ix, rot in ((1, 6, 270), (-1, -7, 90)):
            r = Rect(ix, z0, 1, 2, S.BELT - 1, h=3, part="3937", color=72, kind=f"hinge_glass{side}", rot=rot)
            r.cells = [(ix, z0), (ix, z0 + 1)]
            add(r)

    # SNOT carriers (right side, then their mirror) reserved in the core
    carrier_pid = {}
    for j, c in enumerate(carriers):
        add(c)
        carrier_pid[(1, j)] = c.pid
        m = Rect(-1 - c.ix, c.iz, 1, 1, c.y, h=3, part=c.part, color=c.color, kind="carrier", rot=90)
        m.cells = [(-1 - c.ix, c.iz)]
        add(m)
        carrier_pid[(-1, j)] = m.pid

    ys = sorted({k[1] for k in vox})
    for y in ys:
        below = {(ix, iz): occ[(ix, y - 1, iz)] for (ix, yy, iz) in occ if yy == y - 1}
        for mat in ("body", "glass"):
            cells = {(ix, iz) for (ix, yy, iz), m in vox.items() if yy == y and m == mat and (ix, y, iz) not in occ}
            if not cells:
                continue
            for r in cover_sym(cells, y, below, PLATES, prefer_x=(y % 2 == 0), tie_centre=(y % 2 == 0)):
                r.part = PLATES[tuple(sorted((r.w, r.l)))]
                r.color = _color(r, mat)
                add(r)

    # tiles on every upward face of the body
    tops: dict = {}
    for (ix, yy, iz), pid in occ.items():
        if parts[pid].kind != "plate" or parts[pid].color == 40:
            continue
        if (ix, yy + 1, iz) not in occ and (ix, yy + 1, iz) not in vox and yy + 1 == parts[pid].y + 1:
            tops.setdefault(yy + 1, set()).add((ix, iz))
    for y, cells in sorted(tops.items()):
        below = {(ix, iz): occ[(ix, y - 1, iz)] for (ix, iz) in cells}
        for r in cover_sym(cells, y, below, TILES, prefer_x=(y % 2 == 0), tie_centre=False, bridge_w=0.0):
            r.part = TILES[tuple(sorted((r.w, r.l)))]
            r.color = parts[below[r.cells[0]]].color
            r.kind = "tile"
            add(r)

    # side skin: same panels on both sides, linked by explicit stud edges
    plates, tiles, sk_edges, _ = K.panels_connected(skin_cells, carriers, body=4)
    for side in (1, -1):
        pid_p, pid_t = [], []
        for r in plates:
            q = Rect(r.ix, r.iz, r.w, r.l, r.y, part=r.part, color=r.color, kind=r.kind)
            q.side = side
            q.pid = len(parts); parts.append(q); pid_p.append(q.pid)
        for r in tiles:
            q = Rect(r.ix, r.iz, r.w, r.l, r.y, part=r.part, color=r.color, kind=r.kind)
            q.side = side
            q.pid = len(parts); parts.append(q); pid_t.append(q.pid)
        for kind_a, i, kind_b, j in sk_edges:
            if kind_a == "p":
                edges.append((pid_p[i], carrier_pid[(side, j)]))
            else:
                edges.append((pid_t[i], pid_p[j]))
    return parts, edges


def _color(r: Rect, mat: str) -> int:
    if r.y < S.FLOOR + 2:
        return 0   # black floor pan
    if r.y < 6 and (abs(r.ix) >= 6 or abs(r.ix + r.w) >= 6):
        return 0   # black sills
    inside = r.ix >= -S.CABIN_HALF and r.ix + r.w <= S.CABIN_HALF
    if inside and S.CABIN_Z[0] <= r.iz and r.iz + r.l <= S.CABIN_Z[1] + 1:
        return 0   # interior: dash, tub
    return 4


HINGE_X = (-4, 0, 4)  # hinge base centres (hood and deck)
GLASS_HINGE_Z = (-7, -2, 2)
GLASS_Z = (-7, 9)
GLASS = 40           # trans black


def place_hood(b: BrickBuild, parts: list[Rect], entries: dict, d: CarDesign) -> None:
    """Hood + windscreen: ONE rigid panel at 22.5 deg — the Countach wedge line.
    Ahead of the hinge row it is the red hood (full width, chamfered nose
    corners: 26601 + 27263); behind it, rising, the windscreen between
    1-stud A-pillars. Glass = trans-black tiles on black plates."""
    body = d.body_color
    nose = S.HOOD_Z0 + 8          # last hood row

    def items(mounts, probe, scratch):
        hood = {(ix, iz) for ix in range(-8, 8) for iz in range(S.HOOD_Z0, nose + 1)}
        corners = {(-8, nose - 1), (-7, nose - 1), (-8, nose), (-7, nose),
                   (6, nose - 1), (7, nose - 1), (6, nose), (7, nose)}
        cut = {(-8, nose), (7, nose)}            # half-covered by the chamfer tile, no plate
        ws_glass, ws_red = set(), set()
        for iz in range(S.HOOD_Z0 - 4, S.HOOD_Z0):
            ws_glass |= {(ix, iz) for ix in range(-5, 5)}
            ws_red |= {(-6, iz), (5, iz)}
        g_plates = ws_glass | {(ix, iz) for ix in range(-5, 5) for iz in (S.HOOD_Z0, S.HOOD_Z0 + 1)}
        r_plates = (hood | ws_red) - g_plates - cut
        extras = [("27263", body, cx, nose, P.chamfer_yaw(scratch, "27263", (sx, 1)), 1)
                  for sx, cx in ((-1, -7.0), (1, 7.0))]
        return P.pack(mounts, [(g_plates, 0), (r_plates, body)],
                      [(ws_glass, GLASS, False), (ws_red, body, False), (hood - corners, body, False)], extras)

    bases = [entries[r.pid] for r in parts if r.kind == "hinge_hood"]
    P.hinged_panel(b, bases, S.HOOD_TILT, "+z", S.HOOD_HINGE_Y + 3.0, items, "hood")


def place_deck(b: BrickBuild, parts: list[Rect], entries: dict, d: CarDesign) -> None:
    """Engine cover at 15 deg toward the tail, between the air boxes: black louvres (2412b)."""
    body = d.body_color

    def items(mounts, probe, scratch):
        cells = probe.free({(ix, iz) for ix in range(-5, 5) for iz in range(S.DECK_Z0 - 7, S.DECK_Z0 + 2)})
        louvre = {(ix, iz) for ix in range(-4, 4) for iz in range(S.DECK_Z0 - 6, S.DECK_Z0)} & cells
        return P.pack(mounts, [(cells, body)], [(louvre, 0, True), (cells - louvre, body, False)])

    bases = [entries[r.pid] for r in parts if r.kind == "hinge_deck"]
    P.hinged_panel(b, bases, S.DECK_TILT, "-z", S.DECK_HINGE_Y + 3.0, items, "deck")


def place_side_glass(b: BrickBuild, parts: list[Rect], entries: dict, d: CarDesign) -> None:
    """Side windows: trans-black tiles on black plates, leaning in 22.5 deg (hinge at
    67.5) — the tumblehome. The front edge follows the A-pillar: cells that would
    hit the windscreen panel are probed out."""
    for side in (1, -1):
        def items(mounts, probe, scratch, side=side):
            xs = (5, 6) if side > 0 else (-7, -6)
            cells = probe.free({(ix, iz) for ix in xs for iz in range(GLASS_Z[0], GLASS_Z[1])})
            # a cell is only kept if its row partner is too (no lone tiles)
            cells = {c for c in cells if (xs[0] if c[0] == xs[1] else xs[1], c[1]) in cells or c in mounts}
            return P.pack(mounts, [(cells, 0)], [(cells, GLASS, False)])
        bases = [entries[r.pid] for r in parts if r.kind == f"hinge_glass{side}"]
        P.hinged_panel(b, bases, 67.5, "+x" if side > 0 else "-x", S.BELT + 2.0, items,
                       f"glass{side}", overhang="-x" if side > 0 else "+x")


def build_countach(b: BrickBuild, d: CarDesign, k: CarKit) -> None:
    exclude: set = set()
    for _ in range(5):
        parts, edges = plan(d, frozenset(exclude))
        comps = components(parts, edges)
        if len(comps) == 1:
            break
        # prune: cells of every core part outside the main piece are dropped, then re-pack
        for g in comps[1:]:
            for i in g:
                r = parts[i]
                if r.kind in ("plate", "tile"):
                    for (ix, iz) in r.cells:
                        exclude.add((ix, r.y, iz))
    if len(comps) > 1:
        loose = [parts[i] for g in comps[1:] for i in g]
        desc = "; ".join(f"{p.part}@({p.x},{p.y},{p.z})" for p in loose[:20])
        raise RuntimeError(f"packer plan has {len(comps)} pieces; loose: {desc}")
    print("plan:", len(parts), "parts", Counter(p.kind for p in parts), flush=True)

    entries = {}
    for r in parts:
        b.step(f"layer_{r.y:02d}")
        if r.kind in ("skin_plate", "skin_tile"):
            entries[r.pid] = K.place_panel(b, r, r.side, "plate" if r.kind == "skin_plate" else "tile")
        else:
            entries[r.pid] = b.place(r.part, r.color, x=r.x, y=r.y, z=r.z, yaw=r.yaw, tag=r.kind)

    b.step("hood")
    place_hood(b, parts, entries, d)

    b.step("deck")
    place_deck(b, parts, entries, d)

    b.step("side glass")
    place_side_glass(b, parts, entries, d)

    b.step("wheels")
    for r in parts:
        if r.kind != "technic":
            continue
        side = 1 if r.ix >= 0 else -1
        ax = b.snap(AXLE, 0, on=entries[r.pid], kind="technic", near=(side * 5.5, S.AXLE_Y, r.z))
        rim = b.snap(RIM, 71, on=ax, kind="technic", near=(side * 6.6, S.AXLE_Y, r.z))
        b.snap(TYRE, 0, on=rim, kind="non_stud", near=(side * 6.6, S.AXLE_Y, r.z))
    require_connected(b, "countach")
