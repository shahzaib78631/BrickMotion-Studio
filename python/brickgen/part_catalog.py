"""Index LDraw mesh bounds and native attachment coverage for shape search."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import numpy as np

from .native import BrickGenNative, ROOT

DEFAULT_CATALOG = ROOT / ".cache/brickgen/part-catalog.npz"
LIBRARY = ROOT / "public/ldraw"


def build_catalog(output: Path) -> dict:
    output.parent.mkdir(parents=True, exist_ok=True)
    files = sorted((LIBRARY / "parts").glob("*.dat"))
    names, bounds, ports, variants = [], [], [], []
    engine = BrickGenNative(use_studio=False)
    try:
        for i, path in enumerate(files, 1):
            box, has_mesh, count = engine.part_info(path.stem.lower())
            if has_mesh:
                with path.open(encoding="utf-8-sig", errors="replace") as stream:
                    title = stream.readline().casefold()
                names.append(path.stem.lower())
                bounds.append(box)
                ports.append(count)
                variants.append(title.startswith(("0 =", "0 ~", "0 _")) or bool(
                    re.search(r"\b(pattern|sticker|print|printed)\b", title)))
            if i % 5000 == 0:
                print(f"Indexed {i} of {len(files)} library entries", flush=True)
    finally:
        engine.close()
    if not names:
        raise ValueError(f"No geometry found in {LIBRARY / 'parts'}")
    with NamedTemporaryFile(dir=output.parent, prefix=f".{output.name}.", delete=False) as temp:
        transient = Path(temp.name)
        try:
            np.savez_compressed(temp, names=names, bounds=bounds, connectors=ports, variants=variants)
            temp.close()
            transient.replace(output)
        finally:
            transient.unlink(missing_ok=True)
    return {"library_entries": len(files), "mesh_entries": len(names),
            "with_native_connectors": sum(n > 0 for n in ports),
            "default_search_pool": sum(n > 0 and not variant for n, variant in zip(ports, variants)),
            "catalog": str(output)}


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=DEFAULT_CATALOG)
    args = cli.parse_args()
    print(json.dumps(build_catalog(args.out), indent=2))


if __name__ == "__main__":
    main()
