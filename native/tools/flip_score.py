"""Scores V14 TALLY gate L0 (native/render/tests/tally_gate_test.mm) against the path-traced reference.

    python/.venv/bin/python native/tools/flip_score.py .cache/tally_l0 [--json out.json] [--heatmaps]

For each <scene>_<view>/ directory: the reference is the highest-spp pt<N>.png. Every row (the raster
viewport, PT64 with an independent seed, and the TALLY variants V0..V4) is scored per pixel class
(brick interior, edge, floor, glass) by LDR FLIP (flip-evaluator, 67 ppd), RMSE and PSNR on 8-bit
sRGB, and SSIM on luminance (compare-renders.cjs's 8x8 windows, here dense). Also: how much of the
raster->reference FLIP gap each variant closes, PT64's FLIP as the noise floor, and V0's energy
ledger (shares of luminance by term, and V9's C1).
"""
import argparse, glob, json, os, re, struct, sys
import numpy as np
from PIL import Image

try:
    import flip_evaluator as flip
except ImportError:  # scored without FLIP
    flip = None

ROWS = ['raster', 'raster_noedges', 'pt64', 'v0', 'v1', 'v2', 'v3', 'v4']
VARIANT_NOTE = {
    'v0': 'factored, every term from its own rays (closure check)',
    'v1': 'binary bits (256 dome cells, 4x16 disk bits), exact lobe weights, neighbour reflections exact',
    'v2': 'V1 with 4-bit cell/disk weights: the device math',
    'v3': 'V2, neighbour reflections from the mean closed-cell radiance (no ray)',
    'v4': 'V3 plus one exact clear-coat ray (SSR upper bound)',
}
# Modelled per-pixel device cost at one texel a pixel: 256 dome bits + 4x16 disk bits + rgb9e5 indirect.
DEVICE_BYTES = {'v1': 44, 'v2': 44, 'v3': 44, 'v4': 44}  # 256 + 4x16 bits + 4 B indirect


def grid_bytes(row):
    """Device bytes a texel for an L1 grid row n<N>_k<K>[s16][_mean|_quad]_r<R>[_c2]...: N + 4K cells at
    1 bit (2 with _c2), plus the indirect as rgb9e5: 4 B, or 16 B for _quad's four quadrants."""
    m = re.match(r'n(\d+)_k(\d+)', row)
    if not m:
        return None
    bits = (int(m.group(1)) + 4 * int(m.group(2))) * (2 if '_c2' in row else 1)
    return bits / 8 + (16 if '_quad' in row else 4)
LEDGER = ['dome_diffuse', 'disk_diffuse', 'indirect_diffuse', 'open_specular', 'neighbour_specular', 'other']
CLASSES = ['brick', 'edge', 'floor', 'glass', 'background']


USE_HALF = True  # --png turns it off


def load(p):
    """An image on the 0..255 scale. A path-traced or TALLY image has a .h16 beside its .png: the same
    sRGB values as raw half floats (no 8-bit rounding, which alone is ~0.02 FLIP); that is used when
    there. The raster rows and the mask are 8-bit only."""
    h16 = p[:-4] + '.h16'
    if USE_HALF and p.endswith('.png') and os.path.exists(h16):
        # The size from the PNG, or (L1 grids are written as .h16 only) from the view's mask.
        with Image.open(p if os.path.exists(p) else os.path.join(os.path.dirname(p), 'mask.png')) as im:
            w, h = im.size
        a = np.fromfile(h16, dtype=np.float16)
        if a.size == w * h * 3:
            return a.astype(np.float64).reshape(h, w, 3) * 255.0
    return np.asarray(Image.open(p).convert('RGB')).astype(np.float64)


def exists(p):
    """A row's image: its .png, or (with half floats on) its .h16 alone."""
    return os.path.exists(p) or (USE_HALF and p.endswith('.png') and os.path.exists(p[:-4] + '.h16'))


def read_tally(p):
    with open(p, 'rb') as f:
        w, h, n = struct.unpack('3i', f.read(12))
        planes = []
        for _ in range(n):
            (k,) = struct.unpack('i', f.read(4))
            planes.append(np.frombuffer(f.read(4 * k), dtype=np.float32).astype(np.float64))
    return w, h, planes


def classify(ref, mask, opaque):
    """As classifyPixels in rtpt_stability_test.mm, plus glass: model pixels whose first hit was not opaque."""
    bg = mask[0, 0]
    brick = np.abs(mask - bg).max(-1) > 2
    h, w = brick.shape
    edge = np.zeros_like(brick)
    pad_b = np.pad(brick, 1, mode='edge')
    pad_r = np.pad(ref, ((1, 1), (1, 1), (0, 0)), mode='edge')
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dx == 0 and dy == 0:
                continue
            nb = pad_b[1 + dy:1 + dy + h, 1 + dx:1 + dx + w]
            nr = pad_r[1 + dy:1 + dy + h, 1 + dx:1 + dx + w]
            edge |= (nb != brick) | (np.abs(ref - nr).mean(-1) > 14.0)
    glass = brick & ~edge & (opaque < 0.5)
    # Background: off the model, where the reference is the plain white world (no floor shading).
    background = ~brick & ~edge & (ref.min(-1) >= 254)
    return {'brick': brick & ~edge & ~glass, 'edge': edge, 'floor': ~brick & ~edge & ~background, 'glass': glass, 'background': background}


def box(a, r=4):
    """Mean over an 8x8 window at every pixel (edges clamped)."""
    c = np.pad(a, ((r, r), (r, r)), mode='edge').cumsum(0).cumsum(1)
    c = np.pad(c, ((1, 0), (1, 0)))
    W = 2 * r
    s = c[W:, W:] - c[:-W, W:] - c[W:, :-W] + c[:-W, :-W]
    return s[:a.shape[0], :a.shape[1]] / (W * W)


def ssim_map(a, b):
    la = a @ np.array([0.2126, 0.7152, 0.0722])
    lb = b @ np.array([0.2126, 0.7152, 0.0722])
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    ma, mb = box(la), box(lb)
    va = box(la * la) - ma * ma
    vb = box(lb * lb) - mb * mb
    cv = box(la * lb) - ma * mb
    return ((2 * ma * mb + c1) * (2 * cv + c2)) / ((ma * ma + mb * mb + c1) * (va + vb + c2))


def flip_map(ref, test):
    if flip is None:
        return None
    m, _, _ = flip.evaluate((ref / 255.0).astype(np.float32), (test / 255.0).astype(np.float32), 'LDR', applyMagma=False)
    return np.asarray(m, dtype=np.float64).reshape(ref.shape[:2])


def score_dir(d, heatmaps):
    refs = sorted(glob.glob(os.path.join(d, 'pt*.png')), key=lambda p: int(re.findall(r'pt(\d+)', p)[0]))
    refs = [r for r in refs if not r.endswith('pt64.png')]
    tally_f32 = os.path.join(d, 'tally.f32')
    if not refs or not (os.path.exists(tally_f32) or os.path.exists(os.path.join(d, 'opaque.f32'))):
        return None
    ref = load(refs[-1])
    mask = load(os.path.join(d, 'mask.png'))
    have_ledger = os.path.exists(tally_f32)
    if have_ledger:
        w, h, planes = read_tally(tally_f32)
        opaque = planes[9].reshape(h, w)
    else:
        w, h, planes = read_tally(os.path.join(d, 'opaque.f32'))
        opaque = planes[0].reshape(h, w)
    cls = classify(ref, mask, opaque)
    meta = json.load(open(os.path.join(d, 'meta.json')))
    out = {'meta': meta, 'reference': os.path.basename(refs[-1]), 'class_share': {k: float(v.mean()) for k, v in cls.items()}, 'rows': {}}
    # The model as evidence: brick interiors and edges (glass pixels run the oracle's own walk).
    model = cls['brick'] | cls['edge']
    names = {os.path.basename(p)[:-4] for ext in (['png', 'h16'] if USE_HALF else ['png']) for p in glob.glob(os.path.join(d, 'n*_k*_r*.' + ext))}
    l1 = sorted(names, key=lambda r: (r[r.index('_r'):], tuple(int(x) for x in re.findall(r'n(\d+)_k(\d+)', r)[0]), r))
    l1 += sorted(os.path.basename(p)[:-4] for p in glob.glob(os.path.join(d, 'l1_v0_r*.png')))
    for row in ROWS + l1:
        p = os.path.join(d, row + '.png')
        if not exists(p):
            continue
        x = load(p)
        diff = x - ref
        fm = flip_map(ref, x)
        sm = ssim_map(ref, x)
        r = {}
        for k, m in list(cls.items()) + [('model', model), ('all', np.ones_like(model))]:
            if m.sum() == 0:
                continue
            mse = float((diff[m] ** 2).mean())
            e = {'rmse': mse ** 0.5, 'mean': float(diff[m].mean()), 'psnr': float(10 * np.log10(255 ** 2 / max(mse, 1e-9))), 'ssim': float(sm[m].mean())}
            if fm is not None:
                f = fm[m]
                e.update(flip_mean=float(f.mean()), flip_p95=float(np.percentile(f, 95)), flip_p99=float(np.percentile(f, 99)))
            r[k] = e
        out['rows'][row] = r
        if heatmaps and fm is not None and row in ('raster', 'v2', 'v3'):
            Image.fromarray((np.clip(fm, 0, 1) * 255).astype(np.uint8)).save(os.path.join(d, 'flip_' + row + '.png'))
    # Gap closure: how much of the raster->reference FLIP the variant removes (1 = all, <0 = worse than raster).
    key = 'flip_mean' if flip is not None else 'rmse'
    gap = {}
    for base, k in [(b, c) for b in ('raster', 'raster_noedges') for c in ['brick', 'edge', 'glass', 'model']]:
        ra = out['rows'].get(base, {}).get(k, {}).get(key)
        nf = out['rows'].get('pt64', {}).get(k, {}).get(key)
        if ra is None:
            continue
        label = k if base == 'raster' else k + '/nolines'
        gap[label] = {'noise_floor': nf, 'raster': ra, 'gap_above_noise': (ra - nf) if nf is not None else None}
        for v in [r for r in out['rows'] if r not in ('raster', 'raster_noedges', 'pt64')]:
            x = out['rows'].get(v, {}).get(k, {}).get(key)
            if x is not None and ra is not None:
                gap[label][v] = {'value': x, 'closed': 1 - x / ra if ra > 0 else None,
                             'closed_above_noise': (ra - x) / (ra - nf) if nf is not None and ra - nf > 1e-9 else None}
    # EyeSight (the look the path tracer was fitted to), for the calibration scenes: closing the gap
    # to the path tracer only counts where the path tracer is nearer EyeSight than raster is.
    sc, view = meta['scene'], meta['view']
    eye = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'corpus', 'calib', f"{sc}_{view.replace('az', 'az')}.png")
    if sc in ('calib', 'glass') and os.path.exists(eye):
        es = load(eye)
        if es.shape == ref.shape:
            out['eyesight'] = {}
            for row in ['raster', 'raster_noedges', 'pt1024', 'v0', 'v2', 'v3']:
                p = os.path.join(d, row + '.png')
                if not os.path.exists(p):
                    continue
                x = load(p)
                fm = flip_map(es, x)
                out['eyesight'][row] = {k: {'rmse': float(np.sqrt(((x - es)[m] ** 2).mean())), 'flip_mean': float(fm[m].mean()) if fm is not None else None}
                                        for k, m in [('brick', cls['brick']), ('model', model), ('floor', cls['floor'])] if m.any()}
    # The bits' own error: each variant against the factored V0 of the same kernel and samples, so
    # the path tracer's noise cancels (V1..V4 against v0; the L1 grids against l1_v0).
    out['bit_error'] = {}
    pairs = [('v0', ['v1', 'v2', 'v3', 'v4'])]
    # Each grid against the V0 of its own run: l1_v0 + the grid's tail (_r<rays>[_c2][_b<seed>]).
    tail = lambda r: re.search(r'_r\d+.*$', r).group(0)
    for t in sorted({tail(r) for r in out['rows'] if re.match(r'n\d+_k\d+', r)}):
        pairs.append(('l1_v0' + t, [r for r in out['rows'] if re.match(r'n\d+_k\d+', r) and tail(r) == t]))
    lum = np.array([0.2126, 0.7152, 0.0722])
    for base, rows in pairs:
        bp = os.path.join(d, base + '.png')
        if not os.path.exists(bp):
            continue
        b0 = load(bp)
        for row in rows:
            p = os.path.join(d, row + '.png')
            if not exists(p):
                continue
            x = load(p)
            fm = flip_map(b0, x)
            out['bit_error'][row] = {k: {'flip_mean': float(fm[m].mean()) if fm is not None else None,
                                         'flip_p95': float(np.percentile(fm[m], 95)) if fm is not None else None,
                                         'flip_p99': float(np.percentile(fm[m], 99)) if fm is not None else None,
                                         'bias': float(((x - b0) @ lum)[m].mean()),  # signed, 0..255 luma: energy bias
                                         'rmse': float(np.sqrt(((x - b0)[m] ** 2).mean()))}
                                     for k, m in [('brick', cls['brick']), ('edge', cls['edge']), ('model', model)] if m.any()}
            if grid_bytes(row):
                out['bit_error'][row]['bytes_per_texel'] = grid_bytes(row)
    out['gap_metric'] = key
    out['gap'] = gap
    if not have_ledger:
        out['ledger'], out['open'] = {}, {'v0_mean': None, 'bits_minus_fraction': None, 'bits_abs_err': None}
        return out
    # V0's ledger, as shares of the model's luminance.
    lum = np.array([0.2126, 0.7152, 0.0722])
    ledger = {}
    for k, m in [('brick', cls['brick']), ('glass', cls['glass']), ('model', model)]:
        if m.sum() == 0:
            continue
        terms = {name: float((planes[i].reshape(h, w, 3) @ lum)[m].sum()) for i, name in enumerate(LEDGER)}
        total = sum(terms.values())
        shares = {name: v / total for name, v in terms.items()} if total > 0 else {}
        # V9 C1: what is not direct from the world and lights: indirect, neighbour reflections, and glass (in "other" on model pixels).
        if total > 0:
            shares['C1'] = (terms['indirect_diffuse'] + terms['neighbour_specular'] + terms['other']) / total
        ledger[k] = shares
    out['ledger'] = ledger
    op0, op1 = planes[6].reshape(h, w), planes[7].reshape(h, w)
    sel = cls['brick'] & (opaque > 0.99)
    out['open'] = {'v0_mean': float(op0[sel].mean()) if sel.any() else None, 'bits_minus_fraction': float((op1 - op0)[sel].mean()) if sel.any() else None,
                   'bits_abs_err': float(np.abs(op1 - op0)[sel].mean()) if sel.any() else None}
    return out


def fmt(v, p=4):
    return '-' if v is None else f'{v:.{p}f}'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('root')
    ap.add_argument('--json')
    ap.add_argument('--heatmaps', action='store_true')
    ap.add_argument('--jobs', type=int, default=1, help='views scored in parallel')
    ap.add_argument('--png', action='store_true', help='score the 8-bit PNGs even where .h16 floats exist')
    a = ap.parse_args()
    global USE_HALF
    USE_HALF = not a.png
    if flip is None:
        print('flip-evaluator not installed: scoring by RMSE only', file=sys.stderr)
    dirs = [d for d in sorted(glob.glob(os.path.join(a.root, '*_*'))) if os.path.isdir(d)]
    if a.jobs > 1:  # one view a process (fork keeps USE_HALF)
        import multiprocessing as mp
        with mp.get_context('fork').Pool(a.jobs) as pool:
            scored = pool.starmap(score_dir, [(d, a.heatmaps) for d in dirs])
    else:
        scored = [score_dir(d, a.heatmaps) for d in dirs]
    results = {os.path.basename(d): r for d, r in zip(dirs, scored) if r}
    key = 'flip_mean' if flip is not None else 'rmse'
    for name, r in results.items():
        m = r['meta']
        print(f"\n== {name}  ref {r['reference']}  {m['width']}x{m['height']}  instances {m['instances']}  tally {m['tally_ms']:.0f} ms")
        print('   classes: ' + '  '.join(f"{k} {v*100:.1f}%" for k, v in r['class_share'].items()))
        print(f"   {'row':7s} " + ' '.join(f"{c:>22s}" for c in ['brick', 'edge', 'floor', 'glass']) + f"   ({key} / rmse / ssim)")
        for row, rr in r['rows'].items():
            cells = []
            for c in ['brick', 'edge', 'floor', 'glass']:
                e = rr.get(c)
                cells.append('-'.rjust(22) if not e else f"{fmt(e.get(key), 4 if key == 'flip_mean' else 2)}/{e['rmse']:5.2f}/{e['ssim']:.3f}".rjust(22))
            print(f"   {row:7s} " + ' '.join(cells))
        for c, g in r['gap'].items():
            print(f"   gap {c:6s} raster {fmt(g['raster'])} noise {fmt(g['noise_floor'])}  closed (above noise): " +
                  '  '.join(f"{v} {fmt(g[v]['closed_above_noise'], 2)}" for v in g if isinstance(g[v], dict)))
        for c, s in r['ledger'].items():
            print(f"   ledger {c:6s} " + '  '.join(f"{k} {v*100:.1f}%" for k, v in s.items()))
        for row, e in r.get('bit_error', {}).items():
            print(f"   bits {row:18s} vs V0: " + '  '.join(f"{k} flip {fmt(v['flip_mean'])} p95 {fmt(v['flip_p95'], 3)} bias {v['bias']:+.2f}" for k, v in e.items() if isinstance(v, dict)))
        for row, e in r.get('eyesight', {}).items():
            print(f"   vs EyeSight {row:15s} " + '  '.join(f"{k} flip {fmt(v['flip_mean'])} rmse {v['rmse']:.2f}" for k, v in e.items()))
        o = r['open']
        print(f"   open share (V0) {fmt(o['v0_mean'], 3)}; bits - fraction {fmt(o['bits_minus_fraction'], 4)}, |err| {fmt(o['bits_abs_err'], 4)}")
    if a.json:
        json.dump({'variants': VARIANT_NOTE, 'device_bytes_per_pixel': DEVICE_BYTES, 'results': results}, open(a.json, 'w'), indent=1)


if __name__ == '__main__':
    main()
