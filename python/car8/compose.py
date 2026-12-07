"""Make a car from the front, cabin and rear of reference cars on the same 65634 base.

Each reference must be flat and in its base's frame (norm.ldr: the 65634 at the origin, -Z front).
A piece belongs to the front when its origin lies ahead of the first seam (z < front seam), to the
rear when it lies behind the second (z > rear seam), and to the cabin otherwise; the base comes
from the cabin car. The result is a flat .ldr to check with `bm car8 adopt` (every piece must mate
something), `bm car8 check --real` and holes.py.

Reference-derived cars are internal: they stay in the scratchpad or BrickMotion-Data, never in
native/data or the app (owner, 2026-12-06).

Usage: compose.py --front A/norm.ldr --cabin B/norm.ldr --rear C/norm.ldr [--seams -70,90]
       [--front-cut z] [--rear-cut z] [--unify] [--support cabin/edges.tsv] --out car.ldr
"""
import argparse


def pieces(path):
    out = []
    for line in open(path, encoding='utf-8-sig'):
        f = line.split()
        if len(f) >= 15 and f[0] == '1':
            out.append((float(f[4]), f[-1].lower(), line.rstrip('\r\n')))
    return out


# Neutral colours (black, greys, silver; white is a body colour) and
# transparent ones are kept; the body colour is the most used of the rest.
NEUTRAL = {'0', '71', '72', '7', '8', '179', '256', '1000'}


def body(path):
    count = {}
    for line in open(path, encoding='utf-8-sig'):
        f = line.split()
        if len(f) >= 15 and f[0] == '1' and f[1] not in NEUTRAL and not (30 <= int(f[1]) < 60):
            count[f[1]] = count.get(f[1], 0) + 1
    return max(count, key=count.get) if count else None


def recolour(line, old, new):
    f = line.split()
    if old and new and f[1] == old:
        f[1] = new
        return ' '.join(f)
    return line


def zone(z, part, seams):
    if part == '65634.dat':
        return 'cabin'
    return 'front' if z < seams[0] else 'rear' if z > seams[1] else 'cabin'


def supports(cabin, edges, seams):
    """Pieces of the cabin car outside its cabin that hold the cabin up: what each cabin piece was
    placed onto when that car was rebuilt (`bm car8 adopt --edges` lists each mate as placed piece
    a, then newcomer b), followed down to the base through pieces outside the cabin."""
    import csv
    own = pieces(cabin)
    inside = {f'p{i}' for i, (z, part, _) in enumerate(own) if zone(z, part, seams) == 'cabin'}
    under = {}
    for r in csv.DictReader(open(edges), delimiter='\t'):
        if r['a'] != 'base':
            under.setdefault(r['b'], set()).add(r['a'])
    seen, todo = set(), list(inside)
    while todo:
        for n in under.get(todo.pop(), ()):
            if n not in inside and n not in seen:
                seen.add(n)
                todo.append(n)
    return sorted(int(p[1:]) for p in seen)


def compose(front, cabin, rear, seams, frontCut=None, rearCut=None, unify=False, edges=None):
    """Each source may be cut at its own seam: the front car ahead of `frontCut`, the rear car
    behind `rearCut` (both default to the cabin car's seams). With `edges` (the cabin car's mates),
    the pieces the cabin hangs on in a front or rear taken from another car come too, first, so
    they win where they meet that car's pieces (`bm car8 adopt --clash`)."""
    cuts = {'front': [frontCut if frontCut is not None else seams[0], seams[1]], 'cabin': seams,
            'rear': [seams[0], rearCut if rearCut is not None else seams[1]]}
    lines = []
    paint = body(cabin) if unify else None
    if edges:
        own = pieces(cabin)
        keep = [i for i in supports(cabin, edges, seams)
                if (zone(own[i][0], own[i][1], seams) == 'front' and front != cabin) or (zone(own[i][0], own[i][1], seams) == 'rear' and rear != cabin)]
        lines.append(f'0 // what the cabin hangs on, from {cabin}')
        lines += [recolour(own[i][2], None, None) for i in keep]
    order = (('front', front), ('cabin', cabin), ('rear', rear))
    if edges:  # the cabin car first: `bm car8 adopt --first N` places it before the graft
        order = sorted(order, key=lambda o: o[1] != cabin)
    for name, path in order:
        lines.append(f'0 // {name} from {path}')
        own = body(path) if unify else None
        lines += [recolour(line, own, paint) for z, part, line in pieces(path) if zone(z, part, cuts[name]) == name]
    return lines


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--front', required=True)
    ap.add_argument('--cabin', required=True)
    ap.add_argument('--rear', required=True)
    ap.add_argument('--seams', default='-70,90')
    ap.add_argument('--front-cut', type=float)
    ap.add_argument('--rear-cut', type=float)
    ap.add_argument('--unify', action='store_true', help="paint each source's body colour in the cabin car's")
    ap.add_argument('--support', help="the cabin car's mates (bm car8 adopt --edges): bring what its cabin hangs on")
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    seams = [float(s) for s in a.seams.split(',')]
    lines = compose(a.front, a.cabin, a.rear, seams, a.front_cut, a.rear_cut, a.unify, a.support)
    with open(a.out, 'w') as f:
        f.write('0 composed car (internal: reference-derived)\n' + '\n'.join(lines) + '\n')
    print(f'{sum(1 for l in lines if l.startswith("1 "))} pieces -> {a.out}')
    # Which car each run of pieces came from, for `bm car8 adopt --donors`.
    runs, n, ids, cur = [], 0, {}, None
    for l in lines:
        if l.startswith('0 // '):
            src = l.rsplit(' from ', 1)[1]
            cur = ids.setdefault(src, len(ids))
            if not runs or runs[-1][1] != cur:
                runs.append((n, cur))
        n += l.startswith('1 ')
    print('donors ' + ','.join(f'{i}:{c}' for i, c in runs))
    if a.support:  # pieces before the first part grafted from another car
        first = 0
        for l in lines:
            if l.startswith('0 // ') and a.cabin not in l:
                break
            first += l.startswith('1 ')
        print(f'first {first}')
