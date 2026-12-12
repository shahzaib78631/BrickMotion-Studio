"""Countach LP400 at 1 stud = 120 mm (16 wide, 34 long): the HIDDEN FRAME.

v2 (2026-12-05): the packer only builds what nobody sees — chassis, door
walls up to the belt, cowl, C-pillar bulkhead, roof carrier. Every visible
surface is a panel built flat and posed (countach.py), the way 10295 builds
its hood, roof and doors as sub-assemblies.

Lines measured from countach_side.svg.png (25.4 px/stud, 10.2 px/plate):
  nose top 7.4 p at z 17 -> screen base 16 p at z 8.7: 22.5 deg (hinge stop);
  the windscreen continues the same plane to the roof (21.4 p at z ~3);
  roof 22 p from z 3 to -6; engine deck falls ~15 deg to the tail lip.

Frame: y in plates (0 = ground), x/z in studs, z = +17 nose, -17 tail.
"""
from __future__ import annotations

import numpy as np

HALF_W = 8
Z0, Z1 = -17, 17
AF, AR = 9, -11
AXLE_Y = 6.75
FLOOR = 3
BELT = 14            # door tops (tile surface) — side glass panels start here

# hood + windscreen: one rigid panel on 3937/6134 hinges at 22.5 deg
HOOD_TILT = 22.5
HOOD_Z0 = 8                       # hinge row cell z[8, 9)
HOOD_HINGE_Y = 12                 # hinge base bottom
HOOD_TAN = float(np.tan(np.radians(HOOD_TILT)) * 2.5)   # plates per stud
HOOD_TOP_AT_HINGE = HOOD_HINGE_Y + 5.0                  # panel top surface over the hinge

# engine deck: panel on hinges at 15 deg, descending to the tail
DECK_TILT = 15.0
DECK_Z0 = -10                     # hinge row cell z[-10, -9)
DECK_HINGE_Y = 16
DECK_TAN = float(np.tan(np.radians(DECK_TILT)) * 2.5)

ROOF_Z = (-8, 4)                  # roof carrier cells (plates at y 20, tiles at 21)
ROOF_HALF = 6
BULKHEAD_Z = (-8, -7)             # C-pillar wall carrying the roof
CABIN_Z = (-7, 7)
CABIN_HALF = 5
DECK_HALF = 5                     # engine cover |x| < this
DASH_Z = 5                        # dash/cowl from here forward, |x| < CABIN_HALF


def slope_base(z: float):
    return None


def hood_top(z: float) -> float:
    """Top surface of the hood panel (plates) ahead of the hinge row."""
    return HOOD_TOP_AT_HINGE - (z - (HOOD_Z0 + 0.7)) * HOOD_TAN


def deck_top(z: float) -> float:
    """Top surface of the deck panel behind its hinge row (descends toward -z)."""
    return DECK_HINGE_Y + 5.0 - ((DECK_Z0 + 0.3) - z) * DECK_TAN


def top_at(z: float, x: float = 0.0) -> float:
    """Core cells are y < top_at; the packer tiles the face at y = top_at."""
    if z >= HOOD_Z0 + 1:
        # cell's lowest panel underside (front edge), minus the core's top tile
        under = hood_top(z + 1) - 2.0
        return float(max(FLOOR + 2, int(np.floor(under - 1.4))))
    if z >= HOOD_Z0:
        return float(HOOD_HINGE_Y)
    if z >= HOOD_Z0 - 1:
        return float(HOOD_HINGE_Y)    # cowl: the tilted hinge tops swing over it
    if z >= DECK_Z0 + 1:
        return float(BELT - 1)        # door walls; the cabin tub is cut below
    if z >= DECK_Z0:
        return float(DECK_HINGE_Y)
    if abs(x) >= DECK_HALF:
        return 19.0 if z >= -13 else 17.0   # air boxes / rear fenders beside the engine cover
    under = deck_top(z) - 2.0
    t = max(FLOOR + 2, int(np.floor(under - 1.4)))
    if z >= DECK_Z0 - 2:
        t = min(t, DECK_HINGE_Y - 1)  # the hinge tops overhang these rows
    return float(t)


def plan_half_width(z: float) -> float:
    if z > 13.0:
        return 8.0 - (z - 13.0) * (1.5 / 4.0)
    return 8.0


WELL_R = 3.2


def in_wheel_well(x: float, y: float, z: float) -> bool:
    if abs(x) <= 4.0:
        return False
    for az in (AF, AR):
        dy = max(0.0, (y - AXLE_Y) * 0.4)
        if (z - az) ** 2 + dy ** 2 < WELL_R ** 2:
            return True
    return False


def solid(x: float, y: float, z: float) -> str | None:
    if y < FLOOR or abs(x) > plan_half_width(z):
        return None
    # roof carrier and the C-pillar bulkhead under it
    if ROOF_Z[0] <= z < ROOF_Z[1] and abs(x) < ROOF_HALF and 20 <= y < 21:
        return "body"
    if BULKHEAD_Z[0] <= z < BULKHEAD_Z[1] and abs(x) < ROOF_HALF and y < 21:
        return "body"
    if y >= top_at(z, x):
        return None
    if in_wheel_well(x, y, z):
        return None
    if CABIN_Z[0] <= z < CABIN_Z[1] and abs(x) < CABIN_HALF and y >= FLOOR + 2:
        if z >= DASH_Z and y < HOOD_HINGE_Y - 2:
            return "body"             # dash
        return None
    return "body"


def voxels() -> dict[tuple[int, int, int], str]:
    out = {}
    for ix in range(-HALF_W, HALF_W):
        for iz in range(Z0, Z1):
            for iy in range(0, 24):
                m = solid(ix + 0.5, iy + 0.5, iz + 0.5)
                if m:
                    out[(ix, iy, iz)] = m
    return out
