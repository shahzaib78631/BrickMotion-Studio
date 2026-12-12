"""Typed design language shared by training, prompt constraints, and sampling."""
from __future__ import annotations

import re

COLORS = {
    "black": 0, "blue": 1, "green": 2, "red": 4, "dark pink": 5,
    "light gray": 7, "bright green": 10, "yellow": 14, "white": 15, "tan": 19,
    "orange": 25, "dark tan": 28, "reddish brown": 70, "light bluish gray": 71,
    "dark bluish gray": 72, "medium nougat": 84, "medium lilac": 85,
    "dark blue": 272, "dark green": 288, "dark red": 320, "sand green": 378,
    "sand blue": 379,
}
PALETTE = tuple(COLORS.values())
FIELDS = {
    "width": (12, 16, 20),
    "feature": ("rectangular", "arched"),
    "masonry": ("smooth", "textured"),
    "roofline": ("flat", "stepped"),
    "wall_color": PALETTE,
    "trim_color": PALETTE,
    "accent_color": PALETTE,
}
CONTROLS = {**FIELDS, "storefront": ("plain", "awning")}
VALUE_TOKENS = tuple((field, value) for field, values in FIELDS.items() for value in values)
VALUE_IDS = {token: index for index, token in enumerate(VALUE_TOKENS)}
QUERY_IDS = {field: len(VALUE_IDS) + index for index, field in enumerate(FIELDS)}
PAD_ID = len(VALUE_IDS) + len(QUERY_IDS)
INPUT_VOCAB = PAD_ID + 1
Value = int | str
Program = dict[str, Value]


def validate_program(program: Program, *, compiler_controls: bool = False) -> None:
    fields = CONTROLS if compiler_controls else FIELDS
    for key, value in program.items():
        if key not in fields:
            raise ValueError(f"Unknown design field {key!r}.")
        if isinstance(value, bool) or not isinstance(value, (int, str)) or value not in fields[key]:
            allowed = ", ".join(map(str, fields[key]))
            raise ValueError(f"Unsupported {key} {value!r}. Use one of {allowed}.")


def prompt_constraints(prompt: str) -> Program:
    """Map explicit façade controls in a brief to immutable design tokens."""
    normalized = re.sub(r"[\u2010-\u2015-]", " ", prompt.casefold())
    normalized = " ".join(normalized.replace("grey", "gray").split())
    if not re.search(r"\b(?:fa[çc]ade|storefront|shopfront|shop|building|bakery|bookshop|cafe|café|"
                     r"townhouse|boutique|architecture|house|store|florist)\b", normalized):
        raise ValueError("Describe an architectural storefront or façade, such as an arched bakery.")
    out: Program = {}

    def require(key: str, value: Value) -> None:
        if key in out and out[key] != value:
            raise ValueError(f"Conflicting {key} constraints in the brief.")
        out[key] = value

    for match in re.finditer(r"\b(\d+)\s*stud(?:s)?\b", normalized):
        require("width", int(match[1]))
    for word, field, value in (
        (r"arch(?:ed|es)?", "feature", "arched"),
        (r"rectangular|square", "feature", "rectangular"),
        (r"textured|masonry brick", "masonry", "textured"),
        (r"smooth", "masonry", "smooth"),
        (r"stepped (?:roof(?:line)?|parapet)", "roofline", "stepped"),
        (r"flat (?:roof(?:line)?|parapet)", "roofline", "flat"),
    ):
        if re.search(rf"\b(?:{word})\b", normalized):
            require(field, value)
    if re.search(r"\bawning\b", normalized):
        absent = re.search(r"\b(?:no|without (?:an? )?)\s*awning\b", normalized)
        require("storefront", "plain" if absent else "awning")

    color_words = "|".join(sorted(COLORS, key=len, reverse=True))
    roles = {
        "wall_color": r"walls?|brickwork|masonry|fa[çc]ade|storefront|shopfront|building",
        "trim_color": r"trim|frames?|cornice",
        "accent_color": r"accents?|door|awning",
    }
    claimed: set[tuple[int, int]] = set()
    for key, role in roles.items():
        for pattern in (
            rf"\b(?P<color>{color_words})\s+(?:{role})\b",
            rf"\b(?:{role})\s+(?:in|is|are|colored)\s+(?P<color>{color_words})\b",
        ):
            for match in re.finditer(pattern, normalized):
                claimed.add(match.span("color"))
                require(key, COLORS[match["color"]])
    colors = list(re.finditer(rf"\b(?:{color_words})\b", normalized))
    unclaimed = [color[0] for color in colors if color.span() not in claimed]
    if "wall_color" not in out and len(unclaimed) == 1:
        out["wall_color"] = COLORS[unclaimed[0]]

    validate_program(out, compiler_controls=True)
    return out
