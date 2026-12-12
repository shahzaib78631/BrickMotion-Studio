#!/usr/bin/env python3
"""Mine native-labelled seam/graft examples from human car MOCs.

The learned seam planner needs examples of "this placement stitches these two
modules". We do not hand-label them: we cut a human car at a plane, remove the
parts that bridge the cut, ask the native solver for every legal candidate, and
label a candidate positive when adding it reconnects the halves with zero
overlaps. The native engine is the oracle.

Modes:
  same  : front half + rear half of the SAME car (learn what a valid seam is)
  cross : front half of car A + rear half of car B (learn to graft different cars)

Output: `.cache/brickgen/seam_dataset.npz` + `seam_meta.json`
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from brickgen.corpus import strip_stem
from brickgen.geometry import canonicalize_poses
from brickgen.native import BrickGenNative
from moc_architect.motifs import detect_model_canonical_axes

DATA_ROOT = Path("/Users/mac/Projects/BrickMotion-Data")
CARS_DIR = DATA_ROOT / "MOC" / "cars8"
VOCAB_PATH = DATA_ROOT / "brickgen" / "corpus_v3" / "vocab.json"
DEFAULT_OUT = Path(__file__).resolve().parents[2] / ".cache" / "brickgen" / "seam_dataset.npz"

# Bridge vocabulary: plates, tiles and a few slopes that make clean structural seams.
BRIDGE_PARTS = ["3023", "3023b", "3710", "3460", "3031", "3034", "3069b", "2431", "3666", "85984", "54200", "3005", "3004"]
LIGHT_COLORS = {36, 46, 47, 57, 41, 42}


def _load_car(eng: BrickGenNative, path: Path):
    d = eng.load_model(path, check_overlaps=False, check_stability=False)
    if not d.get("ok") or not d.get("pieces"):
        return None
    ps = d["pieces"]
    names = [strip_stem(p["part"]) for p in ps]
    colors = [int(p["color"]) for p in ps]
    mats = np.array([p["matrix"] for p in ps], dtype=np.float64).reshape(-1, 4, 4)
    lbs = np.array([p["local_bbox"] for p in ps], dtype=np.float32)
    cmats, wb = canonicalize_poses(mats, lbs, force_upright=True)
    long_axis, front_sign = detect_model_canonical_axes(names, colors, cmats)
    if long_axis == 2 and front_sign > 0:
        flip = np.diag([-1.0, 1.0, -1.0, 1.0])
        cmats = flip[None] @ cmats
        cmats, wb = canonicalize_poses(cmats, lbs, force_upright=True)
    from collections import Counter
    body = Counter(c for c in colors if c not in LIGHT_COLORS and c != 40)
    body_color = body.most_common(1)[0][0] if body else 0
    return {"name": path.stem, "names": names, "colors": colors, "mats": cmats, "bbox": wb, "body": body_color}


def _split_at(car, plane: float):
    bridge, a, b = [], [], []
    for i in range(len(car["names"])):
        lo, hi = car["bbox"][i][2], car["bbox"][i][5]
        if lo < plane < hi:
            bridge.append(i)
        elif hi <= plane:
            a.append(i)
        else:
            b.append(i)
    return a, b, bridge


def _bbox_dist(box: np.ndarray, boxes: np.ndarray) -> float:
    if len(boxes) == 0:
        return 999.0
    dx = np.maximum(np.maximum(boxes[:, 0] - box[3], box[0] - boxes[:, 3]), 0.0)
    dy = np.maximum(np.maximum(boxes[:, 1] - box[4], box[1] - boxes[:, 4]), 0.0)
    dz = np.maximum(np.maximum(boxes[:, 2] - box[5], box[2] - boxes[:, 5]), 0.0)
    return float(np.sqrt(dx * dx + dy * dy + dz * dz).min())


def _mine_plane(eng: BrickGenNative, a_car, b_car, plane: float, part_to_id: dict, color: int, max_hosts=36, max_cand=192):
    a_idx, _, _ = _split_at(a_car, plane)
    _, b_idx, b_bridge = _split_at(b_car, plane)
    if not a_idx or not b_idx:
        return []
    # Build the two-module world without the bridge parts.
    eng.reset()
    world = []
    for i in a_idx:
        world.append(eng.add(a_car["names"][i], a_car["colors"][i], a_car["mats"][i]))
    for i in b_idx:
        world.append(eng.add(b_car["names"][i], b_car["colors"][i], b_car["mats"][i]))
    base = eng.check()
    if base.groups < 2 or base.overlaps > 0:
        return []

    # Hosts near the cut, both sides.
    host_rows = []
    for wi, (car, idxs) in enumerate(((a_car, a_idx), (b_car, b_idx))):
        for j, i in enumerate(idxs):
            b = car["bbox"][i]
            cz = 0.5 * (b[2] + b[5])
            host_rows.append((abs(cz - plane), wi, j))
    host_rows.sort()
    hosts = [world[wi] for _, wi, _ in host_rows[:max_hosts]]
    a_boxes = np.array([a_car["bbox"][i] for i in a_idx], dtype=np.float32)
    b_boxes = np.array([b_car["bbox"][i] for i in b_idx], dtype=np.float32)

    rows = []
    for stem in BRIDGE_PARTS:
        pid = part_to_id.get(stem)
        if pid is None:
            continue
        cand = eng.candidates(stem, hosts=np.array(hosts, dtype=np.int32), max_out=max_cand, filter_collisions=True)
        mats = cand.get("matrices")
        if mats is None or len(mats) == 0:
            continue
        bbs = cand["bboxes"]
        mates = cand["mates"]
        chosts = cand["hosts"]
        for k in range(len(mats)):
            mat = mats[k]
            bb = bbs[k]
            if bb[4] > 0.5:  # candidate below the ground plane
                continue
            wi = eng.add(stem, color, mat)
            chk = eng.check()
            bridged = int(chk.groups < base.groups and chk.overlaps == 0)
            eng.pop()
            cx, cy, cz = 0.5 * (bb[0] + bb[3]), 0.5 * (bb[1] + bb[4]), 0.5 * (bb[2] + bb[5])
            host_wi = int(chosts[k])
            host_side = 0 if any(host_wi == w for w in world[: len(a_idx)]) else 1
            rows.append([
                pid, int(color),
                (cx - 0.0) / 20.0, (cy - 0.0) / 20.0, (cz - plane) / 20.0,
                (bb[3] - bb[0]) / 20.0, (bb[4] - bb[1]) / 20.0, (bb[5] - bb[2]) / 20.0,
                float(mates[k]) / 8.0, float(host_side),
                _bbox_dist(bb, a_boxes) / 100.0, _bbox_dist(bb, b_boxes) / 100.0,
                float(base.groups) / 10.0,
                float(bridged),
            ])
    eng.reset()
    return rows


def build(out: Path, max_cars: int, planes: int, cross_pairs: int, mode: str) -> dict:
    vocab = json.loads(VOCAB_PATH.read_text())
    part_to_id = {p: i for i, p in enumerate(vocab["parts"])}
    eng = BrickGenNative(use_studio=True)
    files = sorted(CARS_DIR.glob("*.io"))[:max_cars]
    cars = []
    for f in files:
        car = _load_car(eng, f)
        if car is not None:
            cars.append(car)
    print(f"loaded {len(cars)} cars", flush=True)

    rows: list[list[float]] = []
    for ci, car in enumerate(cars):
        z0, z1 = float(car["bbox"][:, 2].min()), float(car["bbox"][:, 5].max())
        for k in range(1, planes + 1):
            plane = z0 + (z1 - z0) * k / (planes + 1)
            plane = round(plane / 20.0) * 20.0
            if mode in ("same", "both"):
                rows.extend(_mine_plane(eng, car, car, plane, part_to_id, car["body"]))
            if mode in ("cross", "both") and cross_pairs > 0:
                for p in range(cross_pairs):
                    other = cars[(ci + 1 + p * 7) % len(cars)]
                    rows.extend(_mine_plane(eng, car, other, plane, part_to_id, car["body"]))
        if (ci + 1) % 5 == 0:
            pos = sum(1 for r in rows if r[-1] > 0.5)
            print(f"  {ci + 1}/{len(cars)} cars | rows={len(rows)} positives={pos}", flush=True)

    if not rows:
        raise SystemExit("no seam rows mined")
    arr = np.array(rows, dtype=np.float32)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, X=arr[:, :-1], y=arr[:, -1])
    meta = {
        "rows": int(len(arr)),
        "positives": int((arr[:, -1] > 0.5).sum()),
        "features": [
            "part_id", "color", "cx", "cy", "cz_rel_plane", "sx", "sy", "sz",
            "mates", "host_side", "dist_a", "dist_b", "base_groups",
        ],
        "bridge_parts": BRIDGE_PARTS,
    }
    out.with_suffix(".json").write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta, indent=2))
    return meta


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--max-cars", type=int, default=30)
    ap.add_argument("--planes", type=int, default=3)
    ap.add_argument("--cross-pairs", type=int, default=2)
    ap.add_argument("--mode", choices=["same", "cross", "both"], default="both")
    a = ap.parse_args()
    build(a.out, a.max_cars, a.planes, a.cross_pairs, a.mode)


if __name__ == "__main__":
    main()
