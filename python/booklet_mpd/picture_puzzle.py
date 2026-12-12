"""Recover DUPLO picture-puzzle stacks from the printed cover and LDraw face artwork."""
from pathlib import Path

import cv2
import numpy as np
import pymupdf

PARTS = Path(__file__).resolve().parents[2] / "public/ldraw/parts"
# BrickLink inventory of 10885-1. The page supplies all piece positions and orders.
PALETTE = (5, 14, 25, 27, 322)


def ink_template(path):
    """Rasterize black polygons on the decorated face, in the LDraw part frame."""
    mask = np.zeros((97, 161), np.uint8)
    for line in path.read_text().splitlines():
        t = line.split()
        if t[:2] not in (["3", "0"], ["4", "0"]):
            continue
        v = np.asarray(t[2:], dtype=float).reshape(-1, 3)
        if np.allclose(v[:, 2], -40):
            xy = np.rint(v[:, :2] + [80, 0]).astype(np.int32)
            cv2.fillConvexPoly(mask, xy, 255)
    return mask


def locate(ink, template):
    best = None
    for width in range(80, 105, 4):
        height = int(round(width * .60))
        face = cv2.resize(template, (width, height), interpolation=cv2.INTER_AREA)
        for angle in (-8, -4, 0, 4, 8):
            tile = cv2.warpAffine(face, cv2.getRotationMatrix2D((width/2, height/2), angle, 1),
                                  (width, height))
            score = cv2.matchTemplate(ink, tile, cv2.TM_CCOEFF_NORMED)
            _, peak, _, (x, y) = cv2.minMaxLoc(score)
            if best is None or peak > best[0]:
                best = peak, x + width/2, y + height/2, width, height
    return best


def detect(doc):
    from .solver.picture import colour_rgb
    page = doc[0]
    pix = page.get_pixmap(matrix=pymupdf.Matrix(562/page.rect.width, 562/page.rect.width))
    rgb = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    ink = (rgb.max(axis=2) < 78).astype(np.uint8) * 255
    palette = np.uint8([[colour_rgb(code) for code in PALETTE]])
    hues = cv2.cvtColor(palette, cv2.COLOR_RGB2HSV)[0, :, 0].astype(float)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    detections = []
    for path in sorted(PARTS.glob("31111p*.dat")):
        if "Set 10885" not in path.read_text():
            continue
        peak, x, y, w, h = locate(ink, ink_template(path))
        patch = hsv[int(y-h*.4):int(y+h*.4), int(x-w*.4):int(x+w*.4)]
        chromatic = patch[(patch[:,:,1] > 85) & (patch[:,:,2] > 100), 0]
        if not len(chromatic) or peak < .34:
            raise ValueError(f"Insufficient picture evidence for {path.stem} (score {peak:.2f})")
        hue = np.bincount(chromatic, minlength=180).argmax()
        dist = abs(hues - hue)
        colour = PALETTE[int(np.minimum(dist, 180-dist).argmin())]
        detections.append(dict(part=path.stem, colour=colour, x=x, y=y, w=w, h=h, score=peak))
    return detections


def reconstruct(doc, max_steps=None):
    pieces = sorted(detect(doc), key=lambda p:p["x"])
    if len(pieces) != 15:
        raise ValueError("Expected 15 puzzle decorations in the parts library")
    stacks = []
    for piece in pieces:
        if not stacks or piece["x"] - stacks[-1][0]["x"] > .45 * piece["w"]:
            stacks.append([])
        stacks[-1].append(piece)
    if len(stacks) != 5 or any(len(s) != 3 for s in stacks):
        raise ValueError("Matched artwork does not form five three-piece stacks")
    lines = ["0 FILE 10885.ldr", "0 My First Fun Puzzle"]
    steps = 15 if max_steps is None else min(15, max_steps)
    for i, stack in enumerate(stacks[:(steps + 2)//3]):
        lines.append(f"1 16 {200*i} 0 0 1 0 0 0 1 0 0 0 1 animal-{i+1}.ldr")
    for i, stack in enumerate(stacks[:(steps + 2)//3]):
        lines.extend([f"0 FILE animal-{i+1}.ldr", "0 DUPLO picture assembly"])
        ordered = sorted(stack, key=lambda p:-p["y"])
        for level, p in enumerate(ordered[:steps - 3*i]):
            if level and ordered[level-1]["y"]-p["y"] < .55*p["h"]:
                raise ValueError("Matched decorations overlap in the booklet image")
            lines.extend([f"1 {p['colour']} 0 {-96*level} 0 1 0 0 0 1 0 0 0 1 {p['part']}.dat",
                          "0 STEP"])
    return "\n".join(lines + ["0 NOFILE", ""]), pieces
