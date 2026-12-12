"""Resolve reviewed tower-layer relationships using connector candidates and CAD geometry."""
import numpy as np

from booklet_mpd.solver.render import mesh


def platform_seam(lib, part):
    """Midpoint of the long, uncut edge of a tapered half-platform."""
    points = mesh(lib, part).reshape(-1, 3)[:, [0, 2]]
    lo, hi = points.min(0), points.max(0)
    short = int(np.argmin(hi - lo))
    long = 1 - short
    widths = []
    for end in (lo[short], hi[short]):
        edge = points[np.isclose(points[:, short], end), long]
        widths.append(np.ptp(edge))
    if np.isclose(*widths):
        raise ValueError("Platform has no uniquely long seam")
    midpoint = (lo + hi) / 2
    midpoint[short] = (lo[short], hi[short])[int(np.argmax(widths))]
    return np.array([midpoint[0], 0., midpoint[1]])


def layer_options(lib, rule, part, base, model, axis, options):
    """Keep legal snaps that satisfy the booklet's annotated layer relationship."""
    if rule not in {"start-platform", "complete-platform", "stack", "cap"}:
        raise ValueError(f"Unknown reviewed layer relationship: {rule}")
    if axis is None:
        return []
    if rule == "complete-platform" and part == base[-1][0]:
        old = base[-1][2]
        half_turn = np.diag([-1., 1., -1.])
        target = old.copy()
        target[:3,:3] = half_turn @ old[:3,:3]
        target[[0,2],3] = 2 * axis - old[[0,2],3]
        return [c for c in options if np.allclose(c["matrix"], target, atol=.01)]
    if rule == "complete-platform" and len(model) == len(base):
        return []  # Close the platform before attaching the centre brick.
    seam = platform_seam(lib, part) if rule == "start-platform" else np.zeros(3)
    centred = []
    for candidate in options:
        matrix = candidate["matrix"]
        point = matrix[:3,:3] @ seam + matrix[:3,3]
        if np.allclose(point[[0,2]], axis, atol=.01):
            centred.append(candidate)
    if not centred:
        return []
    # Among centred snaps retain the uppermost seating plane. Interior snaps
    # in hollow cylinders also satisfy the axis test.
    top = min(c["matrix"][1,3] for c in centred)
    return [c for c in centred if abs(c["matrix"][1,3] - top) < .01]
