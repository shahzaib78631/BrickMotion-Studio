"""Engine: longitudinal V12 between the firewall (z=-3.5) and the rear deck (z=-7).

Stylized but honest: block, head, cam covers, eight visible intake trumpets.
Max height y=11 so the hinged louvered cover (y in [11,12]) closes cleanly.
1x1 round parts (6141) and 1x1 plates (3024) live on half-integer centers.
"""
from __future__ import annotations

from .design import CarDesign
from .kit import CarKit
from ..bricklayer import BrickBuild


def build_engine(b: BrickBuild, d: CarDesign, k: CarKit) -> None:
    black, dbg, gold = d.accent_color, 72, d.rim_color

    b.step("engine")
    # engine bay floor (x=[-2,2], z=[-6,-4]) on the chassis spine
    b.place(k.p_2x4, black, x=0, y=6, z=-5, yaw=0, tag="engine_bay")
    # block (x=[-2,2], z=[-7,-3], touching the firewall at z=-3)
    b.place(k.p_4x4, dbg, x=0, y=7, z=-5, yaw=0, tag="engine_block")
    # head (x=[-2,2], z=[-5,-3]) — clear of the rear deck band (z >= -5)
    b.place(k.p_2x4, dbg, x=0, y=8, z=-4, yaw=0, tag="engine_head")
    # cam covers per bank (half-integer x)
    for xx in (0.5, 1.5):
        for zz in (-4.5, -3.5):
            b.place_sym(k.p_1x1, black, x=xx, y=9, z=zz, tag="cam_cover")
    # eight intake trumpets (two per bank row)
    for xx in (0.5, 1.5):
        for zz in (-4.5, -3.5):
            b.place_sym(k.round_1x1, gold, x=xx, y=10, z=zz, tag="trumpet")
