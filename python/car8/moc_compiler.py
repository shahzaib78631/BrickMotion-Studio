#!/usr/bin/env python3
"""Donor-based MOC compiler: build a new car by transplanting human modules.

Token-level generation from ~300 examples cannot produce LS400-quality assemblies.
Human builders do something much more tractable: take a proven donor MOC, swap a
semantic module (front clip, cabin, rear deck), adapt the interfaces, re-skin and
verify. Every part stays human-authored and certified.

This tool:
  1. Loads two `.io`/`.ldr`/`.mpd` cars and canonicalizes both into one frame
     (front -Z, grounded, centred, stud-aligned).
  2. Segments each into `front` / `cabin` / `rear` modules by longitudinal range.
  3. Composes a hybrid from chosen donor/source modules, aligning each module at
     its interface (nose, cabin centre, tail).
  4. Drops colliding/deduplicated parts and optionally recolours the source body
     to the donor's primary colour.
  5. Writes a `.ldr` and verifies it with the native engine (overlaps/groups/stands).
"""
from __future__ import annotations

import argparse
import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from brickgen.geometry import canonicalize_poses
from brickgen.native import BrickGenNative
from moc_architect.motifs import detect_model_canonical_axes

REPO = Path(__file__).resolve().parents[2]
BRICKMOTION = REPO / "desktop" / "target" / "release" / "brickmotion"
LIGHT_COLORS = {36, 46, 47, 57, 41, 42}

FLIP_Y = np.array([[-1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, -1.0, 0.0], [0.0, 0.0, 0.0, 1.0]])


@dataclass
class CarPart:
    part: str
    color: int
    matrix: np.ndarray
    bbox: np.ndarray  # LDraw world [minx,miny,minz,maxx,maxy,maxz]


@dataclass
class Car:
    name: str
    parts: list[CarPart] = field(default_factory=list)
    long_axis_orig: int = 2  # 0 = authored along X (front -X), 2 = along Z

    @property
    def z_range(self) -> tuple[float, float]:
        return (min(p.bbox[2] for p in self.parts), max(p.bbox[5] for p in self.parts))

    def primary_color(self) -> int:
        from collections import Counter
        c = Counter(p.color for p in self.parts if p.color not in LIGHT_COLORS and p.color not in (40,))
        return c.most_common(1)[0][0] if c else 0


def _recenter_ground(parts: list[CarPart]) -> None:
    """Centre X/Z on the stud grid and put the lowest point on Y=0 (LDraw Y is down)."""
    lo = np.min([p.bbox for p in parts], axis=0)
    hi = np.max([p.bbox for p in parts], axis=0)
    dx = -0.5 * (round((lo[0] + hi[0]) / 20.0) * 20.0)
    dz = -0.5 * (round((lo[2] + hi[2]) / 20.0) * 20.0)
    dy = -float(hi[1])
    for p in parts:
        p.matrix[0, 3] += dx
        p.matrix[2, 3] += dz
        p.matrix[1, 3] += dy
        p.bbox[0] += dx
        p.bbox[3] += dx
        p.bbox[2] += dz
        p.bbox[5] += dz
        p.bbox[1] += dy
        p.bbox[4] += dy


def _restore_orientation(car: Car) -> None:
    """Rotate a Z-length hybrid back onto the donor's authored X-length axis.

    The LS400 and most car8 MOCs are authored along X with the front at -X. The
    compositor works in a canonical Z-length frame, so without this the rebuilt car
    is rotated 90 degrees and the swapped module lands on the wrong end visually.
    """
    if car.long_axis_orig != 0:
        return
    # Maps canonical front (-Z) onto -X.
    R = np.array(
        [[0.0, 0.0, 1.0, 0.0], [0.0, 1.0, 0.0, 0.0], [-1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]]
    )
    for p in car.parts:
        p.matrix = R @ p.matrix
        lo, hi = p.bbox[:3], p.bbox[3:]
        corners = np.array(
            [[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
        )
        w = (R[:3, :3] @ corners.T).T
        p.bbox = np.concatenate([w.min(0), w.max(0)]).astype(np.float32)
    _recenter_ground(car.parts)


def _canonical(eng: BrickGenNative, path: Path) -> Car:
    data = eng.load_model(path, check_overlaps=False, check_stability=False)
    if not data.get("ok") or not data.get("pieces"):
        raise RuntimeError(f"Could not load {path}: {data.get('error', 'empty')}")
    pieces = data["pieces"]
    names = [p["part"] for p in pieces]
    colors = [int(p["color"]) for p in pieces]
    mats = np.array([p["matrix"] for p in pieces], dtype=np.float64).reshape(-1, 4, 4)
    lbs = np.array([p["local_bbox"] for p in pieces], dtype=np.float32)
    long_axis_orig, _ = detect_model_canonical_axes(names, colors, mats)

    cmats, wb = canonicalize_poses(mats, lbs, force_upright=True)
    # canonicalize puts the long axis on Z; make the front face -Z for every car.
    long_axis, front_sign = detect_model_canonical_axes(names, colors, cmats)
    if long_axis == 2 and front_sign > 0:
        cmats = FLIP_Y[None] @ cmats
        cmats, wb = canonicalize_poses(cmats, lbs, force_upright=True)

    car = Car(name=path.stem, long_axis_orig=long_axis_orig)
    for i in range(len(pieces)):
        car.parts.append(CarPart(names[i], colors[i], np.asarray(cmats[i], dtype=np.float64), np.asarray(wb[i], dtype=np.float32)))
    return car


def _segment(car: Car, cuts: tuple[float, float]) -> dict[str, list[CarPart]]:
    z0, z1 = car.z_range
    c0 = z0 + cuts[0] * (z1 - z0)
    c1 = z0 + cuts[1] * (z1 - z0)
    mods: dict[str, list[CarPart]] = {"front": [], "cabin": [], "rear": []}
    for p in car.parts:
        cz = 0.5 * (p.bbox[2] + p.bbox[5])
        mods["front" if cz < c0 else ("cabin" if cz < c1 else "rear")].append(p)
    return mods


def _shift(parts: list[CarPart], dz: float) -> list[CarPart]:
    out = []
    for p in parts:
        m = p.matrix.copy()
        m[2, 3] += dz
        b = p.bbox.copy()
        b[[2, 5]] += dz
        out.append(CarPart(p.part, p.color, m, b))
    return out


def _aabb_overlap(a: np.ndarray, b: np.ndarray, tol: float = 1.0) -> bool:
    return bool(
        a[0] < b[3] - tol and b[0] < a[3] - tol
        and a[1] < b[4] - tol and b[1] < a[4] - tol
        and a[2] < b[5] - tol and b[2] < a[5] - tol
    )


def _native_repair(parts: list[CarPart]) -> tuple[list[CarPart], int]:
    """Drop parts that introduce a real native collision, using exact geometry."""
    from brickgen.corpus import strip_stem

    eng = BrickGenNative(use_studio=True)
    eng.reset()
    kept: list[CarPart] = []
    overlaps = 0
    for p in parts:
        eng.add(strip_stem(p.part), p.color, p.matrix)
        chk = eng.check()
        if chk.overlaps > overlaps:
            eng.pop()
            continue
        overlaps = chk.overlaps
        kept.append(p)
    return kept, overlaps


def _compose(
    donor: Car,
    source: Car,
    plan: dict[str, str],
    cuts: tuple[float, float],
    recolor: bool,
    bbox_drop: bool = True,
    trim: str = "donor",
) -> Car:
    dm = _segment(donor, cuts)
    sm = _segment(source, cuts)

    dz0, dz1 = donor.z_range
    dcut0 = dz0 + cuts[0] * (dz1 - dz0)
    dcut1 = dz0 + cuts[1] * (dz1 - dz0)
    sz0, sz1 = source.z_range
    scut0 = sz0 + cuts[0] * (sz1 - sz0)
    scut1 = sz0 + cuts[1] * (sz1 - sz0)

    out = Car(name=f"{donor.name}_x_{source.name}", long_axis_orig=donor.long_axis_orig)
    donor_parts: list[CarPart] = []
    source_parts: list[CarPart] = []
    for zone in ("front", "cabin", "rear"):
        owner = plan[zone]
        if owner == "donor":
            donor_parts.extend(dm[zone])
        else:
            src = sm[zone]
            if not src:
                continue
            # Align the module's cut boundaries to the donor's, not its nose/tail.
            if zone == "front":
                dz = dcut0 - scut0
            elif zone == "rear":
                dz = dcut1 - scut1
            else:
                dz = 0.5 * (dcut0 + dcut1) - 0.5 * (scut0 + scut1)
            source_parts.extend(_shift(src, dz))

    donor_col = donor.primary_color()
    source_col = source.primary_color()

    # Keep the transplanted module intact and trim the other side at the interface.
    first_is_source = trim.lower() == "donor"
    first, second = (source_parts, donor_parts) if first_is_source else (donor_parts, source_parts)
    second_name = "donor" if first_is_source else "source"

    def paint(part: CarPart, is_source: bool) -> int:
        if is_source and recolor and part.color == source_col:
            return donor_col
        return part.color

    seen: set[tuple] = set()
    out.parts = []
    for p in first:
        key = (p.part, tuple(np.round(p.matrix, 2).ravel()))
        if key in seen:
            continue
        seen.add(key)
        out.parts.append(CarPart(p.part, paint(p, first_is_source), p.matrix, p.bbox))

    first_boxes = [p.bbox for p in out.parts]
    dropped = 0
    for p in second:
        key = (p.part, tuple(np.round(p.matrix, 2).ravel()))
        if key in seen:
            continue
        if bbox_drop and any(_aabb_overlap(p.bbox, fb) for fb in first_boxes):
            dropped += 1
            continue
        out.parts.append(CarPart(p.part, paint(p, not first_is_source), p.matrix, p.bbox))
        seen.add(key)
        first_boxes.append(p.bbox)

    before = len(out.parts)
    out.parts, native_overlaps = _native_repair(out.parts)
    if len(out.parts) != before:
        print(f"native repair removed {before - len(out.parts)} parts (overlaps={native_overlaps})")

    _recenter_ground(out.parts)
    _restore_orientation(out)
    print(f"composed {len(out.parts)} parts (dropped {dropped} colliding {second_name} parts)")
    return out


def _write_ldr(car: Car, path: Path) -> None:
    lines = [f"0 FILE {path.stem}", f"0 Name: {car.name}", "0 Author: BrickMotion", ""]
    for p in car.parts:
        m = p.matrix
        vals = " ".join(f"{v:.6f}" for v in (m[0, 3], m[1, 3], m[2, 3], m[0, 0], m[0, 1], m[0, 2], m[1, 0], m[1, 1], m[1, 2], m[2, 0], m[2, 1], m[2, 2]))
        lines.append(f"1 {p.color} {vals} {p.part}")
    path.write_text("\n".join(lines) + "\n")


def _verify(eng: BrickGenNative, path: Path) -> dict:
    data = eng.load_model(path, check_overlaps=True, check_stability=True)
    return {
        "ok": bool(data.get("ok")),
        "n_pieces": int(data.get("n_pieces", 0)),
        "overlaps": int(data.get("overlaps", 0)) if "overlaps" in data else None,
        "check": data.get("check"),
        "error": data.get("error"),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--donor", type=Path, required=True)
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--front", choices=["donor", "source"], default="source")
    ap.add_argument("--cabin", choices=["donor", "source"], default="donor")
    ap.add_argument("--rear", choices=["donor", "source"], default="donor")
    ap.add_argument("--cuts", type=float, nargs=2, default=(0.30, 0.72), metavar=("FRONT", "REAR"))
    ap.add_argument("--no-recolor", action="store_true")
    ap.add_argument("--no-bbox-drop", action="store_true", help="Keep overlapping interface parts; let the exact native repair decide")
    ap.add_argument("--trim", choices=["donor", "source"], default="donor", help="Which side to trim at the interface (the transplanted module is kept intact)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--render", type=Path, default=None)
    a = ap.parse_args()

    eng = BrickGenNative(use_studio=True)
    donor = _canonical(eng, a.donor)
    source = _canonical(eng, a.source)
    plan = {"front": a.front, "cabin": a.cabin, "rear": a.rear}
    print(f"donor {donor.name}: {len(donor.parts)} parts | source {source.name}: {len(source.parts)} parts | plan {plan}")
    hybrid = _compose(donor, source, plan, tuple(a.cuts), not a.no_recolor, bbox_drop=not a.no_bbox_drop, trim=a.trim)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    _write_ldr(hybrid, a.out)
    report = _verify(eng, a.out)
    print(json.dumps(report, indent=2)[:1200])
    if a.render is not None and BRICKMOTION.exists():
        a.render.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([str(BRICKMOTION), "--snapshot", str(a.render), "--size", "1200x800", str(a.out)], check=False)


if __name__ == "__main__":
    main()
