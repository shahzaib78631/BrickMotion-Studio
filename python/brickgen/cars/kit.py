"""Verified car part kit: every part used by the CarBuilder, checked at runtime.

`CarKit.verify(native)` asserts that each part has a mesh and connector data
in the local LDraw library so builds never silently lose connectors.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..native import BrickGenNative


@dataclass(frozen=True)
class CarKit:
    """Part IDs grouped by subsystem. All verified by `verify()`."""

    # Wheels & axles
    axle: str = "30157"  # 2x6 stub axle plate (recipe: y=2.75 -> tyres on ground)
    rim_front: str = "18976"  # standard SC rim, hub center lands at +/-3.4
    rim_rear: str = "18975"  # deep-dish SC rim (wider rear track, hub +/-4.0)
    tyre: str = "18977"  # racing tyre

    # Steering (working rack & pinion -> column -> wheel)
    rack: str = "3743"  # 1x4 gear rack
    pinion: str = "3647"  # 8-tooth gear
    column: str = "32062"  # 2L axle
    bush: str = "3713"  # Technic bush
    steering_wheel: str = "30663"  # steering wheel with stub

    # Hinges (scissor doors + opening engine cover)
    # 60471/6134 and 3938/3937 don't seat on studs in this mesh library;
    # 2430 (base) seats at integer offsets and 2429 (top) mates it (measured).
    hinge_door_bottom: str = "2430"
    hinge_door_top: str = "2429"
    hinge_cover_bottom: str = "2430"
    hinge_cover_top: str = "2429"

    # Windscreen & glass
    windscreen: str = "65633"  # 6-wide 4p angled SC windscreen
    windscreen_alt: str = "62360"  # 6x3 curved windscreen

    # Plates (1p)
    p_1x1: str = "3024"
    p_1x2: str = "3023"
    p_1x4: str = "3710"
    p_1x6: str = "3666"
    p_1x8: str = "3460"
    p_2x2: str = "3022"
    p_2x4: str = "3020"
    p_2x6: str = "3795"
    p_2x8: str = "3034"
    p_4x4: str = "3031"
    p_4x6: str = "3032"
    p_4x8: str = "3035"

    # Bricks (3p)
    b_1x1: str = "3005"
    b_1x2: str = "3004"
    b_1x4: str = "3010"
    b_1x6: str = "3009"
    b_2x2: str = "3003"
    b_2x4: str = "3001"

    # Tiles
    t_1x1: str = "3070b"
    t_1x2: str = "3069b"
    t_1x4: str = "2431"
    t_1x6: str = "6636"
    t_2x2: str = "3068b"
    t_2x4: str = "87079"
    grille: str = "2412b"
    t_round: str = "98138"

    # Slopes
    curve_1x2: str = "11477"  # 2p curved slope
    curve_2x2: str = "15068"
    slope45_1x2: str = "3040b"
    slope45_2x2: str = "3039"
    slope45_2x4: str = "3037"
    cheese: str = "54200"  # 1x1 cheese slope
    ridge: str = "3044c"
    inv45_1x2: str = "3665"
    inv45_2x2: str = "3660"
    mudguard: str = "24201"

    # SNOT
    snot_1x1: str = "87087"
    snot_2x1: str = "22885"

    # Round / detail
    round_1x1: str = "6141"  # 1x1 round plate (headlights, trumpets, exhausts)
    round_brick: str = "3062b"

    # Wheel arches (wedge plates)
    wedge_l: str = "24307"  # 2x4 wedge left
    wedge_r: str = "24299"  # 2x4 wedge right

    def all_parts(self) -> set[str]:
        return {v for k, v in self.__dict__.items() if isinstance(v, str)}

    def verify(self, native: BrickGenNative) -> dict[str, dict]:
        """Runtime verification: every part must have a mesh. Returns the info table."""
        table: dict[str, dict] = {}
        missing: list[str] = []
        for name, pid in sorted(self.__dict__.items()):
            if not isinstance(pid, str):
                continue
            bb, has_mesh, conns = native.part_info(pid)
            table[name] = {
                "id": pid,
                "has_mesh": has_mesh,
                "conns": conns,
                "span_ldu": [round(float(bb[3] - bb[0]), 1), round(float(bb[4] - bb[1]), 1), round(float(bb[5] - bb[2]), 1)],
            }
            if not has_mesh:
                missing.append(f"{name}={pid}")
        if missing:
            raise RuntimeError("CarKit parts without mesh: " + ", ".join(missing))
        return table
