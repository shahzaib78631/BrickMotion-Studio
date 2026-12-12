"""Domain-General 3D Mesh, Architecture & Starfighter Compiler.

Demonstrates that BrickArchitect's core engine (`DesignTarget`, `VoidBox`, `BrickWorld`,
`fill_plate_layer`, `build_sculpted_top_strip`, SNOT wall cladding, `certify_world`,
`bmshot` rendering, and VLM Art Director repair) generalizes seamlessly beyond vehicles:
  - Arbitrary `.obj` / `.glb` / `.stl` 3D mesh -> clean void-preserving sculpted LEGO MOC
  - Architecture prompts (modern villa, cottage, tower, ramen shop) with real hollow interiors,
    recessed windows, SNOT facade trim, and pitched/curved roofs
  - Spacecraft / Starfighter prompts with moulded canopy, tapered wedge wings, fuselage, & engines!
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from ..catalog import ROT_Y0, ROT_Y90, ROT_Y180, ROT_Y270, pose_matrix, resolve_color
from ..skeleton import BrickWorld, TILE_LENGTHS_1W, decompose_stud_span, fill_plate_layer
from ..surface_solver import (
    build_sculpted_top_strip,
    compile_general_target_mesh,
    mount_on_snot_face,
    place_snot_bracket_rail,
)
from ..target import (
    DesignTarget,
    VoidBox,
    analyze_reference_image,
    box_triangles,
    compute_triangle_normals,
    load_mesh_any,
    loft_section_triangles,
    normalize_mesh_to_ldraw,
)


def detect_domain(prompt: str, mesh_path: Path | None = None) -> str:
    pl = prompt.lower()
    if any(k in pl for k in (
        "car", "coupe", "sedan", "wagon", "avant", "supercar", "hypercar", "porsche", "911", "gt3",
        "lamborghini", "countach", "ferrari", "audi", "r8", "rs6", "bmw", "m3", "e30", "mustang",
        "corvette", "aston", "db9", "stratos", "ford gt", "roadster", "convertible", "muscle", "truck", "suv",
    )):
        return "vehicle8w"
    if any(k in pl for k in ("ship", "starfighter", "fighter", "jet", "spaceship", "x-wing", "shuttle", "plane", "aircraft")):
        return "starfighter"
    if any(k in pl for k in ("house", "cottage", "villa", "shop", "cafe", "building", "tower", "castle", "temple", "cabin")):
        return "architecture"
    if mesh_path is not None:
        return "mesh"
    return "vehicle8w"


def compile_mesh_moc(
    world: BrickWorld,
    mesh_path: Path,
    prompt: str = "",
    target_width_studs: int = 12,
    primary_color: int | str = 15,
) -> tuple[DesignTarget, dict[str, int]]:
    """Compile ANY arbitrary 3D mesh (.obj, .glb, .stl) into a sculpted, certified LEGO MOC."""
    raw_tris = load_mesh_any(mesh_path)
    tris = normalize_mesh_to_ldraw(raw_tris, target_span_ldu=(target_width_studs * 20.0, None, None), y_up_input=True)
    lo = tris.reshape(-1, 3).min(axis=0)
    hi = tris.reshape(-1, 3).max(axis=0)
    c_pri = resolve_color(primary_color)
    target = DesignTarget(
        title=prompt or mesh_path.stem,
        prompt=prompt or f"3D Mesh MOC: {mesh_path.stem}",
        domain="mesh",
        symmetric_x=False,
        palette={"primary": c_pri, "secondary": 72, "trim": 0, "accent": 4},
        bbox_lo=lo,
        bbox_hi=hi,
        triangles=tris,
        tri_normals=compute_triangle_normals(tris),
        tri_colors=np.full(len(tris), c_pri, dtype=np.int32),
        tri_zones=np.zeros(len(tris), dtype=np.int32),
        zone_names=["body"],
    )
    target.build_views(cell=2.0)
    world.clear()
    stats = compile_general_target_mesh(world, target)
    world.prune_disconnected()
    return target, stats


def compile_starfighter(
    world: BrickWorld,
    prompt: str,
    image_path: Path | None = None,
) -> DesignTarget:
    """Compile a sleek, studless, swept-wing LEGO Starfighter MOC using the shared BrickArchitect engine."""
    pl = prompt.lower()
    pl_hull = pl.replace("trans-light-blue", "").replace("trans-blue", "").replace("trans blue", "")
    primary = 15  # White default
    accent = 4    # Red squadron stripes
    trim = 72     # Dark bluish gray hull
    glass = 41    # Trans-light-blue canopy
    if "black" in pl_hull or "stealth" in pl_hull or "imperial" in pl_hull:
        primary, trim, accent, glass = 0, 72, 4, 36
    elif "blue" in pl_hull:
        primary, trim, accent = 15, 71, 1
    elif "yellow" in pl_hull or "gold" in pl_hull:
        primary, trim, accent = 14, 72, 0
    elif "green" in pl_hull:
        primary, trim, accent = 330, 72, 25
    elif image_path is not None and image_path.exists():
        inf = analyze_reference_image(image_path)
        primary, trim, accent = inf["primary"], inf["secondary"], inf["accent"]

    world.clear()
    # 1. Grounded 3-point ON-GRID landing skids (bottom Y = 0 -> top Y = -8) so `stands == True` with huge margin!
    # All stud centers are odd multiples of 10 (X = ±10, ±30, ...; Z = ±10, ±30, ...).
    # Rear skids: 1x2 plates (ROT_Y90) at X = ±30, Z = +60 (studs at X=±30, Z=+50,+70)
    for sx in (-30.0, 30.0):
        world.try_place("3023", trim, world.catalog.place_bottom_at("3023", sx, 0.0, 60.0, ROT_Y90), "fuselage")
    # Nose skid: 2x2 plate (`3022`) at X = 0, Z = -120 (studs at X=±10, Z=-130,-110) — 100% ON GRID!
    world.try_place("3022", trim, world.catalog.place_bottom_at("3022", 0.0, 0.0, -120.0, ROT_Y0), "fuselage")

    # Layer 1 monolithic fuselage belly (bottom Y = -8, top Y = -16, seams at Z=-140 & Z=-20)
    fill_plate_layer(world, -40.0, 40.0, -140.0, 120.0, -8.0, trim, "fuselage", stagger=False)
    fill_plate_layer(world, -20.0, 20.0, -200.0, -140.0, -8.0, primary, "fuselage", stagger=False)

    # Layer 2 full-span interlocking wing spars (`3795` 2x6 at X = ±80 spans ±20..±140, locks wings + fuselage!)
    for zw in (20.0, 60.0, 100.0):
        world.try_place("3795", trim, world.catalog.place_bottom_at("3795", -80.0, -16.0, zw, ROT_Y0), "wings", require_connected=True)
        world.try_place("3795", trim, world.catalog.place_bottom_at("3795",  80.0, -16.0, zw, ROT_Y0), "wings", require_connected=True)
    # Continuous center fuselage spine on Layer 2 (`bottom = -16`) with seams at Z=-120 & Z=+40 -> bridges ALL Layer 1 seams!
    world.try_place("3020", primary, world.catalog.place_bottom_at("3020", 0.0, -16.0, -160.0, ROT_Y90), "fuselage", require_connected=True)
    world.try_place("3034", primary, world.catalog.place_bottom_at("3034", 0.0, -16.0,  -40.0, ROT_Y90), "fuselage", require_connected=True)
    world.try_place("3020", primary, world.catalog.place_bottom_at("3020", 0.0, -16.0,   80.0, ROT_Y90), "fuselage", require_connected=True)
    for sx in (-30.0, 30.0):
        world.try_place("3666", primary, world.catalog.place_bottom_at("3666", sx, -16.0, -80.0, ROT_Y90), "fuselage", require_connected=True)
        world.try_place("3024", primary, world.catalog.place_bottom_at("3024", sx, -16.0, -10.0, ROT_Y0), "fuselage", require_connected=True)
    # Wing belly plates under the 2x6 spars (`bottom = -8`)
    for sign in (-1.0, 1.0):
        x0, x1 = (40.0, 140.0) if sign > 0 else (-140.0, -40.0)
        fill_plate_layer(world, x0, x1, 0.0, 120.0, -8.0, trim, "wings", stagger=True)

    # 2. Swept delta wings (`X = ±40..±160`) with smooth top cladding (`bottom = -32`, top = `-40`) & squadron stripes!
    for sign in (-1.0, 1.0):
        x0, x1 = (40.0, 100.0) if sign > 0 else (-100.0, -40.0)
        fill_plate_layer(world, x0, x1, 0.0, 120.0, -24.0, primary, "wings", stagger=True)
        x2, x3 = (100.0, 160.0) if sign > 0 else (-160.0, -100.0)
        fill_plate_layer(world, x2, x3, 20.0, 120.0, -24.0, primary, "wings", stagger=False)
        # Place wingtip SNOT stabilizer brackets (`99207` at EVEN Z=80!) + wing-root SNOT thruster (`36840` at Z=110!) BEFORE wing tiles!
        wing_face = "right" if sign > 0 else "left"
        place_snot_bracket_rail(world, wing_face, [(sign * 150.0, -32.0, 80.0)], trim, "wings", bracket_part="99207")
        mount_on_snot_face(world, wing_face, "3069b", accent, sign * 164.0, 80.0, -42.0, "wings", rot_step=1, require_connected=True)
        mount_on_snot_face(world, wing_face, "54200", primary, sign * 164.0, 70.0, -62.0, "wings", rot_step=0, require_connected=True)
        mount_on_snot_face(world, wing_face, "3070b", accent, sign * 164.0, 90.0, -62.0, "wings", rot_step=0, require_connected=True)
        place_snot_bracket_rail(world, "rear", [(sign * 70.0, -32.0, 110.0)], trim, "engines", bracket_part="36840")
        mount_on_snot_face(world, "rear", "6141", 57, 124.0, sign * 70.0, -42.0, "engines", rot_step=0, require_connected=True)
        for cx in (50.0, 70.0, 90.0, 110.0, 130.0, 150.0):
            x_w = sign * cx
            z_start = 10.0 if cx < 100 else 30.0
            z_end = 95.0 if cx == 70 else (65.0 if cx == 150 else 115.0)
            zs = list(np.arange(z_start, z_end, 20.0))
            col_w = accent if cx in (70.0, 130.0) else primary
            # Smooth wing top tiles seated directly on `-32.0` (wing plate top)!
            for off, _, tid in decompose_stud_span(len(zs), TILE_LENGTHS_1W):
                cz = (z_start - 10.0) + off * 20.0
                world.try_place(tid, col_w, world.catalog.place_bottom_at(tid, x_w, -32.0, cz, ROT_Y90), "wings", require_connected=True)
            # Swept leading-edge nose bevel (`54200`) along the front edge of the wing!
            world.try_place("54200", col_w, world.catalog.place_bottom_at("54200", x_w, -32.0, z_start, ROT_Y0), "wings", require_connected=True)
        # Wingtip laser cannons (`3062b` + SNOT front emitter `36840` + glowing `6141` tip at `X = ±150`)
        world.try_place("3023", trim, world.catalog.place_bottom_at("3023", sign * 150.0, -24.0, 0.0, ROT_Y90), "wings", require_connected=True)
        world.try_place("3062b", trim, world.catalog.place_bottom_at("3062b", sign * 150.0, -32.0, 10.0, ROT_Y0), "wings", require_connected=True)
        place_snot_bracket_rail(world, "front", [(sign * 150.0, -32.0, -10.0)], trim, "wings", bracket_part="36840")
        mount_on_snot_face(world, "front", "6141", accent, -24.0, sign * 150.0, -42.0, "wings", rot_step=0, require_connected=True)

    # 3. HERO-FIRST Real Moulded Trans-Blue Canopy (`65633`) + Pilot Cockpit (`4079`)!
    # Cowl ledge at Z = -80..-60 (`top = -40`), canopy front bottom anti-studs at local (y=+32, z=-100) -> spans Z=-80..+40!
    for y_l in (-24.0, -32.0):
        fill_plate_layer(world, -40.0, 40.0, -80.0, -60.0, y_l, trim, "cockpit")
    m_can = pose_matrix((0.0, -40.0 - 32.0, -70.0 - (-100.0)), ROT_Y0)
    if world.try_place("65633", glass, m_can, "cockpit", require_connected=True) is None:
        world.snap_near("65633", glass, m_can, "cockpit", max_pos_err=24.0)
    # Pilot seat behind cowl inside canopy cavity (`Z = +10`, bottom = -24)
    world.try_place("4079", 0, world.catalog.place_bottom_at("4079", 0.0, -24.0, 10.0, ROT_Y0), "cockpit", require_connected=True)

    # 4. Sculpted tapered nose cone + ON-GRID SNOT fuselage side intakes (`EVEN Z=-100`, studs at -110,-90!) & front sensor tip!
    for side_face, sx, sign in (("left", -30.0, -1.0), ("right", 30.0, 1.0)):
        place_snot_bracket_rail(world, side_face, [(sx, -24.0, -100.0)], trim, "nose", bracket_part="99207")
        mount_on_snot_face(world, side_face, "2412b", trim, sign * 44.0, -100.0, -34.0, "nose", rot_step=1, require_connected=True)
        mount_on_snot_face(world, side_face, "54200", accent, sign * 44.0, -110.0, -54.0, "nose", rot_step=0, require_connected=True)
        mount_on_snot_face(world, side_face, "3070b", primary, sign * 44.0, -90.0, -54.0, "nose", rot_step=0, require_connected=True)
    # Front nose sensor tip (`99780` at bottom=-24 -> snap `85984` cleanly onto its front studs, rollback if uncovered!)
    cp_tip = world.checkpoint()
    if place_snot_bracket_rail(world, "front", [(0.0, -24.0, -190.0)], trim, "nose", bracket_part="99780"):
        m_tip = world.catalog.place_back_at("85984", "front", -204.0, 0.0, -14.0, ROT_Y0)
        if world.snap_near("85984", accent, m_tip, "nose", max_pos_err=20.0) is None:
            world.rollback(cp_tip)

    for cx in (-10.0, 10.0):
        zs_nose = [-190.0, -170.0, -150.0, -130.0, -110.0, -90.0]
        ys_nose = [-32.0, -40.0, -48.0, -48.0, -56.0, -56.0]
        cols_nose = [accent if k == 1 else primary for k in range(len(zs_nose))]
        build_sculpted_top_strip(
            world, cx, zs_nose, ys_nose, cols_nose,
            y_support_bottom=-24.0, support_color=trim, region="nose",
            edge_side="left" if cx < 0 else "right",
        )
    for cx in (-30.0, 30.0):
        zs_side = [-130.0]
        ys_side = [-32.0]
        build_sculpted_top_strip(
            world, cx, zs_side, ys_side, [primary],
            y_support_bottom=-24.0, support_color=trim, region="nose",
            edge_side="left" if cx < 0 else "right",
        )

    # 5. Quad SNOT Glowing Rear Thruster Engines + ON-GRID Dorsal Stabilizer Fin!
    for sx in (-30.0, 30.0):
        place_snot_bracket_rail(world, "rear", [(sx, -24.0, 110.0)], trim, "engines", bracket_part="36840")
        mount_on_snot_face(world, "rear", "6141", 57, 124.0, sx, -34.0, "engines", rot_step=0, require_connected=True)
        fill_plate_layer(world, sx - 10.0, sx + 10.0, 40.0, 100.0, -24.0, trim, "engines")
        fill_plate_layer(world, sx - 10.0, sx + 10.0, 40.0, 120.0, -32.0, trim, "engines")
        world.try_place("61409", trim, world.catalog.place_bottom_at("61409", sx, -40.0, 90.0, ROT_Y180), "engines", require_connected=True)
        world.try_place("3069b", accent, world.catalog.place_bottom_at("3069b", sx, -40.0, 60.0, ROT_Y90), "engines", require_connected=True)
    # 2-stud-wide dorsal spine & vertical stabilizer fin (`X = -20..+20`, 100% ON GRID with studs at `X = ±10`!)
    for y_l in (-24.0, -32.0, -40.0, -48.0, -56.0):
        col_f = accent if y_l == -56.0 else primary
        world.try_place("3020", col_f, world.catalog.place_bottom_at("3020", 0.0, y_l, 80.0, ROT_Y90), "engines", require_connected=True)
    for sx in (-10.0, 10.0):
        world.try_place("54200", accent, world.catalog.place_bottom_at("54200", sx, -64.0, 50.0, ROT_Y0), "engines", require_connected=True)
        world.try_place("11477", accent, world.catalog.place_bottom_at("11477", sx, -64.0, 80.0, ROT_Y180), "engines", require_connected=True)
        world.try_place("3070b", primary, world.catalog.place_bottom_at("3070b", sx, -64.0, 110.0, ROT_Y0), "engines", require_connected=True)

    world.prune_disconnected(protected_regions={"fuselage"})
    lo, hi = world.world_bbox_all()
    tris = box_triangles(tuple(lo), tuple(hi))
    tgt = DesignTarget(
        title=prompt or "Delta Starfighter",
        prompt=prompt or "Delta Starfighter",
        domain="starfighter",
        symmetric_x=True,
        palette={"primary": primary, "trim": trim, "accent": accent, "glass": glass},
        bbox_lo=lo,
        bbox_hi=hi,
        triangles=tris,
        tri_normals=compute_triangle_normals(tris),
        tri_colors=np.full(len(tris), primary, dtype=np.int32),
        tri_zones=np.zeros(len(tris), dtype=np.int32),
        zone_names=["hull"],
    )
    tgt.build_views(cell=3.0)
    return tgt


def compile_architecture(
    world: BrickWorld,
    prompt: str,
    image_path: Path | None = None,
) -> DesignTarget:
    """Compile a crisp modern architectural cottage / cafe / house with recessed windows, SNOT trim & pitched roof!"""
    pl = prompt.lower()
    pl_wall = pl.replace("trans-light-blue", "").replace("trans-blue", "").replace("trans blue", "")
    wall = 19     # Tan masonry
    roof = 320    # Dark red roof tiles
    trim = 72     # Dark bluish gray stone plinth
    wood = 70     # Reddish brown door/beams
    glass = 41    # Trans-light-blue windows
    if "modern" in pl_wall or "villa" in pl_wall:
        wall, roof, trim, wood = 15, 72, 71, 70
    elif "ramen" in pl_wall or "cyber" in pl_wall or "japanese" in pl_wall:
        wall, roof, trim, wood = 72, 272, 0, 70
    elif "blue" in pl_wall:
        wall, roof = 379, 72
    elif image_path is not None and image_path.exists():
        inf = analyze_reference_image(image_path)
        wall, trim, roof = inf["primary"], inf["secondary"], inf["accent"]

    world.clear()
    # 1. Garden stone plinth foundation (12x10 studs: X=-120..+120, Z=-100..+100) interlocked across ALL seams!
    fill_plate_layer(world, -120.0, 120.0, -100.0, 100.0, 0.0, 28, "foundation", stagger=False)
    fill_plate_layer(world, -120.0, 120.0, -100.0, 100.0, -8.0, trim, "foundation", stagger=True)
    # Smooth tiled front porch steps
    for sx in (-30.0, -10.0, 10.0, 30.0):
        world.try_place("3069b", 71, world.catalog.place_bottom_at("3069b", sx, -16.0, -90.0, ROT_Y0), "foundation", require_connected=True)

    # 2. Hollow perimeter walls with explicit recessed front door + left/right trans-light-blue windows!
    # Wall height: 5 bricks (120 LDU: Y from -16 up to -136)
    wall_voids = [
        VoidBox("front_door", (-21.0, -90.0, -82.0), (21.0, -15.0, -58.0), kind="opening"),
        VoidBox("win_front_l", (-81.0, -90.0, -82.0), (-39.0, -40.0, -58.0), kind="opening"),
        VoidBox("win_front_r", (39.0, -90.0, -82.0), (81.0, -40.0, -58.0), kind="opening"),
        VoidBox("interior", (-78.0, -134.0, -58.0), (78.0, -16.0, 58.0), kind="interior"),
    ]
    for y_l in np.arange(-16.0, -135.0, -24.0):
        # Front & rear walls (Z = -70, +70)
        for z_w in (-70.0, 70.0):
            for x_w in np.arange(-90.0, 95.0, 20.0):
                box_c = np.array([x_w - 9, y_l - 23, z_w - 9, x_w + 9, y_l - 1, z_w + 9])
                if any(v.intersects_bbox(box_c, margin=0.0) for v in wall_voids):
                    # Insert crisp ON-GRID trans-blue glazing inside front window openings!
                    if z_w < 0 and abs(x_w) > 35 and y_l in (-40.0, -64.0):
                        world.try_place("3005", glass, world.catalog.place_bottom_at("3005", x_w, y_l, z_w, ROT_Y0), "windows", require_connected=True)
                    continue
                col_b = trim if (abs(x_w) >= 85 or y_l == -16.0) else wall
                world.try_place("3005", col_b, world.catalog.place_bottom_at("3005", x_w, y_l, z_w, ROT_Y0), "walls")
        # Left & right walls (X = -90, +90)
        for x_w in (-90.0, 90.0):
            for z_w in np.arange(-50.0, 55.0, 20.0):
                col_b = glass if (abs(z_w) <= 15 and y_l in (-40.0, -64.0)) else (trim if y_l == -16.0 else wall)
                world.try_place("3005", col_b, world.catalog.place_bottom_at("3005", x_w, y_l, z_w, ROT_Y0), "walls")

    # Recessed ON-GRID wooden front door (`Z = -50`, X = ±10 via `3004`!) + golden doorknob + SNOT flower boxes & shutters!
    for y_d in (-16.0, -40.0, -64.0):
        world.try_place("3004", wood, world.catalog.place_bottom_at("3004", 0.0, y_d, -50.0, ROT_Y0), "walls", require_connected=True)
    # True SNOT front garden planter boxes & colourful flowers directly under the front windows (`Z = -90`, bottom = -16)!
    for sx in (-60.0, 60.0):
        place_snot_bracket_rail(world, "front", [(sx, -16.0, -90.0)], wood, "snot_trim", bracket_part="99207")
        mount_on_snot_face(world, "front", "3069b", wood, -104.0, sx, -26.0, "snot_trim", rot_step=0, require_connected=True)
        mount_on_snot_face(world, "front", "2412b", wood, -104.0, sx, -46.0, "snot_trim", rot_step=0, require_connected=True)
        # Blooming red & yellow garden flowers (`6141` on planter studs at `Y = -24`? Put on top of 99207 at `Y = -24`!)
        world.try_place("6141", 4, world.catalog.place_bottom_at("6141", sx - 10.0, -24.0, -90.0, ROT_Y0), "snot_trim", require_connected=True)
        world.try_place("6141", 14, world.catalog.place_bottom_at("6141", sx + 10.0, -24.0, -90.0, ROT_Y0), "snot_trim", require_connected=True)
    # Side exterior SNOT wooden window planters on left & right gables (`X = ±110`, `Z = 0`, bottom = -16)!
    for side_f, sx_p, sign in (("left", -110.0, -1.0), ("right", 110.0, 1.0)):
        place_snot_bracket_rail(world, side_f, [(sx_p, -16.0, 0.0)], wood, "snot_trim", bracket_part="99207")
        mount_on_snot_face(world, side_f, "3069b", wood, sign * 124.0, 0.0, -26.0, "snot_trim", rot_step=1, require_connected=True)
        mount_on_snot_face(world, side_f, "2412b", wood, sign * 124.0, 0.0, -46.0, "snot_trim", rot_step=1, require_connected=True)
        world.try_place("6141", 2, world.catalog.place_bottom_at("6141", sx_p, -24.0, -10.0, ROT_Y0), "snot_trim", require_connected=True)
        world.try_place("6141", 4, world.catalog.place_bottom_at("6141", sx_p, -24.0, 10.0, ROT_Y0), "snot_trim", require_connected=True)
    # Rear SNOT garden trellises / stone wainscot trim along rear wall (`Z = +90`, bottom = -16)!
    for sx in (-60.0, 0.0, 60.0):
        place_snot_bracket_rail(world, "rear", [(sx, -16.0, 90.0)], trim, "snot_trim", bracket_part="99207")
        mount_on_snot_face(world, "rear", "3069b", 71, 104.0, sx, -26.0, "snot_trim", rot_step=0, require_connected=True)
        mount_on_snot_face(world, "rear", "2412b", wood, 104.0, sx, -46.0, "snot_trim", rot_step=0, require_connected=True)
    # Crisp overhanging stone cornice eave (`12x10` studs: X=-120..+120, Z=-100..+100 — 100% ON GRID with walls at ±90, ±70!)
    fill_plate_layer(world, -120.0, 120.0, -100.0, 100.0, -136.0, trim, "roof", stagger=False)

    # 3. Clean 45-degree pitched gable roof (`3040b`) + tan masonry gable walls + smooth ridge cap!
    # Every course's low end mates DIRECTLY onto the high stud of the previous course (`step=0` at Y=-144, `step=1` at Y=-168, etc.),
    # while gable-end bricks (`X = ±90`) fill the triangular side gables solidly -> 100% interlocking `groups == 1`!
    for step in range(4):
        y_r = -144.0 - step * 24.0
        cz_f = -80.0 + step * 20.0  # -80, -60, -40, -20 (2-stud Z centers -> studs at (-90,-70), (-70,-50), (-50,-30), (-30,-10))
        cz_b = 80.0 - step * 20.0   # +80, +60, +40, +20
        # Triangular tan masonry gable end walls at X = ±90 between front & rear roof slopes!
        z_gable_lo = cz_f + 30.0    # -50, -30, -10
        z_gable_hi = cz_b - 30.0    # +50, +30, +10
        for x_end in (-90.0, 90.0):
            zg = z_gable_lo
            while zg <= z_gable_hi + 0.5:
                world.try_place("3005", wall, world.catalog.place_bottom_at("3005", x_end, y_r, zg, ROT_Y0), "roof")
                zg += 20.0
        # Front & rear dark-red 45-degree roof slopes spanning the full roof width (`X = -90..+90`, plus overhanging eaves at ±110!)
        for x_w in np.arange(-110.0, 115.0, 20.0):
            world.try_place("3040b", roof, world.catalog.place_bottom_at("3040b", x_w, y_r, cz_f, ROT_Y0), "roof", require_connected=True)
            world.try_place("3040b", roof, world.catalog.place_bottom_at("3040b", x_w, y_r, cz_b, ROT_Y180), "roof", require_connected=True)
    # Smooth ridge cap (`3068b` 2x2 tiles along Z = 0, spanning BOTH front Z=-10 and rear Z=+10 apex studs!)
    # Plus a stone chimney rising cleanly out of the right roof ridge at X = +70, Z = ±10!
    y_apex = -144.0 - 4 * 24.0  # -240.0
    world.try_place("3004", trim, world.catalog.place_bottom_at("3004", 70.0, y_apex, 0.0, ROT_Y90), "roof", require_connected=True)
    world.try_place("3004", trim, world.catalog.place_bottom_at("3004", 70.0, y_apex - 24.0, 0.0, ROT_Y90), "roof", require_connected=True)
    world.try_place("3069b", 71, world.catalog.place_bottom_at("3069b", 70.0, y_apex - 48.0, 0.0, ROT_Y90), "roof", require_connected=True)
    for x_r in (-100.0, -60.0, -20.0, 20.0, 100.0):
        world.try_place("3068b", roof, world.catalog.place_bottom_at("3068b", x_r, y_apex, 0.0, ROT_Y0), "roof", require_connected=True)
    world.try_place("3069b", roof, world.catalog.place_bottom_at("3069b", 50.0, y_apex, 0.0, ROT_Y90), "roof", require_connected=True)

    world.prune_disconnected(protected_regions={"foundation"})
    lo, hi = world.world_bbox_all()
    tris = box_triangles(tuple(lo), tuple(hi))
    tgt = DesignTarget(
        title=prompt or "Architectural Cottage",
        prompt=prompt or "Architectural Cottage",
        domain="architecture",
        symmetric_x=True,
        palette={"primary": wall, "secondary": trim, "accent": roof, "glass": glass},
        bbox_lo=lo,
        bbox_hi=hi,
        triangles=tris,
        tri_normals=compute_triangle_normals(tris),
        tri_colors=np.full(len(tris), wall, dtype=np.int32),
        tri_zones=np.zeros(len(tris), dtype=np.int32),
        zone_names=["building"],
    )
    tgt.build_views(cell=3.0)
    return tgt
