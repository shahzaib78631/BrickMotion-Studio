"""Add twin center racing stripes to an 8-wide car by splitting top-deck 2x4 tiles.

Each target `87079` (Tile 2 x 4) on the hood/roof/trunk deck is split into two
`2431` (Tile 1 x 4) tiles along the car's width; the inner one is recoloured to
the stripe colour. The footprint and surface height are unchanged, so the stripe
is flush with the surrounding bodywork.

The `.io` is a ZIP whose `model.ldr` holds the assembly (hood, roof and trunk are
MPD submodels). Only `model.ldr` is rewritten; every other archive entry is
copied through untouched, matching how BrickMotion Studio reads `.io` files.
"""
from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

TILE_2X4 = '87079.dat'
TILE_1X4 = '2431.dat'
WHITE = 15  # LDraw White

# (section, part, x, y, z): a 2x4 deck tile whose footprint covers one stripe cell.
# Twin stripes occupy z in [-40,-20] and [20,40]; the two centre cells stay body colour.
TARGETS = {
    'hood': [
        (30.619570, -120.300800, 20.000030),
        (30.619610, -120.300800, -20.000020),
    ],
    'roof': [
        (-33.666670, -16.000000, 40.000000),
        (-33.666660, -16.000000, -40.000010),
        (46.333340, -16.000000, -40.000000),
        (46.333340, -16.000000, 40.000000),
    ],
    'trunk': [
        (-44.467320, -77.151260, 40.000030),
        (-44.467320, -77.151240, -39.999970),
    ],
}

NUM_RE = re.compile(r'^(\s*0\s+NumOfBricks\s+)(\d+)\s*$')


def split_line(line: str, stripe_color: int) -> list[str]:
    """Return two 1x4 tile lines: the stripe cell at z=+-30 and the body half beside it."""
    t = line.split()
    x, y, z = float(t[2]), float(t[3]), float(t[4])
    rot = t[5:14]
    color = int(t[1])
    stripe_z = 30.0 if z > 0 else -30.0
    body_z = 2.0 * z - stripe_z
    fmt = '%.6f'
    stripes = [
        (stripe_color, stripe_z),
        (color, body_z),
    ]
    return [
        f'1 {c} {fmt % x} {fmt % y} {fmt % zz} ' + ' '.join(rot) + f' {TILE_1X4}'
        for c, zz in stripes
    ]


def apply_stripes(text: str) -> tuple[str, dict[str, int]]:
    lines = text.splitlines()
    section = ''
    added: dict[str, int] = {}
    out: list[str] = []
    removed: dict[str, int] = {}
    for line in lines:
        s = line.strip()
        if s.upper().startswith('0 FILE '):
            section = s[7:].strip().lower()
            out.append(line)
            continue
        if s.startswith('1 '):
            t = s.split()
            if len(t) >= 15 and t[14].lower() == TILE_2X4:
                x, y, z = float(t[2]), float(t[3]), float(t[4])
                for tx, ty, tz in TARGETS.get(section, []):
                    if abs(x - tx) < 0.01 and abs(y - ty) < 0.01 and abs(z - tz) < 0.01:
                        out.extend(split_line(s, WHITE))
                        added[section] = added.get(section, 0) + 1
                        removed[section] = removed.get(section, 0) + 1
                        break
                else:
                    out.append(line)
                continue
        out.append(line)

    # Keep each submodel's brick count truthful (+1 per split tile).
    counts = {}
    section = ''
    final: list[str] = []
    for line in out:
        s = line.strip()
        if s.upper().startswith('0 FILE '):
            section = s[7:].strip().lower()
        m = NUM_RE.match(line)
        if m:
            n = int(m.group(2))
            # The main model header counts every expanded piece; submodels add their own splits.
            if section == '' or section.endswith('.io'):
                n += sum(added.values())
            else:
                n += added.get(section, 0)
            counts[section] = n
            final.append(m.group(1) + str(n))
        else:
            final.append(line)
    return '\n'.join(final) + ('\n' if text.endswith('\n') else ''), counts


def main(src: Path, dst: Path) -> None:
    with zipfile.ZipFile(src) as zin:
        names = zin.namelist()
        if 'model.ldr' not in names:
            raise SystemExit(f'{src}: no model.ldr')
        raw = zin.read('model.ldr').decode('utf-8-sig')
        text, counts = apply_stripes(raw)
        with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                data = zin.read(info.filename)
                if info.filename == 'model.ldr':
                    data = text.encode('utf-8')
                zout.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    print(f'wrote {dst}')
    for k, v in counts.items():
        print(f'  NumOfBricks[{k or "main"}] = {v}')


if __name__ == '__main__':
    main(Path(sys.argv[1]), Path(sys.argv[2]))
