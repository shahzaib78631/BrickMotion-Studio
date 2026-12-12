"""Read the numbered LEGO Art PDF charts and export the round-piece portrait option.

Run with python -m booklet_mpd.art_mosaic BOOKLET.pdf --out-dir DIRECTORY.
The palette and row-major panel order are reviewed booklet conventions. Each chart
supplies its own labelled colour samples. No reference model is used for inference.
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pymupdf

from .art_digits import glyph, raster, read

# LDraw colours for the 15 entries of the printed 31199 legend, in number order.
IRON_MAN = (0, 72, 71, 379, 272, 15, 297, 19, 28, 84, 484, 4, 320, 70, 308)
MARILYN = (0, 72, 322, 14, 29, 5, 26)
PROFILES = {"31199": (IRON_MAN, "6141", "ABC"), "31197": (MARILYN, "98138", "ABCD")}
IDENTITY = "1 0 0 0 1 0 0 0 1"


def read_chart(page, palette, metrics=None):
    # Printed chart circles and legend swatches use the same vector primitive size.
    columns = defaultdict(list)
    for shape in page.get_drawings():
        r = shape["rect"]
        if shape["fill"] is not None and 21 < r.width < 23 and 21 < r.height < 23:
            x, y = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
            columns[round(x, 1)].append((y, shape["fill"]))
    if sum(map(len, columns.values())) < 248 + len(palette):
        return None
    xs = sorted(columns)
    if len(xs) != 17 or len(columns[xs[0]]) != len(palette):
        raise ValueError(f"Unexpected chart geometry on page {page.number + 1}")
    legend = np.asarray([colour for _, colour in sorted(columns[xs[0]])])
    grid = np.full((16, 16), -1, dtype=int)
    full = next((columns[x] for x in xs[1:] if len(columns[x]) == 16), None)
    if full is None:
        raise ValueError("Chart has no complete stud column")
    centres = np.asarray(sorted(y for y, _ in full))
    if not (np.allclose(np.diff(xs[1:]), 22.7, atol=.2) and
            np.allclose(np.diff(centres), 22.7, atol=.2)):
        raise ValueError("Irregular stud lattice")
    for col, x in enumerate(xs[1:]):
        for y, colour in columns[x]:
            row = int(np.argmin(abs(centres - y)))
            distances = np.linalg.norm(legend - colour, axis=1)
            best = int(distances.argmin())
            if abs(centres[row] - y) > .5 or grid[row, col] >= 0 or distances[best] > .035:
                raise ValueError(f"Ambiguous cell on page {page.number + 1}")
            grid[row, col] = best
    # Decode the printed glyphs. Use swatch matches as an independent check
    # before accepting a model-space colour from the learned reader.
    rgb = raster(page)
    cells = np.argwhere(grid >= 0)
    digits = read([glyph(rgb, xs[c + 1], centres[r]) for r, c in cells])
    # The text layer breaks disagreements; require independent swatch and text
    # agreement before using a correction. Record first-pass accuracy separately.
    predictions = grid.copy()
    predictions[tuple(cells.T)] = digits - 1
    conflicts = set(map(tuple, np.argwhere(grid != predictions)))
    if metrics is not None:
        metrics.append({"page": page.number + 1, "glyphs": len(cells),
                        "correct": int(np.count_nonzero(digits - 1 == grid[tuple(cells.T)]))})
    # Independently check the swatch classifier against the printed numeral
    # wherever a text layer is present. Resolve all disagreements before export.
    verified = set()
    chart_x = np.array(xs[1:])
    for left, top, right, bottom, token, *_ in page.get_text("words"):
        if not token.isdigit():
            continue
        x, y = (left + right) / 2, (top + bottom) / 2
        c = int(np.argmin(abs(chart_x - x)))
        r = int(np.argmin(abs(centres - y)))
        if abs(chart_x[c] - x) > 3 or abs(centres[r] - y) > 3:
            continue
        if grid[r, c] != int(token) - 1 or (r, c) in verified:
            raise ValueError(f"Colour and numeral disagree on page {page.number + 1}, cell {(r,c)}")
        if (r, c) in conflicts:
            predictions[r, c] = int(token) - 1
        verified.add((r, c))
    if conflicts - verified:
        raise ValueError(f"Incomplete numeral verification on page {page.number + 1}")
    grid = predictions
    if (grid < 0).any():
        # The signature-tile opening can instead take eight plates. The preceding
        # page prints their colours in a separate two-by-four diagram (option B).
        words = page.parent[page.number - 1].get_text("words")
        labels = [(y, x, int(t)-1) for x, y, _, _, t, *_ in words
                  if t.isdigit() and x > page.rect.width / 2 and y < page.rect.height / 3]
        holes = np.argwhere(grid < 0)
        if (len(labels) != 8 or len(holes) != 8 or
                tuple(np.ptp(holes, axis=0)) != (1, 3)):
            raise ValueError("Unrecognised optional tile diagram")
        ordered = sorted(labels)
        for start in (0, 4):
            row = sorted(ordered[start:start + 4], key=lambda entry: entry[1])
            for (r, c), (_, _, label) in zip(holes[start:start + 4], row):
                if not 0 <= label < len(palette):
                    raise ValueError("Unknown inset colour")
                grid[r, c] = label
    return np.asarray(palette)[grid]


def placement(part, colour, x, y, z, rotation=IDENTITY):
    return f"1 {colour} {x} {y} {z} {rotation} {part}.dat"


# The common frame on pages 94–107 is a reviewed assembly profile. Coordinates
# use LDraw units, with the portrait centre at the origin and the top edge at -Z.
TURNS = ((1, 0), (0, 1), (-1, 0), (0, -1))


def rotated(part, colour, x, y, z, quarter, part_turn=0):
    c, s = TURNS[quarter % 4]
    a, b = TURNS[(quarter + part_turn) % 4]
    matrix = f"{a} 0 {-b} 0 1 0 {b} 0 {a}"
    return placement(part, colour, c*x - s*z, y, s*x + c*z, matrix)


def frame_steps():
    steps = [[] for _ in range(13)]
    for side in range(4):
        def add(step, part, x, y, z, turn=0, colour=0):
            steps[step-1].append(rotated(part, colour, x, y, z, side, turn))

        for x in (-420, -220, -100, 100, 220, 420):
            add(1, "2458", x, 8, 490)
        add(2, "2445", 0, 32, 480)
        for x in (-280, 280):
            add(3, "4282", x, 32, 480)
        add(4, "11212", -470, 32, 470)
        add(4, "2357", -490, 8, 490, 3)
        add(4, "3005", -450, 8, 490)
        add(4, "3005", -490, 8, 450)
        add(5, "2420", -130, 32, 130, 1, 4)
        for x in (-160, 160):
            add(7, "3010", x, 8, 490)
        for x in (-320, 0, 320):
            add(8, "3008", x, 8, 490)
            add(10, "2465", x, -16, 490)
        add(9, "3005", -490, -16, 490)
        add(11, "2420", -490, -24, 490, 3)
        for x in (-430, 430):
            add(11, "63864", x, -24, 490)
        for x in (-320, -160, 0, 160, 320):
            add(12, "4162", x, -24, 490)
    for x in (-320, 0, 320):
        for z in (-320, 0, 320):
            steps[5].append(placement("3022", 15, x, 32, z))
    for x in (-320, 320):
        steps[12].append(rotated("67139", 0, x, 18, -430, 0, 2))
        for dx in (-40, 40):
            steps[12].append(rotated("2780", 0, x + dx, 18, -460, 0, 1))
    return steps


def portrait(charts, title, part):
    lines = [f"0 FILE {title}.ldr", f"0 {title} - framed portrait"]
    for index, grid in enumerate(charts):
        row, col = divmod(index, 3)
        x, z = (col - 1) * 320, (row - 1) * 320
        lines.append(placement("65803", 0, x, 0, z))
        lines.extend(placement(part, grid[r,c], x + 20*c - 150, -8, z + 20*r - 150)
                     for r, c in np.ndindex(grid.shape))
        for offset in (-100, 0, 100):
            if col:
                lines.append(placement("2780", 0, x - 160, 18, z + offset))
            if row < 2:
                lines.append(rotated("2780", 0, x + offset, 18, z + 160, 0, 1))
        lines.append("0 STEP")
    for group in frame_steps():
        lines.extend(group)
        lines.append("0 STEP")
    lines.append("0 NOFILE")
    return "\n".join(lines) + "\n"


def reconstruct(pdf):
    metrics = []
    with pymupdf.open(pdf) as doc:
        # Use the inventory/copyright or cover pages; promotional pages list other sets.
        identify = doc[0].get_text() + doc[-1].get_text()
        matches = [number for number in PROFILES if number in identify]
        if len(matches) != 1:
            raise ValueError("Could not identify a supported LEGO Art booklet (31197 or 31199)")
        number, = matches
        palette, part, variants = PROFILES[number]
        charts = [grid for page in doc if (grid := read_chart(page, palette, metrics)) is not None]
    if len(charts) != 9 * len(variants):
        raise ValueError(f"Unexpected number of portrait panels: {len(charts)}")
    models = {variant: portrait(charts[9*i:9*i+9], f"{number}-{variant}", part)
              for i, variant in enumerate(variants)}
    return number, models, metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    number, models, metrics = reconstruct(args.pdf)
    args.out_dir.mkdir(exist_ok=True, parents=True)
    for variant, model in models.items():
        (args.out_dir / f"{number}-{variant}.mpd").write_text(model)
    (args.out_dir / f"{number}-glyphs.json").write_text(json.dumps(metrics, indent=2) + "\n")
    print(f"{number}: {len(models)} portraits, {sum(r['correct'] for r in metrics)} / "
          f"{sum(r['glyphs'] for r in metrics)} first-pass glyphs correct")


if __name__ == "__main__":
    main()
