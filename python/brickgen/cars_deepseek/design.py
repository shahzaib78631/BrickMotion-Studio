"""CarDesign: real-world car dimensions mapped to a brick design sheet.

Y-up stud/plate frame (BrickLayer-Studio convention):
  - x, z in STUDS (1 stud = 20 LDU), z = +forward
  - y in PLATES (1 plate = 8 LDU, 1 stud = 2.5 plates), y = 0 ground
The symmetry plane is X = 0 (length runs along Z).

All conversions are deterministic: mm -> studs via a single scale factor
derived from the target width, snapped to the half-stud / plate grid.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict

MM_PER_STUD_FACTOR = 2.5  # plates per stud


def snap_half(v: float) -> float:
    """Snap to the 0.5-stud grid (10 LDU)."""
    return round(v * 2.0) / 2.0


def snap_plate(v: float) -> int:
    """Snap to the nearest integer plate."""
    return int(round(v))


@dataclass(frozen=True)
class CarDesign:
    """Parametric design sheet for one car. All lengths in studs, heights in plates."""

    name: str
    year: str
    description: str

    # Real dimensions (mm) — the single source of truth
    length_mm: float
    width_mm: float
    height_mm: float
    wheelbase_mm: float
    track_f_mm: float
    track_r_mm: float
    tyre_diam_mm: float
    ground_clearance_mm: float

    # Scale target: the car will be exactly `width_studs` wide
    width_studs: float = 10.0

    # Wheel recipe (verified against libbmcore in kit.py)
    axle_y_plates: float = 2.75
    wheel_overhang_studs: float = 0.75  # tyre extends past rim-center by this in x/z

    # Body palette (LDraw color codes)
    body_color: int = 4  # red
    accent_color: int = 0  # black
    interior_color: int = 0
    seat_color: int = 19  # tan
    glass_color: int = 40  # trans black
    rim_color: int = 297  # pearl gold
    light_color: int = 46  # trans yellow
    tail_color: int = 36  # trans red

    # Optional features
    wing: bool = False

    # Derived design sheet (filled in __post_init__)
    scale: float = field(init=False)
    length_studs: float = field(init=False)
    height_plates: int = field(init=False)
    wheelbase_studs: float = field(init=False)
    overhang_f_studs: float = field(init=False)
    overhang_r_studs: float = field(init=False)
    half_track_f_studs: float = field(init=False)  # centerline -> wheel center
    half_track_r_studs: float = field(init=False)
    tyre_diam_studs: float = field(init=False)

    def __post_init__(self) -> None:
        scale = self.width_studs / max(self.width_mm, 1.0)
        wheelbase = self.wheelbase_mm * scale
        length = self.length_mm * scale
        length = snap_half(length)
        wheelbase = snap_half(wheelbase)
        overhang = snap_half((length - wheelbase) / 2.0)
        object.__setattr__(self, "scale", scale)
        object.__setattr__(self, "length_studs", length)
        object.__setattr__(self, "wheelbase_studs", wheelbase)
        object.__setattr__(self, "overhang_f_studs", overhang)
        object.__setattr__(self, "overhang_r_studs", overhang)
        object.__setattr__(self, "height_plates", snap_plate(self.height_mm * scale * MM_PER_STUD_FACTOR))
        object.__setattr__(self, "half_track_f_studs", snap_half(self.track_f_mm * scale / 2.0))
        object.__setattr__(self, "half_track_r_studs", snap_half(self.track_r_mm * scale / 2.0))
        object.__setattr__(self, "tyre_diam_studs", snap_half(self.tyre_diam_mm * scale))

    @property
    def z_front(self) -> float:
        return self.overhang_f_studs + self.wheelbase_studs / 2.0

    @property
    def z_rear(self) -> float:
        return -(self.overhang_r_studs + self.wheelbase_studs / 2.0)

    @property
    def z_axle_f(self) -> float:
        return self.wheelbase_studs / 2.0

    @property
    def z_axle_r(self) -> float:
        return -self.wheelbase_studs / 2.0

    @property
    def half_width(self) -> float:
        return self.width_studs / 2.0

    def summary(self) -> str:
        return (
            f"{self.name} ({self.year}): {self.length_studs}L x {self.width_studs}W studs, "
            f"{self.height_plates}p tall, wheelbase {self.wheelbase_studs}s, "
            f"track F {2 * self.half_track_f_studs}s / R {2 * self.half_track_r_studs}s, "
            f"axles at z=+{self.z_axle_f}/-{self.z_axle_r}, scale 1 stud = {1 / self.scale:.0f} mm"
        )

    def to_dict(self) -> dict:
        return asdict(self)


COUNTACH_LP400: dict = {
    "name": "Lamborghini Countach LP400",
    "year": "1974",
    "description": (
        "Marcello Gandini's iconic mid-engine V12 wedge: flat low nose, raked windshield, "
        "trapezoidal cabin, periscope roof duct, scissor doors, louvered rear deck."
    ),
    "length_mm": 4140.0,
    "width_mm": 1890.0,
    "height_mm": 1070.0,
    "wheelbase_mm": 2450.0,
    "track_f_mm": 1492.0,
    "track_r_mm": 1606.0,
    "tyre_diam_mm": 650.0,
    "ground_clearance_mm": 125.0,
    "width_studs": 10.0,
    "body_color": 4,
    "accent_color": 0,
    "seat_color": 19,
}


def design_from_dict(d: dict) -> CarDesign:
    return CarDesign(**d)
