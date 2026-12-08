#!/usr/bin/env python3
"""Build a car8-domain BrickGen corpus from the BrickMotion-Data MOC/cars8 folder.

Uses the existing corpus_v3 vocab (so the pretrained BrickGen part/colour classes stay
valid), extracts whole cars through `libbmcore`, maps the handful of out-of-vocab parts
to base molds / close aliases, and writes train/val splits in the canonical BrickGen
format. All Lexus LS400 variants are held out for reference-rebuild evaluation.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from .clip_encoder import ClipBpeTokenizer, find_clip_snapshot
from .corpus import (
    BrickGenNative,
    _extract_native_records,
    _pack_split,
    base_mold_fallback,
    clean_filename_title,
    load_color_names,
    load_part_catalog,
)

DATA_ROOT = Path("/Users/mac/Projects/BrickMotion-Data")
CARS8_DIR = DATA_ROOT / "MOC" / "cars8"
BASE_VOCAB = DATA_ROOT / "brickgen" / "corpus_v3" / "vocab.json"
DEFAULT_OUT = Path(__file__).resolve().parents[2] / ".cache" / "brickgen" / "car8_corpus"

# Small, visually-safe aliases for common car parts missing from the 5,536-part vocab.
ALIASES: dict[str, str] = {
    "3829b": "3829c01",   # steering wheel hub variant -> assembled steering wheel
    "2362": "2362b",      # panel variant
    "30367": "30367b",    # dome variant
    "29117a": "29117",    # windscreen frame variant
    "29117b": "29117",
    "29119": "29119",
    "29120": "29120",
    "65635": "65634",     # windscreen variant
    "41769b": "41769",    # wedge plate variant
    "41770b": "41770",
    "18979a": "18979",
    "62821b": "62821",
    "2436c": "2436",
}
GENERIC_PART = "3024"  # 1x1 plate fallback for a few unmapped parts


def _record_whole_cars(records: list[dict], max_parts: int) -> list[dict]:
    out = []
    for r in records:
        if not r.get("is_whole", True):
            continue
        if len(r["parents"]) >= max_parts:  # truncated structural slice, not the whole car
            continue
        out.append(r)
    return out


def _map_stems(rec: dict, allowed: set[str], max_fallback_frac: float) -> tuple[list[str] | None, int]:
    mapped: list[str] = []
    fallback = 0
    for stem in rec["stems"]:
        part = stem if stem in allowed else base_mold_fallback(stem, allowed)
        if part is None:
            part = ALIASES.get(stem)
        if part is None or part not in allowed:
            part = GENERIC_PART
            fallback += 1
        mapped.append(part)
    if fallback > max(4, int(len(mapped) * max_fallback_frac)):
        return None, fallback
    return mapped, fallback


def build(
    out_dir: Path = DEFAULT_OUT,
    cars_dir: Path = CARS8_DIR,
    base_vocab: Path = BASE_VOCAB,
    max_parts: int = 384,
    min_parts: int = 30,
    max_fallback_frac: float = 0.06,
) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    vocab = json.loads(Path(base_vocab).read_text())
    allowed = set(vocab["parts"])
    part_to_id = {p: i for i, p in enumerate(vocab["parts"])}
    # BrickGen colour tokens are 1-based (0 = PAD), matching `color_to_id` in corpus.py.
    color_to_id = {int(c): i + 1 for i, c in enumerate(vocab["colors"])}

    print(f"Car8 corpus: {cars_dir} -> {out_dir} (vocab {len(vocab['parts'])} parts)", flush=True)
    files = []
    for f in sorted(Path(cars_dir).rglob("*")):
        if f.is_file() and f.suffix.lower() in (".io", ".mpd", ".ldr"):
            title = clean_filename_title(f.stem)
            files.append((
                f,
                title,
                [
                    f"This is a custom LEGO MOC build of {title}",
                    f"A detailed custom LEGO 8-wide car MOC of {title}",
                ],
            ))
    print(f"Found {len(files)} car8 MOC files", flush=True)

    eng = BrickGenNative(use_studio=True)
    tokenizer = ClipBpeTokenizer(find_clip_snapshot())
    cat_map, pf_map = load_part_catalog()
    color_names = load_color_names()

    records = _extract_native_records(
        eng, files, "moc", max_parts, min_parts, color_names, cat_map, pf_map
    )
    whole = _record_whole_cars(records, max_parts)
    print(f"Extracted {len(records)} records -> {len(whole)} whole-car records", flush=True)

    kept: list[dict] = []
    skipped_oov = 0
    fallback_total = 0
    for rec in whole:
        mapped, fallback = _map_stems(rec, allowed, max_fallback_frac)
        if mapped is None:
            skipped_oov += 1
            continue
        rec["stems"] = mapped
        fallback_total += fallback
        kept.append(rec)

    def is_lexus(r: dict) -> bool:
        n = r["name"].lower()
        return "lexus" in n or "ls400" in n

    val_idx = {i for i, r in enumerate(kept) if is_lexus(r) or i % 10 == 0}
    val = [r for i, r in enumerate(kept) if i in val_idx]
    train = [r for i, r in enumerate(kept) if i not in val_idx]
    print(
        f"Kept {len(kept)} cars (skipped {skipped_oov} too-OOV, generic fallbacks {fallback_total}) | "
        f"train={len(train)} val={len(val)}",
        flush=True,
    )

    vocab_out = out_dir / "vocab.json"
    vocab_out.write_text(json.dumps(vocab))
    train_stats = _pack_split(
        train, part_to_id, color_to_id, allowed, tokenizer, min_parts,
        out_dir / "train.npz", out_dir / "meta_train.json",
    )
    val_stats = _pack_split(
        val, part_to_id, color_to_id, allowed, tokenizer, min_parts,
        out_dir / "val.npz", out_dir / "meta_val.json",
    )
    summary = {
        "cars_dir": str(cars_dir),
        "vocab": str(vocab_out),
        "train": train_stats,
        "val": val_stats,
        "skipped_oov": skipped_oov,
        "generic_fallbacks": fallback_total,
        "held_out": [r["name"] for r in val if is_lexus(r)],
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2)[:2000], flush=True)
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--cars", type=Path, default=CARS8_DIR)
    ap.add_argument("--vocab", type=Path, default=BASE_VOCAB)
    ap.add_argument("--max-parts", type=int, default=384)
    ap.add_argument("--min-parts", type=int, default=30)
    ap.add_argument("--max-fallback-frac", type=float, default=0.06)
    a = ap.parse_args()
    build(a.out, a.cars, a.vocab, a.max_parts, a.min_parts, a.max_fallback_frac)


if __name__ == "__main__":
    main()
