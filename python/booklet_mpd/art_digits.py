"""Recognise printed LEGO Art chart numbers from rasterised cell centres."""
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
import pymupdf

WEIGHTS = Path(__file__).with_name("art_digit_weights.npz")


def raster(page):
    pix = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)


def glyph(rgb, x, y):
    # At 2 pixels/point the 30x28 window sits inside the 44-pixel swatch.
    cx, cy = round(2*x), round(2*y)
    crop = rgb[cy-14:cy+14, cx-15:cx+15].astype(np.float32)
    bg = np.median(crop.reshape(-1, 3), axis=0)
    contrast = np.max(abs(crop - bg), axis=2)
    contrast /= max(1., contrast.max())
    ys, xs = np.nonzero(contrast > .35)
    if not len(xs):
        return np.zeros((14, 15), np.float32)
    # Centre the strokes within the patch. Different booklet designs use
    # different baseline offsets, even for identical printed numbers.
    transform = np.float32([[1, 0, 14.5 - (xs.min()+xs.max())/2],
                            [0, 1, 13.5 - (ys.min()+ys.max())/2]])
    centred = cv2.warpAffine(contrast, transform, (30,28))
    return cv2.resize(centred, (15, 14), interpolation=cv2.INTER_AREA)


@lru_cache(maxsize=1)
def weights():
    with np.load(WEIGHTS, allow_pickle=False) as checkpoint:
        return checkpoint["w"], checkpoint["b"]


def read(glyphs):
    w, b = weights()
    x = np.stack(glyphs).reshape(len(glyphs), -1)
    return np.argmax(x @ w + b, axis=1) + 1
