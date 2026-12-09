"""E1 unit sheet: the top 100 units of 3+ parts (support x size), one render each, plus a marking page.

    python/.venv/bin/python -m brickfit.unit_sheet
"""
from __future__ import annotations

import html
import json
import os
import subprocess
from pathlib import Path

from .cover import part_desc, unit_kind
from .ldraw import DATA, LDRAW, ROOT

E1 = DATA / 'brickfit' / 'e1'
SHOT = ROOT / 'native' / 'build' / 'render' / 'bmshot'
COLOURS = [4, 1, 14, 2, 15, 25, 5, 71]  # red, blue, yellow, green, white, orange, purple, grey: one per member
TOP = 100


def unit_ldr(u: dict) -> str:
    lines = [f"0 unit {u['key']} support {u['support']}"]
    for k, (part, t, R) in enumerate(u['template']):
        nums = ' '.join(f'{float(v) + 0.0:g}' for v in [*t, *R])
        lines.append(f'1 {COLOURS[k % len(COLOURS)]} {nums} {part}.dat')
    return '\n'.join(lines) + '\n'


def _pieces(u: dict) -> list:
    import numpy as np
    from .ldraw import Piece
    return [Piece(p, np.array(R, float).reshape(3, 3), np.array(t, float)) for p, t, R in u['template']]


def maximal(all_units: list[dict], n: int) -> list[dict]:
    """Most-supported units of 3+ parts that are not a slice of a larger unit with >= 80% of their support."""
    from .cover import Matcher
    big = sorted((u for u in all_units if u['size'] >= 4), key=lambda u: -u['support'])
    out = []
    for u in sorted((u for u in all_units if u['size'] >= 3), key=lambda u: (-u['support'], u['key'])):
        m = Matcher([u])
        parents = (b for b in big if b['size'] > u['size'] and b['support'] >= 0.8 * u['support'])
        if any(m.find(_pieces(b)) for b in parents):
            continue
        out.append(u)
        if len(out) == n:
            break
    return out


def main() -> None:
    units = maximal(json.loads((E1 / 'units.json').read_text()), TOP)
    d = E1 / 'units_top100'
    d.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, BM_LDRAW_DIR=str(LDRAW))
    cards = []
    for rank, u in enumerate(units, 1):
        ldr = d / f'{rank:03d}.ldr'
        png = d / f'{rank:03d}.png'
        ldr.write_text(unit_ldr(u))
        if not png.exists():
            subprocess.run([str(SHOT), str(ldr), '--out', str(png), '--size', '320x320', '--azimuth', '0.6',
                            '--elevation', '0.5', '--lights-fixed'], env=env, capture_output=True, timeout=120)
        parts = ', '.join(f'{p} {part_desc(p)}' for p, _, _ in u['template'])
        cards.append(f'''<div class="card" data-id="{u['key']}"><img src="units_top100/{png.name}">
<div class="cap"><b>#{rank}</b> · {u['size']} parts · in {u['support']} models · {unit_kind(u)}</div>
<div class="parts">{html.escape(parts)}</div>
</div>''')
    (E1 / 'units.html').write_text(f'''<!DOCTYPE html><html><head><meta charset="utf-8"><title>E1: most common sub-assemblies</title><style>
body{{font:13px -apple-system,system-ui,sans-serif;background:#f4f5f7;color:#1f2a38;margin:0}}
header{{position:sticky;top:0;background:#fff;border-bottom:1px solid #dde1e6;padding:12px 24px;display:flex;gap:16px;align-items:center;z-index:2}}
header p{{margin:0;flex:1;color:#56606d}} main{{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:14px;padding:16px 24px}}
.card{{background:#fff;border:1px solid #dde1e6;border-radius:10px;overflow:hidden}} .card img{{width:100%;display:block;background:#f6f7f8}}
.cap{{padding:8px 10px 2px}} .parts{{padding:0 10px 6px;color:#7a8491;font-size:11px;height:44px;overflow:auto}}
.grp{{display:flex;gap:6px;padding:0 10px 10px}} button{{font:inherit;border:1px solid #c9ced6;background:#fff;border-radius:7px;padding:5px 9px;cursor:pointer}}
button.on{{background:#2f6fde;border-color:#2f6fde;color:#fff}} #copy{{background:#2f6fde;color:#fff;border-color:#2f6fde}}
</style></head><body><header><p><b>E1: the most common sub-assemblies in BrickNet.</b> Colours only tell the parts apart (the units are colour-blind).
Most common units of 3+ parts that are not just a slice of a bigger common unit. For looking only, no marking needed.</p></header>
<main>{''.join(cards)}</main></body></html>''')
    print(E1 / 'units.html')


if __name__ == '__main__':
    main()
