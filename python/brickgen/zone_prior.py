#!/usr/bin/env python3
"""Learn a semantic-zone -> part-token prior from human car MOCs.

Instead of one global part distribution, count which parts human builders actually use
in each zone (nose, hood, greenhouse, flank, rear deck, underbody). The generator can
then bias part sampling toward the sculpted vocabulary each zone really needs.

Output: `.cache/brickgen/zone_part_prior.json`

    {"zones": {"hood": {"2431": 0.08, ...}, ...}, "totals": {...}}
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from .corpus import strip_stem
from .native import BrickGenNative
from moc_architect.human_study import _classify_piece_zone
from moc_architect.motifs import detect_model_canonical_axes

DATA_ROOT = Path("/Users/mac/Projects/BrickMotion-Data")
CARS8 = DATA_ROOT / "MOC" / "cars8"
DEFAULT_OUT = Path(__file__).resolve().parents[2] / ".cache" / "brickgen" / "zone_part_prior.json"

ZONES = (
    "front_nose", "hood", "greenhouse_roof", "side_flanks",
    "rear_deck", "taillights_rear", "diffuser_exhaust", "wing_spoiler", "headlights",
)


def build(out: Path = DEFAULT_OUT, cars_dir: Path = CARS8, min_count: int = 2) -> dict:
    eng = BrickGenNative(use_studio=True)
    counts: dict[str, Counter] = defaultdict(Counter)
    totals = Counter()
    files = sorted(Path(cars_dir).glob("*.io"))
    print(f"Learning zone priors from {len(files)} car MOCs", flush=True)

    for fi, path in enumerate(files):
        data = eng.load_model(path, check_overlaps=False, check_stability=False)
        if not data.get("ok") or not data.get("pieces"):
            continue
        pieces = data["pieces"]
        names = [strip_stem(p["part"]) for p in pieces]
        colors = [int(p["color"]) for p in pieces]
        mats = np.array([p["matrix"] for p in pieces], dtype=np.float64).reshape(-1, 4, 4)
        centers = mats[:, :3, 3]
        lo, hi = centers.min(0), centers.max(0)
        span = np.maximum(hi - lo, 1.0)
        long_axis, front_sign = detect_model_canonical_axes(names, colors, mats)
        lat_axis = 2 if long_axis == 0 else 0
        for i in range(len(pieces)):
            raw = (centers[i, long_axis] - lo[long_axis]) / span[long_axis]
            rel_fr = raw if front_sign < 0 else 1.0 - raw
            rel_lat = (centers[i, lat_axis] - lo[lat_axis]) / span[lat_axis]
            rel_y = (centers[i, 1] - lo[1]) / span[1]
            zone = _classify_piece_zone(names[i], colors[i], float(rel_fr), float(rel_lat), float(rel_y))
            counts[zone][names[i]] += 1
            totals[zone] += 1
        if (fi + 1) % 80 == 0:
            print(f"  {fi + 1}/{len(files)}", flush=True)

    doc = {"zones": {}, "totals": dict(totals)}
    for zone in ZONES:
        c = counts.get(zone)
        if not c:
            continue
        kept = {p: n for p, n in c.items() if n >= min_count}
        total = sum(kept.values())
        if total == 0:
            continue
        doc["zones"][zone] = {p: round(n / total, 6) for p, n in sorted(kept.items(), key=lambda kv: -kv[1])}
        doc["zones"][zone]["__total__"] = total

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1))
    for zone, parts in doc["zones"].items():
        top = [(p, round(v, 3)) for p, v in parts.items() if p != "__total__"][:8]
        print(f"{zone:18s} n={parts.get('__total__', 0):6d}  top={top}")
    print(f"wrote {out}")
    return doc


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--cars", type=Path, default=CARS8)
    ap.add_argument("--min-count", type=int, default=2)
    a = ap.parse_args()
    build(a.out, a.cars, a.min_count)


if __name__ == "__main__":
    main()
