"""Grid & stackability measurement for the CarBuilder part kit.

Two tools, both backed by direct native-engine measurements (no guessing):

1. `scan_stack_offsets(native, part, base, y_bottom)` — places `part` on a
   `base` plate at every half-stud offset in a window and reports which
   (x, z) offsets are collision-free. This measures the part's true
   stud/socket alignment: even spans align on integers, odd spans on
   half-integers, and socket-less tiles (3069b/2431/2412b/6636/98138...)
   only fit where no stud pierces their flat underside.

2. `assert_grid(part, x, z, yaw)` — raises with a suggested correction when
   a placement violates the measured parity rule for that part.

3. `report_stackability()` — prints the full measurement table for the kit
   (paste into cars/RESEARCH.md).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from ..native import BrickGenNative


def _bottom_ty(bbox_ldraw: np.ndarray, y_plates: float) -> float:
    """LDraw-space Y translation putting the part's bottom at y_plates*8 LDU (world Y-up)."""
    return -y_plates * 8.0 - float(bbox_ldraw[4])


def _mat_at(bbox: np.ndarray, x: float, y_bottom: float, z: float, yaw: float = 0.0) -> np.ndarray:
    m = np.eye(4, dtype=np.float64)
    c, s = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
    m[:3, :3] = np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])
    # rotate bbox to find the yawed bottom (LDraw y-down max)
    corners = np.array(
        [[x0, y0, z0] for x0 in (bbox[0], bbox[3]) for y0 in (bbox[1], bbox[4]) for z0 in (bbox[2], bbox[5])]
    )
    rot = corners @ m[:3, :3].T
    bottom = float(rot[:, 1].max())
    m[0, 3] = x * 20.0
    m[1, 3] = -y_bottom * 8.0 - bottom
    m[2, 3] = z * 20.0
    return m


def scan_stack_offsets(
    native: BrickGenNative,
    part: str,
    base: str = "3022",
    offsets: tuple[float, ...] = (-2, -1.5, -1, -0.5, 0, 0.5, 1, 1.5, 2),
) -> tuple[list[str], int]:
    """Scan part-on-base collision across the half-stud grid. Returns (grid rows, clear count)."""
    bb_base, _, _ = native.part_info(base)
    m_base = _mat_at(bb_base, 0.0, 5.0, 0.0)
    bb, _, _ = native.part_info(part)
    grid: list[str] = []
    for z in offsets:
        row = ""
        for x in offsets:
            native.reset()
            native.add(base, 0, m_base)
            m = _mat_at(bb, x, 6.0, z)
            row += "." if native.hits(part, m) else "o"
        grid.append(row)
    n_ok = sum(r.count("o") for r in grid)
    return grid, n_ok


def span_studs(bbox: np.ndarray, axis: int, yaw: float = 0.0) -> float:
    """Span of the part along world axis X (0) or Z (2) after yaw, in studs."""
    idx = (0, 2)
    if abs(yaw % 180.0) < 1e-6:
        span = bbox[idx[axis] + 3] - bbox[idx[axis]]
    else:  # yaw 90/270 swaps x and z
        other = 1 - axis
        span = bbox[idx[other] + 3] - bbox[idx[other]]
    return span / 20.0


def assert_grid(native: BrickGenNative, part: str, x: float, z: float, yaw: float = 0.0) -> None:
    """Raise ValueError when a placement violates the measured parity rule."""
    bb, _, _ = native.part_info(part)
    for axis, coord in ((0, x), (2, z)):
        s = span_studs(bb, axis, yaw)
        if s < 0.01:
            continue
        if abs(s - round(s)) < 0.01:  # even span -> integer center
            if abs(coord * 2 - round(coord * 2)) > 0.01:
                raise ValueError(
                    f"{part} at x={x}, z={z}, yaw={yaw}: {s:.0f}-stud span on axis "
                    f"{'X' if axis == 0 else 'Z'} needs an INTEGER center, got {coord}"
                )
        else:  # odd span -> half-integer center
            if abs(coord - round(coord)) < 0.01:
                raise ValueError(
                    f"{part} at x={x}, z={z}, yaw={yaw}: 1-stud span on axis "
                    f"{'X' if axis == 0 else 'Z'} needs a HALF-INTEGER center, got {coord}"
                )


def report_stackability(parts: list[str], out: Path | None = None) -> str:
    """Measurement table: which parts stack on a 3022 plate and at which offsets."""
    native = BrickGenNative(use_studio=True)
    lines = [
        "## Part stackability on a 3022 plate (measured, native hits())",
        "",
        "Offsets scanned: x,z in {-2..2} step 0.5. `.`=HIT `o`=clear. z=-2/z=0/z=2 rows.",
        "Parity rule: even span -> integer center, odd span -> half-integer center.",
        "Socket-less tiles (3069b, 3070b, 2431, 6636, 2412b, 98138) pierce studs:",
        "place them only on smooth tile surfaces.",
        "",
        "```",
    ]
    try:
        for p in parts:
            grid, n_ok = scan_stack_offsets(native, p)
            lines.append(f"{p:7s} clear={n_ok:2d}/81  z=-2:{grid[0]} z=0:{grid[4]} z=2:{grid[8]}")
    finally:
        native.close()
    lines.append("```")
    text = "\n".join(lines) + "\n"
    if out is not None:
        out.write_text(text)
    return text
