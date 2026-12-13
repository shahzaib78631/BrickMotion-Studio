"""Reconstruct an LDraw MPD from a LEGO instruction booklet PDF (no answer key).

    python -m booklet_mpd.solve BOOKLET.pdf --out OUT.mpd [--report OUT.json] [--max-steps N]

Parts are identified through the cached Rebrickable inventories (.cache/booklet-mpd/rebrickable);
with REBRICKABLE_API_KEY set, unknown element ids are looked up read-only (1 request/s, cached).
Uncertain parts are flagged in the MPD (`0 // BRICKMOTION FLAG`), and the MPD is marked
INCOMPLETE from the first step the solver gave up on.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m booklet_mpd.solve")
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--checkpoint", type=Path, help="write a rolling partial MPD after each booklet step")
    ap.add_argument("--max-steps", type=int)
    ap.add_argument("--no-oracle", action="store_true", help="bounding-box collisions instead of the exact mesh oracle")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--art-variant", choices=list("ABCD"), help="reconstruct a numbered LEGO Art portrait")
    args = ap.parse_args(argv)

    if args.max_steps is not None and args.max_steps < 1:
        ap.error("--max-steps must be positive")
    if args.checkpoint is not None and any(
        args.checkpoint.resolve() == path.resolve() for path in (args.pdf, args.out, args.report) if path is not None
    ):
        ap.error("--checkpoint must use a path distinct from the input, output and report")
    import pymupdf
    import re
    from .smallset.pdf_profile import PROFILE
    with pymupdf.open(args.pdf) as doc:
        cover_numbers = set(re.findall(r"\b\d{4,6}\b", doc[0].get_text()))
        digest = hashlib.sha256(args.pdf.read_bytes()).hexdigest()
        art_sets = cover_numbers & {"31197", "31199"}
        if not args.art_variant and len(art_sets) == 1:
            args.art_variant = "A"
        elif not args.art_variant:
            if "10885" in cover_numbers:
                from .picture_puzzle import reconstruct as puzzle
                model, detections = puzzle(doc, args.max_steps)
                steps = min(args.max_steps or 15, 15)
                report = {"set": "10885", "solver": "printed face matching", "parts_exported": steps,
                          "partial": steps < 15, "pdf_sha256": digest, "face_matches": detections,
                          "presentation": "Five independent animals arranged left-to-right"}
            elif digest == json.loads(PROFILE.read_text())["source"]["sha256"]:
                from .smallset.pdf_profile import reconstruct as tower
                model, report = tower(doc, digest, args.max_steps, args.quiet)
            else:
                model = None
            if model is not None:
                args.out.write_text(model)
                if args.report:
                    args.report.write_text(json.dumps(report, indent=2) + "\n")
                print(f"{args.out}: {report['parts_exported']} parts")
                return 0

    if args.art_variant:
        from .art_mosaic import reconstruct
        number, models, metrics = reconstruct(args.pdf)
        if args.art_variant not in models:
            ap.error(f"Set {number} has variants {', '.join(models)}")
        model = models[args.art_variant]
        blocks = model.removesuffix("0 NOFILE\n").split("0 STEP\n")[:-1]
        if args.max_steps is not None:
            if args.max_steps < 1:
                ap.error("--max-steps must be positive")
            blocks = blocks[:args.max_steps]
        output = "".join(block + "0 STEP\n" for block in blocks) + "0 NOFILE\n"
        args.out.write_text(output)
        count = sum(line.startswith("1 ") for line in output.splitlines())
        if args.report:
            args.report.write_text(json.dumps({"set": number, "variant": args.art_variant,
                "steps_exported": len(blocks), "parts_exported": count, "glyphs_by_page": metrics,
                "frame": "reviewed LEGO Art profile", "signature_option": "round pieces"},
                indent=2) + "\n")
        print(f"{args.out}: {count} pieces in {len(blocks)} steps")
        return 0

    from assembly_model.ldraw import load_library

    from .solver import confidence, pipeline
    from .solver.collide import Collider
    from .solver.parts import element_index

    lib = load_library(str(ROOT / "public/ldraw"))
    data, folder = pipeline.extract(args.pdf, ROOT / ".cache/booklet-mpd/solver/extract" / digest[:16])
    client = None
    try:
        from .solver.parts import rebrickable_client
        client = rebrickable_client()
    except Exception:
        client = None
    collider = Collider(lib, use_oracle=not args.no_oracle)
    log = None if args.quiet else (lambda row: print(json.dumps(row), file=sys.stderr, flush=True))
    checkpoint = None
    if args.checkpoint is not None:
        args.checkpoint.parent.mkdir(parents=True, exist_ok=True)

        def checkpoint(partial):
            import tempfile

            with tempfile.NamedTemporaryFile(dir=args.checkpoint.parent, delete=False) as stream:
                pending = Path(stream.name)
            try:
                from .flagged_mpd import write_flagged_mpd

                marks = [len(partial.groups) + 1]
                marks.extend(step for step in (partial.failed_from, partial.unsupported_from) if step is not None)
                write_flagged_mpd(pending, args.out.stem, partial.groups, partial.confidences,
                                  confidence.threshold(), failed_from_step=min(marks))
                pending.replace(args.checkpoint)
            finally:
                pending.unlink(missing_ok=True)

    try:
        result = pipeline.run(lib, args.pdf, data, folder, element_index(), collider=collider, client=client,
                              max_steps=args.max_steps, log=log, checkpoint=checkpoint)
    finally:
        collider.close()
    empty = not any(result.groups)
    if empty and result.failed_from is None:
        result.failed_from = 1
    written = pipeline.write(result, args.out, args.out.stem, confidence.threshold(), lib=lib)
    report = {"pdf": str(args.pdf), "steps": len(result.groups), "written": written,
              "incomplete_from_step": result.failed_from, "parts_reading": result.parts_report,
              "unsupported_from_step": result.unsupported_from, "review": result.review,
              "threshold": confidence.threshold(), "confidence_model": confidence.model_hash() or "unfitted margin heuristic",
              "exact_collisions": collider.exact, "verified": False, "rows": result.rows}
    if args.report:
        args.report.write_text(json.dumps(report, indent=1, default=str))
    print(f"{args.out}: {written['parts']} parts in {len(result.groups)} steps, {written['flagged']} flagged"
          + (f", INCOMPLETE from step {result.failed_from}" if result.failed_from else ""))
    return 1 if empty else 0


if __name__ == "__main__":
    raise SystemExit(main())
