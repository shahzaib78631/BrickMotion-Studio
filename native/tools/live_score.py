"""Scores the live viewport modes in .cache/live_score/<scene>_<view>/ (live_score_test.mm) against
the path-trace reference: FLIP (LDR, the project's flip_evaluator) and luma bias on brick interiors,
the floor and the whole frame. pt64 is scored both from half floats and from its 8-bit PNG, so the
8-bit rounding of the live modes' PNGs has a baseline.

    python/.venv/bin/python -I native/tools/live_score.py .cache/live_score [--json out.json] [--sheet]
"""
import argparse, glob, json, os, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flip_score as fs  # load (h16 aware), classify, flip_map

LUMA = np.array([0.2126, 0.7152, 0.0722])
ORDER = ['pt64(h16)', 'pt64(png)', 'raster', 'studio', 'ssgi', 'hybrid', 'neural', 'worldgi',
         'rtpt_f1', 'rtpt_f4', 'rtpt_f16', 'rtpt_f64', 'rtpt_f256', 'rtpt_f1024', 'rtpt_f4096', 'ptlive_f1', 'ptlive_f16', 'ptlive_f64',
         'pt32_raw', 'pt32_oidn', 'pt128_raw', 'pt128_oidn']


def png_only(p):
    return np.asarray(Image.open(p).convert('RGB')).astype(np.float64)


def score(ref, test, classes):
    m = fs.flip_map(ref, test)
    d = (test - ref) @ LUMA
    out = {}
    for c in ('brick', 'floor', 'all'):
        sel = classes[c]
        if sel.sum() == 0:
            continue
        out[c] = {'flip': float(m[sel].mean()), 'p95': float(np.percentile(m[sel], 95)), 'bias': float(d[sel].mean())}
    return out, m


def classes_for(ref, mask_path):
    mask = png_only(mask_path)
    c = fs.classify(ref, mask, np.ones(mask.shape[:2]))
    c['brick'] = c['brick'] | c['glass']
    c['all'] = np.ones(mask.shape[:2], bool)
    return c


def score_dir(d):
    meta = json.load(open(os.path.join(d, 'meta.json')))
    ref = fs.load(os.path.join(d, 'pt1024.png'))
    cls = classes_for(ref, os.path.join(d, 'mask.png'))
    rows, maps = {}, {}
    for key in ORDER:
        if key == 'pt64(h16)':
            img = fs.load(os.path.join(d, 'pt64.png'))
        elif key == 'pt64(png)':
            img = png_only(os.path.join(d, 'pt64.png'))
        else:
            p = os.path.join(d, key + '.png')
            if not os.path.exists(p):
                continue
            img = fs.load(p) if key.startswith('pt') and key[2].isdigit() else png_only(p)
        rows[key], maps[key] = score(ref, img, cls)
        rows[key]['gpu_ms'] = meta['modes'].get(key, {}).get('gpu_ms')
    motion = {}
    for p in sorted(glob.glob(os.path.join(d, 'move_f*_ref.png')), key=lambda s: int(s.split('move_f')[1].split('_')[0])):
        k = os.path.basename(p)[:-len('_ref.png')]
        r = fs.load(p)
        c = classes_for(r, os.path.join(d, k + '_mask.png'))
        motion[k], _ = score(r, png_only(os.path.join(d, k + '.png')), c)
    if os.path.exists(os.path.join(d, 'move_f32_ref.png')):
        r = fs.load(os.path.join(d, 'move_f32_ref.png'))
        c = classes_for(r, os.path.join(d, 'move_f32_mask.png'))
        for k in ('stop_f1', 'stop_f4', 'stop_f16'):
            p = os.path.join(d, k + '.png')
            if os.path.exists(p):
                motion[k], _ = score(r, png_only(p), c)
    return {'meta': meta, 'rows': rows, 'motion': motion}, maps


def sheet(d, keys, out):
    """Crops of the reference and chosen modes side by side, centred on the model."""
    m = np.array(Image.open(os.path.join(d, 'mask.png')).convert('L')).astype(int)
    bg = m[0, 0]
    ys, xs = np.nonzero(np.abs(m - bg) > 2)
    cy, cx = int(np.median(ys)), int(np.median(xs))
    W, H = 300, 220
    x0 = max(0, min(m.shape[1] - W, cx - W // 2)); y0 = max(0, min(m.shape[0] - H, cy - H // 2))
    imgs = []
    for k in keys:
        if k == 'pt1024':
            a = fs.load(os.path.join(d, 'pt1024.png'))
        elif k == 'pt64':
            a = png_only(os.path.join(d, 'pt64.png'))
        else:
            a = png_only(os.path.join(d, k + '.png'))
        imgs.append((k, Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).crop((x0, y0, x0 + W, y0 + H))))
    s = Image.new('RGB', (W * len(imgs), H + 24), (24, 24, 24))
    dr = ImageDraw.Draw(s)
    try:
        font = ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 15)
    except Exception:
        font = ImageFont.load_default()
    for i, (k, im) in enumerate(imgs):
        s.paste(im, (i * W, 24))
        dr.text((i * W + 6, 4), k, fill=(235, 235, 235), font=font)
    s.save(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('root')
    ap.add_argument('--json')
    ap.add_argument('--sheet', action='store_true')
    a = ap.parse_args()
    res = {}
    dirs = sorted(d for d in glob.glob(os.path.join(a.root, '*_*')) if os.path.exists(os.path.join(d, 'meta.json')))
    for d in dirs:
        name = os.path.basename(d)
        res[name], _ = score_dir(d)
        if a.sheet:
            sheet(d, ['pt1024', 'pt64', 'raster', 'studio', 'hybrid', 'rtpt_f1', 'rtpt_f16', 'rtpt_f256', 'ptlive_f64'],
                  os.path.join(a.root, name + '_sheet.png'))
    views = list(res)
    print('FLIP on brick interiors vs PT1024 (lower is better); [luma bias]; ms/frame at 960x540')
    print(f"{'mode':12s}" + ''.join(f'{v:>24s}' for v in views))
    for key in ORDER:
        cells = []
        for v in views:
            r = res[v]['rows'].get(key)
            if not r or 'brick' not in r:
                cells.append(f"{'-':>24s}")
                continue
            ms = r.get('gpu_ms')
            cells.append(f"{r['brick']['flip']:.4f} [{r['brick']['bias']:+5.1f}] {('%5.1fms' % ms) if ms else '':>7s}")
        print(f'{key:12s}' + ''.join(f'{c:>24s}' for c in cells))
    print('\nwhole frame FLIP (floor shadows included)')
    for key in ORDER:
        print(f'{key:12s}' + ''.join(f"{(res[v]['rows'][key]['all']['flip'] if key in res[v]['rows'] else float('nan')):24.4f}" for v in views))
    if any(res[v]['motion'] for v in views):
        print('\nmoving (0.5 deg/frame orbit) and after stopping: brick FLIP [bias] vs PT256 at that pose')
        for k in ('move_f8', 'move_f16', 'move_f32', 'stop_f1', 'stop_f4', 'stop_f16'):
            print(f'{k:12s}' + ''.join(f"{res[v]['motion'][k]['brick']['flip']:.4f} [{res[v]['motion'][k]['brick']['bias']:+5.1f}]".rjust(24)
                                       if k in res[v]['motion'] else f"{'-':>24s}" for v in views))
        print(f"{'move ms':12s}" + ''.join(f"{res[v]['meta']['modes'].get('move', {}).get('gpu_ms', 0):24.2f}" for v in views))
    for v in views:
        hd = res[v]['meta']['modes'].get('hd_rtpt')
        if hd:
            print(f"1080p {v}: rtpt {hd['gpu_ms']:.1f} ms/frame, raster {res[v]['meta']['modes']['hd_raster']['gpu_ms']:.1f} ms/frame")
    if a.json:
        json.dump(res, open(a.json, 'w'), indent=1)


if __name__ == '__main__':
    main()
