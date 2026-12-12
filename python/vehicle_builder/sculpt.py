"""Layer 2 composable AFOL sculptural detail primitives for .vprog vehicles.

Builds high-detail, 100% stud-mated, zero-pivot LEGO geometry on top of Layer 1's
certified chassis & structural core:
  - Opposing two-colour 35787 triangular tile mosaics via checkerboard 3024+3070b backing
  - Multi-depth SNOT fascia segment layouts (4070 deep / 87087 mid / 99780 flush)
  - 2-layer sculpted SNOT flanks (DTM triangles, R8 sideblades, Countach NACA ducts)
  - Sculpted hoods (wedge pop-up slits, curved R8 brows, flush 35787 DTM chevrons)
  - Fastback engine decks & estate roof details (Countach louvers + airboxes, R8 V10 bay,
    RS6 Avant roof rails, cargo box & rear hatch)
  - Motorsport aero micro-details (splitter canards, straked rear diffusers)
"""

from __future__ import annotations

from vehicle_builder.spec import (
    ChoiceFeature,
    ChoiceOption,
    FasciaSegment,
    Feature,
    Fixed,
    Panel,
    Placement,
    Rotation,
)
from vehicle_builder.synthesis import multiply

R0: Rotation = (1, 0, 0, 0, 1, 0, 0, 0, 1)
R1: Rotation = (0, 0, 1, 0, 1, 0, -1, 0, 0)
R2: Rotation = (-1, 0, 0, 0, 1, 0, 0, 0, -1)
R3: Rotation = (0, 0, -1, 0, 1, 0, 1, 0, 0)

RIGHT_SIDE: Rotation = (0, -1, 0, 0, 0, -1, 1, 0, 0)
RIGHT_SWEEP: Rotation = (0, -1, 0, 1, 0, 0, 0, 0, 1)


def _p(part: str, x: int, y: int, z: int, colour: int, rot: Rotation = R0) -> Placement:
    return Placement(part, colour, (x, y, z), rot)


def checkerboard_tri_horizontal(
    cx: int,
    y_back: int,
    cz: int,
    col_a: int,
    col_b: int,
    back_col: int,
    *,
    diag: str = "nw_se",
) -> list[Placement]:
    """Build a flush 2x2 two-colour opposing 35787 triangular tile square on a horizontal plane.

    `y_back` is the top Y of the checkerboard backing layer (sits on stud plane `y_back + 8`).
    The opposing 35787 tiles sit at `y_back - 8`, each engaging its own 90° corner stud (`3024`)
    while clearing the two diagonal corners (`3070b`), locking each other along the 45° hypotenuse.
    """
    y_tile = y_back - 8
    if diag == "nw_se":
        # Corner A = (-10,-10) -> R0; Corner C = (+10,+10) -> R2
        return [
            _p("3024", cx - 10, y_back, cz - 10, back_col, R0),
            _p("3024", cx + 10, y_back, cz + 10, back_col, R0),
            _p("3070b", cx - 10, y_back, cz + 10, back_col, R0),
            _p("3070b", cx + 10, y_back, cz - 10, back_col, R0),
            _p("35787", cx, y_tile, cz, col_a, R0),
            _p("35787", cx, y_tile, cz, col_b, R2),
        ]
    # diag == "ne_sw": Corner A = (+10,-10) -> R1; Corner C = (-10,+10) -> R3
    # Check 35787 F(-10,8,-10): under R1 (0,0,1; 0,1,0; -1,0,0) -> (-10, 8, +10)!
    # Under R3 (0,0,-1; 0,1,0; 1,0,0) -> (+10, 8, -10)!
    return [
        _p("3024", cx - 10, y_back, cz + 10, back_col, R0),
        _p("3024", cx + 10, y_back, cz - 10, back_col, R0),
        _p("3070b", cx - 10, y_back, cz - 10, back_col, R0),
        _p("3070b", cx + 10, y_back, cz + 10, back_col, R0),
        _p("35787", cx, y_tile, cz, col_a, R1),
        _p("35787", cx, y_tile, cz, col_b, R3),
    ]


def checkerboard_tri_right_flank(
    cz: int,
    col_upper_or_front: int,
    col_lower_or_rear: int,
    back_col: int,
    *,
    slash: str = "forward",
) -> list[Placement]:
    """Build a 2x2 opposing 35787 triangular mosaic block on the RIGHT SNOT door plane (x=72 -> 80 -> 88).

    On RIGHT_SIDE = (0,-1,0; 0,0,-1; 1,0,0), local (lx, ly, lz) maps to world (-ly, -lz, +lx):
      - R0: local 90° corner (-10, 8, -10) -> world (-8, +10, -10)  [LOWER-FRONT]
      - R2: local 90° corner (-10, 8, -10) -> world (-8, -10, +10)  [UPPER-REAR]
      - R1: local 90° corner (-10, 8, -10) -> world (-8, -10, -10)  [UPPER-FRONT]
      - R3: local 90° corner (-10, 8, -10) -> world (-8, +10, +10)  [LOWER-REAR]
    """
    if slash == "forward":
        # Diagonal slashes from lower-rear to upper-front:
        #   col_upper_or_front fills UPPER-FRONT (R1), col_lower_or_rear fills LOWER-REAR (R3)
        return [
            _p("3024", 80, -10, cz - 10, back_col, RIGHT_SIDE),
            _p("3024", 80, 10, cz + 10, back_col, RIGHT_SIDE),
            _p("3070b", 80, -10, cz + 10, back_col, RIGHT_SIDE),
            _p("3070b", 80, 10, cz - 10, back_col, RIGHT_SIDE),
            _p("35787", 88, 0, cz, col_upper_or_front, multiply(RIGHT_SIDE, R1)),
            _p("35787", 88, 0, cz, col_lower_or_rear, multiply(RIGHT_SIDE, R3)),
        ]
    # slash == "back":
    #   col_upper_or_front fills LOWER-FRONT (R0), col_lower_or_rear fills UPPER-REAR (R2)
    return [
        _p("3024", 80, 10, cz - 10, back_col, RIGHT_SIDE),
        _p("3024", 80, -10, cz + 10, back_col, RIGHT_SIDE),
        _p("3070b", 80, -10, cz - 10, back_col, RIGHT_SIDE),
        _p("3070b", 80, 10, cz + 10, back_col, RIGHT_SIDE),
        _p("35787", 88, 0, cz, col_upper_or_front, multiply(RIGHT_SIDE, R0)),
        _p("35787", 88, 0, cz, col_lower_or_rear, multiply(RIGHT_SIDE, R2)),
    ]


def layer2_fascia_segments(
    pattern: str,
    face_style: str,
    colour: int,
    flank_colour: int,
    accent_colour: int,
    trim_colour: int,
) -> tuple[FasciaSegment, ...] | None:
    """Return multi-depth Layer 2 fascia segments, or None for standard Layer 1 patterns."""
    grille = ("2412b",) if face_style == "ribbed" else ("3069b", "2431")
    smooth = ("3069b", "2431")
    blade = ("3069b", "3070b")

    match pattern:
        case "audi_singleframe_low":
            # Flush 2-stud outer bumper intakes flanking a 4-stud DEEP (4070, 8 LDU recessed!) black grille!
            return (
                FasciaSegment(2, grille, flank_colour, depth="flush", carrier_colour=trim_colour),
                FasciaSegment(4, grille, colour, depth="deep", carrier_colour=colour),
                FasciaSegment(2, grille, flank_colour, depth="flush", carrier_colour=trim_colour),
            )
        case "audi_singleframe_high":
            # Flush 2-stud LED headlamp blades flanking a 4-stud upper black ribbed Audi grille!
            return (
                FasciaSegment(2, blade, flank_colour, depth="flush"),
                FasciaSegment(4, grille, colour, depth="flush"),
                FasciaSegment(2, blade, flank_colour, depth="flush"),
            )
        case "countach_chin_slots":
            # Flush 2-stud body chin cheeks flanking a 4-stud DEEP (4070) recessed dark lower air dam!
            return (
                FasciaSegment(2, smooth, flank_colour, depth="flush", carrier_colour=flank_colour),
                FasciaSegment(4, grille, colour, depth="deep", carrier_colour=colour),
                FasciaSegment(2, smooth, flank_colour, depth="flush", carrier_colour=flank_colour),
            )
        case "countach_tail_cluster":
            # Iconic LP400 chevron multi-colour tail: amber corner + red lamp + recessed black/white badge!
            return (
                FasciaSegment(1, ("3070b",), accent_colour, depth="flush"),
                FasciaSegment(1, ("3070b",), flank_colour, depth="flush"),
                FasciaSegment(1, ("3070b",), trim_colour, depth="flush"),
                FasciaSegment(2, ("3069b",), colour, depth="flush"),
                FasciaSegment(1, ("3070b",), trim_colour, depth="flush"),
                FasciaSegment(1, ("3070b",), flank_colour, depth="flush"),
                FasciaSegment(1, ("3070b",), accent_colour, depth="flush"),
            )
        case "r8_rear_vents":
            # Flush 99780 tier (y=-20..0, clears tier=high 99781 cleanly!):
            # quad protruding chrome 85861 exhausts flanking recessed black honeycomb diffuser!
            return (
                FasciaSegment(1, ("85861",), flank_colour, depth="flush", carrier_colour=trim_colour),
                FasciaSegment(1, ("85861",), flank_colour, depth="flush", carrier_colour=trim_colour),
                FasciaSegment(4, grille, colour, depth="flush", carrier_colour=colour),
                FasciaSegment(1, ("85861",), flank_colour, depth="flush", carrier_colour=trim_colour),
                FasciaSegment(1, ("85861",), flank_colour, depth="flush", carrier_colour=trim_colour),
            )
        case _:
            return None


def has_deep_center_fascia(pattern: str | None) -> bool:
    """Whether this lower fascia pattern occupies y=0..-24 across center x=-30..+30 with 4070/87087."""
    return pattern in ("audi_singleframe_low", "countach_chin_slots")


def build_side_sculpt(
    style: str,
    shoulder_detail: str,
    rocker_detail: str,
    primary: int,
    secondary: int,
    accent: int,
    trim: int,
    mirror_fn,
) -> tuple[list[Feature], bool]:
    """Build Layer 2 multi-layer SNOT flanks & shoulder airboxes/sideblades.

    Returns (features, short_beltline) where `short_beltline=True` tells Layer 1
    to end the beltline tile at z=+30 so raised rear shoulder airboxes occupy z=+50..+70.
    """
    feats: list[Feature] = []
    short_beltline = False

    if style == "dtm_triangles":
        # Three consecutive opposing 35787 2x2 diagonal DTM triangle blocks across z=-50..+50!
        # Matches Linse's RS6 Avant DTM red/dark-grey/light-grey/black geometric flank!
        right_flank: list[Placement] = []
        # Front block (z=-40): Red upper-front / Dark-Grey lower-rear
        right_flank.extend(checkerboard_tri_right_flank(-40, accent, primary, trim, slash="forward"))
        # Mid block (z=0): Dark-Grey lower-front / Light-Grey upper-rear
        right_flank.extend(checkerboard_tri_right_flank(0, primary, secondary, trim, slash="back"))
        # Rear block (z=+40): Red upper-front / Trim lower-rear
        right_flank.extend(checkerboard_tri_right_flank(40, accent, trim, trim, slash="forward"))
        feats.append(Fixed("side_sculpt_flank", mirror_fn(right_flank)))

    elif style == "r8_sideblade":
        # Sculpted 2-layer white door (z=-50..+10) + opposing diagonal black 35787 R8 sideblade (z=+40)!
        right_flank = [
            # Front/mid rocker & sculpted door (z=-50..+10, x=80):
            # Lower carbon rocker (y=+10) + upper curved white sweep (y=-10)
            _p("2431", 80, 10, -20, trim, RIGHT_SIDE),
            _p("3069b", 80, -10, -40, primary, RIGHT_SIDE),
            _p("11477", 72, -10, 0, primary, RIGHT_SWEEP),
            # Iconic diagonal black R8 sideblade (z=+40, spans +30..+50, x=80 -> 88):
            # Lower-front white wedge + Upper-rear black sideblade!
            *checkerboard_tri_right_flank(40, primary, trim, trim, slash="back"),
        ]
        feats.append(Fixed("side_sculpt_flank", mirror_fn(right_flank)))

    elif style == "countach_naca":
        # Sleek 2-layer white Countach flank + bold black triangular NACA intake scoop at z=+40!
        right_flank = [
            # Smooth lower white rocker + mid door seam (z=-50..+10, x=80)
            _p("2431", 80, 10, -20, primary, RIGHT_SIDE),
            _p("3069b", 80, -10, -40, primary, RIGHT_SIDE),
            _p("3069b", 80, -10, 0, primary, RIGHT_SIDE),
            # Sharp black triangular NACA scoop cutout at z=+40 (lower-front white, upper-rear black!)
            *checkerboard_tri_right_flank(40, primary, trim, trim, slash="back"),
        ]
        feats.append(Fixed("side_sculpt_flank", mirror_fn(right_flank)))

    # Raised shoulder / C-pillar sculptural details
    if shoulder_detail == "naca_airbox":
        # Iconic Countach twin raised shoulder intake airboxes behind canopy (z=+50..+70, x=±70)!
        # 3040b (1x2 45° slope) engages BOTH beltline z=+50 and rear earStepR z=+70 at y=-40 ->
        # rigidly locks the entire beltline at both ends (zero pivots!) and rises cleanly to y=-64!
        short_beltline = True
        right_box = [
            _p("3040b", 70, -64, 70, primary, R0),
        ]
        feats.append(Fixed("side_shoulder_airbox", mirror_fn(right_box)))

    elif shoulder_detail == "sideblade_pillar":
        # Audi R8 vertical black sideblade extension rising behind the 65633 canopy at z=+50!
        # Firewall top at z=+50 is y=-40; 3004 (1x2 black brick, 2 studs -> 0 pivot) rises to y=-64 flush with roof!
        right_blade = [
            _p("3004", 40, -64, 50, trim, R0),
            _p("3069b", 40, -72, 50, trim, R0),
        ]
        feats.append(Fixed("side_shoulder_blade", mirror_fn(right_blade)))

    elif shoulder_detail == "dtm_flares":
        # Crisp DTM wheel-arch cheek bevels on outer ear caps (already handled via arch profile; add door blade trim)
        pass

    return feats, short_beltline


def build_hood_sculpt(
    style: str,
    hood_plates: int,
    primary: int,
    secondary: int,
    accent: int,
    lamp: int,
    trim: int,
    mirror_fn,
) -> list[Feature]:
    """Build Layer 2 sculpted hood surface (replaces flat Layer 1 hood_skin + brow)."""
    feats: list[Feature] = []

    if style == "countach_wedge":
        # LP400 wedge hood on hood_plates=4 (z=-170 top y=-24 flush with 4070 deep recess, z=-150..-90 top y=-32):
        # Smooth full-width sloping white wedge nose + trans-clear pop-up headlight slits + cowl wiper louver!
        feats.append(
            Fixed(
                "hood_sculpt_brow",
                mirror_fn([
                    # Center smooth sloping white wedge nose (x=±10, ±30, z=-170..-150)
                    _p("11477", 10, -24, -160, primary, R0),
                    _p("11477", 30, -24, -160, primary, R0),
                    # Outer pop-up headlight pocket: recessed trans-clear 85984 lens at z=-170 + smooth white brow behind!
                    _p("85984", 60, -24, -170, lamp, R0),
                    _p("3069b", 60, -40, -150, primary, R0),
                ]),
            )
        )
        # Mid/rear hood (z=-130..-90 on y=-32 -> top y=-40): sleek white panels + dark cowl wiper louver at z=-90!
        feats.append(
            Fixed(
                "hood_sculpt_deck",
                (
                    _p("3068b", -20, -40, -120, primary, R0),
                    _p("3068b", 20, -40, -120, primary, R0),
                    _p("2412b", -20, -40, -90, trim, R0),
                    _p("2412b", 20, -40, -90, trim, R0),
                ),
            )
        )
        return feats

    if style == "r8_sculpted":
        # Sculpted Audi R8 hood (hood_plates=4: z=-170 top y=-24, z=-150..-90 top y=-32):
        # Sweeping curved center hood + angled trans-clear LED headlamp blades + twin hood character creases!
        feats.append(
            Fixed(
                "hood_sculpt_brow",
                mirror_fn([
                    # Center curved nose dropping smoothly into the deep Singleframe grille
                    _p("11477", 10, -24, -160, primary, R0),
                    _p("11477", 30, -24, -160, primary, R0),
                    # Outer angled LED headlamp blade (`85984` trans-clear at z=-170 + curved white cheek behind)
                    _p("85984", 60, -24, -170, lamp, R0),
                    _p("3069b", 60, -40, -150, primary, R0),
                ]),
            )
        )
        # Sculpted mid hood (z=-130..-90 on y=-32): center smooth panel + outer hood creases + dark wiper vent!
        feats.append(
            Fixed(
                "hood_sculpt_deck",
                (
                    _p("3068b", 0, -40, -120, primary, R0),
                    _p("2412b", 0, -40, -90, trim, R0),
                    *mirror_fn([
                        _p("11477", 30, -32, -120, primary, R0),
                        _p("3070b", 30, -40, -90, primary, R0),
                    ]),
                ),
            )
        )
        return feats

    if style == "dtm_chevron":
        # Audi RS6 Avant DTM hood (hood_plates=5):
        # Center z=-150..-110 sub-deck lowered 1 plate (y=-32) so checkerboard 3024+3070b (y=-40) +
        # symmetric opposing 35787 Red/Light-Grey/Black chevron triangles sit 100% FLUSH at y=-48!
        # Front nose lip (z=-170 on y=-40 -> y=-48): dark trim + outer LED brow caps!
        feats.append(
            Fixed(
                "hood_sculpt_nose_lip",
                (
                    _p("2431", 0, -48, -170, trim, R0),
                    *mirror_fn([_p("3068b", 60, -48, -160, primary, R0)]),
                ),
            )
        )
        # Symmetric opposing 35787 red/light-grey DTM chevron V-arrow on x=-20 and x=+20, z=-140 (y_back=-40 -> y_tile=-48)!
        # Left side (cx=-20): diag="nw_se" -> R0 (-X,-Z light grey), R2 (+X,+Z RED inner V!)
        # Right side (cx=+20): diag="ne_sw" -> R3 (+X,-Z light grey), R1 (-X,+Z RED inner V!)
        chevron_pieces = [
            *checkerboard_tri_horizontal(-20, -40, -140, secondary, accent, trim, diag="nw_se"),
            *checkerboard_tri_horizontal(20, -40, -140, accent, secondary, trim, diag="ne_sw"),
            # Rear hood strip z=-110 (y=-32 -> -40 plate + -48 tile) and z=-90 (hood cowl vents!)
            _p("3710", 0, -40, -110, trim, R0),
            _p("3710", 0, -40, -90, trim, R0),
            _p("2412b", -20, -48, -110, trim, R0),
            _p("2412b", 20, -48, -110, trim, R0),
            _p("3069b", -20, -48, -90, secondary, R0),
            _p("3069b", 20, -48, -90, secondary, R0),
        ]
        feats.append(Fixed("hood_sculpt_dtm_chevron", tuple(chevron_pieces)))
        return feats

    return feats


def build_fastback_tail(
    style: str,
    rear_sub_y: int,
    primary: int,
    secondary: int,
    accent: int,
    glass: int,
    trim: int,
    mirror_fn,
) -> list[Feature]:
    """Build Layer 2 sculpted rear fastback engine deck / estate roof hardware."""
    feats: list[Feature] = []

    if style == "countach_louvers":
        # Stepped descending LP400 louvered engine deck (z=+70..+170 on rear_sub_y=-40):
        # Step 1 (z=+70..+90): raised 1 plate (`3020` pad) + twin dark engine louvers (`2412b`) + white flying buttress slopes!
        # Step 2 (z=+110..+130): stepped down louvers (`2412b`) flanked by smooth white haunch slopes (`11477`)!
        # Step 3 (z=+150..+170): clean LP400 sloped tail deck (NO giant wing)!
        pieces: list[Placement] = [
            # Raised upper louver step at z=+70..+90 (x=-10..+10 -> top y=-56)
            _p("3022", 0, rear_sub_y - 8, 80, trim, R0),
            _p("2412b", 0, rear_sub_y - 16, 70, trim, R0),
            _p("2412b", 0, rear_sub_y - 16, 90, trim, R0),
            # Lower louver step at z=+110..+130 (x=-10..+10 -> top y=-48)
            _p("2412b", 0, rear_sub_y - 8, 110, trim, R0),
            _p("2412b", 0, rear_sub_y - 8, 130, trim, R0),
            # Clean rear deck tail z=+150..+170
            _p("87079", 0, rear_sub_y - 8, 160, primary, R0),
            # Sculpted white flying buttresses flanking the louvers (x=±30, z=+70..+130)
            *mirror_fn([
                _p("3023", 30, rear_sub_y - 8, 80, primary, R1),
                _p("11477", 30, rear_sub_y - 8, 80, primary, R2),
                _p("11477", 30, rear_sub_y, 120, primary, R2),
            ]),
        ]
        feats.append(Fixed("fastback_countach_louvers", tuple(pieces)))
        return feats

    if style == "r8_v10_bay":
        # Audi R8 sculpted fastback: trans-black sloped V10 glass engine bay flanked by curved white buttresses
        # + visible metallic V10 ribs + sleek low-profile black floating lip wing at z=+170!
        pieces = [
            # Raised dark engine bay plinth at z=+70..+90 + sloped trans-black glass window descending to z=+130!
            _p("3022", 0, rear_sub_y - 8, 80, trim, R0),
            _p("85984", 0, rear_sub_y - 8, 70, glass, R2),
            _p("2412b", 0, rear_sub_y - 16, 90, secondary, R0),  # metallic V10 engine intake manifold!
            _p("3068b", 0, rear_sub_y - 8, 120, glass, R0),
            _p("2431", 0, rear_sub_y - 8, 150, primary, R0),
            # Curved white flying C-pillar buttresses (x=±30, z=+70..+130)
            *mirror_fn([
                _p("3023", 30, rear_sub_y - 8, 80, primary, R1),
                _p("11477", 30, rear_sub_y - 8, 80, primary, R2),
                _p("11477", 30, rear_sub_y, 120, primary, R2),
            ]),
            # Sleek low-profile black floating R8 lip wing on z=+170 (1 plate high on twin 3023 pedestals!)
            *mirror_fn([_p("3023", 40, rear_sub_y - 8, 170, trim, R0)]),
            _p("3069b", 0, rear_sub_y - 8, 170, primary, R0),
            *mirror_fn([_p("3070b", 70, rear_sub_y - 8, 170, primary, R0)]),
            _p("3666", 0, rear_sub_y - 16, 170, trim, R0),
            _p("6636", 0, rear_sub_y - 24, 170, trim, R0),
        ]
        feats.append(Fixed("fastback_r8_v10", tuple(pieces)))
        return feats

    if style == "dtm_estate_detail":
        # Detailed DTM Audi RS6 Avant roof rails (`15712` clip brackets + dark aero rails) + streamlined ski box!
        # Mounts onto `wagon_roof_base` (top studs at y=-72, x=-50..+50, z=+10..+150).
        pieces = [
            # Front roof cap (z=+10)
            _p("6636", 0, -80, 10, primary, R0),
            # Flank roof tiles + sleek black clip-mounted roof rails along x=±50, z=+30..+130!
            *mirror_fn([
                _p("15712", 50, -80, 30, trim, R1),
                _p("3069b", 50, -80, 60, trim, R1),
                _p("3069b", 50, -80, 100, trim, R1),
                _p("15712", 50, -80, 130, trim, R1),
                # Inner roof strips along x=±30 (z=+30..+130)
                _p("6636", 30, -80, 80, primary, R1),
            ]),
            # Streamlined multi-piece black DTM roof cargo box along center x=-10..+10, z=+30..+130!
            _p("15068", 0, -72, 40, trim, R0),
            _p("3022", 0, -80, 80, trim, R0),
            _p("2412b", 0, -88, 70, secondary, R0),
            _p("3069b", 0, -88, 90, trim, R0),
            _p("15068", 0, -72, 120, trim, R2),
            # Rear roof tailgate lip spoiler (z=+150, full 6-stud width!)
            _p("85984", -40, -72, 150, trim, R0),
            _p("85984", 0, -72, 150, trim, R0),
            _p("85984", 40, -72, 150, trim, R0),
        ]
        feats.append(Fixed("fastback_dtm_estate_roof", tuple(pieces)))
        return feats

    return feats


def build_aero_detail(
    front_canards: str,
    rear_diffuser: str,
    colour: int,
    accent: int,
    mirror_fn,
) -> tuple[list[Feature], bool, bool]:
    """Build Layer 2 motorsport aero details (canards & straked rear diffusers).

    Returns (features, overrides_front_lip, overrides_rear_lip).
    """
    feats: list[Feature] = []
    ov_front = False
    ov_rear = False

    if front_canards in ("clip_canards", "wedge_canards"):
        ov_front = True
        # Flush-top motorsport splitter (`y = 0..8` clears flush front fascia at `y = -20..0`)
        # with handed 5091/5092 wedge tips and contrasting inner accent blades!
        wedge_pieces = (
            _p("2431", 0, 0, -190, colour, R0),
            *mirror_fn([_p("5091", 60, 0, -190, colour if front_canards == "wedge_canards" else accent, R0)]),
        )
        tile_pieces = (
            _p("2431", 0, 0, -190, colour, R0),
            *mirror_fn([_p("3069b", 60, 0, -190, colour, R0)]),
        )
        feats.append(
            ChoiceFeature(
                "aero_front_canards",
                (
                    ChoiceOption("wedge", wedge_pieces, 0),
                    ChoiceOption("tile", tile_pieces, 1),
                ),
            )
        )

    if rear_diffuser in ("straked_4", "dtm_finned"):
        ov_rear = True
        # Multi-fin rear diffuser along z=+190 (y=0..8, flush-top clears rear fascia):
        # twin 2412b central venturi tunnels + handed 5091/5092 outer diffuser strakes!
        wedge_pieces = (
            _p("2412b", -20, 0, 190, colour, R0),
            _p("2412b", 20, 0, 190, colour, R0),
            *mirror_fn([_p("5091", 60, 0, 190, accent if rear_diffuser == "dtm_finned" else colour, R2)]),
        )
        tile_pieces = (
            _p("2412b", -20, 0, 190, colour, R0),
            _p("2412b", 20, 0, 190, colour, R0),
            *mirror_fn([_p("3069b", 60, 0, 190, colour, R0)]),
        )
        feats.append(
            ChoiceFeature(
                "aero_rear_diffuser",
                (
                    ChoiceOption("wedge", wedge_pieces, 0),
                    ChoiceOption("tile", tile_pieces, 1),
                ),
            )
        )

    return feats, ov_front, ov_rear
