"""Rank candidate layouts by local agreement between a booklet and its rendered bricks."""
from pathlib import Path
import json

import cv2
import numpy as np


def features(patch):
    picture, render = [np.moveaxis(p, 0, -1).astype(np.float32) / 255 for p in
                       (patch[:3], patch[3:6])]
    mask = patch[6] > 0
    ring = cv2.dilate(mask.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool) & ~mask
    pic_ink = patch[7].astype(np.float32) / 255
    grey = cv2.cvtColor(render, cv2.COLOR_RGB2GRAY)
    render_ink = np.clip(np.hypot(cv2.Sobel(grey, -1, 1, 0), cv2.Sobel(grey, -1, 0, 1)), 0, 1)
    colour_error = abs(picture - render).mean(axis=-1)
    # Chroma is less sensitive to the difference between print and render lighting.
    diff = picture - render
    chroma_error = np.ptp(diff, axis=-1)
    cues = [mask.mean()]
    for region in (mask, ring, np.ones_like(mask)):
        for field in (colour_error, chroma_error, abs(pic_ink - render_ink), pic_ink * render_ink):
            cues.append(field[region].mean() if region.any() else 0.)
    return np.array(cues)


def design(patches, scores):
    base = np.asarray(scores, dtype=float)
    spread = np.clip(np.std(np.sort(base)[-4:]), 15., 250.)
    gap = np.log1p((base.max() - base) / spread)
    return np.column_stack((-gap, [features(p) for p in patches]))


class LayoutRanker:
    def __init__(self, path):
        model = json.loads(Path(path).read_text())
        if model["version"] != 1:
            raise ValueError("Unsupported layout ranker version")
        self.weights = np.asarray(model["weights"])

    def rank(self, patches, scores):
        values = design(patches, scores) @ self.weights
        # Preserve the geometric score scale used to compare camera hypotheses.
        spread = np.clip(np.std(np.sort(scores)[-4:]), 15., 250.)
        return max(scores) + (values - values.max()) * spread
