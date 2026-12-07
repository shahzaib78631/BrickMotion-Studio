"""See-through holes: render a car from six directions on a magenta background (no floor, shadows
or AO) and count background pixels the car's silhouette encloses, i.e. places you can see through
the body. 'body' counts only holes whose top edge lies below the top 35% of the silhouette (windows are not holes). Usage: holes.py model.ldr [--keep dir] -> one line per view + the worst, as % of silhouette.

Run with python/.venv/bin/python; needs native/build/render/bmshot and BM_LDRAW_DIR."""
import os
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image
from scipy import ndimage

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SHOT = os.path.join(ROOT, 'native', 'build', 'render', 'bmshot')
# Far eye, narrow field: close to orthographic. Car space: -Y up, -Z front.
VIEWS = {
    'side+x': '2400,-20,0', 'side-x': '-2400,-20,0', 'top': '0,-2400,1',
    'front': '0,-20,-2400', 'rear': '0,-20,2400', 'front3/4': '1600,-900,-1600',
}


def holes(model, keep=None):
    out = {}
    tmp = keep or tempfile.mkdtemp()
    env = dict(os.environ, BM_LDRAW_DIR=os.environ.get('BM_LDRAW_DIR', os.path.join(ROOT, 'public', 'ldraw')))
    for name, eye in VIEWS.items():
        png = os.path.join(tmp, name.replace('/', '_') + '.png')
        subprocess.run([SHOT, model, '--out', png, '--size', '800x600', '--eye', eye, '--target', '0,-20,0', '--fov', '12',
                        '--background', '255,0,255', '--no-floor', '--no-shadows', '--no-ao', '--no-edges'],
                       check=True, capture_output=True, env=env)
        a = np.asarray(Image.open(png).convert('RGB')).astype(int)
        bg = (np.abs(a[..., 0] - 255) < 40) & (a[..., 1] < 60) & (np.abs(a[..., 2] - 255) < 40)
        labels, n = ndimage.label(bg)
        border = set(np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))) - {0}
        enclosed = bg & ~np.isin(labels, list(border))
        car = ~bg
        filled = car | enclosed
        # Window openings start high in the silhouette; a hole whose top lies below the top 35% of
        # the car's height in this view goes through the body, and reads as unfinished.
        ys = np.where(filled.any(axis=1))[0]
        cut = ys.min() + 0.35 * (ys.max() - ys.min()) if len(ys) else 0
        body = np.zeros_like(enclosed)
        for i in set(np.unique(labels[enclosed])) - {0}:
            part = labels == i
            if np.where(part.any(axis=1))[0].min() >= cut:
                body |= part
        out[name] = (100.0 * body.sum() / max(1, filled.sum()), int(body.sum()), 100.0 * enclosed.sum() / max(1, filled.sum()))
    return out


if __name__ == '__main__':
    keep = sys.argv[sys.argv.index('--keep') + 1] if '--keep' in sys.argv else None
    if keep:
        os.makedirs(keep, exist_ok=True)
    r = holes(sys.argv[1], keep)
    for k, (pct, px, everything) in r.items():
        print(f'{k:9s} body {pct:5.2f}% ({px} px)   all {everything:5.2f}%')
    print(f'worst body {max(v[0] for v in r.values()):.2f}%')
