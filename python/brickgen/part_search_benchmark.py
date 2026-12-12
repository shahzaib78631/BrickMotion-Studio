"""Evaluate a part search on masked features of a held-out Studio/LDraw model."""

from __future__ import annotations

import argparse
from contextlib import closing, nullcontext
import json
from pathlib import Path
from time import monotonic

import numpy as np

from .part_search import (
    DEFAULT_CATALOG, DEFAULT_DB, LIBRARY, BrickGenNative, LDrawLibrary, UsageModel,
    catalogue_candidates, mesh, part_id, search, target_from_mesh, target_sizes,
)


def line(piece: dict) -> str:
    mat = np.asarray(piece["matrix"]).reshape(4, 4)
    numbers = np.r_[mat[:3, 3], mat[:3, :3].ravel()]
    name = part_id(piece["part"]) + ".dat"
    return f"1 {piece['color']} " + " ".join(f"{value:.9g}" for value in numbers) + f" {name}"


def benchmark(model: Path, indices: list[int], output: Path, catalog: Path, db: Path, part_budget: int,
              use_knowledge: bool = True) -> dict:
    library = LDrawLibrary(str(LIBRARY))
    knowledge = closing(UsageModel(db, "cars")) if use_knowledge else nullcontext(None)
    with closing(BrickGenNative(use_studio=False)) as engine, knowledge as usage:
        target = engine.load_model(model, check_overlaps=True)
        if not target.get("ok"):
            raise ValueError(target.get("error", "cannot import benchmark model"))
        pieces = target["pieces"]
        if not indices or len(set(indices)) != len(indices) or any(i < 0 or i >= len(pieces) for i in indices):
            raise ValueError("Provide distinct, in-range native piece indices")
        removed = set(indices)
        context = [piece for i, piece in enumerate(pieces) if i not in removed]
        native_index = {original: current for current, original in enumerate(i for i in range(len(pieces))
                                                                           if i not in removed)}
        report = {"reference": model.name, "reference_pieces": len(pieces), "reference_overlaps": target["overlaps"],
                  "reference_groups": target["groups"], "masked_pieces": len(indices),
                  "learned_shortlist": use_knowledge, "cases": []}
        for index in indices:
            started = monotonic()
            piece = pieces[index]
            truth = part_id(piece["part"])
            pose = np.asarray(piece["matrix"]).reshape(4, 4)
            geometry = mesh(library, truth) @ pose[:3, :3].T + pose[:3, 3]
            targets = [target_from_mesh(geometry, name) for name in ("left", "front", "top")]
            # Simulates known local anchors. The held-out ID, pose and colour are absent from the search input.
            neighbors = {b if a == index else a for a, b, *_ in target["edges"] if index in (a, b)}
            hosts = sorted(native_index[i] for i in neighbors & native_index.keys())
            parts = catalogue_candidates(catalog, target_sizes(targets), part_budget,
                                         [part_id(context[i]["part"]) for i in hosts], usage)
            candidates = search(engine, library, context, hosts, targets, parts, usage) if hosts else []
            unique = list(dict.fromkeys(c["part"] for c in candidates))
            rank = unique.index(truth) + 1 if truth in unique else None
            best_geometry = min(candidates, key=lambda option: (-option["geometry_score"], option["part"]),
                                default=None)
            result = {"reference_index": index, "reference_part": truth, "parts_considered": len(parts),
                      "reference_in_catalog_shortlist": truth in parts, "hosts_supplied": len(hosts),
                      "candidate_poses": len(candidates), "exact_part_rank": rank,
                      "shape_only_top": best_geometry["part"] if best_geometry else None,
                      "best": candidates[0] if candidates else None, "seconds": round(monotonic() - started, 2)}
            report["cases"].append(result)
            if candidates:
                # Use the reference colour for the preview. The experiment measures shape and attachment.
                context.append({**candidates[0], "color": piece["color"]})
                native_index[index] = len(context) - 1
        output.mkdir(parents=True, exist_ok=True)
        preview = output / "reconstruction.ldr"
        preview.write_text("0 Local feature reconstruction\n" + "\n".join(map(line, context)) + "\n")
        reloaded = engine.load_model(preview, check_overlaps=True)
        report["reconstruction"] = {k: reloaded[k] for k in ("n_pieces", "overlaps", "groups") if k in reloaded}
        report["top_1_exact"] = sum(c["exact_part_rank"] == 1 for c in report["cases"])
        report["top_5_exact"] = sum(c["exact_part_rank"] is not None and c["exact_part_rank"] <= 5
                                    for c in report["cases"])
        report["same_pool_geometry_top_1_exact"] = sum(c["shape_only_top"] == c["reference_part"]
                                                      for c in report["cases"])
        (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
        return report


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path)
    cli.add_argument("--mask", nargs="+", type=int, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    cli.add_argument("--knowledge", type=Path, default=DEFAULT_DB)
    cli.add_argument("--geometry-only", action="store_true")
    cli.add_argument("--parts", type=int, default=700)
    args = cli.parse_args()
    if args.parts < 1:
        cli.error("--parts must be positive")
    print(json.dumps(benchmark(args.model, args.mask, args.out, args.catalog, args.knowledge, args.parts,
                               use_knowledge=not args.geometry_only), indent=2))


if __name__ == "__main__":
    main()
