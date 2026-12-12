"""E1 coverage: tile each held-out good-set model with non-overlapping unit instances found by pose.

    python/.venv/bin/python -m brickfit.cover [--units e1/units.json]

Instances are found by pose alone (OMR files have no joint graph): anchor a template on every piece of
the anchor part under each of its symmetries, look up the other members at their expected positions,
and confirm with unit_key. Tiles: larger units first, then higher support, never overlapping.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

import numpy as np

from .ldraw import DATA, Piece, _lib_file, read_model, sym_group
from .units import canon_R, unit_key

E0 = DATA / 'brickfit' / 'e0'
E1 = DATA / 'brickfit' / 'e1'
VOCABS = (500, 1000, 2000, 5000, 'all')
MIN_SIZES = (2, 3, 4)


def _pos(t) -> tuple:
    return tuple(int(x) + 0 for x in np.round(t))


class Matcher:
    def __init__(self, units: list[dict]):
        self.units = {u['key']: u for u in units}
        self.by_anchor: dict[str, list[dict]] = defaultdict(list)
        for u in units:
            anchor = next(e for e in u['template'] if tuple(e[1]) == (0, 0, 0) and e[0] == min(x[0] for x in u['template']))
            self.by_anchor[anchor[0]].append(u)

    def find(self, pieces: list[Piece]) -> list[tuple[str, frozenset]]:
        at: dict[tuple, list[int]] = defaultdict(list)
        for j, p in enumerate(pieces):
            at[(p.part, _pos(p.t))].append(j)
        found: set[tuple[str, frozenset]] = set()
        for j, p in enumerate(pieces):
            for u in self.by_anchor.get(p.part, ()):
                tpl = u['template']
                for S in sym_group(p.part):
                    A = p.R @ S
                    used, anchored, ok = {j}, False, True
                    for part, t, R in tpl:
                        R = tuple(R)
                        if not anchored and part == p.part and tuple(t) == (0, 0, 0) and canon_R(part, A.T @ p.R) == R:
                            anchored = True
                            continue
                        want = _pos(p.t + A @ np.array(t, float))
                        hit = next((q for q in at.get((part, want), ())
                                    if q not in used and canon_R(part, A.T @ pieces[q].R) == R), None)
                        if hit is None:
                            ok = False
                            break
                        used.add(hit)
                    if ok and anchored:
                        s = frozenset(used)
                        if unit_key([pieces[q] for q in s]) == u['key']:
                            found.add((u['key'], s))
        return sorted(found, key=lambda x: (x[0], sorted(x[1])))


def tile(instances, units: dict[str, dict]) -> list[tuple[str, frozenset]]:
    order = sorted(instances, key=lambda x: (-len(x[1]), -units[x[0]]['support'], x[0], sorted(x[1])))
    taken: set[int] = set()
    out = []
    for key, s in order:
        if not (s & taken):
            out.append((key, s))
            taken |= s
    return out


def covered(n: int, tiles, min_size: int) -> int:
    return sum(len(s) for _, s in tiles if len(s) >= min_size)


@lru_cache(maxsize=None)
def part_desc(part: str) -> str:
    for ref in (f'{part}.dat', f'{part}b.dat', f'{part}a.dat'):
        f = _lib_file(ref)
        if f is not None:
            for line in f.read_text(errors='replace').splitlines():
                if line.startswith('0 '):
                    return line[2:].strip().lstrip('~=_')
    return ''


def unit_kind(u: dict) -> str:
    descs = [part_desc(p) for p, _, _ in u['template']]
    if all(d.startswith('Minifig') for d in descs) or all(re.search(r'Wheel|Tyre|Tire|Rim', d) for d in descs):
        return 'stock'
    if all(re.fullmatch(r'(Plate|Brick) +\d+ x +\d+', d) for d in descs):
        return 'basic'
    return 'other'


def good_models() -> list[tuple[str, list[Piece]]]:
    from . import mine
    mine._init()
    out = []
    for rid in json.loads((E0 / 'good_set.json').read_text())['held_out']:
        src, name = rid.split(':')
        if src == 'bricknet':
            out.append((rid, mine.row_graph(int(name.split('_')[1]))[0]))
        else:
            d = DATA / 'omr' / 'models' / name
            f = next(p for p in sorted(d.glob(f'{name}.*')) if p.suffix.lower() in ('.mpd', '.ldr'))
            out.append((rid, read_model(f)))
    return out


def round_trip(units: list[dict], rows: list[int], n: int = 20) -> dict:
    """Matcher vs miner on mined BrickNet rows: share of miner instances (3+ parts, kept keys) the matcher finds."""
    from . import mine
    mine._init()
    freq = [set() for _ in range(mine.MAX_SIZE + 1)]
    for u in units:
        freq[u['size']].add(u['key'])
    m = Matcher(units)
    want = got = 0
    rng = np.random.default_rng(0)
    for i in rng.choice(rows, size=min(n, len(rows)), replace=False):
        pieces, adj = mine.row_graph(int(i))
        inst, _ = mine.instances(pieces, adj, freq, mine.MAX_SIZE)
        miner = {(k, s) for size, d in inst.items() if size >= 3 for s, k in d.items() if k in freq[size]}
        found = set(m.find(pieces))
        want += len(miner)
        got += len(miner & found)
    return {'rows': n, 'miner_instances': want, 'matcher_found': got, 'recall': round(got / want, 4) if want else None}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--units', type=Path, default=E1 / 'units.json')
    ap.add_argument('--mine', type=Path, default=E1 / 'mine.json')
    a = ap.parse_args()
    ranked = json.loads(a.units.read_text())
    rows = json.loads(a.mine.read_text())['rows']
    models = good_models()
    report: dict = {'round_trip': round_trip(ranked, rows), 'vocab': {}, 'models': {}}
    sets = {'good': models, 'control': control_models(rows, models)}
    report['control_rows'] = [rid for rid, _ in sets['control']]
    report['omr_part_presence'] = omr_part_presence(ranked, models)
    for V in VOCABS:
        vocab = ranked if V == 'all' else ranked[:V]
        report['vocab'][V] = {name: measure(Matcher(vocab), {u['key']: u for u in vocab}, ms_) for name, ms_ in sets.items()}
        print(V, {n: r['pooled'] for n, r in report['vocab'][V].items()}, flush=True)
        if V == 2000:
            report['models'] = report['vocab'][V]['good'].pop('per')
        else:
            for r in report['vocab'][V].values():
                r.pop('per')
    (E1 / 'coverage.json').write_text(json.dumps(report, indent=1))


def measure(m: Matcher, units: dict, models) -> dict:
    tot, cov, kinds, per = 0, Counter(), Counter(), {}
    src_tot, src_cov = Counter(), Counter()
    for rid, pieces in models:
        tiles = tile(m.find(pieces), units)
        tot += len(pieces)
        src = rid.split(':')[0]
        src_tot[src] += len(pieces)
        row = {}
        for ms in MIN_SIZES:
            c = covered(len(pieces), tiles, ms)
            cov[ms] += c
            if ms == 3:
                src_cov[src] += c
            row[f'{ms}+'] = round(c / len(pieces), 3)
        for key, s in tiles:
            if len(s) >= 3:
                kinds[unit_kind(units[key])] += len(s)
        per[rid] = {'pieces': len(pieces), **row}
    return {'pooled': {f'{ms}+': round(cov[ms] / tot, 3) for ms in MIN_SIZES},
            'mean_per_model': {f'{ms}+': round(float(np.mean([p[f'{ms}+'] for p in per.values()])), 3) for ms in MIN_SIZES},
            '3+_by_source': {k: round(src_cov[k] / src_tot[k], 3) for k in src_tot},
            'share_of_3plus_coverage': {k: round(v / max(1, cov[3]), 3) for k, v in kinds.items()},
            'per': per}


def control_models(rows: list[int], good) -> list[tuple[str, list[Piece]]]:
    """Mined rows (in-sample) size-matched to the good set: nearest piece count, no reuse."""
    from . import mine
    rng = np.random.default_rng(1)
    pool = {}
    for i in rng.choice(rows, size=min(3000, len(rows)), replace=False):
        pool[int(i)] = mine.row_graph(int(i))[0]
    out = []
    for _, pieces in good:
        i = min(pool, key=lambda r: (abs(len(pool[r]) - len(pieces)), r))
        out.append((f'control:sft_{i:05d}', pool.pop(i)))
    return out


def omr_part_presence(units: list[dict], models) -> dict:
    vocab_parts = {p for u in units for p, _, _ in u['template']}
    have = tot = 0
    for rid, pieces in models:
        if rid.startswith('omr'):
            tot += len(pieces)
            have += sum(p.part in vocab_parts for p in pieces)
    return {'omr_pieces': tot, 'part_in_any_unit': have, 'share': round(have / tot, 3) if tot else None}


if __name__ == '__main__':
    main()
