"""Seat a closed ring through a clearance hole using its LDraw centreline."""

from __future__ import annotations

from functools import lru_cache
from itertools import combinations

import numpy as np

from .render import mesh

# The model has a 6.5 LDU wire section and a larger closure ball. Only the
# wire can pass through a receiver. The supported span is measured on the
# part file, independently of any booklet or model.
WIRE_RADIUS = {"73767": 3.25}


@lru_cache(maxsize=8)
def _wire_frames(lib, part, radius):
    vertices = mesh(lib, part).reshape(-1, 3)
    line = np.unique(vertices[np.isclose(vertices[:, 1], radius, atol=1e-4)], axis=0)
    if len(line) < 6:
        return ()
    line[:, 1] = 0
    centre = np.mean(line, axis=0)
    line = line[np.argsort(np.arctan2(line[:, 2] - centre[2], line[:, 0] - centre[0]))]
    tangents = np.roll(line, -1, axis=0) - np.roll(line, 1, axis=0)
    up = np.array([0., 1., 0.])
    return tuple(
        (point, np.column_stack((tangent / length, up, np.cross(tangent / length, up))))
        for point, tangent in zip(line, tangents)
        if np.linalg.norm(point) > 2 * radius and (length := np.linalg.norm(tangent)) > 1
    )


def threaded_candidates(lib, part, base):
    radius = WIRE_RADIUS.get(part.removesuffix(".dat"))
    if radius is None:
        return []
    frames = _wire_frames(lib, part, radius)
    holes = []
    for host, (name, _, matrix) in enumerate(base):
        for snap in lib.snaps(name.removesuffix(".dat") + ".dat"):
            if (snap.kind != "cyl" or snap.gender != "F" or snap.caps != "none" or not snap.center
                    or not snap.sections or not all(s[0] == "R" and radius < s[1] < 3 * radius for s in snap.sections)):
                continue
            axis = matrix[:3, :3] @ snap.axis
            origin = matrix[:3, :3] @ snap.pos + matrix[:3, 3]
            up = matrix[:3, 1] - axis * (matrix[:3, 1] @ axis)
            if np.linalg.norm(up) < 0.5:
                up = matrix[:3, 0] - axis * (matrix[:3, 0] @ axis)
            holes.append((host, origin, axis, up / np.linalg.norm(up), snap.length))
    # Two adjoining co-axial eyelets can accept a single wire across their
    # joint. Their shared centre is a distinct attachment hypothesis.
    centres = list(holes)
    for a, b in combinations(holes, 2):
        delta = b[1] - a[1]
        axial = float(a[2] @ delta)
        if (abs(float(a[2] @ b[2])) > 0.99 and np.linalg.norm(delta - axial * a[2]) < 0.5
                and 1.0 < abs(axial) <= (a[4] + b[4]) / 2 + 0.5):
            centres.append((a[0], (a[1] + b[1]) / 2, a[2], a[3], max(a[4], b[4])))

    out = []
    for host, origin, axis, up, _ in centres:
        across = np.cross(axis, up)
        for point, frame in frames:
            for tangent in (axis, -axis):
                for normal in (up, -up, across, -across):
                    rotation = np.column_stack((tangent, normal, np.cross(tangent, normal))) @ frame.T
                    matrix = np.eye(4)
                    matrix[:3, :3] = rotation
                    matrix[:3, 3] = origin - rotation @ point
                    out.append({"matrix": matrix, "host": host, "kind": "threaded", "axis": tangent})
    return out
