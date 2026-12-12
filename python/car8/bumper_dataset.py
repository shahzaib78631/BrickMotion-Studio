#!/usr/bin/env python3
"""Mine native-labelled front-bumper graft examples.

For each car: detach the `front bumper` Studio submodel, find the part that actually
connects it to the body (the cross-edge mount), enumerate native-legal mount poses on
the body, and rigidly move the whole bumper to each pose. A pose is positive when the
whole module attaches without adding overlaps or disconnected groups.

Same-car and cross-car (donor bumper -> target body) examples are both mined, so the
ranker learns real graft interfaces, not just original positions.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np

from brickgen.corpus import strip_stem
from brickgen.geometry import nearest_rot24, world_bbox_from_local
from brickgen.native import BrickGenNative
from moc_architect.motifs import detect_model_canonical_axes

DATA_ROOT = Path("/Users/mac/Projects/BrickMotion-Data")
CARS_DIR = DATA_ROOT / "MOC" / "cars8"
VOCAB_PATH = DATA_ROOT / "brickgen" / "corpus_v3" / "vocab.json"
DEFAULT_OUT = Path(__file__).resolve().parents[2] / ".cache" / "brickgen" / "bumper_dataset.npz"
LIGHT = {36, 46, 47, 57, 41, 42}


def _primary(colors):
    c = Counter(x for x in colors if x not in LIGHT and x != 40)
    return c.most_common(1)[0][0] if c else 0


def _load(eng, path: Path):
    d = eng.load_model(path, check_overlaps=False, check_stability=False)
    if not d.get("ok") or not d.get("pieces"):
        return None
    ps = d["pieces"]
    return {
        "names": [strip_stem(p["part"]) for p in ps],
        "colors": [int(p["color"]) for p in ps],
        "mats": np.array([p["matrix"] for p in ps], dtype=np.float64).reshape(-1, 4, 4),
        "bb": np.array([p["bbox"] for p in ps], dtype=np.float32),
        "lb": np.array([p["local_bbox"] for p in ps], dtype=np.float32),
        "path": [str(p.get("path", "")) for p in ps],
        "edges": [(int(e[0]), int(e[1])) for e in d.get("edges", [])],
    }


def _bumper_indices(car) -> list[int]:
    idx = [i for i, p in enumerate(car["path"]) if "bumper" in p.lower()]
    front = [i for i in idx if "front" in car["path"][i].lower()]
    return front or idx


def _mount(car, module: list[int]):
    body = set(range(len(car["names"]))) - set(module)
    cross = Counter()
    for a, b in car["edges"]:
        if a in module and b in body:
            cross[a] += 1
        elif b in module and a in body:
            cross[b] += 1
    if not cross:
        return None
    return cross.most_common(1)[0][0]


def _features(car, module, mount, mat_cand, body_bb, mates, module_color, body_color, part_to_id):
    mount_orig = car["mats"][mount]
    T = mat_cand @ np.linalg.inv(mount_orig)
    m = car["bb"][module]
    center = 0.5 * (m[:, :3].min(0) + m[:, 3:].max(0))
    body_center = 0.5 * (body_bb[:3] + body_bb[3:])
    t = mat_cand[:3, 3] - body_center
    span = float((body_bb[3:] - body_bb[:3]).max())
    pid = part_to_id.get(car["names"][mount], 0)
    r24 = int(nearest_rot24(mat_cand[:3, :3]))
    return [
        float(pid), float(module_color), float(body_color),
        float(t[0]) / 20.0, float(t[1]) / 20.0, float(t[2]) / 20.0,
        float(r24) / 24.0,
        float(m[:, 3:6].max(0).sum() - m[:, :3].min(0).sum()) / 20.0,
        float(mates) / 8.0, span / 20.0, float(len(module)) / 50.0,
        1.0 if module_color == body_color else 0.0,
    ], T


def _min_gap(a: np.ndarray, b: np.ndarray) -> float:
    if len(a) == 0 or len(b) == 0:
        return 999.0
    dx = np.maximum(np.maximum(b[None, :, 0] - a[:, None, 3], a[:, None, 0] - b[None, :, 3]), 0.0)
    dy = np.maximum(np.maximum(b[None, :, 1] - a[:, None, 4], a[:, None, 1] - b[None, :, 4]), 0.0)
    dz = np.maximum(np.maximum(b[None, :, 2] - a[:, None, 5], a[:, None, 2] - b[None, :, 5]), 0.0)
    return float(np.sqrt(dx * dx + dy * dy + dz * dz).min())


def _fit_score(m: np.ndarray, b: np.ndarray, long_axis: int, lat_axis: int, front_low: bool) -> float:
    """Geometric fit: interface gap, top-edge, width, front overhang and centre alignment."""
    if len(m) == 0 or len(b) == 0:
        return 0.0
    gap = _min_gap(m, b)
    m_top, b_top = -float(m[:, 1].min()), -float(b[:, 1].min())
    top_delta = abs(m_top - b_top) / 20.0
    m_w = float(m[:, lat_axis].max() - m[:, lat_axis].min())
    b_w = float(b[:, lat_axis].max() - b[:, lat_axis].min())
    width_delta = abs(m_w - b_w) / 20.0
    m_front = float(m[:, long_axis].min() if front_low else m[:, long_axis].max())
    b_front = float(b[:, long_axis].min() if front_low else b[:, long_axis].max())
    front_delta = abs(m_front - b_front) / 20.0
    m_cy = 0.5 * float(m[:, 1].min() + m[:, 1].max())
    b_cy = 0.5 * float(b[:, 1].min() + b[:, 1].max())
    center_dy = abs(m_cy - b_cy) / 20.0
    penalty = gap / 20.0 + 1.0 * top_delta + 0.5 * width_delta + 0.5 * front_delta + 0.5 * center_dy
    return 1.0 / (1.0 + penalty)


def _best_shift(car, module, T, body_front_bb, long_axis, lat_axis, front_low):
    """Evaluate one-plate vertical and one-stud longitudinal repairs; return the best."""
    best_fit, best_cls, best_dy, best_dz, base_fit = -1.0, 4, 0, 0, 0.0
    for dyi, dy in enumerate((-8.0, 0.0, 8.0)):
        for dzi, dz in enumerate((-20.0, 0.0, 20.0)):
            T2 = np.eye(4)
            T2[1, 3] = dy
            T2[long_axis, 3] = dz
            m_bbs = np.array([
                world_bbox_from_local(car["lb"][i], T2 @ T @ car["mats"][i]) for i in module
            ], dtype=np.float32)
            fit = _fit_score(m_bbs, body_front_bb, long_axis, lat_axis, front_low)
            if dy == 0.0 and dz == 0.0:
                base_fit = fit
            if fit > best_fit:
                best_fit, best_cls, best_dy, best_dz = fit, dyi * 3 + dzi, dy, dz
    return base_fit, best_fit, best_cls, best_dy, best_dz


def _mine(eng, donor, target, part_to_id, max_hosts, max_cand):
    module = _bumper_indices(donor)
    if len(module) < 4:
        return []
    mount = _mount(donor, module)
    if mount is None:
        return []
    target_module = set(_bumper_indices(target))
    body_idx = [i for i in range(len(target["names"])) if i not in target_module]
    if not body_idx:
        return []

    body_bb = target["bb"][body_idx]
    body_lo, body_hi = body_bb[:, :3].min(0), body_bb[:, 3:].max(0)
    body_span = body_hi - body_lo
    module_center = 0.5 * (donor["bb"][module][:, :3].min(0) + donor["bb"][module][:, 3:].max(0))

    # The target's own removed bumper tells us which end is the front, unambiguously.
    long_axis = 0 if body_span[0] > body_span[2] * 1.15 else 2
    all_lo = target["bb"][:, :3].min(0)
    all_hi = target["bb"][:, 3:].max(0)
    tm = target["bb"][sorted(target_module)] if target_module else target["bb"]
    tm_center = 0.5 * (tm[:, :3].min(0) + tm[:, 3:].max(0))
    rel = tm_center[long_axis] - 0.5 * (all_lo[long_axis] + all_hi[long_axis])
    front_low = rel < 0
    front_end = body_lo[long_axis] if front_low else body_hi[long_axis]
    lat_axis = 0 if long_axis == 2 else 2
    centers = 0.5 * (body_bb[:, :3] + body_bb[:, 3:])
    near = np.abs(centers[:, long_axis] - front_end) < 120.0
    body_front_bb = body_bb[near] if near.any() else body_bb

    eng.reset()
    world = [eng.add(target["names"][i], target["colors"][i], target["mats"][i]) for i in body_idx]
    base = eng.check()
    if base.overlaps > 4:
        eng.reset()
        return []

    # Hosts near the front of the target body, nearest to the donor module's centre.
    host_rows = []
    for wi, i in enumerate(body_idx):
        c = 0.5 * (target["bb"][i][:3] + target["bb"][i][3:])
        d = abs(c[long_axis] - front_end) + 0.5 * np.linalg.norm(c - module_center)
        host_rows.append((d, wi))
    host_rows.sort()
    hosts = np.array([world[wi] for _, wi in host_rows[:max_hosts]], dtype=np.int32)

    mount_stem = donor["names"][mount]
    cand = eng.candidates(mount_stem, hosts=hosts, max_out=max_cand, filter_collisions=True)
    mats = cand.get("matrices")
    if mats is None or len(mats) == 0:
        eng.reset()
        return []

    module_color = _primary([donor["colors"][i] for i in module])
    body_color = _primary([target["colors"][i] for i in body_idx])
    rows = []
    for k in range(len(mats)):
        feats, T = _features(donor, module, mount, mats[k], np.concatenate([body_lo, body_hi]), int(cand["mates"][k]), module_color, body_color, part_to_id)
        base_fit, best_fit, best_cls, _, _ = _best_shift(donor, module, T, body_front_bb, long_axis, lat_axis, front_low)
        for i in module:
            eng.add(donor["names"][i], donor["colors"][i], T @ donor["mats"][i])
        chk = eng.check()
        label = 1.0 if (chk.overlaps <= base.overlaps and chk.groups <= base.groups) else 0.0
        for _ in module:
            eng.pop()
        rows.append(feats + [label, base_fit, best_fit, float(best_cls)])

    # The original placement is the canonical positive for a same-car detachment.
    if donor is target:
        feats, T0 = _features(donor, module, mount, donor["mats"][mount], np.concatenate([body_lo, body_hi]), 8, module_color, body_color, part_to_id)
        base_fit, best_fit, best_cls, _, _ = _best_shift(donor, module, T0, body_front_bb, long_axis, lat_axis, front_low)
        for i in module:
            eng.add(donor["names"][i], donor["colors"][i], donor["mats"][i])
        chk = eng.check()
        rows.append(feats + [1.0 if (chk.overlaps <= base.overlaps and chk.groups <= base.groups) else 0.0, base_fit, best_fit, float(best_cls)])
    eng.reset()
    return rows


def build(out: Path, max_cars: int, cross_pairs: int, max_hosts: int, max_cand: int, pattern: str = "*.io") -> dict:
    vocab = json.loads(VOCAB_PATH.read_text())
    part_to_id = {p: i for i, p in enumerate(vocab["parts"])}
    eng = BrickGenNative(use_studio=True)
    files = sorted(CARS_DIR.glob(pattern))[:max_cars]
    cars = [c for c in (_load(eng, f) for f in files) if c is not None]
    print(f"loaded {len(cars)} cars", flush=True)
    rows = []
    for i, car in enumerate(cars):
        rows.extend(_mine(eng, car, car, part_to_id, max_hosts, max_cand))
        for p in range(cross_pairs):
            other = cars[(i + 1 + p * 7) % len(cars)]
            if other is not car:
                rows.extend(_mine(eng, car, other, part_to_id, max_hosts, max_cand))
        if (i + 1) % 5 == 0:
            pos = sum(1 for r in rows if r[-1] > 0.5)
            print(f"  {i + 1}/{len(cars)} rows={len(rows)} pos={pos}", flush=True)
    if not rows:
        raise SystemExit("no bumper rows mined")
    arr = np.array(rows, dtype=np.float32)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, X=arr[:, :12], y=arr[:, 12], fit=arr[:, 13], best_fit=arr[:, 14], shift=arr[:, 15])
    meta = {"rows": int(len(arr)), "positives": int((arr[:, 12] > 0.5).sum()),
            "features": ["mount_part", "module_color", "body_color", "tx", "ty", "tz", "rot24",
                          "module_size", "mates", "body_span", "module_n", "palette_match"]}
    out.with_suffix(".json").write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta, indent=2), flush=True)
    return meta


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--max-cars", type=int, default=40)
    ap.add_argument("--cross-pairs", type=int, default=1)
    ap.add_argument("--pattern", type=str, default="*.io")
    ap.add_argument("--max-hosts", type=int, default=36)
    ap.add_argument("--max-cand", type=int, default=24)
    a = ap.parse_args()
    build(a.out, a.max_cars, a.cross_pairs, a.max_hosts, a.max_cand, a.pattern)


if __name__ == "__main__":
    main()
