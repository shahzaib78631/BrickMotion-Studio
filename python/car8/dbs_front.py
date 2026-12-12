"""Restyle an 8-wide car's nose to a classic Aston-Martin DBS face.

Target look (from the DB9 reference in cars8):
  * wide, recessed four-stud grille between the lamps
  * twin round headlamps per side (quad lamps total)
  * full-width light-bluish-grey bumper bar wrapping the corners
  * black lower valance

The LS400's fascia lives in two MPD submodels: `hood` holds the centre grille
and `front bumper` holds the lamps, bumper band and valance. This rewrites those
part lines only; the rest of the model is untouched.
"""
from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

GREY = 71       # LDraw Light Bluish Gray (Aston silver trim)
BLACK = 0
LENS = 47       # Trans-Clear
GRID_TOL = 0.05

NUM_RE = re.compile(r'^(\s*0\s+NumOfBricks\s+)(\d+)\s*$')


def split(line: str) -> list[str]:
    return line.split()


def coords(t: list[str]) -> tuple[float, float, float]:
    return float(t[2]), float(t[3]), float(t[4])


def same_part(t: list[str], part: str, x: float, y: float, z: float) -> bool:
    if len(t) < 15 or t[14].lower() != part:
        return False
    px, py, pz = coords(t)
    return abs(px - x) < GRID_TOL and abs(py - y) < GRID_TOL and abs(pz - z) < GRID_TOL


def with_colour(line: str, colour: int) -> str:
    t = split(line)
    t[1] = str(colour)
    return ' '.join(t)


def with_z(line: str, z: float) -> str:
    t = split(line)
    t[4] = f'{z:.6f}'
    return ' '.join(t)


# --- part edits -----------------------------------------------------------
# Each tuple: (part, x, y, z) in submodel-local coordinates.
BUMPER_RECOLOUR = [
    ('2431.dat', -21.842060, -26.000000, 0.000010),
    ('3666.dat', -13.842070, -26.000000, 0.000020),
    ('3460.dat', -5.842060, -26.000000, 0.000010),
    ('3710.dat', 2.157940, -26.000020, 0.000020),
    ('11477.dat', -5.842060, -26.000000, -59.999980),
    ('11477.dat', -5.842070, -26.000010, 60.000020),
    ('3070b.dat', 12.157940, -26.000010, -83.999980),
    ('3070b.dat', 12.157930, -26.000010, 84.000030),
    ('2420.dat', 2.157930, -46.000020, 50.000020),
    ('2420.dat', 2.157840, -46.000000, -50.000000),
    ('86996.dat', 10.157840, -46.000000, -70.000000),
    ('86996.dat', 10.157930, -46.000020, 70.000020),
    ('3386.dat', 10.157930, -46.000020, 50.000020),
    ('3386.dat', 10.157840, -46.000000, -50.000000),
]
LOWER_TO_BLACK = [
    ('3024.dat', -3.842070, -8.000000, 50.000020),
    ('3024.dat', -3.842070, -8.000000, -50.000000),
]
BUMPER_REMOVE = [
    ('25269.dat', -13.842310, -46.000000, 50.000020),
    ('25269.dat', -13.842160, -46.000020, -50.000020),
    ('54200.dat', 2.157920, -46.000000, 70.000020),
    ('54200.dat', 2.157840, -46.000020, -70.000000),
]
HOOD_REMOVE = [
    ('2412b.dat', -49.380500, -94.300780, 0.000020),
    ('25269.dat', -49.380620, -94.300790, 30.000010),
    ('25269.dat', -49.380620, -94.300790, -30.000000),
]

# Outboard lamp templates (copy the existing inner lamp's rotation).
LAMP_POS_TEMPLATE = ('1 47 -5.842160 -46.000000 50.000020 0.000000 1.000015 -0.000001 '
                     '-1.000000 0.000000 0.000000 0.000000 0.000000 1.000000 6141.dat')
LAMP_NEG_TEMPLATE = ('1 47 -5.842160 -46.000000 -50.000020 0.000000 1.000000 -0.000001 '
                     '-1.000000 0.000000 0.000000 0.000000 0.000001 1.000000 6141.dat')
GRILLE_TEMPLATE = ('1 71 -49.380500 -94.300780 0.000020 0.000000 1.000000 0.000001 '
                   '0.000000 0.000001 -1.000000 -1.000000 0.000000 0.000000 2412b.dat')


def transform(text: str) -> tuple[str, dict[str, int]]:
    lines = text.splitlines()
    out: list[str] = []
    section = ''
    counts: dict[str, int] = {}
    for line in lines:
        s = line.strip()
        if s.upper().startswith('0 FILE '):
            section = s[7:].strip().lower()
            out.append(line)
            continue
        t = split(s)
        if not t or t[0] != '1':
            out.append(line)
            continue

        if section == 'hood':
            if same_part(t, '2412b.dat', -49.380500, -94.300780, 0.000020):
                out.append(with_z(GRILLE_TEMPLATE, -20.0))
                out.append(with_z(GRILLE_TEMPLATE, 20.0))
                counts['grille'] = 2
                continue
            if any(same_part(t, *target) for target in HOOD_REMOVE):
                counts['hood_removed'] = counts.get('hood_removed', 0) + 1
                continue
        elif section == 'front bumper':
            if any(same_part(t, *target) for target in BUMPER_REMOVE):
                counts['bumper_removed'] = counts.get('bumper_removed', 0) + 1
                continue
            if any(same_part(t, *target) for target in BUMPER_RECOLOUR):
                out.append(with_colour(s, GREY))
                counts['bumper_grey'] = counts.get('bumper_grey', 0) + 1
                continue
            if any(same_part(t, *target) for target in LOWER_TO_BLACK):
                out.append(with_colour(s, BLACK))
                counts['lower_black'] = counts.get('lower_black', 0) + 1
                continue
            if same_part(t, '6141.dat', -5.842160, -46.000000, 50.000020):
                out.append(s)
                out.append(with_z(LAMP_POS_TEMPLATE, 70.000020))
                out.append(with_z(LAMP_NEG_TEMPLATE, -70.000020))
                counts['outer_lamps'] = 2
                continue

        out.append(line)

    # Recount parts per section and rewrite NumOfBricks. Submodel headers count
    # their own .dat parts; the main header counts the expanded total, so apply
    # the net part delta to its original value (submodel references count too).
    section = ''
    per_section: dict[str, int] = {}
    new_dat = 0
    scanned: list[str] = []
    for line in out:
        s = line.strip()
        if s.upper().startswith('0 FILE '):
            section = s[7:].strip().lower()
            scanned.append(line)
            continue
        t = split(s)
        if t and t[0] == '1' and len(t) >= 15 and t[14].lower().endswith(('.dat', '.ldr')):
            per_section[section] = per_section.get(section, 0) + 1
            new_dat += 1
        scanned.append(line)

    orig_section = ''
    orig_main = None
    orig_dat = 0
    for line in text.splitlines():
        s = line.strip()
        if s.upper().startswith('0 FILE '):
            orig_section = s[7:].strip().lower()
            continue
        m = NUM_RE.match(line)
        if m and orig_main is None:
            orig_main = int(m.group(2))
        t = split(s)
        if t and t[0] == '1' and len(t) >= 15 and t[14].lower().endswith(('.dat', '.ldr')):
            orig_dat += 1
    main_total = (orig_main if orig_main is not None else orig_dat) + (new_dat - orig_dat)

    final: list[str] = []
    section = ''
    main_section = ''
    for line in scanned:
        s = line.strip()
        if s.upper().startswith('0 FILE '):
            section = s[7:].strip().lower()
            if not main_section:
                main_section = section
            final.append(line)
            continue
        m = NUM_RE.match(line)
        if m:
            n = main_total if section == main_section else per_section.get(section, 0)
            final.append(m.group(1) + str(n))
        else:
            final.append(line)
    per_section['main'] = main_total
    return '\n'.join(final) + ('\n' if text.endswith('\n') else ''), per_section


def main(src: Path, dst: Path) -> None:
    with zipfile.ZipFile(src) as zin:
        raw = zin.read('model.ldr').decode('utf-8-sig')
        text, counts = transform(raw)
        with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                data = zin.read(info.filename)
                if info.filename == 'model.ldr':
                    data = text.encode('utf-8')
                zout.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    print(f'wrote {dst}')
    for k, v in sorted(counts.items()):
        print(f'  {k:16s} {v}')


if __name__ == '__main__':
    main(Path(sys.argv[1]), Path(sys.argv[2]))
