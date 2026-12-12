"""Compile a two-storey storefront vignette from design parameters into LDraw."""

from __future__ import annotations

from collections.abc import Mapping


IDENTITY = "1 0 0 0 1 0 0 0 1"
TURN = "0 0 -1 0 1 0 1 0 0"
REVERSED = "-1 0 0 0 1 0 0 0 -1"
BRICKS = {1: "3005", 2: "3004", 3: "3622", 4: "3010", 6: "3009", 8: "3008"}
PLATES = {1: "3024", 2: "3023b", 3: "3623", 4: "3710", 6: "3666", 8: "3460"}
PLATES_2 = {1: "3023b", 2: "3022", 3: "3021", 4: "3020", 6: "3795", 8: "3034"}
PLATES_4 = {4: "3031", 6: "3032", 8: "3035"}
TILES = {1: "3070b", 2: "3069b", 3: "63864", 4: "2431", 6: "6636", 8: "4162"}


def _segments(start: int, stop: int, parts: Mapping[int, str], offset: int = 0):
    """Cover a run exactly, optionally starting the bond at an offset."""
    if offset in parts and stop - start > offset:
        yield start, offset, parts[offset]
        start += offset
    for length in sorted(parts, reverse=True):
        while start + length <= stop:
            yield start, length, parts[length]
            start += length
    if start != stop:
        raise ValueError(f"No stock piece fits the remaining {stop - start}-stud gap")


class _Facade:
    def __init__(self, width: int):
        self.width = width
        self.lines = ["0 BrickMotion Storefront", "0 Two-storey storefront vignette"]

    def place(self, part: str, color: int, x: float, row: int, z: float,
              rotation: str = IDENTITY) -> None:
        # x, z are centres in studs, while row counts plate heights above the base.
        origin = (20 * x - 10 * self.width, -8 * row, 20 * z)
        position = " ".join(f"{coordinate:g}" for coordinate in origin)
        self.lines.append(f"1 {color} {position} {rotation} {part}.dat")

    def run(self, start: int, stop: int, row: int, z: int, color: int,
            stock: Mapping[int, str], *, depth: int = 1, offset: int = 0) -> None:
        for begin, size, part in _segments(start, stop, stock, offset):
            # The long axis of 3023b is X. Turn it when it covers a 1x2 footprint in Z.
            self.place(part, color, begin + size / 2, row, z + depth / 2,
                       TURN if depth == 2 and size == 1 else IDENTITY)

    def side(self, x: int, start: int, stop: int, row: int, color: int,
             stock: Mapping[int, str], *, offset: int = 0) -> None:
        for begin, size, part in _segments(start, stop, stock, offset):
            self.place(part, color, x + 0.5, row, begin + size / 2, TURN)

    def band(self, row: int, color: int, *, front: int = 0, depth: int = 1) -> None:
        self.run(0, self.width, row, front, color, PLATES_2 if depth == 2 else PLATES,
                 depth=depth, offset=(row % 3 + 2))
        for side in (0, self.width - 1):
            self.side(side, 1, 5, row, color, PLATES)

    def wall_course(self, row: int, course: int, color: int, openings: list[tuple[int, int]],
                    masonry: str) -> None:
        bond_at_front = course % 2 == 0
        lower, upper = (0, self.width) if bond_at_front else (1, self.width - 1)
        joints = [*openings, (upper, upper)]
        for gap_start, gap_stop in sorted(joints):
            if gap_start > lower:
                self.wall_run(lower, gap_start, row, course, color, masonry)
            lower = max(lower, gap_stop)
        for side in (0, self.width - 1):
            self.side(side, int(bond_at_front), 5, row, color, BRICKS, offset=course % 2 + 1)

    def wall_run(self, start: int, stop: int, row: int, course: int, color: int, masonry: str) -> None:
        # In the textured style, offset the embossed bricks between courses and
        # leave plain stretches as a foil for the pattern.
        if masonry == "textured" and stop - start >= 2:
            if course % 2 and stop - start >= 3:
                self.run(start, start + 1, row, 0, color, BRICKS)
                start += 1
            while start + 2 <= stop:
                texture = (start // 2 + course) % 3 != 0
                self.place("98283" if texture else "3004", color, start + 1, row, 0.5)
                start += 2
        self.run(start, stop, row, 0, color, BRICKS, offset=course % 3)

    def window(self, start: int, row: int, color: int) -> None:
        # Official frame-and-glass shortcut. Seat the assembled window in the wall.
        self.place("60593c01", color, start + 1, row, 0.5)

    def pavement(self) -> None:
        for z in (-3, 1):
            self.run(-2, self.width + 2, 0, z, 72, PLATES_4, depth=4)
        # Offset the upper layer in both axes to bridge the base-plate seams.
        for z in (-2, 0, 2):
            self.run(-2, self.width + 2, 1, z, 71, PLATES_2, depth=2, offset=2)
        for z in (-3, 4):
            self.run(-2, self.width + 2, 1, z, 71, PLATES, offset=4)
        for z in (-3, -1):
            self.run(-2, self.width + 2, 2, z, 7 if z == -3 else 71, TILES)
        planters = (0, self.width - 1)
        for lo, hi in ((-2, planters[0]), (planters[0] + 1, planters[1]), (planters[1] + 1, self.width + 2)):
            self.run(lo, hi, 2, -2, 71, TILES, offset=2)
        for x in planters:
            self.place("3024", 71, x + 0.5, 2, -1.5)
            self.place("3062b", 70, x + 0.5, 5, -1.5)
            self.place("32607", 288, x + 0.5, 6, -1.5)
            self.place("98138", 14, x + 0.5, 7, -1.5)
        # Finish the cutaway floor and the narrow pavement strips on either side.
        for z in range(5):
            self.run(-2, 0, 2, z, 71, TILES)
            self.run(self.width, self.width + 2, 2, z, 71, TILES)
            if z:
                self.run(1, self.width - 1, 2, z, 28, TILES, offset=2 if z % 2 else 0)
        self.band(2, 72)

    def storefront(self, wall: int, trim: int, accent: int, masonry: str, storefront: str) -> int:
        door = (self.width // 2 - 2, self.width // 2 + 2)
        left = (1, 3) if self.width == 12 else (1, 5)
        right = (self.width - left[1], self.width - left[0])
        for course in range(6):
            row = 2 + 3 * (course + 1)
            gaps = [door]
            if course in (2, 3, 4):
                gaps += [left, right]
            self.wall_course(row, course, trim if course == 0 else wall, gaps, masonry)
            if course == 4:
                for start, stop in (left, right):
                    for x in range(start, stop, 2):
                        self.window(x, row, accent)
        row = 20
        self.place("60596", accent, self.width / 2, row, 0.5)
        self.band(row + 1, trim, front=-1, depth=2)
        if storefront == "awning":
            left_edge, right_edge = self.width // 2 - 3, self.width // 2 + 3
            for x in range(left_edge, right_edge):
                self.place("11477", accent if (x - left_edge) % 2 == 0 else trim,
                           x + 0.5, row + 1, -1, REVERSED)
            self.run(0, left_edge, row + 2, -1, trim, TILES)
            self.run(right_edge, self.width, row + 2, -1, trim, TILES)
        else:
            self.run(0, self.width, row + 2, -1, trim, TILES, offset=2)
        # Establish a continuous fascia and trim profile above the shop.
        self.wall_course(row + 4, 6, accent, [], "smooth")
        self.band(row + 5, trim, front=-1, depth=2)
        self.run(0, self.width, row + 6, -1, trim, TILES, offset=2)
        return row + 5

    def upper_floor(self, base: int, wall: int, trim: int, masonry: str, feature: str) -> int:
        starts = {12: (1, 7), 16: (2, 10), 20: (2, 8, 14)}[self.width]
        gaps = [(x, x + 4) for x in starts]
        for course in range(5):
            row = base + 3 * (course + 1)
            if course == 4 and feature == "arched":
                arches = [(x - 1, x + 5) for x in starts]
                # Every arch bears on the wall and on the paired window frames.
                # This top course uses the front corner before wrapping back.
                self.wall_course(row, 10, wall, arches, masonry)
                for x in starts:
                    self.place("3455", trim, x + 2, row, 0.5)
            else:
                self.wall_course(row, course + 7, wall, gaps if course in (1, 2, 3) else [], masonry)
            if course == 3:
                for x in starts:
                    self.window(x, row, trim)
                    self.window(x + 2, row, trim)
            if course == 0:
                for x in starts:
                    # The 2x4 sill protrudes a stud without covering the whole facade.
                    self.run(x, x + 4, row + 1, -1, trim, PLATES_2, depth=2)
                    self.run(x, x + 4, row + 2, -1, trim, TILES)
                for lo, hi in [(0, starts[0]), *[(left + 4, right) for left, right in zip(starts, starts[1:])],
                               (starts[-1] + 4, self.width)]:
                    self.run(lo, hi, row + 1, 0, wall, PLATES)
                for x in (0, self.width - 1):
                    self.side(x, 1, 5, row + 1, wall, PLATES)
                base += 1
        return row

    def cornice(self, base: int, trim: int, accent: int, wall: int, roofline: str) -> None:
        self.band(base + 1, trim, front=-1, depth=2)
        self.run(0, self.width, base + 2, -1, trim, TILES, offset=4)
        self.wall_course(base + 4, 12, wall, [], "smooth")
        self.band(base + 5, trim, front=-1, depth=2)
        self.run(0, self.width, base + 6, -1, trim, TILES, offset=2)
        for x in (0, self.width - 1):
            self.side(x, 1, 5, base + 6, trim, TILES)
        if roofline == "flat":
            self.run(0, self.width, base + 6, 0, trim, TILES)
            return
        edge = (self.width - 8) // 2
        self.run(edge, self.width - edge, base + 8, 0, wall, BRICKS)
        self.run(0, edge, base + 6, 0, trim, TILES)
        self.run(self.width - edge, self.width, base + 6, 0, trim, TILES)
        self.run(edge + 2, self.width - edge - 2, base + 11, 0, accent, BRICKS)
        self.run(edge, edge + 2, base + 9, 0, trim, TILES)
        self.run(self.width - edge - 2, self.width - edge, base + 9, 0, trim, TILES)
        self.run(edge + 2, self.width - edge - 2, base + 12, 0, trim, TILES)


def compile_facade(program: Mapping[str, object]) -> str:
    """Build a street-facing storefront with a cutaway rear suitable for LDraw import."""
    if not isinstance(program, Mapping):
        raise ValueError("The storefront program must be a mapping")
    width = program.get("width", 16)
    if type(width) is not int or width not in (12, 16, 20):
        raise ValueError("width must be 12, 16, or 20 studs")
    choices = (("feature", "rectangular", "arched"), ("masonry", "smooth", "textured"),
               ("roofline", "flat", "stepped"), ("storefront", "plain", "awning"))
    parameters = {}
    for key, ordinary, alternate in choices:
        value = program.get(key, ordinary)
        if value not in (ordinary, alternate):
            raise ValueError(f"{key} must be {ordinary!r} or {alternate!r}")
        parameters[key] = value
    colors = {}
    for key, default in (("wall_color", 19), ("trim_color", 15), ("accent_color", 288)):
        value = program.get(key, default)
        if type(value) is not int or value not in range(512) or value in (16, 24):
            raise ValueError(f"{key} must be a concrete LDraw color code from 0 to 511")
        colors[key] = value
    wall, trim, accent = (colors[name] for name in ("wall_color", "trim_color", "accent_color"))
    model = _Facade(width)
    model.pavement()
    ground = model.storefront(wall, trim, accent, parameters["masonry"], parameters["storefront"])
    upper = model.upper_floor(ground, wall, trim, parameters["masonry"], parameters["feature"])
    model.cornice(upper, trim, accent, wall, parameters["roofline"])
    return "\n".join(model.lines) + "\n"
