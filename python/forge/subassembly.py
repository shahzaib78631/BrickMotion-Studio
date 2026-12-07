#!/usr/bin/env python3
"""BrickMotion Forge v3 — Layer 3: Hierarchical Local-Frame SubAssembly Engine & Collector Vehicle Kit.

Every major automotive module is authored in its OWN local coordinate frame (arbitrary 3D origin,
rotation, half-stud 10-LDU offsets, 4-LDU micro-offsets, automatic bilateral X-mirroring), informed
by the empirical Part-Usage Atlas (`part_usage_atlas.json`) and driven directly by the Stage-0
continuous 3D `CarSdf` dimensions!
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .brick_sdk import (
    REPO_ROOT,
    Assembly,
    ColorSpec,
    RotSpec,
    Vec3Like,
    mat_mul,
    rot_x,
    rot_y,
    rot_z,
)

DEFAULT_ATLAS_PATH = REPO_ROOT / "native" / "data" / "forge" / "part_usage_atlas.json"


class PartUsageAtlas:
    """Fast runtime lookup over `native/data/forge/part_usage_atlas.json` (852 real collector molds)."""

    def __init__(self, path: Path = DEFAULT_ATLAS_PATH) -> None:
        self.path = Path(path)
        self._data: Dict[str, Any] = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.parts: Dict[str, Dict[str, Any]] = self._data.get("parts", {})
        self.zone_catalog: Dict[str, Dict[str, Any]] = self._data.get("zone_catalog", {})

    def recommend(self, zone: str, *, kind: str = "skin", top_k: int = 10) -> List[Dict[str, Any]]:
        zc = self.zone_catalog.get(zone, {})
        key = "top_mount_parts" if kind == "mount" else "top_skin_parts"
        return list(zc.get(key, []))[:top_k]

    def mount_partners(self, part: str, top_k: int = 5) -> List[Dict[str, Any]]:
        return list(self.parts.get(part, {}).get("mount_partners", []))[:top_k]

    def usage_guide(self, part: str) -> str:
        return str(self.parts.get(part, {}).get("usage_guide", ""))


def _rot_to_mat(rot: RotSpec) -> List[float]:
    if isinstance(rot, (list, tuple)) and len(rot) == 9:
        return [float(v) for v in rot]
    if isinstance(rot, str):
        idx = {"r0": 0, "r1": 1, "r2": 2, "r3": 3}.get(rot, 0)
        return rot_y(idx * 90.0)
    if isinstance(rot, int):
        return rot_y((rot % 4) * 90.0)
    return [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]


def _mv(M: Sequence[float], v: Sequence[float]) -> Tuple[float, float, float]:
    return (
        M[0] * v[0] + M[1] * v[1] + M[2] * v[2],
        M[3] * v[0] + M[4] * v[1] + M[5] * v[2],
        M[6] * v[0] + M[7] * v[1] + M[8] * v[2],
    )


def _vadd(a: Sequence[float], b: Sequence[float]) -> Tuple[float, float, float]:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _vsub(a: Sequence[float], b: Sequence[float]) -> Tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


class SubAssembly:
    """Hierarchical local-coordinate-frame LEGO subassembly supporting arbitrary 3D origin/rotation,
    half-stud (10 LDU) & 4-LDU micro-offsets, bilateral mirroring, and resilient per-op commitment."""

    def __init__(
        self,
        asm: Assembly,
        name: str,
        *,
        origin: Vec3Like = (0.0, 0.0, 0.0),
        rot: RotSpec = "r0",
        mirror_x: bool = False,
    ) -> None:
        self.asm = asm
        self.name = name
        self.origin = (float(origin[0]), float(origin[1]), float(origin[2]))
        self.rot = _rot_to_mat(rot)
        self.mirror_x = mirror_x
        self._ops: List[Dict[str, Any]] = []

    def to_world_pos(self, local_pos: Vec3Like) -> List[float]:
        w = _vadd(self.origin, _mv(self.rot, local_pos))
        return [round(w[0], 4), round(w[1], 4), round(w[2], 4)]

    def to_world_rot(self, local_rot: RotSpec) -> List[float]:
        return mat_mul(self.rot, _rot_to_mat(local_rot))

    def place(
        self,
        part: str,
        local_pos: Vec3Like,
        local_rot: RotSpec = "r0",
        color: ColorSpec = "primary",
        *,
        name: str = "",
        hidden: bool = False,
    ) -> "SubAssembly":
        op: Dict[str, Any] = {
            "op": "place",
            "part": part,
            "pos": self.to_world_pos(local_pos),
            "rot": self.to_world_rot(local_rot),
            "colour": color,
            "hidden": hidden,
            "group": self.name,
        }
        if name:
            op["name"] = name
        self._ops.append(op)
        return self

    def mate(
        self,
        onto: str,
        at: Vec3Like,
        part: str,
        mine: Vec3Like,
        local_rot: RotSpec = "r0",
        color: ColorSpec = "primary",
        *,
        car_space: bool = False,
        name: str = "",
        hidden: bool = False,
    ) -> "SubAssembly":
        op: Dict[str, Any] = {
            "op": "mate",
            "onto": onto,
            "at": self.to_world_pos(at) if car_space else [float(v) for v in at],
            "car_space": car_space,
            "part": part,
            "mine": [float(v) for v in mine],
            "rot": self.to_world_rot(local_rot),
            "colour": color,
            "hidden": hidden,
            "group": self.name,
        }
        if name:
            op["name"] = name
        self._ops.append(op)
        return self

    def commit(self, *, atomic: bool = False, strict: bool = False) -> Dict[str, Any]:
        """Commits queued ops. When `atomic=False`, executes each op individually (with `mirror_x` if set)
        so one blocked piece never silently aborts the rest of the subassembly!"""
        if not self._ops:
            return {"ok": True, "ids": [], "failed": [], "pieces": len(self.asm.pieces())}
        ops = list(self._ops)
        self._ops.clear()
        if atomic:
            return self.asm.batch(ops, mirror_x=self.mirror_x, atomic=True, group=self.name, strict=strict)

        all_ids: List[int] = []
        failed: List[str] = []
        for op in ops:
            r = self.asm.batch([op], mirror_x=self.mirror_x, atomic=True, group=self.name, strict=strict)
            if r.get("ok"):
                all_ids.extend(r.get("ids", []))
            else:
                failed.append(f"{op.get('part')}@{op.get('pos')}: {r.get('error')}")
        return {"ok": len(failed) == 0, "ids": all_ids, "failed": failed, "pieces": len(self.asm.pieces())}


# Sideways SNOT rotation matrices (det = +1):
R_SNOT_PX = mat_mul(rot_z(90.0), rot_y(90.0))   # local -Y -> +X outward, local +X -> +Z
R_SNOT_MZ = rot_x(90.0)                         # local -Y -> -Z forward, local +X -> +X
R_SNOT_PZ = mat_mul(rot_x(-90.0), rot_y(180.0)) # local -Y -> +Z rearward, local +X -> -X


def _pack_1d_spans(total_studs: int, catalog: Sequence[Tuple[int, str]]) -> List[Tuple[int, int, str]]:
    out: List[Tuple[int, int, str]] = []
    cur = 0
    while cur < total_studs:
        rem = total_studs - cur
        hit = next(((s, p) for s, p in catalog if s <= rem), None)
        if hit is None:
            break
        s, p = hit
        out.append((cur, s, p))
        cur += s
    return out


# ═════════════════════════════════════════════════════════════════════════════
# SubAssemblies 1 & 2: Monocoque Chassis Spine, Rocker Skirts & Live Wheels
# ═════════════════════════════════════════════════════════════════════════════


def build_collector_chassis_and_wheels(
    asm: Assembly,
    *,
    z_front: int = -380,
    z_rear: int = 380,
    z_front_axle: int = -240,
    z_rear_axle: int = 240,
    axle_y: float = -22.0,
    half_track_x: float = 130.0,
    bbs_wheels: bool = True,
    skirt_color: ColorSpec = "secondary",
    splitter_color: ColorSpec = "secondary",
    caliper_color: ColorSpec = "accent",
) -> Dict[str, Any]:
    kz0 = ((z_front + 79) // 80) * 80
    kz1 = (z_rear // 80) * 80

    with asm.zone("chassis_monocoque"):
        asm.build_keel_spine(100, kz0, kz1, y_floor=0, bottom_color="structure", top_color="trim")
        if z_front < kz0:
            asm.fill_layer(-100, 100, -8, z_front, kz0 + 40, "trim", kind="plate", stagger=1, allow_1x1=False)
            asm.fill_layer(-100, 100, 0, z_front, kz0, "structure", kind="plate", stagger=0, hidden=True, allow_1x1=False)
        if z_rear > kz1:
            asm.fill_layer(-100, 100, -8, kz1 - 40, z_rear, "trim", kind="plate", stagger=1, allow_1x1=False)
            asm.fill_layer(-100, 100, 0, kz1, z_rear, "structure", kind="plate", stagger=0, hidden=True, allow_1x1=False)

        # Recessed side rocker sill decks outside wheel wells (`z_axle ± 60`, matching `62361` foot seats!)
        f_bay_end = ((z_front_axle - 60) // 20) * 20
        m_bay_start = ((z_front_axle + 60) // 20) * 20
        m_bay_end = ((z_rear_axle - 60) // 20) * 20
        r_bay_start = ((z_rear_axle + 60) // 20) * 20

        # Front chin splitter platform (stays cleanly inside `X = -140..+140`, tapered to nose!)
        asm.fill_layer(-140, 140, -16, z_front, f_bay_end, splitter_color, kind="plate", stagger=1, allow_1x1=False)
        asm.fill_layer(-140, 140, -8, z_front, f_bay_end, splitter_color, kind="plate", stagger=0, allow_1x1=False)
        # Rear lower diffuser floor (`X = -140..+140`, `Z = r_bay_start..z_rear`)
        asm.fill_layer(-140, 140, -16, r_bay_start, z_rear, splitter_color, kind="plate", stagger=1, allow_1x1=False)
        asm.fill_layer(-140, 140, -8, r_bay_start, z_rear, splitter_color, kind="plate", stagger=0, allow_1x1=False)

        # Mid door lower rocker sill platforms (`X = ±100..±160`, `y = -8..-16`, smooth outer blade at `y = -24`,
        # SNOT bracket shelf at `X = ±120..±140, y = -24`! Leaves `z_front..z_front+40` and `z_rear-40..z_rear`
        # cleanly open for full-width 16w front/rear SNOT fascias!)
        for z_a, z_b in ((z_front + 40, f_bay_end), (m_bay_start, m_bay_end), (r_bay_start, z_rear - 40)):
            if z_b - z_a < 40:
                continue
            for sx in (1, -1):
                x_in, x_out = (80, 140) if sx > 0 else (-140, -80)
                x_u0, x_u1 = (100, 140) if sx > 0 else (-140, -100)
                x_s0, x_s1 = (120, 160) if sx > 0 else (-160, -120)
                asm.fill_layer(x_in, x_out, -16, z_a, z_b, skirt_color, kind="plate", stagger=1, allow_1x1=False)
                asm.fill_layer(x_u0, x_u1, -8, z_a, z_b, skirt_color, kind="plate", stagger=0, allow_1x1=False)
                asm.fill_layer(x_s0, x_s1, -16, z_a, z_b, skirt_color, kind="plate", stagger=0, allow_1x1=False)
                asm.tile_rect(140 if sx > 0 else -160, 160 if sx > 0 else -140, -24, z_a, z_b, skirt_color)
                asm.fill_layer(100 if sx > 0 else -140, 140 if sx > 0 else -100, -24, z_a, z_b, "structure", kind="plate", stagger=1, hidden=True, allow_1x1=False)

    # Live Running Gear (`44309` + `56145` + optional BBS `37195` + `98138`)
    out_pz = [0.0, 0.0, 1.0, 0.0, 1.0, 0.0, -1.0, 0.0, 0.0]
    out_mz = [0.0, 0.0, -1.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0]
    cap_r = [0.0, -1.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    with asm.zone("running_gear"):
        for tag, za in (("front", float(z_front_axle)), ("rear", float(z_rear_axle))):
            hub_top_y = axle_y - 10.0  # -32
            ops_w: List[Dict[str, Any]] = [
                {"op": "place", "part": "3700", "pos": [half_track_x - 60.0, hub_top_y, za], "rot": "r1", "colour": "structure", "hidden": True, "name": f"{tag}_hi"},
                {"op": "place", "part": "3700", "pos": [half_track_x - 40.0, hub_top_y, za], "rot": "r1", "colour": "structure", "hidden": True, "name": f"{tag}_ho"},
            ]
            if bbs_wheels:
                ops_w.extend([
                    {"op": "place", "part": "3705", "pos": [half_track_x - 40.0, axle_y, za], "rot": "r0", "colour": 0, "hidden": True},
                    {"op": "place", "part": "56145", "pos": [half_track_x, axle_y, za], "rot": out_pz, "colour": "rim"},
                    {"op": "place", "part": "44309", "pos": [half_track_x, axle_y, za], "rot": out_pz, "colour": 0},
                    {"op": "place", "part": "37195", "pos": [half_track_x + 16.0, axle_y, za], "rot": out_mz, "colour": 179},
                    {"op": "place", "part": "98138", "pos": [half_track_x + 24.0, axle_y, za], "rot": cap_r, "colour": caliper_color},
                ])
            else:
                ops_w.extend([
                    {"op": "place", "part": "3705", "pos": [half_track_x - 20.0, axle_y, za], "rot": "r0", "colour": 0, "hidden": True},
                    {"op": "place", "part": "56145", "pos": [half_track_x, axle_y, za], "rot": out_mz, "colour": "rim"},
                    {"op": "place", "part": "44309", "pos": [half_track_x, axle_y, za], "rot": out_mz, "colour": 0},
                ])
            asm.batch(ops_w, mirror_x=True, atomic=True, strict=True)
            asm.fill_layer(-100, 100, int(hub_top_y - 8), int(za - 20), int(za + 20), "structure", kind="plate", stagger=0, hidden=True)

    return {
        "f_bay_end": f_bay_end,
        "m_bay_start": m_bay_start,
        "m_bay_end": m_bay_end,
        "r_bay_start": r_bay_start,
    }


# ═════════════════════════════════════════════════════════════════════════════
# SubAssembly 3: Full-Height 4-Stud (80 LDU) Zero-Seam SNOT Door/Flank Engine
# ═════════════════════════════════════════════════════════════════════════════


def build_tall_snot_flank(
    asm: Assembly,
    *,
    z_start: int,
    z_end: int,
    y_sill: int = -24,
    x_bracket: int = 130,
    body_color: ColorSpec = "primary",
    lower_accent: Optional[ColorSpec] = None,
    upper_accent: Optional[ColorSpec] = None,
    handle_color: ColorSpec = "secondary",
    add_handle: bool = True,
    handle_z: Optional[int] = None,
    recess_intake: Optional[Tuple[int, int]] = None,
    intake_color: ColorSpec = "secondary",
    group: str = "snot_doors",
) -> Dict[str, int]:
    """Builds a single 2-stud-tall (40 LDU = 5 plates) SNOT flank band starting on `y_sill`
    (call at `y_sill = -24` for lower band `-24..-64` AND at `y_sill = -64` for upper band `-64..-104`
    -> total 80 LDU = 10 plates of 100% smooth, zero-seam sideways sheet metal!)."""
    stats = {"brackets": 0, "backing": 0, "skin": 0}
    plate_spans = [(8, "3034"), (6, "3795"), (4, "3020"), (2, "3022")]
    tile_spans = [(8, "4162"), (6, "6636"), (4, "2431"), (3, "63864"), (2, "3069b"), (1, "3070b")]

    def _build_band(zb0: int, zb1: int, y_base: int, x_br: int, row_cols: Tuple[ColorSpec, ColorSpec],
                    with_handle: bool, is_intake: bool) -> None:
        if zb1 - zb0 < 40:
            return
        # Ensure solid cantilevered bracket shelf at `y_base` spanning `X = (x_br - 30) .. (x_br + 10)`
        if y_base < -24:
            for sx in (1, -1):
                asm.fill_layer(
                    (x_br - 30) if sx > 0 else -(x_br + 10),
                    (x_br + 10) if sx > 0 else -(x_br - 30),
                    y_base, zb0, zb1, "structure", kind="plate", stagger=1, hidden=True, allow_1x1=False,
                )
        sub = SubAssembly(asm, group, mirror_x=True)
        for zc in range(zb0 + 20, zb1, 40):
            sub.place("99207", (float(x_br), float(y_base - 8), float(zc)), "r3", body_color if not is_intake else intake_color)
        rb = sub.commit(atomic=False, strict=False)
        stats["brackets"] += len(rb.get("ids", []))

        x_back = float(x_br + 22)
        x_skin = float(x_br + 30)
        y_mid = float(y_base - 20)
        n_studs = (zb1 - zb0) // 20
        for s0, slen, part in _pack_1d_spans(n_studs, plate_spans):
            zc = zb0 + (s0 + slen * 0.5) * 20.0
            sub.place(part, (x_back, y_mid, zc), R_SNOT_PX, body_color if not is_intake else intake_color)
        rbk = sub.commit(atomic=False, strict=False)
        stats["backing"] += len(rbk.get("ids", []))

        for row_i, (y_row, r_col) in enumerate(((float(y_base - 10), row_cols[0]), (float(y_base - 30), row_cols[1]))):
            if is_intake:
                for k in range(0, n_studs - 1, 2):
                    sub.place("2412b", (x_skin, y_row, zb0 + (k + 1.0) * 20.0), R_SNOT_PX, intake_color)
                continue
            if with_handle and row_i == 1 and n_studs >= 4:
                hz = handle_z if handle_z is not None else (zb0 + (n_studs // 2) * 20)
                h_idx = max(1, min(n_studs - 3, (hz - zb0) // 20))
                segs = [(0, h_idx, r_col, False), (h_idx, h_idx + 2, handle_color, True), (h_idx + 2, n_studs, r_col, False)]
            else:
                segs = [(0, n_studs, r_col, False)]
            for s0, s1, c_seg, is_h in segs:
                if is_h:
                    sub.place("2412b", (x_skin, y_row, zb0 + (s0 + 1.0) * 20.0), R_SNOT_PX, c_seg)
                else:
                    for ps0, pslen, ppart in _pack_1d_spans(s1 - s0, tile_spans):
                        zc = zb0 + (s0 + ps0 + pslen * 0.5) * 20.0
                        sub.place(ppart, (x_skin, y_row, zc), R_SNOT_PX, c_seg)
        rsk = sub.commit(atomic=False, strict=False)
        stats["skin"] += len(rsk.get("ids", []))

    segments: List[Tuple[int, int, int, bool]] = []
    if recess_intake is not None:
        iz0 = max(z_start, (recess_intake[0] // 20) * 20)
        iz1 = min(z_end, (recess_intake[1] // 20) * 20)
        if iz0 > z_start + 20:
            segments.append((z_start, iz0, x_bracket, False))
        if iz1 - iz0 >= 40:
            segments.append((iz0, iz1, x_bracket - 20, True))
        if z_end > iz1 + 20:
            segments.append((iz1, z_end, x_bracket, False))
    else:
        segments.append((z_start, z_end, x_bracket, False))

    rcols = (lower_accent if lower_accent is not None else body_color,
             upper_accent if upper_accent is not None else body_color)
    for zb0, zb1, x_br, is_in in segments:
        _build_band(zb0, zb1, y_sill, x_br, rcols, with_handle=(add_handle and not is_in), is_intake=is_in)
    return stats


# ═════════════════════════════════════════════════════════════════════════════
# SubAssembly 4: ZERO-Frog-Eye Flush Enclosed Wheel-Arch Fender (0 Keepouts!)
# ═════════════════════════════════════════════════════════════════════════════


def build_enclosed_fender_arch(
    asm: Assembly,
    *,
    z_axle: int,
    axle_y: float = -22.0,
    half_track_x: float = 130.0,
    crown_y: int = -104,
    arch_color: ColorSpec = "primary",
    fender_color: ColorSpec = "primary",
    inner_color: ColorSpec = "primary",
    group: str = "fender_arches",
) -> Dict[str, Any]:
    """ZERO-Frog-Eye, ZERO-Keepout Flush Enclosed Collector Wheel-Arch Fender!
    Note: Tyre top is at `axle_y - 54 = -76`, so inner arch bridging starts at `y = -88`
    (bottom `-80`, cleanly 4 LDU ABOVE the tyre keepout cylinder!), rising to `crown_y` (`-104` / `-112`)!"""
    y_mud = axle_y - 74.0  # -96.0
    x_mud = half_track_x + 20.0  # 150.0
    y_seat = int(y_mud + 24.0)  # -72.0

    with asm.zone(group):
        # 1. Cantilevered 2x4 (`3020` `r0` = 4 studs X [80..160] x 2 studs Z [±20]) arch foot seats at `z_axle ± 60`
        #    Anchors rigidly onto TWO+ stud columns (`X=90` & `X=110`) -> ZERO pivots, ZERO keepouts!
        sub = SubAssembly(asm, group, mirror_x=True)
        sub.place("3020", (120.0, float(y_seat), float(z_axle - 60)), "r0", fender_color)
        sub.place("3020", (120.0, float(y_seat), float(z_axle + 60)), "r0", fender_color)
        sub.commit(atomic=False, strict=False)

        # 2. Snap `62361` + wrapped `11477` curved shoulders + flush top plate/tile at `y_mud = -96`!
        sub.place("62361", (x_mud, y_mud, float(z_axle)), "r0", arch_color, name=f"arch62361_{z_axle}")
        sub.place("11477", (x_mud, y_mud + 16.0, float(z_axle - 40)), "r0", fender_color)
        sub.place("11477", (x_mud, y_mud + 16.0, float(z_axle + 40)), "r2", fender_color)
        if crown_y <= -112:
            # Widebody muscular rear haunch (`crown_y = -112`): place structural plate on `62361` so outer curved
            # `11477` arch flare sweeps cleanly over `X = ±120..±160` at `y = -112` (zero magenta gap!)
            sub.place("3023", (x_mud, y_mud - 8.0, float(z_axle)), "r1", fender_color)
        else:
            sub.place("3069b", (x_mud, y_mud - 8.0, float(z_axle)), "r1", fender_color)
        res_arch = sub.commit(atomic=True, strict=True)

        # 3. Inner fender crown bridge starting STRICTLY at `y = -88` (bottom `-80`, 4 LDU clear above tyre `-76`!)
        #    For widebody rear haunch (`crown_y <= -112`), stop `X = ±120..±140` at `-104` so outer `11477` widebody
        #    arch flares (`X = ±120..±160`, `pos_y = -104`, peaking at `-120`) sweep smoothly from the `-112` deck
        #    right down onto the `62361` mudguard lip with ZERO overlap and ZERO magenta gap!
        for y_l in range(-88, crown_y - 1, -8):
            x_hi = 120 if (crown_y <= -112 and y_l <= -112) else 140
            for sx in (1, -1):
                asm.fill_layer(
                    80 if sx > 0 else -x_hi, x_hi if sx > 0 else -80,
                    y_l, z_axle - 60, z_axle + 60, inner_color,
                    kind="plate", stagger=(abs(y_l) // 8) % 2, allow_1x1=False,
                )

        # 4. Sculpted curved fender crown (`11477` curving smoothly OUTWARD toward `62361`, + muscular widebody flare!)
        sub_c = SubAssembly(asm, group, mirror_x=True)
        if crown_y <= -112:
            for zc in range(z_axle - 50, z_axle + 51, 20):
                sub_c.place("11477", (140.0, -104.0, float(zc)), "r3", fender_color)
        else:
            for zc in range(z_axle - 50, z_axle + 51, 20):
                sub_c.place("11477", (120.0, float(crown_y), float(zc)), "r3", fender_color)
        sub_c.commit(atomic=False, strict=False)

    return res_arch


# ═════════════════════════════════════════════════════════════════════════════
# SubAssembly 5: FULL 12-STUD PANORAMIC CURVED GREENHOUSE (`6267`!)
# ═════════════════════════════════════════════════════════════════════════════


def build_panoramic_greenhouse_12w(
    asm: Assembly,
    *,
    z_cowl: int = -120,
    y_cowl: int = -104,
    extra_tilt_deg: float = 0.0,    # `6267` ALREADY has a built-in ~38° rake! 0° = Touring GT (H/W=0.72), 14° = Supercar (H/W=0.64)!
    roof_style: str = "fastback",   # "fastback" (Touring GT) | "buttress" (Mid-Engine Supercar)
    roof_color: ColorSpec = "secondary",
    pillar_color: ColorSpec = "primary",
    sail_color: ColorSpec = "primary",
    glass_color: ColorSpec = "glass",
    trim_color: ColorSpec = "secondary",
    z_rear_deck: int = 300,
    y_rear_deck: int = -112,
    group: str = "greenhouse_canopy",
) -> Dict[str, Any]:
    """Builds a **FULL 12-STUD-WIDE (`240 LDU`) Collector Greenhouse** using real curved `6267` (2x12x4)
    panoramic glass at TRUE automotive height (`y_roof ~ -200` for GT, `-184` for Supercar)!

    Key discovery: `6267` ALREADY has a built-in ~38° panoramic windscreen rake when mounted UPRIGHT (`0°`)!
      - At `extra_tilt_deg = 0°` (Touring GT): snaps directly onto the `y_cowl = -104` cowl deck with ZERO
        fragile clips — its top header sits cleanly at `y = -200` (`H/W = 0.725`, dead-on Big Cossie!) AND
        carries a rock-solid 12-stud-wide compound-curved roof (`15068`/`87079`/`93606`) directly on its 12 top studs!
      - At `extra_tilt_deg > 0°` (e.g. `14°` for Mid-Engine Supercar): mounts on twin `48336`+`60470b` cowl hinges
        to tilt the glass extra low & sleek (`52°` exotic rake, roof peak `y ~ -184`, `H/W = 0.64`!)!
    """
    info: Dict[str, Any] = {"windscreen": "6267", "extra_tilt_deg": extra_tilt_deg, "roof_style": roof_style}

    with asm.zone(group):
        if abs(extra_tilt_deg) < 0.5:
            # ── UPRIGHT NATURAL-RAKE 6267 (Touring GT — 0° extra tilt -> 38° natural curved rake, roof at y=-200!) ──
            # Bottom front anti-studs of `6267` are at local `(x, 96, -10)` -> place `6267` at `(0, y_cowl - 96, z_cowl)`!
            ws_y = float(y_cowl - 96)
            ws_z = float(z_cowl)
            asm.place("6267", (0.0, ws_y, ws_z), rot="r0", color=glass_color, name="ws12_glass", strict=True)
            # Delicate black wipers right in front of `6267` on the cowl (`Z = z_cowl - 30`)
            asm.place("32828", (30.0, float(y_cowl - 8), float(z_cowl - 20)), rot="r0", color=trim_color, strict=False)
            asm.place("32828", (-30.0, float(y_cowl - 8), float(z_cowl - 20)), rot="r0", color=trim_color, strict=False)

            # Roof front tie (`2445` 2x12 plate) mates DIRECTLY onto `6267`'s 12 top studs (`y = ws_y`, `z = ws_z + 10`)!
            # `2445` spans X=[-120..+120], Z=[-20..+20]; its front anti-stud row `z=-10` lands on `ws_z + 10` -> center `ws_z + 20`!
            roof_y = ws_y - 8.0   # -208 top of roof tie (wait: ws_y = -200, tie top = -208 -> actually `ws_y = -192` if y_cowl=-96!)
            asm.mate(
                "ws12_glass", (110.0, 0.0, 10.0),
                "2445", (110.0, 8.0, -10.0),
                rot="r0", color=roof_color, car_space=False, name="roof12_front_tie", strict=True,
            )
            # Main 6x12 roof structural deck (`3028`) spanning backward 6 studs!
            asm.mate(
                "roof12_front_tie", (110.0, 0.0, 10.0),
                "3028", (110.0, 8.0, -50.0),
                rot="r0", color=roof_color, car_space=False, name="roof12_main_deck", strict=True,
            )
            roof_z_front = ws_z + 10.0
            roof_z_rear = ws_z + 140.0
            info["roof_header_yz"] = (round(roof_y, 1), round(roof_z_front, 1))
        else:
            # ── EXTRA-TILTED EXOTIC 6267 (Mid-Engine Supercar — 14° extra tilt -> 52° sleek exotic rake!) ──
            r_tilt = rot_x(-abs(extra_tilt_deg))
            r_tilt_flip = mat_mul(r_tilt, rot_y(180.0))
            asm.place("48336", (60.0, float(y_cowl - 8), float(z_cowl)), rot="r2", color=trim_color, name="ws12_bar_r", strict=True)
            asm.place("48336", (-60.0, float(y_cowl - 8), float(z_cowl)), rot="r2", color=trim_color, name="ws12_bar_l", strict=True)
            clip_off = _mv(r_tilt, (0.0, 2.0, -20.0))
            clip_pos_r = _vsub((60.0, float(y_cowl - 6), float(z_cowl + 20)), clip_off)
            clip_pos_l = _vsub((-60.0, float(y_cowl - 6), float(z_cowl + 20)), clip_off)
            asm.place("60470b", clip_pos_r, rot=r_tilt, color=trim_color, name="ws12_clip_r", strict=True)
            asm.place("60470b", clip_pos_l, rot=r_tilt, color=trim_color, name="ws12_clip_l", strict=True)
            asm.mate(
                "ws12_clip_r", (10.0, 0.0, 0.0),
                "6267", (70.0, 96.0, -10.0),
                rot=r_tilt, color=glass_color, car_space=False, name="ws12_glass", strict=True,
            )
            ws_pos = _vadd(clip_pos_r, _mv(r_tilt, (-60.0, -96.0, 10.0)))
            tc_r = _vsub(_vadd(ws_pos, _mv(r_tilt, (70.0, 0.0, 10.0))), _mv(r_tilt_flip, (-10.0, 8.0, 0.0)))
            asm.mate("ws12_glass", (70.0, 0.0, 10.0), "60470b", (-10.0, 8.0, 0.0), rot=r_tilt_flip, color=trim_color, car_space=False, name="roof12_tc_r", strict=True)
            asm.mate("ws12_glass", (-70.0, 0.0, 10.0), "60470b", (10.0, 8.0, 0.0), rot=r_tilt_flip, color=trim_color, car_space=False, name="roof12_tc_l", strict=True)
            clip_world_r = _vadd(tc_r, _mv(r_tilt_flip, (0.0, 2.0, -20.0)))
            hdr_r = (60.0, clip_world_r[1] - 2.0, clip_world_r[2] + 20.0)
            hdr_l = (-60.0, hdr_r[1], hdr_r[2])
            asm.place("48336", hdr_r, rot="r0", color=trim_color, name="roof12_hdr_r", strict=True)
            asm.place("48336", hdr_l, rot="r0", color=trim_color, name="roof12_hdr_l", strict=True)
            asm.mate("roof12_hdr_r", (10.0, 0.0, 0.0), "2445", (70.0, 8.0, -10.0), rot="r0", color=roof_color, car_space=False, name="roof12_front_tie", strict=True)
            asm.mate("roof12_front_tie", (110.0, 0.0, 10.0), "3028", (110.0, 8.0, -50.0), rot="r0", color=roof_color, car_space=False, name="roof12_main_deck", strict=True)
            roof_y = float(hdr_r[1])
            roof_z_rear = float(hdr_r[2] + 120.0)
            info["roof_header_yz"] = (round(roof_y, 1), round(hdr_r[2], 1))

        info["roof_rear_z"] = round(roof_z_rear, 1)

        # ── Compound-Curved 12-Stud Roof Skin (Front Eyebrow + Crown Tiles + Lateral Curved Rails + Fastback Bows!) ──
        for x_s in (-100.0, -60.0, -20.0, 20.0, 60.0, 100.0):
            asm.mate("roof12_front_tie", (x_s + 10.0, 0.0, -10.0), "15068", (10.0, 0.0, -10.0), rot="r0", color=roof_color, car_space=False, strict=False)
        for x_c in (-60.0, -20.0, 20.0, 60.0):
            asm.mate("roof12_main_deck", (x_c + 10.0, 0.0, -30.0), "87079", (30.0, 8.0, 10.0), rot="r1", color=roof_color, car_space=False, strict=False)
        for z_rail in (-30.0, 10.0):
            asm.mate("roof12_main_deck", (90.0, 0.0, z_rail), "15068", (-10.0, 0.0, -10.0), rot="r3", color=roof_color, car_space=False, strict=False)
            asm.mate("roof12_main_deck", (-90.0, 0.0, z_rail), "15068", (10.0, 0.0, -10.0), rot="r1", color=roof_color, car_space=False, strict=False)

        if roof_style == "fastback":
            for x_b in (-60.0, -20.0, 20.0, 60.0):
                asm.mate("roof12_main_deck", (x_b + 10.0, 0.0, 50.0), "93606", (-10.0, 8.0, 30.0), rot="r2", color=roof_color, car_space=False, strict=False)
            asm.mate("roof12_main_deck", (90.0, 0.0, 50.0), "15068", (-10.0, 0.0, -10.0), rot="r2", color=roof_color, car_space=False, strict=False)
            asm.mate("roof12_main_deck", (-90.0, 0.0, 50.0), "15068", (10.0, 0.0, -10.0), rot="r2", color=roof_color, car_space=False, strict=False)
        else:
            for x_c in (-60.0, -20.0, 20.0, 60.0):
                asm.mate("roof12_main_deck", (x_c + 10.0, 0.0, 50.0), "3069b", (10.0, 8.0, 0.0), rot="r0", color=roof_color, car_space=False, strict=False)
            asm.mate("roof12_main_deck", (90.0, 0.0, 50.0), "11477", (0.0, 0.0, -10.0), rot="r3", color=roof_color, car_space=False, strict=False)
            asm.mate("roof12_main_deck", (-90.0, 0.0, 50.0), "11477", (0.0, 0.0, -10.0), rot="r1", color=roof_color, car_space=False, strict=False)

        # ── Solid Sculpted Tumblehome C-Pillar Sails / Mid-Engine Flying Buttresses ──
        # Grounded solidly onto the `y_rear_deck` rear haunches (`X = ±100..±140`), sweeping cleanly UPWARD to kiss
        # the trailing roof height (`roof_y - 8` -> ZERO air gap below roof!) with smooth curved slopes!
        z_sail_start = int(round((roof_z_rear - 40.0) / 20.0) * 20)
        z_sail_end = int(round(z_rear_deck / 20.0) * 20)
        y_top_sail = int(round((roof_y - 8.0) / 8.0) * 8)

        with asm.zone("c_pillar_sails"):
            y_layers = list(range(y_rear_deck - 8, y_top_sail - 1, -8))
            n_ly = max(1, len(y_layers))
            prev_z_hi = z_sail_end
            for li, yl in enumerate(y_layers):
                frac = li / max(1.0, n_ly - 1.0)
                z_hi = int(round((z_sail_end * (1.0 - frac) + (z_sail_start + 60) * frac) / 20.0) * 20)
                z_hi = max(z_sail_start + 40, min(prev_z_hi, z_hi))
                x_outer = 140 if frac < 0.48 else 120
                x_inner = 100 if roof_style == "buttress" else (80 if frac < 0.35 else 100)
                for sx in (1, -1):
                    x0 = x_inner if sx > 0 else -x_outer
                    x1 = x_outer if sx > 0 else -x_inner
                    asm.fill_layer(x0, x1, yl, z_sail_start, z_hi, sail_color, kind="plate", stagger=li % 2, allow_1x1=True)

                # Smoothly cap EVERY exposed rear fastback stair-step with `11477` / `29119` curved slopes!
                if li > 0 and prev_z_hi > z_hi:
                    sub_s = SubAssembly(asm, "c_pillar_sails", mirror_x=True)
                    z_cap = z_hi + 20 if (prev_z_hi - z_hi) >= 40 else z_hi + 10
                    if (prev_z_hi - z_hi) >= 40:
                        for sx_off in range(x_inner + 10, x_outer, 20):
                            sub_s.place("11477", (float(sx_off), float(yl + 8), float(z_cap)), "r2", sail_color)
                    else:
                        for sx_off in range(x_inner + 10, x_outer, 20):
                            sub_s.place("54200", (float(sx_off), float(yl + 8), float(z_cap)), "r2", sail_color)
                    sub_s.commit(atomic=False, strict=False)
                prev_z_hi = z_hi

            # Cap top crest of C-pillar sails smoothly (`11477` / `3069b`) -> ZERO exposed top studs!
            sub_top = SubAssembly(asm, "c_pillar_sails", mirror_x=True)
            for zc in range(z_sail_start + 20, prev_z_hi, 40):
                sub_top.place("3069b", (110.0, float(y_top_sail - 8), float(zc)), "r1", sail_color)
            sub_top.commit(atomic=False, strict=False)

            # Smooth lateral `54200` / `11477` tumblehome transition along the outer C-sail shoulder (`X = ±130`)!
            if len(y_layers) >= 4:
                mid_i = int(round(0.48 * (n_ly - 1)))
                y_step_mid = y_layers[max(0, mid_i - 1)]
                sub_tr = SubAssembly(asm, "c_pillar_sails", mirror_x=True)
                for zc in range(z_sail_start + 10, z_sail_end - 20, 20):
                    sub_tr.place("54200", (130.0, float(y_step_mid), float(zc)), "r3", sail_color)
                # Cap the exposed `X = ±130` lower shelf ledge at `y_rear_deck - 8` behind the sail too!
                for zc in range(z_sail_start + 10, z_sail_end + 10, 20):
                    sub_tr.place("3070b", (130.0, float(y_rear_deck - 16), float(zc)), "r0", sail_color)
                sub_tr.commit(atomic=False, strict=False)

            # Fastback Rear Window (Touring GT): continuous studless smoked Trans-Black (`40`) glass louvers!
            if roof_style == "fastback":
                for li in range(0, n_ly, 2):
                    yl = y_layers[li]
                    frac = li / max(1.0, n_ly - 1.0)
                    z_gl = int(round((z_sail_end * (1.0 - frac) + (z_sail_start + 60) * frac) / 20.0) * 20)
                    z_gl = max(z_sail_start + 40, z_gl)
                    asm.fill_layer(-100, 100, yl, z_gl - 40, z_gl, trim_color, kind="plate", stagger=(li // 2) % 2, allow_1x1=False)
                    sub_g = SubAssembly(asm, "c_pillar_sails", mirror_x=True)
                    for gx in (10.0, 30.0, 50.0, 70.0, 90.0):
                        sub_g.place("11477", (gx, float(yl), float(z_gl - 20)), "r2", glass_color)
                    sub_g.commit(atomic=False, strict=False)

        # ── Smoked Side Window Glass + Slim Gloss Black B-Pillars (`X = ±110`, closing side greenhouse!) ──
        with asm.zone(group):
            z_b = z_sail_start - 20
            sub_sg = SubAssembly(asm, group, mirror_x=True)
            # Gloss Black slim B-pillar post rising from door sill (`y_cowl`) to roof rail (`y_top_sail`)
            for yp in range(y_cowl - 24, y_top_sail - 1, -24):
                sub_sg.place("3005", (110.0, float(yp), float(z_b + 10)), "r0", trim_color)
            # Sleek smoked Trans-Black (`40`) side window glass (`3065` 1x2 trans-black bricks) flush inside tumblehome!
            for yp in range(y_cowl - 24, y_top_sail + 12, -24):
                sub_sg.place("3065", (110.0, float(yp), float(z_b - 20)), "r1", glass_color)
                sub_sg.place("3065", (110.0, float(yp), float(z_b - 60)), "r1", glass_color)
            sub_sg.commit(atomic=False, strict=False)

    return info


# ═════════════════════════════════════════════════════════════════════════════
# SubAssembly 6: Deep Recessed Multi-Layer SNOT Front Fascia & Headlights
# ═════════════════════════════════════════════════════════════════════════════


def build_recessed_front_fascia(
    asm: Assembly,
    *,
    z_front: int = -380,
    y_nose_top: int = -64,
    body_color: ColorSpec = "primary",
    grille_color: ColorSpec = "trim",
    splitter_color: ColorSpec = "secondary",
    headlens_color: ColorSpec = "headlens",
    amber_color: ColorSpec = "amber",
    group: str = "front_fascia",
) -> Dict[str, int]:
    """Deep full-width (16w!) multi-layer SNOT front grille, aggressive chin splitter with winglets,
    wrap-around DRL headlight buckets, and sweeping curved nose eyebrow — keeping `Z = z_front..z_front+40`
    100% clear for SNOT brackets!"""
    placed = 0
    with asm.zone(group):
        # 1. Full-width raised SNOT bracket plinth (`y = -24`, `X = -160..+160`, `Z = z_front+20..z_front+40`)
        #    ABOVE the `-16` chin splitter so forward-facing `99207` brackets (`pos_y = -32`, studs `-34` & `-54`) clear 100%!
        asm.fill_layer(-140, 140, -24, z_front + 20, z_front + 40, grille_color, kind="plate", stagger=0, allow_1x1=False)
        for sx in (1, -1):
            asm.fill_layer(120 if sx > 0 else -160, 160 if sx > 0 else -120, -16, z_front + 20, z_front + 60, splitter_color, kind="plate", stagger=1, allow_1x1=False)
            asm.fill_layer(120 if sx > 0 else -160, 160 if sx > 0 else -120, -24, z_front + 20, z_front + 40, splitter_color, kind="plate", stagger=0, allow_1x1=False)
        # Smooth dark chin splitter lip (`y = -24`, `Z = z_front..z_front+20`, full 14w + curved corner winglets!)
        sub = SubAssembly(asm, group, mirror_x=True)
        sub.place("2431", (40.0, -24.0, float(z_front + 10)), "r0", splitter_color)
        sub.place("3069b", (100.0, -24.0, float(z_front + 10)), "r0", splitter_color)
        sub.place("54200", (130.0, -16.0, float(z_front + 10)), "r3", splitter_color)
        placed += len(sub.commit(atomic=False, strict=False).get("ids", []))

        # 2. Full-width forward-facing `99207` grille & outer bumper cheek brackets (`bx = 20, 60, 100, 140`)!
        for bx in (20.0, 60.0, 100.0, 140.0):
            sub.place("99207", (bx, -32.0, float(z_front + 30)), "r0", grille_color if bx < 90 else body_color)
        placed += len(sub.commit(atomic=False, strict=False).get("ids", []))

        # Recessed radiator grille louvers (`2412b`) + sculpted outer cheeks + wrap-around glowing DRL headlights (`47`/`57`)!
        z_snot_face = float(z_front + 8)
        # Lower band (`y = -34`): full-width dark radiator grille + body bumper cheeks + curved outer wrap (`11477`)!
        sub.place("2412b", (20.0, -34.0, z_snot_face), R_SNOT_MZ, grille_color)
        sub.place("2412b", (60.0, -34.0, z_snot_face), R_SNOT_MZ, grille_color)
        sub.place("3069b", (100.0, -34.0, z_snot_face), R_SNOT_MZ, body_color)
        sub.place("11477", (140.0, -34.0, z_snot_face + 8.0), mat_mul(R_SNOT_MZ, rot_y(270.0)), body_color)
        # Upper band (`y = -54`): center grille + GLOWING TRANS-CLEAR (`47`) DRL + AMBER (`57`) OUTER INDICATOR!
        sub.place("2412b", (20.0, -54.0, z_snot_face), R_SNOT_MZ, grille_color)
        sub.place("2412b", (60.0, -54.0, z_snot_face), R_SNOT_MZ, grille_color)
        sub.place("3069b", (100.0, -54.0, z_snot_face), R_SNOT_MZ, headlens_color)
        sub.place("3070b", (130.0, -54.0, z_snot_face), R_SNOT_MZ, headlens_color)
        sub.place("3070b", (150.0, -54.0, z_snot_face), R_SNOT_MZ, amber_color)
        placed += len(sub.commit(atomic=False, strict=False).get("ids", []))

        # 3. Structural full-width nose shelf at `y = y_nose_top` (`-64` GT / `-56` Supercar) bridging `-360..-320`
        #    carrying sculpted headlight eyebrows (`85984`/`54200`/`49307`) & smooth nose curves!
        asm.fill_layer(-160, 160, y_nose_top, z_front + 20, z_front + 60, body_color, kind="plate", stagger=1, allow_1x1=False)
        for nx in (10.0, 30.0, 50.0, 70.0):
            sub.place("11477", (nx, float(y_nose_top), float(z_front + 40)), "r0", body_color)
        # Glowing Trans-Clear headlamp lens (`85984`) + Trans-Orange indicator (`54200`) + curved corner brow (`11477`)!
        sub.place("85984", (100.0, float(y_nose_top), float(z_front + 30)), "r0", headlens_color)
        sub.place("54200", (130.0, float(y_nose_top), float(z_front + 30)), "r0", amber_color)
        sub.place("11477", (150.0, float(y_nose_top), float(z_front + 40)), "r0", body_color)
        sub.place("49307", (130.0, float(y_nose_top), float(z_front + 50)), "r0", body_color)
        placed += len(sub.commit(atomic=False, strict=False).get("ids", []))

    return {"placed": placed}


# ═════════════════════════════════════════════════════════════════════════════
# SubAssembly 7: Recessed Rear Fascia, LED Taillights, Diffuser, Quad Exhausts & Wing
# ═════════════════════════════════════════════════════════════════════════════


def build_recessed_rear_fascia_and_wing(
    asm: Assembly,
    *,
    z_rear: int = 380,
    y_deck: int = -104,
    body_color: ColorSpec = "primary",
    trim_color: ColorSpec = "trim",
    taillens_color: ColorSpec = "taillens",
    amber_color: ColorSpec = "amber",
    chrome_color: ColorSpec = "chrome",
    wing_color: ColorSpec = "secondary",
    wing_height_y: int = -136,
    has_wing: bool = True,
    group: str = "rear_fascia_wing",
) -> Dict[str, int]:
    """Deep full-width (16w!) recessed SNOT rear taillight housing, dark diffuser with 0-pivot quad chrome
    exhaust cannons (`3062b`), and elevated twin-pedestal aerodynamic GT/Supercar rear wing with endplates!"""
    placed = 0
    with asm.zone(group):
        # 1. Full-width raised SNOT diffuser plinth (`y = -24`, `X = -160..+160`, `Z = z_rear-40..z_rear-20`)!
        asm.fill_layer(-140, 140, -24, z_rear - 40, z_rear - 20, trim_color, kind="plate", stagger=0, allow_1x1=False)
        for sx in (1, -1):
            asm.fill_layer(120 if sx > 0 else -160, 160 if sx > 0 else -120, -16, z_rear - 60, z_rear - 20, trim_color, kind="plate", stagger=1, allow_1x1=False)
            asm.fill_layer(120 if sx > 0 else -160, 160 if sx > 0 else -120, -24, z_rear - 40, z_rear - 20, trim_color, kind="plate", stagger=0, allow_1x1=False)
        # Smooth dark rear diffuser lip (`y = -24`, `Z = z_rear-20..z_rear`) + vertical diffuser strakes!
        sub = SubAssembly(asm, group, mirror_x=True)
        sub.place("2431", (40.0, -24.0, float(z_rear - 10)), "r0", trim_color)
        sub.place("3069b", (100.0, -24.0, float(z_rear - 10)), "r0", trim_color)
        sub.place("54200", (130.0, -16.0, float(z_rear - 10)), "r3", trim_color)
        placed += len(sub.commit(atomic=False, strict=False).get("ids", []))

        # Tier-1 full-width rearward SNOT brackets (`bx = 20, 60, 100, 140`, studs at `y = -34, -54`)
        for bx in (20.0, 60.0, 100.0, 140.0):
            sub.place("99207", (bx, -32.0, float(z_rear - 30)), "r2", trim_color if bx < 130 else body_color)
        placed += len(sub.commit(atomic=False, strict=False).get("ids", []))

        # Tier-2 full-width shelf at `y = -64` (`X = -160..+160`, `Z = z_rear - 60 .. z_rear - 20`)!
        asm.fill_layer(-160, 160, -64, z_rear - 60, z_rear - 20, trim_color, kind="plate", stagger=1, allow_1x1=False)
        # Tier-2 full-width rearward SNOT taillight brackets (`bx = 20, 60, 100, 140`, studs at `y = -74, -94`!)
        for bx in (20.0, 60.0, 100.0, 140.0):
            sub.place("99207", (bx, -72.0, float(z_rear - 30)), "r2", trim_color if bx < 130 else body_color)
        placed += len(sub.commit(atomic=False, strict=False).get("ids", []))

        # Full-Width Rear SNOT Skin at `z_snot_rear = z_rear - 8`:
        #   Lower diffuser (`y = -34`): dark louvers + ZERO-PIVOT QUAD CHROME `3062b` EXHAUST CANNONS!
        #   Mid bumper (`y = -54`): crisp White license plate + body bumper + curved outer corner wraps!
        #   Upper taillight bar (`y = -74`): FULL-WIDTH GLOWING TRANS-RED (`36`) LED BAR + AMBER (`57`) CORNERS!
        #   Top valence (`y = -94`): sleek body-colored Kamm-tail trim flush to `X = ±160`!
        z_snot_rear = float(z_rear - 8)
        sub.place("2412b", (20.0, -34.0, z_snot_rear), R_SNOT_PZ, trim_color)
        # Single `3062b` (1x1 round brick, anti-stud at local y=+24 -> world z = z_stud + 24 = z_rear + 8) -> ZERO PIVOTS!
        sub.place("3062b", (50.0, -34.0, float(z_rear + 8)), R_SNOT_PZ, chrome_color)
        sub.place("3062b", (70.0, -34.0, float(z_rear + 8)), R_SNOT_PZ, chrome_color)
        sub.place("3069b", (100.0, -34.0, z_snot_rear), R_SNOT_PZ, trim_color)
        sub.place("3069b", (140.0, -34.0, z_snot_rear), R_SNOT_PZ, body_color)

        sub.place("3069b", (20.0, -54.0, z_snot_rear), R_SNOT_PZ, "accent")     # Crisp White license plate!
        sub.place("3069b", (60.0, -54.0, z_snot_rear), R_SNOT_PZ, body_color)
        sub.place("3069b", (100.0, -54.0, z_snot_rear), R_SNOT_PZ, body_color)
        sub.place("3069b", (140.0, -54.0, z_snot_rear), R_SNOT_PZ, body_color)

        # Full-width glowing Trans-Red (`36`) LED taillight blade (`y = -74`) + outer amber signal (`57`)!
        sub.place("2431", (40.0, -74.0, z_snot_rear), R_SNOT_PZ, taillens_color)
        sub.place("2431", (120.0, -74.0, z_snot_rear), R_SNOT_PZ, taillens_color)
        # Center dark motorsport fascia emblem (`y = -74`, `X = ±10`) or full LED bar + outer corner amber cap at X=±150!
        sub.place("2431", (40.0, -94.0, z_snot_rear), R_SNOT_PZ, body_color)
        sub.place("2431", (120.0, -94.0, z_snot_rear), R_SNOT_PZ, body_color)
        placed += len(sub.commit(atomic=False, strict=False).get("ids", []))

        # Top full-width rear deck cap bridging `X = -160..+160, Z = z_rear - 60 .. z_rear - 20` at `y = y_deck` (`-104`)!
        asm.fill_layer(-160, 160, y_deck, z_rear - 60, z_rear - 20, body_color, kind="plate", stagger=1, allow_1x1=False)

        # 2. Elevated Twin-Pedestal Aerodynamic GT / Supercar Wing with Sculpted Endplates!
        if has_wing:
            y_cur = y_deck
            while y_cur > wing_height_y + 16:
                sub.place("3023", (90.0, float(y_cur - 8), float(z_rear - 40)), "r1", wing_color)
                y_cur -= 8
            placed += len(sub.commit(atomic=False, strict=False).get("ids", []))

            # Full 14-stud wing airfoil blade (`X = -140..+140`, `Z = z_rear - 60 .. z_rear - 20`)!
            wy = float(y_cur - 8)
            asm.place("3832", (0.0, wy, float(z_rear - 40)), rot="r0", color=wing_color, group=group, strict=False)
            sub.place("3020", (120.0, wy, float(z_rear - 40)), "r0", wing_color)
            placed += len(sub.commit(atomic=False, strict=False).get("ids", []))

            # Smooth studless airfoil top (`87079` + contrast sculpted endplates `11477` curving outward!)
            asm.place("87079", (0.0, wy - 8.0, float(z_rear - 40)), rot="r0", color=wing_color, group=group, strict=False)
            sub.place("87079", (80.0, wy - 8.0, float(z_rear - 40)), "r0", wing_color)
            sub.place("3069b", (130.0, wy - 8.0, float(z_rear - 40)), "r1", body_color)
            placed += len(sub.commit(atomic=False, strict=False).get("ids", []))

        # Smooth curved trailing lip capping remaining rear deck studs (`11477` & `49307`, skipping wing pedestals at X=±90!)
        for nx in (10.0, 30.0, 50.0, 70.0, 110.0, 130.0):
            sub.place("11477", (nx, float(y_deck), float(z_rear - 40)), "r2", body_color)
        sub.place("11477", (150.0, float(y_deck), float(z_rear - 40)), "r2", body_color)
        placed += len(sub.commit(atomic=False, strict=False).get("ids", []))

    return {"placed": placed}


# ═════════════════════════════════════════════════════════════════════════════
# SubAssembly 8: Collector Racing Cockpit Interior & Visible Mid-Engine V10 Bay
# ═════════════════════════════════════════════════════════════════════════════


def build_collector_interior_and_engine(
    asm: Assembly,
    *,
    y_floor: int = -8,     # Keel top is at `y = -8` -> first interior plate sits at `y = -16`!
    z_seats: int = 20,
    z_dash: int = -100,
    interior_color: ColorSpec = "interior",
    accent_color: ColorSpec = "accent",
    chrome_color: ColorSpec = "chrome",
    mid_engine_z: Optional[int] = None,
    group: str = "cockpit_interior",
) -> None:
    """Collector cockpit interior grounded directly onto the `-8` monocoque keel floor:
    bolstered bucket seats (`4079` + high racing headrests + contrast harness stripes), sculpted
    dashboard binnacle + gauge hood + center infotainment screen, asymmetric driver steering wheel
    (`3829c01`), center tunnel & chrome shifter (`4589`), plus optional visible twin-turbo V10 engine!"""
    with asm.zone(group):
        # Twin bolstered racing seats grounded solidly on `y_floor = -8`!
        sub = SubAssembly(asm, group, mirror_x=True)
        sub.place("3020", (60.0, float(y_floor - 8), float(z_seats)), "r1", interior_color)
        sub.place("4079", (60.0, float(y_floor - 16), float(z_seats - 20)), "r0", interior_color)
        # Sculpted high-back headrest rising behind `4079` (`Z = z_seats + 30`, ODD Z for 1x2 along X!)
        sub.place("3004", (60.0, float(y_floor - 32), float(z_seats + 30)), "r0", interior_color)
        sub.place("3023", (60.0, float(y_floor - 40), float(z_seats + 30)), "r0", accent_color)
        sub.place("85984", (60.0, float(y_floor - 40), float(z_seats + 30)), "r0", interior_color)
        sub.commit(atomic=False, strict=False)

        # Center transmission tunnel grounded on `y = -8` (`X = -20..+20`)
        asm.fill_layer(-20, 20, y_floor - 8, z_dash, z_seats + 60, interior_color, kind="plate", stagger=0, allow_1x1=False)
        asm.fill_layer(-20, 20, y_floor - 16, z_dash, z_seats + 40, interior_color, kind="plate", stagger=1, allow_1x1=False)
        # Leave `(±10, z_seats - 30)` untiled for shifter + start button, tile rest of center tunnel!
        asm.tile_rect(-20, 20, y_floor - 24, z_seats, z_seats + 40, interior_color)
        asm.tile_rect(-20, 20, y_floor - 24, z_dash + 20, z_seats - 40, interior_color)

        # Sculpted Dashboard across cockpit (`X = -100..+100`, `Z = z_dash - 20 .. z_dash + 20`)
        for yl in (y_floor - 8, y_floor - 16, y_floor - 24, y_floor - 32):
            asm.fill_layer(-100, 100, yl, z_dash - 20, z_dash + 20, interior_color, kind="plate", stagger=(abs(yl) // 8) % 2, allow_1x1=False)

        # Asymmetric driver steering wheel (`3829c01`), gauge binnacle (`85984`), center infotainment (`3069b`),
        # and chrome motorsport shifter (`4589`, anti-stud at y=+24 -> sits on y=-24 tunnel -> pos_y = -48)!
        asm.set_options(asymmetric=True)
        asm.place("3829c01", (-50.0, float(y_floor - 40), float(z_dash + 10)), rot="r2", color=0, group=group, strict=False)
        asm.place("85984", (-60.0, float(y_floor - 32), float(z_dash - 10)), rot="r0", color=0, group=group, strict=False)
        asm.place("3069b", (0.0, float(y_floor - 40), float(z_dash - 10)), rot="r0", color=47, group=group, strict=False)
        asm.place("4589", (-10.0, float(y_floor - 40), float(z_seats - 30)), rot="r0", color=chrome_color, group=group, strict=False)
        asm.place("98138", (10.0, float(y_floor - 24), float(z_seats - 30)), rot="r0", color=4, group=group, strict=False)
        asm.set_options(asymmetric=False)
        # Smooth studless dashboard top tiles around steering wheel & gauges!
        asm.tile_rect(-100, 100, y_floor - 40, z_dash - 20, z_dash + 20, interior_color)

        # Optional Visible Sculpted Mid-Engine Twin-Turbo V10 Block!
        if mid_engine_z is not None:
            with asm.zone("mid_engine_bay"):
                asm.fill_layer(-80, 80, y_floor - 8, mid_engine_z - 80, mid_engine_z + 80, "trim", kind="plate", stagger=0, allow_1x1=False)
                asm.fill_layer(-60, 60, y_floor - 32, mid_engine_z - 60, mid_engine_z + 60, "trim", kind="brick", stagger=1, allow_1x1=False)
                asm.fill_layer(-60, 60, y_floor - 56, mid_engine_z - 60, mid_engine_z + 60, "trim", kind="brick", stagger=0, allow_1x1=False)
                sub_e = SubAssembly(asm, "mid_engine_bay", mirror_x=True)
                sub_e.place("6636", (50.0, float(y_floor - 64), float(mid_engine_z)), "r1", accent_color)
                sub_e.place("2412b", (30.0, float(y_floor - 64), float(mid_engine_z - 30)), "r1", chrome_color)
                sub_e.place("2412b", (30.0, float(y_floor - 64), float(mid_engine_z + 10)), "r1", chrome_color)
                sub_e.place("2412b", (30.0, float(y_floor - 64), float(mid_engine_z + 50)), "r1", chrome_color)
                sub_e.place("3069b", (10.0, float(y_floor - 64), float(mid_engine_z)), "r1", 0)
                sub_e.commit(atomic=False, strict=False)
