"""Generate local part assemblies and combine them in increasing cost order."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from heapq import heappop, heappush
from itertools import product

from forge.brick_sdk import ForgeClient
from vehicle_builder.spec import (
    ChoiceFeature, Fascia, FasciaSegment, Feature, Fixed, IDENTITY, Panel, Placement, Rotation, Vec,
)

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
FACES = (
    {part: nx for (nx, nz), part in TILES.items() if nz == 1}
    | {"2412b": 2, "6141": 1, "85861": 1, "98138": 1, "35480": 2, "25269": 1, "24246": 1,
       "3024": 1, "3023": 2, "54200": 1, "85984": 2}
)
# Depth offset (in LDU along outward axis) from carrier outward stud to face-part origin.
FACE_DEPTH = {"98138": 4, "54200": 0, "85984": 0}
CARRIERS = (
    "99780", "36840", "99781", "36841", "99207",
    "73825", "79389", "41682", "87087", "4070", "11211",
)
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


def _strip_panel_options(feature: Panel, catalogue: Catalogue) -> list[Candidate]:
    """Fast exact strip-based tiling for large panels (width * depth > 20, e.g. 6x5 or 6x8 roofs)."""
    width, depth = feature.size
    table = TILES if feature.finish == "tile" else PLATES
    # Group legal oriented parts by their Z-depth (d)
    by_depth: dict[int, list[tuple[int, str, Rotation]]] = defaultdict(list)
    for (nx, nz), part in table.items():
        if not catalogue.allows(part, feature.colour):
            continue
        by_depth[nz].append((nx, part, feature.rotation))
        if nx != nz:
            by_depth[nx].append((nz, part, multiply(feature.rotation, YAW)))
    for d in by_depth:
        by_depth[d].sort(key=lambda item: -item[0])

    @lru_cache
    def cover_row(strip_d: int, rem_x: int) -> tuple[tuple[tuple[int, int, str, Rotation], ...], ...]:
        if rem_x == 0:
            return ((),)
        x_pos = width - rem_x
        out: list[tuple[tuple[int, int, str, Rotation], ...]] = []
        for w, part, mat in by_depth.get(strip_d, ()):
            if w <= rem_x:
                for tail in cover_row(strip_d, rem_x - w):
                    out.append(((x_pos, w, part, mat), *tail))
        return tuple(sorted(out, key=len)[:4])

    @lru_cache
    def cover_strips(rem_z: int) -> tuple[tuple[tuple[int, int, tuple[tuple[int, int, str, Rotation], ...]], ...], ...]:
        if rem_z == 0:
            return ((),)
        z_pos = depth - rem_z
        out = []
        for strip_d in sorted(by_depth, reverse=True):
            if strip_d <= rem_z:
                rows = cover_row(strip_d, width)
                if not rows:
                    continue
                for row in rows[:2]:
                    for tail in cover_strips(rem_z - strip_d):
                        out.append(((z_pos, strip_d, row), *tail))
        return tuple(sorted(out, key=lambda seq: sum(len(r) for _, _, r in seq))[:PROPOSALS_PER_FEATURE])

    candidates: list[Candidate] = []
    for strips in cover_strips(depth):
        pieces: list[Placement] = []
        for z_pos, strip_d, row in strips:
            for x_pos, w, part, mat in row:
                offset = 20 * x_pos + 10 * (w - 1), -8, 20 * z_pos + 10 * (strip_d - 1)
                pieces.append(Placement(part, feature.colour, add(feature.first, rotate(feature.rotation, offset)), mat))
        candidates.append(Candidate(feature.name, tuple(pieces), len(pieces), {}))
    return candidates


def panel_options(feature: Panel, catalogue: Catalogue) -> list[Candidate]:
    width, depth = feature.size
    if width * depth > 20:
        return _strip_panel_options(feature, catalogue)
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


def _tile_segment(
    feature_name: str,
    seg_anchors: list[int],
    surface: tuple[str, ...],
    colour: int,
    direction: int,
    face: Rotation,
    axis: Vec,
    catalogue: Catalogue,
) -> list[tuple[tuple[str, int, int, int], ...]]:
    """Tile a 1D fascia segment. Returns tuples of (part, center_x, depth_ldu, colour)."""
    width = len(seg_anchors)
    strips: list[list[tuple[tuple[str, int, int, int], ...]]] = [[] for _ in range(width + 1)]
    strips[width] = [()]
    neg_axis = (-axis[0], -axis[1], -axis[2])
    for start in range(width - 1, -1, -1):
        for part in surface:
            if part not in FACES:
                raise ValueError(f"{feature_name}: unsupported fascia surface part {part}")
            span = FACES[part]
            if start + span > width or not catalogue.allows(part, colour):
                continue
            depth = FACE_DEPTH.get(part, 8)
            required = {(20 * i - 10 * (span - 1), 0, -depth * direction) for i in range(span)}
            ports = catalogue.ports(part, face, "F", axis)
            if part == "98138":
                ports = ports | catalogue.ports(part, face, "F", neg_axis)
            if not required <= ports:
                continue
            center = seg_anchors[start] + 10 * (span - 1)
            strips[start].extend(((part, center, depth, colour), *tail) for tail in strips[start + span])
        strips[start] = sorted(strips[start], key=len)[:PROPOSALS_PER_FEATURE]
    return strips[0]


def _fascia_depth_group(
    feature_name: str,
    group_anchors: list[int],
    group_segs: list[tuple[int, FasciaSegment]],  # (local_offset_in_group, seg)
    y0: int,
    z0: int,
    direction: int,
    target_yz: tuple[int, int],
    tolerance: tuple[int, int],
    carrier_colour: int,
    catalogue: Catalogue,
) -> list[tuple[int, tuple[Placement, ...], int]]:
    """Solve one depth-consistent subset of fascia segments over its own anchor studs."""
    axis = 0, 0, direction
    facing = REVERSE if direction == 1 else IDENTITY
    face = multiply(facing, FRONT_FACE)
    anchor_set = set(group_anchors)
    x0 = group_anchors[0]

    carriers = defaultdict(set)
    outward_count: dict[Placement, int] = {}
    for part in CARRIERS:
        if not catalogue.allows(part, carrier_colour):
            continue
        inputs = catalogue.ports(part, facing, "F", UP)
        outputs = catalogue.ports(part, facing, "M", axis)
        for (ax, ay, az), x in product(inputs, group_anchors):
            t = x - ax, y0 - ay, z0 - az
            occupied = frozenset(i + t[0] for i, j, k in inputs
                                 if (j + t[1], k + t[2]) == (y0, z0) and (i + t[0] - x0) % 20 == 0)
            if not occupied <= anchor_set:
                continue
            ports = defaultdict(set)
            for i, j, k in outputs:
                if i + t[0] in anchor_set:
                    ports[j + t[1], k + t[2]].add(i + t[0])
            piece = Placement(part, carrier_colour, t, facing)
            outward_count[piece] = len(outputs)
            for yz, xs in ports.items():
                carriers[yz].add((piece, occupied, frozenset(xs)))

    seg_strips: list[list[tuple[tuple[str, int, int, int], ...]]] = []
    for start_idx, seg in group_segs:
        sub_anchors = group_anchors[start_idx:start_idx + seg.width]
        opts = _tile_segment(feature_name, sub_anchors, seg.surface, seg.colour,
                             direction, face, axis, catalogue)
        if not opts:
            return []
        seg_strips.append(opts[:3])

    combined_strips = sorted(
        (tuple(item for chunk in combo for item in chunk) for combo in product(*seg_strips)),
        key=len,
    )[:4]

    out: list[tuple[int, tuple[Placement, ...], int]] = []
    for (y, z), options in sorted(carriers.items()):
        origin = y, z + 8 * direction
        dy, dz = (abs(a - b) for a, b in zip(origin, target_yz))
        if dy > tolerance[0] or dz > tolerance[1]:
            continue
        options = sorted(options, key=lambda item: (item[0].part, item[0].position))

        @lru_cache
        def cover(used: frozenset, taken: frozenset) -> tuple:
            missing = anchor_set - used
            if not missing:
                return ((),)
            x = min(missing)
            sub = []
            for piece, inputs, outputs in options:
                if x in outputs and not (used & outputs or taken & inputs):
                    sub.extend((piece, *tail) for tail in cover(used | outputs, taken | inputs))
            return tuple(sorted(sub, key=lambda parts: len(parts) + 2 * sum(outward_count[p] for p in parts))[:4])

        for supports, strip in product(cover(frozenset(), frozenset()), combined_strips):
            pieces = supports + tuple(
                Placement(part, colour, (x, y, z + depth * direction), face)
                for part, x, depth, colour in strip
            )
            unused = sum(outward_count[p] for p in supports) - len(group_anchors)
            cost = 10 * (dy + dz) + len(pieces) + 2 * unused
            out.append((cost, pieces, unused))
    return sorted(out, key=lambda row: row[0])[:4]


def fascia_options(feature: Fascia, catalogue: Catalogue) -> list[Candidate]:
    x0, y0, z0 = feature.first
    anchors = [x0 + i*20 for i in range(feature.width)]
    segments = feature.segments or (FasciaSegment(feature.width, feature.surface, feature.colour),)
    if sum(seg.width for seg in segments) != feature.width:
        raise ValueError(f"{feature.name}: segment widths must sum to fascia width {feature.width}")

    # Multi-depth path: when segments mix recess depths ("flush", "mid", "deep") or carrier colours,
    # solve each contiguous (depth, carrier_colour) band independently via native connectors!
    mixed_depths = len({(s.depth, s.carrier_colour) for s in segments}) > 1
    if mixed_depths:
        # Target vertical planes on y0 (for lower tier y0=0):
        #   flush -> (-10, (abs(z0)+22)*dir), mid -> (-14, (abs(z0)+18)*dir), deep -> (-14, (abs(z0)+14)*dir)
        # On upper tier (y0=-32): flush -> (-30, (abs(z0)+22)*dir), mid/deep adapt to y0-14!
        bands: list[tuple[list[int], list[tuple[int, FasciaSegment]], str, int]] = []
        cursor = 0
        for seg in segments:
            seg_anchors = anchors[cursor:cursor + seg.width]
            ccol = seg.carrier_colour if seg.carrier_colour is not None else feature.carrier_colour
            if bands and bands[-1][2] == seg.depth and bands[-1][3] == ccol:
                prev_anchors, prev_segs, dname, prev_cc = bands[-1]
                prev_segs.append((len(prev_anchors), seg))
                prev_anchors.extend(seg_anchors)
            else:
                bands.append((list(seg_anchors), [(0, seg)], seg.depth, ccol))
            cursor += seg.width

        band_results: list[list[tuple[int, tuple[Placement, ...], int]]] = []
        for b_anchors, b_segs, depth_name, ccol in bands:
            if depth_name == "flush":
                tgt = feature.target
                tol = feature.tolerance
            elif depth_name == "mid":
                tgt = (y0 - 14, z0 + 18 * feature.direction)
                tol = (max(4, feature.tolerance[0]), max(2, feature.tolerance[1]))
            else:  # "deep" (4070 headlight brick: 8 LDU recessed!)
                tgt = (y0 - 14, z0 + 14 * feature.direction)
                tol = (max(4, feature.tolerance[0]), max(2, feature.tolerance[1]))
            opts = _fascia_depth_group(feature.name, b_anchors, b_segs, y0, z0, feature.direction,
                                       tgt, tol, ccol, catalogue)
            if not opts:
                return []
            band_results.append(opts[:3])

        combined: list[Candidate] = []
        for combo in product(*band_results):
            total_cost = sum(c for c, _, _ in combo)
            all_pieces = tuple(p for _, pcs, _ in combo for p in pcs)
            total_unused = sum(u for _, _, u in combo)
            combined.append(Candidate(feature.name, all_pieces, total_cost,
                                      {"multi_depth_bands": len(bands), "unused_outward_studs": total_unused}))
        return sorted(combined, key=lambda c: c.cost)[:PROPOSALS_PER_FEATURE]

    axis = 0, 0, feature.direction
    facing = REVERSE if feature.direction == 1 else IDENTITY
    face = multiply(facing, FRONT_FACE)
    anchor_set = set(anchors)

    # Index each directly mounted carrier by the ports it can produce in a
    # common vertical plane. The target uses the origin of a standard 8-LDU tile.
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

    seg_strips: list[list[tuple[tuple[str, int, int, int], ...]]] = []
    cursor = 0
    for seg in segments:
        opts = _tile_segment(feature.name, anchors[cursor:cursor + seg.width], seg.surface, seg.colour,
                             feature.direction, face, axis, catalogue)
        if not opts:
            return []
        seg_strips.append(opts[:4])
        cursor += seg.width

    combined_strips = sorted(
        (tuple(item for chunk in combo for item in chunk) for combo in product(*seg_strips)),
        key=len,
    )[:PROPOSALS_PER_FEATURE]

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
            sub = []
            for piece, inputs, outputs in options:
                if x in outputs and not (used & outputs or taken & inputs):
                    sub.extend((piece, *tail) for tail in cover(used | outputs, taken | inputs))
            return tuple(sorted(sub, key=lambda parts: len(parts) + 2*sum(outward_count[p] for p in parts))
                         [:PROPOSALS_PER_FEATURE])

        for supports, strip in product(cover(frozenset(), frozenset()), combined_strips):
            pieces = supports + tuple(
                Placement(part, colour, (x, y, z + depth*feature.direction), face)
                for part, x, depth, colour in strip
            )
            unused = sum(outward_count[p] for p in supports) - feature.width
            results.append(Candidate(feature.name, pieces, 10*(dy+dz) + len(pieces) + 2*unused,
                                     {"tile_y": origin[0], "tile_z": origin[1], "error_ldu": dy + dz,
                                      "unused_outward_studs": unused}))
    return sorted(results, key=lambda c: c.cost)[:PROPOSALS_PER_FEATURE]


def choice_options(feature: ChoiceFeature, catalogue: Catalogue) -> list[Candidate]:
    results = []
    for option in feature.options:
        if all(catalogue.allows(piece.part, piece.colour) for piece in option.pieces):
            metrics = {"choice": option.label, **dict(option.metrics)}
            results.append(Candidate(feature.name, option.pieces, option.cost, metrics))
    return results


def propose(feature: Feature, catalogue: Catalogue) -> list[Candidate]:
    if isinstance(feature, Fixed):
        for piece in feature.pieces:
            if not catalogue.allows(piece.part, piece.colour):
                raise ValueError(f"{feature.name}: part {piece.part} is unavailable in colour {piece.colour} under this brief")
        return [Candidate(feature.name, feature.pieces, 0, {})]
    if isinstance(feature, Panel):
        return panel_options(feature, catalogue)
    if isinstance(feature, ChoiceFeature):
        return choice_options(feature, catalogue)
    return fascia_options(feature, catalogue)


def combinations(options: list[list[Candidate]], rejected_prefixes: set[tuple[int, ...]],
                 limits: dict[str, int] | None = None,
                 rejected_nogoods: list[dict[int, int]] | None = None):
    """Best-first traversal with minimum remaining cost bound, prefix pruning, and nogood clauses."""
    minimum = [choices[0].cost for choices in options]
    limits = limits or {}
    nogoods = rejected_nogoods if rejected_nogoods is not None else []
    usage = [[Counter(p.part for p in c.pieces if p.part in limits) for c in choices] for choices in options]
    heap = [(sum(minimum), 0, (), Counter())]
    while heap:
        cost, _, indices, counts = heappop(heap)
        if any(indices[:len(prefix)] == prefix for prefix in rejected_prefixes):
            continue
        if any(all(k < len(indices) and indices[k] == v for k, v in ng.items()) for ng in nogoods):
            continue
        axis = len(indices)
        if axis == len(options):
            yield cost, indices, tuple(choices[i] for choices, i in zip(options, indices))
            continue
        for i, choice in enumerate(options[axis]):
            used = counts + usage[axis][i]
            if all(used[part] <= limit for part, limit in limits.items()):
                heappush(heap, (cost - minimum[axis] + choice.cost, -axis - 1, (*indices, i), used))
