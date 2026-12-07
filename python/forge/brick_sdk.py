"""BrickSDK — Ergonomic, transactional Structure-as-Code SDK backed by C++20 `bm forge serve`.

Provides:
- Persistent sub-millisecond physics/collision/colour checking & O(1) checkpoint/rollback
- Automatic running-bond staggered brick/plate packing (`fill_layer`, `tile_rect`)
- Automatic SNOT wall & pinstripe builder (`snot_wall`)
- Exact trigonometric hinged pillar/panel beams with flush-stop locking (`hinge_beam`)
- Scale-agnostic propulsion builders (Icons 1:13 BBS/Sport, Speed Champ, Off-Road, F1, Tracks, Rotors)
- 6-View Metal `bmshot` Studio Inspection Sheet including Roof-Off Interior Cutaway (`render_sheet`)
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BM_BIN = REPO_ROOT / "native" / "build" / "tools" / "bm" / "bm"
DEFAULT_BMSHOT_BIN = REPO_ROOT / "native" / "build" / "render" / "bmshot"
DEFAULT_LDRAW_DIR = REPO_ROOT / "public" / "ldraw"

ColorSpec = Union[int, str]
RotSpec = Union[str, int, Sequence[float]]
Vec3Like = Sequence[float]


class ForgeError(RuntimeError):
    """Raised when `bm forge serve` rejects an invalid placement, mate, colour, or command."""


# Standard plate & brick catalogs for running-bond staggered filling: (part, width_studs_X, depth_studs_Z)
PLATE_CATALOG: List[Tuple[str, int, int]] = [
    ("3028", 12, 6), ("3029", 12, 4), ("3033", 10, 6), ("3030", 10, 4),
    ("3036", 8, 6),  ("3035", 8, 4),  ("3032", 6, 4),  ("3031", 4, 4),
    ("2445", 12, 2), ("3832", 10, 2), ("3034", 8, 2),  ("3795", 6, 2),
    ("3020", 4, 2),  ("3021", 3, 2),  ("3022", 2, 2),
    ("4477", 10, 1), ("3460", 8, 1),  ("3666", 6, 1),  ("3710", 4, 1),
    ("3623", 3, 1),  ("3023", 2, 1),  ("3024", 1, 1),
]

BRICK_CATALOG: List[Tuple[str, int, int]] = [
    ("3001", 4, 2), ("3002", 3, 2), ("3003", 2, 2),
    ("3008", 8, 1), ("3009", 6, 1), ("3010", 4, 1),
    ("3622", 3, 1), ("3004", 2, 1), ("3005", 1, 1),
]

TILE_CATALOG: List[Tuple[str, int, int]] = [
    ("87079", 4, 2), ("26603", 3, 2), ("3068b", 2, 2),
    ("4162", 8, 1),  ("6636", 6, 1),  ("2431", 4, 1),
    ("63864", 3, 1), ("3069b", 2, 1), ("3070b", 1, 1),
]


def rot_x(deg: float) -> List[float]:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return [1.0, 0.0, 0.0, 0.0, c, -s, 0.0, s, c]


def rot_y(deg: float) -> List[float]:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return [c, 0.0, s, 0.0, 1.0, 0.0, -s, 0.0, c]


def rot_z(deg: float) -> List[float]:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return [c, -s, 0.0, s, c, 0.0, 0.0, 0.0, 1.0]


def mat_mul(a: Sequence[float], b: Sequence[float]) -> List[float]:
    return [
        a[0] * b[0] + a[1] * b[3] + a[2] * b[6],
        a[0] * b[1] + a[1] * b[4] + a[2] * b[7],
        a[0] * b[2] + a[1] * b[5] + a[2] * b[8],
        a[3] * b[0] + a[4] * b[3] + a[5] * b[6],
        a[3] * b[1] + a[4] * b[4] + a[5] * b[7],
        a[3] * b[2] + a[4] * b[5] + a[5] * b[8],
        a[6] * b[0] + a[7] * b[3] + a[8] * b[6],
        a[6] * b[1] + a[7] * b[4] + a[8] * b[7],
        a[6] * b[2] + a[7] * b[5] + a[8] * b[8],
    ]


@dataclass
class VerifyReport:
    passed: bool
    pieces: int
    unique_lots: int
    exposed_top_studs: int
    bbox_ldu: Dict[str, float]
    gates: Dict[str, Dict[str, Any]]
    faults: List[Dict[str, Any]]
    elapsed_ms: int

    def faults_by_group(self) -> Dict[str, List[Dict[str, Any]]]:
        out: Dict[str, List[Dict[str, Any]]] = {}
        for f in self.faults:
            grps = f.get("groups") or ["unknown"]
            for g in grps:
                out.setdefault(g, []).append(f)
        return out

    def summary(self) -> str:
        verdict = "PASS" if self.passed else "FAIL"
        w = self.bbox_ldu.get("width", 0.0) / 20.0
        l = self.bbox_ldu.get("length", 0.0) / 20.0
        h = self.bbox_ldu.get("height", 0.0) / 24.0
        lines = [
            f"VERDICT {verdict} | {self.pieces} pcs ({self.unique_lots} lots) | "
            f"{w:.1f}w x {l:.1f}L x {h:.1f}H | exposed_studs={self.exposed_top_studs} | {self.elapsed_ms} ms"
        ]
        for name, g in self.gates.items():
            tag = "PASS" if g["pass"] else "FAIL"
            kind = "hard" if g["hard"] else "soft"
            lines.append(f"  {name:10s} {kind:4s} {tag:4s} faults={g['faults']:2d}  {g['summary']}")
        return "\n".join(lines)


class ForgeClient:
    """Persistent stdio JSON-RPC client talking to `bm forge serve`."""

    def __init__(
        self,
        bm_bin: Path = DEFAULT_BM_BIN,
        bmshot_bin: Path = DEFAULT_BMSHOT_BIN,
        ldraw_dir: Path = DEFAULT_LDRAW_DIR,
    ) -> None:
        self.bm_bin = Path(bm_bin)
        self.bmshot_bin = Path(bmshot_bin)
        self.ldraw_dir = Path(ldraw_dir)
        self._proc: Optional[subprocess.Popen[str]] = None
        self._part_cache: Dict[str, Dict[str, Any]] = {}
        self._req_id = 0

    def start(self) -> Dict[str, Any]:
        if self._proc is not None and self._proc.poll() is None:
            return self.call({"cmd": "ping"})
        env = {**os.environ, "BM_LDRAW_DIR": str(self.ldraw_dir)}
        self._proc = subprocess.Popen(
            [str(self.bm_bin), "forge", "serve"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
        )
        assert self._proc.stdout is not None
        banner = self._proc.stdout.readline()
        if not banner:
            err = self._proc.stderr.read() if self._proc.stderr else ""
            raise ForgeError(f"bm forge serve failed to start: {err}")
        info = json.loads(banner)
        if not info.get("ready"):
            raise ForgeError(f"bm forge serve unexpected banner: {info}")
        return info

    def close(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            try:
                self.call({"cmd": "quit"})
            except Exception:
                pass
            try:
                self._proc.wait(timeout=2.0)
            except Exception:
                self._proc.kill()
        self._proc = None

    def __enter__(self) -> "ForgeClient":
        self.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def call(self, req: Dict[str, Any]) -> Dict[str, Any]:
        if self._proc is None or self._proc.poll() is not None:
            self.start()
        assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
        self._req_id += 1
        payload = dict(req)
        payload["req_id"] = self._req_id
        self._proc.stdin.write(json.dumps(payload) + "\n")
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            err = self._proc.stderr.read() if self._proc.stderr else ""
            raise ForgeError(f"bm forge serve terminated unexpectedly: {err}")
        return json.loads(line)

    def part_info(self, part: str) -> Dict[str, Any]:
        key = part.lower().removesuffix(".dat")
        if key not in self._part_cache:
            r = self.call({"cmd": "part_info", "part": key})
            if not r.get("ok"):
                raise ForgeError(r.get("error", f"part_info failed for {part}"))
            self._part_cache[key] = r
        return self._part_cache[key]


class Assembly:
    """High-level transactional LEGO vehicle assembly workspace."""

    def __init__(
        self,
        client: ForgeClient,
        palette: Union[str, Dict[str, int]] = "hot_rod",
        check_overlaps: bool = True,
        check_colours: bool = True,
    ) -> None:
        self.client = client
        self.current_group = "structural_core"
        self.palette = palette
        self.reset(palette=palette, check_overlaps=check_overlaps, check_colours=check_colours)

    def reset(
        self,
        palette: Union[str, Dict[str, int]] = "hot_rod",
        check_overlaps: bool = True,
        check_colours: bool = True,
    ) -> None:
        self.palette = palette
        r = self.client.call({
            "cmd": "reset",
            "palette": palette,
            "check_overlaps": check_overlaps,
            "check_colours": check_colours,
        })
        if not r.get("ok"):
            raise ForgeError(r.get("error", "reset failed"))

    def set_group(self, group: str) -> None:
        self.current_group = group
        self.client.call({"cmd": "set_options", "group": group})

    def set_options(
        self,
        *,
        check_overlaps: Optional[bool] = None,
        check_colours: Optional[bool] = None,
        asymmetric: Optional[bool] = None,
        palette: Optional[Union[str, Dict[str, int]]] = None,
    ) -> None:
        req: Dict[str, Any] = {"cmd": "set_options"}
        if check_overlaps is not None:
            req["check_overlaps"] = check_overlaps
        if check_colours is not None:
            req["check_colours"] = check_colours
        if asymmetric is not None:
            req["asymmetric"] = asymmetric
        if palette is not None:
            req["palette"] = palette
        self.client.call(req)

    def checkpoint(self) -> int:
        r = self.client.call({"cmd": "checkpoint"})
        if not r.get("ok"):
            raise ForgeError(r.get("error", "checkpoint failed"))
        return int(r["snap_id"])

    def rollback(self, snap_id: int, drop_newer: bool = True) -> int:
        r = self.client.call({"cmd": "rollback", "snap_id": snap_id, "drop_newer": drop_newer})
        if not r.get("ok"):
            raise ForgeError(r.get("error", "rollback failed"))
        return int(r["pieces"])

    @contextmanager
    def transaction(self):
        """Executes a block atomically; rolls back to checkpoint automatically on any error."""
        snap = self.checkpoint()
        try:
            yield snap
        except Exception:
            self.rollback(snap)
            raise

    @contextmanager
    def zone(self, name: str):
        """Scopes all placements inside the block to Studio submodel `name`."""
        prev = self.current_group
        self.set_group(name)
        try:
            yield self
        finally:
            self.set_group(prev)

    def root(
        self,
        part: str,
        pos: Vec3Like = (0.0, 0.0, 0.0),
        rot: RotSpec = "r0",
        color: ColorSpec = "structure",
        name: str = "base",
        group: Optional[str] = None,
    ) -> int:
        r = self.client.call({
            "cmd": "root",
            "part": part,
            "pos": list(pos),
            "rot": list(rot) if isinstance(rot, (list, tuple)) else rot,
            "colour": color,
            "group": group or self.current_group,
            "name": name,
            "label": name,
        })
        if not r.get("ok"):
            raise ForgeError(f"root({part}): {r.get('error')}")
        return int(r["id"])

    def place(
        self,
        part: str,
        pos: Vec3Like,
        rot: RotSpec = "r0",
        color: ColorSpec = "primary",
        name: str = "",
        group: Optional[str] = None,
        hidden: bool = False,
        dry_run: bool = False,
        strict: bool = True,
    ) -> Optional[int]:
        r = self.client.call({
            "cmd": "place",
            "part": part,
            "pos": [float(v) for v in pos],
            "rot": [float(v) for v in rot] if isinstance(rot, (list, tuple)) else rot,
            "colour": color,
            "group": group or self.current_group,
            "name": name,
            "label": name or part,
            "hidden": hidden,
            "dry_run": dry_run,
        })
        if not r.get("ok"):
            if strict:
                raise ForgeError(f"place({part} @ {pos}): {r.get('error')}")
            return None
        return int(r["id"])

    def mate(
        self,
        onto: Union[int, str],
        at: Vec3Like,
        part: str,
        mine: Vec3Like,
        rot: RotSpec = "r0",
        color: ColorSpec = "primary",
        *,
        car_space: bool = True,
        name: str = "",
        group: Optional[str] = None,
        hidden: bool = False,
        dry_run: bool = False,
        strict: bool = True,
    ) -> Optional[int]:
        req: Dict[str, Any] = {
            "cmd": "mate",
            "onto": onto,
            "at": [float(v) for v in at],
            "car_space": car_space,
            "part": part,
            "mine": [float(v) for v in mine],
            "rot": [float(v) for v in rot] if isinstance(rot, (list, tuple)) else rot,
            "colour": color,
            "group": group or self.current_group,
            "name": name,
            "label": name or part,
            "hidden": hidden,
            "dry_run": dry_run,
        }
        r = self.client.call(req)
        if not r.get("ok"):
            if strict:
                raise ForgeError(f"mate({part} onto {onto} @ {at}): {r.get('error')}")
            return None
        return int(r["id"])

    def batch(
        self,
        ops: List[Dict[str, Any]],
        *,
        mirror_x: bool = False,
        atomic: bool = True,
        group: Optional[str] = None,
        strict: bool = True,
    ) -> Dict[str, Any]:
        grp = group or self.current_group
        norm_ops = []
        for op in ops:
            o = dict(op)
            o.setdefault("group", grp)
            if "color" in o and "colour" not in o:
                o["colour"] = o.pop("color")
            norm_ops.append(o)
        r = self.client.call({"cmd": "batch", "ops": norm_ops, "mirror_x": mirror_x, "atomic": atomic})
        if not r.get("ok") and strict:
            raise ForgeError(f"batch(mirror_x={mirror_x}) failed at op {r.get('failed_index')}: {r.get('error')}")
        return r

    def free_ports(
        self,
        *,
        group: str = "",
        piece_id: int = -1,
        bbox: Optional[Sequence[float]] = None,
        normal: Optional[Vec3Like] = None,
        male: Optional[bool] = None,
        limit: int = 256,
    ) -> List[Dict[str, Any]]:
        req: Dict[str, Any] = {"cmd": "free_ports", "limit": limit}
        if group:
            req["group"] = group
        if piece_id >= 0:
            req["piece_id"] = piece_id
        if bbox is not None:
            req["bbox"] = [float(v) for v in bbox]
        if normal is not None:
            req["normal"] = [float(v) for v in normal]
        if male is not None:
            req["male"] = male
        r = self.client.call(req)
        return list(r.get("ports", []))

    def pieces(self, group: str = "") -> List[Dict[str, Any]]:
        r = self.client.call({"cmd": "pieces", "group": group})
        return list(r.get("pieces", []))

    def load_recipe(self, text: str, file: str = "inline.car8", flags: Sequence[str] = ()) -> int:
        r = self.client.call({"cmd": "load_recipe", "text": text, "file": file, "flags": list(flags)})
        if not r.get("ok"):
            raise ForgeError(r.get("error", "load_recipe failed"))
        return int(r["placed"])

    # ─── High-Level Scale-Agnostic AFOL Primitives ───

    def fill_layer(
        self,
        x0: int,
        x1: int,
        y_top: int,
        z0: int,
        z1: int,
        color: ColorSpec,
        *,
        kind: str = "plate",  # "plate" | "brick" | "tile"
        stagger: int = 0,
        hidden: bool = False,
        group: Optional[str] = None,
        skip_cells: Optional[set[Tuple[int, int]]] = None,
        reverse_z: bool = False,
        allow_1x1: bool = True,
    ) -> List[int]:
        """Packs an arbitrary rectangular region [x0..x1] x [z0..z1] (in LDU, multiples of 20)
        at top surface `y_top` using staggered running-bond LEGO plates, bricks, or tiles!

        Every candidate placement is checked against live `bmcore` geometry & connectivity;
        cells that clash or cannot attach are gracefully skipped so keep-outs stay clean.
        """
        catalog = TILE_CATALOG if kind == "tile" else (BRICK_CATALOG if kind == "brick" else PLATE_CATALOG)
        if not allow_1x1:
            catalog = [c for c in catalog if not (c[1] == 1 and c[2] == 1)]
        nx = (x1 - x0) // 20
        nz = (z1 - z0) // 20
        if nx <= 0 or nz <= 0:
            return []
        used = [[False] * nz for _ in range(nx)]
        if skip_cells:
            for ix in range(nx):
                for iz in range(nz):
                    if (x0 + ix * 20 + 10, z0 + iz * 20 + 10) in skip_cells:
                        used[ix][iz] = True

        # Build candidate orientations (rot_order alternates with stagger for true running-bond interlock!)
        orient_order = [0, 1] if (stagger % 2 == 0) else [1, 0]
        placed: List[int] = []
        grp = group or self.current_group
        z_order = range(nz - 1, -1, -1) if reverse_z else range(nz)

        for iz in z_order:
            for ix in range(nx):
                if used[ix][iz]:
                    continue
                did_place = False
                # Compute max free span right/down so we skip impossible sizes cleanly and cap failed RPCs
                max_w_free = 0
                while ix + max_w_free < nx and not used[ix + max_w_free][iz]:
                    max_w_free += 1
                max_d_free = 0
                if reverse_z:
                    while iz - max_d_free >= 0 and not used[ix][iz - max_d_free]:
                        max_d_free += 1
                else:
                    while iz + max_d_free < nz and not used[ix][iz + max_d_free]:
                        max_d_free += 1
                tries = 0
                for part, pw, pd in catalog:
                    if tries >= 4:
                        break
                    for rot_idx in orient_order:
                        w = pw if rot_idx == 0 else pd
                        d = pd if rot_idx == 0 else pw
                        if w > max_w_free or d > max_d_free:
                            continue
                        iz_start = iz - d + 1 if reverse_z else iz
                        if iz_start < 0 or iz_start + d > nz:
                            continue
                        if any(used[ix + dx][iz_start + dz] for dx in range(w) for dz in range(d)):
                            continue
                        cx = x0 + (ix + w / 2.0) * 20.0
                        cz = z0 + (iz_start + d / 2.0) * 20.0
                        rot_s = "r0" if rot_idx == 0 else "r1"
                        tries += 1
                        pid = self.place(
                            part, (cx, y_top, cz), rot=rot_s, color=color,
                            group=grp, hidden=hidden, strict=False,
                        )
                        if pid is not None:
                            for dx in range(w):
                                for dz in range(d):
                                    used[ix + dx][iz_start + dz] = True
                            placed.append(pid)
                            did_place = True
                            break
                        if tries >= 4:
                            break
                    if did_place:
                        break
        return placed

    def build_keel_spine(
        self,
        half_w_keel: int,
        z0: int,
        z1: int,
        y_floor: int = 0,
        *,
        bottom_color: ColorSpec = "structure",
        top_color: ColorSpec = "trim",
        group: Optional[str] = None,
    ) -> List[int]:
        """Deterministically builds a 100% interlocked 2-plate running-bond central keel spine
        spanning X = [-half_w_keel..+half_w_keel], Z = [z0..z1] in < 20 ms!
        Uses 4-stud-long bottom plates (`z` seams at multiples of 80) bridged by offset top plates
        (`z` seams shifted by 40 LDU) so ANY vehicle length (16L..60L) locks rigidly with 0 search!
        """
        placed: List[int] = []
        grp = group or self.current_group
        w_studs = (2 * half_w_keel) // 20
        # Choose plate width matching keel width (prefer single wide plates: 12, 10, 8, 6, 4)
        # Catalog of (part, width_X, depth_Z=4 studs = 80 LDU):
        w_map_4 = {12: "3029", 10: "3030", 8: "3035", 6: "3032", 4: "3031"}
        # Split keel width into 1 or 2 strips along X
        strips: List[Tuple[str, float]] = []
        if w_studs in w_map_4:
            strips.append((w_map_4[w_studs], 0.0))
        elif w_studs == 10:
            strips.append(("3030", 0.0))
        elif w_studs % 2 == 0 and (w_studs // 2) in w_map_4:
            sw = w_studs // 2
            strips.append((w_map_4[sw], -(sw * 10.0)))
            strips.append((w_map_4[sw], +(sw * 10.0)))
        else:
            # Fallback: tile across X using 4x4 (`3031`) and 2x4 (`3020`)
            x_cur = -half_w_keel
            while x_cur < half_w_keel:
                rem = (half_w_keel - x_cur) // 20
                if rem >= 4:
                    strips.append(("3031", x_cur + 40.0))
                    x_cur += 80
                else:
                    strips.append(("3020", x_cur + 20.0))
                    x_cur += 40

        # Build z-segments of length 80 LDU (4 studs) starting from z_mid outward in BOTH directions!
        z_mid = ((z0 + z1) // 2 // 80) * 80
        # Collect bottom segment centers (length 80, spanning [zb..zb+80])
        bot_zs = list(range(z0, z1, 80))
        # Sort outward from center so every bridge plate attaches immediately to the already-built core!
        bot_zs.sort(key=lambda z: abs((z + 40) - z_mid))

        # Place root at center bottom segment
        c0 = bot_zs[0] + 40.0
        for si, (part, cx) in enumerate(strips):
            if si == 0 and not self.pieces():
                placed.append(self.root(part, (cx, float(y_floor), c0), rot="r0", color=bottom_color, name="keel_root", group=grp))
            else:
                pid = self.place(part, (cx, float(y_floor), c0), rot="r0", color=bottom_color, hidden=True, group=grp, strict=False)
                if pid is not None:
                    placed.append(pid)

        # Zipper outward toward -Z (front) and +Z (rear): top bridge -> bottom plate -> top bridge!
        for direction in (-1, +1):
            cur_z = bot_zs[0]
            while True:
                next_z = cur_z + direction * 80
                if next_z < z0 or next_z + 80 > z1:
                    break
                # Bridge plate sits on y_floor - 8 spanning half of cur_z and half of next_z!
                bridge_cz = (cur_z + 40.0) + direction * 40.0
                for part, cx in strips:
                    pid = self.place(part, (cx, float(y_floor - 8), bridge_cz), rot="r0", color=top_color, group=grp, strict=False)
                    if pid is not None:
                        placed.append(pid)
                # Next bottom plate sits at y_floor under the cantilevered half of bridge!
                next_cz = next_z + 40.0
                for part, cx in strips:
                    pid = self.place(part, (cx, float(y_floor), next_cz), rot="r0", color=bottom_color, hidden=True, group=grp, strict=False)
                    if pid is not None:
                        placed.append(pid)
                cur_z = next_z

        # Cap both front and rear ends at y_floor - 8 so the entire keel top is 100% flush!
        for end_cz in (z0 + 20.0, z1 - 20.0):
            # 2-stud-deep cap plate (`3832` 2x10, `3034` 2x8, `3795` 2x6, `3020` 2x4)
            cap_map = {12: "2445", 10: "3832", 8: "3034", 6: "3795", 4: "3020"}
            if w_studs in cap_map:
                pid = self.place(cap_map[w_studs], (0.0, float(y_floor - 8), end_cz), rot="r0", color=top_color, group=grp, strict=False)
                if pid is not None:
                    placed.append(pid)
        return placed

    def fill_monocoque_deck(
        self,
        x0: int,
        x1: int,
        y_floor: int,
        z0: int,
        z1: int,
        *,
        bottom_color: ColorSpec = "structure",
        top_color: ColorSpec = "trim",
        skip_cells: Optional[set[Tuple[int, int]]] = None,
        top_skip_cells: Optional[set[Tuple[int, int]]] = None,
        group: Optional[str] = None,
        max_rounds: int = 8,
    ) -> List[int]:
        """Grows a 100% interlocked, running-bond 2-plate-thick structural monocoque chassis deck
        outward in BOTH -Z (front) and +Z (rear) directions from an already-rooted center plate!

        Alternates top bridge plates (`y_floor - 8`) and bottom floor plates (`y_floor`) so any
        length/width vehicle (8w to 28w, 16L to 60L) zippers together with 0 disconnected parts!
        """
        placed: List[int] = []
        t_skip = set(skip_cells or ()) | set(top_skip_cells or ())
        for rnd in range(max_rounds):
            rev = (rnd % 2 == 1)
            p_top = self.fill_layer(
                x0, x1, y_floor - 8, z0, z1, top_color,
                kind="plate", stagger=1, group=group, skip_cells=t_skip, reverse_z=rev,
            )
            p_bot = self.fill_layer(
                x0, x1, y_floor, z0, z1, bottom_color,
                kind="plate", stagger=0, hidden=True, group=group, skip_cells=skip_cells, reverse_z=not rev,
            )
            placed.extend(p_top)
            placed.extend(p_bot)
            if not p_top and not p_bot:
                break
        return placed

    def tile_rect(
        self,
        x0: int,
        x1: int,
        y_top: int,
        z0: int,
        z1: int,
        color: ColorSpec,
        *,
        stagger: int = 0,
        group: Optional[str] = None,
        skip_cells: Optional[set[Tuple[int, int]]] = None,
    ) -> List[int]:
        """Covers an arbitrary flat top rectangle [x0..x1] x [z0..z1] with smooth studless tiles."""
        return self.fill_layer(
            x0, x1, y_top, z0, z1, color, kind="tile", stagger=stagger, group=group, skip_cells=skip_cells
        )

    def hinge_beam(
        self,
        onto: Union[int, str],
        at_world: Vec3Like,
        angle_deg: float,
        length_studs: int,
        color: ColorSpec = "primary",
        *,
        mirror_x: bool = True,
        tile: bool = True,
        outer_stud: bool = True,
        group: Optional[str] = None,
        name_prefix: str = "hinge_beam",
    ) -> Dict[str, Any]:
        """Builds a razor-straight angled hinged LEGO pillar/beam (`3937` + `3938` + plate + smooth tile + flush-stop!)
        with ZERO pivots and exact trigonometry.

        `angle_deg` > 0 tilts UP (-Y) and BACKWARD (+Z) (windscreen A-pillar);
        `angle_deg` < 0 tilts UP (-Y) and FORWARD (-Z) (fastback C-pillar).
        """
        r_hinge = rot_x(angle_deg)
        # Rotate plate/tile so its X axis aligns along the tilted beam direction (+Z of hinge -> UP & BACK).
        r_beam = mat_mul(r_hinge, rot_y(90.0))
        plate_map = {3: ("3623", 20), 4: ("3710", 30), 5: ("78329", 40), 6: ("3666", 50), 8: ("3460", 70)}
        if length_studs not in plate_map:
            raise ForgeError(f"hinge_beam supports length_studs in {sorted(plate_map)}, got {length_studs}")
        pl_part, pl_end = plate_map[length_studs]
        stud_x = 10.0 if outer_stud else -10.0
        stop_x = -stud_x
        mine_x = pl_end if angle_deg >= 0 else -pl_end

        ops: List[Dict[str, Any]] = [
            {
                "op": "mate", "onto": onto, "at": list(at_world), "car_space": True,
                "part": "3937", "mine": [-10.0, 24.0, 0.0], "rot": "r0",
                "colour": color, "name": f"{name_prefix}_base",
            },
            {
                "op": "mate", "onto": f"{name_prefix}_base", "at": [0.0, 10.0, 0.0], "car_space": False,
                "part": "3938", "mine": [0.0, 10.0, 0.0], "rot": r_hinge,
                "colour": color, "name": f"{name_prefix}_top",
            },
            {
                "op": "mate", "onto": f"{name_prefix}_top", "at": [stud_x, 0.0, 0.0], "car_space": False,
                "part": pl_part, "mine": [mine_x, 8.0, 0.0], "rot": r_beam,
                "colour": color, "name": f"{name_prefix}_pl",
            },
            # Flush-stop 1x1 plate on the unused adjacent stud of 3938 locks `pl` against spinning (0 pivots!)
            {
                "op": "mate", "onto": f"{name_prefix}_top", "at": [stop_x, 0.0, 0.0], "car_space": False,
                "part": "3024", "mine": [0.0, 8.0, 0.0], "rot": r_hinge,
                "colour": color, "name": f"{name_prefix}_stop",
            },
        ]
        if tile:
            if length_studs == 5:
                # 1x5 = 1x4 (2431) + 1x1 (3070b)
                ops.append({
                    "op": "mate", "onto": f"{name_prefix}_pl", "at": [mine_x, 0.0, 0.0], "car_space": False,
                    "part": "2431", "mine": [30.0 if mine_x > 0 else -30.0, 8.0, 0.0], "rot": r_beam,
                    "colour": color, "name": f"{name_prefix}_t1",
                })
                ops.append({
                    "op": "mate", "onto": f"{name_prefix}_pl", "at": [-mine_x, 0.0, 0.0], "car_space": False,
                    "part": "3070b", "mine": [0.0, 8.0, 0.0], "rot": r_beam,
                    "colour": color, "name": f"{name_prefix}_t2",
                })
            else:
                tile_map = {3: ("63864", 20), 4: ("2431", 30), 6: ("6636", 50), 8: ("4162", 70)}
                tl_part, tl_end = tile_map[length_studs]
                t_mine = tl_end if mine_x > 0 else -tl_end
                ops.append({
                    "op": "mate", "onto": f"{name_prefix}_pl", "at": [mine_x, 0.0, 0.0], "car_space": False,
                    "part": tl_part, "mine": [t_mine, 8.0, 0.0], "rot": r_beam,
                    "colour": color, "name": f"{name_prefix}_t",
                })
        return self.batch(ops, mirror_x=mirror_x, atomic=True, group=group)

    def add_icons_axle(
        self,
        deck_name: str,
        z_axle: float,
        *,
        lift: int = 1,
        style: str = "icons_bbs",  # "icons_bbs" | "icons_sport"
        half_track_x: float = 130.0,
        rim_color: ColorSpec = "rim",
        cap_color: ColorSpec = "trim",
        tag: str = "front",
        group: str = "running_gear",
    ) -> Dict[str, Any]:
        """Scale-agnostic LEGO Icons 1:13 live Technic axle + 43.2x22ZR (`44309` + `56145`) wheel pair!
        Automatically mounts dual `3700` bearings, `3705` 4L axle, rim, tyre, optional `37195` 28-spoke BBS
        cover + `98138` center cap, and transverse `3832` strut-tower bridge!
        """
        axle_y = -22.0 if lift == 0 else -14.0
        hub_top_y = -32.0 if lift == 0 else -24.0
        out_plus_z = [0.0, 0.0, 1.0, 0.0, 1.0, 0.0, -1.0, 0.0, 0.0]
        out_minus_z = [0.0, 0.0, -1.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0]
        cap_right = [0.0, -1.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
        hub_x_out = half_track_x - 40.0
        hub_x_in = half_track_x - 60.0

        ops: List[Dict[str, Any]] = []
        host = deck_name
        mount_y = 0.0
        if lift == 0:
            ops.append({
                "op": "mate", "onto": deck_name, "at": [hub_x_in, 0.0, z_axle - 10.0], "car_space": True,
                "part": "3022", "mine": [-10.0, 8.0, -10.0], "rot": "r0",
                "colour": "structure", "hidden": True, "name": f"{tag}_riser",
            })
            host = f"{tag}_riser"
            mount_y = -8.0

        ops.extend([
            {
                "op": "mate", "onto": host, "at": [hub_x_in, mount_y, z_axle - 10.0], "car_space": True,
                "part": "3700", "mine": [10.0, 24.0, 0.0], "rot": "r1",
                "colour": "structure", "hidden": True, "name": f"{tag}_hub_in",
            },
            {
                "op": "mate", "onto": host, "at": [hub_x_out, mount_y, z_axle - 10.0], "car_space": True,
                "part": "3700", "mine": [10.0, 24.0, 0.0], "rot": "r1",
                "colour": "structure", "hidden": True, "name": f"{tag}_hub_out",
            },
        ])
        if style == "icons_bbs":
            ops.extend([
                {"op": "place", "part": "3705", "pos": [half_track_x - 40.0, axle_y, z_axle], "rot": "r0", "colour": 0, "hidden": True, "name": f"{tag}_axle"},
                {"op": "place", "part": "56145", "pos": [half_track_x, axle_y, z_axle], "rot": out_plus_z, "colour": rim_color, "name": f"{tag}_rim"},
                {"op": "place", "part": "44309", "pos": [half_track_x, axle_y, z_axle], "rot": out_plus_z, "colour": 0, "name": f"{tag}_tyre"},
                {"op": "place", "part": "37195", "pos": [half_track_x + 16.0, axle_y, z_axle], "rot": out_minus_z, "colour": 179, "name": f"{tag}_bbs"},
                {"op": "place", "part": "98138", "pos": [half_track_x + 24.0, axle_y, z_axle], "rot": cap_right, "colour": cap_color, "name": f"{tag}_cap"},
            ])
        else:
            ops.extend([
                {"op": "place", "part": "3705", "pos": [half_track_x - 20.0, axle_y, z_axle], "rot": "r0", "colour": 0, "hidden": True, "name": f"{tag}_axle"},
                {"op": "place", "part": "56145", "pos": [half_track_x, axle_y, z_axle], "rot": out_minus_z, "colour": rim_color, "name": f"{tag}_rim"},
                {"op": "place", "part": "44309", "pos": [half_track_x, axle_y, z_axle], "rot": out_minus_z, "colour": 0, "name": f"{tag}_tyre"},
            ])
        res = self.batch(ops, mirror_x=True, atomic=True, group=group)
        # Lock left & right axle hubs together with a rigid transverse strut bridge!
        bridge_len = int((hub_x_out + 10.0) * 2 // 20)
        bridge_part = {10: ("3832", 90.0), 8: ("3034", 70.0), 6: ("3795", 50.0), 12: ("2445", 110.0)}.get(bridge_len)
        if bridge_part:
            bp, bx = bridge_part
            self.mate(
                f"{tag}_hub_out", (hub_x_out, hub_top_y, z_axle - 10.0),
                bp, (bx, 8.0, -10.0), rot="r0", color="structure", hidden=True,
                name=f"strut_{tag}", group=group,
            )
        return res

    # ─── Verification, Export & 6-View Metal Rendering ───

    def verify(self, *, keepouts: bool = True, certify: bool = False) -> VerifyReport:
        r = self.client.call({"cmd": "verify", "keepouts": keepouts, "certify": certify})
        if not r.get("ok"):
            raise ForgeError(r.get("error", "verify failed"))
        return VerifyReport(
            passed=bool(r["pass"]),
            pieces=int(r["pieces"]),
            unique_lots=int(r["unique_lots"]),
            exposed_top_studs=int(r["exposed_top_studs"]),
            bbox_ldu=dict(r["bbox_ldu"]),
            gates=dict(r["gates"]),
            faults=list(r["faults"]),
            elapsed_ms=int(r["elapsed_ms"]),
        )

    def export(
        self,
        *,
        out_mpd: Optional[Union[str, Path]] = None,
        out_ldr: Optional[Union[str, Path]] = None,
        out_xml: Optional[Union[str, Path]] = None,
        name: str = "forge_vehicle",
        hide_groups: Sequence[str] = (),
    ) -> Dict[str, Any]:
        req: Dict[str, Any] = {"cmd": "export", "name": name, "hide_groups": list(hide_groups)}
        if out_mpd is not None:
            req["out_mpd"] = str(out_mpd)
        if out_ldr is not None:
            req["out_ldr"] = str(out_ldr)
        if out_xml is not None:
            req["out_xml"] = str(out_xml)
        r = self.client.call(req)
        if not r.get("ok"):
            raise ForgeError(r.get("error", "export failed"))
        return r

    def sdf_sculpt(
        self,
        *,
        dims: Optional[Sequence[int]] = None,
        origin: Optional[Vec3Like] = None,
        step: Vec3Like = (10.0, 4.0, 10.0),
        sdf: Optional[Sequence[float]] = None,
        zone: Optional[Sequence[int]] = None,
        vertices: Optional[Sequence[Sequence[float]]] = None,
        faces: Optional[Sequence[Sequence[int]]] = None,
        mirror_x: bool = True,
        allow_snot: bool = True,
        allow_inverted: bool = True,
        commit: bool = True,
        max_protrusion: float = 5.5,
        shell_band: float = 14.0,
        group: Optional[str] = None,
        return_plan: bool = False,
    ) -> Dict[str, Any]:
        """Invokes the native C++20 3D Volumetric SDF + 24-Orientation Skin-First Sculptor
        (`bm::gen::forge::SdfSculptLibrary`) directly inside `bm forge serve`."""
        req: Dict[str, Any] = {
            "cmd": "sdf_sculpt",
            "step": [float(v) for v in step],
            "mirror_x": mirror_x,
            "allow_snot": allow_snot,
            "allow_inverted": allow_inverted,
            "commit": commit,
            "max_protrusion": float(max_protrusion),
            "shell_band": float(shell_band),
            "group": group or self.current_group,
            "return_plan": return_plan,
        }
        if sdf is not None and dims is not None:
            req["dims"] = [int(d) for d in dims]
            req["origin"] = [float(v) for v in (origin or (0.0, 0.0, 0.0))]
            req["sdf"] = [round(float(v), 3) for v in sdf]
            if zone is not None:
                req["zone"] = [int(v) for v in zone]
        elif vertices is not None and faces is not None:
            req["vertices"] = [[float(c) for c in v] for v in vertices]
            req["faces"] = [[int(i) for i in f] for f in faces]
        else:
            raise ForgeError("sdf_sculpt requires either (dims, sdf) or (vertices, faces)")
        r = self.client.call(req)
        if not r.get("ok"):
            raise ForgeError(r.get("error", "sdf_sculpt failed"))
        return r

    # ─── Forge v3: Continuous 3D Car SDF, Atlas-Guided Sculpting & Error Heatmap Diagnostics ───

    def car_sdf_set(self, preset: str = "touring_gt_16w", **overrides: Any) -> Dict[str, Any]:
        """Configures the active continuous 3D `CarSdf` inside `bm forge serve` and returns proportion invariants."""
        req: Dict[str, Any] = {"cmd": "car_sdf_set", "preset": preset}
        req.update(overrides)
        r = self.client.call(req)
        if not r.get("ok"):
            raise ForgeError(r.get("error", "car_sdf_set failed"))
        return r

    def car_sdf_sheet(
        self,
        out_png: Union[str, Path],
        *,
        panel_w: int = 540,
        panel_h: int = 380,
        include_wheels: bool = True,
        title: str = "",
    ) -> Dict[str, Any]:
        """Renders the Stage-0 8-panel raymarched Car SDF sheet (Clay + Calibrated Ruler Grids + Normal Map + Zone IDs)."""
        req: Dict[str, Any] = {
            "cmd": "car_sdf_sheet",
            "out_png": str(out_png),
            "panel_w": int(panel_w),
            "panel_h": int(panel_h),
            "include_wheels": bool(include_wheels),
            "title": title,
        }
        r = self.client.call(req)
        if not r.get("ok"):
            raise ForgeError(r.get("error", "car_sdf_sheet failed"))
        return r

    def car_sdf_eval(
        self,
        points: Sequence[Vec3Like],
        *,
        normals: bool = True,
        curvature: bool = False,
    ) -> List[Dict[str, Any]]:
        """Evaluates exact continuous `CarSdf` distance, semantic zone, outward normal & curvature at 3D points."""
        r = self.client.call({
            "cmd": "car_sdf_eval",
            "points": [[float(c) for c in p] for p in points],
            "normals": bool(normals),
            "curvature": bool(curvature),
        })
        if not r.get("ok"):
            raise ForgeError(r.get("error", "car_sdf_eval failed"))
        return list(r.get("results", []))

    def sdf_sculpt_car(
        self,
        *,
        region_bbox: Optional[Sequence[float]] = None,
        allowed_zones: Optional[Sequence[int]] = None,
        mirror_x: bool = True,
        allow_snot: bool = True,
        allow_inverted: bool = True,
        route_snot_backing: bool = True,
        commit: bool = True,
        max_protrusion: float = 5.5,
        shell_band: float = 14.0,
        atlas_prior_weight: float = 1.6,
        group: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Runs the C++20 190-part Atlas-Guided continuous CarSDF sculptor + Automated SNOT Backing Router."""
        req: Dict[str, Any] = {
            "cmd": "sdf_sculpt_car",
            "mirror_x": bool(mirror_x),
            "allow_snot": bool(allow_snot),
            "allow_inverted": bool(allow_inverted),
            "route_snot_backing": bool(route_snot_backing),
            "commit": bool(commit),
            "max_protrusion": float(max_protrusion),
            "shell_band": float(shell_band),
            "atlas_prior_weight": float(atlas_prior_weight),
            "group": group or self.current_group,
        }
        if region_bbox is not None:
            req["region_bbox"] = [float(v) for v in region_bbox]
        if allowed_zones is not None:
            req["allowed_zones"] = [int(z) for z in allowed_zones]
        r = self.client.call(req)
        if not r.get("ok"):
            raise ForgeError(r.get("error", "sdf_sculpt_car failed"))
        return r

    def sdf_diagnose(
        self,
        out_png: Optional[Union[str, Path]] = None,
        *,
        panel_w: int = 540,
        panel_h: int = 380,
        title: str = "",
        show_target_contour: bool = True,
    ) -> Dict[str, Any]:
        """Evaluates the live LEGO assembly directly against the active `CarSdf` (Mean/P95 error, Missing %,
        3-View Silhouette IoU, Per-Zone breakdown) and optionally renders the 8-Panel Error Heatmap Sheet."""
        req: Dict[str, Any] = {
            "cmd": "sdf_diagnose",
            "panel_w": int(panel_w),
            "panel_h": int(panel_h),
            "title": title,
            "show_target_contour": bool(show_target_contour),
        }
        if out_png is not None:
            req["out_png"] = str(out_png)
        r = self.client.call(req)
        if not r.get("ok"):
            raise ForgeError(r.get("error", "sdf_diagnose failed"))
        return r

    def render_closeup_sheet(
        self,
        out_png: Union[str, Path],
        shots: Sequence[Tuple[str, Vec3Like, Vec3Like, bool]],
        *,
        title: str = "BrickMotion Forge v2 - Macro Craft Detail Inspection",
        hide_roof_groups: Sequence[str] = ("greenhouse_roof", "cabin_roof"),
        panel_size: Tuple[int, int] = (720, 480),
    ) -> Path:
        """Renders a 2x2 Macro Detail Close-Up Sheet (`shots` = list of `(label, eye, target, roof_off)`)."""
        out_path = Path(out_png)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="bm_forge_macro_") as td:
            tdp = Path(td)
            full_mpd = tdp / "full.mpd"
            cut_mpd = tdp / "cutaway.mpd"
            self.export(out_mpd=full_mpd, name="full")
            self.export(out_mpd=cut_mpd, name="cutaway", hide_groups=hide_roof_groups)
            env = {**os.environ, "BM_LDRAW_DIR": str(self.client.ldraw_dir)}
            pw, ph = panel_size
            rendered: List[Tuple[str, Image.Image]] = []
            for idx, (label, eye, target, roof_off) in enumerate(shots):
                png = tdp / f"m{idx}.png"
                mpd = cut_mpd if roof_off else full_mpd
                cmd = [
                    str(self.client.bmshot_bin), str(mpd),
                    "--out", str(png),
                    "--size", f"{pw}x{ph}",
                    "--eye", f"{eye[0]:.1f},{eye[1]:.1f},{eye[2]:.1f}",
                    "--target", f"{target[0]:.1f},{target[1]:.1f},{target[2]:.1f}",
                ]
                subprocess.run(cmd, env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                rendered.append((label, Image.open(png).convert("RGB")))

            pad, hdr_h, lbl_h = 12, 40, 26
            cols = 2
            rows = (len(rendered) + 1) // 2
            sheet = Image.new("RGB", (cols * pw + (cols + 1) * pad, hdr_h + rows * (ph + lbl_h) + (rows + 1) * pad), (242, 244, 248))
            draw = ImageDraw.Draw(sheet)
            draw.rectangle([0, 0, sheet.width, hdr_h], fill=(22, 26, 34))
            draw.text((16, 12), title, fill=(240, 244, 250))
            for idx, (label, im) in enumerate(rendered):
                r_i, c_i = divmod(idx, cols)
                x = pad + c_i * (pw + pad)
                y = hdr_h + pad + r_i * (ph + lbl_h + pad)
                draw.rectangle([x, y, x + pw, y + lbl_h], fill=(38, 44, 56))
                draw.text((x + 10, y + 7), label, fill=(235, 240, 248))
                sheet.paste(im, (x, y + lbl_h))
            sheet.save(out_path)
        return out_path

    def render_sheet(
        self,
        out_png: Union[str, Path],
        *,
        title: str = "BrickMotion Forge — 6-View Studio Inspection",
        hide_roof_groups: Sequence[str] = ("greenhouse_roof", "cabin_roof"),
        panel_size: Tuple[int, int] = (640, 440),
    ) -> Path:
        """Renders a 6-View Metal `bmshot` Studio Inspection Sheet:
        [Front 3/4 | Rear 3/4 | Side Profile]
        [Front     | Rear     | Roof-Off Interior Cutaway]
        Automatically frames the camera using the live assembly's true 3D bounding box!
        """
        out_path = Path(out_png)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        # Measure live assembly bounds for perfect automatic framing at ANY scale (6w to 28w!).
        pcs = self.pieces()
        if not pcs:
            raise ForgeError("render_sheet: assembly is empty")
        xs = [p["pos"][0] for p in pcs]
        ys = [p["pos"][1] for p in pcs]
        zs = [p["pos"][2] for p in pcs]
        cx = 0.5 * (min(xs) + max(xs))
        cy = 0.5 * (min(ys) + max(ys))
        cz = 0.5 * (min(zs) + max(zs))
        span = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs), 180.0)
        d = span * 1.45

        with tempfile.TemporaryDirectory(prefix="bm_forge_sheet_") as td:
            tdp = Path(td)
            full_mpd = tdp / "full.mpd"
            cut_mpd = tdp / "cutaway.mpd"
            self.export(out_mpd=full_mpd, name="full")
            self.export(out_mpd=cut_mpd, name="cutaway", hide_groups=hide_roof_groups)

            views = [
                ("Front 3/4", full_mpd, (cx + d * 0.66, cy - d * 0.36, cz - d * 0.72)),
                ("Rear 3/4", full_mpd, (cx - d * 0.66, cy - d * 0.36, cz + d * 0.72)),
                ("Side Profile", full_mpd, (cx + d * 1.05, cy - d * 0.14, cz)),
                ("Front Elevation", full_mpd, (cx, cy - d * 0.18, cz - d * 0.96)),
                ("Rear Elevation", full_mpd, (cx, cy - d * 0.18, cz + d * 0.96)),
                ("Interior Cutaway (Roof Off)", cut_mpd, (cx + d * 0.45, cy - d * 0.58, cz - d * 0.46)),
            ]
            env = {**os.environ, "BM_LDRAW_DIR": str(self.client.ldraw_dir)}
            pw, ph = panel_size
            rendered: List[Tuple[str, Image.Image]] = []
            for idx, (label, mpd_file, eye) in enumerate(views):
                png = tdp / f"v{idx}.png"
                cmd = [
                    str(self.client.bmshot_bin), str(mpd_file),
                    "--out", str(png),
                    "--size", f"{pw}x{ph}",
                    "--eye", f"{eye[0]:.1f},{eye[1]:.1f},{eye[2]:.1f}",
                    "--target", f"{cx:.1f},{cy:.1f},{cz:.1f}",
                ]
                subprocess.run(cmd, env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                rendered.append((label, Image.open(png).convert("RGB")))

            pad = 12
            hdr_h = 40
            lbl_h = 24
            cols, rows = 3, 2
            sheet = Image.new("RGB", (cols * pw + (cols + 1) * pad, hdr_h + rows * (ph + lbl_h) + (rows + 1) * pad), (242, 244, 248))
            draw = ImageDraw.Draw(sheet)
            draw.rectangle([0, 0, sheet.width, hdr_h], fill=(24, 28, 36))
            draw.text((16, 12), f"{title}  ({len(pcs)} pcs)", fill=(240, 244, 250))

            for idx, (label, im) in enumerate(rendered):
                r_i, c_i = divmod(idx, cols)
                x = pad + c_i * (pw + pad)
                y = hdr_h + pad + r_i * (ph + lbl_h + pad)
                draw.rectangle([x, y, x + pw, y + lbl_h], fill=(38, 44, 56))
                draw.text((x + 10, y + 6), label, fill=(235, 240, 248))
                sheet.paste(im, (x, y + lbl_h))

            sheet.save(out_path)
        return out_path
