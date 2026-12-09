"""E0: data ceiling and bar. Pick real small models, render six-view sheets, write a blind marking page.

    python/.venv/bin/python -m brickfit.e0 --out /Users/mac/Projects/BrickMotion-Data/brickfit/e0

Spec: docs/superpowers/specs/2026-12-09-surface-fit-subassembly-hypothesis-design.md (E0).
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path('/Users/mac/Projects/BrickMotion-Data')
SHOT = ROOT / 'native' / 'build' / 'render' / 'bmshot'
LDRAW = ROOT / 'public' / 'ldraw'

BN_BANDS = [(10, 20), (20, 40), (40, 80), (80, 120)]
BN_PER_BAND = 10
OMR_BAND = (10, 120)
OMR_COUNT = 20
SEED = 20261209

# (label, azimuth rad, elevation rad)
VIEWS = [('front-left', 0.6, 0.45), ('back-left', 2.2, 0.45), ('back-right', 3.8, 0.45),
         ('front-right', 5.4, 0.45), ('low side', 1.57, 0.08), ('top', 0.6, 1.25)]
CELL = (480, 360)


def _files(path: Path) -> dict[str, list[str]]:
    """Split an LDraw/MPD text into {lowercase file name: lines}; '' is the main model."""
    files: dict[str, list[str]] = {}
    cur, first = '', None
    for line in path.read_text(errors='replace').splitlines():
        m = re.match(r'\s*0\s+FILE\s+(.+?)\s*$', line)
        if m:
            cur = m.group(1).lower()
            first = first or cur
            files.setdefault(cur, [])
            continue
        if re.match(r'\s*0\s+NOFILE', line):
            continue
        files.setdefault(cur, []).append(line)
    if first is not None:
        files[''] = files.get(first, []) + files.get('', [])
    return files


def count_pieces(path: Path) -> int:
    """Instanced part count: submodels defined in the file are expanded, everything else is one part."""
    files = _files(path)
    memo: dict[str, int] = {}

    def count(name: str, depth: int = 0) -> int:
        if name in memo:
            return memo[name]
        n = 0
        for line in files.get(name, []):
            tok = line.split()
            if len(tok) >= 15 and tok[0] == '1':
                ref = ' '.join(tok[14:]).lower()
                n += count(ref, depth + 1) if ref in files and ref != name and depth < 32 else 1
        memo[name] = n
        return n

    return count('')


def pick(sizes: dict[Path, int], bands: list[tuple[int, int]], per_band: int, seed: int) -> dict[str, list[Path]]:
    """Seeded draw of up to per_band models per [lo, hi) band, in a shuffled order (extras follow, for replacements)."""
    return {f'{lo}-{hi}': _band_pool(sizes, lo, hi, seed)[:per_band] for lo, hi in bands}


def _band_pool(sizes, lo, hi, seed):
    cands = sorted(p for p, n in sizes.items() if lo <= n < hi)
    random.Random(f'{seed}-{lo}-{hi}').shuffle(cands)
    return cands


def render_sheet(model: Path, out: Path) -> bool:
    from PIL import Image
    env = dict(os.environ, BM_LDRAW_DIR=str(LDRAW))
    w, h = CELL
    sheet = Image.new('RGB', (3 * w, 2 * h), (246, 247, 248))
    with tempfile.TemporaryDirectory() as tmp:
        for i, (_, az, el) in enumerate(VIEWS):
            png = Path(tmp) / f'{i}.png'
            r = subprocess.run([str(SHOT), str(model), '--out', str(png), '--size', f'{w}x{h}', '--azimuth', str(az),
                                '--elevation', str(el), '--lights-fixed'], capture_output=True, text=True, env=env,
                               timeout=180)
            if r.returncode or not png.exists():
                print(f'render failed {model}: {r.stderr.strip()[:200]}', file=sys.stderr)
                return False
            with Image.open(png) as im:
                sheet.paste(im.convert('RGB'), ((i % 3) * w, (i // 3) * h))
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return True


def bricknet_caption(path: Path) -> str:
    for line in path.read_text(errors='replace').splitlines()[:3]:
        if line.startswith('0 ') and not line.startswith(('0 Name:', '0 Author:')):
            return line[2:].strip()
    return ''


def omr_names() -> dict[str, str]:
    with open(DATA / 'omr' / 'sets.csv') as f:
        return {r['set_num']: r['name'] for r in csv.DictReader(f)}


def write_page(rows: list[dict], out: Path, notes: list[str]) -> None:
    cards = []
    for r in rows:
        cards.append(f'''<section class="card" data-id="{html.escape(r['id'])}">
<div class="head"><b>#{r['n']}</b> <span class="meta">{r['pieces']} pieces</span>
<button class="rev">reveal</button><span class="hidden name">{html.escape(r['source'])} · {html.escape(r['name'])}</span></div>
<img src="{html.escape(r['sheet'])}" loading="lazy">
<div class="marks">
<span class="grp" data-k="pass"><button data-v="yes">Meets my bar</button><button data-v="no">Doesn't</button></span>
<span class="grp" data-k="whole"><button data-v="whole">Whole object</button><button data-v="fragment">Fragment / abstract</button></span>
<input class="note" placeholder="note (optional)"></div></section>''')
    note_html = ''.join(f'<li>{html.escape(n)}</li>' for n in notes)
    out.write_text(f'''<!DOCTYPE html><html><head><meta charset="utf-8"><title>Brickfit E0: mark the bar</title><style>
body{{font:14px -apple-system,system-ui,sans-serif;background:#f4f5f7;color:#1f2a38;margin:0}}
header{{position:sticky;top:0;background:#fff;border-bottom:1px solid #dde1e6;padding:12px 24px;z-index:2;display:flex;gap:16px;align-items:center}}
header p{{margin:0;flex:1;color:#56606d}} main{{max-width:1480px;margin:0 auto;padding:16px 24px}}
.card{{background:#fff;border:1px solid #dde1e6;border-radius:10px;margin:0 0 18px;overflow:hidden}}
.head{{padding:10px 14px;display:flex;gap:12px;align-items:center}} .meta{{color:#7a8491}}
.card img{{width:100%;display:block;background:#f6f7f8}} .marks{{padding:10px 14px;display:flex;gap:18px;align-items:center;flex-wrap:wrap}}
button{{font:inherit;border:1px solid #c9ced6;background:#fff;border-radius:7px;padding:6px 12px;cursor:pointer}}
.grp button.on{{background:#2f6fde;border-color:#2f6fde;color:#fff}} .hidden{{display:none}} .name{{color:#56606d}}
.note{{flex:1;min-width:200px;font:inherit;padding:6px 10px;border:1px solid #c9ced6;border-radius:7px}}
#copy{{background:#2f6fde;color:#fff;border-color:#2f6fde}} ul{{margin:6px 0 0;color:#56606d}}
</style></head><body><header><p><b>E0: does real data at this size meet your bar?</b> Judge each sheet by eye before revealing what it is.
<span id="count"></span></p><button id="copy">Copy results</button></header><main><ul>{note_html}</ul>{''.join(cards)}</main>
<script>
const KEY='brickfit-e0-marks';const S=JSON.parse(localStorage.getItem(KEY)||'{{}}');
const save=()=>{{localStorage.setItem(KEY,JSON.stringify(S));const n=Object.values(S).filter(m=>m.pass&&m.whole).length;
document.getElementById('count').textContent=` · ${{n}} of {len(rows)} fully marked`;}};
document.querySelectorAll('.card').forEach(c=>{{const id=c.dataset.id;S[id]=S[id]||{{}};
c.querySelectorAll('.grp').forEach(g=>{{const k=g.dataset.k;g.querySelectorAll('button').forEach(b=>{{
if(S[id][k]===b.dataset.v)b.classList.add('on');
b.onclick=()=>{{g.querySelectorAll('button').forEach(x=>x.classList.remove('on'));b.classList.add('on');S[id][k]=b.dataset.v;save();}};}});}});
const note=c.querySelector('.note');note.value=S[id].note||'';note.oninput=()=>{{S[id].note=note.value;save();}};
c.querySelector('.rev').onclick=()=>c.querySelector('.name').classList.toggle('hidden');}});
document.getElementById('copy').onclick=async()=>{{const out=[...document.querySelectorAll('.card')].map(c=>({{id:c.dataset.id,...S[c.dataset.id]}}));
const t=JSON.stringify(out);try{{await navigator.clipboard.writeText(t);document.getElementById('copy').textContent='Copied';}}catch(e){{window.prompt('Copy this and paste it to Claude:',t);}}}};save();
</script></body></html>''')


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', type=Path, default=DATA / 'brickfit' / 'e0')
    a = ap.parse_args()
    out: Path = a.out
    (out / 'sheets').mkdir(parents=True, exist_ok=True)

    bn_dir = DATA / 'bricknet' / 'models'
    bn_sizes = {p: count_pieces(p) for p in sorted(bn_dir.glob('sft_*.ldr'))}
    omr_files = [p for d in sorted((DATA / 'omr' / 'models').iterdir()) if d.is_dir()
                 for p in sorted(d.glob(f'{d.name}.*')) if p.suffix.lower() in ('.mpd', '.ldr')]
    omr_sizes = {p: count_pieces(p) for p in omr_files}
    names = omr_names()

    plan = [('BrickNet', f'{lo}-{hi}', _band_pool(bn_sizes, lo, hi, SEED), BN_PER_BAND, bn_sizes) for lo, hi in BN_BANDS]
    plan.append(('OMR', f'{OMR_BAND[0]}-{OMR_BAND[1]}', _band_pool(omr_sizes, *OMR_BAND, SEED), OMR_COUNT, omr_sizes))

    rows, notes = [], []
    for source, band, pool, want, sizes in plan:
        got = 0
        for p in pool:
            if got == want:
                break
            rid = f'{source.lower()}:{p.stem}'
            sheet = out / 'sheets' / f'{source.lower()}_{p.stem}.png'
            if not sheet.exists() and not render_sheet(p, sheet):
                continue
            name = bricknet_caption(p) if source == 'BrickNet' else names.get(p.stem, p.stem)
            rows.append({'id': rid, 'source': source, 'band': band, 'file': str(p), 'pieces': sizes[p],
                         'name': name, 'sheet': f'sheets/{sheet.name}'})
            got += 1
            print(f'{source} {band}: {got}/{want} {p.name} ({sizes[p]} pieces)', flush=True)
        notes.append(f'{source} {band} pieces: {got} models from {len(pool)} candidates')
    random.Random(SEED).shuffle(rows)
    for i, r in enumerate(rows, 1):
        r['n'] = i
    (out / 'manifest.json').write_text(json.dumps({'seed': SEED, 'notes': notes, 'rows': rows}, indent=1))
    write_page(rows, out / 'mark.html', notes)
    print('\n'.join(notes))
    print(out / 'mark.html')


if __name__ == '__main__':
    main()
