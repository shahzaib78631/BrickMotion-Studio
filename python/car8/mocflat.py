"""Flatten a Studio/LDraw model (model.ldr from a .io, .mpd or .ldr) to (part, colour, R, T) rows.
Handles 0 FILE / 0 NOFILE, a BOM, and single-file models. Usage: mocflat.py file [--ldr out.ldr]"""
import sys
import numpy as np

def read(path):
    files, cur, order = {}, None, []
    for raw in open(path, encoding='utf-8-sig', errors='ignore'):
        t = raw.split()
        if len(t) > 2 and t[0] == '0' and t[1] == 'FILE':
            cur = ' '.join(t[2:]).lower(); files[cur] = []; order.append(cur); continue
        if len(t) >= 2 and t[0] == '0' and t[1] == 'NOFILE':
            cur = None; continue
        if t and t[0] == '1' and len(t) >= 15:
            if cur is None:
                if order: continue
                cur = '__main__'; files[cur] = []; order.append(cur)
            m = list(map(float, t[2:14]))
            c = int(t[1]) if t[1].lstrip('-').isdigit() else 16
            files[cur].append((c, np.array(m[:3]), np.array(m[3:]).reshape(3, 3), ' '.join(t[14:])))
    return files, order

def flatten(files, name, R=np.eye(3), T=np.zeros(3), colour=16, out=None, depth=0):
    out = [] if out is None else out
    for c, t, r, part in files[name]:
        cc = colour if c == 16 else c
        RR, TT = R @ r, R @ t + T
        key = part.lower()
        if key in files and depth < 20:
            flatten(files, key, RR, TT, cc, out, depth + 1)
        else:
            out.append((part, cc, RR, TT))
    return out

def load(path):
    files, order = read(path)
    return flatten(files, order[0])

if __name__ == '__main__':
    rows = load(sys.argv[1])
    if '--ldr' in sys.argv:
        with open(sys.argv[sys.argv.index('--ldr') + 1], 'w') as f:
            for part, c, R, T in rows:
                f.write('1 %d %s %s %s\n' % (c, ' '.join('%g' % v for v in T), ' '.join('%g' % v for v in R.flatten()), part))
    print(len(rows), 'pieces')
