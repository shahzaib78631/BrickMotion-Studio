"""Compile design intent onto the eight-wide platform's mechanical hardpoints."""

from __future__ import annotations

from vehicle_builder.spec import (
    Fascia, Feature, Fixed, IDENTITY, Panel, Placement, Rotation, fields,
)

REVERSE = (-1, 0, 0, 0, 1, 0, 0, 0, -1)
LONGITUDINAL = (0, 0, 1, 0, 1, 0, -1, 0, 0)
RIGHT_DOOR = (0, -1, 0, 0, 0, -1, 1, 0, 0)
LEFT_DOOR = (0, 1, 0, 0, 0, -1, -1, 0, 0)


def coachwork(design: object, platform: str, palette: dict[str, int]) -> tuple[Feature, ...]:
    fields(design, "cabin hood deck intake taillights")
    choices = {
        "cabin": ("canopy", "open"),
        "hood": ("solid", "stripe"),
        "deck": ("solid", "split"),
        "intake": ("ribbed", "flat"),
        "taillights": ("bar", "segments"),
    }
    for key, options in choices.items():
        if design[key] not in options:
            raise ValueError(f"design.{key} must be one of {', '.join(options)}")
    if platform != "speed_champ":
        raise ValueError("Coachwork design uses speed_champ. Supply a feature graph for another platform.")
    needed = {"primary", "trim", "structure", "interior", "glass", "head_lens", "tail_lens"}
    if design["hood"] == "stripe":
        needed.add("secondary")
    if missing := needed - palette.keys():
        raise ValueError("missing palette roles: " + ", ".join(sorted(missing)))

    def place(part: str, x: int, y: int, z: int, role: str = "primary",
              matrix: Rotation = IDENTITY) -> Placement:
        return Placement(part, palette[role], (x, y, z), matrix)

    def panel(name: str, x: int, y: int, z: int, width: int, depth: int,
              role: str = "primary", matrix: Rotation = IDENTITY) -> Panel:
        return Panel(name, (x, y, z), (width, depth), palette[role], "tile", matrix)

    primary, trim = palette["primary"], palette["trim"]
    intake = "2412b" if design["intake"] == "ribbed" else "3069b"
    tail = "3069b" if design["taillights"] == "bar" else "3070b"
    # The Speed Champions tub fixes the four wheel arch stations and the z=±70
    # bulkhead seams. Deck and sill fixtures expose a stud plane to the search.
    features: list[Feature] = [
        Fixed("deck_foundations", (
            place("3032", 0, 0, -120, "trim", LONGITUDINAL), place("3032", 0, 0, 120, "trim", LONGITUDINAL),
            place("3034", 0, 8, -180, "trim"), place("3034", 0, 8, 180, "trim"),
        )),
        Fascia("front_intake", (-30, 0, -170), 4, -1, (intake,), trim, trim, (-10, -192), (0, 0)),
        Fascia("rear_lights", (-30, 0, 170), 4, 1, (tail,), palette["tail_lens"], trim, (-10, 192), (0, 0)),
        Fixed("deck_structure", (
            *(place("3460", 0, y, z) for z in (-170, 170) for y in (-16, -24)),
            *(place("3010", 0, -24, z, "structure") for z in (-150, -130, -90, 90, 130, 150)),
        )),
        Panel("hood_support", (-30, -24, -150), (4, 4), primary, "plate", IDENTITY),
        Panel("rear_support", (-30, -24, 90), (4, 4), primary, "plate", IDENTITY),
        Fixed("headlights", tuple(place("3069b", x, -32, -170, "head_lens") for x in (-60, 60))),
        panel("front_lip", -30, -24, -170, 4, 1, "trim"),
        panel("rear_lip", -70, -24, 170, 8, 1),
        Fixed("wheel_shoulders", tuple(
            place("15068", x, -40, z, "primary", matrix)
            for x in (-60, 60) for z, matrix in ((-100, IDENTITY), (100, REVERSE))
        )),
        Fixed("door_mounts", (place("3795", 72, 0, 0, "trim", RIGHT_DOOR),
                              place("3795", -72, 0, 0, "trim", LEFT_DOOR))),
        panel("right_sill", 72, 10, -50, 6, 1, "trim", RIGHT_DOOR),
        panel("left_sill", -72, 10, 50, 6, 1, "trim", LEFT_DOOR),
        panel("right_door", 72, -10, -50, 6, 1, "primary", RIGHT_DOOR),
        panel("left_door", -72, -10, 50, 6, 1, "primary", LEFT_DOOR),
        Fixed("interior", (
            place("4079", -30, 8, 0, "interior"), place("4079", 30, 8, 0, "interior"),
            place("3829c01", -30, 8, -30, "trim"), place("3010", 0, -24, -70),
        )),
    ]
    if design["cabin"] == "canopy":
        features.extend((
            Fixed("canopy", (place("3710", 0, -32, -70, "structure"), place("65633", 0, -64, 30, "glass"))),
            panel("roof_crown", -10, -64, 30, 2, 1),
        ))
    else:
        features.append(Fixed("windscreen", (place("62360", 0, -48, -30, "glass"),)))

    if design["hood"] == "stripe":
        features.extend((panel("hood_left", -30, -32, -150, 1, 4),
                         panel("hood_stripe", -10, -32, -150, 2, 4, "secondary"),
                         panel("hood_right", 30, -32, -150, 1, 4)))
    else:
        features.append(panel("hood_skin", -30, -32, -150, 4, 4))
    if design["deck"] == "split":
        features.extend((panel("deck_left", -30, -32, 90, 2, 4),
                         panel("deck_right", 10, -32, 90, 2, 4, "trim")))
    else:
        features.append(panel("deck_cover", -30, -32, 90, 4, 4))
    return tuple(features)
