"""Layer packer: voxel cells -> interlocking plates (running bond), with its own
connectivity check before anything is placed in the native world.

Each layer is covered greedily. A candidate plate scores for its area and,
above all, for how many distinct plates of the layer below it bridges, so seams
never line up. Odd layers prefer plates long in z, even layers long in x.
"""
from __future__ import annotations

from dataclasses import dataclass, field

PLATES = {
    (1, 1): "3024", (1, 2): "3023", (1, 3): "3623", (1, 4): "3710", (1, 6): "3666",
    (1, 8): "3460", (1, 10): "4477", (1, 12): "60479",
    (2, 2): "3022", (2, 3): "3021", (2, 4): "3020", (2, 6): "3795", (2, 8): "3034",
    (2, 10): "3832", (2, 12): "2445",
    (4, 4): "3031", (4, 6): "3032", (4, 8): "3035", (4, 10): "3030",
    (6, 6): "3958", (6, 8): "3036", (6, 10): "3033",
}
TILES = {
    (1, 1): "3070b", (1, 2): "3069b", (1, 3): "63864", (1, 4): "2431", (1, 6): "6636",
    (1, 8): "4162", (2, 2): "3068b", (2, 4): "87079", (2, 6): "69729",
}


@dataclass
class Rect:
    ix: int
    iz: int
    w: int  # size along x
    l: int  # size along z
    y: int
    h: int = 1  # height in plates
    part: str = ""
    color: int = 4
    kind: str = "plate"
    pid: int = -1
    cells: list = field(default_factory=list)
    rot: int | None = None  # explicit yaw for non-rectangular parts (slopes)

    @property
    def x(self) -> float:
        return self.ix + self.w / 2.0

    @property
    def z(self) -> float:
        return self.iz + self.l / 2.0

    @property
    def yaw(self) -> int:
        if self.rot is not None:
            return self.rot
        return 0 if self.w >= self.l else 90


def cover_layer(cells: set, y: int, below: dict, sizes: dict, prefer_x: bool, bridge_w: float = 4.0) -> list[Rect]:
    """Cover `cells` ({(ix, iz)}) with rectangles from `sizes`; `below` maps (ix, iz) -> part id."""
    left = set(cells)
    # unsupported cells first, so they can still grab a plate reaching solid ground
    order = sorted(left, key=(lambda c: (c in below, c[1], c[0])) if prefer_x else (lambda c: (c in below, c[0], c[1])))
    out: list[Rect] = []
    for c in order:
        if c not in left:
            continue
        best, best_s = None, -1e9
        for (a, b2) in sizes:
            for (w, l) in {(a, b2), (b2, a)}:
                # every placement of a w x l rect that contains c and lies in `left`
                for ox in range(w):
                    for oz in range(l):
                        x0, z0 = c[0] - ox, c[1] - oz
                        cs = [(x0 + i, z0 + j) for i in range(w) for j in range(l)]
                        if not all(q in left for q in cs):
                            continue
                        under = {below[q] for q in cs if q in below}
                        s = len(cs) + bridge_w * len(under)
                        if (w > l) == prefer_x and w != l:
                            s += 1.5
                        if not under and below:
                            s -= 50  # floating
                        if s > best_s:
                            best, best_s = (x0, z0, w, l, cs), s
        x0, z0, w, l, cs = best
        out.append(Rect(x0, z0, w, l, y, cells=cs))
        left.difference_update(cs)
    return out


class UF:
    def __init__(self):
        self.p = {}

    def find(self, a):
        self.p.setdefault(a, a)
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a, b):
        self.p[self.find(a)] = self.find(b)


def components(parts: list[Rect], extra_edges: list[tuple[int, int]] = ()) -> list[list[int]]:
    """Parts connect when one sits directly on another (shared column, adjacent layers)."""
    top = {}     # (ix, y_top, iz) -> pid   : cell just above a part's top
    bottom = {}  # (ix, y_bottom, iz) -> pid
    uf = UF()
    for r in parts:
        uf.find(r.pid)
        for (ix, iz) in r.cells:
            if r.kind in ("tile", "slope"):
                bottom.setdefault((ix, r.y, iz), []).append(r.pid)
                continue  # smooth top: nothing above a tile connects to it
            top.setdefault((ix, r.y + r.h, iz), []).append(r.pid)
            bottom.setdefault((ix, r.y, iz), []).append(r.pid)
    for k, ids in bottom.items():
        for a in ids:
            for b in top.get(k, []):
                uf.union(a, b)
    for a, b in extra_edges:
        uf.union(a, b)
    groups = {}
    for r in parts:
        groups.setdefault(uf.find(r.pid), []).append(r.pid)
    return sorted(groups.values(), key=len, reverse=True)


def mirror(r: Rect) -> Rect:
    """Mirror across x = 0: cell ix -> -1 - ix."""
    m = Rect(-r.ix - r.w, r.iz, r.w, r.l, r.y, r.h, r.part, r.color, r.kind)
    m.cells = [(-1 - ix, iz) for (ix, iz) in r.cells]
    return m


def cover_sym(cells: set, y: int, below: dict, sizes: dict, prefer_x: bool,
              tie_centre: bool, bridge_w: float = 4.0) -> list[Rect]:
    """Symmetric cover. With tie_centre, the centre strip (ix -1, 0) gets 2-wide plates
    straddling x=0 so the two mirrored halves are locked together on this layer."""
    out: list[Rect] = []
    left = set(cells)
    if tie_centre:
        strip = {(0, iz) for (ix, iz) in left if ix == 0 and (-1, iz) in left}
        one_wide = {k: v for k, v in sizes.items() if k[0] == 1 or k[1] == 1}
        sub_below = {(0, iz): below[(0, iz)] for (_, iz) in strip if (0, iz) in below}
        for r in cover_layer(strip, y, sub_below, {(1, n): None for (a, n) in one_wide if a == 1}, prefer_x=False, bridge_w=bridge_w):
            two = Rect(-1, r.iz, 2, r.l, y)
            two.cells = [(ix, iz) for ix in (-1, 0) for (_, iz) in r.cells]
            if tuple(sorted((two.w, two.l))) in sizes:
                out.append(two)
                left.difference_update(two.cells)
    right = {c for c in left if c[0] >= 0}
    for r in cover_layer(right, y, below, sizes, prefer_x=prefer_x, bridge_w=bridge_w):
        out.append(r)
        out.append(mirror(r))
    return out
