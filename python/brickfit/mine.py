"""E1 miner: frequent connected sub-assemblies (2-8 parts) from BrickNet's true joint graphs.

    python/.venv/bin/python -m brickfit.mine [--limit N] [--workers W] [--out DIR]

Level by level: size-k instances are grown only from size-(k-1) instances whose key is frequent
(support >= MIN_SUPPORT distinct models). Support counts models after duplicate builds are merged
and held-out / containment rows are dropped (spec E1, amended 7cb70521).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bricknet'))
import decode  # noqa: E402

from . import ldraw  # noqa: E402
from .ldraw import DATA, Piece, norm_name, read_model  # noqa: E402
from .units import template, unit_key  # noqa: E402

BN = DATA / 'bricknet'
E0 = DATA / 'brickfit' / 'e0'
OUT = DATA / 'brickfit' / 'e1'
MIN_SUPPORT = 20
MAX_SIZE = 8
MAX_INST = 4000
SOFT = {'hinge', 'ball'}

_W: dict = {}


def _init() -> None:
    _W['arrs'] = decode.load(BN / 'sft.npz')
    _W['cat'] = decode.Catalog(BN)


def row_graph(i: int) -> tuple[list[Piece], dict[int, set[int]]]:
    """Pieces (index = position in the largest piece) and rigid adjacency for BrickNet sft row i."""
    arrs, cat = _W['arrs'], _W['cat']
    pids, cols, edges = decode.model(arrs, i)
    order, poses = decode.realise(cat, pids, edges)
    at = {n: j for j, n in enumerate(order)}
    pieces = [Piece(norm_name(cat.stems[pids[n]]), m[:3, :3].copy(), m[:3, 3].copy(), int(cols[n]))
              for n, m in zip(order, poses)]
    kinds: dict[tuple[int, int], set[str]] = {}
    for a, _, b, _, kind, *_ in edges:
        if a in at and b in at and a != b:
            kinds.setdefault((min(at[a], at[b]), max(at[a], at[b])), set()).add(kind)
    adj: dict[int, set[int]] = {j: set() for j in range(len(pieces))}
    for (u, v), ks in kinds.items():
        if ks - SOFT:
            adj[u].add(v)
            adj[v].add(u)
    return pieces, adj


def instances(pieces, adj, freq: list[set[str]], upto: int) -> tuple[dict[int, dict[frozenset, str]], bool]:
    """Instances by size, keyed: size 2 = all rigid pairs; size k grows only from frequent size k-1.
    freq[k] is the frequent key set for size k (used for k < upto)."""
    capped = False
    out: dict[int, dict[frozenset, str]] = {}
    cur = {frozenset((u, v)) for u in adj for v in adj[u] if u < v}
    for k in range(2, upto + 1):
        if len(cur) > MAX_INST:
            cur = set(sorted(cur, key=lambda s: sorted(s))[:MAX_INST])
            capped = True
        keyed = {s: unit_key([pieces[j] for j in s]) for s in cur}
        out[k] = keyed
        if k == upto:
            break
        keep = [s for s, key in keyed.items() if key in freq[k]]
        cur = {s | {v} for s in keep for u in s for v in adj[u] if v not in s}
    return out, capped


def _signature(pieces) -> tuple:
    return tuple(sorted(p.part for p in pieces))  # colour-blind: a recoloured copy is the same build


def _work(args):
    i, k, freq = args
    pieces, adj = row_graph(i)
    inst, capped = instances(pieces, adj, freq, k)
    keys = inst.get(k, {})
    first: dict[str, list[int]] = {}
    for s, key in keys.items():
        first.setdefault(key, sorted(s))
    return i, set(keys.values()), first, capped


def _scan(i):
    pieces, _ = row_graph(i)
    return i, _signature(pieces), Counter(p.part for p in pieces)


def held_out() -> tuple[set[int], list[Counter]]:
    ids = json.loads((E0 / 'good_set.json').read_text())['held_out']
    rows, bags = set(), []
    for rid in ids:
        src, name = rid.split(':')
        if src == 'bricknet':
            rows.add(int(name.split('_')[1]))
        else:
            d = DATA / 'omr' / 'models' / name
            f = next(p for p in sorted(d.glob(f'{name}.*')) if p.suffix.lower() in ('.mpd', '.ldr'))
            bags.append(Counter(p.part for p in read_model(f)))
    return rows, bags


def _contained(a: Counter, b: Counter) -> bool:
    inter = sum((a & b).values())
    return inter >= 0.8 * sum(a.values()) or inter >= 0.8 * sum(b.values())


def select_rows(limit: int | None, pool: Pool) -> tuple[list[int], dict]:
    n = len(np.load(BN / 'sft.npz')['node_ptr']) - 1
    rows = list(range(n if limit is None else min(n, limit)))
    hold_rows, omr_bags = held_out()
    scans = pool.map(_scan, sorted(set(rows) | hold_rows), chunksize=64)
    by = {i: (sig, bag) for i, sig, bag in scans}
    hold_bags = [by[i][1] for i in hold_rows] + omr_bags
    seen, keep, drop = set(), [], Counter()
    for i in rows:
        sig, bag = by[i]
        if i in hold_rows:
            drop['held_out'] += 1
        elif sig in seen:
            drop['duplicate'] += 1
        elif sum(bag.values()) >= 8 and any(_contained(bag, h) for h in hold_bags):
            drop['contains_or_inside_held_out'] += 1
        else:
            seen.add(sig)
            keep.append(i)
    return keep, {'rows_considered': len(rows), 'kept': len(keep), **drop}


def mine(rows: list[int], pool: Pool, log) -> tuple[dict, dict]:
    freq: list[set[str]] = [set(), set()]
    units: dict[str, dict] = {}
    stats = {}
    for k in range(2, MAX_SIZE + 1):
        t0 = time.time()
        support: Counter = Counter()
        example: dict[str, tuple[int, list[int]]] = {}
        capped = 0
        for i, keys, first, cap in pool.imap_unordered(_work, [(i, k, freq) for i in rows], chunksize=32):
            support.update(keys)
            capped += cap
            for key, nodes in first.items():
                if key not in example or i < example[key][0]:
                    example[key] = (i, nodes)
        fk = {key for key, c in support.items() if c >= MIN_SUPPORT}
        freq.append(fk)
        for key in fk:
            units[key] = {'key': key, 'size': k, 'support': support[key], 'example': example[key]}
        stats[k] = {'candidates': len(support), 'frequent': len(fk), 'capped_rows': capped,
                    'seconds': round(time.time() - t0, 1)}
        log(f'size {k}: {len(support)} candidates, {len(fk)} frequent, {capped} capped rows, {stats[k]["seconds"]} s')
        if not fk:
            break
    return units, stats


def _template(args):
    key, (i, nodes) = args
    pieces, _ = row_graph(i)
    sub = [pieces[j] for j in nodes]
    assert unit_key(sub) == key
    return key, template(sub)


def _sym_of(part):
    return part, ldraw._compute_sym(part)


def warm_sym(workers: int) -> None:
    """Every BrickNet part's symmetry group, computed once and cached for the spawned workers."""
    cache = json.loads(ldraw.SYM_CACHE.read_text()) if ldraw.SYM_CACHE.exists() else {}
    stems = json.loads((BN / 'part_names.json').read_text())
    todo = sorted({norm_name(s) for s in stems} - set(cache))
    if todo:
        with Pool(workers) as pool:
            cache.update(dict(pool.imap_unordered(_sym_of, todo, chunksize=64)))
        ldraw.SYM_CACHE.parent.mkdir(parents=True, exist_ok=True)
        ldraw.SYM_CACHE.write_text(json.dumps(cache))
    ldraw._SYM = cache


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int)
    ap.add_argument('--workers', type=int, default=9)
    ap.add_argument('--out', type=Path, default=OUT)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    tag = f'_pilot{a.limit}' if a.limit else ''

    def log(msg):
        print(msg, flush=True)

    t0 = time.time()
    warm_sym(a.workers)
    log(f'symmetry cache ready ({round(time.time() - t0)} s)')
    with Pool(a.workers, initializer=_init) as pool:
        rows, sel = select_rows(a.limit, pool)
        log(f'rows: {sel}')
        units, stats = mine(rows, pool, log)
        for key, tpl in pool.imap_unordered(_template, [(k, u['example']) for k, u in units.items()], chunksize=64):
            units[key]['template'] = tpl
    ranked = sorted(units.values(), key=lambda u: (-u['support'] * u['size'], u['key']))
    (a.out / f'units{tag}.json').write_text(json.dumps(ranked))
    (a.out / f'mine{tag}.json').write_text(json.dumps({'selection': sel, 'levels': stats, 'rows': rows,
                                                       'seconds': round(time.time() - t0)}, indent=1))
    log(f'{len(units)} units in {round(time.time() - t0)} s -> {a.out}')


if __name__ == '__main__':
    main()
