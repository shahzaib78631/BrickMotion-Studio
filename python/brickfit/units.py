"""Canonical keys for sub-assemblies: colour-blind, frame-free, folded over each part's own symmetries."""
from __future__ import annotations

import hashlib

import numpy as np

from .ldraw import Piece, sym_group


def _rkey(R: np.ndarray) -> tuple:
    return tuple(float(x) + 0.0 for x in np.round(R, 2).flat)


def canon_R(part: str, R: np.ndarray) -> tuple:
    """The smallest rounded R @ S over the part's symmetries S: the same look gives the same tuple."""
    return min(_rkey(R @ S) for S in sym_group(part))


def _entries(pieces: list[Piece], a: int, A: np.ndarray) -> tuple:
    ta = pieces[a].t
    rows = []
    for p in pieces:
        rel_t = tuple(int(x) + 0 for x in np.round(A.T @ (p.t - ta)))
        rows.append((p.part, rel_t, canon_R(p.part, A.T @ p.R)))
    return tuple(sorted(rows))


def canonical(pieces: list[Piece]) -> tuple:
    """Minimum entry list over anchors (members of the smallest part name) and the anchor's symmetries."""
    first = min(p.part for p in pieces)
    best = None
    for a, p in enumerate(pieces):
        if p.part != first:
            continue
        for S in sym_group(p.part):
            e = _entries(pieces, a, p.R @ S)
            if best is None or e < best:
                best = e
    return best


def unit_key(pieces: list[Piece]) -> str:
    return hashlib.sha1(repr(canonical(pieces)).encode()).hexdigest()[:20]


def template(pieces: list[Piece]) -> list[tuple[str, list[int], list[float]]]:
    """The canonical entry list as JSON-able rows: (part, rel t, rel R flat)."""
    return [(part, list(t), list(R)) for part, t, R in canonical(pieces)]
