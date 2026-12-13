"""Read orientation from visible LDraw print polygons after seating a part."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial import cKDTree

from assembly_model.ldraw import _type1

from ..inventory_check import base_number
from .picture import colour_rgb
from .render import mesh, rasterize, render
from .scorer import _is_printed


@lru_cache(maxsize=128)
def _coloured_mesh(lib, name):
    """Triangulate LDraw faces while retaining inherited material colours."""
    triangles, colours = [], []

    def visit(ref, matrix, inherited, ancestors):
        path = lib.find(ref)
        if path is None or path in ancestors:
            return
        for line in Path(path).read_text(errors="replace").splitlines():
            fields = line.split()
            if len(fields) < 2 or fields[0] not in ("1", "3", "4"):
                continue
            try:
                code = int(fields[1], 0)
            except ValueError:
                continue
            code = inherited if code == 16 else code
            if fields[0] == "1":
                transform, child = _type1(fields)
                if child is not None:
                    visit(child.lower(), matrix @ transform, code, ancestors | {path})
                continue
            n = int(fields[0])
            try:
                local = np.asarray(fields[2:2 + n * 3], dtype=float).reshape(n, 3)
            except ValueError:
                continue
            world = local @ matrix[:3, :3].T + matrix[:3, 3]
            triangles.append(world[:3])
            colours.append(code)
            if n == 4:
                triangles.append(world[[0, 2, 3]])
                colours.append(code)

    visit(name, np.eye(4), 16, set())
    return np.asarray(triangles).reshape(-1, 3, 3), np.asarray(colours, dtype=np.int32)


@lru_cache(maxsize=128)
def _body_turns(lib, part):
    vertices = np.unique(mesh(lib, base_number(part)).reshape(-1, 3), axis=0)
    if not len(vertices):
        return ()
    tree = cKDTree(vertices)
    rotations = []
    for angle in np.radians(np.arange(0, 360, 45)):
        c, s = np.cos(angle), np.sin(angle)
        rotate = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
        if tree.query(vertices @ rotate.T)[0].max() < 0.02:
            rotations.append(rotate)
    return rotations


def _rgb_colour(code, body):
    if code == 16:
        return colour_rgb(body)
    if code >> 24 == 2:
        return (code >> 16 & 255, code >> 8 & 255, code & 255)
    return colour_rgb(code)


def orient_visible_prints(lib, base, placed, picture, view):
    """Turn symmetric bodies only when their printed colours fit visibly better."""
    printed = [(index, _body_turns(lib, part)) for index, (part, _, _) in enumerate(placed) if _is_printed(part)]
    if not any(len(turns) >= 2 for _, turns in printed):
        return placed, 0
    shape = picture.rgb.shape[:2]
    _, owners = render(lib, base + placed, view, shape)
    revised = list(placed)
    changed = 0
    for index, turns in printed:
        if len(turns) < 2:
            continue
        part, colour, pose = placed[index]
        triangles, codes = _coloured_mesh(lib, part + ".dat")
        if len(set(codes.tolist())) < 2:
            continue
        yy, xx = np.nonzero(owners == len(base) + index)
        if len(xx) < 36:
            continue
        y0, y1, x0, x1 = yy.min(), yy.max() + 1, xx.min(), xx.max() + 1
        observed = picture.rgb[y0:y1, x0:x1].astype(np.float32)
        visible = (owners[y0:y1, x0:x1] == len(base) + index) & ~picture.arrows[y0:y1, x0:x1]
        visible = cv2.erode(visible.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
        if int(visible.sum()) < 24:
            continue
        palette = np.asarray([_rgb_colour(int(code), colour) for code in codes], dtype=np.float32)
        options = []
        for turn in turns:
            rotation = pose[:3, :3] @ turn
            world = triangles @ rotation.T + pose[:3, 3]
            screen = view.project(world.reshape(-1, 3)).reshape(-1, 3, 3)
            screen[:, :, :2] -= (x0, y0)
            _, faces = rasterize(screen, np.arange(len(triangles)), visible.shape)
            selected = visible & (faces >= 0)
            if selected.sum() < 0.9 * visible.sum():
                options.append((-1.0, rotation))
                continue
            expected = palette[faces[selected]]
            actual = observed[selected]
            expected -= expected.mean(axis=0)
            actual -= actual.mean(axis=0)
            norm = np.linalg.norm(expected) * np.linalg.norm(actual)
            similarity = float((expected * actual).sum() / norm) if norm > 1 else -1.0
            options.append((similarity, rotation))
        best, rotation = max(options, key=lambda item: item[0])
        if best >= 0.30 and best - options[0][0] >= 0.08:
            updated = pose.copy()
            updated[:3, :3] = rotation
            revised[index] = (part, colour, updated)
            changed += 1
    return revised, changed
