#!/usr/bin/env python3
"""Merge the full BrickGen corpus with a car8-oversampled set.

The pretrained BrickGen prior was trained on ~59k models; the car domain has only
~300. This builds a combined corpus that keeps the broad prior while oversampling
the car8 models so the car domain actually gets gradient signal.

Same vocab/colour mapping as corpus_v3, so pretrained weights stay valid.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

DATA_ROOT = Path("/Users/mac/Projects/BrickMotion-Data")
BASE = DATA_ROOT / "brickgen" / "corpus_v3"
EXTRA = Path(__file__).resolve().parents[2] / ".cache" / "brickgen" / "car8_corpus"
OUT = Path(__file__).resolve().parents[2] / ".cache" / "brickgen" / "corpus_v5"

PART_FIELDS = ("part_id", "color_id", "parent", "xyz", "rot24", "rot6d", "bbox")


def _repeat(d: dict, n: int) -> dict:
    if n <= 1:
        return d
    out = {f: [] for f in PART_FIELDS}
    seq_ptr, source, is_whole, cap_ptr = [0], [], [], [0]
    clip_tokens, clip_lengths = [], []
    part_off = cap_off = 0
    for _ in range(n):
        for f in PART_FIELDS:
            out[f].append(d[f])
        seq_ptr.extend((d["seq_ptr"][1:] + part_off).tolist())
        source.append(d["source_id"])
        is_whole.append(d["is_whole"])
        cap_ptr.extend((d["cap_ptr"][1:] + cap_off).tolist())
        clip_tokens.append(d["clip_tokens"])
        clip_lengths.append(d["clip_lengths"])
        part_off += int(d["seq_ptr"][-1])
        cap_off += int(d["cap_ptr"][-1])
    merged = {f: np.concatenate(out[f]) for f in PART_FIELDS}
    merged.update(
        seq_ptr=np.array(seq_ptr, dtype=np.int64),
        source_id=np.concatenate(source),
        is_whole=np.concatenate(is_whole),
        cap_ptr=np.array(cap_ptr, dtype=np.int64),
        clip_tokens=np.concatenate(clip_tokens),
        clip_lengths=np.concatenate(clip_lengths),
    )
    return merged


def _merge(a: dict, b: dict) -> dict:
    merged = {}
    for f in PART_FIELDS + ("clip_tokens", "clip_lengths"):
        merged[f] = np.concatenate([a[f], b[f]])
    merged["seq_ptr"] = np.concatenate([a["seq_ptr"], b["seq_ptr"][1:] + int(a["seq_ptr"][-1])])
    merged["cap_ptr"] = np.concatenate([a["cap_ptr"], b["cap_ptr"][1:] + int(a["cap_ptr"][-1])])
    for f in ("source_id", "is_whole"):
        merged[f] = np.concatenate([a[f], b[f]])
    return merged


def _load(path: Path) -> dict:
    d = np.load(path)
    return {k: d[k] for k in d.files}


def build(out: Path, base: Path, extra: Path, car_repeat: int) -> dict:
    vb = json.loads((base / "vocab.json").read_text())
    ve = json.loads((extra / "vocab.json").read_text())
    if vb["parts"] != ve["parts"] or vb["colors"] != ve["colors"]:
        raise SystemExit("vocab mismatch between base and extra corpora")
    out.mkdir(parents=True, exist_ok=True)
    (out / "vocab.json").write_text(json.dumps(vb))

    btr, bva = _load(base / "train.npz"), _load(base / "val.npz")
    etr, eva = _load(extra / "train.npz"), _load(extra / "val.npz")
    etr = _repeat(etr, car_repeat)
    train = _merge(btr, etr)
    val = _merge(bva, eva)
    np.savez_compressed(out / "train.npz", **train)
    np.savez_compressed(out / "val.npz", **val)

    def stats(d, name):
        return {"split": name, "models": int(len(d["source_id"])), "placements": int(len(d["part_id"]))}

    summary = {"train": stats(train, "train"), "val": stats(val, "val"), "car_repeat": car_repeat}
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2), flush=True)
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--base", type=Path, default=BASE)
    ap.add_argument("--extra", type=Path, default=EXTRA)
    ap.add_argument("--car-repeat", type=int, default=24)
    a = ap.parse_args()
    build(a.out, a.base, a.extra, a.car_repeat)


if __name__ == "__main__":
    main()
