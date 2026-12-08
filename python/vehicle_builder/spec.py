"""Versioned input for the vehicle builder. All dimensions are in LDraw units."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re

from brickgen.geometry import ROT24

Vec = tuple[int, int, int]
Rotation = tuple[int, ...]
IDENTITY = (1, 0, 0, 0, 1, 0, 0, 0, 1)
ORTHOGONAL = {tuple(map(int, matrix.flat)) for matrix in ROT24}


def integer(value: object, label: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be an integer from {minimum} through {maximum}")
    return value


def vector(value: object, label: str, length: int = 3, limit: int = 2000) -> tuple[int, ...]:
    if not isinstance(value, list) or len(value) != length:
        raise ValueError(f"{label} must contain {length} integers")
    return tuple(integer(x, label, -limit, limit) for x in value)


def rotation(value: object) -> Rotation:
    matrix = vector(value, "rotation", 9, 1)
    if matrix not in ORTHOGONAL:
        raise ValueError("rotation must be a right-handed orthogonal matrix")
    return matrix


def fields(data: object, required: str, optional: str = "") -> None:
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    missing = set(required.split()) - data.keys()
    unknown = data.keys() - set((required + " " + optional).split())
    if missing or unknown:
        raise ValueError(f"missing fields {sorted(missing)}, unknown fields {sorted(unknown)}")


def identifier(value: object, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", value):
        raise ValueError(f"{label} must be a lowercase identifier")
    return value


def part_id(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", value):
        raise ValueError("part must be an LDraw part ID without the .dat extension")
    return value


@dataclass(frozen=True)
class Placement:
    part: str
    colour: int
    position: Vec
    rotation: Rotation = IDENTITY


@dataclass(frozen=True)
class Fixed:
    name: str
    pieces: tuple[Placement, ...]


@dataclass(frozen=True)
class Panel:
    name: str
    first: Vec
    size: tuple[int, int]
    colour: int
    finish: str
    rotation: Rotation


@dataclass(frozen=True)
class FasciaSegment:
    width: int
    surface: tuple[str, ...]
    colour: int
    depth: str = "flush"  # "flush" (99780/99781), "mid" (87087/11211), or "deep" (4070)
    carrier_colour: int | None = None


@dataclass(frozen=True)
class Fascia:
    name: str
    first: Vec
    width: int
    direction: int
    surface: tuple[str, ...]
    colour: int
    carrier_colour: int
    target: tuple[int, int]
    tolerance: tuple[int, int]
    segments: tuple[FasciaSegment, ...] = ()


@dataclass(frozen=True)
class ChoiceOption:
    label: str
    pieces: tuple[Placement, ...]
    cost: int = 0
    metrics: tuple[tuple[str, int | str], ...] = ()


@dataclass(frozen=True)
class ChoiceFeature:
    name: str
    options: tuple[ChoiceOption, ...]


Feature = Fixed | Panel | Fascia | ChoiceFeature


@dataclass(frozen=True)
class Brief:
    name: str
    platform: str
    palette: dict[str, int]
    wheel_volumes: int
    features: tuple[Feature, ...]
    max_candidates: int
    part_limits: dict[str, int]
    mudguard: str = "18974"
    wheel_face: str = "18978a"

    @classmethod
    def read(cls, path: Path) -> Brief:
        if path.suffix.lower() == ".vprog":
            from vehicle_builder.idioms import compile_program
            from vehicle_builder.program import parse_program
            return compile_program(parse_program(path.read_text(), source=str(path)))
        data = json.loads(path.read_text())
        fields(data, "version name platform palette",
               "design features wheel_volumes max_candidates part_limits mudguard wheel_face")
        integer(data["version"], "version", 1, 1)
        name = data["name"]
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise ValueError("name must contain 1 through 100 characters")
        platform = identifier(data["platform"], "platform")
        if not isinstance(data["palette"], dict):
            raise ValueError("palette must be a map of role names to LDraw colours")
        palette = {identifier(key, "colour role"): integer(value, key, 0, 65535)
                   for key, value in data["palette"].items()}
        if ("features" in data) == ("design" in data):
            raise ValueError("provide exactly one of design or features")
        if "design" in data:
            from vehicle_builder.design import coachwork
            features = coachwork(data["design"], platform, palette)
        else:
            if not isinstance(data["features"], list) or not 1 <= len(data["features"]) <= 100:
                raise ValueError("features must contain 1 through 100 entries")
            features = tuple(read_feature(feature, palette) for feature in data["features"])
        if len({feature.name for feature in features}) != len(features):
            raise ValueError("feature names must be unique")
        if all(isinstance(feature, Fixed) for feature in features):
            raise ValueError("a vehicle brief must contain a generated feature")
        wheel_volumes = integer(data.get("wheel_volumes", 4), "wheel_volumes", 1, 16)
        maximum = integer(data.get("max_candidates", 24), "max_candidates", 1, 200)
        limits = data.get("part_limits", {})
        if not isinstance(limits, dict):
            raise ValueError("part_limits must map LDraw part IDs to maximum quantities")
        limits = {part_id(part): integer(limit, part, 0, 10000) for part, limit in limits.items()}
        mudguard = part_id(data["mudguard"]) if "mudguard" in data else "18974"
        wheel_face = part_id(data["wheel_face"]) if "wheel_face" in data else "18978a"
        return cls(name, platform, palette, wheel_volumes, features, maximum, limits, mudguard, wheel_face)


def read_feature(data: object, palette: dict[str, int]) -> Feature:
    if not isinstance(data, dict):
        raise ValueError("each feature must be an object")
    name = identifier(data.get("name"), "feature name")

    def colour(role: object) -> int:
        if not isinstance(role, str) or role not in palette:
            raise ValueError(f"{name}: unknown colour role {role!r}")
        return palette[role]

    match data.get("kind"):
        case "fixed":
            fields(data, "kind name pieces")
            if not isinstance(data["pieces"], list) or not data["pieces"]:
                raise ValueError(f"{name}: pieces must be a nonempty list")
            pieces = []
            for piece in data["pieces"]:
                fields(piece, "part at colour", "rotation")
                matrix = rotation(piece["rotation"]) if "rotation" in piece else IDENTITY
                pieces.append(Placement(part_id(piece["part"]), colour(piece["colour"]),
                                        vector(piece["at"], "at"), matrix))
            return Fixed(name, tuple(pieces))
        case "panel":
            fields(data, "kind name first size colour finish", "rotation")
            size = vector(data["size"], "size", 2, 8)
            if min(size) < 1 or data["finish"] not in ("tile", "plate"):
                raise ValueError(f"{name}: invalid panel size or finish")
            matrix = rotation(data["rotation"]) if "rotation" in data else IDENTITY
            return Panel(name, vector(data["first"], "first"), size, colour(data["colour"]),
                         data["finish"], matrix)
        case "fascia":
            fields(data, "kind name first width direction surface colour carrier_colour target tolerance")
            direction = integer(data["direction"], "direction", -1, 1)
            if direction == 0:
                raise ValueError(f"{name}: direction must be -1 (front) or 1 (rear)")
            surface = data["surface"]
            if not isinstance(surface, list) or not surface:
                raise ValueError(f"{name}: surface requires a list of part IDs")
            tolerance = vector(data["tolerance"], "tolerance", 2, 32)
            if min(tolerance) < 0:
                raise ValueError(f"{name}: tolerance must be nonnegative")
            return Fascia(name, vector(data["first"], "first"), integer(data["width"], "width", 1, 8),
                          direction, tuple(part_id(part) for part in surface), colour(data["colour"]),
                          colour(data["carrier_colour"]), vector(data["target"], "target", 2), tolerance)
        case _:
            raise ValueError(f"{name}: expected a fixed, panel, or fascia feature")
