"""Typed parametric vehicle construction language (.vprog) parser and checker.

Programs describe automotive design intent using bounded, orthogonal coachwork
idioms, first-class bilateral symmetry (`with mirror(...)`), and loops
(`repeat(...)`), rather than raw brick coordinates or car-specific monolithic
modules. Type, enum, colour-role, and symmetry errors are reported with exact
line numbers before native synthesis runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from difflib import get_close_matches
import re
from typing import Any


class ProgramError(ValueError):
    """Compile-time syntax, type, range, or symmetry error in a .vprog file."""

    def __init__(self, message: str, *, source: str = "<string>", line: int | None = None):
        self.source = source
        self.line = line
        location = f"{source}:{line}: " if line is not None else f"{source}: "
        super().__init__(f"{location}{message}")


@dataclass(frozen=True)
class IdiomSpec:
    required: tuple[str, ...]
    params: dict[str, tuple[str, Any]]  # param -> (kind, spec)
    defaults: dict[str, Any]
    lateral: bool = False  # requires mirror(plane=x=0) unless explicit side=...


# Parameter kinds:
#   ("enum", ("a", "b"))
#   ("int", (min_val, max_val))
#   ("bool", None)
#   ("role", None)   # palette colour role name
#   ("str", None)
IDIOM_SPECS: dict[str, IdiomSpec] = {
    "underbody": IdiomSpec(
        required=("end",),
        params={
            "end": ("enum", ("front", "rear")),
            "overhang": ("int", (1, 3)),
            "splitter": ("enum", ("flush", "protruding", "wedge", "bumper_bar", "twin_prong", "finned", "stepped")),
            "exhaust": ("enum", ("none", "dual_round", "quad_round", "center_twin")),
            "colour": ("role", None),
            "accent_colour": ("role", None),
        },
        defaults={
            "overhang": 2,
            "splitter": "flush",
            "exhaust": "none",
            "colour": "trim",
            "accent_colour": "trim",
        },
    ),
    "fascia": IdiomSpec(
        required=("end", "tier", "pattern"),
        params={
            "end": ("enum", ("front", "rear")),
            "tier": ("enum", ("low", "high")),
            "pattern": (
                "enum",
                (
                    "grille_4_cheeks_2",
                    "grille_4_lamps_2",
                    "grille_4_lamp_turn",
                    "split_grille_quad_lamps",
                    "wide_grille_6_vents_1",
                    "full_bar",
                    "taillight_bar",
                    "taillight_quad",
                    "diffuser_4_lamps_2",
                    "bumper_chrome_6",
                    "audi_singleframe_low",
                    "audi_singleframe_high",
                    "countach_chin_slots",
                    "countach_tail_cluster",
                    "r8_rear_vents",
                ),
            ),
            "recess": ("enum", ("flush", "mid", "deep", "tiered")),
            "face_style": ("enum", ("ribbed", "smooth", "slotted")),
            "colour": ("role", None),
            "flank_colour": ("role", None),
            "accent_colour": ("role", None),
            "carrier_colour": ("role", None),
            "tol_y": ("int", (0, 24)),
            "tol_z": ("int", (0, 16)),
        },
        defaults={
            "recess": "flush",
            "face_style": "ribbed",
            "colour": "trim",
            "flank_colour": "primary",
            "accent_colour": "head_lens",
            "carrier_colour": "trim",
            "tol_y": 4,
            "tol_z": 4,
        },
    ),
    "fender_arch": IdiomSpec(
        required=("end",),
        params={
            "end": ("enum", ("front", "rear")),
            "profile": ("enum", ("curved", "low_wedge", "crisp_slope", "boxy_flare", "haunch_curved")),
            "shoulder": ("enum", ("flush", "chamfer", "curved_drop")),
            "colour": ("role", None),
            "accent_colour": ("role", None),
        },
        defaults={
            "profile": "curved",
            "shoulder": "flush",
            "colour": "primary",
            "accent_colour": "primary",
        },
        lateral=True,
    ),
    "deck": IdiomSpec(
        required=("zone",),
        params={
            "zone": ("enum", ("hood", "rear")),
            "height_plates": ("int", (3, 5)),
            "profile": (
                "enum",
                (
                    "flat_tile",
                    "wedge_drop",
                    "power_dome",
                    "curved_fastback",
                    "louvered_deck",
                    "open_bed",
                    "wagon_floor",
                ),
            ),
            "livery": ("enum", ("solid", "center_stripe", "split", "contrast")),
            "vent": ("enum", ("none", "center_grille", "louvers", "twin_vents")),
            "colour": ("role", None),
            "accent_colour": ("role", None),
        },
        defaults={
            "height_plates": 4,
            "profile": "flat_tile",
            "livery": "solid",
            "vent": "none",
            "colour": "primary",
            "accent_colour": "secondary",
        },
    ),
    "cockpit": IdiomSpec(
        required=(),
        params={
            "drive": ("enum", ("lhd", "rhd")),
            "dash": ("enum", ("auto", "wide", "narrow")),
            "seats": ("enum", ("bucket", "bench")),
            "console": ("enum", ("standard", "minimal")),
            "firewall_plates": ("int", (3, 5)),
            "seat_colour": ("role", None),
        },
        defaults={
            "drive": "lhd",
            "dash": "auto",
            "seats": "bucket",
            "console": "standard",
            "firewall_plates": 5,
            "seat_colour": "interior",
        },
    ),
    "greenhouse": IdiomSpec(
        required=("style",),
        params={
            "style": (
                "enum",
                (
                    "canopy_low",
                    "canopy_gt",
                    "open_convertible",
                    "upright_sedan",
                    "wagon_estate",
                    "pickup_cab",
                ),
            ),
            "roof_finish": ("enum", ("tiled", "striped", "contrast")),
            "roof_rack": ("enum", ("none", "rails", "cargo_box")),
            "roof_colour": ("role", None),
            "accent_colour": ("role", None),
            "pillar_colour": ("role", None),
        },
        defaults={
            "roof_finish": "tiled",
            "roof_rack": "none",
            "roof_colour": "primary",
            "accent_colour": "secondary",
            "pillar_colour": "primary",
        },
    ),
    "side_body": IdiomSpec(
        required=(),
        params={
            "sill": ("enum", ("flush", "wide_skirt", "contrast_trim")),
            "door": ("enum", ("flat_tile", "curved_sweep", "two_tone")),
            "intake": ("enum", ("none", "front_louver", "mid_sideblade", "rear_scoop")),
            "beltline": ("enum", ("flush", "backed")),
            "wing_mirror": ("enum", ("none", "aero", "classic")),
            "door_colour": ("role", None),
            "sill_colour": ("role", None),
            "intake_colour": ("role", None),
        },
        defaults={
            "sill": "flush",
            "door": "curved_sweep",
            "intake": "none",
            "beltline": "backed",
            "wing_mirror": "aero",
            "door_colour": "primary",
            "sill_colour": "trim",
            "intake_colour": "trim",
        },
        lateral=True,
    ),
    "aero_wing": IdiomSpec(
        required=("style",),
        params={
            "style": ("enum", ("none", "ducktail", "pedestal_gt", "high_countach", "roof_lip")),
            "height_plates": ("int", (1, 4)),
            "span": ("int", (4, 8)),
            "endplates": ("bool", None),
            "colour": ("role", None),
            "strut_colour": ("role", None),
        },
        defaults={
            "height_plates": 2,
            "span": 6,
            "endplates": True,
            "colour": "primary",
            "strut_colour": "trim",
        },
    ),
    "hood_detail": IdiomSpec(
        required=("style",),
        params={
            "style": ("enum", ("none", "naca_vent", "muscle_scoop", "popup_pods", "power_bulge")),
            "colour": ("role", None),
            "accent_colour": ("role", None),
        },
        defaults={
            "colour": "trim",
            "accent_colour": "head_lens",
        },
    ),
    "surface_rib": IdiomSpec(
        required=("zone", "z", "width"),
        params={
            "zone": ("enum", ("hood", "rear", "bed", "roof")),
            "z": ("int", (-190, 190)),
            "width": ("int", (2, 6)),
            "style": ("enum", ("grille", "tile", "slope")),
            "colour": ("role", None),
        },
        defaults={
            "style": "grille",
            "colour": "trim",
        },
    ),
    # ------------------------------------------------------------------
    # Layer 2: Composable AFOL Sculptural Detail Primitives
    # ------------------------------------------------------------------
    "side_sculpt": IdiomSpec(
        required=("style",),
        params={
            "style": ("enum", ("none", "dtm_triangles", "r8_sideblade", "countach_naca")),
            "shoulder_detail": ("enum", ("none", "naca_airbox", "sideblade_pillar", "dtm_flares")),
            "rocker_detail": ("enum", ("none", "aero_skirt", "dtm_blade", "tucked_bevel")),
            "primary_colour": ("role", None),
            "secondary_colour": ("role", None),
            "accent_colour": ("role", None),
            "trim_colour": ("role", None),
        },
        defaults={
            "shoulder_detail": "none",
            "rocker_detail": "none",
            "primary_colour": "primary",
            "secondary_colour": "secondary",
            "accent_colour": "trim",
            "trim_colour": "trim",
        },
        lateral=True,
    ),
    "hood_sculpt": IdiomSpec(
        required=("style",),
        params={
            "style": ("enum", ("none", "countach_wedge", "r8_sculpted", "dtm_chevron")),
            "colour": ("role", None),
            "secondary_colour": ("role", None),
            "accent_colour": ("role", None),
            "lamp_colour": ("role", None),
        },
        defaults={
            "colour": "primary",
            "secondary_colour": "secondary",
            "accent_colour": "trim",
            "lamp_colour": "head_lens",
        },
    ),
    "fastback_tail": IdiomSpec(
        required=("style",),
        params={
            "style": ("enum", ("none", "countach_louvers", "r8_v10_bay", "dtm_estate_detail")),
            "colour": ("role", None),
            "secondary_colour": ("role", None),
            "accent_colour": ("role", None),
            "glass_colour": ("role", None),
        },
        defaults={
            "colour": "primary",
            "secondary_colour": "secondary",
            "accent_colour": "trim",
            "glass_colour": "glass",
        },
    ),
    "aero_detail": IdiomSpec(
        required=(),
        params={
            "front_canards": ("enum", ("none", "wedge_canards", "clip_canards")),
            "rear_diffuser": ("enum", ("none", "straked_4", "dtm_finned")),
            "corner_bevels": ("enum", ("none", "quarter_round", "cheek_slopes")),
            "colour": ("role", None),
            "accent_colour": ("role", None),
        },
        defaults={
            "front_canards": "none",
            "rear_diffuser": "none",
            "corner_bevels": "none",
            "colour": "trim",
            "accent_colour": "primary",
        },
    ),
}

HEADER_RE = re.compile(r'^vehicle\s+"([^"]{1,100})"\s*(?:\((.*)\))?\s*:$')
CALL_RE = re.compile(r"^([a-z][a-z0-9_]*)\s*\((.*)\)$")
MIRROR_RE = re.compile(r"^with\s+mirror\s*\((.*)\)\s*:$")
REPEAT_RE = re.compile(r"^repeat\s*\((.*)\)\s*:$")
PART_LIMITS_RE = re.compile(r"^part_limits\s*\((.*)\)$")
IDENT_RE = re.compile(r"^[a-z][a-z0-9_]*$")
PART_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


@dataclass(frozen=True)
class CallStmt:
    idiom: str
    args: dict[str, Any]
    line: int
    mirrored: bool = False
    exceptions: tuple[str, ...] = ()
    from_repeat: bool = False


@dataclass(frozen=True)
class VehicleProgram:
    name: str
    platform: str
    mudguard: str
    wheel_face: str
    palette: dict[str, int]
    calls: tuple[CallStmt, ...]
    part_limits: dict[str, int] = field(default_factory=dict)
    max_candidates: int = 24
    source: str = "<string>"
    source_lines: int = 0
    non_empty_lines: int = 0
    mirror_blocks: int = 0
    repeat_blocks: int = 0
    symmetry_exceptions: tuple[str, ...] = ()

    def telemetry(self) -> dict[str, Any]:
        """Return honest idiom and option-level reuse telemetry for this program."""
        idioms = sorted({c.idiom for c in self.calls})
        signatures: list[str] = []
        for c in self.calls:
            spec = IDIOM_SPECS[c.idiom]
            parts = []
            for key, (kind, _) in spec.params.items():
                if kind in ("enum", "bool") and key in c.args:
                    parts.append(f"{key}={c.args[key]}")
            signatures.append(f"{c.idiom}({','.join(parts)})")
        return {
            "name": self.name,
            "source_lines": self.source_lines,
            "non_empty_lines": self.non_empty_lines,
            "statement_count": len(self.calls),
            "idioms_used": idioms,
            "unique_idiom_count": len(idioms),
            "option_signatures": signatures,
            "mirror_blocks": self.mirror_blocks,
            "repeat_blocks": self.repeat_blocks,
            "symmetry_exceptions": list(self.symmetry_exceptions),
        }


def _strip_comment(raw: str) -> str:
    in_quotes = False
    for i, ch in enumerate(raw):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == "#" and not in_quotes:
            return raw[:i]
    return raw


def _split_top_level(text: str) -> list[str]:
    items: list[str] = []
    buf: list[str] = []
    depth = 0
    in_quotes = False
    for ch in text:
        if ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
        elif not in_quotes and ch in "([":
            depth += 1
            buf.append(ch)
        elif not in_quotes and ch in ")]":
            depth -= 1
            buf.append(ch)
        elif not in_quotes and depth == 0 and ch == ",":
            token = "".join(buf).strip()
            if token:
                items.append(token)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        items.append(tail)
    return items


def _eval_int_expr(expr: str, env: dict[str, int], *, source: str, line: int) -> int:
    """Evaluate simple integer arithmetic expressions such as `-150 + i * 20`."""
    tokens = re.findall(r"[a-zA-Z_][a-zA-Z0-9_]*|\d+|[+\-*()]", expr)
    if "".join(tokens) != re.sub(r"\s+", "", expr):
        raise ProgramError(f"invalid integer expression {expr!r}", source=source, line=line)
    pos = 0

    def parse_expr() -> int:
        nonlocal pos
        val = parse_term()
        while pos < len(tokens) and tokens[pos] in ("+", "-"):
            op = tokens[pos]
            pos += 1
            rhs = parse_term()
            val = val + rhs if op == "+" else val - rhs
        return val

    def parse_term() -> int:
        nonlocal pos
        val = parse_factor()
        while pos < len(tokens) and tokens[pos] == "*":
            pos += 1
            val *= parse_factor()
        return val

    def parse_factor() -> int:
        nonlocal pos
        if pos >= len(tokens):
            raise ProgramError(f"unexpected end of integer expression {expr!r}", source=source, line=line)
        tok = tokens[pos]
        if tok == "-":
            pos += 1
            return -parse_factor()
        if tok == "+":
            pos += 1
            return parse_factor()
        if tok == "(":
            pos += 1
            val = parse_expr()
            if pos >= len(tokens) or tokens[pos] != ")":
                raise ProgramError(f"unclosed '(' in {expr!r}", source=source, line=line)
            pos += 1
            return val
        if tok.isdigit():
            pos += 1
            return int(tok)
        if tok in env:
            pos += 1
            return env[tok]
        raise ProgramError(f"unknown integer variable {tok!r} in {expr!r}", source=source, line=line)

    result = parse_expr()
    if pos != len(tokens):
        raise ProgramError(f"unexpected token {tokens[pos]!r} in {expr!r}", source=source, line=line)
    return result


def _parse_value(raw: str, env: dict[str, int], *, source: str, line: int) -> Any:
    text = raw.strip()
    if text == "true":
        return True
    if text == "false":
        return False
    if text.startswith('"') and text.endswith('"') and len(text) >= 2:
        return text[1:-1]
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_parse_value(item, env, source=source, line=line) for item in _split_top_level(inner)]
    if re.fullmatch(r"[+-]?\d+", text):
        return int(text)
    if any(op in text for op in ("+", "-", "*")) and not text.startswith("x="):
        # Could be arithmetic expression or hyphenated part id; check arithmetic first if spaces/vars/digits
        if re.fullmatch(r"[a-zA-Z0-9_\s+\-*()]+", text) and (
            any(v in re.findall(r"[a-zA-Z_][a-zA-Z0-9_]*", text) for v in env)
            or re.search(r"\d\s*[+\-*]\s*\d", text)
        ):
            return _eval_int_expr(text, env, source=source, line=line)
    if text in env:
        return env[text]
    return text


def _parse_kwargs(arg_str: str, env: dict[str, int], *, source: str, line: int) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not arg_str.strip():
        return out
    for item in _split_top_level(arg_str):
        if "=" not in item:
            raise ProgramError(f"expected keyword argument 'key=value', got {item!r}", source=source, line=line)
        key, raw_val = item.split("=", 1)
        key = key.strip()
        if not re.fullmatch(r"[a-z0-9_]+", key):
            raise ProgramError(f"invalid argument name {key!r}", source=source, line=line)
        if key in out:
            raise ProgramError(f"duplicate argument {key!r}", source=source, line=line)
        out[key] = _parse_value(raw_val, env, source=source, line=line)
    return out


def _validate_call(
    idiom: str,
    raw_args: dict[str, Any],
    palette: dict[str, int],
    *,
    mirrored: bool,
    exceptions: tuple[str, ...],
    from_repeat: bool,
    source: str,
    line: int,
) -> CallStmt:
    if idiom not in IDIOM_SPECS:
        hint = get_close_matches(idiom, IDIOM_SPECS.keys(), n=2, cutoff=0.5)
        extra = f" (did you mean {', '.join(hint)}?)" if hint else f" (valid idioms: {', '.join(sorted(IDIOM_SPECS))})"
        raise ProgramError(f"unknown idiom {idiom!r}{extra}", source=source, line=line)
    spec = IDIOM_SPECS[idiom]
    if spec.lateral and not mirrored:
        raise ProgramError(
            f"symmetry error: lateral idiom {idiom!r} must be inside a `with mirror(plane=x=0):` block",
            source=source,
            line=line,
        )
    unknown = set(raw_args) - set(spec.params)
    if unknown:
        raise ProgramError(
            f"{idiom}: unknown parameter(s) {sorted(unknown)} (allowed: {sorted(spec.params)})",
            source=source,
            line=line,
        )
    missing = set(spec.required) - set(raw_args)
    if missing:
        raise ProgramError(f"{idiom}: missing required parameter(s) {sorted(missing)}", source=source, line=line)

    checked: dict[str, Any] = {}
    for key, (kind, constraint) in spec.params.items():
        val = raw_args.get(key, spec.defaults.get(key))
        if kind == "enum":
            if not isinstance(val, str) or val not in constraint:
                raise ProgramError(
                    f"{idiom}.{key}: expected one of {list(constraint)}, got {val!r}",
                    source=source,
                    line=line,
                )
        elif kind == "int":
            lo, hi = constraint
            if type(val) is not int or not lo <= val <= hi:
                raise ProgramError(
                    f"{idiom}.{key}: expected integer in [{lo}, {hi}], got {val!r}",
                    source=source,
                    line=line,
                )
        elif kind == "bool":
            if type(val) is not bool:
                raise ProgramError(f"{idiom}.{key}: expected true/false, got {val!r}", source=source, line=line)
        elif kind == "role":
            if not isinstance(val, str) or val not in palette:
                raise ProgramError(
                    f"{idiom}.{key}: unknown palette role {val!r} (declared roles: {sorted(palette)})",
                    source=source,
                    line=line,
                )
        checked[key] = val

    return CallStmt(idiom=idiom, args=checked, line=line, mirrored=mirrored,
                    exceptions=exceptions, from_repeat=from_repeat)


def parse_program(text: str, *, source: str = "<string>") -> VehicleProgram:
    """Parse, expand loops, and type-check a .vprog construction program."""
    raw_lines = text.splitlines()
    logical: list[tuple[int, int, str]] = []  # (line_no, indent, content)
    i = 0
    while i < len(raw_lines):
        cleaned = _strip_comment(raw_lines[i]).rstrip()
        if not cleaned.strip():
            i += 1
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        if "\t" in cleaned[:indent]:
            raise ProgramError("tabs are not allowed for indentation; use spaces", source=source, line=i + 1)
        start_line = i + 1
        buf = cleaned.strip()
        # Allow multi-line parenthesized calls
        while buf.count("(") > buf.count(")") and i + 1 < len(raw_lines):
            i += 1
            nxt = _strip_comment(raw_lines[i]).strip()
            if nxt:
                buf += " " + nxt
        logical.append((start_line, indent, buf))
        i += 1

    if not logical:
        raise ProgramError("empty vehicle program", source=source, line=1)

    hdr_line, hdr_indent, hdr_text = logical[0]
    if hdr_indent != 0:
        raise ProgramError("vehicle header must not be indented", source=source, line=hdr_line)
    m_hdr = HEADER_RE.match(hdr_text)
    if not m_hdr:
        raise ProgramError(
            'expected header `vehicle "Name" (platform=speed_champ, ...):`',
            source=source,
            line=hdr_line,
        )
    name = m_hdr.group(1).strip()
    hdr_args = _parse_kwargs(m_hdr.group(2) or "", {}, source=source, line=hdr_line)
    allowed_hdr = {"platform", "mudguard", "wheel_face", "max_candidates"}
    if bad := set(hdr_args) - allowed_hdr:
        raise ProgramError(f"unknown vehicle header option(s) {sorted(bad)}", source=source, line=hdr_line)
    platform = str(hdr_args.get("platform", "speed_champ"))
    if platform != "speed_champ":
        raise ProgramError(f"unsupported platform {platform!r} (supported: 'speed_champ')", source=source, line=hdr_line)
    mudguard = str(hdr_args.get("mudguard", "18974"))
    if mudguard not in ("18974", "35789"):
        raise ProgramError(f"mudguard must be '18974' or '35789', got {mudguard!r}", source=source, line=hdr_line)
    wheel_face = str(hdr_args.get("wheel_face", "18978a"))
    if not PART_RE.fullmatch(wheel_face):
        raise ProgramError(f"invalid wheel_face part ID {wheel_face!r}", source=source, line=hdr_line)
    max_candidates = hdr_args.get("max_candidates", 24)
    if type(max_candidates) is not int or not 1 <= max_candidates <= 200:
        raise ProgramError("max_candidates must be an integer in [1, 200]", source=source, line=hdr_line)

    body = logical[1:]
    if not body:
        raise ProgramError("vehicle body cannot be empty", source=source, line=hdr_line)

    palette: dict[str, int] = {}
    part_limits: dict[str, int] = {}
    calls: list[CallStmt] = []
    mirror_blocks = 0
    repeat_blocks = 0
    all_exceptions: list[str] = []

    def parse_block(
        idx: int,
        min_indent: int,
        env: dict[str, int],
        mirrored: bool,
        exceptions: tuple[str, ...],
        in_repeat: bool,
    ) -> int:
        nonlocal mirror_blocks, repeat_blocks
        while idx < len(body):
            ln, ind, stmt = body[idx]
            if ind < min_indent:
                return idx
            if ind > min_indent:
                raise ProgramError(f"unexpected indentation ({ind} spaces, expected {min_indent})", source=source, line=ln)

            m_mir = MIRROR_RE.match(stmt)
            if m_mir:
                if mirrored:
                    raise ProgramError("nested mirror() blocks are not allowed", source=source, line=ln)
                margs = _parse_kwargs(m_mir.group(1), env, source=source, line=ln)
                if bad := set(margs) - {"plane", "exceptions"}:
                    raise ProgramError(f"mirror(): unknown option(s) {sorted(bad)}", source=source, line=ln)
                plane = margs.get("plane", "x=0")
                if plane != "x=0":
                    raise ProgramError(f"mirror(): only plane=x=0 is supported, got {plane!r}", source=source, line=ln)
                exc = margs.get("exceptions", [])
                if not isinstance(exc, list) or not all(isinstance(x, str) and IDENT_RE.fullmatch(x) for x in exc):
                    raise ProgramError("mirror(): exceptions must be a list of identifiers", source=source, line=ln)
                mirror_blocks += 1
                all_exceptions.extend(exc)
                idx += 1
                if idx >= len(body) or body[idx][1] <= ind:
                    raise ProgramError("mirror() block cannot be empty", source=source, line=ln)
                idx = parse_block(idx, body[idx][1], env, True, tuple(exc), in_repeat)
                continue

            m_rep = REPEAT_RE.match(stmt)
            if m_rep:
                rargs = _parse_kwargs(m_rep.group(1), env, source=source, line=ln)
                if bad := set(rargs) - {"n", "var"}:
                    raise ProgramError(f"repeat(): unknown option(s) {sorted(bad)}", source=source, line=ln)
                count = rargs.get("n")
                if type(count) is not int or not 1 <= count <= 16:
                    raise ProgramError("repeat(): n must be an integer in [1, 16]", source=source, line=ln)
                var = rargs.get("var", "i")
                if not isinstance(var, str) or not IDENT_RE.fullmatch(var):
                    raise ProgramError(f"repeat(): invalid loop variable {var!r}", source=source, line=ln)
                repeat_blocks += 1
                idx += 1
                if idx >= len(body) or body[idx][1] <= ind:
                    raise ProgramError("repeat() block cannot be empty", source=source, line=ln)
                block_indent = body[idx][1]
                end_idx = idx
                while end_idx < len(body) and body[end_idx][1] >= block_indent:
                    end_idx += 1
                for step in range(count):
                    parse_block(idx, block_indent, {**env, var: step}, mirrored, exceptions, True)
                idx = end_idx
                continue

            m_lim = PART_LIMITS_RE.match(stmt)
            if m_lim:
                largs = _parse_kwargs(m_lim.group(1), env, source=source, line=ln)
                for pid, cap in largs.items():
                    if not PART_RE.fullmatch(pid):
                        raise ProgramError(f"part_limits: invalid part ID {pid!r}", source=source, line=ln)
                    if type(cap) is not int or not 0 <= cap <= 10000:
                        raise ProgramError(f"part_limits.{pid}: limit must be integer in [0, 10000]", source=source, line=ln)
                    part_limits[pid] = cap
                idx += 1
                continue

            m_call = CALL_RE.match(stmt)
            if not m_call:
                raise ProgramError(f"syntax error in statement {stmt!r}", source=source, line=ln)
            callee, raw_arg_str = m_call.group(1), m_call.group(2)
            kwargs = _parse_kwargs(raw_arg_str, env, source=source, line=ln)

            if callee == "palette":
                if mirrored or in_repeat:
                    raise ProgramError("palette() must be declared at top level", source=source, line=ln)
                for role, code in kwargs.items():
                    if not IDENT_RE.fullmatch(role):
                        raise ProgramError(f"palette: invalid role name {role!r}", source=source, line=ln)
                    if type(code) is not int or not 0 <= code <= 65535:
                        raise ProgramError(f"palette.{role}: colour must be LDraw int code, got {code!r}", source=source, line=ln)
                    palette[role] = code
                idx += 1
                continue

            if not palette:
                raise ProgramError("palette(...) must be declared before coachwork idioms", source=source, line=ln)

            calls.append(
                _validate_call(
                    callee,
                    kwargs,
                    palette,
                    mirrored=mirrored,
                    exceptions=exceptions,
                    from_repeat=in_repeat,
                    source=source,
                    line=ln,
                )
            )
            idx += 1
        return idx

    parse_block(0, body[0][1], {}, False, (), False)

    required_roles = {"primary", "trim", "structure", "interior", "glass", "head_lens", "tail_lens"}
    if missing_roles := required_roles - set(palette):
        raise ProgramError(
            f"palette is missing required role(s): {sorted(missing_roles)}",
            source=source,
            line=hdr_line,
        )
    if not calls:
        raise ProgramError("vehicle program must declare at least one coachwork idiom", source=source, line=hdr_line)

    return VehicleProgram(
        name=name,
        platform=platform,
        mudguard=mudguard,
        wheel_face=wheel_face,
        palette=dict(palette),
        calls=tuple(calls),
        part_limits=part_limits,
        max_candidates=max_candidates,
        source=source,
        source_lines=len(raw_lines),
        non_empty_lines=len(logical),
        mirror_blocks=mirror_blocks,
        repeat_blocks=repeat_blocks,
        symmetry_exceptions=tuple(dict.fromkeys(all_exceptions)),
    )
