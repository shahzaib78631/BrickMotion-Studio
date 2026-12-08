#!/usr/bin/env python3
"""Build a broad BrickGen corpus from the whole BrickMotion-Data MOC tree.

Priorities 1-3 (part-size prior, volume-weighted loss, reference length) need more
data than the 167-car car8 set, so this ingests everything with a real brick
structure: the entire `MOC/` tree plus certified BrickMotion-generated builds.

Keeps the corpus_v3 vocab so pretrained BrickGen weights remain valid.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .car8_corpus import ALIASES, GENERIC_PART, _map_stems, _record_whole_cars
from .clip_encoder import ClipBpeTokenizer, find_clip_snapshot
from .corpus import (
    BrickGenNative,
    _extract_native_records,
    _pack_split,
    clean_filename_title,
    load_color_names,
    load_part_catalog,
)

DATA_ROOT = Path("/Users/mac/Projects/BrickMotion-Data")
REPO_ROOT = Path(__file__).resolve().parents[2]
BASE_VOCAB = DATA_ROOT / "brickgen" / "corpus_v3" / "vocab.json"
DEFAULT_OUT = REPO_ROOT / ".cache" / "brickgen" / "car8_corpus_v2"

# Sources, in descending trust: hand-built MOCs, then certified synthetic builds.
MOC_DIRS = [DATA_ROOT / "MOC"]
SYNTH_DIRS = [
    DATA_ROOT / "brickgen" / "bricklayer_showcase",
    REPO_ROOT / ".cache" / "brickgen" / "bricklayer_showcase",
    REPO_ROOT / ".cache" / "vehicles",
]
EXTS = (".io", ".mpd", ".ldr")


def _gather(paths: list[Path], source_tag: str) -> list[tuple[Path, str, list[str]]]:
    out: list[tuple[Path, str, list[str]]] = []
    seen: set[str] = set()
    for root in paths:
        if not root.exists():
            continue
        for f in sorted(root.rglob("*")):
            if not f.is_file() or f.suffix.lower() not in EXTS:
                continue
            if f.name.startswith(".") or f.stat().st_size < 512:
                continue
            key = f.name.lower()
            if key in seen:
                continue
            seen.add(key)
            title = clean_filename_title(f.stem)
            caps = [
                f"This is a custom LEGO MOC build of {title}",
                f"A detailed custom LEGO {title} model, {source_tag}",
                f"A brick-built LEGO {title} MOC with realistic proportions and surface detail",
            ]
            out.append((f, title, caps))
    return out


def build(
    out_dir: Path = DEFAULT_OUT,
    base_vocab: Path = BASE_VOCAB,
    max_parts: int = 1200,
    min_parts: int = 30,
    max_fallback_frac: float = 0.06,
    val_frac: float = 0.08,
    train_max_bricks: int = 512,
) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    vocab = json.loads(Path(base_vocab).read_text())
    allowed = set(vocab["parts"])
    part_to_id = {p: i for i, p in enumerate(vocab["parts"])}
    color_to_id = {int(c): i + 1 for i, c in enumerate(vocab["colors"])}

    files = _gather(MOC_DIRS, "hand-built") + _gather(SYNTH_DIRS, "verified BrickMotion build")
    print(f"Broad corpus: {len(files)} model files", flush=True)

    eng = BrickGenNative(use_studio=True)
    tokenizer = ClipBpeTokenizer(find_clip_snapshot())
    cat_map, pf_map = load_part_catalog()
    color_names = load_color_names()

    records = _extract_native_records(
        eng, files, "moc", max_parts, min_parts, color_names, cat_map, pf_map
    )
    whole = _record_whole_cars(records, max_parts)
    print(f"Extracted {len(records)} records -> {len(whole)} whole models", flush=True)

    kept: list[dict] = []
    skipped = 0
    fallback_total = 0
    for rec in whole:
        mapped, fallback = _map_stems(rec, allowed, max_fallback_frac)
        if mapped is None:
            skipped += 1
            continue
        # Very large MOCs are kept: take a connected base slice the model can learn from.
        if len(mapped) > train_max_bricks:
            mapped = mapped[:train_max_bricks]
            rec["parents"] = rec["parents"][:train_max_bricks]
            for key in ("xyz", "rot24", "rot6d", "bbox"):
                rec[key] = rec[key][:train_max_bricks]
            rec["parents"][0] = -1
        rec["stems"] = mapped
        fallback_total += fallback
        kept.append(rec)

    # Deterministic hash split keeps the LS400 variants out of training.
    def held_out(r: dict) -> bool:
        n = r["name"].lower()
        return "lexus" in n or "ls400" in n

    def is_val(r: dict, i: int) -> bool:
        return held_out(r) or (hash(r["name"]) % 1000) < int(val_frac * 1000)

    val = [r for i, r in enumerate(kept) if is_val(r, i)]
    train = [r for i, r in enumerate(kept) if not is_val(r, i)]
    print(
        f"Kept {len(kept)} models (skipped {skipped} too-OOV, generic fallbacks {fallback_total}) | "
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
        "files": len(files),
        "train": train_stats,
        "val": val_stats,
        "skipped_oov": skipped,
        "generic_fallbacks": fallback_total,
        "held_out": [r["name"] for r in val if held_out(r)],
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2)[:1500], flush=True)
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--vocab", type=Path, default=BASE_VOCAB)
    ap.add_argument("--max-parts", type=int, default=1200)
    ap.add_argument("--min-parts", type=int, default=30)
    ap.add_argument("--max-fallback-frac", type=float, default=0.06)
    ap.add_argument("--val-frac", type=float, default=0.08)
    ap.add_argument("--train-max-bricks", type=int, default=512)
    a = ap.parse_args()
    build(a.out, a.vocab, a.max_parts, a.min_parts, a.max_fallback_frac, a.val_frac, a.train_max_bricks)


if __name__ == "__main__":
    main()
