"""Score how a joined car looks against the cars it came from, without a render.

`bm car8 maps <car> --out x.bin` writes three orthographic depth maps of a car (seen from the top
and from each side, one cell per 2 LDU). The joined car should show, ahead of its front seam, the
front donor's surface, behind its cabin seam the body donor's, and in the band between either. A
cell where the donor had surface and the joined car shows none, or shows it much deeper (an open
engine bay, a missing windscreen, a gap behind a wheel), is lost; a cell the joined car covers
where its donor showed nothing is extra (something sticking out).

Usage: look.py joined.bin --front F.bin --body B.bin --band lo,hi [--png diff.png]
       look.py a.bin --same b.bin            (a car against itself or its rebuild)
"""
import argparse
import struct
import sys

import numpy as np

DEEP_TOP = 12   # LDU lower than the donor's top counts as lost (a plate is 8)
DEEP_SIDE = 10  # LDU further in than the donor's side counts as lost (a half stud)
SHALLOW_TOP = 6  # a missing tile: the plate under it shows 4 (stud) to 8 LDU lower


def load(path):
    with open(path, 'rb') as f:
        data = f.read()
    assert data[:6] == b'BMMAP1', path
    cell, lx, ly, lz = struct.unpack_from('<4d', data, 6)
    nx, ny, nz = struct.unpack_from('<3i', data, 38)
    o = 50
    def take(n, kind):
        nonlocal o
        a = np.frombuffer(data, dtype=kind, count=n, offset=o)
        o += a.nbytes
        return a
    top = take(nx * nz, '<f4').reshape(nz, nx)
    right = take(ny * nz, '<f4').reshape(nz, ny)
    left = take(ny * nz, '<f4').reshape(nz, ny)
    tc = take(nx * nz, '<i4').reshape(nz, nx)
    return dict(cell=cell, lo=(lx, ly, lz), nx=nx, ny=ny, nz=nz, top=top, right=right, left=left, topColour=tc)


def zs(m):
    return m['lo'][2] + m['cell'] * (np.arange(m['nz']) + 0.5)


def loss(j, d, deep, sign):
    """Per cell: True where the donor d has surface and j has none or is `deep` further in.
    sign +1: larger values are further in (top y); -1: smaller values are (right x)."""
    have = ~np.isnan(d)
    gone = np.isnan(j) | (sign * (j - d) > deep)
    return have & gone


def extra(j, d, out):
    """Where j shows surface the donor did not, more than `out` beyond it."""
    return ~np.isnan(j) & np.isnan(d)


def expected(front, body, z, lo, hi):
    """Which donor each z row answers to: 0 front, 1 body, 2 either."""
    return np.where(z < lo, 0, np.where(z > hi, 1, 2))


def score(j, front, body, lo, hi):
    z = zs(j)
    who = expected(front, body, z, lo, hi)
    rows = {}
    out = {}
    for name, deep, sign in (('top', DEEP_TOP, 1), ('right', DEEP_SIDE, -1), ('left', DEEP_SIDE, 1)):
        lf = loss(j[name], front[name], deep, sign)
        lb = loss(j[name], body[name], deep, sign)
        ef = extra(j[name], front[name], 0)
        eb = extra(j[name], body[name], 0)
        w = who[:, None]
        lost = np.where(w == 0, lf, np.where(w == 1, lb, lf & lb))
        ext = np.where(w == 0, ef, np.where(w == 1, eb, ef & eb))
        have = np.where(w == 0, ~np.isnan(front[name]), np.where(w == 1, ~np.isnan(body[name]), ~np.isnan(front[name]) | ~np.isnan(body[name])))
        out[name] = (lost, ext, have)
        rows[name] = lost.sum(axis=1)
    return out, rows, z, who


def zones(out, z, lo, hi):
    """Lost surface per zone of the car, as % of the donor surface there."""
    zone = {'front': z < lo - 10, 'band': (z >= lo - 10) & (z <= hi + 10), 'body': z > hi + 10}
    res = {}
    for k, mask in zone.items():
        for view in ('top', 'side'):
            names = ('top',) if view == 'top' else ('right', 'left')
            lost = sum(out[n][0][mask].sum() for n in names)
            have = sum(out[n][2][mask].sum() for n in names)
            ext = sum(out[n][1][mask].sum() for n in names)
            res[f'{k}.{view}'] = (100.0 * lost / max(have, 1), 100.0 * ext / max(have, 1))
    return res


def blobs(lost, z, cell, lo_x, axis_name, min_cells=12):
    """Connected lost regions (4-neighbour), largest first: (cells, z range, other-axis range)."""
    seen = np.zeros_like(lost, dtype=bool)
    found = []
    nz, nu = lost.shape
    for r0 in range(nz):
        for c0 in range(nu):
            if not lost[r0, c0] or seen[r0, c0]:
                continue
            stack = [(r0, c0)]
            seen[r0, c0] = True
            cells = []
            while stack:
                r, c = stack.pop()
                cells.append((r, c))
                for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    rr, cc = r + dr, c + dc
                    if 0 <= rr < nz and 0 <= cc < nu and lost[rr, cc] and not seen[rr, cc]:
                        seen[rr, cc] = True
                        stack.append((rr, cc))
            if len(cells) >= min_cells:
                rs = [r for r, _ in cells]
                cs = [c for _, c in cells]
                found.append((len(cells), z[min(rs)], z[max(rs)], lo_x + cell * (min(cs) + .5), lo_x + cell * (max(cs) + .5), axis_name))
    return sorted(found, reverse=True)


def png(path, j, out):
    from PIL import Image
    tiles = []
    for name in ('top', 'right'):
        m = j[name]
        lost, ext, _ = out[name]
        g = np.where(np.isnan(m), 0, 1.0)
        v = np.nan_to_num(m, nan=np.nanmax(m) if np.isfinite(np.nanmax(m)) else 0)
        if name == 'top':
            shade = 1 - (v - np.nanmin(m)) / max(np.nanmax(m) - np.nanmin(m), 1)
        else:
            shade = (v - np.nanmin(m)) / max(np.nanmax(m) - np.nanmin(m), 1)
        base = (60 + 150 * shade) * g + 255 * (1 - g)
        rgb = np.stack([base, base, base], -1)
        rgb[lost] = (230, 40, 40)
        rgb[ext] = (40, 90, 230)
        tiles.append(rgb.astype(np.uint8))
    h = max(t.shape[0] for t in tiles)
    pad = [np.pad(t, ((0, h - t.shape[0]), (0, 6), (0, 0)), constant_values=255) for t in tiles]
    img = Image.fromarray(np.concatenate(pad, 1))
    img = img.resize((img.width * 3, img.height * 3), Image.NEAREST)
    img.save(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('joined')
    ap.add_argument('--front')
    ap.add_argument('--body')
    ap.add_argument('--same')
    ap.add_argument('--band', default='0,0')
    ap.add_argument('--png')
    ap.add_argument('--blobs', type=int, default=4)
    a = ap.parse_args()
    j = load(a.joined)
    if a.same:
        front = body = load(a.same)
    else:
        front, body = load(a.front), load(a.body)
    lo, hi = (float(v) for v in a.band.split(','))
    out, _, z, _ = score(j, front, body, lo, hi)
    res = zones(out, z, lo, hi)
    total_lost = sum(out[n][0].sum() for n in out)
    total_have = sum(out[n][2].sum() for n in out)
    total_ext = sum(out[n][1].sum() for n in out)
    # Tiles lost over studs: the top a plate lower than the donor's, outside what `lost` counts.
    z_rows = expected(front, body, z, lo, hi)[:, None]
    shallow = np.where(z_rows == 0, loss(j['top'], front['top'], SHALLOW_TOP, 1), np.where(z_rows == 1, loss(j['top'], body['top'], SHALLOW_TOP, 1),
                       loss(j['top'], front['top'], SHALLOW_TOP, 1) & loss(j['top'], body['top'], SHALLOW_TOP, 1))) & ~out['top'][0]
    print(f'look lost {100 * total_lost / total_have:.1f}% extra {100 * total_ext / total_have:.1f}% tiles {100 * shallow.sum() / max(out["top"][2].sum(), 1):.1f}%  ' +
          '  '.join(f'{k} {l:.1f}/{e:.1f}' for k, (l, e) in res.items()))
    for name, lo_u, axis in (('top', j['lo'][0], 'x'), ('right', j['lo'][1], 'y'), ('left', j['lo'][1], 'y')):
        for n, z0, z1, u0, u1, ax in blobs(out[name][0], z, j['cell'], lo_u, axis)[:a.blobs]:
            print(f'  lost {name:5s} {n * j["cell"] ** 2:6.0f} LDU2  z {z0:6.0f}..{z1:6.0f}  {ax} {u0:5.0f}..{u1:5.0f}')
    for n, z0, z1, u0, u1, ax in blobs(shallow, z, j['cell'], j['lo'][0], 'x')[:a.blobs]:
        print(f'  tiles top  {n * j["cell"] ** 2:6.0f} LDU2  z {z0:6.0f}..{z1:6.0f}  {ax} {u0:5.0f}..{u1:5.0f}')
    if a.png:
        png(a.png, j, out)


if __name__ == '__main__':
    sys.exit(main())
