"""Body: the Gandini wedge — nose, fenders, scissor doors, cabin, tail, engine cover.

Z = +forward (nose +11, tail -11), X = right (body x in [-5, +5]), Y = plates.

Measured foundation (cars/gridcheck.py):
  - Nx1 parts run LONG along X at yaw=0 (3023 = 2-long X, 1-wide Z);
    yaw=90 swaps: 1-wide X, 2-long Z
  - parity: even span -> integer center, odd span -> half-integer center
  - 11477 (1-wide X, 2-long Z): yaw=180 slopes down toward +Z (nose)
  - 2412b grille: legal at (integer x, half z), groove over the stud row
  - 65633 at (0,9,2): base y=[9,10] z=[-1.5,4.5], cowl row z=4.5, roof top (13,-0.5)
  - wheels: tyres occupy x=[2.6,4.0], z=[axle-1.5,axle+1.5], y=[0,7.5];
    nothing may sit at y<7.5 over the wheel wells -> arches ride the hood's
    outer stud row (x=2.5) and fender supports sit forward/aft of the tyres
"""
from __future__ import annotations

from .design import CarDesign
from .kit import CarKit
from ..bricklayer import BrickBuild


def build_body(b: BrickBuild, d: CarDesign, k: CarKit) -> None:
    red, black = d.body_color, d.accent_color
    ty = d.light_color
    tr = d.tail_color
    tg = d.glass_color

    # ================= 1. NOSE (y=5 base .. y=8 hood, z in [3, 11]) =================
    b.step("nose")
    # chin (black lower lip under the nose tip; z=7.5 bay is the axle housing zone)
    b.place_sym(k.p_1x2, black, x=1, y=4, z=10.5, yaw=0, tag="chin")    # x=[0,2], z=[10,11]
    b.place_sym(k.p_1x2, black, x=3, y=4, z=10.5, yaw=0, tag="chin")    # x=[2,4]
    # y=5 lower nose: 4-wide at z=[8,9], full width at the tip z=[9,11]
    b.place_sym(k.p_1x2, red, x=1, y=5, z=8.5, yaw=0, tag="nose")       # x=[0,2], z=[8,9]
    b.place(k.p_2x8, red, x=0, y=5, z=10, yaw=0, tag="nose")            # x=[-4,4], z=[9,11]
    # y=6 / y=7 nose courses (4-wide x=[-2,2]; outer corners x=[2,4] behind the wheels)
    for yy in (6, 7):
        b.place(k.p_2x4, red, x=0, y=yy, z=8, yaw=0, tag="nose")        # x=[-2,2], z=[7,9]
        b.place(k.p_2x4, red, x=0, y=yy, z=10, yaw=0, tag="nose")       # z=[9,11]
        b.place_sym(k.p_2x2, red, x=3, y=yy, z=9, yaw=0, tag="nose")    # x=[2,4], z=[8,10]
        b.place_sym(k.p_1x2, red, x=3, y=yy, z=10.5, yaw=0, tag="nose")  # x=[2,4], z=[10,11]
    # y=8 hood (cowl support z=[3,5] under the windscreen row z=4.5)
    b.place(k.p_2x4, red, x=0, y=8, z=4, yaw=0, tag="hood")             # x=[-2,2], z=[3,5]
    b.place(k.p_4x6, red, x=0, y=8, z=7, yaw=0, tag="hood")             # x=[-3,3], z=[5,9]
    b.place_sym(k.p_1x2, red, x=1, y=8, z=9.5, yaw=0, tag="nose_tip")   # x=[0,2], z=[9,10]
    b.place_sym(k.p_1x2, red, x=1, y=8, z=10.5, yaw=0, tag="nose_tip")  # z=[10,11]
    b.place_sym(k.p_2x2, red, x=3, y=8, z=10, yaw=0, tag="nose_tip")    # x=[2,4], z=[9,11]
    # nose droop slopes crowning the tip (yaw=180 -> down toward +z)
    b.place_sym(k.curve_1x2, red, x=0.5, y=9, z=10, yaw=180, tag="nose_slope")
    b.place_sym(k.curve_1x2, red, x=1.5, y=9, z=10, yaw=180, tag="nose_slope")
    b.place_sym(k.curve_1x2, red, x=3.5, y=9, z=10, yaw=180, tag="nose_slope")
    # NACA ducts + pop-up headlight pods
    b.place_sym(k.grille, black, x=1, y=9, z=8.5, yaw=0, tag="naca")    # x=[0,2], z=[8,9]
    b.place_sym(k.round_1x1, ty, x=2.5, y=9, z=9.5, tag="headlight")

    # ================= 2. SIDE BODY + FENDERS =================
    b.step("side_body_and_fenders")
    # outer strip x=[3,4], z=[-5,5]: y=5 base, y=6 red, y=7 black stripe, y=8 red
    for zz in (0, 2, -2, 4, -4):
        b.place_sym(k.p_1x2, red, x=3.5, y=5, z=zz, yaw=90, tag="strip")
    for zz in (0, 2, -2, 4, -4):
        b.place_sym(k.p_1x2, red, x=3.5, y=6, z=zz, yaw=90, tag="side")
    for zz in (0, 2, -2, 4, -4):
        b.place_sym(k.p_1x2, black, x=3.5, y=7, z=zz, yaw=90, tag="side")
    for zz in (0, 2, -2, 4, -4):
        b.place_sym(k.p_1x2, red, x=3.5, y=8, z=zz, yaw=90, tag="side")
    # inner side course x=[2,3]: y=6 red, y=7 black; y=8 only z=[-5,-1]
    # (the windscreen base occupies z=[0.5,6.5] at y=[9,10.5], x=[-3,3])
    for y_course, col in ((6, red), (7, black)):
        b.place_sym(k.p_1x6, col, x=2.5, y=y_course, z=0, yaw=90, tag="side")    # z=[-3,3]
        b.place_sym(k.p_1x2, col, x=2.5, y=y_course, z=4, yaw=90, tag="side")    # z=[3,5]
        b.place_sym(k.p_1x2, col, x=2.5, y=y_course, z=-4, yaw=90, tag="side")   # z=[-5,-3]
    b.place_sym(k.p_1x2, red, x=2.5, y=8, z=-2, yaw=90, tag="side")       # z=[-3,-1]
    b.place_sym(k.p_1x2, red, x=2.5, y=8, z=-4, yaw=90, tag="side")       # z=[-5,-3]
    # front fender arch: x=[3,4] (outside the windscreen base), z=[3,5] on the
    # strip studs; the wheel well's rear edge reads from the hood's outer edge.
    b.place_sym(k.curve_1x2, red, x=3.5, y=9, z=4, yaw=180, tag="arch_f")  # z=[3,5] -> nose
    # rear quarter arches ride the side course + tail deck outer rows (z<0.5,
    # outside the windscreen base)
    b.place_sym(k.curve_1x2, red, x=2.5, y=9, z=-4, yaw=180, tag="arch_r")  # z=[-5,-3] -> door
    b.place_sym(k.curve_1x2, red, x=2.5, y=9, z=-6, yaw=0, tag="arch_r")    # z=[-7,-5] -> tail

    # ================= 3. DOORS (fixed panels, v1) =================
    b.step("doors")
    # Countach door seam look: red door panels x=[3,4], z=[-1,1], y=[9,13]
    # with a black seam course at y=11. The 2430/2429 hinge articulation was
    # measured for the scissor mechanism but its 2.4x1.4-stud footprint does
    # not clear the seats/pillar corner at 10-wide scale (see cars/RESEARCH.md).
    b.place_sym(k.p_1x2, red, x=3.5, y=9, z=0, yaw=90, tag="door")      # x=[3,4], z=[-1,1]
    b.place_sym(k.p_1x2, red, x=3.5, y=10, z=0, yaw=90, tag="door")
    b.place_sym(k.p_1x2, black, x=3.5, y=11, z=0, yaw=90, tag="door_seam")
    b.place_sym(k.p_1x2, red, x=3.5, y=12, z=0, yaw=90, tag="door")

    # ================= 4. CABIN: windscreen, B-pillars, roof =================
    b.step("cabin_and_roof")
    # z_c=4: measured clear of the hood stud rows (SDK center snap included);
    # cowl row z=6.5, roof top at (13, 1.5)
    b.place(k.windscreen, tg, x=0, y=9, z=4, yaw=180, tag="windscreen")
    # B-pillars at x=+/-1.5 on the firewall top studs; their studs at y=13
    # lock directly into the roof plate tubes
    b.place_sym(k.b_1x1, black, x=1.5, y=10, z=-2.5, tag="b_pillar")    # y=[10,13]
    # roof: three 4x2 plates covering z=[-3,3]; tube rows {-2.5..2.5} lock
    # the B-pillars (z=-2.5) and the windscreen top (z=1.5)
    b.place(k.p_2x4, red, x=0, y=13, z=-2, yaw=0, tag="roof")           # x=[-2,2], z=[-3,-1]
    b.place(k.p_2x4, red, x=0, y=13, z=0, yaw=0, tag="roof")            # z=[-1,1]
    b.place(k.p_2x4, red, x=0, y=13, z=2, yaw=0, tag="roof")            # z=[1,3]
    # periscope NACA duct
    b.place_sym(k.p_1x1, black, x=0.5, y=14, z=0.5, tag="periscope")
    b.place_sym(k.p_1x1, black, x=0.5, y=14, z=1.5, tag="periscope")

    # ================= 5. TAIL: diffuser, deck, fascia, lights =================
    b.step("tail")
    # diffuser (black lower valance, full width z=[-11,-9] + inner z=[-8,-7])
    b.place(k.p_2x8, black, x=0, y=5, z=-10, yaw=0, tag="diffuser")     # x=[-4,4], z=[-11,-9]
    b.place_sym(k.p_1x2, black, x=1, y=5, z=-8.5, yaw=0, tag="diffuser")  # x=[0,2], z=[-9,-8]
    # y=6 / y=7 tail courses (4-wide inner + 6-wide deck band)
    for yy in (6, 7):
        b.place(k.p_2x4, red, x=0, y=yy, z=-8, yaw=0, tag="tail")       # x=[-2,2], z=[-9,-7]
        b.place(k.p_2x4, red, x=0, y=yy, z=-10, yaw=0, tag="tail")      # z=[-11,-9]
        b.place_sym(k.p_2x2, red, x=3, y=yy, z=-9, yaw=0, tag="tail")   # x=[2,4], z=[-10,-8]
        b.place_sym(k.p_1x2, red, x=3, y=yy, z=-10.5, yaw=0, tag="tail")  # x=[2,4], z=[-11,-10]
    # (exhaust tips omitted at this scale: the diffuser valance reads as the
    # exhaust zone; quad tips need a 1-wide cell clear of the tail courses)
    # y=8 deck band: 6-wide over z=[-9,-5] + 4-wide tail edge z=[-11,-9]
    b.place(k.p_4x6, red, x=0, y=8, z=-7, yaw=0, tag="deck")            # x=[-3,3], z=[-9,-5]
    b.place(k.p_2x4, red, x=0, y=8, z=-10, yaw=0, tag="deck")           # x=[-2,2], z=[-11,-9]
    b.place_sym(k.p_2x2, red, x=3, y=8, z=-10, yaw=0, tag="deck")       # x=[2,4], z=[-11,-9]
    # black tail panel + red corners + quad taillights
    b.place_sym(k.p_1x2, black, x=1, y=9, z=-10.5, yaw=0, tag="tail_panel")
    b.place_sym(k.p_1x2, red, x=3, y=9, z=-10.5, yaw=0, tag="tail")
    b.place_sym(k.p_1x1, tr, x=0.5, y=10, z=-10.5, tag="taillight")
    b.place_sym(k.p_1x1, tr, x=1.5, y=10, z=-10.5, tag="taillight")
    # sloped tail edge (1-wide parts seat on the deck stud rows x=0.5/1.5)
    b.place_sym(k.curve_1x2, red, x=0.5, y=9, z=-9, yaw=0, tag="tail_slope")  # z=[-10,-8]
    b.place_sym(k.curve_1x2, red, x=1.5, y=9, z=-9, yaw=0, tag="tail_slope")

    # ================= 6. ENGINE COVER (fixed on pillars, v1) =================
    b.step("engine_cover")
    # The 2430/2429 hinge pair cannot seat on a studded plate (measured: its
    # knuckle overlaps its own stud row by 0.15 studs), so the cover is fixed
    # on four 1x1 pillars for v1 (see cars/RESEARCH.md).
    b.place_sym(k.p_1x1, black, x=0.5, y=9, z=-6.5, tag="cover_pillar")
    b.place_sym(k.p_1x1, black, x=1.5, y=9, z=-6.5, tag="cover_pillar")
    b.place(k.p_4x4, black, x=0, y=11, z=-5, yaw=0, tag="engine_cover")  # x=[-2,2], z=[-7,-3]
    b.place_sym(k.grille, black, x=1, y=12, z=-4.5, yaw=0, tag="engine_louver")
    b.place_sym(k.grille, black, x=1, y=12, z=-5.5, yaw=0, tag="engine_louver")

    # ================= 7. REAR WING (LP500S-style, optional) =================
    if d.wing:
        b.step("rear_wing")
        b.place_sym(k.b_1x1, black, x=1.5, y=10, z=-9.5, tag="wing_strut")
        b.place(k.p_1x8, black, x=0, y=13, z=-9.5, yaw=0, tag="wing_blade")  # x=[-4,4]
