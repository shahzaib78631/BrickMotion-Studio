"""Generate local part assemblies and combine them in increasing cost order."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from heapq import heappop, heappush
from itertools import product

from forge.brick_sdk import ForgeClient
from vehicle_builder.spec import Fascia, Feature, Fixed, IDENTITY, Panel, Placement, Rotation, Vec

PLATES = {
    (1, 1): "3024", (2, 1): "3023", (3, 1): "3623", (4, 1): "3710",
    (6, 1): "3666", (8, 1): "3460", (2, 2): "3022", (3, 2): "3021",
    (4, 2): "3020", (6, 2): "3795", (8, 2): "3034", (4, 4): "3031",
    (6, 4): "3032", (8, 4): "3035",
}
TILES = {
    (1, 1): "3070b", (2, 1): "3069b", (3, 1): "63864", (4, 1): "2431",
    (6, 1): "6636", (8, 1): "4162", (2, 2): "3068b", (4, 2): "87079",
    (6, 2): "69729",
}
FACES = {part: nx for (nx, nz), part in TILES.items() if nz == 1} | {"2412b": 2}
CARRIERS = ("99780", "36840", "99781", "36841", "99207", "73825", "79389", "41682", "87087")
YAW = (0, 0, 1, 0, 1, 0, -1, 0, 0)
REVERSE = (-1, 0, 0, 0, 1, 0, 0, 0, -1)
FRONT_FACE = (1, 0, 0, 0, 0, -1, 0, 1, 0)
UP = (0, -1, 0)
PROPOSALS_PER_FEATURE = 8


@dataclass(frozen=True)
class Candidate:
    feature: str
    pieces: tuple[Placement, ...]
    cost: int
    metrics: dict[str, int]


def rotate(matrix: Rotation, vec: Vec) -> Vec:
    x, y, z = vec
    a, b, c, d, e, f, g, h, i = matrix
    return a*x + b*y + c*z, d*x + e*y + f*z, g*x + h*y + i*z


def multiply(a: Rotation, b: Rotation) -> Rotation:
    return tuple(sum(a[r + j] * b[j * 3 + c] for j in range(3))
                 for r in (0, 3, 6) for c in range(3))


def add(a: Vec, b: Vec) -> Vec:
    return a[0] + b[0], a[1] + b[1], a[2] + b[2]


class Catalogue:
    def __init__(self, forge: ForgeClient, forbidden: set[str] | None = None):
        self.forge = forge
        self.forbidden = forbidden or set()

    def allows(self, part: str, colour: int) -> bool:
        return part not in self.forbidden and colour in self.forge.part_info(part)["legal_colours"]

    def ports(self, part: str, matrix: Rotation, gender: str, axis: Vec) -> set[Vec]:
        return {
            rotate(matrix, tuple(map(int, c["at"])))
            for c in self.forge.part_info(part)["connectors"]
            if c["kind"] == "cyl" and c["radius"] == 6 and c["gender"] == gender
            and rotate(matrix, tuple(c["axis"])) == axis
            and all(int(x) == x for x in c["at"])
        }


def panel_options(feature: Panel, catalogue: Catalogue) -> list[Candidate]:
    width, depth = feature.size
    options = []
    for (nx, nz), part in (TILES if feature.finish == "tile" else PLATES).items():
        if not catalogue.allows(part, feature.colour):
            continue
        options.append((nx, nz, part, feature.rotation))
        if nx != nz:
            options.append((nz, nx, part, multiply(feature.rotation, YAW)))

    full = (1 << (width * depth)) - 1

    @lru_cache
    def cover(used: int) -> tuple[tuple[Placement, ...], ...]:
        if used == full:
            return ((),)
        remaining = full ^ used
        first = (remaining & -remaining).bit_length() - 1
        x, z = first % width, first // width
        results = []
        for w, d, part, matrix in options:
            if x + w > width or z + d > depth:
                continue
            mask = sum(1 << ((z + dz) * width + x + dx) for dx, dz in product(range(w), range(d)))
            if used & mask:
                continue
            offset = 20*x + 10*(w-1), -8, 20*z + 10*(d-1)
            piece = Placement(part, feature.colour, add(feature.first, rotate(feature.rotation, offset)), matrix)
            results.extend((piece, *tail) for tail in cover(used | mask))
        return tuple(sorted(results, key=len)[:PROPOSALS_PER_FEATURE])

    return [Candidate(feature.name, pieces, len(pieces), {}) for pieces in cover(0)]


def fascia_options(feature: Fascia, catalogue: Catalogue) -> list[Candidate]:
    x0, y0, z0 = feature.first
    anchors = [x0 + i*20 for i in range(feature.width)]
    axis = 0, 0, feature.direction
    facing = REVERSE if feature.direction == 1 else IDENTITY
    face = multiply(facing, FRONT_FACE)
    anchor_set = set(anchors)

    # Index each directly mounted carrier by the ports it can produce in a
    # common vertical plane. The target uses the origin of the visible tile.
    carriers = defaultdict(set)
    outward_count: dict[Placement, int] = {}
    for part in CARRIERS:
        if not catalogue.allows(part, feature.carrier_colour):
            continue
        inputs = catalogue.ports(part, facing, "F", UP)
        outputs = catalogue.ports(part, facing, "M", axis)
        for (ax, ay, az), x in product(inputs, anchors):
            t = x - ax, y0 - ay, z0 - az
            occupied = frozenset(i + t[0] for i, j, k in inputs
                                 if (j + t[1], k + t[2]) == (y0, z0) and (i + t[0] - x0) % 20 == 0)
            if not occupied <= anchor_set:
                continue
            ports = defaultdict(set)
            for i, j, k in outputs:
                if i + t[0] in anchors:
                    ports[j + t[1], k + t[2]].add(i + t[0])
            piece = Placement(part, feature.carrier_colour, t, facing)
            outward_count[piece] = len(outputs)
            for yz, xs in ports.items():
                carriers[yz].add((piece, occupied, frozenset(xs)))

    # Tile backing ports must span every requested grille stud in the row.
    strips = [[] for _ in range(feature.width + 1)]
    strips[feature.width] = [()]
    for start in range(feature.width - 1, -1, -1):
        for part in feature.surface:
            if part not in FACES:
                raise ValueError(f"{feature.name}: unsupported fascia surface part {part}")
            span = FACES[part]
            if start + span > feature.width or not catalogue.allows(part, feature.colour):
                continue
            required = {(20*i - 10*(span-1), 0, -8*feature.direction) for i in range(span)}
            if not required <= catalogue.ports(part, face, "F", axis):
                continue
            center = anchors[start] + 10*(span-1)
            strips[start].extend(((part, center), *tail) for tail in strips[start + span])
        strips[start] = sorted(strips[start], key=len)[:PROPOSALS_PER_FEATURE]

    results = []
    for (y, z), options in sorted(carriers.items()):
        origin = y, z + 8*feature.direction
        dy, dz = (abs(a-b) for a, b in zip(origin, feature.target))
        if dy > feature.tolerance[0] or dz > feature.tolerance[1]:
            continue
        options = sorted(options, key=lambda item: (item[0].part, item[0].position))

        @lru_cache
        def cover(used: frozenset, taken: frozenset) -> tuple:
            missing = anchor_set - used
            if not missing:
                return ((),)
            x = min(missing)
            results = []
            for piece, inputs, outputs in options:
                if x in outputs and not (used & outputs or taken & inputs):
                    results.extend((piece, *tail) for tail in cover(used | outputs, taken | inputs))
            return tuple(sorted(results, key=lambda parts: len(parts) + 2*sum(outward_count[p] for p in parts))
                         [:PROPOSALS_PER_FEATURE])

        for supports, strip in product(cover(frozenset(), frozenset()), strips[0]):
            pieces = supports + tuple(Placement(part, feature.colour, (x, *origin), face) for part, x in strip)
            unused = sum(outward_count[p] for p in supports) - feature.width
            results.append(Candidate(feature.name, pieces, 10*(dy+dz) + len(pieces) + 2*unused,
                                     {"tile_y": origin[0], "tile_z": origin[1], "error_ldu": dy + dz,
                                      "unused_outward_studs": unused}))
    return sorted(results, key=lambda c: c.cost)[:PROPOSALS_PER_FEATURE]


def propose(feature: Feature, catalogue: Catalogue) -> list[Candidate]:
    if isinstance(feature, Fixed):
        for piece in feature.pieces:
            if not catalogue.allows(piece.part, piece.colour):
                raise ValueError(f"{feature.name}: part {piece.part} is unavailable in colour {piece.colour} under this brief")
        return [Candidate(feature.name, feature.pieces, 0, {})]
    if isinstance(feature, Panel):
        return panel_options(feature, catalogue)
    return fascia_options(feature, catalogue)


def combinations(options: list[list[Candidate]], rejected_prefixes: set[tuple[int, ...]],
                 limits: dict[str, int] | None = None):
    """Best-first traversal with the minimum remaining feature cost as a bound."""
    minimum = [choices[0].cost for choices in options]
    limits = limits or {}
    usage = [[Counter(p.part for p in c.pieces if p.part in limits) for c in choices] for choices in options]
    heap = [(sum(minimum), 0, (), Counter())]
    while heap:
        cost, _, indices, counts = heappop(heap)
        if any(indices[:len(prefix)] == prefix for prefix in rejected_prefixes):
            continue
        axis = len(indices)
        if axis == len(options):
            yield cost, indices, tuple(choices[i] for choices, i in zip(options, indices))
            continue
        for i, choice in enumerate(options[axis]):
            used = counts + usage[axis][i]
            if all(used[part] <= limit for part, limit in limits.items()):
                heappush(heap, (cost - minimum[axis] + choice.cost, -axis - 1, (*indices, i), used))
