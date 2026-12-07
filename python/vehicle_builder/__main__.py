"""Build a vehicle from a JSON brief using the BrickMotion native kernels."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from forge.brick_sdk import DEFAULT_BM_BIN, DEFAULT_LDRAW_DIR
from vehicle_builder.builder import build_vehicle
from vehicle_builder.spec import Brief


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("brief", type=Path, help="versioned vehicle brief in JSON")
    parser.add_argument("--out", type=Path, required=True, help="new output directory")
    parser.add_argument("--bm", type=Path, default=DEFAULT_BM_BIN)
    parser.add_argument("--ldraw", type=Path, default=DEFAULT_LDRAW_DIR)
    args = parser.parse_args()
    try:
        brief = Brief.read(args.brief)
        report = build_vehicle(brief, args.out.resolve(), args.bm.resolve(), args.ldraw.resolve())
    except (ValueError, OSError) as exc:
        print(f"vehicle-builder: {exc}", file=sys.stderr)
        return 2
    if report["accepted"]:
        cert = report["certificate"]
        print(f"{brief.name}: {report['parts']} parts, {cert['certified']}/{cert['moves']} moves certified")
        print(args.out / "vehicle.mpd")
        return 0
    print(f"vehicle-builder: {report['reason']}. Details in {args.out / 'report.json'}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
