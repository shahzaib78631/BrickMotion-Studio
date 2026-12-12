"""Interior: low-slung Countach cockpit — wedge dash, buckets, console, wheel.

Measured foundation (cars/gridcheck.py):
  - even span -> integer center, odd span -> half-integer center (both axes)
  - socketed tiles 3068b/87079 stack legally; 2412b grille legal at (integer x, half z)
  - 65633 windscreen: base occupies y=[9,10] over z=[z_c-3.5, z_c+2.5],
    cowl lock row at z_c+2.5, roof top at (y+4, z_c-2.5) -> used at z_c=2
"""
from __future__ import annotations

from .design import CarDesign
from .kit import CarKit
from ..bricklayer import BrickBuild


def build_interior(b: BrickBuild, d: CarDesign, k: CarKit) -> None:
    black, dbg, tan = d.accent_color, 72, d.seat_color

    # ---- cabin floor (z in [-3, 4], x in [-2, 2]) + firewall ----
    b.step("cabin_floor")
    b.place(k.p_2x4, dbg, x=0, y=6, z=-2, yaw=0, tag="cabin_floor")     # z=[-3,-1]
    b.place(k.p_2x4, dbg, x=0, y=6, z=0, yaw=0, tag="cabin_floor")      # z=[-1,1]
    b.place(k.p_2x2, dbg, x=0, y=6, z=2, yaw=0, tag="cabin_floor")      # z=[1,3]
    b.place(k.p_1x4, dbg, x=0, y=6, z=3.5, yaw=0, tag="cabin_floor")    # z=[3,4] (1-wide -> half z)
    # firewall behind the cabin (z=[-3,-2]): y in [7,10] so the engine cover passes over it
    b.place(k.p_1x4, black, x=0, y=7, z=-2.5, yaw=0, tag="firewall")
    b.place(k.p_1x4, black, x=0, y=8, z=-2.5, yaw=0, tag="firewall")
    b.place(k.p_1x4, black, x=0, y=9, z=-2.5, yaw=0, tag="firewall")   # top at y=10
    # rear window louver row (groove over the firewall stud row z=-2.5;
    # x=[-1,1] clears the B-pillars at x=+/-1.5)
    b.place(k.grille, black, x=0, y=10, z=-2.5, yaw=0, tag="rear_louver")

    # ---- twin bucket seats (tan), clear of the firewall and the windscreen base ----
    b.step("seats")
    b.place_sym(k.p_1x2, tan, x=1.5, y=7, z=0, yaw=90, tag="seat_base")     # x=[1,2], z=[-1,1]
    b.place_sym(k.p_1x2, tan, x=1, y=8, z=-0.5, yaw=0, tag="seat_back")     # x=[0,2], z=[-1,0]
    b.place_sym(k.p_1x2, tan, x=1, y=9, z=-0.5, yaw=0, tag="seat_back")
    b.place_sym(k.p_1x1, tan, x=1.5, y=10, z=-0.5, tag="seat_headrest")

    # ---- center console tunnel ----
    b.step("console")
    b.place(k.p_1x2, black, x=0, y=7, z=0.5, yaw=0, tag="console")      # x=[-0.5,0.5], z=[0,1]

    # ---- wedge dashboard (single course; the hood plate sits on its top at y=8) ----
    b.step("dashboard")
    b.place(k.p_1x4, black, x=0, y=7, z=3.5, yaw=0, tag="dash")         # x=[-2,2], z=[3,4]
    # steering wheel (LHD): floor stub just ahead of the dash. 30663 (2p tall)
    # does not clear the windscreen base at this scale, so a 6141 round plate
    # reads as the wheel rim (see cars/RESEARCH.md).
    b.place(k.p_1x1, black, x=-1.5, y=7, z=2.5, tag="wheel_mount")      # on the floor stud
    b.place(k.round_1x1, black, x=-1.5, y=8, z=2.5, tag="wheel")
