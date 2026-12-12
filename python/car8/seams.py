"""Seam census for a reference car rebuilt by `bm car8 adopt --edges`.

For each cut position z (a plane across the car), counts the mates between a piece in front of the
plane and one behind it (pieces sided by origin). Low counts are the car's natural seams: a module
cut there hangs on few attachments. Prints the profile and the lowest cut in the front and rear
windows. Usage: seams.py norm.ldr edges.tsv [--detail z]"""
import csv
import sys


def load(norm, edges):
    lines = [l.split() for l in open(norm, encoding='utf-8-sig')]
    pieces = [f for f in lines if len(f) >= 15 and f[0] == '1']
    z = {'base': float(pieces[0][4])} if pieces[0][-1].lower() == '65634.dat' else {}
    for i, f in enumerate(pieces):
        z[f'p{i}'] = float(f[4])
    rows = list(csv.DictReader(open(edges), delimiter='\t'))
    for r in rows:  # labels must name the same part as the file
        for k, part in (('a', 'partA'), ('b', 'partB')):
            if r[k] != 'base':
                assert pieces[int(r[k][1:])][-1].lower() == r[part].lower(), (r[k], r[part])
    return z, rows


def cut(z, rows, at, base=False):
    # Mates with the shared 65634 base are a standard interface (every kit car has it in the same
    # place), so by default only piece-to-piece mates count.
    return [r for r in rows if (z[r['a']] < at) != (z[r['b']] < at) and (base or 'base' not in (r['a'], r['b']))]


if __name__ == '__main__':
    z, rows = load(sys.argv[1], sys.argv[2])
    if '--detail' in sys.argv:
        at = float(sys.argv[sys.argv.index('--detail') + 1])
        for r in cut(z, rows, at):
            print(f"{r['partA']:>12s} {z[r['a']]:7.1f}  {r['partB']:>12s} {z[r['b']]:7.1f}   at {float(r['x']):5.0f} {float(r['y']):5.0f} {float(r['z']):5.0f}  axis {r['ax']},{r['ay']},{r['az']}")
        sys.exit()
    prof = {at: len(cut(z, rows, at + 0.5)) for at in range(-170, 190, 2)}
    print(' '.join(f'{k}:{v}' for k, v in prof.items() if k % 10 == 0))
    for lo, hi in ((-100, -30), (40, 120)):
        best = min(range(lo, hi, 2), key=lambda k: prof[k])
        print(f'best seam in {lo}..{hi}: z {best + 0.5} cuts {prof[best]} mates')
