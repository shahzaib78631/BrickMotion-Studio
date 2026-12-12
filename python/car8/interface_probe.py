"""Bounded, stock-compatible GT lower grille carrier study."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import combinations
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from brickgen.geometry import ROT24
from car8.front_quarter import native_check
from forge.brick_sdk import ForgeClient
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
BM = ROOT / "native/build/tools/bm/bm"
ENV = {**os.environ, "BM_LDRAW_DIR": str(ROOT / "public/ldraw")}
PARTS = (
    "99780", "99781", "36840", "36841", "99207", "44728", "2436b",
    "79389", "73825", "41682", "3023", "3024", "3022", "15573",
    "22885", "4070", "87087", "11211", "3794b", "34103",
)
UP = (0, -1, 0)
FRONT = (0, 0, -1)
XS = (-30, -10)
ANCHORS = frozenset(((x, 0, -170), UP, "F") for x in XS)
BEAM = frozenset(((x, -8, -170), UP, "M") for x in XS)


@dataclass(frozen=True)
class Carrier:
    part: str
    rotation: tuple
    translation: tuple
    contacts: frozenset

    def placement(self, name, dx):
        x, y, z = self.translation
        mat = " ".join(map(str, self.rotation))
        return f"{name} = place {self.part} {x + dx} {y} {z} [ {mat} ] trim"


def carriers(kit):
    found = set()
    for part, connectors in kit.items():
        for rot in ROT24.astype(int):
            clocking = tuple(map(int, rot.flat))
            rotated = [(rot @ at, tuple(rot @ axis), gender) for at, axis, gender in connectors]
            inputs = [at for at, axis, gender in rotated if axis == UP and gender == "F"]
            for at in inputs:
                for x in XS:
                    shift = np.array((x, 0, -170)) - at
                    contacts = frozenset((tuple(a + shift), ax, g) for a, ax, g in rotated)
                    found.add(Carrier(part, clocking, tuple(map(int, shift)), contacts))
    return sorted(found, key=lambda c: (c.part, c.translation, c.rotation))


def enumerate_bundles(placements, target):
    """Cover both rails and both grille mounts. Each part occupies a distinct rail socket."""
    required = ANCHORS | BEAM | target
    useful = [(c, c.contacts & required) for c in placements if c.contacts & (BEAM | target)]
    singles = [(p,) for p, mask in useful if mask == required]
    pairs = [
        (left, right)
        for (left, a), (right, b) in combinations(useful, 2)
        if not (a & b) and a | b == required
    ]
    return singles + pairs


def build_case(source, output, y, z, bundle, name):
    folder = output / name
    modules = folder / "modules"
    shutil.copytree(source, modules, dirs_exist_ok=True)
    front = modules / "gt_front.car8"
    recipe = front.read_text()
    lines = []
    for side, dx in (("L", 0), ("R", 40)):
        for idx, carrier in enumerate(bundle):
            lines.append(carrier.placement(f"carrier{side}{idx}", dx))
        lines.append(f"lowGr{side} = place 2412b {dx - 20} {y} {z} [ 1 0 0 0 0 -1 0 1 0 ] trim")
    recipe, changed = re.subn(r"(?m)^lowBrkL = .*\nlowBrkR = .*\nlowGrL  = .*\nlowGrR  = .*", "\n".join(lines), recipe)
    if changed != 1:
        raise ValueError("expected a single stock lower grille block in gt_front.car8")
    recipe, changed = re.subn(r"(?m)^noseBeam1 = .*", "noseBeam1 = place 3460 0 -16 -170 r0 primary", recipe)
    if changed != 1:
        raise ValueError("expected a single noseBeam1 in gt_front.car8")
    front.write_text(recipe)
    run = subprocess.run(
        [str(BM), "car8", "build", "--preset", "gt", "--check-colours", "--certify",
         "--modules", str(modules), "--out", str(folder / "car.mpd")],
        cwd=ROOT, env=ENV, capture_output=True, text=True, timeout=120,
    )
    log = run.stdout + run.stderr
    (folder / "verification.txt").write_text(log.replace(str(folder) + "/", ""))
    move_count = re.search(r"(\d+) of (\d+) moves certified", log)
    pieces, _, rejection = native_check(run.stdout)
    return {"name": name, "tile_origin_yz": [y, z],
            "carrier_parts_per_half": [c.part for c in bundle], "vehicle_parts": pieces,
            "accepted": run.returncode == 0 and rejection is None,
            "moves": [int(i) for i in move_count.groups()] if move_count else None,
            "verdict": re.findall(r"(?m)^(?:.*hard FAIL.*|verdict +.*|bm:.*)$", log),
            "returncode": run.returncode}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modules", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    source = args.modules.resolve()
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=True)

    kit = {}
    excluded = {}
    with ForgeClient() as forge:
        for part in PARTS:
            info = forge.part_info(part)
            if 0 not in info["legal_colours"]:
                excluded[part] = "black missing from catalog"
                continue
            kit[part] = [(np.array(c["at"], dtype=int), np.array(c["axis"], dtype=int), c["gender"])
                         for c in info["connectors"]
                         if c["kind"] == "cyl" and c["radius"] == 6
                         and all(v == int(v) for v in c["at"] + c["axis"])]
    placements = carriers(kit)
    tasks = []
    for y in range(-30, 11, 2):
        for z in range(-196, -173, 2):
            target = frozenset(((x, y, z + 8), FRONT, "M") for x in XS)
            for bundle in enumerate_bundles(placements, target):
                tasks.append((source, output, y, z, bundle, f"candidate-{len(tasks):02d}"))
    print(f"Catalog {len(kit)}/{len(PARTS)} parts. {len(placements)} poses. {len(tasks)} bundles.", flush=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        runs = list(pool.map(lambda task: build_case(*task), tasks))
    report = {"kit": list(kit), "excluded": excluded, "poses": len(placements),
              "sites": len(range(-30, 11, 2)) * len(range(-196, -173, 2)), "runs": runs}
    (output / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    for run in runs:
        if run["accepted"]:
            print(f'{run["name"]} {run["tile_origin_yz"]} {run["carrier_parts_per_half"]} '
                  f'{run["moves"][0]}/{run["moves"][1]} moves certified')
    print(f"Full report at {output / 'result.json'}")


if __name__ == "__main__":
    main()
