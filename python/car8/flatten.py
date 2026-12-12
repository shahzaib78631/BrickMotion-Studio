"""Flatten an LDraw .mpd into (part, colour, 3x4 transform) rows; optionally re-express in one piece's frame."""
import sys
import numpy as np

def read(path):
    files, cur, order = {}, None, []
    for line in open(path, errors='ignore'):
        t = line.split()
        if len(t) > 2 and t[0] == '0' and t[1] == 'FILE':
            cur = ' '.join(t[2:]).lower(); files[cur] = []; order.append(cur); continue
        if t and t[0] == '1' and cur is not None:
            m = list(map(float, t[2:14]))
            files[cur].append((int(t[1]) if t[1].isdigit() else 16, np.array(m[:3]), np.array(m[3:]).reshape(3, 3), ' '.join(t[14:])))
    return files, order

def flatten(files, name, R=np.eye(3), T=np.zeros(3), colour=16, out=None, path=()):
    out = [] if out is None else out
    for c, t, r, part in files[name]:
        cc = colour if c == 16 else c
        RR, TT = R @ r, R @ t + T
        key = part.lower()
        if key in files and not key.endswith('.dat'):
            flatten(files, key, RR, TT, cc, out, path + (part,))
        else:
            out.append((part, cc, RR, TT, path))
    return out

if __name__ == '__main__':
    files, order = read(sys.argv[1])
    rows = flatten(files, order[0])
    anchor = sys.argv[2] if len(sys.argv) > 2 else None
    keep = set(sys.argv[3].split(',')) if len(sys.argv) > 3 else None
    A = [r for r in rows if r[0].endswith(anchor)][0] if anchor else None
    for part, c, R, T, path in rows:
        if keep and not any(part.endswith(k) for k in keep): continue
        if A is not None:
            R = A[2].T @ R; T = A[2].T @ (T - A[3])
        print(f"{part:28s} c{c:<4d} t=({T[0]:7.1f} {T[1]:7.1f} {T[2]:7.1f}) r={np.round(R,3).flatten().tolist()}  {'/'.join(path)}")
