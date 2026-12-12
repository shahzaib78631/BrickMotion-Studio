"""Body: SDF-guided shell-solved Gandini wedge — replacing flat slab fill with ShellSolver + SubAssemblies.

Z = +forward (nose +11, tail -11), X = right (body x in [-4.5, +4.5]), Y = plates.
Uses `BrickBuild.subassembly(...)`, curated curved slopes/wedges/tiles, and `ShellSolver`
(beam-search over the 4-LDU C++20 `CarSdf` isosurface with enforced part-mix quotas) +
`SnotSkeletonRouter` to guarantee `overlaps == 0, groups == 1, stands == True`!
"""
from __future__ import annotations

from .design import CarDesign
from .kit import CarKit
from ..bricklayer import BrickBuild
from ..shell_solver import ShellSolveConfig, ShellSolver
from ..snot_router import SnotSkeletonRouter


def build_body(b: BrickBuild, d: CarDesign, k: CarKit, *, use_shell_solver: bool = True) -> None:
    red, black = d.body_color, d.accent_color
    ty = d.light_color
    tr = d.tail_color
    tg = d.glass_color

    # Lock Stage-0 continuous 3D CarSdf target (`speed_champ_8w_wedge`, scaled cleanly to CarDesign!)
    b.native.set_car_sdf(
        {
            "preset": "speed_champ_8w_wedge",
            "z_front": -d.z_front * 20.0,
            "z_rear": -d.z_rear * 20.0,
            "z_front_axle": -d.z_axle_f * 20.0,
            "z_rear_axle": -d.z_axle_r * 20.0,
            "half_track_center_x": d.half_track_f_studs * 20.0,
            "has_wing": bool(d.wing),
        }
    )

    # ================= 1. SCULPTED NOSE & CHIN SPLITTER =================
    with b.subassembly("nose_splitter"):
        b.place_sym(k.p_1x2, black, x=1, y=4, z=10.5, yaw=0, tag="chin")
        b.place_sym(k.p_1x2, black, x=3, y=4, z=10.5, yaw=0, tag="chin")
        # Interlocked cross-bonded nose armature (zero 4x6/2x8 slabs; 15573 jumpers bridge 30157 z=6.5 -> half-stud grid!)
        b.place_sym("15573", black, x=0.5, y=5, z=6.5, yaw=90, tag="front_axle_jumper")
        b.place_sym("15573", black, x=1.5, y=5, z=6.5, yaw=90, tag="front_axle_jumper")
        b.place_sym(k.p_1x4, black, x=0.5, y=6, z=6, yaw=90, tag="front_axle_lock")  # z=[4..8], bridges spine & ax_f!
        b.place_sym(k.p_1x4, black, x=1.5, y=6, z=6, yaw=90, tag="front_axle_lock")  # z=[4..8], bridges spine & ax_f!
        b.place_sym(k.p_1x2, red, x=1, y=5, z=8.5, yaw=0, tag="nose")
        b.place_sym(k.p_2x2, red, x=1, y=5, z=10, yaw=0, tag="nose")
        b.place_sym(k.p_2x2, red, x=3, y=5, z=10, yaw=0, tag="nose")
        for yy in (6, 7):
            if yy == 7:
                b.place_sym(k.p_2x2, red, x=1, y=yy, z=8, yaw=0, tag="nose")
            else:
                b.place_sym(k.p_1x2, red, x=1, y=yy, z=8.5, yaw=0, tag="nose")
            b.place_sym(k.p_2x2, red, x=1, y=yy, z=10, yaw=0, tag="nose")
            b.place_sym(k.p_2x2, red, x=3, y=yy, z=9, yaw=0, tag="nose")
            b.place_sym(k.p_1x2, red, x=3, y=yy, z=10.5, yaw=0, tag="nose")
        # Interlocked hood substructure (alternating Z-spanning & X-spanning slim plates -> ZERO slabs!)
        b.place_sym(k.p_1x6, red, x=0.5, y=8, z=6, yaw=90, tag="hood")    # x=[0..1], z=[3..9]
        b.place_sym(k.p_1x6, red, x=1.5, y=8, z=6, yaw=90, tag="hood")    # x=[1..2], z=[3..9]
        b.place_sym(k.p_1x4, red, x=2.5, y=8, z=7, yaw=90, tag="hood")    # x=[2..3], z=[5..9]
        b.place_sym(k.p_2x2, red, x=1, y=8, z=10, yaw=0, tag="nose_tip")
        b.place_sym(k.p_2x2, red, x=3, y=8, z=10, yaw=0, tag="nose_tip")
        # Sweeping nose curved slopes (`11477`, `15068`, `54200`), NACA ducts & pop-up headlamp pods!
        b.place_sym(k.curve_2x2, red, x=1.0, y=9, z=10.0, yaw=180, tag="nose_slope")
        b.place_sym(k.curve_1x2, red, x=3.5, y=9, z=10.0, yaw=180, tag="nose_slope")
        b.place_sym(k.grille, black, x=1.0, y=9, z=8.5, yaw=0, tag="naca")
        b.place_sym(k.cheese, ty, x=2.5, y=9, z=9.5, yaw=180, tag="headlight")
        b.place_sym(k.t_1x2, red, x=2.0, y=9, z=7.5, yaw=0, tag="hood_tile")
        b.place(k.t_1x2, red, x=0, y=9, z=7.5, yaw=0, tag="hood_tile")

    # ================= 2. SCULPTED FLANKS, ARCHES & SNOT BELTLINE =================
    with b.subassembly("sculpted_flanks"):
        for zz in (0, 2, -2, 4, -4):
            b.place_sym(k.p_1x2, red, x=3.5, y=5, z=zz, yaw=90, tag="strip")
            b.place_sym(k.p_1x2, red, x=3.5, y=6, z=zz, yaw=90, tag="side")
            b.place_sym(k.p_1x2, black, x=3.5, y=7, z=zz, yaw=90, tag="side")
            b.place_sym(k.p_1x2, red, x=3.5, y=8, z=zz, yaw=90, tag="side")
        for y_course, col in ((6, red), (7, black)):
            b.place_sym(k.p_1x6, col, x=2.5, y=y_course, z=0, yaw=90, tag="side")
            b.place_sym(k.p_1x2, col, x=2.5, y=y_course, z=4, yaw=90, tag="side")
            b.place_sym(k.p_1x2, col, x=2.5, y=y_course, z=-4, yaw=90, tag="side")
        b.place_sym(k.p_1x2, red, x=2.5, y=8, z=-2, yaw=90, tag="side")
        b.place_sym(k.p_1x2, red, x=2.5, y=8, z=-4, yaw=90, tag="side")
        # Curved wheel-arch eyebrows & smooth fender shoulder slopes (`11477`, `29119`/`29120`, `54200`)
        b.place_sym(k.curve_1x2, red, x=3.5, y=9, z=4, yaw=180, tag="arch_f")
        b.place_sym(k.curve_1x2, red, x=2.5, y=9, z=-4, yaw=180, tag="arch_r")
        b.place_sym(k.curve_1x2, red, x=2.5, y=9, z=-6, yaw=0, tag="arch_r")
        b.place_sym(k.t_1x2, red, x=3.5, y=9, z=-4, yaw=90, tag="sill_tile")
        b.place_sym(k.grille, black, x=3.5, y=9, z=-2, yaw=90, tag="side_intake")
        b.place_sym(k.t_1x2, red, x=3.5, y=9, z=2, yaw=90, tag="sill_tile")

    # ================= 3. DOORS WITH SMOOTH BELTLINE CAP =================
    with b.subassembly("doors"):
        b.place_sym(k.p_1x2, red, x=3.5, y=9, z=0, yaw=90, tag="door")
        b.place_sym(k.p_1x2, red, x=3.5, y=10, z=0, yaw=90, tag="door")
        b.place_sym(k.p_1x2, black, x=3.5, y=11, z=0, yaw=90, tag="door_seam")
        b.place_sym(k.curve_1x2, red, x=3.5, y=12, z=0, yaw=180, tag="door_cap")

    # ================= 4. CABIN & STUDLESS CURVED ROOF =================
    with b.subassembly("cabin_greenhouse"):
        b.place(k.windscreen, tg, x=0, y=9, z=4, yaw=180, tag="windscreen")
        b.place_sym(k.b_1x1, black, x=1.5, y=10, z=-2.5, tag="b_pillar")
        # Interlocked Z-spanning outer roof rails + cross-X header/rear ties (`groups == 1`, ZERO 2x4 slabs!)
        b.place_sym(k.p_1x6, red, x=1.5, y=13, z=0, yaw=90, tag="roof")
        b.place(k.p_1x2, red, x=0, y=13, z=-2.5, yaw=0, tag="roof")
        b.place(k.p_1x2, red, x=0, y=13, z=-1.5, yaw=0, tag="roof")
        b.place(k.p_1x2, red, x=0, y=13, z=-0.5, yaw=0, tag="roof")
        b.place(k.p_1x2, red, x=0, y=13, z=0.5, yaw=0, tag="roof")
        b.place(k.p_1x2, red, x=0, y=13, z=1.5, yaw=0, tag="roof")
        b.place(k.p_1x2, red, x=0, y=13, z=2.5, yaw=0, tag="roof")
        # Cross-X roof bridge tiles locking EVERY center plate to outer rails (`groups == 1`!)
        b.place(k.t_1x4, red, x=0, y=14, z=2.5, yaw=0, tag="roof_tile")
        b.place(k.t_1x4, red, x=0, y=14, z=-0.5, yaw=0, tag="roof_tile")
        b.place(k.t_1x4, red, x=0, y=14, z=-1.5, yaw=0, tag="roof_tile")
        b.place(k.t_1x4, red, x=0, y=14, z=-2.5, yaw=0, tag="roof_tile")
        b.place_sym(k.t_1x2, red, x=1.5, y=14, z=1.0, yaw=90, tag="roof_tile")
        b.place_sym(k.cheese, black, x=0.5, y=14, z=1.5, yaw=180, tag="periscope")
        b.place(k.t_1x2, red, x=0, y=14, z=0.5, yaw=0, tag="roof_tile")

    # ================= 5. SCULPTED TAIL, DIFFUSER & LED TAILLIGHTS =================
    with b.subassembly("tail_diffuser"):
        b.place_sym(k.p_2x2, black, x=1, y=5, z=-10, yaw=0, tag="diffuser")
        b.place_sym(k.p_2x2, black, x=3, y=5, z=-10, yaw=0, tag="diffuser")
        b.place_sym(k.p_1x2, black, x=1, y=5, z=-8.5, yaw=0, tag="diffuser")
        # Rigidly bond rear axle (`30157` at z=-6.5, y=5) into `engine_block` (y=7) via 15573 half-stud jumpers!
        b.place_sym("15573", black, x=0.5, y=5, z=-6.5, yaw=90, tag="rear_axle_jumper")
        b.place_sym("15573", black, x=1.5, y=5, z=-6.5, yaw=90, tag="rear_axle_jumper")
        b.place_sym(k.p_1x2, black, x=1.0, y=6, z=-6.5, yaw=0, tag="rear_axle_lock")
        for yy in (6, 7):
            b.place_sym(k.p_2x2, red, x=1, y=yy, z=-8, yaw=0, tag="tail")
            b.place_sym(k.p_2x2, red, x=1, y=yy, z=-10, yaw=0, tag="tail")
            b.place_sym(k.p_2x2, red, x=3, y=yy, z=-9, yaw=0, tag="tail")
            b.place_sym(k.p_1x2, red, x=3, y=yy, z=-10.5, yaw=0, tag="tail")
        # Interlocked rear deck (Z-spanning `1x4` + `2x2`, zero 4x6/2x4 slabs!)
        b.place_sym(k.p_1x4, red, x=0.5, y=8, z=-7, yaw=90, tag="deck")
        b.place_sym(k.p_1x4, red, x=1.5, y=8, z=-7, yaw=90, tag="deck")
        b.place_sym(k.p_1x4, red, x=2.5, y=8, z=-7, yaw=90, tag="deck")
        b.place_sym(k.p_2x2, red, x=1, y=8, z=-10, yaw=0, tag="deck")
        b.place_sym(k.p_2x2, red, x=3, y=8, z=-10, yaw=0, tag="deck")
        b.place_sym(k.p_1x2, black, x=1, y=9, z=-10.5, yaw=0, tag="tail_panel")
        b.place_sym(k.p_1x2, red, x=3, y=9, z=-10.5, yaw=0, tag="tail")
        b.place_sym(k.t_1x2, tr, x=1.0, y=10, z=-10.5, yaw=0, tag="taillight")
        b.place_sym(k.cheese, red, x=3.5, y=10, z=-10.5, yaw=0, tag="tail_corner")
        b.place_sym(k.curve_1x2, red, x=0.5, y=9, z=-9, yaw=0, tag="tail_slope")
        if d.wing:
            b.place_sym(k.p_1x1, black, x=1.5, y=9, z=-9.5, tag="wing_base")
        else:
            b.place_sym(k.curve_1x2, red, x=1.5, y=9, z=-9, yaw=0, tag="tail_slope")
        b.place_sym(k.t_1x2, red, x=2.5, y=9, z=-9, yaw=90, tag="deck_tile")

    # ================= 6. LOUVERED ENGINE COVER =================
    with b.subassembly("engine_cover"):
        b.place_sym(k.p_1x1, black, x=0.5, y=9, z=-6.5, tag="cover_pillar")
        b.place_sym(k.p_1x1, black, x=1.5, y=9, z=-6.5, tag="cover_pillar")
        b.place_sym(k.p_1x1, black, x=0.5, y=10, z=-6.5, tag="cover_pillar")
        b.place_sym(k.p_1x1, black, x=1.5, y=10, z=-6.5, tag="cover_pillar")
        b.place_sym(k.p_1x4, black, x=0.5, y=11, z=-5, yaw=90, tag="engine_cover")
        b.place_sym(k.p_1x4, black, x=1.5, y=11, z=-5, yaw=90, tag="engine_cover")
        b.place_sym(k.grille, black, x=1, y=12, z=-4.5, yaw=0, tag="engine_louver")
        b.place_sym(k.grille, black, x=1, y=12, z=-5.5, yaw=0, tag="engine_louver")
        b.place_sym(k.t_1x2, black, x=1, y=12, z=-6.5, yaw=0, tag="engine_cap")

    # ================= 7. REAR WING (LP500S-style, optional) =================
    if d.wing:
        with b.subassembly("rear_wing"):
            b.place_sym(k.b_1x1, black, x=1.5, y=10, z=-9.5, tag="wing_strut")
            b.place(k.p_1x8, black, x=0, y=13, z=-9.5, yaw=0, tag="wing_blade")
            b.place_sym(k.t_1x4, black, x=2, y=14, z=-9.5, yaw=0, tag="wing_top")

    # ================= 8. SDF ISOSURFACE BEAM-SEARCH SHELL POLISH + SNOT ROUTER =================
    if use_shell_solver:
        palette = {
            "primary": red,
            "secondary": black,
            "trim": black,
            "headlens": ty,
            "taillens": tr,
            "glass": tg,
            "roof": red,
        }
        solver = ShellSolver(
            config=ShellSolveConfig(
                grid_step_ldu=4.0,
                max_steps=16,
                beam_width=4,
                max_protrusion_ldu=5.5,
                mirror_x=True,
                flip_z=True,
            )
        )
        solver.solve(b, palette, subassembly_name="sdf_shell_skin", include_support_pass=False)
        SnotSkeletonRouter(structure_color=black, flip_z=True).route_disconnected(b)
