"""Compile a typed VehicleProgram (.vprog) into connector-synthesized Features.

Every coachwork idiom is orthogonal, parameterized, and compiled onto the
Speed Champions (`65634`) coordinate frame (-Y up, -Z front, +X right;
1 stud = 20 LDU, 1 plate = 8 LDU). Bilateral mirroring uses the exact handed
twin and local reflection-plane catalog shared with native `bmcore`.
"""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
from typing import Any

from vehicle_builder.program import CallStmt, ProgramError, VehicleProgram
from vehicle_builder.sculpt import (
    build_aero_detail,
    build_fastback_tail,
    build_hood_sculpt,
    build_side_sculpt,
    has_deep_center_fascia,
    layer2_fascia_segments,
)
from vehicle_builder.spec import (
    Brief,
    ChoiceFeature,
    ChoiceOption,
    Fascia,
    FasciaSegment,
    Feature,
    Fixed,
    IDENTITY,
    Panel,
    Placement,
    Rotation,
)
from vehicle_builder.synthesis import multiply

REPO_ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = REPO_ROOT / "native" / "data" / "car8" / "catalog.json"

# Standard orthogonal rotations in LDraw (-Y up, -Z front, +X right)
R0: Rotation = (1, 0, 0, 0, 1, 0, 0, 0, 1)
R1: Rotation = (0, 0, 1, 0, 1, 0, -1, 0, 0)     # +90° about Y
R2: Rotation = (-1, 0, 0, 0, 1, 0, 0, 0, -1)    # 180° about Y
R3: Rotation = (0, 0, -1, 0, 1, 0, 1, 0, 0)     # -90° about Y

# SNOT side-door frames (studs pointing +X right or -X left)
RIGHT_SIDE: Rotation = (0, -1, 0, 0, 0, -1, 1, 0, 0)
LEFT_SIDE: Rotation = (0, 1, 0, 0, 0, -1, -1, 0, 0)
RIGHT_SWEEP: Rotation = (0, -1, 0, 1, 0, 0, 0, 0, 1)  # 11477 curved door ramp facing +X

WORLD_MIRROR_X: Rotation = (-1, 0, 0, 0, 1, 0, 0, 0, 1)
LOCAL_REFLECTIONS: dict[str, Rotation] = {
    "x": (-1, 0, 0, 0, 1, 0, 0, 0, 1),
    "z": (1, 0, 0, 0, 1, 0, 0, 0, -1),
    "xz": (0, 0, 1, 0, 1, 0, 1, 0, 0),
    "-xz": (0, 0, -1, 0, 1, 0, -1, 0, 0),
}


@lru_cache(maxsize=1)
def _mirror_catalog() -> tuple[dict[str, str], dict[str, str]]:
    data = json.loads(CATALOG_PATH.read_text())
    twins: dict[str, str] = {}
    for a, b in data.get("mirror", ()):
        twins[a] = b
        twins[b] = a
    planes: dict[str, str] = dict(data.get("plane", {}))
    return twins, planes


def mirror_placement(piece: Placement) -> Placement | None:
    """Mirror a right-side placement across X=0 matching native bmcore::Builder::mirrorX."""
    twins, planes = _mirror_catalog()
    twin = twins.get(piece.part)
    if twin is None and piece.position[0] == 0:
        return None
    plane_name = planes.get(piece.part, "x")
    flip = LOCAL_REFLECTIONS[plane_name]
    rot = multiply(multiply(WORLD_MIRROR_X, piece.rotation), flip)
    pos = (-piece.position[0], piece.position[1], piece.position[2])
    return Placement(twin or piece.part, piece.colour, pos, rot)


def mirror_pieces(pieces: list[Placement] | tuple[Placement, ...]) -> tuple[Placement, ...]:
    """Emit original placements plus their exact X=0 mirrored partners."""
    out: list[Placement] = list(pieces)
    for piece in pieces:
        mirrored = mirror_placement(piece)
        if mirrored is not None:
            out.append(mirrored)
    return tuple(out)


def _fascia_segments(
    pattern: str,
    face_style: str,
    colour: int,
    flank_colour: int,
    accent_colour: int,
    trim_colour: int,
) -> tuple[FasciaSegment, ...]:
    """Expand a semantic fascia pattern into an 8-stud multi-segment layout."""
    l2 = layer2_fascia_segments(pattern, face_style, colour, flank_colour, accent_colour, trim_colour)
    if l2 is not None:
        return l2
    grille = ("2412b",) if face_style == "ribbed" else ("3069b", "2431") if face_style == "smooth" else ("2412b", "3069b")
    smooth = ("3069b", "3070b", "2431")
    round_lamp = ("6141",)
    blade_lamp = ("3069b", "3070b")
    tile_1 = ("3070b",)

    match pattern:
        case "grille_4_cheeks_2":
            return (
                FasciaSegment(2, smooth, flank_colour),
                FasciaSegment(4, grille, colour),
                FasciaSegment(2, smooth, flank_colour),
            )
        case "grille_4_lamps_2":
            return (
                FasciaSegment(2, blade_lamp, flank_colour),
                FasciaSegment(4, grille, colour),
                FasciaSegment(2, blade_lamp, flank_colour),
            )
        case "grille_4_lamp_turn":
            return (
                FasciaSegment(1, tile_1, accent_colour),
                FasciaSegment(1, tile_1, flank_colour),
                FasciaSegment(4, grille, colour),
                FasciaSegment(1, tile_1, flank_colour),
                FasciaSegment(1, tile_1, accent_colour),
            )
        case "split_grille_quad_lamps":
            return (
                FasciaSegment(1, round_lamp, flank_colour),
                FasciaSegment(1, round_lamp, flank_colour),
                FasciaSegment(1, tile_1, colour),
                FasciaSegment(2, smooth, accent_colour),
                FasciaSegment(1, tile_1, colour),
                FasciaSegment(1, round_lamp, flank_colour),
                FasciaSegment(1, round_lamp, flank_colour),
            )
        case "wide_grille_6_vents_1":
            return (
                FasciaSegment(1, tile_1, flank_colour),
                FasciaSegment(6, grille, colour),
                FasciaSegment(1, tile_1, flank_colour),
            )
        case "full_bar":
            return (FasciaSegment(8, smooth, colour),)
        case "taillight_bar":
            return (
                FasciaSegment(2, blade_lamp, flank_colour),
                FasciaSegment(4, smooth, colour),
                FasciaSegment(2, blade_lamp, flank_colour),
            )
        case "taillight_quad":
            return (
                FasciaSegment(1, round_lamp, flank_colour),
                FasciaSegment(1, round_lamp, flank_colour),
                FasciaSegment(4, grille, trim_colour),
                FasciaSegment(1, round_lamp, flank_colour),
                FasciaSegment(1, round_lamp, flank_colour),
            )
        case "diffuser_4_lamps_2":
            return (
                FasciaSegment(2, smooth, flank_colour),
                FasciaSegment(4, grille, colour),
                FasciaSegment(2, smooth, flank_colour),
            )
        case "bumper_chrome_6":
            return (
                FasciaSegment(1, round_lamp, flank_colour),
                FasciaSegment(6, smooth, colour),
                FasciaSegment(1, round_lamp, flank_colour),
            )
        case _:
            raise ValueError(f"unsupported fascia pattern {pattern!r}")


def compile_program(program: VehicleProgram) -> Brief:
    """Compile a validated VehicleProgram AST into a Brief for native synthesis."""
    pal = program.palette

    def col(role: str, fallback: str = "primary") -> int:
        return pal[role] if role in pal else pal[fallback]

    def place(part: str, x: int, y: int, z: int, colour: int, rot: Rotation = R0) -> Placement:
        return Placement(part, colour, (x, y, z), rot)

    def make_panel(name: str, x: int, y: int, z: int, w: int, d: int, colour: int,
                   finish: str = "tile", rot: Rotation = R0) -> Panel:
        return Panel(name, (x, y, z), (w, d), colour, finish, rot)

    # Index declarations to resolve coupled interface heights across adjacent zones.
    calls_by_key: dict[str, CallStmt] = {}
    surface_ribs: list[CallStmt] = []
    for call in program.calls:
        if call.idiom == "surface_rib":
            surface_ribs.append(call)
            continue
        if call.idiom in ("underbody", "fender_arch"):
            key = f"{call.idiom}_{call.args['end']}"
        elif call.idiom == "fascia":
            key = f"fascia_{call.args['end']}_{call.args['tier']}"
        elif call.idiom == "deck":
            key = f"deck_{call.args['zone']}"
        else:
            key = call.idiom
        if key in calls_by_key:
            raise ProgramError(f"duplicate declaration for {key}", source=program.source, line=call.line)
        calls_by_key[key] = call

    hood_call = calls_by_key.get("deck_hood")
    rear_call = calls_by_key.get("deck_rear")
    gh_call = calls_by_key.get("greenhouse")
    cockpit_call = calls_by_key.get("cockpit")
    wing_call = calls_by_key.get("aero_wing")
    hood_detail_call = calls_by_key.get("hood_detail")
    side_call = calls_by_key.get("side_body")
    side_sculpt_call = calls_by_key.get("side_sculpt")
    hood_sculpt_call = calls_by_key.get("hood_sculpt")
    fastback_call = calls_by_key.get("fastback_tail")
    aero_detail_call = calls_by_key.get("aero_detail")

    side_sculpt_style = side_sculpt_call.args["style"] if side_sculpt_call else "none"
    shoulder_detail = side_sculpt_call.args["shoulder_detail"] if side_sculpt_call else "none"
    hood_sculpt_style = hood_sculpt_call.args["style"] if hood_sculpt_call else "none"
    fastback_style = fastback_call.args["style"] if fastback_call else "none"

    hood_plates = hood_call.args["height_plates"] if hood_call else 4
    rear_plates = rear_call.args["height_plates"] if rear_call else 5
    hood_profile = hood_call.args["profile"] if hood_call else "flat_tile"
    rear_profile = rear_call.args["profile"] if rear_call else "flat_tile"
    gh_style = gh_call.args["style"] if gh_call else "canopy_gt"

    front_low = calls_by_key.get("fascia_front_low")
    front_high = calls_by_key.get("fascia_front_high")
    rear_low = calls_by_key.get("fascia_rear_low")
    rear_high = calls_by_key.get("fascia_rear_high")
    front_deep_center = has_deep_center_fascia(front_low.args["pattern"] if front_low else None)
    rear_deep_center = has_deep_center_fascia(rear_low.args["pattern"] if rear_low else None)

    # Sanity checks between coupled zones (compile-time interface type errors!)
    if front_high and hood_plates < 5:
        raise ProgramError(
            "fascia(end=front, tier=high) requires deck(zone=hood, height_plates=5) so the upper wall reaches y=-32",
            source=program.source,
            line=front_high.line,
        )
    if rear_high and rear_plates < 5:
        raise ProgramError(
            "fascia(end=rear, tier=high) requires deck(zone=rear, height_plates=5) so the upper wall reaches y=-32",
            source=program.source,
            line=rear_high.line,
        )

    front_low_recess = front_low.args["recess"] if front_low else "flush"
    rear_low_recess = rear_low.args["recess"] if rear_low else "flush"

    features: list[Feature] = []
    primary = pal["primary"]
    trim = pal["trim"]
    structure = pal["structure"]
    interior = pal["interior"]
    glass = pal["glass"]

    # Precompute Layer 2 aero detail overrides (if declared)
    aero_feats: list[Feature] = []
    ov_front_lip = False
    ov_rear_lip = False
    if aero_detail_call:
        aero_feats, ov_front_lip, ov_rear_lip = build_aero_detail(
            aero_detail_call.args["front_canards"],
            aero_detail_call.args["rear_diffuser"],
            col(aero_detail_call.args["colour"]),
            col(aero_detail_call.args["accent_colour"]),
            mirror_pieces,
        )

    # ------------------------------------------------------------------
    # 1. Underbody foundations (front & rear platforms, splitters, corners)
    # ------------------------------------------------------------------
    def emit_underbody(end: str) -> None:
        call = calls_by_key.get(f"underbody_{end}")
        direction = -1 if end == "front" else 1
        splitter = call.args["splitter"] if call else "flush"
        exhaust = call.args["exhaust"] if call else "none"
        u_col = col(call.args["colour"]) if call else trim
        a_col = col(call.args["accent_colour"]) if call else trim

        z_plat = 120 * direction
        z_row = 170 * direction
        z_tip = 190 * direction
        z_split = 180 * direction
        z_corner = 160 * direction

        # Core 4x6 platform on 65634 nose/tail studs (top y=0)
        base_pieces: list[Placement] = [place("3032", 0, 0, z_plat, u_col, R1)]

        # Lower under-chin plate (y=8..16)
        if splitter == "flush":
            # Flush 1x8 underside tie bar (no protruding lip past z=±180!)
            features.append(Fixed(f"{end}_platform", tuple(base_pieces)))
            features.append(make_panel(f"{end}_underbar", -70, 16, z_row, 8, 1, u_col, "plate"))
        else:
            # 2x8 splitter/diffuser plate projecting 1 stud to z=±200
            base_pieces.append(place("3034", 0, 8, z_split, u_col, R0))
            features.append(Fixed(f"{end}_platform", tuple(base_pieces)))

        # Outer 2x2 corner plates (x=±60, y=0..8, z=±160) give full 8-wide carrier anchors at z=±170
        features.append(
            Fixed(
                f"{end}_corners",
                mirror_pieces([place("3022", 60, 0, z_corner, primary, R0)]),
            )
        )

        # Layer 2 aero detail override on z=±190 if active
        if end == "front" and ov_front_lip and splitter != "flush":
            features.extend(f for f in aero_feats if f.name == "aero_front_canards")
            return
        if end == "rear" and ov_rear_lip and splitter != "flush":
            features.extend(f for f in aero_feats if f.name == "aero_rear_diffuser")
            return

        # Splitter / diffuser lip finish on z=±190 (top y=8)
        if splitter == "protruding":
            features.append(make_panel(f"{end}_lip_mid", -30, 8, z_tip, 4, 1, u_col, "tile"))
            tip_rot = R0 if direction == -1 else R2
            features.append(
                ChoiceFeature(
                    f"{end}_lip_tips",
                    (
                        ChoiceOption("wedge", mirror_pieces([place("5091", 60, 0, z_tip, u_col, tip_rot)]), 0),
                        ChoiceOption("tile", mirror_pieces([place("3069b", 60, 0, z_tip, u_col, R0)]), 1),
                    ),
                )
            )
        elif splitter == "wedge":
            features.append(make_panel(f"{end}_lip_mid", -30, 8, z_tip, 4, 1, primary, "tile"))
            features.append(
                ChoiceFeature(
                    f"{end}_lip_tips",
                    (
                        ChoiceOption("wedge", mirror_pieces([place("5091", 60, 0, z_tip, primary, R0 if direction == -1 else R2)]), 0),
                        ChoiceOption("tile", mirror_pieces([place("3069b", 60, 0, z_tip, primary, R0)]), 1),
                    ),
                )
            )
        elif splitter == "bumper_bar":
            features.append(make_panel(f"{end}_bumper_bar", -70, 8, z_tip, 8, 1, a_col, "tile"))
        elif splitter == "twin_prong":
            features.append(make_panel(f"{end}_lip_mid", -30, 8, z_tip, 4, 1, a_col, "tile"))
            features.append(
                Fixed(
                    f"{end}_prongs",
                    mirror_pieces([place("3069b", 60, 0, z_tip, primary, R0)]),
                )
            )
        elif splitter in ("finned", "stepped"):
            features.append(
                Fixed(
                    f"{end}_diffuser_fins",
                    mirror_pieces([
                        place("2412b", 20, 0, z_tip, u_col, R0),
                        place("3069b", 60, 0, z_tip, a_col, R0),
                    ]),
                )
            )

    emit_underbody("front")
    emit_underbody("rear")

    # ------------------------------------------------------------------
    # 2. Lower SNOT Fascias (native connector-synthesized!)
    # ------------------------------------------------------------------
    def emit_fascia(call: CallStmt, y_base: int) -> None:
        end = call.args["end"]
        tier = call.args["tier"]
        direction = -1 if end == "front" else 1
        z_anchor = 170 * direction
        recess = call.args["recess"]
        # Connector-derived vertical plane targets:
        #   tier=low,  recess=flush -> 99780/36840 on y=0:  tile origin (y=-10, z=±192)
        #   tier=low,  recess=mid   -> 87087/11211 on y=0:  tile origin (y=-14, z=±188)
        #   tier=low,  recess=deep  -> 4070 on y=0:         tile origin (y=-14, z=±184)
        #   tier=high, recess=flush -> 99781/36841 on y=-32: tile origin (y=-30, z=±192)
        if tier == "low":
            if recess in ("flush", "tiered"):
                target = (-10, 192 * direction)
            elif recess == "mid":
                target = (-14, 188 * direction)
            else:
                target = (-14, 184 * direction)
        else:
            target = (-30, 192 * direction)

        rear_ub = calls_by_key.get("underbody_rear")
        rear_exhaust = rear_ub.args["exhaust"] if rear_ub else "none"
        rear_ex_col = col(rear_ub.args["accent_colour"]) if rear_ub else structure
        is_l2_rear = call.args["pattern"] in ("r8_rear_vents", "countach_tail_cluster")
        if end == "rear" and tier == "low" and rear_exhaust != "none" and not is_l2_rear:
            grille = ("2412b",) if call.args["face_style"] == "ribbed" else ("3069b",)
            if rear_exhaust == "quad_round":
                segs = (
                    FasciaSegment(1, ("85861",), rear_ex_col),
                    FasciaSegment(1, ("85861",), rear_ex_col),
                    FasciaSegment(4, grille, col(call.args["colour"])),
                    FasciaSegment(1, ("85861",), rear_ex_col),
                    FasciaSegment(1, ("85861",), rear_ex_col),
                )
            elif rear_exhaust == "dual_round":
                segs = (
                    FasciaSegment(1, ("85861",), rear_ex_col),
                    FasciaSegment(6, grille, col(call.args["colour"])),
                    FasciaSegment(1, ("85861",), rear_ex_col),
                )
            else:  # center_twin
                segs = (
                    FasciaSegment(3, ("3069b", "3070b", "63864"), col(call.args["flank_colour"])),
                    FasciaSegment(1, ("85861",), rear_ex_col),
                    FasciaSegment(1, ("85861",), rear_ex_col),
                    FasciaSegment(3, ("3069b", "3070b", "63864"), col(call.args["flank_colour"])),
                )
        else:
            segs = _fascia_segments(
                call.args["pattern"],
                call.args["face_style"],
                col(call.args["colour"]),
                col(call.args["flank_colour"]),
                col(call.args["accent_colour"]),
                trim,
            )
        features.append(
            Fascia(
                name=f"fascia_{end}_{tier}",
                first=(-70, y_base, z_anchor),
                width=8,
                direction=direction,
                surface=("3069b", "2412b", "3070b"),
                colour=col(call.args["colour"]),
                carrier_colour=col(call.args["carrier_colour"]),
                target=target,
                tolerance=(call.args["tol_y"], call.args["tol_z"]),
                segments=segs,
            )
        )

    if front_low:
        emit_fascia(front_low, y_base=0)
    if rear_low:
        emit_fascia(rear_low, y_base=0)

    # ------------------------------------------------------------------
    # 3. Front Nose Structural Core & Hood Deck
    # ------------------------------------------------------------------
    hood_colour = col(hood_call.args["colour"]) if hood_call else primary
    hood_accent = col(hood_call.args["accent_colour"]) if hood_call else col("secondary")
    hood_livery = hood_call.args["livery"] if hood_call else "solid"
    hood_vent = hood_call.args["vent"] if hood_call else "none"

    # Low fascia carrier top Y at z=-170
    front_carrier_top = -8 if (front_low is None or front_low_recess == "flush") else -24

    # Center nose core z=-150..-90 (4x4): rise from y=0 to y=-16
    features.append(make_panel("nose_core_1", -30, 0, -150, 4, 4, structure, "plate"))
    features.append(make_panel("nose_core_2", -30, -8, -150, 4, 4, structure, "plate"))

    # Lock front mudguard inner ears (x=±50, y=-16, z=-130) into nose core!
    features.append(make_panel("front_ear_span_1", -50, -16, -130, 6, 1, structure, "plate"))

    # Outer front cheeks behind headlights (x=±50..±70, z=-150) rising from y=0 to y=-16
    features.append(
        Fixed(
            "front_cheeks_low",
            mirror_pieces([
                place("3023", 60, -8, -150, primary, R0),
                place("3023", 60, -16, -150, primary, R0),
            ]),
        )
    )

    # Front nose beam at z=-170 above low fascia carriers
    if front_deep_center:
        # Center x=-30..+30 is already occupied by deep 4070 bricks (y=0..-24).
        # Bring outer 2+2 cheeks (x=±50,±70) up from y=-8 to y=-24 so the entire 8-wide row levels at y=-24!
        features.append(
            Fixed(
                "front_outer_risers",
                mirror_pieces([
                    place("3023", 60, -16, -170, primary, R0),
                    place("3023", 60, -24, -170, primary, R0),
                ]),
            )
        )
    elif front_carrier_top == -8:
        features.append(make_panel("front_beam_1", -70, -8, -170, 8, 1, primary, "plate"))

    # Build remaining structural layers up to hood_sub_y = -8 * (hood_plates - 1)
    hood_sub_y = -8 * (hood_plates - 1)
    if hood_plates >= 4:
        # Rise z=-170..-150 (8-wide) and z=-110..-90 (4-wide) from y=-16 to y=-24
        if front_deep_center or front_carrier_top <= -24:
            features.append(make_panel("front_wall_2_back", -70, -16, -150, 8, 1, primary, "plate"))
        else:
            features.append(make_panel("front_wall_2", -70, -16, -170, 8, 2, primary, "plate"))
        features.append(make_panel("front_ear_span_2", -50, -24, -130, 6, 1, structure, "plate"))
        features.append(make_panel("hood_back_core_1", -30, -16, -110, 4, 2, structure, "plate"))

    if hood_plates >= 5:
        # Rise z=-170..-150 (8-wide) from y=-24 to y=-32, and z=-110..-90 to y=-32
        features.append(make_panel("front_wall_3", -70, -24, -170, 8, 2, primary, "plate"))
        if hood_sculpt_style != "dtm_chevron":
            features.append(make_panel("hood_mid_deck", -30, -32, -130, 4, 1, hood_colour, "plate"))
        features.append(make_panel("hood_back_core_2", -30, -24, -110, 4, 2, structure, "plate"))
        if front_high:
            # High fascia occupies z=-170 on y=-32 -> top y=-40; fill z=-150 behind it to y=-32 -> -40
            emit_fascia(front_high, y_base=-32)
            if hood_sculpt_style != "dtm_chevron":
                features.append(make_panel("hood_front_sub", -30, -32, -150, 4, 1, hood_colour, "plate"))
            features.append(
                Fixed("front_fender_sub", mirror_pieces([place("3023", 60, -40, -150, primary, R0)]))
            )
            if hood_sculpt_style != "dtm_chevron":
                features.append(make_panel("hood_back_sub", -30, -32, -110, 4, 2, hood_colour, "plate"))
        else:
            features.append(make_panel("front_wall_4", -70, -32, -170, 8, 2, hood_colour, "plate"))
            if hood_sculpt_style != "dtm_chevron":
                features.append(make_panel("hood_back_sub", -30, -32, -110, 4, 2, hood_colour, "plate"))

    # Upper visible hood skin (at y = -8 * hood_plates, i.e. placed on hood_sub_y)
    # Center hood spans x=-30..+30 (4 studs), z=-170..-90 (5 studs)
    # Wait: if hood_plates == 5, base studs are at y=-40 (from front_high / front_wall_4 / hood_mid_deck / hood_back_sub)!
    # Let's track exact hood_skin_stud_y:
    #   hood_plates=3: z=-170 has y=-16, z=-150..-90 has y=-16 (with ear_span_1 at z=-130 y=-24 -> wait!)
    #   HOLD ON! Look closely at ear_span_1!
    #   Mudguard inner ear stud is at y=-16 (x=±50, z=-130). Putting a plate ON y=-16 makes its top y=-24!
    #   So at z=-130, y=-16..-24 is occupied by ear_span_1!
    #   Therefore: for hood_plates=3 (low wedge!), z=-150..-90 top studs are at y=-24 (matching ear_span_1!),
    #   while z=-170 drops down 1 plate to y=-16 -> perfect wedge drop nose!
    # Let's make every single layer 100% consistent:
    if hood_plates == 3:
        # Rise z=-150 and z=-110..-90 to y=-24 (flush with ear_span_1 at z=-130!)
        features.append(make_panel("hood_low_sub_f", -30, -16, -150, 4, 1, hood_colour, "plate"))
        features.append(make_panel("hood_low_sub_b", -30, -16, -110, 4, 2, hood_colour, "plate"))
        features.append(
            Fixed("front_cheeks_mid", mirror_pieces([place("3023", 60, -24, -150, primary, R0)]))
        )
        # Visible nose brow: 11477 curved slopes sweeping down from z=-150 (y=-24) to z=-170 (y=-16)!
        # Check 11477 connectors: F at (0,0,-10) and (0,-8,10), bb y=[-16,0], z=[-20,20]!
        # Placing 11477 at (x, -16, -160) with R0:
        #   front F at (x, -16, -170) -> mates to front_beam_1 top y=-16!
        #   rear  F at (x, -24, -150) -> mates to hood_low_sub_f top y=-24!
        #   sloping curved top goes smoothly from y=-16 at front (z=-180) up to y=-32 at z=-140!!
        brow_pieces: list[Placement] = []
        if hood_profile == "wedge_drop":
            for x in (10, 30, 50, 70):
                c_use = hood_accent if (hood_livery == "center_stripe" and x == 10) else (hood_colour if x <= 30 else primary)
                brow_pieces.append(place("11477", x, -16, -160, c_use, R0))
        else:
            for x in (10, 30):
                c_use = hood_accent if (hood_livery == "center_stripe" and x == 10) else hood_colour
                brow_pieces.append(place("11477", x, -16, -160, c_use, R0))
            brow_pieces.append(place("15068", 60, -16, -160, primary, R0))
        features.append(Fixed("hood_wedge_brow", mirror_pieces(brow_pieces)))
        # Center hood rear tiles (z=-130..-90 on y=-24 -> top y=-32)
        if hood_livery == "center_stripe":
            features.append(make_panel("hood_skin_l", -30, -24, -130, 1, 3, hood_colour, "tile"))
            features.append(make_panel("hood_skin_m", -10, -24, -130, 2, 3, hood_accent, "tile"))
            features.append(make_panel("hood_skin_r", 30, -24, -130, 1, 3, hood_colour, "tile"))
        else:
            features.append(make_panel("hood_skin", -30, -24, -130, 4, 3, hood_colour, "tile"))
        hood_surface_y = -32
        hood_cowl_y = -24
    elif hood_plates == 4:
        # Bring z=-150 and z=-110..-90 up to y=-32 too, while z=-170 stays at y=-24!
        features.append(make_panel("hood_4_sub_f", -30, -24, -150, 4, 1, hood_colour, "plate"))
        features.append(make_panel("hood_4_sub_b", -30, -24, -110, 4, 2, hood_colour, "plate"))
        features.append(
            Fixed("front_cheeks_4", mirror_pieces([place("3023", 60, -32, -150, primary, R0)]))
        )
        if hood_sculpt_call and hood_sculpt_style in ("countach_wedge", "r8_sculpted"):
            features.extend(
                build_hood_sculpt(
                    hood_sculpt_style,
                    hood_plates,
                    col(hood_sculpt_call.args["colour"]),
                    col(hood_sculpt_call.args["secondary_colour"]),
                    col(hood_sculpt_call.args["accent_colour"]),
                    col(hood_sculpt_call.args["lamp_colour"]),
                    trim,
                    mirror_pieces,
                )
            )
            hood_surface_y = -40
            hood_cowl_y = -32
        else:
            # Front nose brow (z=-170..-150): steps smoothly from y=-24 (z=-170) to y=-32 (z=-150), top y=-40!
            brow_pieces = []
            if hood_profile in ("wedge_drop", "curved_fastback"):
                for x in (10, 30, 50, 70):
                    c_use = hood_accent if (hood_livery == "center_stripe" and x == 10) else (hood_colour if x <= 30 else primary)
                    brow_pieces.append(place("11477", x, -24, -160, c_use, R0))
            elif hood_profile == "power_dome":
                for x in (10, 30):
                    c_use = hood_accent if (hood_livery == "center_stripe" and x == 10) else hood_colour
                    brow_pieces.append(place("11477", x, -24, -160, c_use, R0))
                brow_pieces.append(place("15068", 60, -24, -160, primary, R0))
            else:
                # Flat nose brow: add 1 plate at z=-170 (y=-24 -> -32) and tile flat at y=-40
                features.append(make_panel("hood_4_nose_lift", -70, -24, -170, 8, 1, hood_colour, "plate"))
                if hood_livery == "center_stripe":
                    features.append(make_panel("hood_nose_l", -30, -32, -170, 1, 2, hood_colour, "tile"))
                    features.append(make_panel("hood_nose_m", -10, -32, -170, 2, 2, hood_accent, "tile"))
                    features.append(make_panel("hood_nose_r", 30, -32, -170, 1, 2, hood_colour, "tile"))
                else:
                    features.append(make_panel("hood_nose_flat", -30, -32, -170, 4, 2, hood_colour, "tile"))
                brow_pieces.append(place("3068b", 60, -40, -160, primary, R0))
            if brow_pieces:
                features.append(Fixed("hood_4_brow", mirror_pieces(brow_pieces)))

            # Center hood skin z=-130..-90 on y=-32 -> top y=-40
            if hood_livery == "center_stripe":
                features.append(make_panel("hood_skin_l", -30, -32, -130, 1, 3, hood_colour, "tile"))
                features.append(make_panel("hood_skin_m", -10, -32, -130, 2, 3, hood_accent, "tile"))
                features.append(make_panel("hood_skin_r", 30, -32, -130, 1, 3, hood_colour, "tile"))
            elif hood_vent == "center_grille":
                features.append(make_panel("hood_skin_f", -30, -32, -130, 4, 2, hood_colour, "tile"))
                features.append(
                    Fixed(
                        "hood_vent_row",
                        (
                            place("2412b", 0, -40, -90, trim, R0),
                            *mirror_pieces([place("3070b", 30, -40, -90, hood_colour, R0)]),
                        ),
                    )
                )
            elif hood_vent == "twin_vents":
                features.append(make_panel("hood_skin_mid", -10, -32, -130, 2, 3, hood_colour, "tile"))
                features.append(
                    Fixed(
                        "hood_twin_vents",
                        mirror_pieces([
                            place("2412b", 30, -40, -120, trim, R1),
                            place("3070b", 30, -40, -90, hood_colour, R0),
                        ]),
                    )
                )
            else:
                features.append(make_panel("hood_skin", -30, -32, -130, 4, 3, hood_colour, "tile"))
            hood_surface_y = -40
            hood_cowl_y = -32
    else:
        # hood_plates == 5: tall upright GT / muscle / classic nose (top studs at y=-40, tiles to y=-48)
        if hood_sculpt_call and hood_sculpt_style == "dtm_chevron":
            features.extend(
                build_hood_sculpt(
                    hood_sculpt_style,
                    hood_plates,
                    col(hood_sculpt_call.args["colour"]),
                    col(hood_sculpt_call.args["secondary_colour"]),
                    col(hood_sculpt_call.args["accent_colour"]),
                    col(hood_sculpt_call.args["lamp_colour"]),
                    trim,
                    mirror_pieces,
                )
            )
            hood_surface_y = -48
            hood_cowl_y = -40
        else:
            features.append(
                Fixed("front_fender_caps_5", mirror_pieces([place("3068b", 60, -48, -160, primary, R0)]))
            )
            # Center hood skin z=-170..-90 (4x5) on y=-40 -> top y=-48
            if hood_livery == "center_stripe":
                features.append(make_panel("hood_skin_l", -30, -40, -170, 1, 5, hood_colour, "tile"))
                features.append(make_panel("hood_skin_m", -10, -40, -170, 2, 5, hood_accent, "tile"))
                features.append(make_panel("hood_skin_r", 30, -40, -170, 1, 5, hood_colour, "tile"))
            elif hood_vent == "center_grille":
                features.append(make_panel("hood_skin_f", -30, -40, -170, 4, 4, hood_colour, "tile"))
                features.append(
                    Fixed(
                        "hood_vent_row",
                        (
                            place("2412b", 0, -48, -90, trim, R0),
                            *mirror_pieces([place("3070b", 30, -48, -90, hood_colour, R0)]),
                        ),
                    )
                )
            else:
                features.append(make_panel("hood_skin", -30, -40, -170, 4, 5, hood_colour, "tile"))
            hood_surface_y = -48
            hood_cowl_y = -40

    # Optional hood_detail (scoop / bulge / pop-up pods) — sits cleanly on hood_surface_y!
    # Wait: hood_skin is tiled, so to mount hood_detail with legal studs, swap the center 2x2 tile area
    # to a plate when a raised hood_detail is requested!
    if hood_detail_call and hood_detail_call.args["style"] != "none":
        hd_style = hood_detail_call.args["style"]
        hd_col = col(hood_detail_call.args["colour"])
        hd_acc = col(hood_detail_call.args["accent_colour"])
        if hd_style == "muscle_scoop":
            # Replace solid hood_skin with plate base + flanking tiles + raised 2x2 sloped scoop at z=-130..-110
            sub_y = hood_surface_y + 8  # stud plane under tiles
            if features and features[-1].name == "hood_skin":
                z_start = -170 if hood_plates == 5 else -130
                depth = 5 if hood_plates == 5 else 3
                features.pop()
                features.append(make_panel("hood_skin_l", -30, sub_y, z_start, 1, depth, hood_colour, "tile"))
                features.append(make_panel("hood_skin_r", 30, sub_y, z_start, 1, depth, hood_colour, "tile"))
                if hood_plates == 5:
                    features.append(make_panel("hood_skin_mid_f", -10, sub_y, -170, 2, 2, hood_colour, "tile"))
                features.append(make_panel("hood_scoop_pad", -10, sub_y, -130, 2, 2, hood_colour, "plate"))
                features.append(make_panel("hood_skin_mid_b", -10, sub_y, -90, 2, 1, hood_colour, "tile"))
                # Raised intake scoop on hood_scoop_pad (top = hood_surface_y)
                features.append(
                    Fixed(
                        "hood_muscle_scoop",
                        (
                            place("85984", 0, hood_surface_y, -130, hd_col, R0),
                            place("2412b", 0, hood_surface_y - 8, -110, hd_col, R0),
                        ),
                    )
                )
        elif hd_style == "popup_pods":
            # Sleek JDM pop-up headlight pods on outer front corners (x=±60, z=-160)
            if hood_plates == 4:
                # Replace corner 11477/3068b with raised 1x2 slope pop-ups + clear lens strip
                features.append(
                    Fixed(
                        "hood_popup_pods",
                        mirror_pieces([
                            place("3023", 60, -40, -150, hood_colour, R0),
                            place("85984", 60, -40, -150, hd_col, R0),
                        ]),
                    )
                )
        elif hd_style == "power_bulge":
            sub_y = hood_surface_y + 8
            if features and features[-1].name == "hood_skin":
                z_start = -170 if hood_plates == 5 else -130
                depth = 5 if hood_plates == 5 else 3
                features.pop()
                features.append(make_panel("hood_skin_l", -30, sub_y, z_start, 1, depth, hood_colour, "tile"))
                features.append(make_panel("hood_skin_r", 30, sub_y, z_start, 1, depth, hood_colour, "tile"))
                if hood_plates == 5:
                    features.append(make_panel("hood_skin_mid_f", -10, sub_y, -170, 2, 2, hood_colour, "tile"))
                features.append(make_panel("hood_bulge_pad", -10, sub_y, -130, 2, 2, hood_colour, "plate"))
                features.append(make_panel("hood_skin_mid_b", -10, sub_y, -90, 2, 1, hood_colour, "tile"))
                features.append(
                    Fixed(
                        "hood_power_bulge",
                        (
                            place("15068", 0, hood_surface_y, -120, hd_col, R0),
                        ),
                    )
                )

    # ------------------------------------------------------------------
    # 4. Rear Structural Core & Rear Deck / Open Pickup Bed / Wagon Bay
    # ------------------------------------------------------------------
    rear_colour = col(rear_call.args["colour"]) if rear_call else primary
    rear_accent = col(rear_call.args["accent_colour"]) if rear_call else col("secondary")
    rear_livery = rear_call.args["livery"] if rear_call else "solid"
    rear_vent = rear_call.args["vent"] if rear_call else "none"
    rear_carrier_top = -8 if (rear_low is None or rear_low_recess == "flush") else -24

    if rear_profile == "open_bed":
        # Classic pickup / El Camino recessed cargo bed (z=+70..+170)!
        # Outer bed side walls at x=±50..±70 rise cleanly to y=-40; center x=-30..+30 stays low at y=-8!
        features.append(make_panel("bed_floor_sub", -30, 0, 70, 4, 5, trim, "plate"))
        # Slatted cargo bed floor tiles (z=+70..+150 on y=-8 -> top y=-16)
        features.append(make_panel("bed_floor_skin", -30, -8, 70, 4, 4, trim, "tile"))
        # Outer rear cheeks (x=±50..±70, z=+150) rising from y=0 to y=-32
        features.append(
            Fixed(
                "rear_bed_cheeks",
                mirror_pieces([
                    place("3023", 60, -8, 150, primary, R0),
                    place("3023", 60, -16, 150, primary, R0),
                    place("3023", 60, -24, 150, primary, R0),
                    place("3023", 60, -32, 150, primary, R0),
                ]),
            )
        )
        # Rear tailgate wall at z=+170 rising cleanly to y=-32 (and -40 if high fascia)
        if rear_carrier_top == -8:
            features.append(make_panel("tailgate_1", -70, -8, 170, 8, 1, primary, "plate"))
        features.append(make_panel("tailgate_2", -70, -16, 170, 8, 1, primary, "plate"))
        features.append(make_panel("tailgate_3", -70, -24, 170, 8, 1, primary, "plate"))
        if rear_high:
            emit_fascia(rear_high, y_base=-32)
        else:
            features.append(make_panel("tailgate_4", -70, -32, 170, 8, 1, primary, "plate"))
        # Smooth tailgate top rail (x=-70..+70, z=+170 on y=-40 -> top y=-48)
        features.append(make_panel("tailgate_cap", -70, -40, 170, 8, 1, rear_colour, "tile"))
        # Raised bed side rail bridging rear mudguard outer ear (70, -32, 130) to rear cheek (70, -32, 150)!
        features.append(
            Fixed(
                "bed_side_rails",
                mirror_pieces([
                    place("3023", 70, -40, 140, primary, R1),
                    place("3069b", 70, -48, 140, primary, R1),
                    place("3070b", 50, -40, 150, primary, R0),
                ]),
            )
        )
        rear_surface_y = -48
        rear_sub_y = -40
    else:
        # Closed rear deck / fastback / louvered engine deck / wagon cargo bay (z=+90..+170)
        features.append(make_panel("rear_core_1", -30, 0, 90, 4, 4, structure, "plate"))
        features.append(make_panel("rear_core_2", -30, -8, 90, 4, 4, structure, "plate"))
        # Lock rear mudguard inner ears (x=±50, y=-16, z=+130) into rear core!
        features.append(make_panel("rear_ear_span_1", -50, -16, 130, 6, 1, structure, "plate"))
        features.append(
            Fixed(
                "rear_cheeks_low",
                mirror_pieces([
                    place("3023", 60, -8, 150, primary, R0),
                    place("3023", 60, -16, 150, primary, R0),
                ]),
            )
        )
        if rear_deep_center:
            # Center x=-30..+30 at z=+170 already filled by 4070 bricks (y=0..-24); raise outer 2+2 cheeks to y=-24!
            features.append(
                Fixed(
                    "rear_outer_risers",
                    mirror_pieces([
                        place("3023", 60, -16, 170, primary, R0),
                        place("3023", 60, -24, 170, primary, R0),
                    ]),
                )
            )
        elif rear_carrier_top == -8:
            features.append(make_panel("rear_beam_1", -70, -8, 170, 8, 1, primary, "plate"))

        if rear_plates >= 4:
            if rear_deep_center or rear_carrier_top <= -24:
                features.append(make_panel("rear_wall_2_front", -70, -16, 150, 8, 1, primary, "plate"))
            else:
                features.append(make_panel("rear_wall_2", -70, -16, 150, 8, 2, primary, "plate"))
            features.append(make_panel("rear_ear_span_2", -50, -24, 130, 6, 1, structure, "plate"))
            features.append(make_panel("rear_front_core_1", -30, -16, 90, 4, 2, structure, "plate"))

        if rear_plates >= 5:
            features.append(make_panel("rear_wall_3", -70, -24, 150, 8, 2, primary, "plate"))
            features.append(make_panel("rear_mid_deck", -30, -32, 130, 4, 1, rear_colour, "plate"))
            features.append(make_panel("rear_front_core_2", -30, -24, 90, 4, 2, structure, "plate"))
            if rear_high:
                emit_fascia(rear_high, y_base=-32)
                features.append(make_panel("rear_wall_sub", -30, -32, 150, 4, 1, rear_colour, "plate"))
                features.append(
                    Fixed("rear_fender_sub", mirror_pieces([place("3023", 60, -40, 150, primary, R0)]))
                )
            else:
                features.append(make_panel("rear_wall_4", -70, -32, 150, 8, 2, rear_colour, "plate"))
            features.append(make_panel("rear_front_sub", -30, -32, 90, 4, 2, rear_colour, "plate"))
            # Also bridge z=+70 at y=-32 (between firewall z=+50 and rear deck z=+90)
            features.append(make_panel("rear_bridge_1", -30, 0, 70, 4, 1, structure, "plate"))
            features.append(make_panel("rear_bridge_2", -30, -8, 70, 4, 1, structure, "plate"))
            features.append(make_panel("rear_bridge_3", -30, -16, 70, 4, 1, structure, "plate"))
            features.append(make_panel("rear_bridge_4", -30, -24, 70, 4, 1, structure, "plate"))
            features.append(make_panel("rear_bridge_5", -30, -32, 70, 4, 1, rear_colour, "plate"))
            # Rear top deck studs are at y=-40 across x=-30..+30, z=+70..+170 (4x6), and x=±50..±70 at z=+150..+170!
            rear_sub_y = -40
        else:
            # rear_plates == 4: top sub-deck at y=-32
            features.append(make_panel("rear_4_sub_f", -30, -24, 90, 4, 2, rear_colour, "plate"))
            features.append(make_panel("rear_4_sub_b", -30, -24, 150, 4, 2, rear_colour, "plate"))
            features.append(
                Fixed("rear_cheeks_4", mirror_pieces([place("3023", 60, -32, 150, primary, R0)]))
            )
            features.append(make_panel("rear_bridge_1", -30, 0, 70, 4, 1, structure, "plate"))
            features.append(make_panel("rear_bridge_2", -30, -8, 70, 4, 1, structure, "plate"))
            features.append(make_panel("rear_bridge_3", -30, -16, 70, 4, 1, structure, "plate"))
            features.append(make_panel("rear_bridge_4", -30, -24, 70, 4, 1, rear_colour, "plate"))
            rear_sub_y = -32

        # Rear corner caps (x=±60, z=+150..+170) — leave z=+150 open if wagon_estate puts D-pillars there!
        need_wing_mounts = bool(
            (wing_call and wing_call.args["style"] in ("pedestal_gt", "high_countach"))
            or fastback_style == "r8_v10_bay"
        )
        if rear_profile != "wagon_floor":
            if need_wing_mounts:
                # Leave z=+170 outer/mid studs as plates for wing pedestals!
                features.append(
                    Fixed("rear_corner_caps", mirror_pieces([place("3069b", 60, rear_sub_y - 8, 150, primary, R0)]))
                )
            else:
                features.append(
                    Fixed("rear_corner_caps", mirror_pieces([place("3068b", 60, rear_sub_y - 8, 160, primary, R0)]))
                )

        # Rear center deck visible finish (z=+70..+170 on rear_sub_y)
        deck_depth = 5 if need_wing_mounts else 6  # z=+70..+150 (5 studs) or z=+70..+170 (6 studs)

        if fastback_call and fastback_style in ("countach_louvers", "r8_v10_bay"):
            features.extend(
                build_fastback_tail(
                    fastback_style,
                    rear_sub_y,
                    col(fastback_call.args["colour"]),
                    col(fastback_call.args["secondary_colour"]),
                    col(fastback_call.args["accent_colour"]),
                    col(fastback_call.args["glass_colour"]),
                    trim,
                    mirror_pieces,
                )
            )
            rear_surface_y = rear_sub_y - 8
        elif rear_profile == "wagon_floor":
            # Wagon cargo bay center floor (x=-10..+10); outer x=±30 rails carry rear estate side glass!
            features.append(make_panel("wagon_cargo_floor", -10, rear_sub_y, 70, 2, 4, interior, "tile"))
            features.append(make_panel("wagon_tail_lip", -70, rear_sub_y, 170, 8, 1, rear_colour, "tile"))
            rear_surface_y = rear_sub_y - 8
        elif rear_profile == "louvered_deck":
            # Mid-engine supercar louvered engine bay (Countach / R8!)
            features.append(
                Fixed(
                    "rear_louver_deck",
                    (
                        place("2412b", 0, rear_sub_y - 8, 70, trim, R0),
                        place("2412b", 0, rear_sub_y - 8, 90, trim, R0),
                        place("2412b", 0, rear_sub_y - 8, 110, trim, R0),
                        place("2412b", 0, rear_sub_y - 8, 130, trim, R0),
                        *mirror_pieces([
                            place("11477", 30, rear_sub_y, 80, rear_colour, R2),
                            place("11477", 30, rear_sub_y, 120, rear_colour, R2),
                        ]),
                    ),
                )
            )
            if not need_wing_mounts:
                features.append(make_panel("rear_louver_tail", -30, rear_sub_y, 150, 4, 2, rear_colour, "tile"))
            else:
                features.append(make_panel("rear_louver_tail", -30, rear_sub_y, 150, 4, 1, rear_colour, "tile"))
            rear_surface_y = rear_sub_y - 8
        elif rear_profile == "curved_fastback":
            # Swept curved fastback slopes (350Z / DB9!)
            features.append(
                Fixed(
                    "rear_fastback_curves",
                    mirror_pieces([
                        place("15068", 20, rear_sub_y, 80, glass if rear_vent == "louvers" else rear_colour, R2),
                        place("15068", 20, rear_sub_y, 120, rear_colour, R2),
                    ]),
                )
            )
            if not need_wing_mounts:
                features.append(make_panel("rear_fastback_tail", -30, rear_sub_y, 150, 4, 2, rear_colour, "tile"))
            else:
                features.append(make_panel("rear_fastback_tail", -30, rear_sub_y, 150, 4, 1, rear_colour, "tile"))
            rear_surface_y = rear_sub_y - 8
        else:
            # flat_tile / power_dome rear trunk
            if rear_livery == "center_stripe":
                features.append(make_panel("rear_skin_l", -30, rear_sub_y, 70, 1, deck_depth, rear_colour, "tile"))
                features.append(make_panel("rear_skin_m", -10, rear_sub_y, 70, 2, deck_depth, rear_accent, "tile"))
                features.append(make_panel("rear_skin_r", 30, rear_sub_y, 70, 1, deck_depth, rear_colour, "tile"))
            elif rear_livery == "split":
                features.append(make_panel("rear_skin_l", -30, rear_sub_y, 70, 2, deck_depth, rear_colour, "tile"))
                features.append(make_panel("rear_skin_r", 10, rear_sub_y, 70, 2, deck_depth, rear_accent, "tile"))
            else:
                features.append(make_panel("rear_skin", -30, rear_sub_y, 70, 4, deck_depth, rear_colour, "tile"))
            rear_surface_y = rear_sub_y - 8

    # ------------------------------------------------------------------
    # 5. Fender Arches (mirrored! Adapts cleanly to 18974 vs 35789)
    # ------------------------------------------------------------------
    def emit_fender_arch(end: str) -> None:
        call = calls_by_key.get(f"fender_arch_{end}")
        direction = -1 if end == "front" else 1
        profile = call.args["profile"] if call else "curved"
        shoulder = call.args["shoulder"] if call else "flush"
        f_col = col(call.args["colour"]) if call else primary
        z_arch = 100 * direction
        z_inner_ear = 70 * direction
        z_outer_ear = 130 * direction

        # On 35789 mudguards, inner top studs (x=±50, z=±90,±110) are at y=-32 (1 plate below outer y=-40).
        # Add a level shim plate at x=±50, y=-40 when mounting 2-stud-wide crowns (`15068`, `3068b`).
        base_arch: list[Placement] = []
        if program.mudguard == "35789":
            base_arch.append(place("3023", 50, -40, z_arch, f_col, R1))

        # Inner rear/front ear cap at x=±50, y=-16, z=±70 (prevents bare stud peek inside wheel well)
        if not (end == "rear" and rear_profile == "open_bed"):
            base_arch.append(place("3070b", 50, -24, z_inner_ear, f_col, R0))

        # Outer ear riser at x=±70, z=±130 (y=-32 -> -40) so fender flows cleanly into nose/tail!
        if not (end == "rear" and rear_profile == "open_bed"):
            base_arch.append(place("3024", 70, -40, z_outer_ear, f_col, R0))
            base_arch.append(place("3070b", 70, -48, z_outer_ear, f_col, R0))

        # Arch crown geometry (x=50..70, z=±110..±90, sitting on y=-40!)
        # 15068: 2x2 curved slope (low edge at local -Z, tall edge at +Z, F at (-10,0,-10),(10,0,-10),(-10,-8,10),(10,-8,10)!)
        # Wait! Check 15068 connectors from earlier dump:
        #   F at (±10, 0, -10) and (±10, -8, +10) -> Wait: in R0, 15068's step-up is +8 higher at +Z?
        #   Let's check gt_front.car8 line 66!
        #     fenderFront = mate guardFR @70 -40 -110 15068 10 -8 10 r0 primary
        #   WAIT A SECOND! Look at gt_front.car8 line 66:
        #     guardFR stud at (70, -40, -110) mates 15068's (10, -8, 10) -> 15068 origin is at (60, -32, -120)??
        #     NO! In LDraw, 15068 F at (±10, -8, +10) is on the TALL side (+Z), F at (±10, 0, -10) is on the LOW side (-Z)!
        #     WAIT: why did design.py line 65 place `15068` at `(60, -40, -100)` with `IDENTITY`?
        #     Because at (60, -40, -100):
        #       F(±10, 0, -10) -> world (50/70, -40, -110) mates guardFR top studs at z=-110!
        #       F(±10, -8, +10) -> world (50/70, -48, -90) clears guardFR top studs at z=-90 (1 plate above)!
        #     THAT'S WHY design.py line 65 PASSED 100% OF BM GATES!
        #   And for `11477` (1x2 curved slope): F(0, 0, -10) and F(0, -8, +10)!
        #     So placed at (70, -40, -100) with R0 (front) or R2 (rear), it mates cleanly at y=-40!
        crown_rot = R0 if direction == -1 else R2
        if profile == "curved":
            base_arch.append(place("15068", 60, -40, z_arch, f_col, crown_rot))
        elif profile == "haunch_curved":
            # Sweeps UP toward the center/cabin (flipped direction on rear haunch)
            base_arch.append(place("15068", 60, -40, z_arch, f_col, R2 if direction == -1 else R0))
        elif profile == "low_wedge":
            # Flush low-slung crown sitting at y=-48, level with the side beltline!
            base_arch.append(place("3068b", 60, -48, z_arch, f_col, R0))
        elif profile == "crisp_slope":
            # Crisp 30° faceted slopes (85984: 2x1 slope, F at (±10, 0, 0))
            base_arch.append(place("85984", 60, -40, z_arch + 10 * direction, f_col, crown_rot))
            base_arch.append(place("3069b", 60, -48, z_arch - 10 * direction, f_col, R0))
        else:  # boxy_flare
            base_arch.append(place("3068b", 60, -48, z_arch, f_col, R0))

        features.append(Fixed(f"fender_{end}_arch", mirror_pieces(base_arch)))

        # Rear/front shoulder transition tile on mudguard inner-side ear (x=±60, z=±90? No, arch covers z=±110..±90!)
        # Wait: guardFR top studs are z=-110 and z=-90 (2 studs). 15068 covers BOTH z=-110 and z=-90!
        # So the shoulder sits right behind front arch (or ahead of rear arch) on the side beltline / ear if not wagon!
        if shoulder == "chamfer" and end == "front":
            # Optional chamfered fender cheek accent on front outer ear (z=-130) — replaces plain 3070b with 5091/5092!
            # Keep it simple & zero-conflict: we use ChoiceFeature on the front corner brow when applicable.
            pass

    emit_fender_arch("front")
    emit_fender_arch("rear")

    # ------------------------------------------------------------------
    # 6. Side Body (SNOT doors, sills, intakes, backed beltline, wing mirrors)
    # ------------------------------------------------------------------
    sill_style = side_call.args["sill"] if side_call else "flush"
    door_style = side_call.args["door"] if side_call else "curved_sweep"
    intake_style = side_call.args["intake"] if side_call else "none"
    beltline_style = side_call.args["beltline"] if side_call else "backed"
    mirror_style = side_call.args["wing_mirror"] if side_call else "aero"
    door_col = col(side_call.args["door_colour"]) if side_call else primary
    sill_col = col(side_call.args["sill_colour"]) if side_call else trim
    intake_col = col(side_call.args["intake_colour"]) if side_call else trim

    # Side mounting carrier plate on 65634 side studs (x=±64, y=10, z=-50..+50)
    features.append(
        Fixed(
            "side_carriers",
            (
                place("3795", 72, 0, 0, sill_col if sill_style == "contrast_trim" else door_col, RIGHT_SIDE),
                place("3795", -72, 0, 0, sill_col if sill_style == "contrast_trim" else door_col, LEFT_SIDE),
            ),
        )
    )

    short_beltline = False
    l2_shoulder_feats: list[Feature] = []
    if side_sculpt_call and side_sculpt_style != "none":
        l2_side_feats, short_beltline = build_side_sculpt(
            side_sculpt_style,
            shoulder_detail,
            side_sculpt_call.args["rocker_detail"],
            col(side_sculpt_call.args["primary_colour"]),
            col(side_sculpt_call.args["secondary_colour"]),
            col(side_sculpt_call.args["accent_colour"]),
            col(side_sculpt_call.args["trim_colour"]),
            mirror_pieces,
        )
        # Emit flank skin now; defer shoulder pillars/airboxes until after beltline & firewall exist!
        for sf in l2_side_feats:
            if sf.name == "side_sculpt_flank":
                features.append(sf)
            else:
                l2_shoulder_feats.append(sf)
    else:
        # Lower sill (y=+10, z=-50..+50)
        lower_sill_col = sill_col if sill_style in ("contrast_trim", "wide_skirt") else door_col
        features.append(make_panel("right_sill", 72, 10, -50, 6, 1, lower_sill_col, "tile", RIGHT_SIDE))
        features.append(make_panel("left_sill", -72, 10, 50, 6, 1, lower_sill_col, "tile", LEFT_SIDE))

        # Upper SNOT door skin (y=-10, z=-50..+50)
        if intake_style == "front_louver":
            # Recessed front fender extractor grille (z=-50..-30) + sweeping 11477 door ramp (z=-10..+10) + rear door blade (z=+30..+50)!
            right_door = [
                place("2412b", 80, -10, -40, intake_col, RIGHT_SIDE),
                place("11477", 72, -10, 0, door_col, RIGHT_SWEEP),
                place("3069b", 80, -10, 40, door_col, RIGHT_SIDE),
            ]
            features.append(Fixed("side_doors", mirror_pieces(right_door)))
        elif intake_style == "mid_sideblade":
            # Audi R8 signature vertical contrasting sideblade at z=+30..+50!
            right_door = [
                place("3069b", 80, -10, -40, door_col, RIGHT_SIDE),
                place("3069b", 80, -10, 0, door_col, RIGHT_SIDE),
                place("3069b", 80, -10, 40, intake_col, RIGHT_SIDE),
            ]
            features.append(Fixed("side_doors", mirror_pieces(right_door)))
        elif intake_style == "rear_scoop":
            # Countach-style rear intake scoop ahead of rear wheel arch!
            right_door = [
                place("2431", 80, -10, -20, door_col, RIGHT_SIDE),
                place("2412b", 80, -10, 40, intake_col, RIGHT_SIDE),
            ]
            features.append(Fixed("side_doors", mirror_pieces(right_door)))
        elif door_style == "curved_sweep":
            right_door = [
                place("3069b", 80, -10, -40, door_col, RIGHT_SIDE),
                place("11477", 72, -10, 0, door_col, RIGHT_SWEEP),
                place("3069b", 80, -10, 40, door_col, RIGHT_SIDE),
            ]
            features.append(Fixed("side_doors", mirror_pieces(right_door)))
        elif door_style == "two_tone":
            right_door = [
                place("3069b", 80, -10, -40, door_col, RIGHT_SIDE),
                place("2431", 80, -10, 20, intake_col, RIGHT_SIDE),
            ]
            features.append(Fixed("side_doors", mirror_pieces(right_door)))
        else:  # flat_tile
            features.append(make_panel("right_door", 72, -10, -50, 6, 1, door_col, "tile", RIGHT_SIDE))
            features.append(make_panel("left_door", -72, -10, 50, 6, 1, door_col, "tile", LEFT_SIDE))

    # Side beltline (rigidly spans front & rear mudguard outer ears z=-70..+70 at x=±70!)
    beltline_base = [
        place("3024", 70, -40, -70, primary, R0),
        place("3024", 70, -40, 70, primary, R0),
    ]
    if short_beltline:
        # Anchor BOTH ears via a full-length 1x8 plate (`3460`) at y=-40? Wait: earStepF/R are already at y=-40!
        # Connect earStepF (z=-70) & earStepR (z=+70) using a 1x6 plate z=-50..+50 + 6636 tile z=-70..+30 +
        # shoulder airbox locking z=+50..+70 to earStepR (both ends rigidly locked!)
        beltline_top = [place("6636", 70, -48, -20, door_col, R1)]
    else:
        beltline_top = [place("4162", 70, -48, 0, door_col, R1)]

    # Under-beltline reinforcement (z=-50..+50, y=-40) + inward 99781/36841 backing brackets at y=-32
    # (flanges span y=-32..-12 at x=±56: 100% clear of canopies above y=-32 AND seal the beltline seam!).
    beltline_plain = [
        *beltline_base,
        *beltline_top,
        place("3666", 70, -40, 0, door_col, R1),
        place("3666", 70, -32, 0, door_col if intake_style != "mid_sideblade" else intake_col, R1),
    ]
    backed_lower_body = [
        place("99781", 70, -32, -40, door_col, R1),
        place("99781", 70, -32, 0, door_col, R1),
        place("36841", 70, -32, 30, intake_col if intake_style == "mid_sideblade" else door_col, R1),
        place("3024", 70, -32, 50, intake_col if intake_style == "mid_sideblade" else door_col, R0),
    ]
    backed_lower_trim = [
        place("99781", 70, -32, -40, trim, R1),
        place("99781", 70, -32, 0, trim, R1),
        place("36841", 70, -32, 30, trim, R1),
        place("3024", 70, -32, 50, intake_col if intake_style == "mid_sideblade" else door_col, R0),
    ]
    beltline_backed = [
        *beltline_base,
        *beltline_top,
        place("3666", 70, -40, 0, door_col, R1),
        *backed_lower_body,
    ]
    beltline_backed_trim = [
        *beltline_base,
        *beltline_top,
        place("3666", 70, -40, 0, door_col, R1),
        *backed_lower_trim,
    ]
    if mirror_style == "aero":
        # Aero wing mirror on z=-50: 36840 outward bracket + 6141 round cap (radially symmetric, zero pivot fault!)
        upper_with_mirror = [
            *beltline_base,
            *beltline_top,
            place("36840", 70, -40, -50, trim, R3),
            place("6141", 92, -42, -50, door_col, RIGHT_SIDE),
            place("3623", 70, -40, -10, door_col, R1),
            place("3023", 70, -40, 40, intake_col if intake_style == "mid_sideblade" else door_col, R1),
        ]
        beltline_plain = [*upper_with_mirror, place("3666", 70, -32, 0, door_col, R1)]
        beltline_backed = [*upper_with_mirror, *backed_lower_body]
        beltline_backed_trim = [*upper_with_mirror, *backed_lower_trim]
    elif mirror_style == "classic":
        # Classic round-housing wing mirror: 36840 outward bracket + 85861 hollow round housing
        upper_with_mirror = [
            *beltline_base,
            *beltline_top,
            place("36840", 70, -40, -50, trim, R3),
            place("85861", 92, -42, -50, door_col, RIGHT_SIDE),
            place("3623", 70, -40, -10, door_col, R1),
            place("3023", 70, -40, 40, door_col, R1),
        ]
        beltline_plain = [*upper_with_mirror, place("3666", 70, -32, 0, door_col, R1)]
        beltline_backed = [*upper_with_mirror, *backed_lower_body]
        beltline_backed_trim = [*upper_with_mirror, *backed_lower_trim]

    if beltline_style == "backed":
        features.append(
            ChoiceFeature(
                "side_beltline",
                (
                    ChoiceOption("backed_body", mirror_pieces(beltline_backed), 0),
                    ChoiceOption("backed_trim", mirror_pieces(beltline_backed_trim), 1),
                    ChoiceOption("plain", mirror_pieces(beltline_plain), 2),
                ),
            )
        )
    else:
        features.append(Fixed("side_beltline", mirror_pieces(beltline_plain)))

    # ------------------------------------------------------------------
    # 7. Cockpit (cowl, seats, asymmetric steering wheel, corridor-aware dash, firewall)
    # ------------------------------------------------------------------
    drive = cockpit_call.args["drive"] if cockpit_call else "lhd"
    dash_mode = cockpit_call.args["dash"] if cockpit_call else "auto"
    seat_col = col(cockpit_call.args["seat_colour"]) if cockpit_call else interior
    fw_plates = cockpit_call.args["firewall_plates"] if cockpit_call else 5

    # Front cowl riser at z=-70 (y=0 -> -32) supporting ALL windscreens (`65632`, `65633`, `62360`, `92583`)!
    features.append(
        Fixed(
            "cockpit_cowl",
            (
                place("3710", 0, -8, -70, structure, R0),
                place("3010", 0, -32, -70, structure, R0),
            ),
        )
    )

    # Interior seats (mirrored) + steering wheel (asymmetric exception!) + center console
    steer_x = -30 if drive == "lhd" else 30
    cockpit_interior: list[Placement] = [
        *mirror_pieces([place("4079", 30, 8, 0, seat_col, R0)]),
        place("3829c01", steer_x, 8, -30, trim, R0),  # craft gate requires r0 facing +Z driver
        place("3710", 0, 8, 0, trim, R1),
        place("3069b", 0, 0, 20, trim, R1),
        place("54200", 0, 8, -30, structure, R2),
    ]
    features.append(Fixed("cockpit_interior", tuple(cockpit_interior)))

    # Corridor-aware dashboard at z=-50 (y=0 -> -8):
    # `auto` exposes both 4-stud clear-corridor dash and 6-stud full dash so assembly-blocker
    # repair can resolve insertion conflicts automatically!
    dash_narrow = (
        place("3710", 0, -8, -50, interior, R0),
        place("2412b", 0, -16, -50, trim, R0),
    )
    dash_wide = (
        place("3666", 0, -8, -50, interior, R0),
        place("2412b", 0, -16, -50, trim, R0),
        *mirror_pieces([place("3070b", 30, -16, -50, trim, R0)]),
    )
    if dash_mode == "auto":
        features.append(
            ChoiceFeature(
                "cockpit_dash",
                (
                    ChoiceOption("narrow_4", dash_narrow, 0),
                    ChoiceOption("wide_6", dash_wide, 1),
                ),
            )
        )
    elif dash_mode == "wide":
        features.append(Fixed("cockpit_dash", dash_wide))
    else:
        features.append(Fixed("cockpit_dash", dash_narrow))

    # Rear cockpit firewall at z=+50 (on 65634 bulkhead studs y=0, x=-50..+50)
    fw_target_plates = 4 if gh_style in ("upright_sedan", "pickup_cab") else fw_plates
    fw_pieces: list[Placement] = [place("3009", 0, -24, 50, structure, R0)]  # y=0 -> -24 (3 plates)
    for k in range(4, fw_target_plates + 1):
        fw_pieces.append(place("3666", 0, -8 * k, 50, structure if k < fw_target_plates else primary, R0))
    features.append(Fixed("cockpit_firewall", tuple(fw_pieces)))

    # ------------------------------------------------------------------
    # 8. Greenhouse (6 genuinely distinct roofline architectures!)
    # ------------------------------------------------------------------
    roof_col = col(gh_call.args["roof_colour"]) if gh_call else primary
    roof_acc = col(gh_call.args["accent_colour"]) if gh_call else col("secondary")
    pillar_col = col(gh_call.args["pillar_colour"]) if gh_call else primary
    roof_finish = gh_call.args["roof_finish"] if gh_call else "tiled"
    roof_rack = gh_call.args["roof_rack"] if gh_call else "none"

    roof_top_y = -64

    if gh_style == "canopy_low":
        # Low wedge supercar canopy `65633` (Countach / R8!)
        features.append(Fixed("greenhouse_canopy", (place("65633", 0, -64, 30, glass, R0),)))
        features.append(make_panel("roof_crown", -10, -64, 30, 2, 1, roof_col, "tile"))
        if shoulder_detail != "sideblade_pillar":
            # Sleek mid-engine side buttress slopes on firewall behind canopy (z=+50, y=-40, x=±40 -> clears z<=40)
            features.append(
                Fixed(
                    "canopy_rear_buttress",
                    mirror_pieces([place("85984", 40, -40, 50, pillar_col, R2)]),
                )
            )
        roof_top_y = -72

    elif gh_style == "canopy_gt":
        # Swept GT coupe canopy `65632` + tiled or dual-striped hardtop roof cap!
        features.append(
            Fixed(
                "greenhouse_canopy",
                (
                    place("65632", 0, -64, 10, glass, R0),
                    place("3795", 0, -72, 20, roof_col, R0),
                ),
            )
        )
        if roof_finish == "striped":
            features.append(make_panel("roof_cap_l", -50, -72, 10, 2, 2, roof_col, "tile"))
            features.append(make_panel("roof_cap_m", -10, -72, 10, 2, 2, roof_acc, "tile"))
            features.append(make_panel("roof_cap_r", 30, -72, 10, 2, 2, roof_col, "tile"))
        else:
            features.append(make_panel("roof_cap", -50, -72, 10, 6, 2, roof_col, "tile"))
        # Sloped C-pillar sails + tinted rear backlight on firewall (z=+50, y=-40)
        features.append(
            Fixed(
                "canopy_gt_fastback_sails",
                (
                    place("85984", 0, -40, 50, glass, R2),
                    *mirror_pieces([place("85984", 40, -40, 50, pillar_col, R2)]),
                ),
            )
        )
        roof_top_y = -80

    elif gh_style == "open_convertible":
        # Open-top classic convertible / roadster (`62360` raked windscreen, NO roof, sculpted tonneau!)
        features.append(Fixed("greenhouse_windscreen", (place("62360", 0, -56, -30, glass, R0),)))
        # Sculpted folded convertible top / tonneau boot cover on rear firewall (z=+50, y=-40 -> -48)
        features.append(make_panel("convertible_tonneau", -50, -40, 50, 6, 1, roof_acc if roof_finish == "contrast" else roof_col, "tile"))
        roof_top_y = -56

    elif gh_style == "upright_sedan":
        # Classic 1970s upright 3-box greenhouse (BMW 2002 Turbo!):
        # `92583` tall windscreen (y=-32 -> -80, top studs at (±50, -80, -30)) +
        # rear window (`3065` center) & 2-stud `3004` C-pillars (zero 1-stud pivot!) on firewall (z=+50) +
        # full flat 6x5 tiled sedan roof (`z=-30..+50`)!
        sedan_parts: list[Placement] = [
            place("92583", 0, -80, -30, glass, R0),
            place("3065", 0, -56, 50, glass, R0),
            place("3065", 0, -80, 50, glass, R0),
            *mirror_pieces([
                place("3004", 40, -56, 50, pillar_col, R0),
                place("3004", 40, -80, 50, pillar_col, R0),
            ]),
        ]
        features.append(Fixed("greenhouse_sedan_frame", tuple(sedan_parts)))
        # Roof structural plate spanning `92583` top (z=-30) to C-pillars (z=+50): 6x5 plate cover!
        features.append(make_panel("sedan_roof_base", -50, -80, -30, 6, 5, roof_col, "plate"))
        if roof_finish == "striped":
            features.append(make_panel("sedan_roof_l", -50, -88, -30, 2, 5, roof_col, "tile"))
            features.append(make_panel("sedan_roof_m", -10, -88, -30, 2, 5, roof_acc, "tile"))
            features.append(make_panel("sedan_roof_r", 30, -88, -30, 2, 5, roof_col, "tile"))
        else:
            features.append(make_panel("sedan_roof_cap", -50, -88, -30, 6, 5, roof_col, "tile"))
        roof_top_y = -96

    elif gh_style == "pickup_cab":
        # Classic ute / pickup cab (Chevy El Camino!):
        # `92583` upright windscreen (y=-32 -> -80) + rear cab glass (`3065`) & 2-stud `3004` pillars at z=+50
        # opening cleanly over the recessed open cargo bed!
        cab_parts: list[Placement] = [
            place("92583", 0, -80, -30, glass, R0),
            place("3065", 0, -56, 50, glass, R0),
            place("3065", 0, -80, 50, glass, R0),
            *mirror_pieces([
                place("3004", 40, -56, 50, pillar_col, R0),
                place("3004", 40, -80, 50, pillar_col, R0),
            ]),
        ]
        features.append(Fixed("greenhouse_pickup_cab", tuple(cab_parts)))
        features.append(make_panel("cab_roof_base", -50, -80, -30, 6, 5, roof_col, "plate"))
        features.append(make_panel("cab_roof_cap", -50, -88, -30, 6, 5, roof_col, "tile"))
        roof_top_y = -96

    elif gh_style == "wagon_estate":
        # Performance station wagon / Avant estate (Audi RS6 Avant DTM!):
        # Sleek raked `65632` canopy front (`y=-64` top studs at z=+10,+30) +
        # 2-stud `3004` C-pillars at z=+50 + wraparound rear estate side windows (`3065` at x=±30, z=+70..+130) +
        # rear tailgate glass (`3065` at x=0, z=+150) + 2-stud `3004` D-pillars (x=±40, z=+150) +
        # full extended estate roof (`z=+10..+150`, 6x8)!
        wagon_parts: list[Placement] = [
            place("65632", 0, -64, 10, glass, R0),
            *mirror_pieces([place("3004", 40, -64, 50, pillar_col, R0)]),
            *mirror_pieces([
                place("3065", 30, -64, 80, glass, R1),
                place("3065", 30, -64, 120, glass, R1),
            ]),
            place("3065", 0, -64, 150, glass, R0),
            *mirror_pieces([place("3004", 40, -64, 150, pillar_col, R0)]),
        ]
        features.append(Fixed("greenhouse_wagon_frame", tuple(wagon_parts)))
        # Extended full-length estate roof base (x=-50..+50, z=+10..+150: 6x8 plate cover on y=-64 -> top y=-72!)
        features.append(make_panel("wagon_roof_base", -50, -64, 10, 6, 8, roof_col, "plate"))
        if fastback_call and fastback_style == "dtm_estate_detail":
            features.extend(
                build_fastback_tail(
                    "dtm_estate_detail",
                    rear_sub_y,
                    col(fastback_call.args["colour"]),
                    col(fastback_call.args["secondary_colour"]),
                    col(fastback_call.args["accent_colour"]),
                    col(fastback_call.args["glass_colour"]),
                    trim,
                    mirror_pieces,
                )
            )
            roof_top_y = -88
        elif roof_rack == "cargo_box":
            # Sleek DTM ski/cargo roof box mounted centrally (x=-10..+10, z=+30..+130) with tiled flanks!
            features.append(make_panel("wagon_roof_l", -50, -72, 10, 2, 8, roof_col, "tile"))
            features.append(make_panel("wagon_roof_r", 30, -72, 10, 2, 8, roof_col, "tile"))
            features.append(make_panel("wagon_roof_f", -10, -72, 10, 2, 1, roof_col, "tile"))
            features.append(make_panel("wagon_roof_b", -10, -72, 150, 2, 1, roof_col, "tile"))
            features.append(
                Fixed(
                    "wagon_cargo_box",
                    (
                        place("15068", 0, -72, 40, trim, R0),
                        place("3022", 0, -80, 80, trim, R0),
                        place("3068b", 0, -88, 80, trim, R0),
                        place("15068", 0, -72, 120, trim, R2),
                    ),
                )
            )
            roof_top_y = -88
        else:
            features.append(make_panel("wagon_roof_cap", -50, -72, 10, 6, 8, roof_col, "tile"))
            roof_top_y = -80

    # Deferred Layer 2 shoulder airboxes / sideblade C-pillars (after beltline & firewall are installed!)
    if l2_shoulder_feats:
        features.extend(l2_shoulder_feats)

    # ------------------------------------------------------------------
    # 9. Aero Wing / Rear Spoiler
    # ------------------------------------------------------------------
    if wing_call and wing_call.args["style"] != "none":
        w_style = wing_call.args["style"]
        w_col = col(wing_call.args["colour"])
        s_col = col(wing_call.args["strut_colour"])
        span = wing_call.args["span"]
        if w_style == "ducktail" and rear_profile not in ("open_bed", "wagon_floor"):
            # Low crisp ducktail spoiler lip along rear edge (replace rear tail row with raised angled lip)
            # Mount cleanly on z=+170 by converting the rear edge tile if present, or sit on rear_sub_y
            # Let's swap the trailing tile row cleanly on rear_skin / rear_fastback_tail!
            for idx in range(len(features) - 1, -1, -1):
                f = features[idx]
                if isinstance(f, Panel) and f.name in ("rear_skin", "rear_fastback_tail", "rear_louver_tail"):
                    if f.size[1] >= 2:
                        features[idx] = Panel(f.name, f.first, (f.size[0], f.size[1] - 1), f.colour, f.finish, f.rotation)
                        features.append(
                            Fixed(
                                "aero_ducktail",
                                (
                                    place("85984", -20, rear_sub_y, 170, w_col, R0),
                                    place("85984", 20, rear_sub_y, 170, w_col, R0),
                                ),
                            )
                        )
                    break
        elif w_style in ("pedestal_gt", "high_countach") and rear_profile not in ("open_bed", "wagon_floor"):
            h_plates = wing_call.args["height_plates"]
            # Two-stud wide pedestals (`3023`) at z=+170 prevent 1-stud pivot freedom!
            strut_x = 60 if w_style == "high_countach" else 40
            strut_parts: list[Placement] = []
            for p_idx in range(1, h_plates + 1):
                strut_parts.append(place("3023", strut_x, rear_sub_y - 8 * p_idx, 170, s_col, R0))
            wing_base_y = rear_sub_y - 8 * h_plates
            features.append(Fixed("aero_wing_struts", mirror_pieces(strut_parts)))
            # Tile the exposed deck studs at z=+170 between/outside the wing pedestals!
            if w_style == "high_countach":
                features.append(make_panel("aero_wing_deck_fill", -30, rear_sub_y, 170, 4, 1, rear_colour, "tile"))
            else:
                # Struts cover x=±30,±50; tile center x=-10..+10 and outer corners x=±70!
                features.append(
                    Fixed(
                        "aero_wing_deck_fill",
                        (
                            place("3069b", 0, rear_sub_y - 8, 170, rear_accent if rear_livery == "center_stripe" else rear_colour, R0),
                            *mirror_pieces([place("3070b", 70, rear_sub_y - 8, 170, primary, R0)]),
                        ),
                    )
                )
            # Wing blade plate + smooth top tile spanning `span` studs (6 or 8)
            w_span = 8 if w_style == "high_countach" else max(6, span)
            x_first = -(w_span - 1) * 10
            features.append(make_panel("aero_wing_blade", x_first, wing_base_y, 170, w_span, 1, w_col, "plate"))
            features.append(make_panel("aero_wing_cap", x_first, wing_base_y - 8, 170, w_span, 1, w_col, "tile"))
        elif w_style == "roof_lip" and gh_style == "wagon_estate":
            # Replace rear wagon roof row z=+150 with raised roof lip spoiler!
            for idx in range(len(features) - 1, -1, -1):
                f = features[idx]
                if isinstance(f, Panel) and f.name in ("wagon_roof_cap", "wagon_roof_b"):
                    if f.name == "wagon_roof_cap":
                        features[idx] = Panel(f.name, f.first, (6, 7), f.colour, f.finish, f.rotation)
                        features.append(
                            Fixed(
                                "wagon_roof_lip",
                                (
                                    place("85984", -40, -72, 150, w_col, R0),
                                    place("85984", 0, -72, 150, w_col, R0),
                                    place("85984", 40, -72, 150, w_col, R0),
                                ),
                            )
                        )
                    elif f.name == "wagon_roof_b":
                        features[idx] = Fixed("wagon_roof_lip", (place("85984", 0, -72, 150, w_col, R0),))
                    break

    # ------------------------------------------------------------------
    # 10. Repeat-generated surface ribs (optional loop-unrolled trim/louvers)
    # ------------------------------------------------------------------
    if surface_ribs:
        # Apply bed floor slats or roof rails cleanly when requested
        bed_ribs = [r for r in surface_ribs if r.args["zone"] == "bed"]
        if bed_ribs and rear_profile == "open_bed":
            # Replace flat bed_floor_skin with repeated transverse slats!
            features = [f for f in features if f.name != "bed_floor_skin"]
            rib_pieces: list[Placement] = []
            for r in bed_ribs:
                rz = r.args["z"]
                rc = col(r.args["colour"])
                part = "2412b" if r.args["style"] == "grille" else "3069b"
                rib_pieces.append(place(part, -20, -16, rz, rc, R0))
                rib_pieces.append(place(part, 20, -16, rz, rc, R0))
            features.append(Fixed("bed_repeated_slats", tuple(rib_pieces)))

    return Brief(
        name=program.name,
        platform=program.platform,
        palette=dict(program.palette),
        wheel_volumes=4,
        features=tuple(features),
        max_candidates=program.max_candidates,
        part_limits=dict(program.part_limits),
        mudguard=program.mudguard,
        wheel_face=program.wheel_face,
    )
