"""Convert the local BrickNet and BrickHeadz placements into world-model shards.

The packed BrickGen v3 data is a fast bootstrap source. OMR and personal CAD MOCs
already covered by the native atlas are excluded to avoid training on its
evaluation groups twice. The original BrickNet part inventory supplies a
colour-blind split key and permits detecting truncated records.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from hashlib import blake2b
import json
from pathlib import Path
import re
import sqlite3

import numpy as np

from brickgen.geometry import rot6d_to_rotmat
from brickgen.native import ROOT

DATA = ROOT.parent / "BrickMotion-Data"
OUT = ROOT / ".cache/brickstudio-ai/world"
ATLAS = ROOT / ".cache/brickgen/technique-atlas.sqlite"
NET_NAME = re.compile(r"^bricknet:(sft|val)_(\d+)$")
SET_NUMBER = re.compile(r"^(\d{5})(?:-\d+)?(?:\b|(?=[ _]))")


def _fingerprint(parts: np.ndarray) -> str:
    return blake2b(np.sort(parts.astype("<i4")).tobytes(), digest_size=12).hexdigest()


def _split(group: str) -> str:
    bucket = int(blake2b(group.encode(), digest_size=2).hexdigest(), 16) % 20
    return "validation" if bucket < 2 else "train"


def _atlas_sets(atlas: Path | None) -> set[str]:
    if atlas is None or not atlas.is_file():
        return set()
    with closing(sqlite3.connect(atlas.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return {
            match[1]
            for (name,) in db.execute("SELECT name FROM model_catalog WHERE source = 'omr'")
            if (match := SET_NUMBER.match(Path(name).parent.name))
        }


def _raw_inventories(data: Path) -> tuple[dict[str, tuple[np.ndarray, np.ndarray]], set[str]]:
    loaded = {}
    for split in ("sft", "val"):
        path = data / f"{split}.npz"
        if path.is_file():
            with np.load(path, allow_pickle=False) as incoming:
                loaded[split] = incoming["node_ptr"], incoming["part_ids"]
    if "val" not in loaded:
        return loaded, set()
    ptr, part = loaded["val"]
    heldout = {_fingerprint(part[lo:hi]) for lo, hi in zip(ptr, ptr[1:])}
    return loaded, heldout


def build_v3(corpus: Path, bricknet: Path, prefix: Path, atlas: Path | None = ATLAS) -> dict:
    vocab = json.loads((corpus / "vocab.json").read_text())
    sources = {index: source for source, index in vocab["sources"].items()}
    colours = np.asarray([16, *vocab["colors"]], dtype=np.int32)
    native_sets = _atlas_sets(atlas)
    inventories, test_groups = _raw_inventories(bricknet)
    records = []
    ptr = [0]
    arrays: dict[str, list[np.ndarray]] = {key: [] for key in ("part", "color", "xyz", "rot", "parent", "rotation")}
    dropped = Counter()

    for previous in ("val", "train"):
        rows = json.loads((corpus / f"meta_{previous}.json").read_text())
        with np.load(corpus / f"{previous}.npz", allow_pickle=False) as incoming:
            count = incoming["seq_ptr"]
            kept_fields = {
                key: incoming[key] for key in ("part_id", "color_id", "xyz", "rot24", "rot6d", "parent")
            }
        if len(rows) + 1 != len(count):
            raise ValueError(f"Packed V3 metadata mismatch for {previous}")
        keep = np.zeros(int(count[-1]), dtype=bool)

        for row, lo, hi in zip(rows, count, count[1:]):
            source = sources[row["source"]]
            if source not in ("bricknet", "brickheadz"):
                continue
            name = row["name"]
            parts = kept_fields["part_id"][lo:hi]
            complete = bool(row["is_whole"] and hi - lo < vocab["max_parts"])
            if source == "bricknet":
                match = NET_NAME.fullmatch(name)
                if match is None:
                    raise ValueError(f"Unrecognized BrickNet model identifier {name!r}")
                partition, index = match[1], int(match[2])
                if partition in inventories:
                    original_ptr, original_parts = inventories[partition]
                    begin, end = original_ptr[index:index + 2]
                    fingerprint = _fingerprint(original_parts[begin:end])
                    complete = int(hi - lo) == int(end - begin)
                else:
                    fingerprint = _fingerprint(parts)
                    complete = False
                if partition == "sft" and fingerprint in test_groups:
                    dropped["official_test_inventory_overlap"] += 1
                    continue
                group = f"bricknet-inventory:{fingerprint}"
                split = "test" if partition == "val" else _split(group)
            else:
                title = name.removeprefix("brickheadz:").split("/", 1)[0]
                match = SET_NUMBER.match(title)
                if match and match[1] in native_sets:
                    dropped["atlas_set_overlap"] += 1
                    continue
                family = match[1] if match else re.sub(r"[^a-z0-9]", "", title.casefold())
                group = f"brickheadz:{family}"
                split = _split(group)

            records.append({
                "name": name,
                "group": group,
                "source": source,
                "split": split,
                "caption": row["caption"],
                "complete": complete,
            })
            ptr.append(ptr[-1] + int(hi - lo))
            keep[lo:hi] = True

        arrays["part"].append(kept_fields["part_id"][keep].astype(np.int32))
        arrays["color"].append(colours[kept_fields["color_id"][keep]])
        arrays["parent"].append(kept_fields["parent"][keep].astype(np.int32))
        xyz = kept_fields["xyz"][keep].astype(np.float32)
        xyz[:, 1] *= -1
        arrays["xyz"].append(xyz)
        arrays["rot"].append(kept_fields["rot24"][keep].astype(np.uint8))
        arrays["rotation"].append(rot6d_to_rotmat(kept_fields["rot6d"][keep]).astype(np.float32))

    prefix.parent.mkdir(parents=True, exist_ok=True)
    np.savez(prefix.with_suffix(".npz"), ptr=np.asarray(ptr, dtype=np.int64),
             **{key: np.concatenate(rows) for key, rows in arrays.items()})
    prefix.with_suffix(".json").write_text(json.dumps({"parts": vocab["parts"], "records": records}))
    return {
        "records": dict(Counter(row["source"] for row in records)),
        "splits": dict(Counter(row["split"] for row in records)),
        "complete_records": sum(row["complete"] for row in records),
        "placements": ptr[-1],
        "dropped": dict(dropped),
        "output": str(prefix),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--atlas", type=Path, default=ATLAS)
    parser.add_argument("--out", type=Path, default=OUT / "bricknet")
    args = parser.parse_args()
    result = build_v3(args.data / "brickgen/corpus_v3", args.data / "bricknet", args.out, args.atlas)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
