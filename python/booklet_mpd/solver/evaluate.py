"""Scoring helpers for the solver benchmark (answer key used only here, never at inference).

* Ids: a predicted id counts as the answer key's id when it is the same physical part (same base
  number, or an identical LDraw triangle mesh): booklets and OMR files name aliases differently.
* Moulds: two moulds of one part (MOULD_VARIANTS) count as one: the booklet's element may name one and the
  answer key the other. Only pairs the owner agreed to are listed.
* Frame: a free-run model (or a first step) is built in its own frame, so before scoring it is moved
  by the rigid transform that best maps it onto the answer key (tried from each predicted/true pair
  of the same part and colour, rotations restricted to the 24 cube turns).
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from ..inventory_check import _plain, base_number, colour_aliases, geometry_equivalent
from ..metrics import chamfer_distance
from ..score import exact_flags

_GEQ: dict = {}
MOULD_VARIANTS = [{"2780", "61332"}]     # black Technic friction pin, slotted and type 2 (42120)
LDCONFIG = __import__("pathlib").Path(__file__).resolve().parents[3] / "public/ldraw/LDConfig.ldr"


@lru_cache(maxsize=1)
def _rubber() -> dict[int, int]:
    return colour_aliases(LDCONFIG)


def same_colour(a: int, b: int) -> bool:
    """Same printed colour: a rubber colour (Rubber_Black 256) counts as its plain one (Black 0)."""
    rubber = _rubber()
    return rubber.get(int(a), int(a)) == rubber.get(int(b), int(b))


def same_part(lib, a: str, b: str) -> bool:
    a, b = _plain(a), _plain(b)
    if a == b or base_number(a) == base_number(b):
        return True
    if any(a in group and b in group for group in MOULD_VARIANTS):
        return True
    key = (id(lib), *sorted((a, b)))
    if key not in _GEQ:
        _GEQ[key] = geometry_equivalent(lib, a, b)
    return _GEQ[key]


def canonical(lib, predicted: list, truth: list) -> list:
    """Rename predicted ids to the answer key's id of the same physical part and colour."""
    names = {(p, c) for p, c, _m in truth}
    out = []
    for p, c, m in predicted:
        if (p, c) not in names:
            for tp, tc in names:
                if tc == c and same_part(lib, p, tp):
                    p = tp
                    break
        out.append((p, c, m))
    return out


def _is_cube_rotation(r: np.ndarray) -> bool:
    return np.allclose(np.abs(r).sum(0), 1, atol=1e-3) and np.allclose(np.abs(r).max(0), 1, atol=1e-3)


def aligned(lib, predicted: list, truth: list, max_tries: int = 240) -> tuple[list, int]:
    """(predicted moved onto the answer key's frame, exact count) for the best rigid alignment.

    Orders candidate anchor parts by rarity in `truth` across the entire predicted model (so an
    unmerged early stand or a misread step-1 common plate can never starve the main assembly of
    anchors), pre-filters candidate rigid cube transforms with a fast 3D translation count, and
    verifies exact vertex-geometry matches with `exact_flags` (0.001 LDU)."""
    from collections import Counter
    from ..viewfit import ORIENTATIONS
    predicted = canonical(lib, predicted, truth)
    if not predicted or not truth:
        return predicted, 0
    best = (predicted, sum(exact_flags(lib, predicted, truth)))
    if best[1] == len(truth):
        return best

    # Precompute truth frequency and fast (part, colour) -> truth translations array for O(N) pre-filtering
    tc_cnt = Counter((tp, tc) for tp, tc, _tm in truth)
    truth_by_pc: dict[tuple[str, int], list[np.ndarray]] = {}
    for tp, tc, tm in truth:
        truth_by_pc.setdefault((tp, tc), []).append(np.asarray(tm, float))

    pred_mats = np.array([np.asarray(mm, float) for _pp, _cc, mm in predicted], dtype=np.float64)
    pred_pos = pred_mats[:, :3, 3]
    pred_pcs = [(pp, cc) for pp, cc, _mm in predicted]

    # Stratify rare anchors across the whole model so every sub-assembly gets anchor coverage
    valid_idxs = [i for i, pc in enumerate(pred_pcs) if pc in truth_by_pc]
    valid_idxs.sort(key=lambda i: (tc_cnt[pred_pcs[i]], (i * 7) % max(1, len(predicted))))

    tries = 0
    seen: set = set()
    for i in valid_idxs[:min(64, len(valid_idxs))]:
        p, c = pred_pcs[i]
        m = pred_mats[i]
        m_inv_r = np.linalg.inv(m[:3, :3])
        for tm in truth_by_pc[(p, c)]:
            for sym in ORIENTATIONS:
                R = tm[:3, :3] @ sym @ m_inv_r
                if not _is_cube_rotation(R):
                    continue
                R = np.round(R)
                t = tm[:3, 3] - R @ m[:3, 3]
                key = tuple(np.round(R, 1).ravel()) + tuple(np.round(t, 1))
                if key in seen:
                    continue
                seen.add(key)
                T = np.eye(4)
                T[:3, :3], T[:3, 3] = R, t
                if not exact_flags(lib, [(p, c, T @ m)], [(p, c, tm)])[0]:
                    continue
                # Fast translation upper-bound check before full mesh vertex comparison:
                # count how many predicted parts land within 0.05 LDU of a matching (part, colour) truth origin!
                moved_pos = pred_pos @ R.T + t
                ub = 0
                rem = len(predicted)
                for idx_p, pc_p in enumerate(pred_pcs):
                    t_list = truth_by_pc.get(pc_p)
                    if t_list is not None:
                        pos_p = moved_pos[idx_p]
                        if any(np.all(np.abs(pos_p - tm_k[:3, 3]) <= 0.05) for tm_k in t_list):
                            ub += 1
                    rem -= 1
                    if ub + rem <= best[1]:
                        break
                if ub <= best[1]:
                    continue
                moved = [(pp, cc, T @ mm) for (pp, cc, _), mm in zip(predicted, pred_mats)]
                n = sum(exact_flags(lib, moved, truth))
                if n > best[1]:
                    best = (moved, n)
                tries += 1
                if tries >= max_tries or best[1] == len(truth):
                    return best
    return best


def step_scores(lib, predicted: list, truth: list, frame_free: bool = False) -> dict:
    if frame_free:
        moved, exact = aligned(lib, predicted, truth)
    else:
        moved = canonical(lib, predicted, truth)
        exact = sum(exact_flags(lib, moved, truth)) if moved else 0
    return {"parts": len(truth), "predicted": len(predicted), "exact": int(exact),
            "all_exact": bool(len(truth) and exact == len(truth) and len(predicted) == len(truth))}


def model_scores(lib, predicted: list, truth: list) -> dict:
    moved, exact = aligned(lib, predicted, truth)
    flags = exact_flags(lib, moved, truth) if moved else []
    return {"parts": len(truth), "predicted": len(predicted), "exact": int(exact),
            "component_accuracy": exact / len(truth) if truth else 0.0,
            "model_accuracy": float(len(predicted) == len(truth) and exact == len(truth)),
            "chamfer": chamfer_distance(lib, moved, truth) if moved and truth else float("inf"),
            "flags": [bool(f) for f in flags]}
