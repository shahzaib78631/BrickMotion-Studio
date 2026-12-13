"""Directed arrow evidence for seating exploded stud and short pin connections."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np

from brickheadz.connectors import catalog


@dataclass(frozen=True)
class Arrow:
    tail: np.ndarray
    tip: np.ndarray
    direction: np.ndarray


def directed_arrows(rgb: np.ndarray, seeds: np.ndarray) -> tuple[Arrow, ...]:
    """Recover full red/green arrows from the conservative shaft mask.

    A shaft must touch the mask already vetted for page background. The wider
    end of an elongated connected component is the arrowhead. Ambiguous and
    bent components leave the existing placement score alone.
    """
    if not seeds.any():
        return ()
    red, green, blue = rgb.astype(np.int16).transpose(2, 0, 1)
    colours = (
        (red > 135) & (green < 130) & (blue < 140) & (red - green > 65),
        (green > 115) & (red < 115) & (blue < 140) & (green - red > 50) & (green - blue > 25),
    )
    arrows = []
    for colour in colours:
        _, labels, stats, _ = cv2.connectedComponentsWithStats(colour.astype(np.uint8))
        for component in np.unique(labels[seeds & colour]):
            x, y, w, h, area = stats[component]
            if max(w, h) < 10 or area < 16:
                continue
            yy, xx = np.nonzero(labels[y:y + h, x:x + w] == component)
            points = np.column_stack((xx + x, yy + y)).astype(float)
            centre = points.mean(axis=0)
            centred = points - centre
            eigenvalues, axes = np.linalg.eigh(centred.T @ centred)
            if eigenvalues[1] < 8 * eigenvalues[0]:
                continue
            along = centred @ axes[:, 1]
            across = centred @ axes[:, 0]
            length = float(np.ptp(along))
            t = (along - along.min()) / length
            lo = (0.10 <= t) & (t <= 0.44)
            hi = (0.56 <= t) & (t <= 0.90)
            if not lo.any() or not hi.any():
                continue
            widths = [float(np.ptp(across[band])) + 1 for band in (lo, hi)]
            if max(widths) < 1.6 * min(widths) or abs(widths[1] - widths[0]) < 2:
                continue
            head_high = widths[1] > widths[0]
            head = t >= 0.94 if head_high else t <= 0.06
            tail = t <= 0.06 if head_high else t >= 0.94
            tip_xy, tail_xy = points[head].mean(0), points[tail].mean(0)
            direction = tip_xy - tail_xy
            arrows.append(Arrow(tail_xy, tip_xy, direction / np.linalg.norm(direction)))
    return tuple(arrows)


@lru_cache(maxsize=1024)
def _arrow_contacts(lib, part: str) -> tuple[np.ndarray, np.ndarray]:
    # An anti-stud origin lies at the mating plane. The arrow tip points at
    # the visible top of a stud, about four LDraw units inside the new part.
    frames = [conn.frame for conn in (catalog().connectors(part) or ())
              if conn.family == "stud" and conn.sub == "hole"]
    origins = [frame[:3, 3] for frame in frames]
    inward = [-frame[:3, 1] for frame in frames]
    name = part if part.endswith(".dat") else part + ".dat"
    # A short capped peg (e.g. on a small accessory) enters a hollow stud.
    # Long axles can slide through several receivers, so their ends are
    # deliberately left to the ordinary geometry solver.
    for snap in lib.snaps(name):
        if (snap.kind == "cyl" and snap.gender == "M" and snap.caps == "one" and not snap.slide
                and len(snap.sections) == 1 and 0 < snap.radius <= 3 and 0 < snap.length <= 12):
            axis = np.asarray(snap.axis)
            origins.append(np.asarray(snap.pos) + 0.5 * snap.length * axis)
            inward.append(-axis)
    return np.asarray(origins).reshape(-1, 3), np.asarray(inward).reshape(-1, 3)


def propose_arrow_lifts(lib, view, part, rotation, translations, arrows, max_lift):
    """Offer one extra drawn pose per nearby seat, leaving the seat unchanged.

    Project the known stud axis and solve for the lift from the arrow's tail.
    Each proposal still goes through normal sprite scoring and seated collision checks.
    """
    if not arrows or not len(translations):
        return []
    origins, inward = _arrow_contacts(lib, part)
    if not len(origins):
        return []
    tolerance = max(3.0, 5.0 * view.scale)
    shifts = inward @ rotation.T
    origins = origins @ rotation.T
    contact = view.project((translations[:, None] + origins).reshape(-1, 3))[:, :2].reshape(-1, len(origins), 2)
    projected_axes = (shifts @ view.matrix[:2].T) * view.scale
    norms = np.linalg.norm(projected_axes, axis=1)
    axes = projected_axes / np.maximum(norms[:, None], 1e-6)
    tip = contact + 4 * projected_axes
    best_error = np.full(len(translations), np.inf)
    best_lift = np.zeros(len(translations))
    best_axis = np.zeros(len(translations), dtype=int)
    for arrow in arrows:
        if not np.any(axes @ -arrow.direction >= 0.8):
            continue
        landing = np.minimum(np.linalg.norm(tip - arrow.tip, axis=-1), np.linalg.norm(contact - arrow.tip, axis=-1))
        toward_tail = arrow.tail - contact
        lift = (toward_tail * axes).sum(axis=-1) / np.maximum(norms, 1e-6)
        residual = np.linalg.norm(toward_tail - lift[:, :, None] * projected_axes, axis=-1)
        valid = ((axes @ -arrow.direction >= 0.8) & (norms > 0.3) &
                 (landing <= tolerance) & (residual <= tolerance) & (lift >= 8) & (lift <= max_lift))
        errors = np.where(valid, np.hypot(landing, residual), np.inf)
        nearest = errors.argmin(axis=1)
        rows = np.arange(len(nearest))
        improved = errors[rows, nearest] < best_error
        best_error[improved] = errors[rows, nearest][improved]
        best_lift[improved] = lift[rows, nearest][improved]
        best_axis[improved] = nearest[improved]
    return [(i, float(best_lift[i]), best_lift[i] * shifts[best_axis[i]]) for i in np.flatnonzero(np.isfinite(best_error))]


def contact_arrow_support(lib, view, placed, drawn, arrows: tuple[Arrow, ...]) -> float:
    """Bounded evidence that the same contacts account for tails and tips."""
    if not arrows:
        return 0.0
    best = np.zeros(len(arrows))
    tolerance = max(3.0, 5.0 * view.scale)
    for (part, _, seat), (_, _, floating) in zip(placed, drawn):
        shift = floating[:3, 3] - seat[:3, 3]
        if np.linalg.norm(shift) < 1:
            continue
        origins, inward = _arrow_contacts(lib, part)
        if not len(origins):
            continue
        # Use only the side facing away from the drawn displacement. Do
        # not treat an arbitrary connector on the far side as a landing site.
        facing = (inward @ seat[:3, :3].T) @ shift > 0.5 * np.linalg.norm(shift)
        if not facing.any():
            continue
        world = origins[facing] @ seat[:3, :3].T + seat[:3, 3]
        contact = view.project(world)[:, :2]
        displayed = view.project(world + shift)[:, :2]
        tip = view.project(world + 4 * (inward[facing] @ seat[:3, :3].T))[:, :2]
        move = view.project(np.stack((shift, np.zeros(3))))
        move = move[1, :2] - move[0, :2]
        if np.linalg.norm(move) < tolerance:
            continue
        direction = move / np.linalg.norm(move)
        for i, arrow in enumerate(arrows):
            alignment = float(direction @ arrow.direction)
            if alignment < 0.8:
                continue
            landing = np.minimum(np.linalg.norm(tip - arrow.tip, axis=1), np.linalg.norm(contact - arrow.tip, axis=1))
            start = displayed - arrow.tail
            lateral = start @ np.array([-arrow.direction[1], arrow.direction[0]])
            along = start @ arrow.direction
            error = np.hypot(landing, np.hypot(lateral, 0.5 * along))
            best[i] = max(best[i], alignment * float(np.exp(-0.5 * (error.min() / tolerance) ** 2)))
    return float(best.mean())
